"""Backup jobs: IT-Manager configuration or host directories → (encrypted) archive → backup target, with retention."""
import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import DATA_DIR, LEGO_DIR
from ..crypto import decrypt_json
from ..db import session
from ..models import BackupJob, BackupRun, BackupTarget, Host
from ..ws import hub
from . import backup_crypto
from .backup_targets import backend

log = logging.getLogger("itm.backup")
WORK_DIR = DATA_DIR / "backup-work"
RESTORE_DIR = DATA_DIR / "restore-pending"
METRIC_TABLES = ("metrics", "net_metrics", "notification_log", "audit_log", "job_runs")
_running: set[int] = set()


class BackupError(Exception):
    pass


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "backup"


def mark_interrupted():
    """Runs still marked 'running' at startup were interrupted by a restart."""
    with session() as db:
        for r in db.query(BackupRun).filter(BackupRun.status == "running").all():
            r.status, r.finished = "failed", datetime.now(timezone.utc)
            r.log = (r.log or "") + "\nUnterbrochen durch Neustart des IT-Managers"
        db.commit()


def run_dict(r: BackupRun) -> dict:
    return {"id": r.id, "job_id": r.job_id, "job_name": r.job_name, "target_name": r.target_name, "triggered_by": r.triggered_by,
            "started": r.started, "finished": r.finished, "status": r.status, "filename": r.filename, "size": r.size,
            "encrypted": r.encrypted, "log": r.log}


# ------------------------------------------------------------------ archive builders
def build_itm_archive(dest: Path, include_metrics: bool) -> list[str]:
    """Consistent snapshot of the IT-Manager data directory."""
    notes = []
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as tmp:
        db_copy = Path(tmp) / "itm.db"
        src = sqlite3.connect(DATA_DIR / "itm.db")
        dst = sqlite3.connect(db_copy)
        src.backup(dst)
        src.close()
        # the run creating this snapshot is still "running" inside it – record it as the restored state instead
        dst.execute("UPDATE backup_runs SET status='success', log='Diese Sicherung (Stand der Wiederherstellung)' "
                    "WHERE status='running'")
        dst.commit()
        if not include_metrics:
            for t in METRIC_TABLES:
                try:
                    dst.execute(f"DELETE FROM {t}")
                except sqlite3.OperationalError:
                    pass
            dst.commit()
            dst.execute("VACUUM")
            notes.append("ohne Messwert-Verlauf, Protokolle und Ausführungs-Historie")
        dst.close()
        manifest = {"app": "IT-Manager", "type": "itm-config", "created": datetime.now(timezone.utc).isoformat(),
                    "include_metrics": include_metrics,
                    "contents": ["itm.db", "lego/", "branding/", ".secret_key"]}
        with tarfile.open(dest, "w:gz") as tar:
            info = tarfile.TarInfo("manifest.json")
            data = json.dumps(manifest, indent=2).encode()
            info.size = len(data)
            import io
            tar.addfile(info, io.BytesIO(data))
            tar.add(db_copy, arcname="itm.db")
            for sub in ("lego", "branding", "attachments"):
                if (DATA_DIR / sub).exists():
                    tar.add(DATA_DIR / sub, arcname=sub)
            if (DATA_DIR / ".secret_key").exists():
                tar.add(DATA_DIR / ".secret_key", arcname=".secret_key")
    return notes


async def build_host_archive(job: BackupJob, dest: Path) -> list[str]:
    """tar.gz of directories on a managed host, streamed over SSH (pre/post commands, excludes, sudo)."""
    from ..sshutil import _sudo_prefix, connect, run
    with session() as db:
        host = db.get(Host, job.host_id)
    if not host:
        raise BackupError("Host nicht gefunden")
    if not job.paths:
        raise BackupError("Keine Verzeichnisse angegeben")
    notes = []
    conn = await connect(host)
    try:
        if job.pre_command:
            r = await run(host, job.pre_command, sudo=True, timeout=3600, conn=conn)
            notes.append(f"Vorher-Befehl: Exit {r.exit_status}")
            if not r.ok:
                raise BackupError(f"Vorher-Befehl fehlgeschlagen: {(r.stderr or r.stdout)[-500:]}")
        excludes = " ".join(f"--exclude={shlex.quote(e)}" for e in job.excludes or [])
        paths = " ".join(shlex.quote(p) for p in job.paths)
        tar = f"tar -czf - --ignore-failed-read --warning=no-file-changed {excludes} {paths} 2>/tmp/.itm-tar-err; " \
              f"rc=$?; cat /tmp/.itm-tar-err >&2; rm -f /tmp/.itm-tar-err; exit $rc"
        prefix, stdin = _sudo_prefix(host)
        proc = await conn.create_process(f"{prefix}sh -c {shlex.quote(tar)}", encoding=None)
        if stdin:
            proc.stdin.write(stdin.encode())
        proc.stdin.write_eof()
        size = 0
        with open(dest, "wb") as f:
            while True:
                chunk = await proc.stdout.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                size += len(chunk)
        err = (await proc.stderr.read()).decode(errors="replace")
        await proc.wait()
        rc = proc.exit_status
        if rc not in (0, 1) or size < 20:  # GNU tar: 1 = some files changed while reading (not fatal)
            raise BackupError(f"tar auf {host.name} fehlgeschlagen (Exit {rc}): {err[-800:]}")
        err = "\n".join(l for l in err.splitlines() if "Removing leading" not in l).strip()
        if rc == 1 or err:
            notes.append(f"tar-Hinweise: {err[-400:]}")
    finally:
        try:
            if job.post_command:
                r = await run(host, job.post_command, sudo=True, timeout=3600, conn=conn)
                notes.append(f"Nachher-Befehl: Exit {r.exit_status}")
        finally:
            conn.close()
    return notes


# ------------------------------------------------------------------ run
async def apply_retention(job: BackupJob, be) -> list[str]:
    files = sorted([f for f in await be.list() if f["name"].startswith(slug(job.name) + "_")],
                   key=lambda f: f["name"], reverse=True)  # names contain a sortable timestamp
    keep = files[: max(job.retention_count, 1)] if job.retention_count else files
    if job.retention_days:
        limit = (datetime.now() - timedelta(days=job.retention_days)).strftime("%Y%m%d-%H%M%S")  # names use local time
        keep = [f for f in keep if f["name"].split("_")[-1][:15] >= limit] or files[:1]  # never delete the newest
    removed = []
    for f in files:
        if f not in keep:
            await be.delete(f["name"])
            removed.append(f["name"])
    return removed


async def run_job(job_id: int, triggered_by: str = "scheduler") -> int | None:
    if job_id in _running:
        raise BackupError("Dieser Backup-Job läuft bereits")
    with session() as db:
        job = db.get(BackupJob, job_id)
        if not job:
            return None
        target = db.get(BackupTarget, job.target_id) if job.target_id else None
        run = BackupRun(job_id=job.id, job_name=job.name, target_id=target.id if target else None,
                        target_name=target.name if target else None, triggered_by=triggered_by)
        db.add(run)
        db.commit()
        run_id = run.id
    _running.add(job_id)
    asyncio.create_task(_execute(run_id, job_id))
    hub.publish("backup", {"id": run_id, "status": "running"})
    return run_id


async def _execute(run_id: int, job_id: int):
    started = datetime.now(timezone.utc)
    log_lines, status, size, filename, encrypted = [], "success", None, None, False
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(dir=WORK_DIR))
    try:
        with session() as db:
            job = db.get(BackupJob, job_id)
            target = db.get(BackupTarget, job.target_id) if job.target_id else None
        if not target:
            raise BackupError("Kein Backup-Ziel zugewiesen")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"{slug(job.name)}_{stamp}.tar.gz"
        archive = tmpdir / filename
        if job.kind == "itm":
            log_lines += await asyncio.to_thread(build_itm_archive, archive, job.include_metrics)
        else:
            log_lines += await build_host_archive(job, archive)
        log_lines.append(f"Archiv erstellt: {archive.stat().st_size / 1048576:.1f} MB")
        if job.encrypt:
            pw = decrypt_json(job.secrets).get("password")
            if not pw:
                raise BackupError("Verschlüsselung aktiv, aber kein Passwort hinterlegt")
            enc = tmpdir / (filename + ".enc")
            await asyncio.to_thread(backup_crypto.encrypt_file, str(archive), str(enc), pw)
            archive.unlink()
            archive, filename, encrypted = enc, filename + ".enc", True
            log_lines.append("verschlüsselt (AES-256-GCM)")
        size = archive.stat().st_size
        be = backend(target)
        await be.put(str(archive), filename)
        log_lines.append(f"hochgeladen nach {target.name} ({filename})")
        removed = await apply_retention(job, be)
        if removed:
            log_lines.append(f"Aufbewahrung: {len(removed)} alte Sicherung(en) gelöscht")
    except Exception as e:  # noqa: BLE001
        status = "failed"
        log_lines.append(f"FEHLER: {e}")
        log.warning("Backup-Job %s fehlgeschlagen: %s", job_id, e)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        _running.discard(job_id)
    now = datetime.now(timezone.utc)
    with session() as db:
        run = db.get(BackupRun, run_id)
        run.finished, run.status, run.size, run.filename, run.encrypted = now, status, size, filename, encrypted
        run.log = "\n".join(log_lines)
        job = db.get(BackupJob, job_id)
        if job:
            job.last_run, job.last_status = now, status
            if status == "success":
                job.last_size = size
        db.commit()
        name = run.job_name
    hub.publish("backup", {"id": run_id, "status": status, "job": name})
    # stateful alarm per job: opens on failure, resolves with the next successful run
    from .alerts import evaluate_backup
    await evaluate_backup(job_id, name, status == "failed", "\n".join(log_lines)[-1000:])
    log.info("Backup %s: %s in %.0fs", name, status, (now - started).total_seconds())


# ------------------------------------------------------------------ restore (IT-Manager configuration)
def stage_restore(archive_path: str, password: str | None) -> dict:
    """Validate an IT-Manager backup and stage it; it is applied on the next start."""
    work = Path(tempfile.mkdtemp(dir=WORK_DIR))
    try:
        plain = archive_path
        if backup_crypto.is_encrypted(archive_path):
            if not password:
                raise BackupError("Die Sicherung ist verschlüsselt – Passwort angeben")
            plain = str(work / "plain.tar.gz")
            try:
                backup_crypto.decrypt_file(archive_path, plain, password)
            except backup_crypto.BackupCryptoError as e:
                raise BackupError(str(e)) from e
        try:
            tar = tarfile.open(plain, "r:gz")
        except tarfile.TarError as e:
            raise BackupError(f"Keine gültige Sicherung: {e}") from e
        with tar:
            names = tar.getnames()
            if "manifest.json" not in names or "itm.db" not in names:
                raise BackupError("Keine IT-Manager-Konfigurationssicherung (manifest.json/itm.db fehlen)")
            manifest = json.load(tar.extractfile("manifest.json"))
            if manifest.get("type") != "itm-config":
                raise BackupError("Falscher Sicherungstyp")
            shutil.rmtree(RESTORE_DIR, ignore_errors=True)
            RESTORE_DIR.mkdir(parents=True)
            tar.extractall(RESTORE_DIR, filter="data")
        con = sqlite3.connect(RESTORE_DIR / "itm.db")
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        users = con.execute("SELECT count(*) FROM users").fetchone()[0]
        con.close()
        if ok != "ok":
            shutil.rmtree(RESTORE_DIR, ignore_errors=True)
            raise BackupError(f"Datenbank in der Sicherung beschädigt: {ok}")
        return {**manifest, "users": users}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def schedule_restart(delay: float = 1.5):
    """Exit the process so Docker's restart policy starts it again with the restored data."""
    loop = asyncio.get_running_loop()
    loop.call_later(delay, lambda: os._exit(3))
