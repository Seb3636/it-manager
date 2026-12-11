"""Docker-Bereich (Dockge-artig): host-übergreifende Übersicht der Compose-Stacks sowie
Compose-Datei lesen/schreiben + Redeploy und das Anlegen neuer Stacks. Container-Aktionen,
Container-Logs und compose up/down/pull/restart laufen über die bestehenden `hosts`-Endpunkte;
das Container-Terminal („Bash") ebenfalls (`/api/hosts/{hid}/docker/{container}/terminal`)."""
import logging
import os
import re
import secrets
import shlex

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Host
from ..security import audit, require
from ..services import tenancy
from ..services.runner import execute
from ..sshutil import SSHError, connect, put_file, run

log = logging.getLogger("itm.docker")
router = APIRouter(prefix="/api/docker", tags=["docker"])

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")       # compose project / stack names
REF_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]*$")   # git branch/tag/commit (never starts with '-')
REPO_RE = re.compile(r"^(https?://|ssh://|git://|git@)[^\s`$\\]+$")   # http(s)/ssh/git url, no shell/space chars
COMPOSE_NAMES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
MAX_COMPOSE = 512 * 1024


def _check_name(name: str):
    if not name or not NAME_RE.match(name):
        raise HTTPException(400, "Ungültiger Name (erlaubt: Buchstaben, Ziffern, . _ -)")


def _safe_repo_url(url: str) -> str:
    """Strip any embedded credentials so the URL can be logged/audited safely."""
    return re.sub(r"(://)[^/@]*@", r"\1", url or "")


def _check_dir(path: str):
    if not path or not path.startswith("/") or "\0" in path or ".." in path.split("/"):
        raise HTTPException(400, "Ungültiges Verzeichnis (absoluter Pfad ohne „..“ erforderlich)")


def _visible_hosts(db: Session, request: Request, user) -> list[Host]:
    q = tenancy.where(select(Host).order_by(Host.name), Host, tenancy.selection(request, user))
    return list(db.scalars(q))


def _host(db: Session, user, hid: int) -> Host:
    h = db.get(Host, hid)
    if not h or not tenancy.visible(h.customer_id, tenancy.allowed(user)):
        raise HTTPException(404, "Host nicht gefunden")
    if h.platform == "windows":
        raise HTTPException(400, "Docker-Verwaltung nur für Linux-Hosts")
    return h


# ------------------------------------------------------------------ overview (read-only, cheap: from snapshot)
@router.get("/overview")
def overview(request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    out = []
    for h in _visible_hosts(db, request, user):
        if h.platform == "windows":
            continue   # Docker-Verwaltung nur für Linux-Hosts
        dk = (h.snapshot or {}).get("docker")
        if not dk:
            continue
        containers = dk.get("containers") or []
        if not containers and not dk.get("error"):
            continue   # kein Docker im Einsatz → nicht listen
        stacks: dict[str, list] = {}
        loose: list = []
        for c in containers:
            p = c.get("project")
            if p:
                stacks.setdefault(p, []).append(c)
            else:
                loose.append(c)
        out.append({
            "host_id": h.id, "name": h.name, "platform": h.platform or "linux",
            "status": h.status, "customer_id": h.customer_id, "transport": h.transport or "ssh",
            "error": dk.get("error"),
            "stacks": [{"project": p, "containers": sorted(v, key=lambda x: x.get("name") or "")}
                       for p, v in sorted(stacks.items())],
            "loose": sorted(loose, key=lambda x: x.get("name") or ""),
        })
    return out


# ------------------------------------------------------------------ locate a stack's compose file on the host
async def _locate(h: Host, project: str) -> tuple[str, str]:
    """Returns (working_dir, compose_file_path) from the compose labels of one of the stack's
    containers (works for stopped containers too). Empty strings when the stack can't be found."""
    p = shlex.quote(project)
    fmt = ('{{index .Config.Labels "com.docker.compose.project.working_dir"}}\t'
           '{{index .Config.Labels "com.docker.compose.project.config_files"}}')
    r = await run(h, "docker ps -aq --filter label=com.docker.compose.project=" + p
                  + " | head -1 | xargs -r docker inspect --format " + shlex.quote(fmt),
                  sudo=True, timeout=30)
    line = (r.stdout or "").strip().splitlines()
    if not line:
        return "", ""
    workdir, _, cfg = line[0].partition("\t")
    workdir = workdir.strip()
    first = (cfg.split(",")[0]).strip()
    if first and not first.startswith("/") and workdir:
        first = workdir.rstrip("/") + "/" + first
    return workdir, first


# ------------------------------------------------------------------ compose file: read
@router.get("/{hid}/compose/{project}")
async def compose_get(hid: int, project: str, db: Session = Depends(get_db),
                      user=Depends(require("operator"))):
    _check_name(project)
    h = _host(db, user, hid)
    try:
        workdir, path = await _locate(h, project)
        if not path:
            raise HTTPException(404, "Compose-Datei nicht gefunden (Stack evtl. entfernt oder ohne Compose).")
        r = await run(h, f"cat {shlex.quote(path)}", sudo=True, timeout=30)
    except SSHError as e:
        raise HTTPException(400, str(e))
    if r.exit_status != 0:
        raise HTTPException(400, r.stderr or "Compose-Datei konnte nicht gelesen werden")
    if len(r.stdout) > MAX_COMPOSE:
        raise HTTPException(400, "Compose-Datei zu groß zum Bearbeiten")
    return {"workdir": workdir, "file": path, "content": r.stdout}


# ------------------------------------------------------------------ compose file: write (+ optional redeploy)
class ComposeIn(BaseModel):
    content: str
    deploy: bool = False


async def _write_file(h: Host, dest: str, content: str, backup: bool):
    """Write a file on the host as root (agent) or via sudo (SSH), keeping a timestamped backup."""
    conn = await connect(h)
    try:
        tmp = f"/tmp/.itm-compose-{secrets.token_hex(8)}"
        await put_file(conn, tmp, content.encode(), 0o600)
        d = shlex.quote(os.path.dirname(dest) or "/")
        dq, tq = shlex.quote(dest), shlex.quote(tmp)
        bak = (f"{{ [ -f {dq} ] && cp -p {dq} {dq}.itm-bak-$(date +%Y%m%d%H%M%S) || true; }} && "
               if backup else "")
        r = await run(h, f"mkdir -p {d} && {bak}cp {tq} {dq}", sudo=True, timeout=60, conn=conn)
        await run(h, f"rm -f {tq}", conn=conn, timeout=20)   # tmp is owned by the login user
        return r
    finally:
        conn.close()


@router.put("/{hid}/compose/{project}")
async def compose_put(hid: int, project: str, data: ComposeIn, db: Session = Depends(get_db),
                      user=Depends(require("operator"))):
    _check_name(project)
    if len(data.content.encode()) > MAX_COMPOSE:
        raise HTTPException(400, "Compose-Datei zu groß")
    h = _host(db, user, hid)
    try:
        workdir, path = await _locate(h, project)
        if not path:
            raise HTTPException(404, "Compose-Datei nicht gefunden (Stack evtl. entfernt).")
        r = await _write_file(h, path, data.content, backup=True)
    except SSHError as e:
        raise HTTPException(400, str(e))
    if r.exit_status != 0:
        raise HTTPException(400, r.stderr or "Schreiben fehlgeschlagen")
    audit(user, "compose_edit", f"{h.name}/{project}")   # never log the file content (may hold secrets)
    if not data.deploy:
        return {"ok": True, "file": path}
    cd = shlex.quote(workdir) if workdir else shlex.quote(os.path.dirname(path))
    cmd = f"cd {cd} && docker compose -p {shlex.quote(project)} up -d"
    run_id = await execute(f"compose up -d {project} @ {h.name}", [h], user.username,
                           command=cmd, sudo=True, timeout=900)
    return {"ok": True, "file": path, "run_id": run_id}


# ------------------------------------------------------------------ stack logs (read-only)
@router.get("/{hid}/compose/{project}/logs")
async def compose_logs(hid: int, project: str, tail: int = 300, db: Session = Depends(get_db),
                       user=Depends(require("operator"))):
    _check_name(project)
    h = _host(db, user, hid)
    tail = max(1, min(int(tail), 5000))
    try:
        workdir, path = await _locate(h, project)
        cd = f"cd {shlex.quote(workdir)} && " if workdir else ""
        r = await run(h, f"{cd}docker compose -p {shlex.quote(project)} logs --no-color "
                         f"--timestamps --tail {tail} 2>&1", sudo=True, timeout=60)
    except SSHError as e:
        raise HTTPException(400, str(e))
    return r.as_dict()


# ------------------------------------------------------------------ create a new stack
class StackIn(BaseModel):
    name: str
    dir: str
    content: str


@router.post("/{hid}/stacks")
async def stack_create(hid: int, data: StackIn, db: Session = Depends(get_db),
                       user=Depends(require("operator"))):
    _check_name(data.name)
    _check_dir(data.dir)
    if len(data.content.encode()) > MAX_COMPOSE:
        raise HTTPException(400, "Compose-Datei zu groß")
    if not data.content.strip():
        raise HTTPException(400, "Compose-Inhalt ist leer")
    h = _host(db, user, hid)
    target = os.path.normpath(os.path.join(data.dir, data.name))
    dest = os.path.join(target, "compose.yaml")
    try:
        # don't clobber an existing stack directory with a compose file
        exists = " -o ".join(f"-e {shlex.quote(os.path.join(target, n))}" for n in COMPOSE_NAMES)
        chk = await run(h, f"if [ {exists} ]; then echo EXISTS; fi", sudo=True, timeout=30)
        if "EXISTS" in (chk.stdout or ""):
            raise HTTPException(409, f"In {target} existiert bereits eine Compose-Datei")
        r = await _write_file(h, dest, data.content, backup=False)
    except SSHError as e:
        raise HTTPException(400, str(e))
    if r.exit_status != 0:
        raise HTTPException(400, r.stderr or "Anlegen fehlgeschlagen")
    audit(user, "stack_create", f"{h.name}/{data.name} ({target})")
    cmd = f"cd {shlex.quote(target)} && docker compose -p {shlex.quote(data.name)} up -d"
    run_id = await execute(f"neuer Stack {data.name} @ {h.name}", [h], user.username,
                           command=cmd, sudo=True, timeout=900)
    return {"ok": True, "dir": target, "file": dest, "run_id": run_id}


# ------------------------------------------------------------------ create a stack from a Git repository
class GitStackIn(BaseModel):
    repo: str                      # git URL (https/ssh/git)
    name: str                      # stack / compose project name (also the target folder name)
    dir: str                       # parent directory on the host (absolute)
    ref: str | None = None         # optional branch/tag/commit
    subdir: str | None = None      # optional sub-path inside the repo where the compose file lives


@router.post("/{hid}/stacks/from-git")
async def stack_from_git(hid: int, data: GitStackIn, db: Session = Depends(get_db),
                         user=Depends(require("operator"))):
    _check_name(data.name)
    _check_dir(data.dir)
    repo = (data.repo or "").strip()
    if not REPO_RE.match(repo):
        raise HTTPException(400, "Ungültige Repository-URL (http(s)://, ssh:// oder git@… erwartet)")
    ref = (data.ref or "").strip()
    if ref and not REF_RE.match(ref):
        raise HTTPException(400, "Ungültiger Branch/Tag/Commit")
    subdir = (data.subdir or "").strip().strip("/")
    if subdir and (".." in subdir.split("/") or "\0" in subdir):
        raise HTTPException(400, "Ungültiger Unterordner")
    h = _host(db, user, hid)
    target = os.path.normpath(os.path.join(data.dir, data.name))
    workdir = os.path.normpath(os.path.join(target, subdir)) if subdir else target
    try:
        chk = await run(h, f"if [ -e {shlex.quote(target)} ] && [ -n \"$(ls -A {shlex.quote(target)} 2>/dev/null)\" ]; "
                           f"then echo EXISTS; fi; command -v git >/dev/null 2>&1 || echo NOGIT", sudo=True, timeout=30)
    except SSHError as e:
        raise HTTPException(400, str(e))
    if "NOGIT" in (chk.stdout or ""):
        raise HTTPException(400, "Auf dem Host ist kein git installiert")
    if "EXISTS" in (chk.stdout or ""):
        raise HTTPException(409, f"Zielverzeichnis {target} existiert bereits und ist nicht leer")
    branch = f"--branch {shlex.quote(ref)} " if ref else ""
    # `--` trennt Optionen von Argumenten (kein Options-Injection über die URL); --depth 1 = flacher Klon
    clone = f"git clone --depth 1 {branch}-- {shlex.quote(repo)} {shlex.quote(target)}"
    up = f"cd {shlex.quote(workdir)} && docker compose -p {shlex.quote(data.name)} up -d"
    cmd = f"set -e; {clone}; {up}"
    audit(user, "stack_from_git", f"{h.name}/{data.name} ({target}) <- {_safe_repo_url(repo)}")
    run_id = await execute(f"Git-Stack {data.name} @ {h.name}", [h], user.username,
                           command=cmd, sudo=True, timeout=1800)
    return {"ok": True, "dir": target, "workdir": workdir, "run_id": run_id}
