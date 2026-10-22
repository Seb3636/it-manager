from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Customer, User
from ..security import ROLES, audit, require
from ..services import account, tenancy
from ..ws import hub
from .auth import user_dict

router = APIRouter(prefix="/api/users", tags=["users"])


class UserIn(BaseModel):
    username: str
    email: str | None = None
    role: str = "viewer"
    password: str | None = None
    active: bool = True
    reset_totp: bool = False
    send_invite: bool = False
    customers: list[int] = []  # empty = all customers
    pages: list[str] = []  # empty = full app; e.g. ["webscan"] confines the user to that area


@router.get("")
def list_users(db: Session = Depends(get_db), _=Depends(require("admin"))):
    return [user_dict(u) for u in db.scalars(select(User).order_by(User.username))]


def _check_customers(db: Session, data: UserIn):
    data.customers = sorted(set(data.customers))
    if data.customers and data.role == "admin":
        raise HTTPException(400, "Administratoren sehen immer alle Kunden – Rolle Bearbeiter oder Betrachter wählen")
    if any(not db.get(Customer, c) for c in data.customers):
        raise HTTPException(400, "Unbekannter Kunde")


def _check_pages(data: UserIn):
    data.pages = sorted({p for p in data.pages if p})
    if data.pages and data.role == "admin":
        raise HTTPException(400, "Administratoren haben vollen Zugriff – für einen eingeschränkten Zugang Rolle Bearbeiter wählen")
    if any(p not in tenancy.PAGE_AREAS for p in data.pages):
        raise HTTPException(400, "Unbekannter Bereich")


def _check_mail_possible(u: User, request: Request) -> str:
    if not u.email:
        raise HTTPException(400, "Für den Benutzer ist keine E-Mail-Adresse hinterlegt")
    if not account.smtp_ready():
        raise HTTPException(400, "Kein SMTP-Server eingerichtet (Integrationen → E-Mail)")
    if not account.is_local(u):
        raise HTTPException(400, "SSO-Benutzer verwalten ihr Passwort beim Identity-Provider")
    return account.public_base(request)


@router.post("")
async def create_user(data: UserIn, request: Request, db: Session = Depends(get_db), admin=Depends(require("admin"))):
    if data.role not in ROLES:
        raise HTTPException(400, "Ungültige Rolle")
    _check_customers(db, data)
    _check_pages(data)
    if db.scalar(select(User).where(User.username == data.username)):
        raise HTTPException(400, "Benutzername existiert bereits")
    if data.password and len(data.password) < account.MIN_LENGTH or not data.password and not data.send_invite:
        raise HTTPException(400, f"Passwort mit mindestens {account.MIN_LENGTH} Zeichen oder Einladung per E-Mail erforderlich")
    u = User(username=data.username, email=data.email, role=data.role, active=data.active,
             customers=data.customers, pages=data.pages)
    base = _check_mail_possible(u, request) if data.send_invite else None
    db.add(u)
    db.flush()
    if data.password:
        account.set_password(db, u, data.password)
    db.commit()
    audit(admin, "user_created", u.username)
    tenancy.refresh()
    if data.send_invite:
        try:
            await account.send_link(u, "invite" if not u.password_hash else "admin", base)
        except account.MailError as e:
            raise HTTPException(400, f"Benutzer angelegt, aber Einladung nicht versendet: {e}") from e
        audit(admin, "user_invited", u.username)
    return user_dict(u)


@router.post("/{uid}/send-reset")
async def send_reset(uid: int, request: Request, db: Session = Depends(get_db), admin=Depends(require("admin"))):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404)
    if not u.active:
        raise HTTPException(400, "Benutzer ist deaktiviert")
    base = _check_mail_possible(u, request)
    try:
        await account.send_link(u, "invite" if not u.password_hash else "admin", base)
    except account.MailError as e:
        raise HTTPException(400, f"Versand fehlgeschlagen: {e}") from e
    audit(admin, "password_reset_sent", u.username)
    return {"ok": True, "email": u.email}


@router.put("/{uid}")
async def update_user(uid: int, data: UserIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db),
                      admin=Depends(require("admin"))):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404)
    if data.role not in ROLES:
        raise HTTPException(400, "Ungültige Rolle")
    _check_customers(db, data)
    _check_pages(data)
    if u.id == admin.id and (data.customers or data.pages):
        raise HTTPException(400, "Den eigenen Zugriff nicht einschränken")
    if u.role == "admin" and (data.role != "admin" or not data.active):
        admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active))
        if admins <= 1:
            raise HTTPException(400, "Der letzte Admin kann nicht herabgestuft/deaktiviert werden")
    scope_changed = sorted(u.customers or []) != data.customers or sorted(u.pages or []) != data.pages
    u.username, u.email, u.role, u.active, u.customers, u.pages = (
        data.username, data.email, data.role, data.active, data.customers, data.pages)
    if data.password:
        if len(data.password) < account.MIN_LENGTH:
            raise HTTPException(400, f"Passwort mit mindestens {account.MIN_LENGTH} Zeichen erforderlich")
        account.set_password(db, u, data.password)
        if u.id != admin.id:
            background.add_task(account.notify_changed, u.id, "durch einen Administrator",
                                request.client.host if request.client else None)
    if data.reset_totp:
        u.totp_enabled, u.totp_secret = False, None
    db.commit()
    audit(admin, "user_updated", u.username)
    tenancy.refresh()
    if scope_changed:  # live connection carries the old customer access – the browser reconnects with the new one
        await hub.drop_user(u.id)
    return user_dict(u)


@router.delete("/{uid}")
def delete_user(uid: int, db: Session = Depends(get_db), admin=Depends(require("admin"))):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404)
    if u.id == admin.id:
        raise HTTPException(400, "Eigenen Benutzer nicht löschbar")
    db.delete(u)
    db.commit()
    audit(admin, "user_deleted", u.username)
    tenancy.refresh()
    return {"ok": True}
