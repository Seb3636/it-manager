"""Read-only widget API for dashboards like gethomepage.dev (customapi widget).

Auth: header 'X-API-Key: <token>' (or 'Authorization: Bearer <token>', or ?key=<token>).
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db, session
from ..iputil import by_ip
from ..models import AlertEvent, ApiToken, Certificate, Host, JobRun
from ..security import audit, require
from ..services.lego import cert_dict
from ..services.monitor import host_summary

router = APIRouter(tags=["widget"])
_last_touch: dict[int, datetime] = {}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def api_key(request: Request) -> ApiToken:
    token = request.headers.get("x-api-key") or request.query_params.get("key") or ""
    auth = request.headers.get("authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:]
    if not token:
        raise HTTPException(401, "API-Key fehlt (Header X-API-Key)")
    with session() as db:
        t = db.scalar(select(ApiToken).where(ApiToken.token_hash == _hash(token.strip())))
        if not t:
            raise HTTPException(401, "Ungültiger API-Key")
        now = datetime.now(timezone.utc)
        # widgets poll often: only persist last_used once a minute
        if now - _last_touch.get(t.id, datetime.min.replace(tzinfo=timezone.utc)) > timedelta(minutes=1):
            _last_touch[t.id] = now
            t.last_used = now
            t.last_ip = request.client.host if request.client else None
            db.commit()
        return t


# ------------------------------------------------------------------ token management (admin UI)
class TokenIn(BaseModel):
    name: str


def token_dict(t: ApiToken) -> dict:
    return {"id": t.id, "name": t.name, "prefix": t.prefix, "created_by": t.created_by, "created": t.created,
            "last_used": t.last_used, "last_ip": t.last_ip}


@router.get("/api/tokens")
def list_tokens(db: Session = Depends(get_db), _=Depends(require("admin"))):
    return [token_dict(t) for t in db.scalars(select(ApiToken).order_by(ApiToken.id))]


@router.post("/api/tokens")
def create_token(data: TokenIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    if not data.name.strip():
        raise HTTPException(400, "Name fehlt")
    token = "itm_" + secrets.token_urlsafe(32)
    t = ApiToken(name=data.name.strip(), prefix=token[:10], token_hash=_hash(token), created_by=user.username)
    db.add(t)
    db.commit()
    audit(user, "api_token_created", t.name)
    return {**token_dict(t), "token": token}


@router.delete("/api/tokens/{tid}")
def delete_token(tid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = db.get(ApiToken, tid)
    if t:
        db.delete(t)
        db.commit()
        audit(user, "api_token_deleted", t.name)
    return {"ok": True}


# ------------------------------------------------------------------ widget endpoints (flat JSON, easy to map)
def _host_widget(h: Host) -> dict:
    s = host_summary(h)
    return {
        "name": h.name, "status": h.status, "online": h.status == "online",
        "cpu": s["cpu"], "mem": s["mem"], "disk": s["disk"], "load": s["load"],
        "uptime_days": round(s["uptime"] / 86400, 1) if s["uptime"] else None,
        "containers": f'{s["containers_running"]}/{s["containers_total"]}' if s["containers_total"] else "–",
        "containers_running": s["containers_running"], "containers_total": s["containers_total"],
        "updates": s["updates"] or 0, "reboot_required": bool(s["reboot_required"]),
        "failed_services": s["failed_units"], "net_rx": (s["net"] or {}).get("rx"), "net_tx": (s["net"] or {}).get("tx"),
        "os": s["os"], "last_seen": h.last_seen,
    }


@router.get("/api/widget/summary")
def widget_summary(db: Session = Depends(get_db), _=Depends(api_key)):
    hosts = [host_summary(h) for h in db.scalars(select(Host))]
    certs = [cert_dict(c) for c in db.scalars(select(Certificate))]
    days = [c["days_left"] for c in certs if c["days_left"] is not None]
    open_alerts = db.scalars(select(AlertEvent).where(AlertEvent.resolved.is_(None))).all()
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    online = sum(1 for h in hosts if h["status"] == "online")
    return {
        "hosts_online": online, "hosts_total": len(hosts), "hosts_offline": len(hosts) - online,
        "hosts": f"{online}/{len(hosts)}",
        "containers_running": sum(h["containers_running"] for h in hosts),
        "containers_total": sum(h["containers_total"] for h in hosts),
        "containers": f'{sum(h["containers_running"] for h in hosts)}/{sum(h["containers_total"] for h in hosts)}',
        "updates": sum(h["updates"] or 0 for h in hosts),
        "hosts_with_updates": sum(1 for h in hosts if h["updates"]),
        "reboot_required": sum(1 for h in hosts if h["reboot_required"]),
        "alerts": len(open_alerts),
        "alerts_critical": sum(1 for e in open_alerts if e.severity == "critical"),
        "alerts_unacknowledged": sum(1 for e in open_alerts if not e.acknowledged),
        "certs_total": len(certs),
        "certs_expiring": sum(1 for d in days if d < 21),
        "certs_error": sum(1 for c in certs if c["status"] == "error"),
        "cert_min_days": min(days) if days else None,
        **_network_summary(db),
        **_backup_widget(db),
        "jobs_running": db.scalar(select(func.count()).select_from(JobRun).where(JobRun.status == "running")),
        "jobs_failed_24h": db.scalar(select(func.count()).select_from(JobRun).where(
            JobRun.started >= since, JobRun.status.in_(["failed", "partial"]))),
    }


def _backup_widget(db) -> dict:
    from .system import _backup_stats
    b = _backup_stats(db)
    age = (datetime.now(timezone.utc) - b["backup_last_success"]).total_seconds() / 3600 if b["backup_last_success"] else None
    return {"backups": f'{b["backup_ok"]}/{b["backup_jobs"]}', "backups_failed": b["backup_failed"],
            "backup_age_hours": round(age, 1) if age is not None else None}


def _network_summary(db) -> dict:
    from ..models import NetworkDevice
    from ..services.network import device_summary
    devs = [device_summary(d) for d in db.scalars(select(NetworkDevice))]
    snmp_devs = [d for d in devs if d["method"] == "snmp"]
    ping_devs = [d for d in devs if d["method"] == "ping"]
    on = sum(1 for d in devs if d["status"] == "online")
    sw_on = sum(1 for d in snmp_devs if d["status"] == "online")
    return {"devices_online": on, "devices_total": len(devs), "devices": f"{on}/{len(devs)}",
            "devices_offline": len(devs) - on,
            "switches_online": sw_on, "switches_total": len(snmp_devs), "switches": f"{sw_on}/{len(snmp_devs)}",
            "ping_online": sum(1 for d in ping_devs if d["status"] == "online"), "ping_total": len(ping_devs),
            "switch_ports_up": sum(d["ports_up"] for d in snmp_devs),
            "switch_ports_total": sum(d["ports_total"] for d in snmp_devs),
            "switch_watched_down": sum(d["watched_down"] for d in snmp_devs)}


def _device_widget(d) -> dict:
    from ..services.network import device_summary
    s = device_summary(d)
    if s["status"] != "online":
        s["summary"] = "offline"
    elif s["method"] == "ping":
        s["summary"] = f'{s["rtt"]} ms' + (f' · {s["loss"]}% Verlust' if s["loss"] else "")
    else:
        s["summary"] = f'{s["ports_up"]}/{s["ports_total"]} Ports aktiv' + (
            f' · {s["watched_down"]} überwacht down' if s["watched_down"] else "")
    s["online"] = s["status"] == "online"
    s["ports"] = f'{s["ports_up"]}/{s["ports_total"]}' if s["ports_total"] else "–"
    px = s.pop("proxmox", None)
    if px:
        s.update({"cpu": px["cpu"], "mem": px["mem"], "nodes": f'{px["nodes_online"]}/{px["nodes_total"]}',
                  "guests": f'{px["guests_running"]}/{px["guests_total"]}', "vms": px["vms"], "containers": px["containers"],
                  "storage_max": px["storage_max"], "updates": px["updates"], "backups_failed": px["backups_failed"],
                  "pve_version": px["version"]})
        if s["status"] == "online" and px["api_ok"]:
            s["summary"] = f'{px["guests_running"]}/{px["guests_total"]} Gäste · CPU {px["cpu"]}% · RAM {px["mem"]}%'
    ui = s.pop("unifi", None)
    if ui:
        s.update({"unifi_devices": f'{ui["devices_online"]}/{ui["devices_total"]}', "unifi_offline": len(ui["devices_offline"]),
                  "clients": ui["clients"], "firmware_updates": len(ui["firmware_updates"]), "aps": ui["aps"],
                  "unifi_version": ui["version"]})
        if s["status"] == "online" and ui["api_ok"]:
            s["summary"] = f'{ui["devices_online"]}/{ui["devices_total"]} Geräte · {ui["clients"]} Clients'
    fb = s.pop("fritzbox", None)
    if fb:
        s.update({"internet": "verbunden" if fb["connected"] else "getrennt", "external_ip": fb["ipv4"],
                  "download": fb["rate_down"], "upload": fb["rate_up"], "clients": fb["hosts_active"],
                  "fritzos": fb["firmware"], "update": fb["update"]})
        if s["status"] == "online" and fb["api_ok"]:
            s["summary"] = f'Internet {"✓" if fb["connected"] else "✕"} · {fb["hosts_active"]} Geräte aktiv'
    so = s.pop("sophos", None)
    if so:  # flat fields for dashboards (Homepage mappings cannot address nested lists well)
        s.update({"cpu": so["cpu"], "mem": so["mem"], "disk": so["disk"], "firmware": so["firmware"],
                  "live_users": so["live_users"], "license_min_days": so["license_min_days"],
                  "services_down": len(so["services_down"]), "links": f'{so["links_up"]}/{so["links_total"]}',
                  "vpn_down": len(so["vpn_down"]), "ha": so["ha"],
                  "update_available": so["update_available"], "update_version": so["update_version"] or "aktuell"})
        if s["status"] == "online":
            s["summary"] = (f'CPU {so["cpu"]}% · RAM {so["mem"]}%' if so["cpu"] is not None else f'{so["links_up"]}/{so["links_total"]} Links') + (
                f' · {len(so["services_down"])} Dienst(e) aus' if so["services_down"] else "")
    return s


@router.get("/api/widget/devices")
@router.get("/api/widget/switches")
def widget_devices(kind: str | None = None, method: str | None = None, tag: str | None = None,
                   db: Session = Depends(get_db), _=Depends(api_key)):
    from ..models import NetworkDevice
    q = select(NetworkDevice).order_by(NetworkDevice.name)
    items = [_device_widget(d) for d in by_ip(db.scalars(q))
             if (not kind or d.kind == kind) and (not method or d.method == method) and (not tag or tag in (d.tags or []))]
    return {"count": len(items), "online": sum(1 for i in items if i["online"]), "items": items}


@router.get("/api/widget/devices/{ident}")
def widget_device(ident: str, db: Session = Depends(get_db), _=Depends(api_key)):
    from ..models import NetworkDevice
    d = db.get(NetworkDevice, int(ident)) if ident.isdigit() else None
    d = d or db.scalar(select(NetworkDevice).where(func.lower(NetworkDevice.name) == ident.lower()))
    if not d:
        raise HTTPException(404, "Gerät nicht gefunden")
    return _device_widget(d)


@router.get("/api/widget/hosts")
def widget_hosts(db: Session = Depends(get_db), _=Depends(api_key)):
    items = []
    for h in by_ip(db.scalars(select(Host))):
        w = _host_widget(h)
        w["summary"] = ("offline" if not w["online"] else
                        f'CPU {round(w["cpu"] or 0)}% · RAM {round(w["mem"] or 0)}%' + (f' · {w["updates"]} Upd.' if w["updates"] else ""))
        items.append(w)
    return {"count": len(items), "online": sum(1 for i in items if i["online"]), "items": items}


@router.get("/api/widget/hosts/{ident}")
def widget_host(ident: str, db: Session = Depends(get_db), _=Depends(api_key)):
    h = db.get(Host, int(ident)) if ident.isdigit() else None
    h = h or db.scalar(select(Host).where(func.lower(Host.name) == ident.lower()))
    if not h:
        raise HTTPException(404, "Host nicht gefunden")
    return _host_widget(h)


@router.get("/api/widget/certificates")
def widget_certs(db: Session = Depends(get_db), _=Depends(api_key)):
    items = [{"name": c["name"], "domains": ", ".join(c["domains"]), "status": c["status"], "days_left": c["days_left"],
              "expires": c["not_after"], "issuer": c["issuer"],
              "summary": "Fehler" if c["status"] == "error" else f'{c["days_left"]} Tage' if c["days_left"] is not None else "–"}
             for c in sorted((cert_dict(c) for c in db.scalars(select(Certificate))),
                             key=lambda c: c["days_left"] if c["days_left"] is not None else 9999)]
    return {"count": len(items), "items": items}


@router.get("/api/widget/alerts")
def widget_alerts(db: Session = Depends(get_db), _=Depends(api_key)):
    items = [{"message": e.message, "severity": e.severity, "since": e.started, "acknowledged": e.acknowledged}
             for e in db.scalars(select(AlertEvent).where(AlertEvent.resolved.is_(None)).order_by(AlertEvent.id.desc()))]
    return {"count": len(items), "items": items}


@router.get("/api/widget/dashboard")
def widget_dashboard(db: Session = Depends(get_db), _=Depends(api_key)):
    """Vollständige Dashboard-Daten für den Monitoring-Screen (token-authentifiziert, alle Kunden)."""
    from .system import build_dashboard
    return build_dashboard(db, None)
