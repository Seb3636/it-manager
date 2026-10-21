"""Watch external backup/cron log files on hosts (e.g. mailcow's nightly backup log).

The backup itself keeps running where it is (cron + script). For each watched log the server tails the file through
the host's agent (or SSH), reads the file's mtime/size, judges the last run OK / failed / overdue and caches the
tail for display. Optionally a "Backup fehlgeschlagen" alert is raised while a run is failed or overdue.
"""
import logging
import re
import shlex
from datetime import datetime, timezone

from ..db import session
from ..models import BackupLog, Host
from ..sshutil import run
from ..ws import hub

log = logging.getLogger("itm.backuplog")

SEP = "__ITM_BKLOG_SEP__"
MISSING = "__ITM_BKLOG_MISSING__"
# a conservative default for "something went wrong" – tune per log via failure_pattern
DEFAULT_FAILURE = r"(?im)\b(error|fehler|failed|fehlgeschlag|fatal|cannot|unable|permission denied|no space left|traceback|abort)\b"
STATUS_LABEL = {"ok": "OK", "failed": "Fehler", "overdue": "überfällig", "pending": "ausstehend",
                "unknown": "unklar", "error": "Lesefehler"}


def dict_of(b: BackupLog, host_name: str | None = None) -> dict:
    return {"id": b.id, "name": b.name, "host_id": b.host_id, "host_name": host_name, "path": b.path,
            "lines": b.lines, "sudo": b.sudo, "success_pattern": b.success_pattern,
            "failure_pattern": b.failure_pattern, "overdue_hours": b.overdue_hours, "alert": b.alert,
            "enabled": b.enabled, "last_checked": b.last_checked, "last_run": b.last_run,
            "last_status": b.last_status, "last_size": b.last_size, "last_error": b.last_error,
            "status_label": STATUS_LABEL.get(b.last_status or "", b.last_status)}


def _judge(content: str, mtime: float | None, b: BackupLog) -> tuple[str, str | None]:
    """Return (status, error_message)."""
    fail_re = b.failure_pattern or DEFAULT_FAILURE
    try:
        failed = bool(re.search(fail_re, content))
    except re.error:
        failed = bool(re.search(DEFAULT_FAILURE, content))
    if failed:
        m = re.search(fail_re, content)
        line = next((ln for ln in content.splitlines() if m and m.group(0).lower() in ln.lower()), "")
        return "failed", (line.strip()[:400] or "Fehlermuster im Protokoll gefunden")
    if b.overdue_hours and mtime:
        age_h = (datetime.now(timezone.utc).timestamp() - mtime) / 3600
        if age_h > b.overdue_hours:
            return "overdue", f"Letzter Lauf vor {age_h:.0f} h (erwartet alle {b.overdue_hours} h)"
    if b.success_pattern:
        try:
            if not re.search(b.success_pattern, content):
                return "unknown", "Kein Erfolgsmuster im letzten Protokoll gefunden"
        except re.error:
            pass
    return "ok", None


async def check(log_id: int) -> dict | None:
    with session() as db:
        b = db.get(BackupLog, log_id)
        if not b:
            return None
        host = db.get(Host, b.host_id) if b.host_id else None
        b_path, b_lines, b_sudo = b.path, b.lines, b.sudo
        host_name = host.name if host else None
    status, err, content, mtime, size = "error", None, "", None, None
    if not host:
        err = "Kein Host zugewiesen"
    else:
        script = (f'if [ -f {shlex.quote(b_path)} ]; then '
                  f"stat -L -c '%Y %s' {shlex.quote(b_path)}; echo {SEP}; tail -n {int(b_lines)} {shlex.quote(b_path)}; "
                  f'else echo {MISSING}; fi')
        try:
            r = await run(host, f"sh -c {shlex.quote(script)}", sudo=b_sudo, timeout=30)
            out = r.stdout or ""
            if MISSING in out:
                status, err = "pending", "Logdatei noch nicht vorhanden (noch kein Lauf protokolliert)"
            elif SEP in out:
                head, content = out.split(SEP, 1)
                content = content.lstrip("\n")
                parts = head.split()
                if len(parts) >= 2:
                    mtime, size = float(parts[0]), int(parts[1])
            else:
                err = (r.stderr or "Unerwartete Antwort beim Lesen des Logs").strip()[:400]
        except Exception as e:  # noqa: BLE001
            err = f"{e.__class__.__name__}: {e}"[:400]
    if content or status == "pending":
        if status != "pending":
            status, err = _judge(content, mtime, b)
    now = datetime.now(timezone.utc)
    with session() as db:
        b = db.get(BackupLog, log_id)
        if not b:
            return None
        b.last_checked = now
        b.last_status = status
        b.last_error = err
        b.last_lines = content[-20000:] if content else None
        b.last_size = size
        if mtime:
            b.last_run = datetime.fromtimestamp(mtime, timezone.utc)
        db.commit()
        result = dict_of(b, host_name)
        result["content"] = b.last_lines
        do_alert = b.enabled and b.alert
        name = b.name
    hub.publish("backuplog", {"id": log_id, "status": status})
    if do_alert and status != "error":
        # a read/connectivity error (agent offline, SSH down) is operational noise, not a backup failure –
        # the host-offline alert covers that. Only alert on a real failed run or an overdue backup.
        from .alerts import evaluate_backup_log
        await evaluate_backup_log(log_id, name, status in ("failed", "overdue"), err or "")
    return result


async def check_all() -> None:
    with session() as db:
        ids = [b.id for b in db.query(BackupLog).filter(BackupLog.enabled.is_(True)).all()]
    for lid in ids:
        try:
            await check(lid)
        except Exception:  # noqa: BLE001
            log.exception("Backup-Log %s prüfen", lid)
