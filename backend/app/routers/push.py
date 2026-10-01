from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import PushSubscription
from ..security import current_user
from ..services import webpush

router = APIRouter(prefix="/api/push", tags=["push"])


class SubIn(BaseModel):
    endpoint: str
    keys: dict = {}


@router.get("/key")
def public_key(_=Depends(current_user)):
    return {"key": webpush.keys()[0]}


@router.get("/subscriptions")
def my_subscriptions(db: Session = Depends(get_db), user=Depends(current_user)):
    return [{"id": s.id, "endpoint": s.endpoint, "agent": s.agent, "created": s.created, "last_ok": s.last_ok}
            for s in db.scalars(select(PushSubscription).where(PushSubscription.user_id == user.id))]


@router.post("/subscribe")
def subscribe(data: SubIn, request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    if not data.endpoint.startswith("https://") or not data.keys.get("p256dh") or not data.keys.get("auth"):
        raise HTTPException(400, "Ungültiges Push-Abonnement")
    s = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == data.endpoint))
    if not s:
        s = PushSubscription(endpoint=data.endpoint)
        db.add(s)
    s.user_id, s.keys = user.id, {"p256dh": data.keys["p256dh"], "auth": data.keys["auth"]}
    s.agent = (request.headers.get("user-agent") or "")[:255]
    db.commit()
    return {"ok": True}


@router.post("/unsubscribe")
def unsubscribe(data: SubIn, db: Session = Depends(get_db), user=Depends(current_user)):
    s = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == data.endpoint,
                                                 PushSubscription.user_id == user.id))
    if s:
        db.delete(s)
        db.commit()
    return {"ok": True}


@router.delete("/subscriptions/{sid}")
def delete_subscription(sid: int, db: Session = Depends(get_db), user=Depends(current_user)):
    s = db.get(PushSubscription, sid)
    if not s or s.user_id != user.id:
        raise HTTPException(404)
    db.delete(s)
    db.commit()
    return {"ok": True}


@router.post("/test")
async def test(user=Depends(current_user)):
    n = await webpush.send_to_users([user.id], {"title": "Test-Benachrichtigung", "body": "Push funktioniert in diesem Browser.",
                                                "url": "/profile", "severity": "info"})
    if not n:
        raise HTTPException(400, "Kein Browser erreicht – Push zuerst aktivieren")
    return {"ok": True, "sent": n}
