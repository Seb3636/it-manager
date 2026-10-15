"""Virtual browser – a per-customer device-web-UI proxy tunneled through a client's agent.

POST /api/webproxy            open a session (customer + vantage client + target URL)
GET  /api/webproxy/clients    vantage clients of a customer (for the switcher)
POST /api/webproxy/{sid}/switch   change the vantage client of a running session
DELETE /api/webproxy/{sid}        close a session
ANY  /api/webproxy/go/{sid}/{path}  the proxied traffic (loaded in the UI's iframe)
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Customer, Host
from ..security import audit, current_user, require
from ..services import tenancy, webproxy

log = logging.getLogger("itm.webproxy")
router = APIRouter(prefix="/api/webproxy", tags=["webproxy"])


class OpenIn(BaseModel):
    customer_id: int
    host_id: int | None = None
    url: str


class SwitchIn(BaseModel):
    host_id: int


def _check_customer(db: Session, request: Request, user, customer_id: int) -> Customer:
    c = db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "Kunde nicht gefunden")
    scope = tenancy.selection(request, user)
    if not tenancy.visible(customer_id, scope):
        raise HTTPException(403, "Kein Zugriff auf diesen Kunden")
    return c


def _check_client(db: Session, customer_id: int, host_id: int) -> Host:
    h = db.get(Host, host_id)
    if not h or h.customer_id != customer_id:
        raise HTTPException(400, "Client gehört nicht zu diesem Kunden")
    if (h.transport or "ssh") != "agent":
        raise HTTPException(400, "Der gewählte Client hat keinen Agent")
    if h.approved is False or h.monitor_only:
        raise HTTPException(400, "Der gewählte Client erlaubt keine Verbindungen")
    if not webproxy.probe_connected(h.id):
        raise HTTPException(409, f"Agent von {h.name} ist nicht verbunden")
    return h


@router.get("/clients")
def clients(customer_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    _check_customer(db, request, user, customer_id)
    return {"clients": webproxy.clients_for(customer_id), "default": webproxy.default_client(customer_id)}


@router.post("")
async def open_session(data: OpenIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    _check_customer(db, request, user, data.customer_id)
    host_id = data.host_id or webproxy.default_client(data.customer_id)
    if host_id:
        h = db.get(Host, host_id)
        if not h or h.customer_id != data.customer_id or (h.transport or "ssh") != "agent" or h.monitor_only:
            host_id = None  # ignore an unusable preferred client; fall back to the customer's other clients
    try:
        s, fell_back = await webproxy.open_reachable(data.customer_id, host_id, data.url,
                                                     getattr(user, "username", None))
    except webproxy.ProxyError as e:
        raise HTTPException(502, str(e)) from e
    used = db.get(Host, s.host_id)
    audit(user, "webproxy_open", f"{used.name} → {s.host}:{s.port}", detail=f"Kunde {data.customer_id}")
    return {"sid": s.sid, "entry": s.entry, "origin": s.origin, "host_id": s.host_id,
            "client_name": used.name if used else None, "fell_back": fell_back,
            "clients": webproxy.clients_for(data.customer_id)}


@router.post("/{sid}/switch")
async def switch_client(sid: str, data: SwitchIn, request: Request, db: Session = Depends(get_db),
                        user=Depends(require("operator"))):
    s = webproxy.get(sid)
    if not s:
        raise HTTPException(404, "Sitzung abgelaufen")
    _check_customer(db, request, user, s.customer_id)
    h = _check_client(db, s.customer_id, data.host_id)
    await webproxy.switch(sid, h.id)
    return {"ok": True, "host_id": h.id, "client_name": h.name}


@router.delete("/{sid}")
async def close_session(sid: str, _=Depends(require("operator"))):
    await webproxy.close(sid)
    return {"ok": True}


@router.api_route("/go/{sid}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
async def proxy(sid: str, path: str, request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    s = webproxy.get(sid)
    if not s:
        raise HTTPException(404, "Sitzung abgelaufen – bitte den virtuellen Browser neu öffnen")
    scope = tenancy.selection(request, user)
    if not tenancy.visible(s.customer_id, scope):
        raise HTTPException(403)
    body = await request.body()
    try:
        status, headers, content = await webproxy.fetch(s, path, request.method, dict(request.headers),
                                                        request.url.query, body)
    except webproxy.ProxyError as e:
        return Response(f"<h3>Verbindungsfehler</h3><p>{e}</p>", status_code=502, media_type="text/html")
    return Response(content=content, status_code=status, headers=dict(headers))
