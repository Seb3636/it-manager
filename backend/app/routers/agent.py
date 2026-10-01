import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from ..config import AGENT_FILE
from ..db import session
from ..models import Host
from ..services import monitor

router = APIRouter(prefix="/api/agent", tags=["agent"])


def agent_version() -> str | None:
    m = re.search(r'^VERSION = "([^"]+)"', AGENT_FILE.read_text(), re.M)
    return m.group(1) if m else None


@router.post("/report")
async def report(request: Request):
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401)
    th = monitor.token_hash(auth[7:])
    with session() as db:
        host = db.scalar(select(Host).where(Host.agent_token_hash == th))
    if not host:
        raise HTTPException(401, "Unbekannter Agent")
    snap = await request.json()
    await monitor.ingest(host.id, snap, "agent")
    if snap.get("platform") == "windows":
        from ..services import windows
        return {"ok": True, "interval": monitor.AGENT_INTERVAL, "agent_version": windows.agent_version()}
    return {"ok": True, "interval": monitor.AGENT_INTERVAL, "agent_version": agent_version()}


@router.get("/script", response_class=PlainTextResponse)
def script(platform: str = "linux"):
    if platform == "windows":
        from ..services import windows
        return windows.AGENT_PS.read_text()
    return AGENT_FILE.read_text()
