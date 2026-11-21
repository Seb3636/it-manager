"""Documents/notes per customer: plain text or Markdown, folders, search, version history, download."""
import re
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db, session
from ..models import Customer, Document, DocumentVersion, Host, NetworkDevice
from ..security import audit, current_user, require
from ..services import tenancy

router = APIRouter(prefix="/api/documents", tags=["documents"])
MAX_SIZE = 1_000_000  # characters per document
KEEP_VERSIONS = 50


class DocIn(BaseModel):
    title: str
    folder: str | None = None
    format: str = "markdown"
    content: str = ""
    pinned: bool = False
    host_ids: list[int] = []
    device_ids: list[int] = []
    customer_id: int | None = None
    version: int | None = None  # version the edit is based on (conflict check)


def _links(d: Document) -> dict:
    """Linked hosts/devices that still exist (deleted ones drop out)."""
    with session() as db:
        hosts = [{"id": h.id, "name": h.name} for h in (db.get(Host, i) for i in d.host_ids or []) if h]
        devs = [{"id": x.id, "name": x.name} for x in (db.get(NetworkDevice, i) for i in d.device_ids or []) if x]
    return {"host_ids": [h["id"] for h in hosts], "device_ids": [x["id"] for x in devs], "hosts": hosts, "devices": devs}


def doc_dict(d: Document, content: bool = True) -> dict:
    out = {"id": d.id, "customer_id": d.customer_id, "title": d.title, "folder": d.folder or "", "format": d.format,
           "pinned": d.pinned, **_links(d), "version": d.version, "created": d.created, "created_by": d.created_by,
           "updated": d.updated, "updated_by": d.updated_by, "size": len(d.content or "")}
    if content:
        out["content"] = d.content or ""
    return out


def _get(db: Session, did: int, user) -> Document:
    d = db.get(Document, did)
    if not d or not tenancy.visible(d.customer_id, tenancy.allowed(user)):
        raise HTTPException(404, "Dokument nicht gefunden")
    return d


def _clean(data: DocIn) -> DocIn:
    data.title = data.title.strip()[:200]
    if not data.title:
        raise HTTPException(400, "Titel fehlt")
    # folders as path "Netzwerk/VLANs": no empty parts, no surrounding blanks
    data.folder = "/".join(p.strip() for p in (data.folder or "").replace("\\", "/").split("/") if p.strip())[:200] or None
    if data.format not in ("markdown", "text"):
        data.format = "markdown"
    if len(data.content) > MAX_SIZE:
        raise HTTPException(400, "Dokument zu groß (max. 1 Mio. Zeichen)")
    return data


def _check_links(db: Session, data: DocIn, customer_id: int | None):
    """Links only to hosts/devices of the document's customer (others – e.g. after moving a host – are dropped)."""
    ok = lambda o: o is not None and o.customer_id == customer_id  # noqa: E731
    data.host_ids = [i for i in dict.fromkeys(data.host_ids) if ok(db.get(Host, i))]
    data.device_ids = [i for i in dict.fromkeys(data.device_ids) if ok(db.get(NetworkDevice, i))]


@router.get("")
def list_docs(request: Request, q: str = "", host_id: int | None = None, device_id: int | None = None,
              db: Session = Depends(get_db), user=Depends(current_user)):
    """All documents of the selected customer, without content; q searches title, folder and text.
    host_id/device_id: only documents linked to that host/device (for its detail page – any selected customer)."""
    scope = tenancy.allowed(user) if host_id or device_id else tenancy.selection(request, user)
    query = tenancy.where(select(Document), Document, scope)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Document.title.ilike(like), Document.folder.ilike(like), Document.content.ilike(like)))
    docs = db.scalars(query.order_by(Document.folder, Document.title)).all()
    if host_id:
        docs = [d for d in docs if host_id in (d.host_ids or [])]
    if device_id:
        docs = [d for d in docs if device_id in (d.device_ids or [])]
    out = []
    for d in docs:
        row = doc_dict(d, content=False)
        if q.strip():  # show where the text matched
            m = re.search(re.escape(q.strip()), d.content or "", re.I)
            if m:
                a = max(0, m.start() - 60)
                row["match"] = ("…" if a else "") + (d.content[a:m.end() + 80]).replace("\n", " ")
        out.append(row)
    return out


@router.get("/{did}")
def get_doc(did: int, db: Session = Depends(get_db), user=Depends(current_user)):
    return doc_dict(_get(db, did, user))


@router.post("")
def create_doc(data: DocIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    _clean(data)
    cust = tenancy.assign(request, user, data.customer_id)
    _check_links(db, data, cust)
    d = Document(title=data.title, folder=data.folder, format=data.format, content=data.content, pinned=data.pinned,
                 host_ids=data.host_ids, device_ids=data.device_ids, customer_id=cust, created_by=user.username,
                 updated_by=user.username)
    db.add(d)
    db.commit()
    audit(user, "document_created", d.title)
    return doc_dict(d)


@router.put("/{did}")
def update_doc(did: int, data: DocIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, did, user)
    _clean(data)
    if data.version is not None and data.version != d.version:
        raise HTTPException(409, f"Das Dokument wurde inzwischen von {d.updated_by or 'jemand anderem'} geändert – "
                                 "bitte neu laden (Ihr Text bleibt im Editor)")
    if data.content != d.content or data.title != d.title:  # keep the previous state
        db.add(DocumentVersion(document_id=d.id, version=d.version, title=d.title, content=d.content or "",
                               saved=d.updated, saved_by=d.updated_by))
        d.version += 1
        old = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == d.id)
                         .order_by(DocumentVersion.version.desc()).offset(KEEP_VERSIONS)).all()
        for v in old:
            db.delete(v)
    if data.customer_id is not None and data.customer_id != d.customer_id:
        d.customer_id = tenancy.assign(request, user, data.customer_id)
    _check_links(db, data, d.customer_id)
    d.host_ids, d.device_ids = data.host_ids, data.device_ids
    d.title, d.folder, d.format, d.content, d.pinned = data.title, data.folder, data.format, data.content, data.pinned
    d.updated, d.updated_by = datetime.now(timezone.utc), user.username
    db.commit()
    return doc_dict(d)


@router.delete("/{did}")
def delete_doc(did: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, did, user)
    db.delete(d)
    db.commit()
    audit(user, "document_deleted", d.title)
    return {"ok": True}


@router.get("/{did}/versions")
def versions(did: int, db: Session = Depends(get_db), user=Depends(current_user)):
    d = _get(db, did, user)
    rows = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == d.id).order_by(DocumentVersion.version.desc()))
    return [{"id": v.id, "version": v.version, "title": v.title, "saved": v.saved, "saved_by": v.saved_by,
             "size": len(v.content or "")} for v in rows]


@router.get("/{did}/versions/{vid}")
def version(did: int, vid: int, db: Session = Depends(get_db), user=Depends(current_user)):
    d = _get(db, did, user)
    v = db.get(DocumentVersion, vid)
    if not v or v.document_id != d.id:
        raise HTTPException(404)
    return {"id": v.id, "version": v.version, "title": v.title, "content": v.content, "saved": v.saved, "saved_by": v.saved_by}


@router.get("/{did}/download")
def download(did: int, db: Session = Depends(get_db), user=Depends(current_user)):
    d = _get(db, did, user)
    ext = "md" if d.format == "markdown" else "txt"
    name = re.sub(r'[\\/:*?"<>|]+', "_", d.title).strip() or "dokument"
    return Response((d.content or "").encode(), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.{ext}"})


@router.get("/{did}/pdf")
async def pdf(did: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Branded PDF export (letterhead with logo + company, customer info, footer with page numbers)."""
    d = _get(db, did, user)
    cust = db.get(Customer, d.customer_id) if d.customer_id else None
    from ..services import pdf as pdf_service
    try:
        data = await pdf_service.document_pdf(d, cust.name if cust else None)
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "PDF konnte nicht erzeugt werden – bitte erneut versuchen")
    name = re.sub(r'[\\/:*?"<>|]+', "_", d.title).strip() or "dokument"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.pdf"})
