"""Tiny pub/sub hub pushing live events to connected browsers."""
import asyncio
import json

from fastapi import WebSocket


class Hub:
    def __init__(self):
        self.clients: dict[WebSocket, tuple[int | None, set[int] | None]] = {}  # socket -> (user id, customers; None = all)
        self.loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket, user_id: int | None = None, scope: set[int] | None = None):
        await ws.accept()
        self.clients[ws] = (user_id, scope)

    async def drop_user(self, user_id: int):
        """Close a user's live connections (e.g. after their customer access changed – the browser reconnects)."""
        for ws, (uid, _) in list(self.clients.items()):
            if uid == user_id:
                self.disconnect(ws)
                try:
                    await ws.close(code=4000)
                except Exception:  # noqa: BLE001
                    pass

    def disconnect(self, ws: WebSocket):
        self.clients.pop(ws, None)

    async def broadcast(self, event: str, data):
        msg = json.dumps({"event": event, "data": data}, default=str)
        dead = []
        owner = ...  # customer of the event, looked up only if a client is limited to customers
        for ws, (_, scope) in list(self.clients.items()):
            if scope is not None:
                if owner is ...:
                    from .services.tenancy import of_live_event
                    try:
                        owner = of_live_event(event, data)
                    except Exception:  # noqa: BLE001 – unknown → not shown
                        owner = None
                if owner not in scope:
                    continue
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    def publish(self, event: str, data):
        """Thread-safe fire-and-forget broadcast."""
        if not self.loop or not self.clients:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self.loop.create_task(self.broadcast(event, data))
        else:
            asyncio.run_coroutine_threadsafe(self.broadcast(event, data), self.loop)


hub = Hub()
