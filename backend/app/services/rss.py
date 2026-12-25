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
from sqlalchemy import delete, func, insert, select

from ..db import session
from ..models import RssFeed, RssHit, RssItem, RssKeyword, RssRead, utcnow

log = logging.getLogger("itm.rss")

RETENTION_DAYS = int(os.getenv("ITM_RSS_RETENTION_DAYS", "400"))   # mind. ein halbes Jahr, großzügig
INTERVAL_MIN = int(os.getenv("ITM_RSS_INTERVAL_MIN", "30"))
MAX_REPORT = 20          # entries listed in one notification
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


def marker(title: str | None) -> str | None:
    """Leading [NEU] / [UPDATE] of a title (CERT-Bund style) -> "new" | "update"."""
    m = re.match(r"\s*\[(neu|update)\]", title or "", re.I)
    return {"neu": "new", "update": "update"}[m.group(1).lower()] if m else None


def _pattern(word: str) -> re.Pattern:
    """Whole word, case-insensitive; a trailing * also matches longer words (forti* -> FortiGate)."""
    prefix = word.endswith("*")
    return re.compile(r"(?<!\w)" + re.escape(word.rstrip("*")) + ("" if prefix else r"(?!\w)"), re.I)


def matcher(term: str):
    """Test function for a keyword: all of its words must occur in the text, in any order."""
    pats = [_pattern(w) for w in term.split() if w.strip("*")]
    return lambda text: bool(pats) and all(p.search(text) for p in pats)


def _text(title, summary, categories) -> str:
    return " \n".join([title or "", summary or "", *(categories or [])])


def scan_keyword(keyword_id: int) -> int:
    """Mark archived entries matching a keyword (after adding it). Never notifies."""
    with session() as db:
        kw = db.get(RssKeyword, keyword_id)
        if not kw:
            return 0
        hit = matcher(kw.term)
        rows = db.execute(select(RssItem.id, RssItem.title, RssItem.summary, RssItem.categories))
        ids = [i for i, *t in rows if hit(_text(*t))]
        if ids:
            db.execute(insert(RssHit).prefix_with("OR IGNORE"), [{"item_id": i, "keyword_id": keyword_id} for i in ids])
        db.commit()
        return len(ids)


def _store(feed_id: int, feed_title, items, etag, modified) -> tuple[int, list[dict]]:
    """Returns (number of new entries, keyword hits to report)."""
    added = updated = 0
    report = []
    with session() as db:
        feed = db.get(RssFeed, feed_id)
        if not feed:
            return 0, []
        if feed_title and not feed.title:
            feed.title = feed_title[:512]
        # the first fetch fills the archive with old entries – mark them, but do not notify
        first = db.scalar(select(RssItem.id).where(RssItem.feed_id == feed_id).limit(1)) is None
        guids = {(it.get("guid") or "")[:1024] for it in items}
        existing = {i.guid: i for i in db.scalars(select(RssItem).where(RssItem.feed_id == feed_id, RssItem.guid.in_(guids)))}
        keywords = [(k, matcher(k.term)) for k in db.scalars(select(RssKeyword).order_by(RssKeyword.id))]
        for it in items:
            g = (it.get("guid") or "")[:1024]
            if not g:
                continue
            old, mark = existing.get(g), marker(it.get("title"))
            if old is None:
                row = RssItem(feed_id=feed_id, guid=g)
                db.add(row)
                existing[g] = row
                added += 1
            elif mark == "update" and (marker(old.title) != "update" or (
                    it.get("published") and (not old.published or it["published"] > old.published))):
                row = old             # advisories keep their link when revised: [NEU] turns into [UPDATE]
                updated += 1
            else:
                continue
            row.title, row.link, row.summary = it.get("title"), it.get("link") or None, it.get("summary")
            row.author = (it.get("author") or "")[:300] or None
            row.categories = it.get("categories") or []
            row.published = it.get("published")
            row.fetched_at = utcnow()
            db.flush()
            db.execute(delete(RssRead).where(RssRead.item_id == row.id))    # revised advisory: unread again for everyone
            db.execute(delete(RssHit).where(RssHit.item_id == row.id))
            text = _text(row.title, row.summary, row.categories)
            hits = [k for k, hit in keywords if hit(text)]
            if hits:
                db.execute(insert(RssHit).prefix_with("OR IGNORE"), [{"item_id": row.id, "keyword_id": k.id} for k in hits])
            wanted = [k.term for k in hits if k.notify == "all" or (k.notify == mark and mark)]
            if wanted and not first:
                report.append({"title": row.title or "(ohne Titel)", "link": row.link, "terms": wanted, "feed": feed.title or feed.url,
                               "critical": "kritisch" in [c.lower() for c in row.categories] or "[kritisch]" in (row.title or "").lower()})
        feed.last_fetch = utcnow()
        feed.last_status = f"ok · {added} neu" + (f", {updated} aktualisiert" if updated else "")
        if etag:
            feed.etag = etag[:300]
        if modified:
            feed.modified = modified[:300]
        db.commit()
    return added, report


async def _notify(hits: list[dict]):
    """One message per fetch, however many entries match."""
    if not hits:
        return
    from .alerts import notify_event
    terms = sorted({t for h in hits for t in h["terms"]}, key=str.lower)
    title = (f"RSS-Treffer: {hits[0]['title']}" if len(hits) == 1
             else f"{len(hits)} RSS-Treffer: {', '.join(terms[:5])}{' …' if len(terms) > 5 else ''}")
    lines = [f"{h['title']}\nBegriff: {', '.join(h['terms'])} · {h['feed']}" + (f"\n{h['link']}" if h["link"] else "")
             for h in hits[:MAX_REPORT]]
    if len(hits) > MAX_REPORT:
        lines.append(f"… und {len(hits) - MAX_REPORT} weitere")
    await notify_event("rss_keyword", title[:250], "\n\n".join(lines),
                       "critical" if any(h["critical"] for h in hits) else "warning", path="/rss?treffer=1")


# systems in use -> suggested keyword; tested against OS names, integrations and device descriptions
_SYSTEMS = [
    (r"windows server", "Windows Server"), (r"windows 1[01]", "Microsoft Windows"), (r"debian", "Debian"), (r"ubuntu", "Ubuntu"),
    (r"red hat|rhel", "Red Hat"), (r"rocky", "Rocky Linux"), (r"almalinux", "AlmaLinux"), (r"suse", "SUSE"), (r"fedora", "Fedora"),
    (r"proxmox", "Proxmox"), (r"sophos", "Sophos"), (r"unifi|ubiquiti", "Ubiquiti"), (r"fritz", "FRITZ!Box"),
    (r"synology", "Synology"), (r"qnap", "QNAP"), (r"fortinet|fortigate", "Forti*"), (r"mikrotik", "MikroTik"), (r"cisco", "Cisco"),
    (r"d-link", "D-Link"), (r"netgear", "Netgear"), (r"tp-link", "TP-Link"), (r"aruba", "Aruba"), (r"zyxel", "Zyxel"),
    (r"lancom", "LANCOM"), (r"hyper-v", "Hyper-V"), (r"veeam", "Veeam"), (r"docker", "Docker"),
]


def suggestions(hosts, devices, existing: list[str]) -> list[str]:
    """Keywords for the systems found on the managed hosts and network devices."""
    seen = []
    for h in hosts:
        s = h.snapshot or {}
        seen += [s.get("os"), "hyper-v" if (h.hyperv or {}).get("installed") else None,
                 "veeam" if (h.veeam or {}).get("installed") else None,
                 "docker" if (s.get("docker") or {}).get("containers") else None]
    for d in devices:
        s = d.snapshot or {}
        vendor = s.get("vendor")
        seen += [d.integration, d.method, vendor.get("name") if isinstance(vendor, dict) else vendor,
                 (s.get("system") or {}).get("descr")]
    text = "\n".join(str(x) for x in seen if x)
    have = {t.lower() for t in existing}
    return [term for rx, term in _SYSTEMS if term.lower() not in have and re.search(rx, text, re.I)]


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
    added, hits = _store(feed_id, feed_title, items, r.headers.get("etag"), r.headers.get("last-modified"))
    try:
        await _notify(hits)
    except Exception:  # noqa: BLE001 – a failing channel must not stop the other feeds
        log.exception("RSS-Benachrichtigung fehlgeschlagen")
    return added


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
