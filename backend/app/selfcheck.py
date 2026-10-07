"""Self-watchdog: a plain thread asks the server's own health endpoint; if it stays unanswered, the process exits and
Docker's restart policy brings it back (Docker itself never restarts a merely "unhealthy" container).

Runs outside the event loop, so it still works when the loop hangs or no sockets/files can be opened any more.
"""
import json
import logging
import os
import threading
import time
import urllib.request
from datetime import datetime

from .config import DATA_DIR

log = logging.getLogger("itm.selfcheck")
URL = "http://127.0.0.1:8000/api/health"
INTERVAL = int(os.environ.get("ITM_WATCHDOG_INTERVAL", "30"))
FAILURES = int(os.environ.get("ITM_WATCHDOG_FAILURES", "4"))  # 4 × 30 s ≈ 2 min unresponsive → restart
GRACE = int(os.environ.get("ITM_WATCHDOG_GRACE", "120"))  # startup (migrations, resuming runs) is not judged
MARKER = DATA_DIR / "watchdog-restart.json"
EXIT_CODE = 70


def _fd_count() -> int | None:
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return None


def _check() -> str | None:
    try:
        with urllib.request.urlopen(URL, timeout=10) as r:
            return None if r.status == 200 else f"HTTP {r.status}"
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def _run():
    time.sleep(GRACE)
    failed: list[str] = []
    while True:
        err = _check()
        if err is None:
            failed.clear()
        else:
            failed.append(err)
            log.warning("Selbsttest %d/%d fehlgeschlagen: %s", len(failed), FAILURES, err)
            if len(failed) >= FAILURES:
                reason = f"Server antwortete {len(failed) * INTERVAL} s nicht ({failed[-1]})"
                log.critical("Watchdog: %s – Neustart", reason)
                try:
                    MARKER.write_text(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "reason": reason,
                                                  "open_files": _fd_count()}))
                except OSError:
                    pass  # no file handles left – restart anyway
                os._exit(EXIT_CODE)
        time.sleep(INTERVAL)


def start():
    if os.environ.get("ITM_WATCHDOG", "1") == "0":
        return
    threading.Thread(target=_run, name="itm-selfcheck", daemon=True).start()


def report_previous():
    """After a watchdog restart: log it and record it in the audit log."""
    try:
        info = json.loads(MARKER.read_text())
        MARKER.unlink()
    except (OSError, ValueError):
        return
    detail = f"{info.get('reason')} · offene Dateien: {info.get('open_files')} · {info.get('at')}"
    log.warning("Letzter Neustart durch Watchdog: %s", detail)
    try:
        from .security import audit
        audit("system", "watchdog_restart", "IT-Manager", detail)
    except Exception:  # noqa: BLE001
        log.exception("Watchdog-Neustart konnte nicht protokolliert werden")
