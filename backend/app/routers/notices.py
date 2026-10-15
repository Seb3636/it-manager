"""User notices – messages pushed to hosts' agents and shown to the logged-in user as a dialog that must be
acknowledged. Separate from /api/notifications (which configures how alerts are delivered by mail)."""
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Host, UserNotice
from ..security import audit, current_user, require
from ..services import notices as svc
from ..services import tenancy

router = APIRouter(prefix="/api/notices", tags=["notices"])


class NoticeIn(BaseModel):
    title: str
    body: str = ""
    severity: str = "info"
    host_ids: list[int] = []
    tags: list[str] = []
    all_hosts: bool = False
    expires_hours: int | None = None


def _targets(db: Session, data: NoticeIn, scope: set[int] | None) -> list[Host]:
    """Resolve which agent hosts a notice goes to (only hosts that can receive commands)."""
    q = select(Host).where(Host.transport == "agent")
    hosts = [h for h in db.scalars(q) if tenancy.visible(h.customer_id, scope)]
    hosts = [h for h in hosts if not h.monitor_only and h.approved is not False]
    if data.all_hosts:
        return hosts
    chosen, tags = [], {t.lower() for t in (data.tags or [])}
    ids = set(data.host_ids or [])
    for h in hosts:
        if h.id in ids or (tags and tags & {str(t).lower() for t in (h.tags or [])}):
            chosen.append(h)
    return chosen


@router.get("")
def list_notices(request: Request, limit: int = 200, db: Session = Depends(get_db), user=Depends(current_user)):
    scope = tenancy.selection(request, user)
    rows = db.scalars(select(UserNotice).order_by(UserNotice.id.desc()).limit(max(1, min(limit, 1000)))).all()
    names = {h.id: (h.name, h.customer_id) for h in db.scalars(select(Host))}
    out = []
    for n in rows:
        name, cid = names.get(n.host_id, (None, None))
        if not tenancy.visible(cid, scope):
            continue
        out.append(svc.notice_dict(n, name))
    return out


@router.post("")
async def send_notice(data: NoticeIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    title = (data.title or "").strip()
    if not title:
        raise HTTPException(400, "Titel fehlt")
    if (data.severity or "info") not in svc.SEVERITIES:
        raise HTTPException(400, "Ungültige Dringlichkeit")
    scope = tenancy.selection(request, user)
    hosts = _targets(db, data, scope)
    if not hosts:
        raise HTTPException(400, "Keine passenden Hosts mit Agent gefunden")
    expires = None
    if data.expires_hours and data.expires_hours > 0:
        expires = datetime.now(timezone.utc) + timedelta(hours=int(data.expires_hours))
    batch = secrets.token_hex(8)
    created = await svc.create([h.id for h in hosts], title, (data.body or "").strip(),
                               data.severity or "info", getattr(user, "username", None), batch, expires)
    audit(user, "notice_sent", f"{len(created)} Host(s)", detail=f"„{title[:80]}“")
    return {"batch": batch, "count": len(created), "notices": created}


@router.delete("/batch/{batch}")
def delete_batch(batch: str, db: Session = Depends(get_db), user=Depends(require("operator"))):
    rows = db.scalars(select(UserNotice).where(UserNotice.batch == batch)).all()
    for n in rows:
        db.delete(n)
    db.commit()
    audit(user, "notice_deleted", f"Serie {batch}", detail=f"{len(rows)} Eintrag/Einträge")
    return {"deleted": len(rows)}


@router.delete("/{nid}")
def delete_notice(nid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    n = db.get(UserNotice, nid)
    if not n:
        raise HTTPException(404, "Mitteilung nicht gefunden")
    db.delete(n)
    db.commit()
    return {"deleted": 1}
