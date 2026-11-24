"""Host monitoring: agent ingest, agentless SSH polling, offline detection, agent install."""
import asyncio
import hashlib
import json
import logging
import secrets
import shlex
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from ..config import AGENT_FILE, METRIC_RETENTION_DAYS
from ..db import session
from ..models import Host, Metric
from ..sshutil import SSHError, connect, run
from ..ws import hub
from . import alerts

log = logging.getLogger("itm.monitor")
AGENT_INTERVAL = 10
SSH_INTERVAL = 30
_polling: set[int] = set()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def self_host_id() -> int | None:
    """Host that runs this IT-Manager container: its docker list contains our own container id (= $HOSTNAME).
    Remembered, because the id changes when the container is recreated."""
    import socket
    from ..security import get_setting, set_setting
    me = socket.gethostname()[:12]
    with session() as db:
        for h in db.scalars(select(Host)).all():
            for c in ((h.snapshot or {}).get("docker") or {}).get("containers") or []:
                if c.get("id") == me:
                    if get_setting("self_host_id") != h.id:
                        set_setting("self_host_id", h.id)
                    return h.id
    return get_setting("self_host_id")


def _pve_summary(host_id: int) -> dict | None:
    from ..models import NetworkDevice
    from .network import proxmox_summary
    with session() as db:
        d = db.scalar(select(NetworkDevice).where(NetworkDevice.host_id == host_id, NetworkDevice.integration == "proxmox"))
        if not d:
            return None
        s = proxmox_summary(d)
        return {"device_id": d.id, "api_ok": s["api_ok"], "guests_running": s["guests_running"], "guests_total": s["guests_total"]}


def _linked(host_id: int) -> list[dict]:
    """Integrations that run on this host (shown as tabs there)."""
    from ..models import NetworkDevice
    with session() as db:
        devs = db.scalars(select(NetworkDevice).where(NetworkDevice.host_id == host_id).order_by(NetworkDevice.id)).all()
        out = []
        for d in devs:
            label = {"proxmox": "Proxmox", "unifi": "UniFi"}.get(d.integration or "", d.name)
            if d.integration == "unifi":
                site = ((((d.snapshot or {}).get("unifi") or {}).get("api") or {}).get("site") or {}).get("name")
                label = f"UniFi{' · ' + site if site else ''}"
            out.append({"device_id": d.id, "integration": d.integration, "label": label})
        return out


def _agent_connected(host_id: int) -> bool:
    from .agentlink import is_connected
    return is_connected(host_id)


def _hv_summary(h: Host) -> dict | None:
    hv = h.hyperv or {}
    if not hv.get("installed"):
        return None
    vms = ((hv.get("data") or {}).get("vms")) or []
    return {"installed": True, "vms": len(vms), "running": sum(1 for v in vms if v.get("state") == "Running"),
            "error": hv.get("error")}


def host_kind(h: Host) -> str:
    """server | client. Explicit override wins; otherwise detect from OS (Windows client editions = client)."""
    if h.kind in ("server", "client"):
        return h.kind
    os = ((h.snapshot or {}).get("os") or "").lower()
    if (h.platform or "linux") == "windows":
        # Windows Server editions say "Server"; 10/11 and friends are clients
        return "server" if "server" in os else "client"
    return "server"  # Linux/unknown default to server (conservative: still alarms when offline)


def alert_offline_effective(h: Host) -> bool:
    """Whether an offline host should raise an alarm. Explicit flag wins; otherwise servers alarm, clients do not."""
    if h.alert_offline is not None:
        return h.alert_offline
    return host_kind(h) == "server"


def host_summary(h: Host) -> dict:
    s = h.snapshot or {}
    disks = s.get("disks") or []
    containers = (s.get("docker") or {}).get("containers") or []
    return {
        "id": h.id, "name": h.name, "subtitle": h.subtitle, "address": h.address, "status": h.status, "tags": h.tags or [], "customer_id": h.customer_id,
        "monitor_mode": h.monitor_mode, "last_seen": h.last_seen, "last_error": h.last_error,
        "platform": h.platform or "linux", "transport": h.transport or "ssh",
        "agent_connected": _agent_connected(h.id), "proxmox": _pve_summary(h.id), "linked": _linked(h.id),
        "desktop": {"enabled": bool((h.desktop or {}).get("enabled")), "protocol": (h.desktop or {}).get("protocol"),
                    "assist": bool(((h.desktop or {}).get("assist") or {}).get("installed"))},
        "hyperv": _hv_summary(h), "approved": h.approved is not False, "monitor_only": bool(h.monitor_only),
        "kind": host_kind(h), "alert_offline": alert_offline_effective(h),
        "os": s.get("os"), "cpu": s.get("cpu"), "mem": (s.get("mem") or {}).get("percent"),
        "disk": max((d["percent"] for d in disks), default=None), "load": (s.get("load") or [None])[0],
        "uptime": s.get("uptime"), "net": s.get("net"),
        "users": [u["name"] for u in _user_list(s) or []] if s.get("users") is not None else None,
        "last_user": s.get("last_user"),
        "containers_total": len(containers),
        "containers_running": sum(1 for c in containers if c["state"] == "running"),
        "failed_units": len(s.get("failed_units") or []),
        "updates": (s.get("updates") or {}).get("count"),
        "reboot_required": (s.get("updates") or {}).get("reboot_required"),
    }


def _mark_first_seen(upd: dict | None, prev: dict | None, now: datetime):
    """Remember when each pending version was first reported („verfügbar seit“)."""
    items = (upd or {}).get("items")
    if not items:
        return
    seen = {f'{i["name"]}={i["new"]}': i.get("seen") for i in (prev or {}).get("items") or [] if i.get("seen")}
    ts = int(now.timestamp())
    for i in items:
        i["seen"] = seen.get(f'{i["name"]}={i["new"]}') or ts


def _user_list(snap: dict) -> list[dict] | None:
    u = snap.get("users")
    if u is None:
        return None  # agent too old to report logins
    return [x for x in (u if isinstance(u, list) else [u]) if isinstance(x, dict) and x.get("name")]


def _track_last_user(snap: dict, prev: dict, now: datetime):
    """last_user = {name, ts}: while someone is logged in it follows them (ts = now), afterwards it stays. The agent's
    own hint (wtmp / LogonUI) only fills in when the IT-Manager has not seen a login itself or the hint is newer."""
    users, known, hint = _user_list(snap), prev.get("last_user"), snap.get("last_user")
    if users:
        snap["last_user"] = {"name": users[0]["name"], "ts": now.timestamp()}
    elif hint and hint.get("name") and (not known or (hint.get("ts") or 0) > (known.get("ts") or 0) + 60):
        snap["last_user"] = {"name": hint["name"], "ts": hint.get("ts")}
    else:
        snap["last_user"] = known


def _primary_ip(snap: dict) -> str | None:
    """Best current IPv4 from the reported adapters: prefer an up adapter that has a default gateway."""
    nics = snap.get("nics")
    if isinstance(nics, dict):
        nics = [nics]
    if not isinstance(nics, list):
        return None

    def v4(n):
        ips = n.get("ips")
        ips = [ips] if isinstance(ips, str) else (ips if isinstance(ips, list) else [])
        return [ip for ip in ips if ip and ":" not in ip and not ip.startswith("169.254.") and ip != "127.0.0.1"]

    for want_gw in (True, False):
        for n in nics:
            if n.get("up") and (n.get("gateway") if want_gw else True):
                got = v4(n)
                if got:
                    return got[0]
    for n in nics:  # last resort: any adapter with a routable v4, even if reported down
        got = v4(n)
        if got:
            return got[0]
    return None


async def ingest(host_id: int, snap: dict, via: str):
    now = datetime.now(timezone.utc)
    snap["received"] = now.isoformat()
    snap["via"] = via
    with session() as db:
        h = db.get(Host, host_id)
        if not h:
            return
        prev = h.snapshot or {}
        # agent only refreshes update info hourly; keep last known value when missing
        if not snap.get("updates") and prev.get("updates"):
            snap["updates"] = prev["updates"]
        _mark_first_seen(snap.get("updates"), prev.get("updates"), now)
        _track_last_user(snap, prev, now)
        g = snap.get("gpus")
        if isinstance(g, dict):  # PowerShell turns a one-element list into an object (and an empty one into {})
            snap["gpus"] = [g] if g.get("name") else []
        h.snapshot = snap
        came_online = h.status != "online"
        was_offline = h.status == "offline"
        h.status = "online"
        h.last_seen = now
        h.last_error = None
        if was_offline:  # recovered after a real outage – remember it for flapping detection (keep last 24 h)
            cutoff = (now - timedelta(hours=24)).isoformat()
            h.flaps = [t for t in (h.flaps or []) if t >= cutoff][-99:] + [now.isoformat()]
        if snap.get("agent_version") and via == "agent":
            h.agent_version = snap["agent_version"]
        # agent hosts: keep the address current (the agent dials out, so address is informational, not a target).
        # DHCP machines change IP – follow it instead of showing the stale value from registration.
        if (h.transport or "ssh") == "agent":
            ip = _primary_ip(snap)
            if ip and ip != h.address:
                h.address = ip
        mem = snap.get("mem") or {}
        disks = snap.get("disks") or []
        gpu_utils = [g["util"] for g in (snap.get("gpus") or [])
                     if isinstance(g, dict) and g.get("util") is not None]
        db.add(Metric(host_id=h.id, ts=now, cpu=snap.get("cpu"), mem=mem.get("percent"),
                      disk=max((d["percent"] for d in disks), default=None),
                      gpu=max(gpu_utils) if gpu_utils else None,
                      load1=(snap.get("load") or [None])[0],
                      rx=(snap.get("net") or {}).get("rx"), tx=(snap.get("net") or {}).get("tx")))
        db.commit()
        summary = host_summary(h)
    hub.publish("host", summary)
    if came_online:
        from .runner import host_came_online
        host_came_online(host_id)
    await alerts.evaluate_host(host_id)


async def poll_ssh(host: Host):
    if host.id in _polling:
        return
    _polling.add(host.id)
    try:
        conn = await connect(host, timeout=10)
        try:
            platform = host.platform or "linux"
            if platform == "auto":
                from . import windows
                platform = await windows.detect_platform(conn)
                with session() as db:
                    h = db.get(Host, host.id)
                    h.platform = platform
                    db.commit()
                host.platform = platform
            if platform == "windows":
                from . import windows
                snap = await windows.collect(host, conn)
            else:
                r = await asyncio.wait_for(conn.run("python3 - --once", input=AGENT_FILE.read_text(), check=False), 60)
                if r.exit_status != 0:
                    raise SSHError(f"Agent-Snapshot fehlgeschlagen (python3 vorhanden?): {str(r.stderr)[-300:]}")
                snap = json.loads(str(r.stdout))
        finally:
            conn.close()
        await ingest(host.id, snap, "ssh")
    except Exception as e:  # noqa: BLE001
        await mark_offline(host.id, str(e))
    finally:
        _polling.discard(host.id)


async def mark_offline(host_id: int, error: str | None):
    with session() as db:
        h = db.get(Host, host_id)
        if not h:
            return
        changed = h.status != "offline"
        h.status = "offline"
        h.last_error = error
        db.commit()
        summary = host_summary(h)
    if changed:
        hub.publish("host", summary)
    await alerts.evaluate_host(host_id)


async def poll_all_ssh():
    with session() as db:
        hosts = db.scalars(select(Host).where(Host.monitor_mode == "ssh")).all()
    await asyncio.gather(*(poll_ssh(h) for h in hosts))


UPDATE_GRACE = 600  # seconds an agent may be silent while it replaces itself with a newer version


def _latest_agent(h: Host) -> str | None:
    from . import windows
    if (h.platform or "linux") == "windows":
        return windows.service_version() if (h.snapshot or {}).get("agent") == "service" else windows.agent_version()
    import re
    m = re.search(r'^VERSION = "([^"]+)"', AGENT_FILE.read_text(), re.M)
    return m.group(1) if m else None


async def check_agent_timeouts():
    """No report for 40 s = offline. An agent that is older than the server's copy is (most likely) just updating
    itself and restarting – it gets UPDATE_GRACE before it counts as offline, so a rollout sends no alert flood."""
    now = datetime.now(timezone.utc)

    def allowed(h: Host) -> int:
        if h.agent_version and h.agent_version != _latest_agent(h):
            return UPDATE_GRACE
        # channel up but no report yet: a freshly (re)started agent announces itself (and its new version) first
        return AGENT_INTERVAL * 12 if _agent_connected(h.id) else AGENT_INTERVAL * 4

    with session() as db:
        stale = db.scalars(select(Host).where(Host.monitor_mode == "agent", Host.status != "offline")).all()
        ids = [h.id for h in stale if not h.last_seen or h.last_seen < now - timedelta(seconds=allowed(h))]
    for hid in ids:
        await mark_offline(hid, "Agent meldet sich nicht")


def prune_metrics():
    limit = datetime.now(timezone.utc) - timedelta(days=METRIC_RETENTION_DAYS)
    with session() as db:
        db.execute(delete(Metric).where(Metric.ts < limit))
        db.commit()


UNIT = """[Unit]
Description=IT-Manager Monitoring Agent
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/bin/python3 /usr/local/bin/itm-agent.py -c /etc/itm-agent.conf
Restart=always
RestartSec=10
Nice=10

[Install]
WantedBy=multi-user.target
"""


async def install_agent(host: Host, server_url: str, verify_tls: bool = True) -> str:
    token = secrets.token_urlsafe(32)
    if (host.platform or "linux") == "auto":
        from . import windows
        conn = await connect(host)
        try:
            host.platform = await windows.detect_platform(conn)
        finally:
            conn.close()
        with session() as db:
            db.get(Host, host.id).platform = host.platform
            db.commit()
    if (host.platform or "linux") == "windows":
        from . import windows
        out = await windows.install_agent(host, {"url": server_url, "token": token, "interval": AGENT_INTERVAL,
                                                 "verify_tls": verify_tls})
        with session() as db:
            h = db.get(Host, host.id)
            h.agent_token_hash = token_hash(token)
            h.monitor_mode = "agent"
            db.commit()
        return out
    cfg = json.dumps({"url": server_url, "token": token, "interval": AGENT_INTERVAL, "verify_tls": verify_tls})
    agent_src = AGENT_FILE.read_text()
    script = f"""set -e
command -v python3 >/dev/null || {{ echo "python3 fehlt auf dem Host" >&2; exit 1; }}
cat > /usr/local/bin/itm-agent.py <<'ITM_AGENT_EOF'
{agent_src}
ITM_AGENT_EOF
chmod 755 /usr/local/bin/itm-agent.py
umask 077
printf '%s' {shlex.quote(cfg)} > /etc/itm-agent.conf
cat > /etc/systemd/system/itm-agent.service <<'ITM_UNIT_EOF'
{UNIT}ITM_UNIT_EOF
systemctl daemon-reload
systemctl enable itm-agent >/dev/null 2>&1
systemctl restart itm-agent
echo installed
"""
    from ..sshutil import run_script
    r = await run_script(host, script, "sh", sudo=True, timeout=120)
    if not r.ok:
        raise SSHError(f"Installation fehlgeschlagen: {r.stderr or r.stdout}")
    with session() as db:
        h = db.get(Host, host.id)
        h.agent_token_hash = token_hash(token)
        h.monitor_mode = "agent"
        db.commit()
    return r.stdout


async def uninstall_agent(host: Host) -> str:
    if (host.platform or "linux") == "windows":
        from . import windows
        out = await windows.uninstall_agent(host)
        with session() as db:
            h = db.get(Host, host.id)
            h.agent_token_hash = None
            h.monitor_mode = "ssh"
            db.commit()
        return out
    r = await run(host, "systemctl disable --now itm-agent 2>/dev/null; rm -f /etc/systemd/system/itm-agent.service "
                        "/usr/local/bin/itm-agent.py /etc/itm-agent.conf; systemctl daemon-reload; echo removed",
                  sudo=True)
    with session() as db:
        h = db.get(Host, host.id)
        h.agent_token_hash = None
        h.monitor_mode = "ssh"
        db.commit()
    return r.stdout + r.stderr
