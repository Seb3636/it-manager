"""Virtual browser – a real Chromium rendered in a customer client's network vantage, streamed via guacd.

GET  /api/vbrowser/clients     vantage clients of a customer
POST /api/vbrowser             open a session (customer + vantage client + initial URL) -> {sid, token, ...}
DELETE /api/vbrowser/{sid}     close a session
WS   /api/vbrowser/ws          the Guacamole stream (guacd <-> browser), authenticated by one-time token
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Customer, Host
from ..security import ROLES, audit, require, ws_user
from ..services import probe, tenancy, vbrowser, webproxy

log = logging.getLogger("itm.vbrowser")
router = APIRouter(prefix="/api/vbrowser", tags=["vbrowser"])


class OpenIn(BaseModel):
    customer_id: int
    host_id: int | None = None
    url: str


def _check_customer(db: Session, request: Request, user, customer_id: int) -> Customer:
    c = db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "Kunde nicht gefunden")
    if not tenancy.visible(customer_id, tenancy.selection(request, user)):
        raise HTTPException(403, "Kein Zugriff auf diesen Kunden")
    return c


@router.get("/clients")
def clients(customer_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    _check_customer(db, request, user, customer_id)
    return {"clients": vbrowser.clients_for(customer_id), "default": vbrowser.default_client(customer_id),
            "available": vbrowser.HAVE_BROWSER}


async def _reachable_client(customer_id: int, preferred: int | None, host: str, port: int) -> tuple[int, bool]:
    """Pick a client that can actually reach host:port: the preferred/default first, then the customer's other
    online clients. Returns (host_id, fell_back)."""
    candidates: list[int] = []
    if preferred:
        candidates.append(preferred)
    for c in vbrowser.clients_for(customer_id):
        if c["online"] and c["id"] not in candidates:
            candidates.append(c["id"])
    if not candidates:
        raise HTTPException(409, "Kein online Client für diesen Kunden verfügbar.")
    last = None
    for hid in candidates:
        if not vbrowser.probe_connected(hid):
            continue
        try:
            ok, err = await probe.tcp_check(hid, host, port)
        except Exception as e:  # noqa: BLE001
            last = str(e); continue
        if ok:
            return hid, hid != (preferred or candidates[0])
        last = err
    raise HTTPException(502, webproxy._friendly(last, host))


@router.post("")
async def open_session(data: OpenIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    _check_customer(db, request, user, data.customer_id)
    if not vbrowser.HAVE_BROWSER:
        raise HTTPException(503, "Die Browser-Komponenten sind in diesem Container nicht installiert.")
    scheme, host, port, _ = webproxy._parse(data.url)
    preferred = data.host_id or vbrowser.default_client(data.customer_id)
    if preferred:
        h = db.get(Host, preferred)
        if not h or h.customer_id != data.customer_id or (h.transport or "ssh") != "agent" or h.monitor_only:
            preferred = None
    host_id, fell_back = await _reachable_client(data.customer_id, preferred, host, port)
    try:
        s = await vbrowser.create(data.customer_id, host_id, data.url, getattr(user, "username", None))
    except vbrowser.VBrowserError as e:
        raise HTTPException(502, str(e)) from e
    used = db.get(Host, host_id)
    audit(user, "vbrowser_open", f"{used.name if used else host_id} → {data.url}", detail=f"Kunde {data.customer_id}")
    return {"sid": s.sid, "token": vbrowser.issue_token(user.id, s.sid), "host_id": host_id,
            "client_name": used.name if used else None, "fell_back": fell_back,
            "clients": vbrowser.clients_for(data.customer_id)}


@router.delete("/{sid}")
async def close_session(sid: str, _=Depends(require("operator"))):
    await vbrowser.close(sid)
    return {"ok": True}


@router.websocket("/ws")
async def stream(ws: WebSocket):
    user = ws_user(ws)
    if not user or ROLES.get(user.role, 0) < ROLES["operator"]:
        await ws.close(code=4401)
        return
    sid = ws.query_params.get("sid", "")
    if not vbrowser.take_token(ws.query_params.get("token", ""), user.id, sid):
        await ws.close(code=4403)
        return
    s = vbrowser.get(sid)
    if not s:
        await ws.close(code=4404)
        return
    await ws.accept(subprotocol="guacamole" if "guacamole" in ws.headers.get("sec-websocket-protocol", "") else None)

    def num(k, d, lo, hi):
        try:
            return max(lo, min(hi, int(float(ws.query_params.get(k, d)))))
        except (TypeError, ValueError):
            return d
    width, height, dpi = num("width", 1360, 640, 7680), num("height", 900, 400, 4320), num("dpi", 96, 48, 300)
    s.last = __import__("time").time()
    relay = gw = None
    try:
        relay = await vbrowser.open_local_relay(s.vnc_port)
        gr, gw, parser, pending = await vbrowser.connect_guacd(relay.sockets[0].getsockname()[1], width, height, dpi)
    except Exception as e:  # noqa: BLE001
        await ws.send_text(desktop_err(str(e) or e.__class__.__name__))
        await ws.close()
        if relay:
            relay.close()
        return
    from ..services import desktop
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
                s.last = __import__("time").time()
                if msg.startswith("0.,"):  # tunnel-internal ping – answered here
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
        try:
            gw.close()
        except Exception:  # noqa: BLE001
            pass
        relay.close()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


def desktop_err(msg: str) -> str:
    from ..services import desktop
    return desktop.encode("", desktop.new_uuid()) + desktop.encode("error", msg, "519")
