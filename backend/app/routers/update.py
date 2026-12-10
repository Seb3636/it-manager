"""Web-UI-Endpunkte für das Selbst-Update (alle admin-only)."""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from ..security import audit, require
from ..services import update as svc

router = APIRouter(prefix="/api/update", tags=["update"])


@router.get("/status")
def get_status(_=Depends(require("admin"))):
    return svc.status()


@router.post("/check")
async def do_check(_=Depends(require("admin"))):
    return await svc.check(force=True)


@router.post("/start")
async def do_start(force: bool = Query(False), user=Depends(require("admin"))):
    try:
        res = await run_in_threadpool(svc.start_update, force)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Update-Start fehlgeschlagen: {e}") from e
    audit(user, "update_started", (res.get("backup") or {}).get("name"))
    return res


@router.get("/backups")
def backups(_=Depends(require("admin"))):
    return svc.list_backups()


@router.get("/backups/{name}")
def download_backup(name: str, user=Depends(require("admin"))):
    if "/" in name or "\\" in name or ".." in name or not (name.startswith("update-") and name.endswith(".tar.gz")):
        raise HTTPException(400, "Ungültiger Name")
    p = svc.UPDATES_DIR / name
    if not p.is_file():
        raise HTTPException(404, "Backup nicht gefunden")
    audit(user, "update_backup_downloaded", name)
    return FileResponse(p, media_type="application/gzip", filename=name)
