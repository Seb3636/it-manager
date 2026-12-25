"""Certificate deployment to targets: SFTP/SSH, Sophos XGS, Proxmox VE, Nginx Proxy Manager, webhook, Home Assistant."""
import logging
import re
import secrets
import shlex
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from xml.sax.saxutils import escape

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12

from ..crypto import decrypt_json
from ..db import session
from ..models import CertDeployment, Certificate, DeployTarget, Host
from ..sshutil import _sudo_prefix, connect, put_file
from ..ws import hub
from .lego import cert_dict, load_material

log = logging.getLogger("itm.deploy")


class DeployError(Exception):
    pass


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", s)


# ---------------------------------------------------------------- SFTP / SSH
async def deploy_sftp(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    cfg = target.config or {}
    with session() as db:
        host = db.get(Host, target.host_id) if target.host_id else None
    if not host:
        raise DeployError("Ziel hat keinen Host")
    base = (opts.get("directory") or cfg.get("directory") or "").rstrip("/")
    name = _safe_name(opts.get("filename") or cert.domains[0].replace("*", "wildcard"))
    files = {
        "cert": (opts.get("cert_path") or (f"{base}/{name}.crt" if base else ""), mat["cert"], "cert"),
        "chain": (opts.get("chain_path") or (f"{base}/{name}.chain.pem" if base else ""), mat["chain"], "cert"),
        "fullchain": (opts.get("fullchain_path") or (f"{base}/{name}.fullchain.pem" if base else ""), mat["fullchain"], "cert"),
        "key": (opts.get("key_path") or (f"{base}/{name}.key" if base else ""), mat["key"], "key"),
        "pem": (opts.get("pem_path") or "", mat["key"] + mat["fullchain"], "key"),
    }
    files = {k: v for k, v in files.items() if v[0]}
    if not files:
        raise DeployError("Keine Zielpfade definiert (Verzeichnis oder einzelne Pfade)")
    cert_mode = opts.get("cert_mode") or cfg.get("cert_mode") or "644"
    key_mode = opts.get("key_mode") or cfg.get("key_mode") or "600"
    owner = opts.get("owner") or cfg.get("owner") or ""
    use_sudo = bool(opts["sudo"]) if opts.get("sudo") is not None else bool(cfg.get("sudo", True))
    post = opts.get("post_command") if opts.get("post_command") is not None else cfg.get("post_command")

    conn = await connect(host)
    log_lines = []
    try:
        tmpdir = f"/tmp/.itm-deploy-{secrets.token_hex(6)}"
        await conn.run(f"mkdir -m 700 {tmpdir}", check=True)
        cmds = []
        for kind, (dest, content, ftype) in files.items():
            tmp = f"{tmpdir}/{kind}"
            await put_file(conn, tmp, content.encode(), 0o600)
            mode = key_mode if ftype == "key" else cert_mode
            own = ""
            if owner:
                u, _, g = owner.partition(":")
                own = f"-o {shlex.quote(u)} " + (f"-g {shlex.quote(g)} " if g else "")
            cmds.append(f"install -D -m {shlex.quote(mode)} {own}{tmp} {shlex.quote(dest)}")
            log_lines.append(f"{kind} → {dest}")
        script = " && ".join(cmds)
        stdin = None
        if use_sudo:
            prefix, stdin = _sudo_prefix(host)
            script = f"{prefix}sh -c {shlex.quote(script)}"
        r = await conn.run(script, input=stdin, check=False)
        await conn.run(f"rm -rf {tmpdir}", check=False)
        if r.exit_status != 0:
            raise DeployError(f"Kopieren fehlgeschlagen: {r.stderr or r.stdout}")
        if post:
            cmd = post
            if use_sudo:
                prefix, stdin = _sudo_prefix(host)
                cmd = f"{prefix}sh -c {shlex.quote(post)}"
            r = await conn.run(cmd, input=stdin if use_sudo else None, check=False)
            log_lines.append(f"$ {post}\n{r.stdout}{r.stderr}".strip())
            if r.exit_status != 0:
                raise DeployError("Dateien kopiert, aber Post-Befehl fehlgeschlagen:\n" + "\n".join(log_lines))
    finally:
        conn.close()
    return "\n".join(log_lines)


# ---------------------------------------------------------------- Sophos XGS
def _sophos_status(xml: str) -> tuple[str | None, str]:
    m = re.search(r'<Status code="(\d+)">([^<]*)</Status>', xml)
    return (m.group(1), m.group(2)) if m else (None, xml[:500])


async def _sophos_call(client: httpx.AsyncClient, url: str, login: str, body: str, files: dict | None = None) -> str:
    req = f"<Request APIVersion=\"1905.1\">{login}{body}</Request>"
    multipart = {"reqxml": (None, req)}
    for fname, content in (files or {}).items():
        multipart[fname] = (fname, content.encode(), "application/octet-stream")
    r = await client.post(url, files=multipart)
    r.raise_for_status()
    text = r.text
    if re.search(r"<status>\s*Authentication Failure", text, re.I):
        raise DeployError("Sophos: Authentifizierung fehlgeschlagen")
    if "API operations are not allowed" in text or "not allowed from the requester IP" in text:
        raise DeployError("Sophos: API-Zugriff für diese IP nicht erlaubt (Backup & firmware → API)")
    return text


async def _sophos_upload_ca(client, url: str, login: str, pem: str, idx: int) -> str:
    ca = x509.load_pem_x509_certificate(pem.encode())
    cn = ca.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    ca_name = _safe_name(f"ACME_{cn[0].value if cn else idx}")[:60]
    body = (f"<Set operation=\"add\"><CertificateAuthority><Name>{escape(ca_name)}</Name><Format>PEM</Format>"
            f"<CACertFile>{ca_name}.pem</CACertFile><CAPrivateKeyFile></CAPrivateKeyFile><Password></Password>"
            f"</CertificateAuthority></Set>")
    code, m = _sophos_status(await _sophos_call(client, url, login, body, {f"{ca_name}.pem": pem}))
    # 502/503 = "already exists" – the LE roots/intermediates ship with SFOS, so that is expected and fine.
    note = " (bereits vorhanden – ok)" if code in ("502", "503") else ""
    return f"CA {ca_name}: {code} {m}{note}"


def _sophos_text(e, path: str) -> str:
    v = (e.findtext(path) or "").strip() if e is not None else ""
    return "" if v == "None" else v  # SFOS returns the literal "None" for unset values


async def _sophos_get(client, url: str, login: str, entity: str) -> list:
    """Read all entities of a type, defensively parsing SFOS's stray export wrapping."""
    from .sophos import _clean
    text = await _sophos_call(client, url, login, f"<Get><{entity}></{entity}></Get>")
    root = ET.fromstring(_clean(text))
    return [e for e in root.findall(entity) if not (len(e) == 1 and e[0].tag == "Status")]


async def _sophos_upload_cert(client, url: str, login: str, name: str, op: str, mat: dict):
    fname = _safe_name(name)
    body = (f"<Set operation=\"{op}\"><Certificate><Action>UploadCertificate</Action>"
            f"<Name>{escape(name)}</Name><CertificateFormat>pem</CertificateFormat>"
            f"<CertificateFile>{fname}.pem</CertificateFile><PrivateKeyFile>{fname}.key</PrivateKeyFile>"
            f"<Passphrase></Passphrase></Certificate></Set>")
    return _sophos_status(await _sophos_call(client, url, login, body, {f"{fname}.pem": mat["cert"], f"{fname}.key": mat["key"]}))


async def deploy_sophos(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    # Minimal by design: upload the certificate under a fresh, unique name and nothing else.
    # Assigning it to WAF rules / webadmin / portal is done manually in the Sophos UI – the tool
    # never repoints a rule, never changes a setting and never deletes anything on the firewall.
    cfg, sec = target.config or {}, decrypt_json(target.secrets)
    url = cfg["url"].rstrip("/") + "/webconsole/APIController"
    base = opts.get("cert_name") or _safe_name(cert.domains[0].replace("*", "wildcard"))
    login = (f"<Login><Username>{escape(cfg.get('username', ''))}</Username>"
             f"<Password>{escape(sec.get('password', ''))}</Password></Login>")
    msgs: list[str] = []
    async with httpx.AsyncClient(verify=bool(cfg.get("verify_tls", False)), timeout=60) as c:
        # optional: upload the issuing CA(s). SFOS ships the LE roots/intermediates, so there this is a no-op.
        if opts.get("upload_ca") and mat["chain"]:
            for i, block in enumerate(re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----",
                                                 mat["chain"], re.S)):
                msgs.append(await _sophos_upload_ca(c, url, login, block + "\n", i))

        existing = {_sophos_text(e, "Name") for e in await _sophos_get(c, url, login, "Certificate")}
        newname = _sophos_unique_name(base, existing)
        code, m = await _sophos_upload_cert(c, url, login, newname, "add", mat)
        msgs.append(f"Neues Zertifikat auf die Sophos geschrieben: {newname} ({code} {m})")
        if code not in ("200", "202"):
            raise DeployError("Sophos: " + "\n".join(msgs))
        msgs.append(f"Hinweis: Das Zertifikat „{newname}“ ist nur hochgeladen – es muss in den WAF-Regeln "
                    "und unter Webadmin/Benutzerportal noch manuell zugewiesen werden.")
    return "\n".join(msgs)


def _sophos_unique_name(base: str, existing: set) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    name, i = f"{base}_{stamp}", 2
    while name in existing:
        name, i = f"{base}_{stamp}-{i}", i + 1
    return name


# ---------------------------------------------------------------- Proxmox VE
async def deploy_proxmox(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    cfg, sec = dict(target.config or {}), decrypt_json(target.secrets)
    nodes = [n.strip() for n in (opts.get("node") or cfg.get("node") or "").split(",") if n.strip()]
    if target.host_id:  # a Proxmox host in IT-Manager: use the API access configured there
        from sqlalchemy import select as _select
        from ..models import NetworkDevice
        with session() as db:
            dev = db.scalar(_select(NetworkDevice).where(NetworkDevice.host_id == target.host_id,
                                                         NetworkDevice.integration == "proxmox"))
            host = db.get(Host, target.host_id)
        if not dev:
            raise DeployError(f"Am Host {host.name if host else target.host_id} ist keine Proxmox-API eingerichtet")
        icfg = dev.integration_config or {}
        cfg.update(url=icfg.get("url"), token_id=icfg.get("token_id"), verify_tls=icfg.get("verify_tls", False))
        sec = {"token_secret": decrypt_json(dev.secrets).get("pve_token_secret")}
        if icfg.get("cluster"):  # any node that answers
            from . import network
            api = await network.proxmox_live_api(dev)
            cfg["url"], cfg["verify_tls"] = api.base.removesuffix("/api2/json"), api.verify
        elif dev.probe_host_id:  # host behind its agent channel
            from . import probe
            cfg["url"], cfg["verify_tls"] = await probe.rewrite_url(dev.probe_host_id, cfg["url"]), False
        if not nodes:  # all online nodes of the cluster
            nodes = [n["name"] for n in (((dev.snapshot or {}).get("proxmox") or {}).get("api") or {}).get("nodes", [])
                     if n.get("online")]
    headers = {"Authorization": f"PVEAPIToken={cfg.get('token_id')}={sec.get('token_secret')}"}
    if not nodes:
        raise DeployError("Kein Proxmox-Node angegeben")
    out = []
    async with httpx.AsyncClient(verify=bool(cfg.get("verify_tls", False)), timeout=60, headers=headers) as c:
        for node in nodes:
            r = await c.post(f"{cfg['url'].rstrip('/')}/api2/json/nodes/{node}/certificates/custom",
                             data={"certificates": mat["fullchain"], "key": mat["key"], "force": 1, "restart": 1})
            if r.status_code == 403:
                raise DeployError(f"Proxmox {node}: keine Berechtigung – das API-Token braucht Sys.Modify auf /nodes/{node}")
            if r.status_code >= 400:
                raise DeployError(f"Proxmox {node}: HTTP {r.status_code} {r.text[:300]}")
            out.append(f"{node}: OK")
    return "\n".join(out)


# ---------------------------------------------------------------- Webhook
async def deploy_webhook(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    cfg, sec = target.config or {}, decrypt_json(target.secrets)
    headers = {"Authorization": sec["auth_header"]} if sec.get("auth_header") else {}
    payload = {"name": cert.name, "domains": cert.domains, "cert": mat["cert"], "chain": mat["chain"],
               "fullchain": mat["fullchain"], "not_after": str(cert.not_after)}
    if cfg.get("include_key", True):
        payload["key"] = mat["key"]
    async with httpx.AsyncClient(verify=bool(cfg.get("verify_tls", True)), timeout=60) as c:
        r = await c.post(cfg["url"], json=payload, headers=headers)
    if r.status_code >= 400:
        raise DeployError(f"Webhook HTTP {r.status_code}: {r.text[:300]}")
    return f"HTTP {r.status_code}"


# ---------------------------------------------------------------- Nginx Proxy Manager
async def deploy_npm(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    cfg, sec = target.config or {}, decrypt_json(target.secrets)
    base = (cfg.get("url") or "").rstrip("/")
    if not base:
        raise DeployError("Keine Nginx-Proxy-Manager-URL hinterlegt")
    nice = (opts.get("nice_name") or cfg.get("nice_name") or cert.name or cert.domains[0]).strip()[:100]
    verify = bool(cfg.get("verify_tls", False))
    async with httpx.AsyncClient(verify=verify, timeout=60) as c:
        # 1) authenticate – NPM issues a short-lived bearer token
        r = await c.post(f"{base}/api/tokens",
                         json={"identity": cfg.get("username", ""), "secret": sec.get("password", "")})
        if r.status_code in (401, 403):
            raise DeployError("Nginx Proxy Manager: Anmeldung fehlgeschlagen (Benutzer/Passwort prüfen)")
        if r.status_code >= 400:
            raise DeployError(f"Nginx Proxy Manager: Anmeldung HTTP {r.status_code} {r.text[:200]}")
        token = (r.json() or {}).get("token")
        if not token:
            raise DeployError("Nginx Proxy Manager: kein Token erhalten")
        c.headers["Authorization"] = f"Bearer {token}"
        # 2) find an existing custom certificate with this name (update it in place on renewal)
        r = await c.get(f"{base}/api/nginx/certificates")
        if r.status_code >= 400:
            raise DeployError(f"Nginx Proxy Manager: Zertifikatsliste HTTP {r.status_code} {r.text[:200]}")
        found = next((x for x in r.json() if x.get("provider") == "other" and x.get("nice_name") == nice), None)
        if found:
            cid, action = found["id"], "aktualisiert"
        else:
            r = await c.post(f"{base}/api/nginx/certificates", json={"provider": "other", "nice_name": nice})
            if r.status_code >= 400:
                raise DeployError(f"Nginx Proxy Manager: Zertifikat anlegen HTTP {r.status_code} {r.text[:200]}")
            cid, action = r.json()["id"], "neu angelegt"
        # 3) upload key + leaf + intermediate (NPM builds the fullchain and reloads nginx itself)
        files = {
            "certificate": ("cert.pem", mat["cert"].encode(), "application/octet-stream"),
            "certificate_key": ("privkey.pem", mat["key"].encode(), "application/octet-stream"),
        }
        if mat.get("chain"):
            files["intermediate_certificate"] = ("chain.pem", mat["chain"].encode(), "application/octet-stream")
        r = await c.post(f"{base}/api/nginx/certificates/{cid}/upload", files=files)
        if r.status_code >= 400:
            if not found:  # remove the empty shell we just created so retries do not pile up
                await c.delete(f"{base}/api/nginx/certificates/{cid}")
            raise DeployError(f"Nginx Proxy Manager: Hochladen HTTP {r.status_code} {r.text[:300]}")
    return f"Zertifikat „{nice}“ (#{cid}) {action} und hochgeladen"


# ---------------------------------------------------------------- Windows (cert store, IIS, RDP, files) over SSH
async def deploy_windows(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    import base64
    import json as _json
    from .windows import ps, q
    cfg = {**(target.config or {}), **{k: v for k, v in (opts or {}).items() if v not in (None, "")}}
    with session() as db:
        host = db.get(Host, target.host_id) if target.host_id else None
    if not host:
        raise DeployError("Ziel hat keinen Host")
    name = _safe_name(cfg.get("filename") or cert.domains[0].replace("*", "wildcard"))
    friendly = f"ITM {cert.name}"[:60]
    pwd = secrets.token_urlsafe(18)
    payload = {"pfx": base64.b64encode(make_pfx(mat, pwd, friendly)).decode(), "files": {}}
    directory = (cfg.get("directory") or "").rstrip("\\/")
    formats = cfg.get("formats") or []
    if directory:
        sep = "\\"
        if "pem" in formats:
            for suffix, content in ((".crt", mat["cert"]), (".chain.pem", mat["chain"]), (".fullchain.pem", mat["fullchain"]),
                                    (".key", mat["key"])):
                payload["files"][f"{directory}{sep}{name}{suffix}"] = base64.b64encode(content.encode()).decode()
        if "pfx" in formats:
            file_pwd = decrypt_json(target.secrets).get("pfx_password") or ""
            payload["files"][f"{directory}{sep}{name}.pfx"] = base64.b64encode(make_pfx(mat, file_pwd, friendly)).decode()
    store = cfg.get("import_store", True) or cfg.get("iis_site") or cfg.get("rdp")
    if not store and not payload["files"]:
        raise DeployError("Nichts zu tun: Zertifikatsspeicher, IIS, RDP oder Dateiablage wählen")
    site, port = (cfg.get("iis_site") or "").strip(), int(cfg.get("iis_port") or 443)
    hh = (cfg.get("iis_hostname") or "").strip()
    script = rf"""$ErrorActionPreference = 'Stop'
$in = [Console]::In.ReadToEnd() | ConvertFrom-Json
$out = @()
foreach ($f in $in.files.PSObject.Properties) {{
  New-Item -ItemType Directory -Force -Path (Split-Path $f.Name) | Out-Null
  [IO.File]::WriteAllBytes($f.Name, [Convert]::FromBase64String($f.Value))
  if ($f.Name -match '\.(key|pfx)$') {{ icacls $f.Name /inheritance:r /grant:r '*S-1-5-32-544:F' '*S-1-5-18:F' | Out-Null }}
  $out += "Datei: $($f.Name)"
}}
$thumb = $null
if ({'$true' if store else '$false'}) {{
  $tmp = Join-Path $env:ProgramData ('ITManager\tmp-' + [guid]::NewGuid() + '.pfx')
  New-Item -ItemType Directory -Force -Path (Split-Path $tmp) | Out-Null
  [IO.File]::WriteAllBytes($tmp, [Convert]::FromBase64String($in.pfx))
  try {{
    $c = Import-PfxCertificate -FilePath $tmp -CertStoreLocation Cert:\LocalMachine\My -Password (ConvertTo-SecureString {q(pwd)} -AsPlainText -Force) -Exportable
  }} finally {{ Remove-Item $tmp -Force -ErrorAction SilentlyContinue }}
  $c = Get-Item ("Cert:\LocalMachine\My\" + $c.Thumbprint)
  $c.FriendlyName = {q(friendly)}
  $thumb = $c.Thumbprint
  $out += "Zertifikatsspeicher (LocalMachine\My): $thumb"
}}
if ({q(site)} -ne '') {{
  Import-Module WebAdministration
  $b = Get-WebBinding -Name {q(site)} -Protocol https -Port {port} -HostHeader {q(hh)}
  if (-not $b) {{
    New-WebBinding -Name {q(site)} -Protocol https -Port {port} -HostHeader {q(hh)} -SslFlags {1 if cfg.get('iis_sni') and hh else 0}
    $b = Get-WebBinding -Name {q(site)} -Protocol https -Port {port} -HostHeader {q(hh)}
    $out += 'IIS: HTTPS-Bindung angelegt'
  }}
  try {{ $b.RemoveSslCertificate() }} catch {{}}
  $b.AddSslCertificate($thumb, 'My')
  $out += "IIS: {site} https/{port}{'/' + hh if hh else ''} -> $thumb"
}}
if ({'$true' if cfg.get('rdp') else '$false'}) {{
  $ts = Get-CimInstance -Namespace root\cimv2\TerminalServices -ClassName Win32_TSGeneralSetting -Filter "TerminalName='RDP-tcp'"
  Set-CimInstance -InputObject $ts -Property @{{ SSLCertificateSHA1Hash = $thumb }}
  $out += 'Remotedesktop: Zertifikat gesetzt'
}}
if ($thumb -and {'$true' if cfg.get('remove_old', True) else '$false'}) {{
  $old = @(Get-ChildItem Cert:\LocalMachine\My | Where-Object {{ $_.FriendlyName -eq {q(friendly)} -and $_.Thumbprint -ne $thumb }})
  $old | Remove-Item -Force
  if ($old.Count) {{ $out += "Alte Version(en) entfernt: $($old.Count)" }}
}}
$out -join "`n"
"""
    post = (cfg.get("post_command") or "").strip()
    if post:
        script += f"\n'--- Befehl danach ---'\n{post}\n"
    conn = await connect(host)
    try:
        r = await ps(conn, script, timeout=300, input=_json.dumps(payload))
    finally:
        conn.close()
    if r.exit_status != 0:
        raise DeployError(f"Windows-Deployment fehlgeschlagen: {(r.stderr or r.stdout).strip()[-1500:]}")
    return r.stdout.strip()


# ---------------------------------------------------------------- Home Assistant (files over SSH + core restart)
async def deploy_homeassistant(target: DeployTarget, cert: Certificate, mat: dict, opts: dict) -> str:
    """Home Assistant reads its TLS cert from files (http: ssl_certificate/ssl_key). There is no upload API, so we
    place fullchain.pem + privkey.pem into the ssl directory over the host's SSH access and restart HA Core."""
    cfg = target.config or {}
    if not target.host_id:
        raise DeployError("Kein Home-Assistant-Host gewählt (SSH-Zugang nötig, z. B. Add-on „Advanced SSH & Web Terminal“)")
    base = (cfg.get("directory") or "/ssl").rstrip("/")
    cert_name = _safe_name(cfg.get("cert_name") or "fullchain.pem")
    key_name = _safe_name(cfg.get("key_name") or "privkey.pem")
    restart = cfg.get("restart", True)
    restart_cmd = (cfg.get("restart_command") or "ha core restart").strip()
    # reuse the tested SFTP engine: write only fullchain + key to the fixed HA paths, then restart
    merged = {"directory": "", "cert_path": "", "chain_path": "", "pem_path": "",
              "fullchain_path": f"{base}/{cert_name}", "key_path": f"{base}/{key_name}",
              "cert_mode": "644", "key_mode": "600", "sudo": bool(cfg.get("sudo", False)),
              "post_command": restart_cmd if restart else ""}
    out = await deploy_sftp(target, cert, mat, merged)
    return out + ("\nHome Assistant Core neu gestartet" if restart else "")


HANDLERS = {"sftp": deploy_sftp, "sophos": deploy_sophos, "proxmox": deploy_proxmox, "npm": deploy_npm,
            "webhook": deploy_webhook, "windows": deploy_windows, "homeassistant": deploy_homeassistant}


def make_pfx(mat: dict, password: str, name: str) -> bytes:
    key = serialization.load_pem_private_key(mat["key"].encode(), None)
    cert = x509.load_pem_x509_certificate(mat["cert"].encode())
    cas = [x509.load_pem_x509_certificate(b.encode()) for b in
           re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", mat["chain"], re.S)]
    enc = serialization.BestAvailableEncryption(password.encode()) if password else serialization.NoEncryption()
    return pkcs12.serialize_key_and_certificates(name.encode(), key, cert, cas or None, enc)


async def run_deployment(dep_id: int) -> tuple[bool, str]:
    with session() as db:
        dep = db.get(CertDeployment, dep_id)
        cert, target = dep.certificate, dep.target
    mat = load_material(cert)
    try:
        if not mat:
            raise DeployError("Zertifikat noch nicht ausgestellt")
        handler = HANDLERS.get(target.type)
        if not handler:
            raise DeployError(f"Unbekannter Zieltyp {target.type}")
        msg = await handler(target, cert, mat, dep.options or {})
        ok = True
    except httpx.ConnectError as e:
        ok, msg = False, f"Keine Verbindung zu {(target.config or {}).get('url')}: {e} – IP/Port korrekt und Admin-/API-Zugriff aus diesem Netz erlaubt?"
        log.warning("Deployment %s fehlgeschlagen: %s", dep_id, msg)
    except Exception as e:  # noqa: BLE001
        ok, msg = False, str(e) or e.__class__.__name__
        log.warning("Deployment %s fehlgeschlagen: %s", dep_id, msg)
    with session() as db:
        dep = db.get(CertDeployment, dep_id)
        dep.last_status = "ok" if ok else "error"
        dep.last_run = datetime.now(timezone.utc)
        dep.last_message = msg[-5000:]
        if ok:
            dep.deployed_serial = cert.serial
        db.commit()
        hub.publish("cert", cert_dict(db.get(Certificate, cert.id)))
    if not ok:
        from .alerts import notify_event
        await notify_event("cert_error", f"Deployment fehlgeschlagen: {cert.name}", f"{target.name}: {msg}", "critical",
                           cert_id=cert.id, host_ids=[target.host_id] if target.host_id else None)
    return ok, msg


async def deploy_certificate(cert_id: int, only_outdated: bool = False):
    with session() as db:
        cert = db.get(Certificate, cert_id)
        deps = [d.id for d in cert.deployments if d.enabled and
                (not only_outdated or (cert.serial and d.deployed_serial != cert.serial))]
    results = []
    for d in deps:
        results.append(await run_deployment(d))
    return results
