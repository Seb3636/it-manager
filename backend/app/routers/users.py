from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import ROLES, audit, hash_password, require
from .auth import user_dict

router = APIRouter(prefix="/api/users", tags=["users"])


class UserIn(BaseModel):
    username: str
    email: str | None = None
    role: str = "viewer"
    password: str | None = None
    active: bool = True
    reset_totp: bool = False


@router.get("")
def list_users(db: Session = Depends(get_db), _=Depends(require("admin"))):
    return [user_dict(u) for u in db.scalars(select(User).order_by(User.username))]


@router.post("")
def create_user(data: UserIn, db: Session = Depends(get_db), admin=Depends(require("admin"))):
    if data.role not in ROLES:
        raise HTTPException(400, "Ungültige Rolle")
    if db.scalar(select(User).where(User.username == data.username)):
        raise HTTPException(400, "Benutzername existiert bereits")
    if not data.password or len(data.password) < 10:
        raise HTTPException(400, "Passwort mit mindestens 10 Zeichen erforderlich")
    u = User(username=data.username, email=data.email, role=data.role, active=data.active,
             password_hash=hash_password(data.password))
    db.add(u)
    db.commit()
    audit(admin, "user_created", u.username)
    return user_dict(u)


@router.put("/{uid}")
def update_user(uid: int, data: UserIn, db: Session = Depends(get_db), admin=Depends(require("admin"))):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404)
    if data.role not in ROLES:
        raise HTTPException(400, "Ungültige Rolle")
    if u.role == "admin" and (data.role != "admin" or not data.active):
        admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active))
        if admins <= 1:
            raise HTTPException(400, "Der letzte Admin kann nicht herabgestuft/deaktiviert werden")
    u.username, u.email, u.role, u.active = data.username, data.email, data.role, data.active
    if data.password:
        if len(data.password) < 10:
            raise HTTPException(400, "Passwort mit mindestens 10 Zeichen erforderlich")
        u.password_hash = hash_password(data.password)
    if data.reset_totp:
        u.totp_enabled, u.totp_secret = False, None
    db.commit()
    audit(admin, "user_updated", u.username)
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
    return {"ok": True}
