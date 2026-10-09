"""Enrollment tokens for registering hosts with the agent installer (limited lifetime and number of hosts)."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import EnrollToken, Host
from ..security import audit, require
from ..services import tenancy
from .agent import _server_url

router = APIRouter(prefix="/api/enroll-tokens", tags=["enroll"])


class TokenIn(BaseModel):
    name: str
    valid_hours: float = 24
    max_uses: int = 1
    tags: list[str] = []
    monitor_only: bool = False
    require_approval: bool = False
    customer_id: int | None = None


def token_dict(t: EnrollToken, db) -> dict:
    now = datetime.now(timezone.utc)
    hosts = db.scalars(select(Host).where(Host.enroll_token_id == t.id).order_by(Host.created)).all()
    state = "widerrufen" if t.revoked else "abgelaufen" if t.expires <= now else "aufgebraucht" if t.uses >= t.max_uses else "aktiv"
    return {"id": t.id, "name": t.name, "prefix": t.prefix, "expires": t.expires, "max_uses": t.max_uses, "uses": t.uses,
            "tags": t.tags or [], "customer_id": t.customer_id, "monitor_only": t.monitor_only, "require_approval": t.require_approval,
            "revoked": t.revoked, "created": t.created, "created_by": t.created_by, "last_used": t.last_used,
            "state": state, "active": state == "aktiv",
            "hosts": [{"id": h.id, "name": h.name, "created": h.created, "approved": h.approved is not False} for h in hosts]}


def commands(request: Request, token: str) -> dict:
    url = _server_url(request)
    return {
        "linux": f"curl -fsSL {url}/api/agent/install.sh | sudo sh -s -- {token}",
        "linux_insecure": f"curl -kfsSL {url}/api/agent/install.sh | sudo sh -s -- {token} --insecure",
        "windows": f"& ([scriptblock]::Create((irm {url}/api/agent/install.ps1))) -Token {token}",
        "windows_insecure": ("[Net.ServicePointManager]::ServerCertificateValidationCallback = {$true}; "
                             f"& ([scriptblock]::Create((irm {url}/api/agent/install.ps1))) -Token {token} -Insecure"),
        "server_url": url, "https": url.startswith("https"),
    }


@router.get("")
def list_tokens(request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    q = tenancy.where(select(EnrollToken).order_by(EnrollToken.id.desc()), EnrollToken, tenancy.selection(request, user))
    return [token_dict(t, db) for t in db.scalars(q).all()]


@router.post("")
def create_token(data: TokenIn, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    if not data.name.strip():
        raise HTTPException(400, "Name fehlt")
    if not 0.05 <= data.valid_hours <= 24 * 90:
        raise HTTPException(400, "Gültigkeit: 3 Minuten bis 90 Tage")
    if not 1 <= data.max_uses <= 1000:
        raise HTTPException(400, "Anzahl Geräte: 1 bis 1000")
    token = "itme_" + secrets.token_urlsafe(24)
    t = EnrollToken(name=data.name.strip(), token_hash=hashlib.sha256(token.encode()).hexdigest(), prefix=token[:10],
                    expires=datetime.now(timezone.utc) + timedelta(hours=data.valid_hours), max_uses=data.max_uses,
                    tags=data.tags, monitor_only=data.monitor_only, require_approval=data.require_approval,
                    created_by=user.username, customer_id=tenancy.assign(request, user, data.customer_id))
    db.add(t)
    db.commit()
    audit(user, "enroll_token_created", t.name, detail=f"{t.max_uses} Gerät(e), gültig {data.valid_hours:g} h")
    # the plain token is only returned once
    return {**token_dict(t, db), "token": token, "commands": commands(request, token)}


@router.post("/{tid}/revoke")
def revoke(tid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = db.get(EnrollToken, tid)
    if not t:
        raise HTTPException(404)
    t.revoked = True
    db.commit()
    audit(user, "enroll_token_revoked", t.name)
    return token_dict(t, db)


@router.delete("/{tid}")
def delete(tid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = db.get(EnrollToken, tid)
    if not t:
        raise HTTPException(404)
    db.delete(t)
    db.commit()
    audit(user, "enroll_token_deleted", t.name)
    return {"ok": True}
