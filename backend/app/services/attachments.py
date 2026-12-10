"""Bild-Anhänge (Screenshots) zu Tickets (UserReport).

Dateien liegen unter /data/attachments/<report_id>/<id>.<ext>, die Metadaten in der Tabelle report_attachments.
Validierung über Magic-Bytes (kein Verlass auf vom Client gemeldete Typen); nur Rasterbilder (PNG, JPEG, GIF, WebP).
"""
import logging
from pathlib import Path

from sqlalchemy import select

from ..config import DATA_DIR
from ..db import session
from ..models import ReportAttachment

log = logging.getLogger("itm.attach")

ATTACH_DIR = DATA_DIR / "attachments"
MAX_BYTES = 12 * 1024 * 1024  # 12 MB pro Bild

# Magic-Bytes -> (content_type, Dateiendung)
_SIGS = [
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
    (b"GIF87a", "image/gif", "gif"),
    (b"GIF89a", "image/gif", "gif"),
]
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def _sniff(data: bytes):
    for sig, ct, ext in _SIGS:
        if data.startswith(sig):
            return ct, ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def as_dict(a: ReportAttachment) -> dict:
    return {"id": a.id, "filename": a.filename, "content_type": a.content_type, "size": a.size}


def file_path(a: ReportAttachment) -> Path:
    return ATTACH_DIR / str(a.report_id) / f"{a.id}.{EXT.get(a.content_type, 'bin')}"


def save(report_id: int, data: bytes, filename: str | None = None) -> dict:
    """Validiert und speichert ein Bild zu einem Ticket. ValueError bei leerem/zu großem/unbekanntem Bild."""
    if not data:
        raise ValueError("Leere Datei")
    if len(data) > MAX_BYTES:
        raise ValueError(f"Bild zu groß (max. {MAX_BYTES // (1024 * 1024)} MB)")
    sniff = _sniff(data)
    if not sniff:
        raise ValueError("Kein unterstütztes Bildformat (PNG, JPEG, GIF, WebP)")
    ct, ext = sniff
    name = (filename or "").strip()[:200] or f"screenshot.{ext}"
    with session() as db:
        a = ReportAttachment(report_id=report_id, filename=name, content_type=ct, size=len(data))
        db.add(a)
        db.commit()
        db.refresh(a)
        d = as_dict(a)
    folder = ATTACH_DIR / str(report_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{d['id']}.{ext}").write_bytes(data)
    log.info("Anhang #%s zu Ticket #%s (%s, %d Bytes)", d["id"], report_id, ct, len(data))
    return d


def list_for(report_id: int) -> list[dict]:
    with session() as db:
        rows = db.scalars(select(ReportAttachment).where(ReportAttachment.report_id == report_id)
                          .order_by(ReportAttachment.id)).all()
        return [as_dict(a) for a in rows]


def map_for(report_ids: list[int]) -> dict[int, list[dict]]:
    """Anhänge für mehrere Tickets in einer Abfrage (gegen N+1 in der Inbox)."""
    if not report_ids:
        return {}
    out: dict[int, list[dict]] = {}
    with session() as db:
        rows = db.scalars(select(ReportAttachment).where(ReportAttachment.report_id.in_(report_ids))
                          .order_by(ReportAttachment.id)).all()
    for a in rows:
        out.setdefault(a.report_id, []).append(as_dict(a))
    return out
