import os
import tempfile

from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from .. import scheduler as sched
from ..crypto import decrypt_json, encrypt_json
from ..db import get_db
from ..models import BackupJob, BackupRun, BackupTarget, Host
from ..security import audit, current_user, require
from ..services import backup, tenancy
from ..services.backup_targets import TYPES, TargetError, backend, describe

router = APIRouter(prefix="/api/backup", tags=["backup"])
SECRET_KEYS = ("password", "private_key", "access_key", "secret_key")


def _get(db, model, oid):
    o = db.get(model, oid)
    if not o:
        raise HTTPException(404, "Nicht gefunden")
    return o


# ------------------------------------------------------------------ targets
class TargetIn(BaseModel):
    name: str
    type: str
    config: dict = {}
    secrets: dict[str, str] = {}
    host_id: int | None = None


def target_dict(t: BackupTarget, db=None) -> dict:
    jobs = len(db.scalars(select(BackupJob.id).where(BackupJob.target_id == t.id)).all()) if db else None
    return {"id": t.id, "name": t.name, "type": t.type, "type_label": TYPES.get(t.type, t.type), "config": t.config,
            "host_id": t.host_id, "secret_keys": sorted(decrypt_json(t.secrets).keys()), "where": describe(t), "jobs": jobs}


def _apply_target(t: BackupTarget, data: TargetIn):
    if data.type not in TYPES:
        raise HTTPException(400, "Unbekannter Zieltyp")
    sec = decrypt_json(t.secrets)
    sec.update({k: v for k, v in data.secrets.items() if v and k in SECRET_KEYS})
    t.name, t.type, t.config, t.host_id, t.secrets = data.name.strip(), data.type, data.config, data.host_id, encrypt_json(sec)
    if t.type == "local":
        p = (t.config.get("path") or "/data/backups")
        if not p.startswith("/") or ".." in p:
            raise HTTPException(400, "Pfad muss absolut sein")


@router.get("/meta")
def meta(_=Depends(current_user)):
    return {"types": TYPES}


@router.get("/targets")
def list_targets(db: Session = Depends(get_db), _=Depends(require("operator"))):
    return [target_dict(t, db) for t in db.scalars(select(BackupTarget).order_by(BackupTarget.name))]


@router.post("/targets")
def create_target(data: TargetIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = BackupTarget()
    _apply_target(t, data)
    db.add(t)
    db.commit()
    audit(user, "backup_target_created", t.name, t.type)
    return target_dict(t, db)


@router.put("/targets/{tid}")
def update_target(tid: int, data: TargetIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = _get(db, BackupTarget, tid)
    _apply_target(t, data)
    db.commit()
    audit(user, "backup_target_updated", t.name)
    return target_dict(t, db)


@router.delete("/targets/{tid}")
def delete_target(tid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = _get(db, BackupTarget, tid)
    db.delete(t)
    db.commit()
    audit(user, "backup_target_deleted", t.name)
    return {"ok": True}


@router.post("/targets/test")
async def test_target(data: TargetIn, target_id: int | None = None, db: Session = Depends(get_db), _=Depends(require("admin"))):
    t = BackupTarget(secrets=db.get(BackupTarget, target_id).secrets if target_id else None)
    _apply_target(t, data)
    try:
        return {"ok": True, "message": await backend(t).test()}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"{e}")


@router.get("/targets/{tid}/files")
async def target_files(tid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    t = _get(db, BackupTarget, tid)
    try:
        files = await backend(t).list()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    return sorted([f for f in files if not f["name"].startswith(".itm-")], key=lambda f: f["name"], reverse=True)


# ------------------------------------------------------------------ jobs
class JobIn(BaseModel):
    name: str
    kind: str = "itm"
    host_id: int | None = None
    paths: list[str] = []
    excludes: list[str] = []
    pre_command: str | None = None
    post_command: str | None = None
    include_metrics: bool = False
    target_id: int | None = None
    cron: str | None = "0 2 * * *"
    retention_count: int = 14
    retention_days: int = 0
    encrypt: bool = True
    password: str | None = None
    enabled: bool = True


def job_dict(j: BackupJob, db=None) -> dict:
    host = db.get(Host, j.host_id).name if db and j.host_id and db.get(Host, j.host_id) else None
    target = db.get(BackupTarget, j.target_id) if db and j.target_id else None
    return {"id": j.id, "name": j.name, "kind": j.kind, "host_id": j.host_id, "host_name": host, "paths": j.paths,
            "excludes": j.excludes, "pre_command": j.pre_command, "post_command": j.post_command,
            "include_metrics": j.include_metrics, "target_id": j.target_id, "target_name": target.name if target else None,
            "cron": j.cron, "retention_count": j.retention_count, "retention_days": j.retention_days, "encrypt": j.encrypt,
            "password_set": bool(decrypt_json(j.secrets).get("password")), "enabled": j.enabled,
            "last_run": j.last_run, "last_status": j.last_status, "last_size": j.last_size,
            "next_run": sched.next_run_backup(j.id), "running": j.id in backup._running}


def _apply_job(j: BackupJob, data: JobIn):
    if data.kind not in ("itm", "host"):
        raise HTTPException(400, "Unbekannte Backup-Art")
    if data.kind == "host" and (not data.host_id or not [p for p in data.paths if p.strip()]):
        raise HTTPException(400, "Host und mindestens ein Verzeichnis angeben")
    if data.cron:
        try:
            CronTrigger.from_crontab(data.cron)
        except ValueError as e:
            raise HTTPException(400, f"Ungültiger Cron-Ausdruck: {e}")
    if data.target_id:
        from ..db import session as _session
        with _session() as db:
            tgt = db.get(BackupTarget, data.target_id)
        if tgt and tgt.type == "email" and not data.encrypt:
            raise HTTPException(400, "Für das Ziel E-Mail ist Verschlüsselung Pflicht – die Sicherung läuft über fremde Mailserver")
    sec = decrypt_json(j.secrets)
    if data.password:
        if len(data.password) < 10:
            raise HTTPException(400, "Backup-Passwort mit mindestens 10 Zeichen")
        sec["password"] = data.password
    if data.encrypt and not sec.get("password"):
        raise HTTPException(400, "Für die Verschlüsselung ein Passwort festlegen (gut aufbewahren – ohne es ist die Sicherung wertlos)")
    for k in ("name", "kind", "host_id", "pre_command", "post_command", "include_metrics", "target_id", "encrypt", "enabled"):
        setattr(j, k, getattr(data, k))
    j.paths = [p.strip() for p in data.paths if p.strip()]
    j.excludes = [p.strip() for p in data.excludes if p.strip()]
    j.cron = (data.cron or "").strip() or None
    j.retention_count, j.retention_days = max(0, data.retention_count), max(0, data.retention_days)
    j.secrets = encrypt_json(sec)


def _job_visible(j: BackupJob, scope) -> bool:
    """IT-Manager backups belong to no customer (shown under "Alle Kunden"); host backups to the host's customer."""
    return scope is None or bool(j.host_id) and tenancy.visible(tenancy.of_host(j.host_id), scope)


@router.get("/jobs")
def list_jobs(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    scope = tenancy.selection(request, user)
    return [job_dict(j, db) for j in db.scalars(select(BackupJob).order_by(BackupJob.name)) if _job_visible(j, scope)]


@router.post("/jobs")
def create_job(data: JobIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    j = BackupJob()
    _apply_job(j, data)
    db.add(j)
    db.commit()
    sched.sync_backup_job(j)
    audit(user, "backup_job_created", j.name)
    return job_dict(j, db)


@router.put("/jobs/{jid}")
def update_job(jid: int, data: JobIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    j = _get(db, BackupJob, jid)
    _apply_job(j, data)
    db.commit()
    sched.sync_backup_job(j)
    audit(user, "backup_job_updated", j.name)
    return job_dict(j, db)


@router.delete("/jobs/{jid}")
def delete_job(jid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    j = _get(db, BackupJob, jid)
    sched.remove_backup_job(jid)
    db.delete(j)
    db.commit()
    audit(user, "backup_job_deleted", j.name)
    return {"ok": True}


@router.post("/jobs/{jid}/run")
async def run_now(jid: int, user=Depends(require("operator"))):
    try:
        rid = await backup.run_job(jid, user.username)
    except backup.BackupError as e:
        raise HTTPException(409, str(e))
    if not rid:
        raise HTTPException(404)
    audit(user, "backup_run", str(jid))
    return {"run_id": rid}


# ------------------------------------------------------------------ runs, download, restore
@router.get("/runs")
def list_runs(request: Request, limit: int = 200, job_id: int | None = None, db: Session = Depends(get_db),
              user=Depends(current_user)):
    q = select(BackupRun).order_by(BackupRun.id.desc()).limit(min(limit, 1000))
    if job_id:
        q = q.where(BackupRun.job_id == job_id)
    scope = tenancy.selection(request, user)
    if scope is not None:
        jobs = {j.id for j in db.scalars(select(BackupJob)) if _job_visible(j, scope)}
        return [backup.run_dict(r) for r in db.scalars(q) if r.job_id in jobs]
    return [backup.run_dict(r) for r in db.scalars(q)]


async def _fetch(target: BackupTarget, name: str) -> str:
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(400, "Ungültiger Dateiname")
    backup.WORK_DIR.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=backup.WORK_DIR)
    os.close(fd)
    try:
        await backend(target).get(name, path)
    except (TargetError, Exception) as e:  # noqa: BLE001
        os.unlink(path)
        raise HTTPException(400, f"Abruf fehlgeschlagen: {e}")
    return path


@router.get("/targets/{tid}/download")
async def download(tid: int, name: str, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = _get(db, BackupTarget, tid)
    path = await _fetch(t, name)
    audit(user, "backup_download", f"{t.name}/{name}")
    return FileResponse(path, filename=name, media_type="application/octet-stream",
                        background=BackgroundTask(os.unlink, path))


class RestoreIn(BaseModel):
    target_id: int
    name: str
    password: str | None = None


@router.post("/restore")
async def restore_from_target(data: RestoreIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = _get(db, BackupTarget, data.target_id)
    path = await _fetch(t, data.name)
    try:
        info = backup.stage_restore(path, data.password)
    except backup.BackupError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Wiederherstellung fehlgeschlagen: {e}")
    finally:
        os.unlink(path)
    audit(user, "backup_restore", f"{t.name}/{data.name}")
    backup.schedule_restart()
    return {"ok": True, "manifest": info}


@router.post("/restore/upload")
async def restore_upload(file: UploadFile, password: str = Form(""), user=Depends(require("admin"))):
    backup.WORK_DIR.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=backup.WORK_DIR)
    try:
        with os.fdopen(fd, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
        info = backup.stage_restore(path, password or None)
    except backup.BackupError as e:
        raise HTTPException(400, str(e))
    finally:
        os.unlink(path)
    audit(user, "backup_restore", f"Upload {file.filename}")
    backup.schedule_restart()
    return {"ok": True, "manifest": info}
