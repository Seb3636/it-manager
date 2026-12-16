"""RSS/Atom feeds – global (not tenant-bound) subscription list + archived entries."""
import asyncio
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import RssFeed, RssItem
from ..security import audit, require
from ..services import rss

router = APIRouter(prefix="/api", tags=["rss"])


@router.get("/rss/feeds")
def list_feeds(db: Session = Depends(get_db), user=Depends(require("viewer"))):
    counts = dict(db.execute(select(RssItem.feed_id, func.count()).group_by(RssItem.feed_id)).all())
    feeds = db.query(RssFeed).order_by(RssFeed.id).all()
    return [{"id": f.id, "url": f.url, "title": f.title or f.url, "enabled": f.enabled,
             "last_fetch": f.last_fetch, "last_status": f.last_status, "items": counts.get(f.id, 0)}
            for f in feeds]


class FeedIn(BaseModel):
    url: str
    title: str | None = None


@router.post("/rss/feeds")
async def add_feed(data: FeedIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    url = (data.url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise HTTPException(400, "URL muss mit http:// oder https:// beginnen")
    if db.query(RssFeed).filter(RssFeed.url == url).first():
        raise HTTPException(409, "Feed bereits vorhanden")
    f = RssFeed(url=url, title=(data.title or "").strip() or None)
    db.add(f)
    db.commit()
    db.refresh(f)
    audit(user, "rss_feed_add", url)
    asyncio.create_task(rss.refresh_feed(f.id))      # erster Abruf im Hintergrund
    return {"id": f.id}


class FeedPatch(BaseModel):
    title: str | None = None
    enabled: bool | None = None


@router.patch("/rss/feeds/{fid}")
def patch_feed(fid: int, data: FeedPatch, db: Session = Depends(get_db), user=Depends(require("operator"))):
    f = db.get(RssFeed, fid)
    if not f:
        raise HTTPException(404)
    if data.title is not None:
        f.title = data.title.strip() or None
    if data.enabled is not None:
        f.enabled = data.enabled
    db.commit()
    audit(user, "rss_feed_edit", f.url)
    return {"ok": True}


@router.delete("/rss/feeds/{fid}")
def del_feed(fid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    f = db.get(RssFeed, fid)
    if not f:
        raise HTTPException(404)
    db.execute(delete(RssItem).where(RssItem.feed_id == fid))
    db.delete(f)
    db.commit()
    audit(user, "rss_feed_delete", f.url)
    return {"ok": True}


@router.post("/rss/feeds/{fid}/refresh")
async def refresh_one(fid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    if not db.get(RssFeed, fid):
        raise HTTPException(404)
    n = await rss.refresh_feed(fid)
    return {"new": n}


@router.get("/rss/items")
def list_items(feed_id: int | None = None, q: str | None = None, limit: int = 50, offset: int = 0,
               db: Session = Depends(get_db), user=Depends(require("viewer"))):
    stmt = select(RssItem, RssFeed.title).join(RssFeed, RssItem.feed_id == RssFeed.id)
    if feed_id:
        stmt = stmt.where(RssItem.feed_id == feed_id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(RssItem.title.like(like), RssItem.summary.like(like)))
    stmt = (stmt.order_by(func.coalesce(RssItem.published, RssItem.fetched_at).desc())
            .limit(min(max(limit, 1), 200)).offset(max(offset, 0)))
    rows = db.execute(stmt).all()
    return [{"id": it.id, "feed_id": it.feed_id, "feed": ftitle or "", "title": it.title, "link": it.link,
             "summary": it.summary, "author": it.author, "categories": it.categories or [],
             "published": it.published, "fetched_at": it.fetched_at} for it, ftitle in rows]
