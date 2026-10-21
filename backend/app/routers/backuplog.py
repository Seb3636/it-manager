"""Watch external backup log files (e.g. mailcow's nightly backup) and show them in Cockpit."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BackupLog, Host
from ..security import audit, require
from ..services import backuplog, tenancy

router = APIRouter(prefix="/api/backup/logs", tags=["backup"])


class LogIn(BaseModel):
    name: str
    host_id: int | None = None
    path: str
    lines: int = 400
    sudo: bool = False
    success_pattern: str | None = None
    failure_pattern: str | None = None
    overdue_hours: int = 0
    alert: bool = True
    enabled: bool = True


def _host_names(db: Session, logs: list[BackupLog]) -> dict:
    ids = {b.host_id for b in logs if b.host_id}
    return {h.id: h.name for h in db.query(Host).filter(Host.id.in_(ids)).all()} if ids else {}


def _visible(db: Session, request: Request, user, b: BackupLog) -> bool:
    if not b.host_id:
        return True
    return tenancy.visible(tenancy.of_host(b.host_id), tenancy.selection(request, user))


@router.get("")
def list_logs(request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    logs = db.query(BackupLog).order_by(BackupLog.name).all()
    logs = [b for b in logs if _visible(db, request, user, b)]
    names = _host_names(db, logs)
    return [backuplog.dict_of(b, names.get(b.host_id)) for b in logs]


@router.get("/{lid}")
def get_log(lid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    b = db.get(BackupLog, lid)
    if not b or not _visible(db, request, user, b):
        raise HTTPException(404, "Nicht gefunden")
    h = db.get(Host, b.host_id) if b.host_id else None
    d = backuplog.dict_of(b, h.name if h else None)
    d["content"] = b.last_lines
    return d


def _validate_host(db: Session, host_id: int | None):
    if host_id is not None and not db.get(Host, host_id):
        raise HTTPException(400, "Host nicht gefunden")


@router.post("")
def create_log(data: LogIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _validate_host(db, data.host_id)
    b = BackupLog(**data.model_dump())
    db.add(b)
    db.commit()
    audit(user, "backuplog_create", f"{b.name} ({b.path})")
    return backuplog.dict_of(b)


@router.put("/{lid}")
def update_log(lid: int, data: LogIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    b = db.get(BackupLog, lid)
    if not b:
        raise HTTPException(404, "Nicht gefunden")
    _validate_host(db, data.host_id)
    for k, v in data.model_dump().items():
        setattr(b, k, v)
    db.commit()
    audit(user, "backuplog_update", b.name)
    return backuplog.dict_of(b)


@router.delete("/{lid}")
def delete_log(lid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    b = db.get(BackupLog, lid)
    if not b:
        raise HTTPException(404, "Nicht gefunden")
    name = b.name
    db.delete(b)
    db.commit()
    audit(user, "backuplog_delete", name)
    return {"ok": True}


@router.post("/{lid}/check")
async def check_now(lid: int, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    b = db.get(BackupLog, lid)
    if not b or not _visible(db, request, user, b):
        raise HTTPException(404, "Nicht gefunden")
    result = await backuplog.check(lid)
    if result is None:
        raise HTTPException(404, "Nicht gefunden")
    return result
