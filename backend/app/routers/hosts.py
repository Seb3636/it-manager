import asyncio
import json
import logging
import re
import shlex
from datetime import datetime, timedelta, timezone

import asyncssh
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import encrypt
from ..db import get_db, session
from ..iputil import by_ip
from ..models import Credential, Host, Metric, NetworkDevice
from ..security import ROLES, audit, current_user, get_setting, require, ws_user
from ..services import monitor, tenancy
from ..services.runner import busy_hosts, execute
from ..sshutil import SSHError, connect, generate_keypair, run
from ..ws import hub

log = logging.getLogger("itm.hosts")
router = APIRouter(prefix="/api", tags=["hosts"])
NAME_RE = re.compile(r"^[A-Za-z0-9_.@:$-]+$")


# ------------------------------------------------------------------ credentials
class CredentialIn(BaseModel):
    name: str
    username: str
    auth_type: str = "key"
    secret: str | None = None
    passphrase: str | None = None
    sudo_password: str | None = None
    generate: bool = False


def cred_dict(c: Credential) -> dict:
    return {"id": c.id, "name": c.name, "username": c.username, "auth_type": c.auth_type,
            "public_key": c.public_key, "has_secret": bool(c.secret), "has_sudo_password": bool(c.sudo_password)}


@router.get("/credentials")
def list_credentials(db: Session = Depends(get_db), _=Depends(require("operator"))):
    return [cred_dict(c) for c in db.scalars(select(Credential).order_by(Credential.name))]


def _apply_cred(c: Credential, data: CredentialIn):
    c.name, c.username, c.auth_type = data.name, data.username, data.auth_type
    if data.generate:
        priv, pub = generate_keypair(f"it-manager-{data.name}")
        c.secret, c.public_key, c.passphrase = encrypt(priv), pub, None
    elif data.secret:
        c.secret = encrypt(data.secret)
        if data.auth_type == "key":
            try:
                key = asyncssh.import_private_key(data.secret, data.passphrase or None)
                c.public_key = key.export_public_key().decode().strip()
            except (asyncssh.KeyImportError, ValueError) as e:
                raise HTTPException(400, f"Privater Schlüssel ungültig: {e}")
    if data.passphrase:
        c.passphrase = encrypt(data.passphrase)
    if data.sudo_password is not None:
        c.sudo_password = encrypt(data.sudo_password) if data.sudo_password else None


@router.post("/credentials")
def create_credential(data: CredentialIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = Credential()
    _apply_cred(c, data)
    db.add(c)
    db.commit()
    audit(user, "credential_created", c.name)
    return cred_dict(c)


@router.put("/credentials/{cid}")
def update_credential(cid: int, data: CredentialIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = db.get(Credential, cid)
    if not c:
        raise HTTPException(404)
    _apply_cred(c, data)
    db.commit()
    audit(user, "credential_updated", c.name)
    return cred_dict(c)


@router.delete("/credentials/{cid}")
def delete_credential(cid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = db.get(Credential, cid)
    if c:
        db.delete(c)
        db.commit()
        audit(user, "credential_deleted", c.name)
    return {"ok": True}


# ------------------------------------------------------------------ hosts
class HostIn(BaseModel):
    name: str
    address: str
    port: int = 22
    credential_id: int | None = None
    tags: list[str] = []
    description: str | None = None
    subtitle: str | None = None
    monitor_mode: str = "ssh"
    platform: str = "auto"  # auto | linux | windows
    customer_id: int | None = None


def _host(db: Session, hid: int) -> Host:
    h = db.get(Host, hid)
    if not h:
        raise HTTPException(404, "Host nicht gefunden")
    return h


@router.get("/hosts")
def list_hosts(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    from ..services.checks import summary_by_host
    sums = summary_by_host()
    q = tenancy.where(select(Host).order_by(Host.name), Host, tenancy.selection(request, user))
    return [{**monitor.host_summary(h), "checks": sums.get(h.id)} for h in by_ip(db.scalars(q))]


@router.post("/hosts")
async def create_host(data: HostIn, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    data.customer_id = tenancy.assign(request, user, data.customer_id)
    h = Host(**data.model_dump())
    if h.monitor_mode == "agent":
        h.monitor_mode = "ssh"  # agent mode is set after successful installation
    db.add(h)
    db.commit()
    audit(user, "host_created", h.name)
    if h.monitor_mode == "ssh":
        asyncio.create_task(monitor.poll_ssh(h))
    return monitor.host_summary(h)


@router.get("/hosts/{hid}")
def get_host(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    h = _host(db, hid)
    return {**monitor.host_summary(h), "port": h.port, "credential_id": h.credential_id,
            "description": h.description, "host_key": h.host_key, "agent_version": h.agent_version,
            "agent_installed": bool(h.agent_token_hash), "snapshot": h.snapshot,
            "created": h.created, "machine_id": h.machine_id, "veeam": h.veeam,
            "kind_override": h.kind, "alert_offline_set": h.alert_offline,
            "is_self": monitor.self_host_id() == h.id}


@router.put("/hosts/{hid}")
def update_host(hid: int, data: HostIn, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    if "customer_id" in data.model_fields_set and data.customer_id != h.customer_id:
        data.customer_id = tenancy.assign(request, user, data.customer_id)
        for d in db.scalars(select(NetworkDevice).where(NetworkDevice.host_id == h.id)):  # API devices shown at the host
            d.customer_id = data.customer_id
    else:
        data.customer_id = h.customer_id
    for k, v in data.model_dump().items():
        if k == "monitor_mode" and v == "agent" and not h.agent_token_hash:
            continue
        if k in ("platform", "subtitle") and k not in data.model_fields_set:
            continue
        if k == "subtitle":
            v = (v or "").strip()[:200] or None
        setattr(h, k, v)
    db.commit()
    audit(user, "host_updated", h.name)
    return monitor.host_summary(h)


class SubtitleIn(BaseModel):
    subtitle: str | None = None


@router.put("/hosts/{hid}/subtitle")
def set_subtitle(hid: int, data: SubtitleIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    h.subtitle = (data.subtitle or "").strip()[:200] or None
    db.commit()
    audit(user, "host_updated", h.name, f"Untertitel: {h.subtitle or '–'}")
    summary = monitor.host_summary(h)
    hub.publish("host", summary)
    return summary


class HostAccessIn(BaseModel):
    transport: str | None = None  # ssh | agent
    monitor_only: bool | None = None
    alert_offline: bool | None = None
    kind: str | None = None  # "auto" | "server" | "client"


@router.post("/hosts/{hid}/approve")
def approve_host(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    h.approved = True
    db.commit()
    audit(user, "host_approved", h.name)
    return monitor.host_summary(h)


@router.put("/hosts/{hid}/access")
def host_access(hid: int, data: HostAccessIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    if data.transport is not None:
        if data.transport not in ("ssh", "agent"):
            raise HTTPException(400, "Verbindung muss ssh oder agent sein")
        if data.transport == "agent" and not h.agent_token_hash:
            raise HTTPException(400, "Auf diesem Host ist kein Agent installiert")
        h.transport = data.transport
    if data.monitor_only is not None:
        h.monitor_only = data.monitor_only
    if data.alert_offline is not None:
        h.alert_offline = data.alert_offline
    if data.kind is not None:
        if data.kind not in ("auto", "server", "client"):
            raise HTTPException(400, "kind muss auto, server oder client sein")
        h.kind = None if data.kind == "auto" else data.kind
    db.commit()
    audit(user, "host_access_changed", h.name,
          detail=f"transport={h.transport or 'ssh'} monitor_only={bool(h.monitor_only)} "
                 f"alert_offline={h.alert_offline} kind={h.kind or 'auto'}")
    return monitor.host_summary(h)


@router.delete("/hosts/{hid}")
async def delete_host(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    from ..models import PortLink
    db.query(PortLink).filter(PortLink.target_type == "host", PortLink.target_id == hid).delete()
    from ..models import NetworkDevice
    db.query(NetworkDevice).filter(NetworkDevice.host_id == hid).delete()
    from ..services import agentlink
    link = agentlink.links.pop(hid, None)
    if link:
        link.shutdown()
        asyncio.create_task(link.ws.close(code=4403))
    db.delete(h)
    db.commit()
    audit(user, "host_deleted", h.name)
    return {"ok": True}


@router.post("/hosts/{hid}/test")
async def test_host(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    h = _host(db, hid)
    from ..services import windows
    try:
        conn = await connect(h)
        try:
            platform = await windows.detect_platform(conn)
            if platform != (h.platform or "linux"):
                h.platform = platform
                db.commit()
            if platform == "windows":
                return {**await windows.test_info(conn), "platform": "windows"}
        finally:
            conn.close()
        r = await run(h, "uname -a; id; (command -v python3 && python3 --version) 2>&1; "
                         "command -v docker >/dev/null && echo docker: ja || echo docker: nein")
        sudo = await run(h, "true", sudo=True, timeout=15)
    except SSHError as e:
        return {"ok": False, "output": str(e)}
    return {"ok": r.ok, "output": r.stdout + r.stderr, "sudo": sudo.ok, "platform": "linux",
            "sudo_error": None if sudo.ok else (sudo.stderr or "sudo nicht möglich")}


@router.post("/hosts/{hid}/poll")
async def poll_host(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    h = _host(db, hid)
    await monitor.poll_ssh(h)
    with session() as s:
        return monitor.host_summary(s.get(Host, hid))


@router.post("/hosts/{hid}/reset-hostkey")
def reset_hostkey(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    h.host_key = None
    db.commit()
    audit(user, "hostkey_reset", h.name)
    return {"ok": True}


class BootstrapIn(BaseModel):
    username: str
    password: str


@router.post("/hosts/{hid}/bootstrap-key")
async def bootstrap_key(hid: int, data: BootstrapIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Log in once with a password and add the credential's public key to authorized_keys."""
    h = _host(db, hid)
    if not h.credential or not h.credential.public_key:
        raise HTTPException(400, "Host braucht Zugangsdaten mit öffentlichem Schlüssel")
    pub = h.credential.public_key
    try:
        async with asyncssh.connect(h.address, port=h.port, username=data.username, password=data.password,
                                    known_hosts=None, client_keys=None, connect_timeout=15) as conn:
            from ..services import windows
            if await windows.detect_platform(conn) == "windows":
                if h.credential.username.split("\\")[-1].lower() != data.username.split("\\")[-1].lower():
                    raise HTTPException(400, "Unter Windows bitte mit dem Benutzer des Zugangs anmelden")
                r = await windows.bootstrap_key(conn, pub)
                if "ok" not in r.stdout:
                    raise HTTPException(400, f"Fehler: {r.stderr or r.stdout}")
                h.platform = "windows"
                db.commit()
                audit(user, "key_bootstrapped", h.name)
                return {"ok": True}
            target = h.credential.username
            cmd = (f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && "
                   f"chmod 600 ~/.ssh/authorized_keys && (grep -qxF {shlex.quote(pub)} ~/.ssh/authorized_keys || "
                   f"echo {shlex.quote(pub)} >> ~/.ssh/authorized_keys)")
            if target != data.username:
                cmd = f"sudo -S -p '' -u {shlex.quote(target)} sh -c {shlex.quote(cmd)}"
                r = await conn.run(cmd, input=data.password + "\n", check=False)
            else:
                r = await conn.run(cmd, check=False)
    except (OSError, asyncssh.Error) as e:
        raise HTTPException(400, f"Login fehlgeschlagen: {e}")
    if r.exit_status != 0:
        raise HTTPException(400, f"Fehler: {r.stderr}")
    audit(user, "key_bootstrapped", h.name)
    return {"ok": True}


@router.post("/hosts/{hid}/agent/install")
async def agent_install(hid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    url = get_setting("agent_server_url") or get_setting("public_url") or str(request.base_url).rstrip("/")
    try:
        out = await monitor.install_agent(h, url, verify_tls=get_setting("agent_verify_tls", True))
    except SSHError as e:
        raise HTTPException(400, str(e))
    audit(user, "agent_installed", h.name, url)
    return {"ok": True, "output": out, "url": url}


class ServiceMigrateIn(BaseModel):
    dry_run: bool = False


@router.post("/hosts/{hid}/agent/service")
async def agent_to_service(hid: int, data: ServiceMigrateIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..services import windows
    h = _host(db, hid)
    if (h.platform or "linux") != "windows" or (h.transport or "ssh") != "agent":
        raise HTTPException(400, "Nur für Windows-Hosts mit installiertem Agent")
    try:
        out = await windows.migrate_to_service(h, dry_run=data.dry_run)
    except SSHError as e:
        raise HTTPException(400, str(e))
    if not data.dry_run:
        audit(user, "agent_service_migrate", h.name, f"Dienst-Agent {windows.service_version()}")
    return {"ok": True, "output": out}


@router.post("/hosts/{hid}/agent/uninstall")
async def agent_uninstall(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    h = _host(db, hid)
    try:
        out = await monitor.uninstall_agent(h)
    except SSHError as e:
        raise HTTPException(400, str(e))
    audit(user, "agent_uninstalled", h.name)
    return {"ok": True, "output": out}


@router.get("/hosts/{hid}/metrics")
def host_metrics(hid: int, hours: float = 6, db: Session = Depends(get_db), _=Depends(current_user)):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = db.execute(select(Metric.ts, Metric.cpu, Metric.mem, Metric.disk, Metric.load1, Metric.rx, Metric.tx, Metric.gpu)
                      .where(Metric.host_id == hid, Metric.ts >= since).order_by(Metric.ts)).all()
    bucket = max(1, len(rows) // 400)
    out = []
    for i in range(0, len(rows), bucket):
        chunk = rows[i:i + bucket]

        def avg(idx):
            vals = [r[idx] for r in chunk if r[idx] is not None]
            return round(sum(vals) / len(vals), 2) if vals else None
        out.append({"ts": chunk[-1][0], "cpu": avg(1), "mem": avg(2), "disk": avg(3), "load": avg(4),
                    "rx": avg(5), "tx": avg(6), "gpu": avg(7)})
    return out


# ------------------------------------------------------------------ management actions
class ExecIn(BaseModel):
    command: str
    sudo: bool = False
    timeout: int = 120


@router.post("/hosts/{hid}/exec")
async def host_exec(hid: int, data: ExecIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    h = _host(db, hid)
    audit(user, "exec", h.name, data.command)
    try:
        if (h.platform or "linux") == "windows":
            from ..services import windows
            r = await windows.run_ps(h, data.command, timeout=data.timeout)
        else:
            r = await run(h, data.command, sudo=data.sudo, timeout=data.timeout)
    except SSHError as e:
        raise HTTPException(400, str(e))
    return r.as_dict()


def _check_name(name: str):
    if not NAME_RE.match(name):
        raise HTTPException(400, "Ungültiger Name")


@router.post("/hosts/{hid}/docker/{container}/{action}")
async def docker_action(hid: int, container: str, action: str, db: Session = Depends(get_db),
                        user=Depends(require("operator"))):
    _check_name(container)
    if action not in ("start", "stop", "restart", "pause", "unpause", "rm"):
        raise HTTPException(400, "Ungültige Aktion")
    h = _host(db, hid)
    audit(user, f"docker_{action}", f"{h.name}/{container}")
    r = await run(h, f"docker {action} {shlex.quote(container)}", sudo=True, timeout=120)
    if h.monitor_mode == "ssh":
        asyncio.create_task(monitor.poll_ssh(h))
    return r.as_dict()


@router.get("/hosts/{hid}/docker/{container}/logs")
async def docker_logs(hid: int, container: str, tail: int = 300, db: Session = Depends(get_db),
                      _=Depends(require("operator"))):
    _check_name(container)
    h = _host(db, hid)
    r = await run(h, f"docker logs --timestamps --tail {int(tail)} {shlex.quote(container)} 2>&1", sudo=True, timeout=60)
    return r.as_dict()


@router.post("/hosts/{hid}/docker/compose/{project}/{action}")
async def compose_action(hid: int, project: str, action: str, db: Session = Depends(get_db),
                         user=Depends(require("operator"))):
    _check_name(project)
    cmds = {"pull": "pull", "up": "up -d", "down": "down", "restart": "restart", "update": "pull && docker compose -p {p} up -d"}
    if action not in cmds:
        raise HTTPException(400, "Ungültige Aktion")
    h = _host(db, hid)
    p = shlex.quote(project)
    # locate compose working dir via container label
    wd = await run(h, f"docker ps -a --filter label=com.docker.compose.project={p} --format "
                      f"'{{{{.Label \"com.docker.compose.project.working_dir\"}}}}' | head -1", sudo=True)
    workdir = wd.stdout.strip()
    if not workdir:
        raise HTTPException(400, "Compose-Verzeichnis nicht gefunden")
    cmd = f"cd {shlex.quote(workdir)} && docker compose -p {p} " + cmds[action].format(p=p)
    audit(user, f"compose_{action}", f"{h.name}/{project}")
    run_id = await execute(f"compose {action} {project} @ {h.name}", [h], user.username, command=cmd, sudo=True,
                           timeout=900)
    return {"run_id": run_id}


@router.get("/hosts/{hid}/services")
async def list_services(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    h = _host(db, hid)
    if (h.platform or "linux") == "windows":
        from ..services import windows
        try:
            return await windows.services(h)
        except SSHError as e:
            raise HTTPException(400, str(e))
    r = await run(h, "systemctl list-units --type=service --all --no-legend --plain --no-pager")
    services = []
    for line in r.stdout.splitlines():
        p = line.split(None, 4)
        if len(p) >= 4:
            services.append({"unit": p[0], "load": p[1], "active": p[2], "sub": p[3], "description": p[4] if len(p) > 4 else ""})
    return services


@router.get("/hosts/{hid}/software")
async def list_software(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    from ..services import software
    h = _host(db, hid)
    win = (h.platform or "linux") == "windows"
    try:
        if win:
            from ..services import windows
            r = await windows.run_ps(h, software.WINDOWS_SCRIPT, timeout=120)
        else:
            r = await run(h, software.LINUX_SCRIPT, timeout=120)
    except SSHError as e:
        raise HTTPException(400, str(e))
    try:
        items = software.parse(r.stdout, win, ((h.snapshot or {}).get("updates") or {}).get("items"))
    except ValueError as e:
        raise HTTPException(500, f"Liste nicht lesbar: {e} {(r.stderr or '')[-300:]}")
    if not items and r.exit_status != 0:
        raise HTTPException(500, f"Abfrage fehlgeschlagen: {(r.stderr or r.stdout)[-400:]}")
    return {"items": items, "ts": datetime.now(timezone.utc).isoformat()}


class SoftwareUpdateIn(BaseModel):
    items: list[dict]  # [{via, id, name}]


@router.post("/hosts/{hid}/software/update")
async def update_software(hid: int, data: SoftwareUpdateIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    from ..services import software
    h = _host(db, hid)
    win = (h.platform or "linux") == "windows"
    try:
        cmd, lock = software.update_command(win, data.items)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if lock and busy_hosts([h.id]):
        raise HTTPException(409, f"Auf {h.name} läuft bereits eine Paketverwaltung (Lauf #{busy_hosts([h.id])[h.id]})")
    names = [str(i.get("name") or i.get("id")) for i in data.items]
    label = names[0] if len(names) == 1 else f"{len(names)} Programme"
    audit(user, "software_update", h.name, ", ".join(names)[:500])
    run_id = await execute(f"Programm-Update: {label} @ {h.name}", [h], user.username, command=cmd, sudo=True,
                           timeout=2 * 3600, exclusive=lock)
    return {"run_id": run_id}


@router.post("/hosts/{hid}/services/{unit}/{action}")
async def service_action(hid: int, unit: str, action: str, db: Session = Depends(get_db),
                         user=Depends(require("operator"))):
    _check_name(unit)
    if action not in ("start", "stop", "restart", "reload", "enable", "disable", "status"):
        raise HTTPException(400, "Ungültige Aktion")
    h = _host(db, hid)
    if action != "status":
        audit(user, f"service_{action}", f"{h.name}/{unit}")
    if (h.platform or "linux") == "windows":
        from ..services import windows
        return (await windows.service_action(h, unit, action)).as_dict()
    cmd = f"systemctl {action} {shlex.quote(unit)}"
    if action == "status":
        cmd = f"systemctl status --no-pager -n 50 {shlex.quote(unit)}"
    r = await run(h, cmd, sudo=action != "status", timeout=90)
    return r.as_dict()


@router.get("/hosts/{hid}/journal")
async def journal(hid: int, unit: str = "", lines: int = 200, priority: str = "", db: Session = Depends(get_db),
                  _=Depends(require("operator"))):
    h = _host(db, hid)
    if (h.platform or "linux") == "windows":
        from ..services import windows
        if unit and not re.match(r"^[\w ./,-]+$", unit):
            raise HTTPException(400, "Ungültiger Logname")
        return (await windows.events(h, unit, lines, priority)).as_dict()
    cmd = f"journalctl --no-pager -n {int(lines)} -o short-iso"
    if unit:
        _check_name(unit)
        cmd += f" -u {shlex.quote(unit)}"
    if priority and priority.isdigit():
        cmd += f" -p {priority}"
    r = await run(h, cmd, sudo=True, timeout=60)
    return r.as_dict()


APT = "DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confold"
UPDATE_CMDS = {
    "refresh": f"if command -v apt-get >/dev/null; then {APT} update; elif command -v dnf >/dev/null; then dnf makecache; fi",
    # dpkg --configure -a first: repairs an interrupted previous run
    "upgrade": f"if command -v apt-get >/dev/null; then dpkg --configure -a && {APT} update && {APT} -y dist-upgrade "
               f"&& {APT} -y autoremove; elif command -v dnf >/dev/null; then dnf -y upgrade; fi; "
               f"[ -f /var/run/reboot-required ] && echo '>>> Neustart erforderlich' || true",
    # only packages from the distribution's security repositories – works without unattended-upgrades
    "security": f"if command -v apt-get >/dev/null; then dpkg --configure -a && {APT} update || exit 1; "
                "pk=$(apt list --upgradable 2>/dev/null | grep -- '-security' | cut -d/ -f1 | tr '\\n' ' '); "
                "if [ -z \"$pk\" ]; then echo '>>> Keine Sicherheitsupdates ausstehend'; exit 0; fi; "
                "echo \">>> Sicherheitsupdates: $pk\"; "
                f"{APT} install --only-upgrade -y $pk || exit 1; "
                "[ -f /var/run/reboot-required ] && echo '>>> Neustart erforderlich'; exit 0; "
                f"elif command -v dnf >/dev/null; then dnf -y upgrade --security; "
                "else echo 'Paketverwaltung nicht unterstützt'; exit 1; fi",
    "reboot": "shutdown -r +1 'Geplanter Neustart (Remote-Management)'",
}
EXCLUSIVE = {"refresh", "upgrade", "security"}


@router.post("/hosts/actions/{action}")
async def bulk_action(action: str, body: dict, db: Session = Depends(get_db), user=Depends(require("operator"))):
    if action not in UPDATE_CMDS:
        raise HTTPException(400, "Ungültige Aktion")
    if action == "reboot" and ROLES[user.role] < ROLES["admin"]:
        raise HTTPException(403, "Neustart nur für Admins")
    ids = body.get("host_ids") or []
    scope = tenancy.allowed(user)  # users limited to customers: only their hosts
    hosts = [h for h in db.scalars(select(Host).where(Host.id.in_(ids))) if tenancy.visible(h.customer_id, scope)]
    if not hosts:
        raise HTTPException(400, "Keine Hosts gewählt")
    if action in EXCLUSIVE:
        busy = busy_hosts([h.id for h in hosts])
        if busy:
            names = ", ".join(f"{h.name} (Lauf #{busy[h.id]})" for h in hosts if h.id in busy)
            raise HTTPException(409, f"Auf folgenden Hosts läuft bereits eine Paketverwaltung: {names}")
    audit(user, f"bulk_{action}", ", ".join(h.name for h in hosts))
    labels = {"refresh": "Paketlisten aktualisieren", "upgrade": "System-Updates", "security": "Sicherheitsupdates",
              "reboot": "Neustart"}
    title = f"{labels[action]}: {hosts[0].name}" if len(hosts) == 1 else f"{labels[action]} ({len(hosts)} Hosts)"
    from ..services.windows import UPDATE_SCRIPTS
    run_id = await execute(title, hosts, user.username, command={"linux": UPDATE_CMDS[action], "windows": UPDATE_SCRIPTS[action]},
                           sudo=True, timeout=3 * 3600, exclusive=action in EXCLUSIVE)
    return {"run_id": run_id}


# ------------------------------------------------------------------ web terminal
@router.websocket("/hosts/{hid}/terminal")
async def terminal(ws: WebSocket, hid: int):
    await _terminal(ws, hid)


@router.websocket("/hosts/{hid}/docker/{container}/terminal")
async def container_terminal(ws: WebSocket, hid: int, container: str):
    if not NAME_RE.match(container):
        await ws.close(code=4400)
        return
    # a login shell inside the container; prefer bash, fall back to sh. The shell detection
    # must NOT redirect the shell's own stderr (the prompt is written there) – so probe with
    # `command -v` instead of `exec bash 2>/dev/null`, which would hide the prompt.
    inner = (f"docker exec -it {shlex.quote(container)} "
             f"sh -c 'if command -v bash >/dev/null 2>&1; then exec bash; else exec sh; fi'")
    await _terminal(ws, hid, command=inner, label=("container_terminal", container), sudo=True)


async def _terminal(ws: WebSocket, hid: int, command: str | None = None,
                    label=("terminal_opened", None), sudo: bool = False):
    user = ws_user(ws)
    if not user or ROLES.get(user.role, 0) < ROLES["operator"] or not tenancy.ws_allowed(ws, hid):
        await ws.close(code=4401)
        return
    await ws.accept()
    with session() as db:
        h = db.get(Host, hid)
    if not h:
        await ws.close(code=4404)
        return
    audit(user, label[0], h.name if label[1] is None else f"{h.name}/{label[1]}")
    sudo_pw = None
    if command and sudo:
        from ..sshutil import _sudo_prefix
        prefix, sudo_pw = _sudo_prefix(h)   # agent/root → empty prefix & no password
        command = prefix + command
    try:
        conn = await connect(h)
    except SSHError as e:
        await ws.send_text(json.dumps({"type": "data", "data": f"\r\n\x1b[31m{e}\x1b[0m\r\n"}))
        await ws.close()
        return
    proc = await conn.create_process(command, term_type="xterm-256color", term_size=(120, 32), encoding=None)
    if sudo_pw:   # `sudo -S` reads the password from stdin (first line)
        proc.stdin.write(sudo_pw.encode())

    async def pump():
        try:
            while True:
                data = await proc.stdout.read(65536)
                if not data:
                    break
                await ws.send_text(json.dumps({"type": "data", "data": data.decode(errors="replace")}))
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass

    task = asyncio.create_task(pump())
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            if msg.get("type") == "data":
                proc.stdin.write(msg["data"].encode())
            elif msg.get("type") == "resize":
                proc.change_terminal_size(int(msg["cols"]), int(msg["rows"]))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()
        proc.close()
        conn.close()


# ------------------------------------------------------------------ Proxmox API of a host (tab "Proxmox")
class HostProxmoxIn(BaseModel):
    pve_url: str | None = None
    pve_token_id: str | None = None
    pve_token_secret: str | None = None
    pve_verify_tls: bool = False
    pve_from_target: int | None = None
    pve_cluster: bool | None = None  # None = keep
    pve_nodes: list[dict] | None = None


def _pve_device(db, hid: int):
    from ..models import NetworkDevice
    return db.scalar(select(NetworkDevice).where(NetworkDevice.host_id == hid, NetworkDevice.integration == "proxmox"))


@router.get("/hosts/{hid}/proxmox")
def host_proxmox(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    d = _pve_device(db, hid)
    return {"device_id": d.id} if d else None


@router.put("/hosts/{hid}/proxmox")
async def set_host_proxmox(hid: int, data: HostProxmoxIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..models import NetworkDevice
    from ..services import network
    from .network import DeviceIn, _apply
    h = _host(db, hid)
    d = _pve_device(db, hid) or NetworkDevice(host_id=hid)
    d.customer_id = h.customer_id
    via_agent = (h.transport or "ssh") == "agent"
    body = DeviceIn(name=h.name, address=h.address, kind="hypervisor", method="ping", interval=60, tags=h.tags or [],
                    integration="proxmox", pve_url=(data.pve_url or f"https://{h.address}:8006").strip(),
                    pve_token_id=data.pve_token_id, pve_token_secret=data.pve_token_secret,
                    pve_verify_tls=data.pve_verify_tls, pve_from_target=data.pve_from_target,
                    pve_cluster=data.pve_cluster, pve_nodes=data.pve_nodes,
                    probe_host_id=hid if via_agent else None)
    if d.id and not data.pve_token_id and not data.pve_from_target:
        body.pve_token_id = (d.integration_config or {}).get("token_id")
    _apply(d, body)
    d.host_id = hid
    if not d.id:
        db.add(d)
    db.commit()
    audit(user, "host_proxmox_set", h.name)
    asyncio.create_task(network.poll(d.id))
    return {"device_id": d.id}


@router.delete("/hosts/{hid}/proxmox")
def delete_host_proxmox(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _pve_device(db, hid)
    if d:
        db.delete(d)
        db.commit()
        audit(user, "host_proxmox_removed", _host(db, hid).name)
    return {"ok": True}


# ------------------------------------------------------------------ remote desktop (RDP/VNC in the browser via guacd)
class DesktopIn(BaseModel):
    enabled: bool = True
    protocol: str = "rdp"
    port: int | None = None
    target: str | None = None
    username: str = ""
    domain: str = ""
    security: str = "any"
    ignore_cert: bool = True
    layout: str = "de-de-qwertz"
    color_depth: int = 24
    password: str | None = None  # None = unchanged
    save_password: bool = False


def _desktop_view(h: Host) -> dict:
    from ..crypto import decrypt_json
    from ..services import desktop
    cfg = desktop.config(h)
    return {**cfg, "has_password": bool(decrypt_json(h.desktop_secrets).get("password")),
            "assist": (h.desktop or {}).get("assist"), "assist_possible": (h.platform or "") == "windows" and (h.transport or "ssh") == "agent",
            "kde": (h.desktop or {}).get("kde"), "kde_possible": (h.platform or "linux") == "linux" and (h.transport or "ssh") == "agent",
            "effective_target": desktop.target(h, cfg), "via_agent": (h.transport or "ssh") == "agent",
            "layouts": desktop.LAYOUTS, "securities": desktop.SECURITY}


@router.get("/hosts/{hid}/desktop")
def get_desktop(hid: int, db: Session = Depends(get_db), _=Depends(require("admin"))):
    return _desktop_view(_host(db, hid))


@router.put("/hosts/{hid}/desktop")
def set_desktop(hid: int, data: DesktopIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..crypto import encrypt_json
    from ..services import desktop
    h = _host(db, hid)
    if data.protocol not in desktop.PROTOCOLS:
        raise HTTPException(400, "Protokoll RDP oder VNC")
    if data.security not in desktop.SECURITY or data.layout not in desktop.LAYOUTS:
        raise HTTPException(400, "Ungültige Sicherheits- oder Tastatureinstellung")
    if data.port is not None and not 1 <= data.port <= 65535:
        raise HTTPException(400, "Ungültiger Port")
    from ..crypto import decrypt_json
    h.desktop = {"enabled": data.enabled, "protocol": data.protocol, "port": data.port, "target": (data.target or "").strip() or None,
                 "username": data.username.strip(), "domain": data.domain.strip(), "security": data.security,
                 "ignore_cert": data.ignore_cert, "layout": data.layout, "color_depth": data.color_depth,
                 "assist": (h.desktop or {}).get("assist"), "kde": (h.desktop or {}).get("kde")}
    sec = decrypt_json(h.desktop_secrets)  # keeps the assist password when the RDP password changes
    if not data.save_password:
        sec.pop("password", None)
    elif data.password:
        sec["password"] = data.password
    h.desktop_secrets = encrypt_json(sec) if sec else None
    db.commit()
    audit(user, "desktop_settings", h.name, f"{data.protocol} {'aktiv' if data.enabled else 'aus'}")
    return _desktop_view(h)


@router.post("/hosts/{hid}/desktop/test")
async def test_desktop(hid: int, db: Session = Depends(get_db), _=Depends(require("admin"))):
    from ..services import desktop
    h = _host(db, hid)
    try:
        return {"ok": True, "message": await desktop.test_reachable(h, desktop.config(h))}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e


ENABLE_RDP = r"""
$ErrorActionPreference = 'Stop'
$os = Get-CimInstance Win32_OperatingSystem
if ($os.Caption -match 'Home') { Write-Output "FEHLER: $($os.Caption) hat keinen RDP-Server (nur Pro, Enterprise, Server)"; exit 2 }
$ts = 'HKLM:\System\CurrentControlSet\Control\Terminal Server'
Set-ItemProperty -Path $ts -Name fDenyTSConnections -Value 0
Set-ItemProperty -Path "$ts\WinStations\RDP-Tcp" -Name UserAuthentication -Value 1
Get-NetFirewallRule -Name 'RemoteDesktop-UserMode-In-TCP', 'RemoteDesktop-UserMode-In-UDP' -ErrorAction SilentlyContinue | Enable-NetFirewallRule
Set-Service TermService -StartupType Manual -ErrorAction SilentlyContinue
Start-Service TermService -ErrorAction SilentlyContinue
$port = (Get-ItemProperty "$ts\WinStations\RDP-Tcp").PortNumber
Write-Output "RDP aktiviert auf $($os.Caption): Port $port, NLA an, Firewall-Regel freigegeben"
"""


@router.post("/hosts/{hid}/desktop/enable-rdp")
async def enable_rdp(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..services import windows
    h = _host(db, hid)
    if (h.platform or "") != "windows":
        raise HTTPException(400, "Nur für Windows-Hosts")
    audit(user, "desktop_enable_rdp", h.name)
    try:
        r = await windows.run_ps(h, ENABLE_RDP, timeout=90)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Fehlgeschlagen: {e}") from e
    out = (str(r.stdout or "") + str(r.stderr or "")).strip()
    if r.exit_status != 0:
        raise HTTPException(400, out[-400:] or f"Exit {r.exit_status}")
    return {"ok": True, "message": out[-400:]}


@router.get("/hosts/{hid}/desktop/monitors")
async def desktop_monitors(hid: int, mode: str = "remote", db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Monitor layout for the one-monitor view. Windows RDP opens its own single-monitor session – nothing to crop."""
    from ..services import monitors
    h = _host(db, hid)
    try:
        if (h.platform or "linux") == "windows":
            if mode != "assist":
                return []
            from ..services import windows
            r = await windows.run_ps(h, monitors.windows_script(), timeout=30)
        else:
            r = await run(h, monitors.LINUX_SCRIPT, sudo=True, timeout=30)
    except Exception as e:  # layout is optional – the whole desktop is shown then
        log.info("monitor layout %s: %s", h.name, e)
        return []
    return monitors.parse(str(r.stdout or ""))


class DesktopSessionIn(BaseModel):
    username: str | None = None
    password: str | None = None
    domain: str | None = None
    mode: str = "remote"  # remote (RDP/VNC settings) | assist (UltraVNC in the user's session, user confirms)


@router.post("/hosts/{hid}/desktop/session")
def desktop_session(hid: int, data: DesktopSessionIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """One-time token for the WebSocket – keeps the password out of the URL (proxies/WAF log URLs)."""
    from ..services import desktop
    h = _host(db, hid)
    cfg = desktop.config(h)
    if data.mode == "assist":
        from ..crypto import decrypt_json
        if not ((h.desktop or {}).get("assist") or {}).get("installed"):
            raise HTTPException(400, "Assistenz ist auf diesem Host nicht installiert")
        pw = decrypt_json(h.desktop_secrets).get("assist_password")
        if not pw:
            raise HTTPException(400, "Assistenz-Passwort fehlt – bitte Assistenz neu installieren")
        return {"token": desktop.issue_token(user.id, hid, {"assist": True, "password": pw, "username": "", "domain": ""})}
    if not cfg.get("enabled"):
        raise HTTPException(400, "Fernsteuerung ist für diesen Host nicht eingerichtet")
    creds = desktop.session_creds(h, cfg, data.model_dump())
    return {"token": desktop.issue_token(user.id, hid, creds)}


@router.websocket("/hosts/{hid}/desktop/ws")
async def desktop_ws(ws: WebSocket, hid: int):
    from ..services import desktop
    user = ws_user(ws)
    if not user or ROLES.get(user.role, 0) < ROLES["admin"]:
        await ws.close(code=4401)
        return
    creds = desktop.take_token(ws.query_params.get("token", ""), user.id, hid)
    with session() as db:
        h = db.get(Host, hid)
    if not h or creds is None:
        await ws.close(code=4403)
        return
    await ws.accept(subprotocol="guacamole" if "guacamole" in ws.headers.get("sec-websocket-protocol", "") else None)
    cfg = desktop.config(h)
    assist_mode = bool(creds.get("assist"))
    if assist_mode:  # UltraVNC in the user's session, reachable on localhost through the agent only
        from ..services import assist, windows
        cfg = {**cfg, "protocol": "vnc", "port": assist.PORT, "target": "127.0.0.1", "color_depth": 24}
        try:
            r = await windows.run_ps(h, assist.START, timeout=60)
            if r.exit_status != 0:  # fail closed: unsafe configuration or service not startable -> no session
                raise RuntimeError((str(r.stderr or "") or str(r.stdout or "")).strip()[-300:] or f"Exit {r.exit_status}")
        except Exception as e:  # noqa: BLE001
            audit(user, "assist_blocked", h.name, str(e)[:300])
            await ws.send_text(desktop.encode("", desktop.new_uuid()) + desktop.encode("error", f"Assistenz nicht gestartet: {e}", "519"))
            await ws.close()
            return

    def num(k, d, lo, hi):
        try:
            return max(lo, min(hi, int(float(ws.query_params.get(k, d)))))
        except ValueError:
            return d
    width, height, dpi = num("width", 1280, 320, 7680), num("height", 800, 240, 4320), num("dpi", 96, 48, 300)
    started = datetime.now(timezone.utc)
    relay = gw = None
    try:
        relay = await desktop.open_relay(h, cfg)
        gr, gw, parser, pending = await desktop.connect_guacd(h, cfg, creds, relay.sockets[0].getsockname()[1], width, height, dpi)
    except Exception as e:  # noqa: BLE001
        msg = str(e) or e.__class__.__name__
        await ws.send_text(desktop.encode("", desktop.new_uuid()) + desktop.encode("error", msg, "519"))
        await ws.close()
        if relay:
            relay.close()
        return
    audit(user, "assist_requested" if assist_mode else "desktop_opened", h.name,
          "Assistenz (UltraVNC, Bestätigung durch Benutzer)" if assist_mode else f"{cfg['protocol'].upper()} {desktop.target(h, cfg)}:{cfg['port']}")
    await ws.send_text(desktop.encode("", desktop.new_uuid()) + "".join(pending))

    async def from_guacd():
        try:
            while data := await gr.read(65536):
                instrs = parser.feed(data.decode("utf-8", "replace"))
                if instrs:
                    await ws.send_text("".join(instrs))
        except Exception:  # noqa: BLE001
            pass

    async def to_guacd():
        try:
            while True:
                msg = await ws.receive_text()
                if msg.startswith("0.,"):  # tunnel-internal (ping) – answered here, never sent to guacd
                    await ws.send_text(msg)
                    continue
                gw.write(msg.encode())
                await gw.drain()
        except Exception:  # noqa: BLE001
            pass

    tasks = [asyncio.create_task(from_guacd()), asyncio.create_task(to_guacd())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        gw.close()
        relay.close()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
        mins = (datetime.now(timezone.utc) - started).total_seconds() / 60
        audit(user, "assist_closed" if assist_mode else "desktop_closed", h.name, f"{mins:.0f} min")
        if assist_mode:  # UltraVNC only runs during a session
            from ..services import assist, windows
            asyncio.create_task(windows.run_ps(h, assist.STOP, timeout=60))


# ------------------------------------------------------------------ Hyper-V (Windows hosts with the role installed)
@router.get("/hosts/{hid}/hyperv")
def get_hyperv(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    h = _host(db, hid)
    return h.hyperv or {}


@router.post("/hosts/{hid}/hyperv/refresh")
async def refresh_hyperv(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    from ..services import hyperv
    h = _host(db, hid)
    db.expunge(h)
    if not hyperv.usable(h):
        raise HTTPException(400, "Host nicht erreichbar oder Befehle nicht erlaubt (Nur-Monitoring/Freigabe)")
    if not await hyperv.detect(h):
        raise HTTPException(400, "Hyper-V ist auf diesem Host nicht installiert")
    await hyperv.collect(h)
    with session() as s2:
        return s2.get(Host, hid).hyperv or {}


class HyperVActionIn(BaseModel):
    vm_id: str
    action: str


@router.post("/hosts/{hid}/hyperv/action")
async def hyperv_action(hid: int, data: HyperVActionIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    from ..services import hyperv
    h = _host(db, hid)
    db.expunge(h)
    vms = (((h.hyperv or {}).get("data") or {}).get("vms")) or []
    vm = next((v for v in vms if v.get("id") == data.vm_id), None)
    if not vm:
        raise HTTPException(404, "VM nicht gefunden")
    if not hyperv.usable(h):
        raise HTTPException(400, "Host nicht erreichbar oder Befehle nicht erlaubt")
    audit(user, f"hyperv_{data.action}", f"{h.name}/{vm['name']}")
    try:
        msg = await hyperv.vm_action(h, data.vm_id, data.action)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Hyper-V: {e}") from e

    async def later():
        await asyncio.sleep(3)
        await hyperv.collect(h)
    asyncio.create_task(later())
    return {"ok": True, "message": msg}


# ------------------------------------------------------------------ Veeam backup (Windows hosts, read-only)
@router.get("/hosts/{hid}/veeam")
def get_veeam(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    h = _host(db, hid)
    return h.veeam or {}


@router.post("/hosts/{hid}/veeam/refresh")
async def refresh_veeam(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    from ..services import veeam
    h = _host(db, hid)
    db.expunge(h)
    if not veeam.usable(h):
        raise HTTPException(400, "Host nicht erreichbar oder Befehle nicht erlaubt (Nur-Monitoring/Freigabe)")
    if not await veeam.detect(h):
        raise HTTPException(400, "Veeam ist auf diesem Host nicht installiert")
    await veeam.collect(h)
    with session() as s2:
        return s2.get(Host, hid).veeam or {}


# ------------------------------------------------------------------ assisted support (UltraVNC, the user confirms)
def _assist_host(db, hid) -> Host:
    h = _host(db, hid)
    if (h.platform or "") != "windows":
        raise HTTPException(400, "Assistenz gibt es nur für Windows-Hosts")
    if (h.transport or "ssh") != "agent":
        raise HTTPException(400, "Assistenz braucht den Agent-Kanal (UltraVNC lauscht nur lokal)")
    if h.monitor_only or h.approved is False:
        raise HTTPException(400, "Host nimmt keine Befehle an (Nur-Monitoring oder nicht freigegeben)")
    db.expunge(h)
    return h


def _assist_store(hid: int, info: dict | None, password: str | None = None, drop_password: bool = False):
    from ..crypto import decrypt_json, encrypt_json
    with session() as db:
        h = db.get(Host, hid)
        h.desktop = {**(h.desktop or {}), "assist": info}
        sec = decrypt_json(h.desktop_secrets)
        if password:
            sec["assist_password"] = password
        if drop_password:
            sec.pop("assist_password", None)
        h.desktop_secrets = encrypt_json(sec) if sec else None
        db.commit()


@router.post("/hosts/{hid}/assist/install")
async def assist_install(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..routers.branding import branding
    from ..services import assist, windows
    h = _assist_host(db, hid)
    pw = assist.new_password()
    name = branding().get("name") or "Der IT-Support"
    # the German dialog adds „Wollen Sie die Verbindung zulassen?“ itself; the text field holds ~4 short lines
    msg = f"{name} möchte Ihren Bildschirm sehen und steuern, um Ihnen zu helfen."
    audit(user, "assist_install", h.name, f"UltraVNC {assist.VERSION}")
    r = await windows.run_ps(h, assist.install_script(pw, msg), timeout=900)
    out = (str(r.stdout or "") + "\n" + str(r.stderr or "")).strip()
    if r.exit_status != 0:
        raise HTTPException(400, f"Installation fehlgeschlagen: {out[-500:]}")
    st = await windows.run_ps(h, assist.status_script(), timeout=60)
    try:
        info = json.loads(str(st.stdout).strip().splitlines()[-1])
    except (ValueError, IndexError):
        info = {}
    if not info.get("installed"):
        raise HTTPException(400, f"UltraVNC nach der Installation nicht gefunden: {out[-300:]}")
    await _assist_logo(h)
    _assist_store(hid, {"installed": True, "version": info.get("version"), "dir": info.get("dir"), "config": info.get("config"),
                        "config_problem": info.get("config_problem"), "service": info.get("service"),
                        "installed_at": datetime.now(timezone.utc).isoformat()}, password=pw)
    if info.get("config_problem"):
        raise HTTPException(400, f"Installiert, aber Konfiguration unsicher: {info['config_problem']}")
    return {"ok": True, "message": out.splitlines()[-1] if out else "installiert"}


# ------------------------------------------------------------------ Linux/KDE: unattended remote control via krdp
class KdeIn(BaseModel):
    user: str
    autologin: bool = True
    lock_on_start: bool = True


def _kde_host(db, hid) -> Host:
    h = _host(db, hid)
    if (h.platform or "linux") != "linux" or (h.transport or "ssh") != "agent":
        raise HTTPException(400, "Nur für Linux-Hosts mit Agent-Kanal (RDP lauscht nur lokal)")
    if h.monitor_only or h.approved is False:
        raise HTTPException(400, "Host nimmt keine Befehle an (Nur-Monitoring oder nicht freigegeben)")
    db.expunge(h)
    return h


async def _kde_status(h: Host) -> dict:
    from ..services import linuxdesk
    r = await run(h, linuxdesk.status_script(), sudo=True, timeout=60)
    st = linuxdesk.parse(str(r.stdout or ""))
    if not st:
        raise HTTPException(400, f"Status nicht lesbar: {str(r.stderr or r.stdout)[-300:]}")
    st["problems"] = linuxdesk.problems(st)
    return st


@router.post("/hosts/{hid}/kde/status")
async def kde_status(hid: int, db: Session = Depends(get_db), _=Depends(require("admin"))):
    h = _kde_host(db, hid)
    st = await _kde_status(h)
    with session() as db2:
        hh = db2.get(Host, hid)
        if (hh.desktop or {}).get("kde"):
            hh.desktop = {**hh.desktop, "kde": {**hh.desktop["kde"], "status": st, "checked": datetime.now(timezone.utc).isoformat()}}
            db2.commit()
    return st


@router.post("/hosts/{hid}/kde/install")
async def kde_install(hid: int, data: KdeIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..services import linuxdesk
    h = _kde_host(db, hid)
    try:
        script = linuxdesk.install_script(data.user.strip(), data.autologin, data.lock_on_start)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    audit(user, "kde_remote_install", h.name, f"Benutzer {data.user}, Autologin {'an' if data.autologin else 'aus'}, "
                                               f"Sperre beim Start {'an' if data.lock_on_start else 'aus'}")
    r = await run(h, script, sudo=True, timeout=900)
    out = (str(r.stdout or "") + "\n" + str(r.stderr or "")).strip()
    if r.exit_status != 0:
        raise HTTPException(400, f"Einrichtung fehlgeschlagen: {out[-500:]}")
    st = await _kde_status(h)
    with session() as db2:
        hh = db2.get(Host, hid)
        d = hh.desktop or {}
        # the remote desktop tab uses it right away: RDP to 127.0.0.1:3389 through the agent, login = Linux account
        hh.desktop = {**desktop_defaults(hh), **d, "enabled": True, "protocol": "rdp", "port": 3389, "target": None,
                      "username": data.user.strip(), "security": "any", "ignore_cert": True,
                      "kde": {"user": data.user.strip(), "autologin": data.autologin, "lock_on_start": data.lock_on_start,
                              "installed_at": datetime.now(timezone.utc).isoformat(), "status": st}}
        db2.commit()
    return {"ok": True, "message": "Eingerichtet" + (f" – Hinweise: {', '.join(st['problems'])}" if st["problems"] else ""),
            "status": st}


@router.post("/hosts/{hid}/kde/remove")
async def kde_remove(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..services import linuxdesk
    h = _kde_host(db, hid)
    audit(user, "kde_remote_remove", h.name)
    r = await run(h, linuxdesk.remove_script(), sudo=True, timeout=120)
    if r.exit_status != 0:
        raise HTTPException(400, f"Entfernen fehlgeschlagen: {str(r.stderr or r.stdout)[-400:]}")
    with session() as db2:
        hh = db2.get(Host, hid)
        hh.desktop = {**(hh.desktop or {}), "kde": None, "enabled": False}
        db2.commit()
    return {"ok": True, "message": str(r.stdout or "").strip().splitlines()[-1] if r.stdout else "entfernt"}


def desktop_defaults(h: Host) -> dict:
    from ..services import desktop
    return desktop.defaults(h)


async def _assist_logo(h: Host):
    """Brand logo in the accept dialog (optional – a failure only means the default UltraVNC logo stays)."""
    from ..routers.branding import BRANDING_DIR, branding
    from ..services import agentlink, assist, windows
    name = next((branding()["files"].get(k) for k in ("logo", "logo_dark") if branding()["files"].get(k)
                 and branding()["files"][k].rsplit(".", 1)[-1].lower() in ("png", "jpg", "gif", "bmp")), None)
    if not name:
        return
    try:
        conn = agentlink.get_connection(h)
        await conn.write_file(assist.LOGO_TMP, (BRANDING_DIR / name).read_bytes())
        await windows.run_ps(h, assist.logo_script(), timeout=60)
    except Exception as e:  # noqa: BLE001
        log.info("Assistenz-Logo für %s: %s", h.name, e)


@router.post("/hosts/{hid}/assist/uninstall")
async def assist_uninstall(hid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    from ..services import assist, windows
    h = _assist_host(db, hid)
    audit(user, "assist_uninstall", h.name)
    r = await windows.run_ps(h, assist.uninstall_script(), timeout=300)
    if r.exit_status != 0:
        raise HTTPException(400, f"Entfernen fehlgeschlagen: {str(r.stderr or r.stdout)[-400:]}")
    _assist_store(hid, None, drop_password=True)
    return {"ok": True, "message": str(r.stdout or "").strip().splitlines()[-1] if r.stdout else "entfernt"}


@router.post("/hosts/{hid}/assist/status")
async def assist_status(hid: int, db: Session = Depends(get_db), _=Depends(require("admin"))):
    from ..services import assist, windows
    h = _assist_host(db, hid)
    r = await windows.run_ps(h, assist.status_script(), timeout=60)
    try:
        info = json.loads(str(r.stdout).strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise HTTPException(400, f"Status nicht lesbar: {str(r.stderr or r.stdout)[-300:]}")
    cur = (h.desktop or {}).get("assist") or {}
    _assist_store(hid, {**cur, "installed": bool(info.get("installed")), "version": info.get("version"), "dir": info.get("dir"),
                        "service": info.get("service"), "config": info.get("config"), "config_problem": info.get("config_problem")}
                  if info.get("installed") else None)
    return info


# ------------------------------------------------------------------ user problem reports ("Hilfe" shortcut)
@router.get("/hosts/{hid}/reports")
def host_reports(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    from ..models import UserReport
    from ..services import attachments, helpdesk
    rows = db.scalars(select(UserReport).where(UserReport.host_id == hid).order_by(UserReport.id.desc()).limit(200)).all()
    amap = attachments.map_for([r.id for r in rows])
    return [helpdesk.as_dict(r, amap.get(r.id, [])) for r in rows]


@router.get("/reports")
def all_reports(request: Request, status: str | None = None, db: Session = Depends(get_db), user=Depends(current_user)):
    """Central inbox: user problem reports across all hosts (filtered to the selected customer)."""
    from ..models import UserReport
    from ..services import attachments, helpdesk
    scope = tenancy.selection(request, user)
    q = (select(UserReport, Host).join(Host, Host.id == UserReport.host_id, isouter=True)
         .order_by(UserReport.id.desc()).limit(500))
    if status in ("open", "done"):
        q = q.where(UserReport.status == status)
    rows = db.execute(q).all()
    amap = attachments.map_for([r.id for r, _ in rows])
    out = []
    for r, h in rows:
        cust = h.customer_id if h else r.customer_id          # host-less tickets carry their own customer
        if not tenancy.visible(cust, scope):
            continue
        d = helpdesk.as_dict(r, amap.get(r.id, []))
        d["host"] = h.name if h else None
        d["customer_id"] = cust
        out.append(d)
    return out


class ReportCreateIn(BaseModel):
    host_id: int | None = None
    customer_id: int | None = None          # for a ticket without a host (general request)
    name: str | None = None
    contact: str | None = None
    scope: str = "user"
    short: str
    details: str | None = None
    priority: str = "normal"


@router.post("/reports")
async def create_report(data: ReportCreateIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    """Log a ticket by hand from the web UI (e.g. a phone/e-mail request) – same alarm/notification path as the agent.
    Either tied to a host, or host-less (then optionally scoped to a customer)."""
    from ..services import helpdesk
    if not (data.short or "").strip():
        raise HTTPException(400, "Kurzbeschreibung fehlt")
    allowed = tenancy.allowed(user)
    customer_id = data.customer_id
    if data.host_id:
        host = db.get(Host, data.host_id)
        if not host:
            raise HTTPException(404, "Host nicht gefunden")
        if not tenancy.visible(host.customer_id, allowed):
            raise HTTPException(403, "Kein Zugriff auf diesen Host")
        customer_id = host.customer_id
    else:  # host-less: a customer is required unless the user may see everything
        if customer_id is None and allowed is not None:
            raise HTTPException(400, "Bitte einen Kunden wählen")
        if customer_id is not None and not tenancy.visible(customer_id, allowed):
            raise HTTPException(403, "Kein Zugriff auf diesen Kunden")
    payload = data.model_dump()
    payload["user"] = None                      # manual ticket: no OS account
    payload["name"] = (data.name or "").strip() or f"erfasst von {user.username}"
    payload["customer_id"] = customer_id
    if payload.get("scope") not in helpdesk.MANUAL_SCOPES:  # "system" ist für API-Tickets reserviert
        payload["scope"] = "user"
    r = await helpdesk.create(data.host_id, payload)
    audit(user, "report_created", f"#{r.id}", data.short[:120])
    return helpdesk.as_dict(r)


class ReportDoneIn(BaseModel):
    note: str | None = None


@router.post("/reports/{rid}/done")
async def report_done(rid: int, data: ReportDoneIn, user=Depends(require("operator"))):
    from ..services import helpdesk
    try:
        r = await helpdesk.resolve(rid, user.username, data.note)
    except LookupError:
        raise HTTPException(404, "Meldung nicht gefunden")
    audit(user, "user_report_done", f"#{rid}", data.note)
    return helpdesk.as_dict(r)


def _report_visible_or_404(db: Session, rid: int, user):
    """Load a report and enforce tenancy; 404 if missing or not visible to this user."""
    from ..models import UserReport
    r = db.get(UserReport, rid)
    if not r:
        raise HTTPException(404, "Ticket nicht gefunden")
    cust = r.customer_id
    if r.host_id:
        h = db.get(Host, r.host_id)
        cust = h.customer_id if h else cust
    if not tenancy.visible(cust, tenancy.allowed(user)):
        raise HTTPException(404, "Ticket nicht gefunden")
    return r


@router.post("/reports/{rid}/attachments")
async def upload_report_attachment(rid: int, file: UploadFile = File(...),
                                   db: Session = Depends(get_db), user=Depends(require("operator"))):
    """Bild (Screenshot) an ein Ticket anhängen – aus der Web-UI beim/ nach dem Anlegen."""
    from ..services import attachments
    _report_visible_or_404(db, rid, user)
    data = await file.read(attachments.MAX_BYTES + 1)
    try:
        a = attachments.save(rid, data, file.filename)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    audit(user, "report_attachment_added", f"#{rid}", a["filename"])
    return a


@router.get("/reports/{rid}/attachments/{aid}")
def get_report_attachment(rid: int, aid: int, db: Session = Depends(get_db), user=Depends(current_user)):
    from ..models import ReportAttachment
    from ..services import attachments
    _report_visible_or_404(db, rid, user)
    a = db.get(ReportAttachment, aid)
    if not a or a.report_id != rid:
        raise HTTPException(404, "Anhang nicht gefunden")
    p = attachments.file_path(a)
    if not p.exists():
        raise HTTPException(404, "Datei nicht gefunden")
    return FileResponse(p, media_type=a.content_type, filename=a.filename)


@router.get("/help-settings")
def get_help_settings(_=Depends(require("admin"))):
    from ..services import helpdesk
    return helpdesk.config()


class HelpSettingsIn(BaseModel):
    enabled: bool = True
    name: str = "Hilfe"


@router.put("/help-settings")
async def put_help_settings(data: HelpSettingsIn, user=Depends(require("admin"))):
    from ..security import set_setting
    from ..services import helpdesk
    name = re.sub(r'[\\/:*?"<>|]', "", data.name).strip()[:40] or "Hilfe"
    set_setting("help_shortcut", {"enabled": data.enabled, "name": name})
    audit(user, "help_settings", name, "an" if data.enabled else "aus")
    sent = await helpdesk.push_config()  # connected agents right away, not only on reconnect
    return {"enabled": data.enabled, "name": name, "pushed": sent}
