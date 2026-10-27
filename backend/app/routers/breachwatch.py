"""Data-breach exposure monitoring: watched e-mails/domains + the free password and catalogue checks."""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..crypto import encrypt
from ..db import get_db
from ..models import BreachWatch
from ..security import audit, require, set_setting
from ..services import breachwatch, tenancy

router = APIRouter(prefix="/api/breachwatch", tags=["breachwatch"])

EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DOMAIN_RX = re.compile(r"^(?=.{1,253}$)([a-z0-9](-?[a-z0-9])*\.)+[a-z]{2,}$", re.I)


class EntryIn(BaseModel):
    kind: str = "email"
    value: str
    label: str | None = None
    customer_id: int | None = None
    interval_hours: int = 0
    alert: bool = True
    enabled: bool = True


class PasswordIn(BaseModel):
    password: str


class KeyIn(BaseModel):
    api_key: str


def _clean(data: EntryIn) -> tuple[str, str]:
    kind = "domain" if data.kind == "domain" else "email"
    value = (data.value or "").strip().lower()
    if kind == "email" and not EMAIL_RX.match(value):
        raise HTTPException(400, "Keine gültige E-Mail-Adresse")
    if kind == "domain" and not DOMAIN_RX.match(value):
        raise HTTPException(400, "Kein gültiger Domainname")
    return kind, value


def _visible(request: Request, user, t: BreachWatch) -> bool:
    return tenancy.visible(t.customer_id, tenancy.selection(request, user))


@router.get("/config")
async def config(user=Depends(require("operator"))):
    """Whether a HIBP key is set (so the UI knows which features are live) + free catalogue size."""
    return {"has_key": bool(breachwatch.api_key()), "catalog": await breachwatch.catalog_stats()}


@router.put("/config")
def set_key(data: KeyIn, user=Depends(require("admin"))):
    key = (data.api_key or "").strip()
    set_setting(breachwatch.SETTING_KEY, encrypt(key) if key else None)
    audit(user, "breachwatch_key", "gesetzt" if key else "entfernt")
    return {"has_key": bool(key)}


@router.post("/password-check")
async def password_check(data: PasswordIn, user=Depends(require("operator"))):
    """Check a password against Pwned Passwords. The password is never stored or logged (only a hash prefix is sent)."""
    audit(user, "breachwatch_password", "Passwort geprüft")  # deliberately records no password material
    try:
        return await breachwatch.check_password(data.password or "")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Dienst nicht erreichbar: {str(e)[:200]}") from e


@router.get("")
def list_entries(request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    names = tenancy.names()
    out = []
    for t in db.query(BreachWatch).order_by(BreachWatch.value).all():
        if _visible(request, user, t):
            out.append(breachwatch.dict_of(t, (names.get(t.customer_id) or {}).get("name") if t.customer_id else None))
    return out


@router.get("/{tid}")
def get_entry(tid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(BreachWatch, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    names = tenancy.names()
    d = breachwatch.dict_of(t, (names.get(t.customer_id) or {}).get("name") if t.customer_id else None)
    d["findings"] = t.last_findings or []
    return d


@router.post("")
def create_entry(data: EntryIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    kind, value = _clean(data)
    payload = data.model_dump()
    payload.update(kind=kind, value=value)
    payload["customer_id"] = tenancy.assign(request, user, data.customer_id)
    t = BreachWatch(**payload)
    db.add(t)
    db.commit()
    audit(user, "breachwatch_create", f"{kind}: {value}")
    return breachwatch.dict_of(t)


@router.put("/{tid}")
def update_entry(tid: int, data: EntryIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(BreachWatch, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    kind, value = _clean(data)
    payload = data.model_dump()
    payload.update(kind=kind, value=value)
    payload["customer_id"] = tenancy.assign(request, user, data.customer_id)
    for k, v in payload.items():
        setattr(t, k, v)
    db.commit()
    audit(user, "breachwatch_update", f"{kind}: {value}")
    return breachwatch.dict_of(t)


@router.delete("/{tid}")
def delete_entry(tid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(BreachWatch, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    val = t.value
    db.delete(t)
    db.commit()
    audit(user, "breachwatch_delete", val)
    return {"ok": True}


@router.post("/{tid}/check")
async def check_now(tid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(BreachWatch, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    audit(user, "breachwatch_run", t.value)
    result = await breachwatch.check_target(tid)
    if result is None:
        raise HTTPException(404, "Nicht gefunden")
    return result
