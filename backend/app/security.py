from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, WebSocket
from sqlalchemy.orm import Session

from .config import SECRET_KEY, SESSION_HOURS
from .db import get_db, session
from .models import AuditLog, Setting, User

COOKIE = "itm_session"
ROLES = {"viewer": 0, "operator": 1, "admin": 2}


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def make_token(data: dict, minutes: int) -> str:
    payload = {**data, "exp": datetime.now(timezone.utc) + timedelta(minutes=minutes)}
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def read_token(token: str, purpose: str) -> dict | None:
    try:
        data = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return data if data.get("purpose") == purpose else None


def session_token(user: User) -> str:
    # "ts" in ms: a session created in the same second as a password change must still be invalidated
    return make_token({"sub": str(user.id), "purpose": "session", "ts": int(datetime.now(timezone.utc).timestamp() * 1000)},
                      SESSION_HOURS * 60)


def session_valid(user: User, data: dict) -> bool:
    """A password change/reset logs out every session issued before it."""
    return not user.pw_changed or data.get("ts", 0) >= int(user.pw_changed.timestamp() * 1000)


def _user_from_token(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    data = read_token(token, "session")
    if not data:
        return None
    user = db.get(User, int(data["sub"]))
    return user if user and user.active and session_valid(user, data) else None


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = _user_from_token(db, request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Nicht angemeldet")
    return user


def ws_user(ws: WebSocket) -> User | None:
    with session() as db:
        return _user_from_token(db, ws.cookies.get(COOKIE))


def require(role: str):
    def dep(user: User = Depends(current_user)) -> User:
        if ROLES.get(user.role, -1) < ROLES[role]:
            raise HTTPException(403, "Keine Berechtigung")
        return user

    return dep


def get_setting(key: str, default=None):
    with session() as db:
        s = db.get(Setting, key)
        return s.value if s and s.value is not None else default


def set_setting(key: str, value):
    with session() as db:
        s = db.get(Setting, key)
        if s:
            s.value = value
        else:
            db.add(Setting(key=key, value=value))
        db.commit()


def audit(user: User | str | None, action: str, target: str | None = None, detail: str | None = None,
          request: Request | None = None):
    name = user.username if isinstance(user, User) else user
    ip = request.client.host if request and request.client else None
    with session() as db:
        db.add(AuditLog(username=name, action=action, target=target, detail=detail, ip=ip))
        db.commit()
