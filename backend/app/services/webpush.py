"""Web Push (VAPID) to the browsers of IT-Manager users – no third-party service besides the browser's push service."""
import asyncio
import base64
import json
import logging
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from ..crypto import decrypt, encrypt
from ..db import session
from ..models import PushSubscription
from ..security import get_setting, set_setting

log = logging.getLogger("itm.webpush")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def keys() -> tuple[str, str]:
    """(public key for the browser, private key PEM) – generated once."""
    stored = get_setting("vapid")
    if not stored:
        priv = ec.generate_private_key(ec.SECP256R1())
        pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode()
        pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        stored = {"public": _b64(pub), "private": encrypt(pem)}
        set_setting("vapid", stored)
    return stored["public"], decrypt(stored["private"])


def _subject() -> str:
    from .mail import smtp_config
    addr = smtp_config()[0].get("from_addr") or "admin@localhost"
    return f"mailto:{addr}"


def _push(sub: PushSubscription, payload: dict, pem: str) -> int:
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush
    try:
        r = webpush({"endpoint": sub.endpoint, "keys": sub.keys}, json.dumps(payload),
                    vapid_private_key=Vapid.from_pem(pem.encode()),
                    vapid_claims={"sub": _subject()}, ttl=3600,
                    headers={"Urgency": "high" if payload.get("severity") == "critical" else "normal"})
        return r.status_code
    except WebPushException as e:
        return e.response.status_code if e.response is not None else 0


async def send_to_users(user_ids: list[int], payload: dict) -> int:
    """Returns the number of browsers reached; dead subscriptions (404/410) are removed."""
    _, pem = keys()
    with session() as db:
        q = select(PushSubscription)
        if user_ids:
            q = q.where(PushSubscription.user_id.in_(user_ids))
        subs = db.scalars(q).all()
    ok = 0
    for sub in subs:
        code = await asyncio.to_thread(_push, sub, payload, pem)
        with session() as db:
            s = db.get(PushSubscription, sub.id)
            if not s:
                continue
            if code in (404, 410):
                db.delete(s)
            elif 200 <= code < 300:
                s.last_ok = datetime.now(timezone.utc)
                ok += 1
            else:
                log.warning("Web-Push an %s: HTTP %s", sub.endpoint[:60], code)
            db.commit()
    return ok
