from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import scheduler as sched
from ..db import get_db
from ..models import Job, JobRun, Script
from ..security import audit, current_user, require
from ..services.runner import execute, resolve_hosts, run_dict, run_job

router = APIRouter(prefix="/api", tags=["automation"])


def _get(db, model, id_):
    obj = db.get(model, id_)
    if not obj:
        raise HTTPException(404)
    return obj


# ------------------------------------------------------------------ scripts
class ScriptIn(BaseModel):
    name: str
    description: str | None = None
    interpreter: str = "bash"
    content: str = ""
    sudo: bool = False
    timeout: int = 600


def script_dict(s: Script) -> dict:
    return {"id": s.id, "name": s.name, "description": s.description, "interpreter": s.interpreter,
            "content": s.content, "sudo": s.sudo, "timeout": s.timeout, "updated": s.updated}


@router.get("/scripts")
def list_scripts(db: Session = Depends(get_db), _=Depends(current_user)):
    return [script_dict(s) for s in db.scalars(select(Script).order_by(Script.name))]


@router.post("/scripts")
def create_script(data: ScriptIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    s = Script(**data.model_dump())
    db.add(s)
    db.commit()
    audit(user, "script_created", s.name)
    return script_dict(s)


@router.put("/scripts/{sid}")
def update_script(sid: int, data: ScriptIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    s = _get(db, Script, sid)
    for k, v in data.model_dump().items():
        setattr(s, k, v)
    db.commit()
    audit(user, "script_updated", s.name)
    return script_dict(s)


@router.delete("/scripts/{sid}")
def delete_script(sid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    s = _get(db, Script, sid)
    for j in db.scalars(select(Job).where(Job.script_id == sid)):
        sched.remove_job(j.id)
    db.delete(s)
    db.commit()
    audit(user, "script_deleted", s.name)
    return {"ok": True}


class RunIn(BaseModel):
    host_ids: list[int] = []
    tags: list[str] = []


@router.post("/scripts/{sid}/run")
async def run_script(sid: int, data: RunIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    s = _get(db, Script, sid)
    hosts = resolve_hosts(data.host_ids, data.tags)
    if not hosts:
        raise HTTPException(400, "Keine Hosts gewählt")
    audit(user, "script_run", s.name, ", ".join(h.name for h in hosts))
    return {"run_id": await execute(s.name, hosts, user.username, script=s)}


class CommandIn(RunIn):
    command: str
    sudo: bool = False
    timeout: int = 300


@router.post("/commands/run")
async def run_command(data: CommandIn, user=Depends(require("operator"))):
    hosts = resolve_hosts(data.host_ids, data.tags)
    if not hosts:
        raise HTTPException(400, "Keine Hosts gewählt")
    audit(user, "command_run", ", ".join(h.name for h in hosts), data.command)
    return {"run_id": await execute(f"$ {data.command[:80]}", hosts, user.username, command=data.command,
                                    sudo=data.sudo, timeout=data.timeout)}


# ------------------------------------------------------------------ jobs
class JobIn(BaseModel):
    name: str
    script_id: int
    host_ids: list[int] = []
    tags: list[str] = []
    cron: str = ""
    trigger: str = "cron"  # cron | online
    online_mode: str = "once"  # once | every
    enabled: bool = True
    notify_on_failure: bool = True


def job_dict(j: Job) -> dict:
    d = {"id": j.id, "name": j.name, "script_id": j.script_id, "host_ids": j.host_ids, "tags": j.tags,
         "cron": j.cron, "trigger": j.trigger or "cron", "online_mode": j.online_mode or "once",
         "enabled": j.enabled, "notify_on_failure": j.notify_on_failure,
         "last_run": j.last_run, "last_status": j.last_status, "next_run": sched.next_run(j.id)}
    if (j.trigger or "cron") == "online" and (j.online_mode or "once") == "once":
        targets = resolve_hosts(j.host_ids, j.tags)
        state = j.online_state or {}
        d["online_progress"] = [{"host_id": h.id, "host": h.name, "status": state.get(str(h.id), "pending")} for h in targets]
    return d


def _check_job(data: "JobIn"):
    if data.trigger not in ("cron", "online") or data.online_mode not in ("once", "every"):
        raise HTTPException(400, "Ungültiger Auslöser")
    if data.trigger == "cron":
        _check_cron(data.cron)
    if not data.host_ids and not data.tags:
        raise HTTPException(400, "Mindestens einen Host oder Tag wählen")


def _check_cron(expr: str):
    try:
        CronTrigger.from_crontab(expr)
    except ValueError as e:
        raise HTTPException(400, f"Ungültiger Cron-Ausdruck: {e}")


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db), _=Depends(current_user)):
    return [job_dict(j) for j in db.scalars(select(Job).order_by(Job.name))]


@router.post("/jobs")
def create_job(data: JobIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _check_job(data)
    j = Job(**data.model_dump())
    db.add(j)
    db.commit()
    sched.sync_job(j)
    audit(user, "job_created", j.name, j.cron)
    return job_dict(j)


@router.put("/jobs/{jid}")
def update_job(jid: int, data: JobIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _check_job(data)
    j = _get(db, Job, jid)
    if (j.trigger or "cron", j.online_mode or "once", j.script_id) != (data.trigger, data.online_mode, data.script_id):
        j.online_state = {}  # new definition: every host runs again
    for k, v in data.model_dump().items():
        setattr(j, k, v)
    db.commit()
    sched.sync_job(j)
    audit(user, "job_updated", j.name)
    return job_dict(j)


@router.delete("/jobs/{jid}")
def delete_job(jid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    j = _get(db, Job, jid)
    sched.remove_job(jid)
    db.delete(j)
    db.commit()
    audit(user, "job_deleted", j.name)
    return {"ok": True}


@router.post("/jobs/{jid}/reset")
def reset_online(jid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """'Once' jobs: run again on every target host the next time it is online."""
    j = _get(db, Job, jid)
    j.online_state = {}
    db.commit()
    audit(user, "job_reset", j.name)
    return job_dict(j)


@router.post("/jobs/{jid}/run")
async def trigger_job(jid: int, user=Depends(require("operator"))):
    run_id = await run_job(jid, user.username)
    if not run_id:
        raise HTTPException(404)
    return {"run_id": run_id}


# ------------------------------------------------------------------ runs
@router.get("/runs")
def list_runs(limit: int = 100, job_id: int | None = None, db: Session = Depends(get_db), _=Depends(current_user)):
    q = select(JobRun).order_by(JobRun.id.desc()).limit(min(limit, 500))
    if job_id:
        q = q.where(JobRun.job_id == job_id)
    return [run_dict(r, full=False) for r in db.scalars(q)]


@router.get("/runs/active")
def active_runs(db: Session = Depends(get_db), _=Depends(current_user)):
    """Currently running work per host (for activity badges)."""
    out = {}
    for r in db.scalars(select(JobRun).where(JobRun.status == "running")):
        for hid, res in (r.results or {}).items():
            if res.get("status") == "running":
                out[hid] = {"run_id": r.id, "title": r.title, "progress": res.get("progress")}
    return out


@router.get("/runs/{rid}")
def get_run(rid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    return run_dict(_get(db, JobRun, rid))
