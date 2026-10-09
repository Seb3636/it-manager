"""ACME certificates via the lego CLI (DNS-01)."""
import asyncio
import json
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from cryptography import x509
from cryptography.hazmat.primitives import hashes

from ..config import LEGO_BIN, LEGO_DIR
from ..crypto import decrypt_json
from ..db import session
from ..models import Certificate, DnsProvider
from ..security import get_setting
from ..ws import hub

log = logging.getLogger("itm.lego")
_locks: dict[int, asyncio.Lock] = {}
SERVERS = {
    "letsencrypt": "Let's Encrypt",
    "letsencrypt-staging": "Let's Encrypt (Staging)",
    "zerossl": "ZeroSSL",
    "googletrust": "Google Trust Services",
}
DEFAULT_RESOLVERS = "1.1.1.1:53,9.9.9.9:53"
SERVER_HOSTS = {
    "letsencrypt": "acme-v02.api.letsencrypt.org",
    "letsencrypt-staging": "acme-staging-v02.api.letsencrypt.org",
    "zerossl": "acme.zerossl.com",
    "googletrust": "dv.acme-v02.api.pki.goog",
}
KEY_TYPES = ["EC256", "EC384", "RSA2048", "RSA3072", "RSA4096"]


async def _exec(*args, env=None, timeout=900) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "Timeout"
    return proc.returncode, out.decode(errors="replace")


async def list_providers() -> list[str]:
    code, out = await _exec(LEGO_BIN, "dnshelp", "--help")
    m = re.search(r"DNS code:\s*(.+)", out)
    return sorted(p.strip() for p in m.group(1).split(",")) if m else []


async def provider_help(code: str) -> dict:
    if not re.fullmatch(r"[a-z0-9]+", code):
        return {"text": "", "credentials": [], "additional": []}
    rc, out = await _exec(LEGO_BIN, "dnshelp", "-c", code)
    creds, extra, section = [], [], None
    for line in out.splitlines():
        if line.startswith("Credentials:"):
            section = creds
        elif line.startswith("Additional Configuration:"):
            section = extra
        elif not line.strip():
            section = None if section is extra else section
        m = re.match(r'\s*-\s*"([A-Z0-9_]+)":\s*(.*)', line)
        if m and section is not None and not m.group(2).startswith("Alias to"):
            section.append({"name": m.group(1), "description": m.group(2).strip()})
    return {"text": out, "credentials": creds, "additional": extra}


def cert_name(cert: Certificate) -> str:
    return f"cert-{cert.id}"


def cert_files(cert: Certificate) -> dict[str, Path] | None:
    name = cert_name(cert)
    for crt in LEGO_DIR.rglob(f"{name}.crt"):
        d = crt.parent
        files = {"crt": crt, "key": d / f"{name}.key", "issuer": d / f"{name}.issuer.crt"}
        if files["key"].exists():
            return files
    return None


def archive_if_ca_changed(cert: Certificate) -> str | None:
    """lego would try to 'renew' a cert from another CA (ARI 'replaces' fails) -> archive the old files instead."""
    files = cert_files(cert)
    meta = files["crt"].with_suffix(".json") if files else None
    if not meta or not meta.exists():
        return None
    try:
        old_host = urlparse(json.loads(meta.read_text()).get("certUrl", "")).hostname
    except (ValueError, OSError):
        return None
    new_host = SERVER_HOSTS.get(cert.server) or urlparse(cert.server).hostname
    if not old_host or not new_host or old_host == new_host:
        return None
    dest = LEGO_DIR / "archive" / f"{cert_name(cert)}-{datetime.now():%Y%m%d-%H%M%S}"
    dest.mkdir(parents=True, exist_ok=True)
    for p in files["crt"].parent.glob(f"{cert_name(cert)}.*"):
        shutil.move(str(p), dest / p.name)
    return f"CA gewechselt ({old_host} → {new_host}): altes Zertifikat nach {dest} archiviert, stelle neu aus\n"


def load_material(cert: Certificate) -> dict | None:
    """PEM strings: cert (leaf), chain (issuer(s)), fullchain, key."""
    files = cert_files(cert)
    if not files:
        return None
    fullchain = files["crt"].read_text()
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----\n?", fullchain, re.S)
    chain = "".join(blocks[1:]) or (files["issuer"].read_text() if files["issuer"].exists() else "")
    if not blocks:
        return None
    return {"cert": blocks[0].strip() + "\n", "chain": chain, "fullchain": fullchain,
            "key": files["key"].read_text()}


def parse_cert(pem: str) -> dict:
    c = x509.load_pem_x509_certificate(pem.encode())
    try:
        issuer = c.issuer.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value
    except IndexError:
        issuer = c.issuer.rfc4514_string()
    try:
        sans = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        sans = []
    return {"not_before": c.not_valid_before_utc, "not_after": c.not_valid_after_utc, "issuer": issuer,
            "serial": format(c.serial_number, "x"), "sans": sans,
            "fingerprint": c.fingerprint(hashes.SHA256()).hex(":")}


def refresh_from_disk(cert_id: int) -> Certificate | None:
    with session() as db:
        cert = db.get(Certificate, cert_id)
        mat = load_material(cert) if cert else None
        if not mat:
            return cert
        info = parse_cert(mat["cert"])
        cert.not_before, cert.not_after = info["not_before"], info["not_after"]
        cert.issuer, cert.serial = info["issuer"], info["serial"]
        if cert.not_after < datetime.now(timezone.utc):
            cert.status = "expired"
        elif cert.status == "new":
            cert.status = "valid"
        db.commit()
        return cert


def cert_dict(c: Certificate) -> dict:
    days = (c.not_after - datetime.now(timezone.utc)).days if c.not_after else None
    return {
        "id": c.id, "name": c.name, "customer_id": c.customer_id, "domains": c.domains, "dns_provider_id": c.dns_provider_id,
        "key_type": c.key_type, "server": c.server, "email": c.email, "auto_renew": c.auto_renew,
        "auto_deploy": c.auto_deploy, "renew_days": c.renew_days, "status": c.status,
        "not_before": c.not_before, "not_after": c.not_after, "days_left": days, "issuer": c.issuer,
        "serial": c.serial, "last_error": c.last_error, "last_run": c.last_run,
        "deployments": [{
            "id": d.id, "target_id": d.target_id, "target_name": d.target.name if d.target else None,
            "target_type": d.target.type if d.target else None, "options": d.options, "enabled": d.enabled,
            "last_status": d.last_status, "last_run": d.last_run, "last_message": d.last_message,
            "deployed_serial": d.deployed_serial,
        } for d in c.deployments],
    }


async def issue(cert_id: int, force: bool = False, deploy: bool = True) -> Certificate:
    lock = _locks.setdefault(cert_id, asyncio.Lock())
    async with lock:
        with session() as db:
            cert = db.get(Certificate, cert_id)
            provider = db.get(DnsProvider, cert.dns_provider_id) if cert.dns_provider_id else None
            old_serial = cert.serial
            cert.status = "running"
            cert.last_run = datetime.now(timezone.utc)
            db.commit()
            hub.publish("cert", cert_dict(cert))
        error, output = None, ""
        try:
            if not provider:
                raise RuntimeError("Kein DNS-Provider zugewiesen")
            email = cert.email or get_setting("acme_email")
            if not email:
                raise RuntimeError("Keine ACME-E-Mail gesetzt (Einstellungen)")
            env = {"PATH": os.environ.get("PATH", ""), "HOME": str(LEGO_DIR), **decrypt_json(provider.env)}
            args = [LEGO_BIN, "run", "--accept-tos", "--path", str(LEGO_DIR), "--email", email,
                    "--dns", provider.code, "--key-type", cert.key_type, "--server", cert.server,
                    "--cert.name", cert_name(cert), "--no-random-sleep", "--log.format", "text",
                    "--force-cert-domains", "--renew-days", str(cert.renew_days or 30)]
            for d in cert.domains:
                args += ["-d", d]
            # local resolvers often cache NXDOMAIN or serve split-horizon zones -> check via public resolvers
            resolvers = provider.resolvers or get_setting("dns_resolvers", DEFAULT_RESOLVERS)
            if resolvers:
                args += ["--dns.resolvers", resolvers]
            if provider.propagation_wait:
                args += ["--dns.propagation.wait", f"{provider.propagation_wait}s"]
            if force:
                args.append("--renew-force")
            eab = (get_setting("acme_eab") or {}).get(cert.server)
            if eab and eab.get("kid"):
                args += ["--eab", "--eab.kid", eab["kid"], "--eab.hmac", eab.get("hmac", "")]
            note = archive_if_ca_changed(cert)
            rc, output = await _exec(*args, env=env)
            output = (note or "") + output
            if rc != 0:
                errs = re.findall(r'error="((?:[^"\\]|\\.)*)"', output)
                if not errs:
                    errs = [l for l in output.splitlines() if "error" in l.lower()]
                raise RuntimeError(errs[-1].replace('\\"', '"') if errs else f"lego Exit-Code {rc}")
        except Exception as e:  # noqa: BLE001
            error = str(e)
            log.warning("Zertifikat %s fehlgeschlagen: %s", cert_id, error)
        with session() as db:
            cert = db.get(Certificate, cert_id)
            cert.last_log = output[-20000:]
            cert.last_error = error
            cert.status = "error" if error else "valid"
            db.commit()
        cert = refresh_from_disk(cert_id)
        with session() as db:
            cert = db.get(Certificate, cert_id)
            if cert.status == "error" and not error:
                cert.status = "valid"
            hub.publish("cert", cert_dict(cert))
    if not error and deploy and cert.auto_deploy and cert.serial and cert.serial != old_serial:
        from .deploy import deploy_certificate
        await deploy_certificate(cert_id)
    from .alerts import evaluate_certs
    await evaluate_certs()
    return cert


async def renew_due():
    """Called by scheduler: lego decides per cert whether renewal is due."""
    with session() as db:
        ids = [c.id for c in db.query(Certificate).filter(Certificate.auto_renew).all()]
    for cid in ids:
        await issue(cid)
    # redeploy where deployment lags behind the current serial (e.g. previously failed)
    from .deploy import deploy_certificate
    for cid in ids:
        await deploy_certificate(cid, only_outdated=True)


def delete_files(cert: Certificate):
    files = cert_files(cert)
    if files:
        for p in files["crt"].parent.glob(f"{cert_name(cert)}.*"):
            p.unlink(missing_ok=True)
