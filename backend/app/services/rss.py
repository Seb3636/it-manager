"""RSS/Atom feed aggregation (global, not tenant-bound).

Fetches subscribed feeds periodically, stores each entry once (dedupe per feed), and keeps the
archive for a long retention window (default 400 days, i.e. well over half a year) so entries are
available long after they fall off the live feed. Pure stdlib XML parsing – no feedparser needed.
"""
import asyncio
import html
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy import delete, func, select

from ..db import session
from ..models import RssFeed, RssItem, utcnow

log = logging.getLogger("itm.rss")

RETENTION_DAYS = int(os.getenv("ITM_RSS_RETENTION_DAYS", "400"))   # mind. ein halbes Jahr, großzügig
INTERVAL_MIN = int(os.getenv("ITM_RSS_INTERVAL_MIN", "30"))
USER_AGENT = "IT-Manager-RSS/1.0 (+https://github.com/Seb3636/it-manager)"

_task: asyncio.Task | None = None


# ---------------------------------------------------------------- parsing helpers
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _ctext(el, name):
    c = _child(el, name)
    return c.text.strip() if c is not None and c.text and c.text.strip() else None


def _children(el, name):
    return [c for c in el if _local(c.tag) == name]


def _clean(s, limit=6000):
    if not s:
        return None
    s = re.sub(r"<[^>]+>", " ", s)          # strip HTML tags
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] or None


def _date(s):
    if not s:
        return None
    s = s.strip()
    from datetime import datetime, timezone
    try:
        d = parsedate_to_datetime(s)          # RFC 822 (RSS pubDate)
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))   # ISO 8601 (Atom)
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def _link_of(e):
    le = _child(e, "link")
    if le is None:
        return None
    if le.text and le.text.strip():
        return le.text.strip()
    return le.get("href")


def _author_of(e):
    ae = _child(e, "author")
    if ae is None:
        return _ctext(e, "creator")           # dc:creator
    if ae.text and ae.text.strip():
        return ae.text.strip()
    return _ctext(ae, "name")                  # atom <author><name>


def _cats_of(e):
    out = []
    for c in _children(e, "category"):
        v = (c.text or "").strip() or c.get("term") or c.get("label")
        if v:
            out.append(v.strip())
    return out


def parse(content: bytes):
    """Return (feed_title, [item dict …]) for an RSS 2.0 or Atom document."""
    root = ET.fromstring(content)
    rtag = _local(root.tag)
    chan = _child(root, "channel") if rtag == "rss" else root
    if chan is None:
        chan = root
    feed_title = _ctext(chan, "title")
    entries = _children(chan, "item") or _children(root, "entry") or _children(chan, "entry")
    items = []
    for e in entries:
        link = _link_of(e)
        guid = _ctext(e, "guid") or _ctext(e, "id") or link or _ctext(e, "title")
        summary = _ctext(e, "description") or _ctext(e, "summary") or _ctext(e, "encoded") or _ctext(e, "content")
        items.append({
            "guid": guid,
            "title": _clean(_ctext(e, "title"), 1000),
            "link": link,
            "summary": _clean(summary),
            "author": _author_of(e),
            "categories": _cats_of(e),
            "published": _date(_ctext(e, "pubDate") or _ctext(e, "published") or _ctext(e, "updated") or _ctext(e, "date")),
        })
    return feed_title, items


# ---------------------------------------------------------------- fetch & store
def _set_status(feed_id: int, status: str):
    with session() as db:
        f = db.get(RssFeed, feed_id)
        if f:
            f.last_fetch = utcnow()
            f.last_status = status[:300]
            db.commit()


def _store(feed_id: int, feed_title, items, etag, modified) -> int:
    added = 0
    with session() as db:
        feed = db.get(RssFeed, feed_id)
        if not feed:
            return 0
        if feed_title and not feed.title:
            feed.title = feed_title[:512]
        existing = {g for (g,) in db.execute(select(RssItem.guid).where(RssItem.feed_id == feed_id))}
        for it in items:
            g = (it.get("guid") or "")[:1024]
            if not g or g in existing:
                continue
            existing.add(g)
            db.add(RssItem(feed_id=feed_id, guid=g, title=it.get("title"), link=(it.get("link") or None),
                           summary=it.get("summary"), author=(it.get("author") or "")[:300] or None,
                           categories=it.get("categories") or [], published=it.get("published")))
            added += 1
        feed.last_fetch = utcnow()
        feed.last_status = f"ok · {added} neu"
        if etag:
            feed.etag = etag[:300]
        if modified:
            feed.modified = modified[:300]
        db.commit()
    return added


async def refresh_feed(feed_id: int) -> int:
    with session() as db:
        feed = db.get(RssFeed, feed_id)
        if not feed:
            return 0
        url, etag, modified, enabled = feed.url, feed.etag, feed.modified, feed.enabled
    if not enabled:
        return 0
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
            r = await c.get(url, headers=headers)
    except Exception as e:  # noqa: BLE001
        _set_status(feed_id, f"Fehler: {e}")
        log.warning("RSS %s: %s", url, e)
        return 0
    if r.status_code == 304:
        _set_status(feed_id, "ok (unverändert)")
        return 0
    if r.status_code >= 400:
        _set_status(feed_id, f"HTTP {r.status_code}")
        return 0
    try:
        feed_title, items = parse(r.content)
    except Exception as e:  # noqa: BLE001
        _set_status(feed_id, f"Parse-Fehler: {e}")
        log.warning("RSS parse %s: %s", url, e)
        return 0
    return _store(feed_id, feed_title, items, r.headers.get("etag"), r.headers.get("last-modified"))


def prune() -> int:
    """Delete archived entries older than the retention window (by published date, else fetch date)."""
    cutoff = utcnow() - timedelta(days=RETENTION_DAYS)
    with session() as db:
        res = db.execute(delete(RssItem).where(func.coalesce(RssItem.published, RssItem.fetched_at) < cutoff))
        db.commit()
        return res.rowcount or 0


async def refresh_all() -> int:
    with session() as db:
        ids = [f.id for f in db.query(RssFeed).filter(RssFeed.enabled.is_(True)).all()]
    total = 0
    for fid in ids:
        total += await refresh_feed(fid)
    prune()
    return total


async def _loop():
    await asyncio.sleep(8)        # let the app finish starting
    while True:
        try:
            n = await refresh_all()
            if n:
                log.info("RSS: %d neue Einträge", n)
        except Exception:  # noqa: BLE001
            log.exception("RSS refresh failed")
        await asyncio.sleep(INTERVAL_MIN * 60)


async def start():
    global _task
    if _task:
        return
    _task = asyncio.create_task(_loop())
