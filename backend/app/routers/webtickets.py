"""Schreibende Ticket-API für Websites: eine Website schickt per API-Key ein Ticket in den IT-Manager.

Öffentlich (nur Anlegen, kein Lesen):
    POST /api/webtickets   Header 'X-API-Key: <key>' (alternativ 'Authorization: Bearer' oder ?key=)
    Body (JSON): {short|kurzbeschreibung, details, priority|wichtigkeit, name|ansprechpartner, contact|email}

Verwaltung der Keys (nur Admin):
    GET/POST /api/webticket-apis, DELETE /api/webticket-apis/{id}

Der Name der API (z. B. „Website XYZ") landet am Ticket als Herkunft (source) und wird in der Inbox
als „Betroffener Host" / „Betrifft" angezeigt. Die Tickets werden fest dem der API zugeordneten Kunden
zugewiesen.
"""
import base64
import binascii
import hashlib
import logging
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db, session
from ..models import Customer, WebTicketApi
from ..security import audit, require

router = APIRouter(tags=["webtickets"])
log = logging.getLogger("itm.webtickets")

# tolerante Prioritäts-Zuordnung (Websites schicken oft Worte/Zahlen statt high|normal|low)
_PRIO = {
    "high": "high", "hoch": "high", "wichtig": "high", "dringend": "high", "urgent": "high", "critical": "high", "1": "high",
    "normal": "normal", "mittel": "normal", "medium": "normal", "2": "normal",
    "low": "low", "niedrig": "low", "gering": "low", "3": "low",
}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _api_key(request: Request) -> WebTicketApi:
    token = request.headers.get("x-api-key") or request.query_params.get("key") or ""
    auth = request.headers.get("authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:]
    if not token.strip():
        raise HTTPException(401, "API-Key fehlt (Header X-API-Key)")
    with session() as db:
        t = db.scalar(select(WebTicketApi).where(WebTicketApi.token_hash == _hash(token.strip())))
        if not t or not t.enabled:
            raise HTTPException(401, "Ungültiger oder deaktivierter API-Key")
        t.last_used = datetime.now(timezone.utc)
        t.last_ip = request.client.host if request.client else None
        db.commit()
        db.refresh(t)
        db.expunge(t)
        return t


# ------------------------------------------------------------------ öffentliche Ticket-Anlage
class TicketIn(BaseModel):
    short: str | None = None
    kurzbeschreibung: str | None = None  # Alias
    details: str | None = None
    priority: str | None = None
    wichtigkeit: str | None = None       # Alias
    name: str | None = None              # Ansprechpartner
    ansprechpartner: str | None = None   # Alias
    contact: str | None = None           # Kontakt-E-Mail
    email: str | None = None             # Alias
    screenshot: str | None = None        # ein Bild als Base64 (optional mit data:-Präfix)
    screenshots: list | None = None      # mehrere Bilder: Strings (Base64) oder {name?, data}


def _decode_image(val) -> tuple[bytes | None, str | None]:
    """Nimmt einen Base64-String (ggf. data:-URL) oder {name,data} und liefert (bytes, name)."""
    name = None
    if isinstance(val, dict):
        name = (val.get("name") or val.get("filename") or None)
        val = val.get("data") or val.get("base64") or val.get("content")
    if not isinstance(val, str) or not val.strip():
        return None, None
    s = val.strip()
    if s.startswith("data:"):
        s = s.split(",", 1)[-1]
    try:
        return base64.b64decode(s, validate=False), (str(name)[:200] if name else None)
    except (binascii.Error, ValueError):
        return None, None


@router.post("/api/webtickets")
async def create_ticket(data: TicketIn, api=Depends(_api_key)):
    from ..services import attachments, helpdesk
    short = (data.short or data.kurzbeschreibung or "").strip()
    if not short:
        raise HTTPException(400, "Kurzbeschreibung fehlt")
    prio = _PRIO.get((data.priority or data.wichtigkeit or "").strip().lower(), "normal")
    payload = {
        "user": None,
        "name": (data.name or data.ansprechpartner or "").strip() or None,
        "contact": (data.contact or data.email or "").strip() or None,
        "short": short,
        "details": (data.details or "").strip() or None,
        "priority": prio,
        "scope": "system",            # API-Tickets gehören zur Kategorie "einzelnes System"
        "source": api.name,
        "customer_id": api.customer_id,
    }
    try:
        r = await helpdesk.create(None, payload)
    except ValueError as e:  # Rate-Limit
        raise HTTPException(429, str(e)) from e
    # Screenshots anhängen (fehlerhafte Bilder verwerfen das Ticket NICHT – sie werden nur übersprungen)
    images = ([data.screenshot] if data.screenshot else []) + (data.screenshots or [])
    added = 0
    for item in images[:10]:
        raw, name = _decode_image(item)
        if not raw:
            continue
        try:
            attachments.save(r.id, raw, name)
            added += 1
        except ValueError as e:
            log.warning("Screenshot zu Ticket #%s (API %s) verworfen: %s", r.id, api.name, e)
    return {"ok": True, "ticket": r.id, "attachments": added}


# ------------------------------------------------------------------ Verwaltung (Admin-UI)
def _api_dict(t: WebTicketApi) -> dict:
    return {"id": t.id, "name": t.name, "customer_id": t.customer_id, "prefix": t.prefix, "enabled": t.enabled,
            "created_by": t.created_by, "created": t.created, "last_used": t.last_used, "last_ip": t.last_ip}


class ApiIn(BaseModel):
    name: str
    customer_id: int | None = None


@router.get("/api/webticket-apis")
def list_apis(db: Session = Depends(get_db), _=Depends(require("admin"))):
    return [_api_dict(t) for t in db.scalars(select(WebTicketApi).order_by(WebTicketApi.id))]


@router.post("/api/webticket-apis")
def create_api(data: ApiIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    if not data.name.strip():
        raise HTTPException(400, "Name fehlt")
    if data.customer_id is not None and not db.get(Customer, data.customer_id):
        raise HTTPException(404, "Kunde nicht gefunden")
    token = "itw_" + secrets.token_urlsafe(32)
    t = WebTicketApi(name=data.name.strip()[:128], customer_id=data.customer_id, prefix=token[:10],
                     token_hash=_hash(token), created_by=user.username)
    db.add(t)
    db.commit()
    audit(user, "webticket_api_created", t.name)
    return {**_api_dict(t), "token": token}


@router.delete("/api/webticket-apis/{aid}")
def delete_api(aid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = db.get(WebTicketApi, aid)
    if t:
        db.delete(t)
        db.commit()
        audit(user, "webticket_api_deleted", t.name)
    return {"ok": True}
