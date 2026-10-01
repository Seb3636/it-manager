import io
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import DATA_DIR, LEGO_DIR
from ..crypto import decrypt_json, encrypt_json
from ..db import get_db
from ..models import AlertEvent, AuditLog, Certificate, Host, Job, JobRun
from ..security import audit, current_user, get_setting, require, set_setting, ws_user
from ..services.lego import DEFAULT_RESOLVERS, cert_dict
from ..services.monitor import host_summary
from ..ws import hub
from .alerts import event_target

router = APIRouter(prefix="/api", tags=["system"])

PUBLIC_SETTINGS = ["public_url", "agent_server_url", "agent_verify_tls", "acme_email", "dns_resolvers"]


@router.get("/settings")
def get_settings(_=Depends(require("admin"))):
    oidc = get_setting("oidc") or {}
    eab = get_setting("acme_eab") or {}
    return {**{k: get_setting(k) for k in PUBLIC_SETTINGS}, "oidc": oidc, "dns_resolvers_default": DEFAULT_RESOLVERS,
            "oidc_secret_set": bool(decrypt_json(get_setting("oidc_secret")).get("client_secret")),
            "acme_eab": {k: {"kid": v.get("kid"), "hmac_set": bool(v.get("hmac"))} for k, v in eab.items()}}


class SettingsIn(BaseModel):
    public_url: str | None = None
    agent_server_url: str | None = None
    agent_verify_tls: bool = True
    acme_email: str | None = None
    dns_resolvers: str | None = None
    oidc: dict = {}
    oidc_client_secret: str | None = None
    acme_eab: dict = {}


@router.put("/settings")
def put_settings(data: SettingsIn, user=Depends(require("admin"))):
    sent = data.model_fields_set  # only touch what the page sent (sub-pages send parts)
    for k in PUBLIC_SETTINGS:
        if k in sent:
            set_setting(k, getattr(data, k))
    if "oidc" in sent:
        set_setting("oidc", data.oidc)
    if data.oidc_client_secret:
        set_setting("oidc_secret", encrypt_json({"client_secret": data.oidc_client_secret}))
    eab = get_setting("acme_eab") or {}
    for server, v in (data.acme_eab or {}).items():
        cur = eab.get(server, {})
        cur["kid"] = v.get("kid") or ""
        if v.get("hmac"):
            cur["hmac"] = v["hmac"]
        eab[server] = cur
    set_setting("acme_eab", eab)
    audit(user, "settings_updated")
    return get_settings(user)


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), _=Depends(current_user)):
    hosts = [host_summary(h) for h in db.scalars(select(Host).order_by(Host.name))]
    certs = [cert_dict(c) for c in db.scalars(select(Certificate).order_by(Certificate.not_after))]
    events = db.scalars(select(AlertEvent).where(AlertEvent.resolved.is_(None)).order_by(AlertEvent.id.desc())).all()
    runs = db.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(10)).all()
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    failed_runs = db.scalar(select(func.count()).select_from(JobRun).where(JobRun.started >= since,
                                                                           JobRun.status.in_(["failed", "partial"])))
    from ..models import NetworkDevice
    from ..services.network import device_summary
    devices = [device_summary(d) for d in db.scalars(select(NetworkDevice).order_by(NetworkDevice.name))]
    return {
        "hosts": hosts,
        "devices": devices,
        "certs": certs,
        "alerts": [{"id": e.id, "message": e.message, "severity": e.severity, "started": e.started,
                    "acknowledged": e.acknowledged, "target": event_target(e.key)} for e in events],
        "runs": [{"id": r.id, "title": r.title, "status": r.status, "started": r.started, "triggered_by": r.triggered_by}
                 for r in runs],
        "stats": {
            "hosts_total": len(hosts), "hosts_online": sum(1 for h in hosts if h["status"] == "online"),
            "containers": sum(h["containers_total"] for h in hosts),
            "containers_running": sum(h["containers_running"] for h in hosts),
            "updates": sum(h["updates"] or 0 for h in hosts),
            "certs_total": len(certs),
            "certs_expiring": sum(1 for c in certs if c["days_left"] is not None and c["days_left"] < 21),
            "jobs": db.scalar(select(func.count()).select_from(Job)),
            "failed_runs_24h": failed_runs,
            "devices_total": len(devices), "devices_online": sum(1 for d in devices if d["status"] == "online"),
            **_backup_stats(db),
        },
    }


def _backup_stats(db) -> dict:
    from ..models import BackupJob
    jobs = db.scalars(select(BackupJob).where(BackupJob.enabled)).all()
    last_ok = max((j.last_run for j in jobs if j.last_status == "success" and j.last_run), default=None)
    return {"backup_jobs": len(jobs), "backup_ok": sum(1 for j in jobs if j.last_status == "success"),
            "backup_failed": sum(1 for j in jobs if j.last_status == "failed"),
            "backup_never": sum(1 for j in jobs if not j.last_status), "backup_last_success": last_ok}


@router.get("/audit")
def audit_log(limit: int = 300, db: Session = Depends(get_db), _=Depends(require("admin"))):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 2000)))
    return [{"id": a.id, "ts": a.ts, "username": a.username, "action": a.action, "target": a.target,
             "detail": a.detail, "ip": a.ip} for a in rows]


@router.get("/backup")
def backup(user=Depends(require("admin"))):
    """Consistent snapshot of the database plus lego data (accounts, certs) as tar.gz."""
    audit(user, "backup_downloaded")
    buf = io.BytesIO()
    with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
        src = sqlite3.connect(DATA_DIR / "itm.db")
        dst = sqlite3.connect(tmp.name)
        src.backup(dst)
        dst.close()
        src.close()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            tar.add(tmp.name, arcname="itm.db")
            if LEGO_DIR.exists():
                tar.add(LEGO_DIR, arcname="lego")
            sk = DATA_DIR / ".secret_key"
            if sk.exists():
                tar.add(sk, arcname=".secret_key")
    name = f"it-manager-backup-{datetime.now():%Y%m%d-%H%M}.tar.gz"
    return Response(buf.getvalue(), media_type="application/gzip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.websocket("/ws")
async def websocket(ws: WebSocket):
    if not ws_user(ws):
        await ws.close(code=4401)
        return
    await hub.connect(ws)
    try:
        while True:
            # browser heartbeat: keeps reverse proxies from closing idle connections, lets both sides detect dead ones
            if await ws.receive_text() == "ping":
                await ws.send_text('{"event":"pong","data":null}')
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(ws)
