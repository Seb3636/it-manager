"""RSS/Atom feeds – global (not tenant-bound) subscription list + archived entries."""
import asyncio
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, insert, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Host, NetworkDevice, RssFeed, RssHit, RssItem, RssKeyword, RssRead, User, utcnow
from ..security import audit, require
from ..services import rss, tenancy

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


NOTIFY = {"all", "new", "update", "off"}


def _keyword_term(db: Session, term: str) -> str:
    term = " ".join((term or "").split())[:120]
    if len(term.replace("*", "").strip()) < 2:
        raise HTTPException(400, "Begriff muss mindestens zwei Zeichen haben")
    if any(k.term.lower() == term.lower() for k in db.scalars(select(RssKeyword))):
        raise HTTPException(409, "Begriff bereits vorhanden")
    return term


@router.get("/rss/keywords")
def list_keywords(db: Session = Depends(get_db), user=Depends(require("viewer"))):
    counts = dict(db.execute(select(RssHit.keyword_id, func.count()).group_by(RssHit.keyword_id)).all())
    rows = db.scalars(select(RssKeyword).order_by(func.lower(RssKeyword.term)))
    return [{"id": k.id, "term": k.term, "notify": k.notify, "hits": counts.get(k.id, 0)} for k in rows]


@router.get("/rss/keywords/suggestions")
def keyword_suggestions(db: Session = Depends(get_db), user=Depends(require("operator"))):
    """Begriffe zu den Systemen, die auf den verwalteten Hosts und Netzwerkgeräten im Einsatz sind."""
    scope = tenancy.allowed(user)
    return rss.suggestions(db.scalars(tenancy.where(select(Host), Host, scope)),
                           db.scalars(tenancy.where(select(NetworkDevice), NetworkDevice, scope)),
                           list(db.scalars(select(RssKeyword.term))))


class KeywordIn(BaseModel):
    term: str
    notify: str = "all"


@router.post("/rss/keywords")
def add_keyword(data: KeywordIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    if data.notify not in NOTIFY:
        raise HTTPException(400, "Unbekannte Meldeart")
    k = RssKeyword(term=_keyword_term(db, data.term), notify=data.notify)
    db.add(k)
    db.commit()
    audit(user, "rss_keyword_add", k.term)
    return {"id": k.id, "hits": rss.scan_keyword(k.id)}      # Archiv markieren, ohne zu benachrichtigen


class KeywordPatch(BaseModel):
    notify: str


@router.patch("/rss/keywords/{kid}")
def patch_keyword(kid: int, data: KeywordPatch, db: Session = Depends(get_db), user=Depends(require("operator"))):
    k = db.get(RssKeyword, kid)
    if not k:
        raise HTTPException(404)
    if data.notify not in NOTIFY:
        raise HTTPException(400, "Unbekannte Meldeart")
    k.notify = data.notify
    db.commit()
    audit(user, "rss_keyword_edit", k.term)
    return {"ok": True}


@router.delete("/rss/keywords/{kid}")
def del_keyword(kid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    k = db.get(RssKeyword, kid)
    if not k:
        raise HTTPException(404)
    term = k.term
    db.delete(k)
    db.commit()
    audit(user, "rss_keyword_delete", term)
    return {"ok": True}


def _read_until(db: Session, user: User) -> datetime:
    """Entries fetched up to this date count as read. First use: only the last day is new, not the whole archive."""
    if user.rss_read_until is None:
        user.rss_read_until = utcnow() - timedelta(days=1)
        db.commit()
    return user.rss_read_until


def _unread(db: Session, user: User):
    return (RssItem.fetched_at > _read_until(db, user),
            RssItem.id.not_in(select(RssRead.item_id).where(RssRead.user_id == user.id)))


def _rows(db: Session, user: User, stmt) -> list[dict]:
    rows = db.execute(stmt).all()
    ids = [it.id for it, _ in rows]
    terms: dict[int, list[str]] = {}
    for iid, term in db.execute(select(RssHit.item_id, RssKeyword.term).join(RssKeyword, RssKeyword.id == RssHit.keyword_id)
                                .where(RssHit.item_id.in_(ids)).order_by(RssKeyword.term)):
        terms.setdefault(iid, []).append(term)
    unread = set(db.scalars(select(RssItem.id).where(RssItem.id.in_(ids), *_unread(db, user))))
    return [{"id": it.id, "feed_id": it.feed_id, "feed": ftitle or "", "title": it.title, "link": it.link,
             "summary": it.summary, "author": it.author, "categories": it.categories or [],
             "marker": rss.marker(it.title), "keywords": terms.get(it.id, []), "read": it.id not in unread,
             "published": it.published, "fetched_at": it.fetched_at} for it, ftitle in rows]


_ITEMS = select(RssItem, RssFeed.title).join(RssFeed, RssItem.feed_id == RssFeed.id)


@router.get("/rss/items")
def list_items(feed_id: int | None = None, q: str | None = None, marker: str | None = None, hits: bool = False,
               keyword_id: int | None = None, limit: int = 50, offset: int = 0,
               db: Session = Depends(get_db), user=Depends(require("viewer"))):
    stmt = _ITEMS
    if feed_id:
        stmt = stmt.where(RssItem.feed_id == feed_id)
    if marker in ("new", "update"):
        stmt = stmt.where(RssItem.title.ilike("[NEU]%" if marker == "new" else "[UPDATE]%"))
    if keyword_id or hits:
        sub = select(RssHit.item_id)
        stmt = stmt.where(RssItem.id.in_(sub.where(RssHit.keyword_id == keyword_id) if keyword_id else sub))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(RssItem.title.like(like), RssItem.summary.like(like)))
    stmt = (stmt.order_by(func.coalesce(RssItem.published, RssItem.fetched_at).desc(), RssItem.id.desc())
            .limit(min(max(limit, 1), 200)).offset(max(offset, 0)))
    return _rows(db, user, stmt)


@router.get("/rss/items/{iid}")
def get_item(iid: int, db: Session = Depends(get_db), user=Depends(require("viewer"))):
    rows = _rows(db, user, _ITEMS.where(RssItem.id == iid))
    if not rows:
        raise HTTPException(404, "Meldung nicht gefunden")
    return rows[0]


@router.post("/rss/items/{iid}/read")
def read_item(iid: int, db: Session = Depends(get_db), user=Depends(require("viewer"))):
    if not db.get(RssItem, iid):
        raise HTTPException(404, "Meldung nicht gefunden")
    db.execute(insert(RssRead).prefix_with("OR IGNORE").values(user_id=user.id, item_id=iid))
    db.commit()
    return {"ok": True}


@router.get("/rss/unread")
def unread(db: Session = Depends(get_db), user=Depends(require("viewer"))):
    """Unread entries of the signed-in user; `at` goes back to read-all, so entries arriving in between stay unread."""
    at = utcnow()
    count = select(func.count()).select_from(RssItem).where(*_unread(db, user))
    return {"all": db.scalar(count), "hits": db.scalar(count.where(RssItem.id.in_(select(RssHit.item_id)))), "at": at}


class ReadAll(BaseModel):
    until: datetime


@router.post("/rss/read-all")
def read_all(data: ReadAll, db: Session = Depends(get_db), user=Depends(require("viewer"))):
    until = data.until if data.until.tzinfo else data.until.replace(tzinfo=timezone.utc)
    user.rss_read_until = max(_read_until(db, user), min(until, utcnow()))
    db.execute(delete(RssRead).where(RssRead.user_id == user.id, RssRead.item_id.in_(
        select(RssItem.id).where(RssItem.fetched_at <= user.rss_read_until))))
    db.commit()
    return {"ok": True}
