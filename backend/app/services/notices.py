"""User notices: a message the admin pushes to a host's agent, shown to the logged-in user as a dialog that must be
acknowledged. Delivery rides the agent channel (t="notice"); the agent replies t="notice_ack" when shown and when the
user clicks OK. Notices that are not yet acknowledged are re-pushed whenever the agent reconnects, so a user who is not
logged in (or whose machine is off) still gets the message later."""
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from ..db import session
from ..models import Host, UserNotice
from ..ws import hub
from . import agentlink

log = logging.getLogger("itm.notices")
SEVERITIES = ("info", "warn", "crit")


def notice_dict(n: UserNotice, host_name: str | None = None) -> dict:
    state = "acknowledged" if n.acknowledged else ("delivered" if n.delivered else "pending")
    if state != "acknowledged" and not agentlink.is_connected(n.host_id):
        state = "offline" if state == "pending" else state
    return {
        "id": n.id, "host_id": n.host_id, "host_name": host_name, "batch": n.batch,
        "title": n.title, "body": n.body, "severity": n.severity,
        "created": n.created, "created_by": n.created_by, "expires": n.expires,
        "delivered": n.delivered, "acknowledged": n.acknowledged, "ack_user": n.ack_user,
        "state": state, "connected": agentlink.is_connected(n.host_id),
    }


async def _send(host_id: int, n: UserNotice) -> bool:
    link = agentlink.links.get(host_id)
    if not link or link.closed:
        return False
    try:
        await link.send(t="notice", id=n.id, title=n.title, body=n.body, severity=n.severity)
        return True
    except Exception:  # noqa: BLE001
        return False


async def push_pending(host_id: int) -> None:
    """On (re)connect: re-send every unacknowledged, unexpired notice for this host."""
    now = datetime.now(timezone.utc)
    with session() as db:
        rows = db.scalars(select(UserNotice).where(UserNotice.host_id == host_id,
                                                    UserNotice.acknowledged.is_(None)).order_by(UserNotice.id)).all()
        pend = [(n.id, n.title, n.body, n.severity) for n in rows if not n.expires or n.expires > now]
    link = agentlink.links.get(host_id)
    for nid, title, body, sev in pend:
        if not link or link.closed:
            break
        try:
            await link.send(t="notice", id=nid, title=title, body=body, severity=sev)
        except Exception:  # noqa: BLE001
            break


async def record_ack(host_id: int, data: dict) -> None:
    """Handle a t="notice_ack" from the agent: state "shown" marks delivered, "acked" marks acknowledged."""
    try:
        nid = int(data.get("id"))
    except (TypeError, ValueError):
        return
    state = str(data.get("state") or "acked")
    user = (str(data.get("user") or "") or None)
    now = datetime.now(timezone.utc)
    pub = None
    with session() as db:
        n = db.get(UserNotice, nid)
        if not n or n.host_id != host_id:
            return
        if state == "shown":
            if not n.delivered:
                n.delivered = now
        else:  # acked
            if not n.delivered:
                n.delivered = now
            n.acknowledged = now
            if user:
                n.ack_user = user[:120]
        db.commit()
        h = db.get(Host, host_id)
        pub = notice_dict(n, h.name if h else None)
    if pub:
        hub.publish("notice", pub)


async def create(host_ids: list[int], title: str, body: str, severity: str, created_by: str | None,
                 batch: str, expires: datetime | None) -> list[dict]:
    """Create one notice per host and push to the connected ones; returns the created notices as dicts."""
    severity = severity if severity in SEVERITIES else "info"
    out = []
    with session() as db:
        hosts = {h.id: h for h in db.scalars(select(Host).where(Host.id.in_(host_ids)))}
        created = []
        for hid in host_ids:
            if hid not in hosts:
                continue
            n = UserNotice(host_id=hid, batch=batch, title=title, body=body, severity=severity,
                           created_by=created_by, expires=expires)
            db.add(n)
            created.append(n)
        db.commit()
        for n in created:
            out.append(notice_dict(n, hosts[n.host_id].name))
    # push to the agents that are online right now (the rest get it on reconnect)
    with session() as db:
        fresh = {n.id: n for n in db.scalars(select(UserNotice).where(UserNotice.batch == batch))}
        for n in fresh.values():
            await _send(n.host_id, n)
    for d in out:
        hub.publish("notice", d)
    return out
