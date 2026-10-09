"""Documents/notes per customer: plain text or Markdown, folders, search, version history, download."""
import re
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Document, DocumentVersion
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
    customer_id: int | None = None
    version: int | None = None  # version the edit is based on (conflict check)


def doc_dict(d: Document, content: bool = True) -> dict:
    out = {"id": d.id, "customer_id": d.customer_id, "title": d.title, "folder": d.folder or "", "format": d.format,
           "pinned": d.pinned, "version": d.version, "created": d.created, "created_by": d.created_by,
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


@router.get("")
def list_docs(request: Request, q: str = "", db: Session = Depends(get_db), user=Depends(current_user)):
    """All documents of the selected customer, without content; q searches title, folder and text."""
    query = tenancy.where(select(Document), Document, tenancy.selection(request, user))
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Document.title.ilike(like), Document.folder.ilike(like), Document.content.ilike(like)))
    docs = db.scalars(query.order_by(Document.folder, Document.title)).all()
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
    d = Document(title=data.title, folder=data.folder, format=data.format, content=data.content, pinned=data.pinned,
                 customer_id=tenancy.assign(request, user, data.customer_id), created_by=user.username,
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
