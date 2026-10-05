"""Run scripts / ad-hoc commands on multiple hosts in parallel and record JobRuns.

Execution is detached on the host (see sshutil.run_detached): output is streamed live to the browser,
progress is derived from the output (apt/dnf), and runs survive restarts of this server (resume_orphans).
"""
import asyncio
import logging
import re
import time
from datetime import datetime, timezone

from sqlalchemy import select

from ..db import session
from ..models import Host, Job, JobRun, Script
from ..sshutil import SSHError, reattach, run_detached
from ..ws import hub

log = logging.getLogger("itm.runner")
MAX_PARALLEL = 10
MAX_OUTPUT = 200_000
_busy: dict[int, int] = {}  # host_id -> run_id for exclusive operations (package management)


def resolve_hosts(host_ids: list[int], tags: list[str]) -> list[Host]:
    with session() as db:
        hosts = db.scalars(select(Host)).all()
    return [h for h in hosts if h.id in (host_ids or []) or (tags and set(tags) & set(h.tags or []))]


def busy_hosts(host_ids) -> dict[int, int]:
    return {h: r for h, r in _busy.items() if h in host_ids}


def run_dict(r: JobRun, full=True) -> dict:
    d = {"id": r.id, "job_id": r.job_id, "title": r.title, "triggered_by": r.triggered_by,
         "started": r.started, "finished": r.finished, "status": r.status}
    if full:
        d["results"] = r.results
    else:
        d["hosts"] = len(r.results or {})
        d["progress"] = _overall(r.results or {})
    return d


def _overall(results: dict) -> int | None:
    vals = [v.get("progress", {}).get("pct") for v in results.values() if v.get("status") == "running"]
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals)) if vals else None


# ------------------------------------------------------------------ progress detection
RE_APT_PLAN = re.compile(r"^(\d+) upgraded, (\d+) newly installed, (\d+) to remove")
RE_DNF_PLAN = re.compile(r"^(Upgrade|Install|Remove)\s+(\d+) Packages?", re.I)
RE_DNF_STEP = re.compile(r"^\s*(Upgrading|Installing|Cleanup|Removing|Verifying)\s*:.*?(\d+)/(\d+)\s*$")


class Progress:
    """Estimates progress from package manager output; generic commands only get phase/last line."""

    def __init__(self):
        self.total = 0
        self.unpacked = self.configured = self.downloaded = 0
        self.phase = "Starte"
        self.current = ""
        self.pct = None
        self.started = time.time()
        self.first_step = None

    def feed(self, text: str):
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            self.current = line[:160]
            if m := RE_APT_PLAN.match(line):
                total = int(m.group(1)) + int(m.group(2)) + int(m.group(3))
                if total == 0:
                    if not self.total:  # nothing to do at all (a later "0 upgraded" e.g. from autoremove is ignored)
                        self.phase, self.pct = "Nichts zu tun", 100
                    continue
                # new plan (e.g. dist-upgrade after an earlier apt call) -> restart counting
                self.total, self.downloaded, self.unpacked, self.configured = total, 0, 0, 0
                self.first_step = None
                self.phase = f"{total} Pakete geplant"
            elif line.startswith("Get:"):
                self.downloaded += 1
                self.phase = "Download"
            elif line.startswith(("Unpacking ", "Removing ")):
                self.unpacked += 1
                self.phase = "Entpacken"
            elif line.startswith("Setting up "):
                self.configured += 1
                self.phase = "Konfigurieren"
            elif line.startswith("Processing triggers"):
                self.phase = "Abschluss (Trigger)"
            elif line.startswith(("Hit:", "Ign:", "Reading package lists")) and not self.total:
                self.phase = "Paketlisten aktualisieren"
            elif m := RE_DNF_STEP.match(line):
                self.phase = m.group(1)
                done, total = int(m.group(2)), int(m.group(3))
                self.total = total
                self.pct = min(99, round(done / total * 100))
            if self.total and self.phase in ("Download", "Entpacken", "Konfigurieren", "Abschluss (Trigger)"):
                # weights: download 20%, unpack 40%, configure 40%
                dl = min(self.downloaded / self.total, 1) * 20
                up = min(self.unpacked / self.total, 1) * 40
                cf = min(self.configured / self.total, 1) * 40
                self.pct = min(99, round(dl + up + cf))
                if self.first_step is None:
                    self.first_step = (time.time(), self.pct)

    def as_dict(self) -> dict:
        eta = None
        if self.pct and self.first_step and self.pct > self.first_step[1] + 3:
            t0, p0 = self.first_step
            rate = (self.pct - p0) / max(time.time() - t0, 1)
            eta = round((100 - self.pct) / rate) if rate > 0 else None
        return {"pct": self.pct, "phase": self.phase, "current": self.current, "total": self.total,
                "unpacked": self.unpacked, "configured": self.configured, "eta": eta}


# ------------------------------------------------------------------ execution
async def execute(title: str, hosts: list[Host], triggered_by: str, *, script: Script | None = None,
                  command: str | dict | None = None, sudo: bool = False, timeout: int = 600,
                  job_id: int | None = None, exclusive: bool = False) -> int:
    """Starts execution in background; returns JobRun id immediately."""
    now = datetime.now(timezone.utc).isoformat()
    with session() as db:
        jr = JobRun(title=title, triggered_by=triggered_by, job_id=job_id,
                    results={str(h.id): {"host": h.name, "status": "running", "started": now,
                                         "sudo": script.sudo if script else sudo} for h in hosts})
        db.add(jr)
        db.commit()
        run_id = jr.id
    if exclusive:
        for h in hosts:
            _busy[h.id] = run_id
    hub.publish("jobrun", {"id": run_id, "status": "running", "title": title})
    asyncio.create_task(_execute(run_id, hosts, script, command, sudo, timeout, job_id))
    return run_id


class _HostRun:
    """Collects output of one host, pushes live chunks + progress, persists periodically."""

    def __init__(self, run_id: int, host: Host):
        self.run_id, self.host = run_id, host
        self.progress = Progress()
        self.output = ""
        self.last_save = 0.0

    async def chunk(self, text: str):
        self.output = (self.output + text)[-MAX_OUTPUT:]
        self.progress.feed(text)
        hub.publish("jobrun_output", {"id": self.run_id, "host_id": self.host.id, "data": text,
                                      "progress": self.progress.as_dict()})
        if time.time() - self.last_save > 3:
            self.last_save = time.time()
            self._save({"stdout": self.output, "progress": self.progress.as_dict()})

    async def pid(self, pid: str):
        self._save({"pid": pid, "tag": _tag(self.run_id, self.host.id)})

    def _save(self, fields: dict):
        with session() as db:
            jr = db.get(JobRun, self.run_id)
            cur = dict(jr.results.get(str(self.host.id), {}))
            cur.update(fields)
            jr.results = {**jr.results, str(self.host.id): cur}
            db.commit()


def _tag(run_id: int, host_id: int) -> str:
    return f"run{run_id}-h{host_id}"


def _finish_host(run_id: int, host: Host, hr: _HostRun, res) -> dict:
    with session() as db:
        jr = db.get(JobRun, run_id)
        cur = dict(jr.results.get(str(host.id), {}))
    started = datetime.fromisoformat(cur["started"]) if cur.get("started") else datetime.now(timezone.utc)
    prog = hr.progress.as_dict()
    if res.exit_status == 0:
        prog["pct"] = 100 if prog["pct"] is not None else None
    prog["phase"] = "Fertig" if res.exit_status == 0 else "Fehlgeschlagen"
    cur.update(exit=res.exit_status, stdout=(res.stdout or hr.output)[-MAX_OUTPUT:], stderr=res.stderr[-50000:],
               status="success" if res.exit_status == 0 else "failed", progress=prog,
               duration=(datetime.now(timezone.utc) - started).total_seconds())
    hr._save(cur)
    hub.publish("jobrun_host", {"id": run_id, "host_id": host.id, "status": cur["status"]})
    return cur


async def _execute(run_id, hosts, script, command, sudo, timeout, job_id):
    sem = asyncio.Semaphore(MAX_PARALLEL)
    results: dict[str, dict] = {}

    async def one(h: Host):
        async with sem:
            hr = _HostRun(run_id, h)
            try:
                env = {"ITM_HOST": h.name, "ITM_HOST_ID": h.id}
                from .monitor import self_host_id
                guard = h.id == self_host_id()
                platform = h.platform or "linux"
                cmd = command.get(platform) if isinstance(command, dict) else command
                if platform == "windows":
                    from . import windows
                    if script and script.interpreter != "powershell":
                        raise RuntimeError("Auf Windows-Hosts laufen nur PowerShell-Skripte (Interpreter „powershell“)")
                    res = await windows.run_detached(h, _tag(run_id, h.id), script.content if script else cmd,
                                                     timeout=script.timeout if script else timeout, env=env,
                                                     on_chunk=hr.chunk, on_pid=hr.pid)
                elif script:
                    res = await run_detached(h, _tag(run_id, h.id), script=script.content, interpreter=script.interpreter,
                                             sudo=script.sudo, timeout=script.timeout, env=env,
                                             on_chunk=hr.chunk, on_pid=hr.pid, self_guard=guard)
                else:
                    res = await run_detached(h, _tag(run_id, h.id), command=cmd, sudo=sudo, timeout=timeout,
                                             env=env, on_chunk=hr.chunk, on_pid=hr.pid, self_guard=guard)
            except Exception as e:  # noqa: BLE001
                from ..sshutil import Result
                res = Result(-1, hr.output, str(e))
            finally:
                was_exclusive = _busy.pop(h.id, None) is not None
            results[str(h.id)] = _finish_host(run_id, h, hr, res)
            if was_exclusive:
                from .monitor import poll_ssh
                asyncio.create_task(poll_ssh(h))

    await asyncio.gather(*(one(h) for h in hosts))
    await _finish_run(run_id, results, job_id)


async def _finish_run(run_id: int, results: dict, job_id: int | None):
    notify = False
    ok = sum(1 for r in results.values() if r["status"] == "success")
    status = "success" if ok == len(results) else "failed" if ok == 0 else "partial"
    with session() as db:
        jr = db.get(JobRun, run_id)
        jr.status = status
        jr.finished = datetime.now(timezone.utc)
        title = jr.title
        if job_id:
            job = db.get(Job, job_id)
            if job:
                job.last_run, job.last_status = jr.finished, status
                notify = job.notify_on_failure
        db.commit()
    hub.publish("jobrun", {"id": run_id, "status": status, "title": title})
    if job_id and status != "success" and notify:
        from .alerts import notify_event
        failed = [f"{r['host']}: exit {r.get('exit')} {(r.get('stderr') or '')[-200:]}" for r in results.values()
                  if r["status"] != "success"]
        await notify_event("job_failed", f"Job fehlgeschlagen: {title}", "\n".join(failed), "warning",
                           host_ids=[int(h) for h, r in results.items() if r["status"] != "success"])


async def resume_orphans():
    """After a restart: re-attach to runs whose processes may still be running on the hosts."""
    with session() as db:
        runs = db.scalars(select(JobRun).where(JobRun.status == "running")).all()
    for jr in runs:
        asyncio.create_task(_resume(jr))


async def _resume(jr: JobRun):
    results: dict[str, dict] = {}

    async def one(hid: str, cur: dict):
        with session() as db:
            host = db.get(Host, int(hid))
        from ..sshutil import Result
        if cur.get("status") != "running":
            results[hid] = cur
            return
        if not host or not cur.get("pid"):
            res = Result(-1, cur.get("stdout", ""), "Unterbrochen durch Neustart des Servers (Prozess nicht nachverfolgbar)")
            hr = _HostRun(jr.id, host) if host else None
            if hr:
                results[hid] = _finish_host(jr.id, host, hr, res)
            else:
                results[hid] = {**cur, "status": "failed"}
            return
        hr = _HostRun(jr.id, host)
        _busy[host.id] = jr.id
        try:
            log.info("Verbinde Lauf %s auf %s erneut (pid %s)", jr.id, host.name, cur["pid"])
            if (host.platform or "linux") == "windows":
                from . import windows
                res = await windows.reattach(host, cur["pid"], on_chunk=hr.chunk)
            else:
                res = await reattach(host, cur.get("tag") or _tag(jr.id, host.id), cur["pid"], bool(cur.get("sudo", True)),
                                     on_chunk=hr.chunk)
        except (SSHError, OSError) as e:
            res = Result(-1, cur.get("stdout", ""), f"Wiederverbinden fehlgeschlagen: {e}")
        finally:
            _busy.pop(host.id, None)
        results[hid] = _finish_host(jr.id, host, hr, res)

    await asyncio.gather(*(one(hid, cur) for hid, cur in (jr.results or {}).items()))
    await _finish_run(jr.id, results, jr.job_id)


async def run_job(job_id: int, triggered_by: str = "scheduler", only: list[Host] | None = None) -> int | None:
    with session() as db:
        job = db.get(Job, job_id)
        if not job:
            return None
        script = db.get(Script, job.script_id)
    hosts = only if only is not None else resolve_hosts(job.host_ids, job.tags)
    if not hosts:
        return None
    return await execute(job.name, hosts, triggered_by, script=script, job_id=job.id)


# ------------------------------------------------------------------ "when the host is online" jobs
ONLINE_DELAY = 20  # seconds after coming online – let SSH and services settle (boot)
_came_online: dict[int, float] = {}  # host_id -> monotonic time of the offline→online transition
_online_running: set[tuple[int, int]] = set()  # (job_id, host_id) currently executing


def host_came_online(host_id: int):
    """Called by monitoring on an offline/unknown → online transition."""
    import time
    _came_online[host_id] = time.monotonic()


async def _run_online(job_id: int, host: Host, mode: str):
    key = (job_id, host.id)
    _online_running.add(key)
    try:
        run_id = await run_job(job_id, "online", only=[host])
        if mode == "once" and run_id:
            # wait for the result: failed hosts are retried the next time they come back online
            while True:
                await asyncio.sleep(5)
                with session() as db:
                    jr = db.get(JobRun, run_id)
                    st = (jr.results or {}).get(str(host.id), {}).get("status") if jr else "failed"
                if st != "running":
                    break
            with session() as db:
                job = db.get(Job, job_id)
                if job:
                    job.online_state = {**(job.online_state or {}), str(host.id): "success" if st == "success" else "failed"}
                    db.commit()
    except Exception:  # noqa: BLE001
        log.exception("Online-Job %s auf %s fehlgeschlagen", job_id, host.name)
    finally:
        _online_running.discard(key)


async def online_sweep():
    import time
    now = time.monotonic()
    with session() as db:
        jobs = db.scalars(select(Job).where(Job.enabled, Job.trigger == "online")).all()
        if not jobs:
            _came_online.clear()
            return
        hosts = {h.id: h for h in db.scalars(select(Host)).all()}
        for h in hosts.values():
            _ = h.credential
        started_once = []
        for job in jobs:
            targets = [h for h in resolve_hosts(job.host_ids, job.tags) if h.id in hosts]
            state = dict(job.online_state or {})
            for h in targets:
                h = hosts[h.id]
                key = (job.id, h.id)
                if key in _online_running or h.status != "online" or h.id in _busy:
                    continue
                fresh = h.id in _came_online and now - _came_online[h.id] >= ONLINE_DELAY
                waiting = h.id in _came_online and now - _came_online[h.id] < ONLINE_DELAY
                if waiting:
                    continue
                if job.online_mode == "every":
                    if fresh:
                        asyncio.create_task(_run_online(job.id, h, "every"))
                    continue
                # once: hosts without result run as soon as they are online; failed ones after their next reconnect
                st = state.get(str(h.id))
                if st == "running":  # interrupted by a restart of IT-Manager -> retry on the next reconnect
                    st = state[str(h.id)] = "failed"
                    started_once.append(job.id)
                if st is None or (st == "failed" and fresh):
                    state[str(h.id)] = "running"
                    started_once.append(job.id)
                    asyncio.create_task(_run_online(job.id, h, "once"))
            if job.id in started_once:
                job.online_state = state
        db.commit()
    for hid in [h for h, t in _came_online.items() if now - t >= ONLINE_DELAY]:
        del _came_online[hid]
