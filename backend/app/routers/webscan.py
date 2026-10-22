"""Passive website security check (TLS, headers, cookies, version advisories, exposed files)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import WebScanTarget
from ..security import audit, require
from ..services import tenancy, webscan

router = APIRouter(prefix="/api/webscan", tags=["webscan"])


class TargetIn(BaseModel):
    name: str
    url: str
    customer_id: int | None = None
    interval_hours: int = 0
    alert: bool = True
    enabled: bool = True


class ScanIn(BaseModel):
    url: str


def _visible(request: Request, user, t: WebScanTarget) -> bool:
    return tenancy.visible(t.customer_id, tenancy.selection(request, user))


@router.get("")
def list_targets(request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    names = tenancy.names()
    out = []
    for t in db.query(WebScanTarget).order_by(WebScanTarget.name).all():
        if _visible(request, user, t):
            out.append(webscan.dict_of(t, (names.get(t.customer_id) or {}).get("name") if t.customer_id else None))
    return out


@router.get("/{tid}")
def get_target(tid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(WebScanTarget, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    names = tenancy.names()
    d = webscan.dict_of(t, (names.get(t.customer_id) or {}).get("name") if t.customer_id else None)
    d["findings"] = t.last_findings or []
    return d


@router.post("/scan")
async def quick_scan(data: ScanIn, user=Depends(require("operator"))):
    """One-off scan of a URL without saving a target."""
    if not (data.url or "").strip():
        raise HTTPException(400, "URL fehlt")
    audit(user, "webscan_quick", data.url.strip()[:200])
    return await webscan.scan_url(data.url.strip())


@router.post("")
def create_target(data: TargetIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    if not (data.url or "").strip():
        raise HTTPException(400, "URL fehlt")
    payload = data.model_dump()
    payload["customer_id"] = tenancy.assign(request, user, data.customer_id)
    t = WebScanTarget(**payload)
    db.add(t)
    db.commit()
    audit(user, "webscan_create", f"{t.name} ({t.url})")
    return webscan.dict_of(t)


@router.put("/{tid}")
def update_target(tid: int, data: TargetIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(WebScanTarget, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    payload = data.model_dump()
    payload["customer_id"] = tenancy.assign(request, user, data.customer_id)
    for k, v in payload.items():
        setattr(t, k, v)
    db.commit()
    audit(user, "webscan_update", t.name)
    return webscan.dict_of(t)


@router.delete("/{tid}")
def delete_target(tid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(WebScanTarget, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    name = t.name
    db.delete(t)
    db.commit()
    audit(user, "webscan_delete", name)
    return {"ok": True}


@router.post("/{tid}/scan")
async def scan_now(tid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    t = db.get(WebScanTarget, tid)
    if not t or not _visible(request, user, t):
        raise HTTPException(404, "Nicht gefunden")
    audit(user, "webscan_run", t.name)
    result = await webscan.scan_target(tid)
    if result is None:
        raise HTTPException(404, "Nicht gefunden")
    return result
