"""Live syslog view for a network device (e.g. Sophos Firewall): read-only tail + WebSocket stream.

The device must be configured to forward its logs to this server (host port 514 → container 5514, UDP/TCP).
Messages are matched to the device by the sender's source IP (the device address, or a stored override).
"""
import ipaddress
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db, session
from ..models import NetworkDevice
from ..security import ROLES, audit, require, ws_user
from ..services import syslog, tenancy

router = APIRouter(prefix="/api", tags=["syslog"])


def _is_ip(v: str | None) -> bool:
    try:
        ipaddress.ip_address((v or "").split("%")[0])
        return True
    except ValueError:
        return False


def _device_ip(d: NetworkDevice) -> str | None:
    """Expected source IP of this device's syslog: the stored override, else its address if that is an IP."""
    override = (d.integration_config or {}).get("syslog_ip")
    if override:
        return override
    return d.address if _is_ip(d.address) else None


def _visible(d: NetworkDevice | None, user) -> NetworkDevice:
    if not d:
        raise HTTPException(404)
    allow = tenancy.allowed(user)
    if allow is not None and d.customer_id not in allow:
        raise HTTPException(403)
    return d


@router.get("/network/devices/{did}/syslog")
def device_syslog(did: int, source: str | None = None, limit: int = 500, log_type: str | None = None,
                  q: str | None = None, max_sev: int | None = None, subtype: str | None = None,
                  db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _visible(db.get(NetworkDevice, did), user)
    ip = source or _device_ip(d)
    lt = log_type if log_type not in (None, "", "—") else None
    st = subtype or None
    return {"port": syslog.ADVERTISED_PORT, "source": ip, "configured": _device_ip(d),
            "sources": syslog.sources(), "types": syslog.types(ip) if ip else [], "device": d.name,
            "subtypes": syslog.subtypes(ip, lt) if ip and lt else [],
            "lines": syslog.tail(ip, min(limit, syslog.MAX_LINES), lt, q, max_sev, st) if ip else []}


class SourceIn(BaseModel):
    source_ip: str | None = None


@router.put("/network/devices/{did}/syslog")
def set_source(did: int, data: SourceIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _visible(db.get(NetworkDevice, did), user)
    ip = (data.source_ip or "").strip() or None
    if ip and not _is_ip(ip):
        raise HTTPException(400, "Keine gültige IP-Adresse")
    cfg = dict(d.integration_config or {})
    if ip:
        cfg["syslog_ip"] = ip
    else:
        cfg.pop("syslog_ip", None)
    d.integration_config = cfg
    db.commit()
    audit(user, "syslog_source_set", d.name, detail=ip or "–")
    return {"configured": _device_ip(d)}


@router.websocket("/network/devices/{did}/syslog/ws")
async def syslog_ws(ws: WebSocket, did: int, source: str | None = None):
    user = ws_user(ws)
    if not user or ROLES.get(user.role, 0) < ROLES["operator"]:
        await ws.close(code=4401)
        return
    with session() as db:
        d = db.get(NetworkDevice, did)
        if not d:
            await ws.close(code=4404)
            return
        allow = tenancy.allowed(user)
        if allow is not None and d.customer_id not in allow:
            await ws.close(code=4401)
            return
        ip = source or _device_ip(d)
    if not ip:
        await ws.close(code=4400)
        return
    await ws.accept()
    q = syslog.subscribe(ip)
    try:
        await ws.send_json({"type": "tail", "lines": syslog.tail(ip, syslog.MAX_LINES)})
        while True:
            rec = await q.get()
            # live records carry ts as epoch seconds; the client expects ISO (same as tail())
            line = {**rec, "ts": datetime.fromtimestamp(rec["ts"], timezone.utc).isoformat()}
            await ws.send_json({"type": "line", "line": line})
    except Exception:  # noqa: BLE001 – client gone
        pass
    finally:
        syslog.unsubscribe(ip, q)
