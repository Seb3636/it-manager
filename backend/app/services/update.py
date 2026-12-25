"""Selbst-Update des IT-Managers.

- Versions-Check gegen GitHub (öffentliches Repo, kein Token) – stündlich vom Scheduler.
- Komplett-Backup von /data VOR dem Update (in der Web-UI herunterladbar).
- Apply über einen kurzlebigen Sibling-Updater-Container (Docker-Socket): git -> build -> up -d.
  Der Updater überlebt den Neustart des it-manager-Containers und schreibt Log/Status in /data/updates.

Sicherheit: Alle auslösenden Endpunkte sind admin-only (siehe routers/update.py). Der Docker-Socket wird
bewusst in den Container gemountet (compose.yaml).
"""
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from ..config import DATA_DIR
from ..security import get_setting, set_setting

log = logging.getLogger("itm.update")

REPO = os.environ.get("ITM_UPDATE_REPO", "Seb3636/it-manager")
BRANCH = os.environ.get("ITM_UPDATE_BRANCH", "main")
UPDATER_IMAGE = os.environ.get("ITM_UPDATER_IMAGE", "docker:27-cli")
UPDATES_DIR = DATA_DIR / "updates"
STATE_FILE = UPDATES_DIR / "update_state.json"
LOG_FILE = UPDATES_DIR / "update.log"
KEEP_BACKUPS = 5
USER_AGENT = "it-manager-update-check"  # generisch – niemals Nutzer-/Mail-Daten senden
# Ordner in /data, die NICHT ins Pre-Update-Backup gehören (bereits eigene/riesige Archive bzw. temporär)
BACKUP_SKIP = {"updates", "backups", "backup-work"}


def current() -> dict:
    commit = os.environ.get("ITM_COMMIT") or "unknown"
    known = commit != "unknown"
    return {"commit": commit, "short": commit[:10] if known else "unbekannt",
            "known": known, "build_time": os.environ.get("ITM_BUILD_TIME") or None}


# ------------------------------------------------------------------ Status-/Log-Dateien
def _read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _write_state(**kw):
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    st = _read_state()
    st.update(kw)
    st["updated"] = datetime.now(timezone.utc).isoformat()
    # atomar ersetzen: die Web-UI liest alle paar Sekunden und darf nie eine halb geschriebene Datei sehen
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, STATE_FILE)


def _log(msg: str):
    with LOG_FILE.open("a") as f:
        f.write(f"[{datetime.now():%H:%M:%S}] {msg}\n")


def _age(iso: str | None) -> float:
    """Sekunden seit einem ISO-Zeitstempel (unlesbar/fehlt -> sehr alt)."""
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


# ------------------------------------------------------------------ Check gegen GitHub
async def check(force: bool = False) -> dict:
    cur = current()["commit"]
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}",
                            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
            r.raise_for_status()
            d = r.json()
            # Abweichender Commit heißt nicht automatisch „neuer“: GitHub liefert den Branch-Stand bis zu einer Minute
            # verzögert, direkt nach einem Update kann der installierte Stand also schon weiter sein.
            available = cur != "unknown" and d["sha"] != cur
            if available:
                cmp = await c.get(f"https://api.github.com/repos/{REPO}/compare/{cur}...{d['sha']}",
                                  headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
                if cmp.status_code == 200:  # sonst (lokaler, nicht gepushter Commit o. Ä.) beim einfachen Vergleich bleiben
                    available = cmp.json().get("ahead_by", 1) > 0
        info = {"sha": d["sha"], "short": d["sha"][:10],
                "message": (d["commit"]["message"] or "").splitlines()[0][:200],
                "date": d["commit"]["committer"]["date"]}
    except Exception as e:  # noqa: BLE001
        log.warning("Update-Check fehlgeschlagen: %s", e)
        # letztes gutes Ergebnis behalten – sonst verschwindet ein bekanntes Update bei jedem Netzaussetzer
        prev = get_setting("update_last_check") or {}
        set_setting("update_last_check", {**prev, "at": datetime.now(timezone.utc).isoformat(), "error": str(e)[:200]})
        return {"ok": False, "error": str(e)[:200]}

    set_setting("update_last_check", {"at": datetime.now(timezone.utc).isoformat(),
                                      "latest": info, "current": cur, "available": available})
    if available:
        last = get_setting("update_last_notified") or ""
        if last != info["sha"]:
            set_setting("update_last_notified", info["sha"])
            await _notify(info)
    return {"ok": True, "available": available, "latest": info, "current": cur}


async def poll():
    await check()


async def _notify(info: dict):
    from .alerts import notify_event
    msg = ("Für den IT-Manager ist eine neuere Version verfügbar.\n\n"
           f"Neueste Version: {info['short']} – {info['message']}\n"
           f"Aktuell installiert: {current()['short']}\n\n"
           "Installation in der Weboberfläche unter Einstellungen → Update.")
    try:
        await notify_event("update_available", "Update verfügbar", msg, severity="warning")
    except Exception as e:  # noqa: BLE001
        log.warning("Update-Benachrichtigung fehlgeschlagen: %s", e)


# ------------------------------------------------------------------ Komplett-Backup (/data)
def backup_dict(p: Path) -> dict:
    s = p.stat()
    return {"name": p.name, "size": s.st_size,
            "created": datetime.fromtimestamp(s.st_mtime, timezone.utc).isoformat()}


def list_backups() -> list:
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    return [backup_dict(p) for p in sorted(UPDATES_DIR.glob("update-*.tar.gz"), reverse=True)]


def make_backup() -> dict:
    """Konsistentes Voll-Archiv von /data (DB via sqlite-backup, dann alle übrigen Dateien)."""
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    name = f"update-{datetime.now():%Y%m%d-%H%M%S}.tar.gz"
    dest = UPDATES_DIR / name
    with tempfile.TemporaryDirectory() as td:
        dbcopy = Path(td) / "itm.db"
        src = sqlite3.connect(DATA_DIR / "itm.db")
        dst = sqlite3.connect(dbcopy)
        src.backup(dst)
        dst.close()
        src.close()
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(dbcopy, arcname="itm.db")
            for p in sorted(DATA_DIR.iterdir()):
                if p.name.startswith("itm.db") or p.name in BACKUP_SKIP:  # Live-DB separat; eigene/große/temp-Ordner auslassen
                    continue
                tar.add(p, arcname=p.name)
    for old in sorted(UPDATES_DIR.glob("update-*.tar.gz"))[:-KEEP_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass
    log.info("Pre-Update-Backup erstellt: %s (%d Bytes)", name, dest.stat().st_size)
    return backup_dict(dest)


# ------------------------------------------------------------------ Apply über Sibling-Container
def _busy_runs() -> int:
    from sqlalchemy import func, select
    from ..db import session
    from ..models import BackupRun, JobRun
    with session() as db:
        return int((db.scalar(select(func.count()).select_from(JobRun).where(JobRun.status == "running")) or 0)
                   + (db.scalar(select(func.count()).select_from(BackupRun).where(BackupRun.status == "running")) or 0))


# Läuft im Updater-Container als root (REPO_DIR, BRANCH, BACKUP kommen aus der Umgebung); Log/Status in data/updates.
# - safe.directory: das Repo gehört dem Host-Benutzer, git verweigert sonst („dubious ownership“).
# - Danach gehen .git und die versionierten Dateien an den Besitzer zurück, damit git auf dem Host weiter ohne sudo geht.
UPDATER_SCRIPT = r"""
cd "$REPO_DIR" || exit 1
(
  set -e
  command -v git >/dev/null 2>&1 || apk add --no-cache git >/dev/null 2>&1
  git config --global --add safe.directory "$REPO_DIR"
  echo '--- git fetch ---'
  git fetch origin --prune
  git reset --hard "origin/$BRANCH"
  echo '--- build ---'
  docker compose build --build-arg ITM_COMMIT="$(git rev-parse HEAD)" \
    --build-arg ITM_BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)" it-manager
  echo '--- up ---'
  docker compose up -d it-manager
  echo '--- fertig ---'
) >> data/updates/update.log 2>&1
rc=$?
owner=$(stat -c %u:%g .)
chown -R "$owner" .git
git ls-files -z | xargs -0 chown -h "$owner"
git ls-tree -rdz --name-only HEAD | xargs -0 chown "$owner"
[ $rc -eq 0 ] && state=done || state=failed
printf '{"state":"%s","rc":%s,"commit":"%s","backup":"%s","started":"%s","finished":"%s"}' \
  "$state" "$rc" "$(git rev-parse HEAD 2>/dev/null || echo unknown)" "$BACKUP" "$STARTED" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  > data/updates/update_state.new
chown "$(stat -c %u:%g data/updates)" data/updates/update_state.new
mv -f data/updates/update_state.new data/updates/update_state.json
"""


UPDATER_PREFIX = "it-manager-updater-"
_start_lock = threading.Lock()
_preparing = False  # Backup/Updater-Start läuft gerade in DIESEM Prozess


def _updater_alive() -> bool:
    import docker
    client = docker.from_env()
    try:
        return bool(client.containers.list(filters={"name": UPDATER_PREFIX}))
    finally:
        client.close()


def _reconcile() -> dict:
    """Status lesen und hängengebliebene Vorgänge auflösen (Prozess-Neustart im Backup, Updater abgeschossen).

    Ohne das bliebe „läuft …“ für immer stehen und jedes weitere Update würde abgelehnt."""
    st = _read_state()
    if st.get("state") not in ("backup", "running") or _preparing or _age(st.get("updated")) < 60:
        return st
    if st["state"] == "running":
        try:
            if _updater_alive():
                return st
        except Exception as e:  # noqa: BLE001
            log.warning("Updater-Status nicht prüfbar: %s", e)
            return st
        if _read_state().get("state") != "running":  # Updater ist genau dazwischen fertig geworden
            return _read_state()
    _write_state(state="failed", error="Der Vorgang wurde unterbrochen (Neustart oder Updater-Container beendet).",
                 finished=datetime.now(timezone.utc).isoformat())
    return _read_state()


def start_update(force: bool = False) -> dict:
    """Prüft die Voraussetzungen und startet Backup + Updater im Hintergrund.

    Das Backup kann Minuten dauern; würde die Anfrage so lange offen bleiben, bricht ein Reverse Proxy sie ab
    und die Web-UI bekommt vom laufenden Update nichts mit."""
    global _preparing
    with _start_lock:
        ctx = _precheck(force)
        started = datetime.now(timezone.utc).isoformat()
        _write_state(state="backup", started=started, backup=None, rc=None, commit=None, finished=None, error=None)
        LOG_FILE.write_text("")
        _log("Backup wird erstellt …")
        _preparing = True
    threading.Thread(target=_run_update, args=(*ctx, started), name="self-update", daemon=True).start()
    return {"ok": True, "state": "backup"}


def _precheck(force: bool) -> tuple[str, str]:
    st = _reconcile()
    if st.get("state") in ("backup", "running"):
        raise RuntimeError("Es läuft bereits ein Update.")
    if not force:
        busy = _busy_runs()
        if busy:
            raise RuntimeError(f"{busy} laufende(r) Lauf/Läufe – der Neustart würde sie abbrechen. "
                               "Mit „erzwingen“ trotzdem starten.")
    import docker  # lazy – nur wenn wirklich aktualisiert wird

    client = docker.from_env()
    cid = os.environ.get("HOSTNAME") or ""
    try:
        me = client.containers.get(cid)
        labels = me.labels or {}
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Eigener Container nicht auffindbar ({e}). Docker-Socket gemountet?") from e
    project = labels.get("com.docker.compose.project") or os.environ.get("COMPOSE_PROJECT_NAME") or "it-manager"
    workdir = labels.get("com.docker.compose.project.working_dir") or os.environ.get("ITM_REPO_DIR")
    if not workdir:
        raise RuntimeError("Repo-Pfad nicht ermittelbar (Compose-Label fehlt, ITM_REPO_DIR nicht gesetzt).")

    return project, workdir


def _run_update(project: str, workdir: str, started: str):
    global _preparing
    try:
        import docker

        # 1) Backup zuerst (in-App)
        bkp = make_backup()
        _log(f"Backup fertig: {bkp['name']} ({bkp['size']} Bytes)")
        _write_state(state="running", backup=bkp["name"])

        # 2) Updater-Container (detached, überlebt den Neustart). Das Repo wird unter SEINEM Host-Pfad gemountet:
        #    Compose löst ./data relativ zum Arbeitsverzeichnis auf und reicht den Pfad an den Docker-Dienst des Hosts
        #    weiter. Unter einem anderen Pfad bekäme der neue Container ein leeres /data statt der echten Daten.
        docker.from_env().containers.run(
            UPDATER_IMAGE, command=["sh", "-c", UPDATER_SCRIPT], detach=True, remove=True,
            name=f"{UPDATER_PREFIX}{int(time.time())}", working_dir=workdir,
            environment={"COMPOSE_PROJECT_NAME": project, "REPO_DIR": workdir, "BRANCH": BRANCH,
                         "BACKUP": bkp["name"], "STARTED": started},
            volumes={
                "/var/run/docker.sock": {"bind": "/var/run/docker.sock", "mode": "rw"},
                workdir: {"bind": workdir, "mode": "rw"},
            },
        )
        log.info("Updater-Container gestartet (Projekt=%s, Repo=%s)", project, workdir)
    except Exception as e:  # noqa: BLE001
        log.exception("Update-Start fehlgeschlagen")
        _write_state(state="failed", error=f"Update-Start fehlgeschlagen: {e}"[:300],
                     finished=datetime.now(timezone.utc).isoformat())
        try:
            _log(f"FEHLER: {e}")
        except OSError:
            pass
    finally:
        _preparing = False


# ------------------------------------------------------------------ Status für die Web-UI
def status() -> dict:
    lc = get_setting("update_last_check") or {}
    st = _reconcile()
    cur = current()
    # Ergebnis einer Prüfung gilt nur für die Version, mit der sie lief: direkt nach einem Update steht dort noch
    # „verfügbar“ von vorher. Die nächste Prüfung läuft kurz nach dem Start (scheduler) bzw. beim Öffnen der Seite.
    fresh = lc.get("current") == cur["commit"]
    log_txt = ""
    try:
        log_txt = LOG_FILE.read_text()[-8000:]
    except Exception:  # noqa: BLE001
        pass
    return {
        "current": cur, "repo": REPO, "branch": BRANCH,
        "last_check": lc, "latest": lc.get("latest"), "available": fresh and bool(lc.get("available")), "check_stale": not fresh,
        "update": {k: st.get(k) for k in ("state", "backup", "rc", "commit", "started", "finished", "error")},
        "log": log_txt, "backups": list_backups(),
    }
