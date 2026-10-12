"""Remote desktop in the browser (RDP/VNC) via Apache Guacamole.

guacd runs as a sidecar container in an internal network without internet access. It never talks to hosts directly:
for every session the server opens a short-lived TCP relay that only accepts connections from guacd and forwards them
either through the host's agent channel (no open ports needed, works for hosts outside the network) or directly.
The browser speaks the Guacamole protocol over our WebSocket; this module does the guacd handshake and relays.
"""
import asyncio
import logging
import os
import secrets
import socket
import time
import uuid

from ..crypto import decrypt_json
from ..models import Host
from . import probe

log = logging.getLogger("itm.desktop")
GUACD_HOST = os.environ.get("ITM_GUACD_HOST", "guacd")
GUACD_PORT = int(os.environ.get("ITM_GUACD_PORT", "4822"))
SELF_HOST = os.environ.get("ITM_GUACD_TARGET", "it-manager")  # how guacd reaches this container
PROTOCOLS = {"rdp": 3389, "vnc": 5900}
LAYOUTS = {"de-de-qwertz": "Deutsch (QWERTZ)", "de-ch-qwertz": "Schweiz (QWERTZ)", "en-us-qwerty": "Englisch (US)",
           "en-gb-qwerty": "Englisch (UK)", "fr-fr-azerty": "Französisch (AZERTY)"}
SECURITY = {"any": "automatisch", "nla": "NLA", "tls": "TLS", "rdp": "RDP-Standard"}
TOKEN_TTL = 60


class DesktopError(Exception):
    pass


def defaults(h: Host) -> dict:
    windows = (h.platform or "") == "windows"
    return {"enabled": False, "protocol": "rdp" if windows else "vnc", "port": None, "target": None, "username": "",
            "domain": "", "security": "any", "ignore_cert": True, "layout": "de-de-qwertz", "color_depth": 24}


def config(h: Host) -> dict:
    cfg = {**defaults(h), **(h.desktop or {})}
    cfg["port"] = cfg.get("port") or PROTOCOLS.get(cfg["protocol"], 3389)
    return cfg


def target(h: Host, cfg: dict) -> str:
    """Agent hosts: the agent connects locally on the host (127.0.0.1); others: the host address."""
    if cfg.get("target"):
        return cfg["target"]
    return "127.0.0.1" if (h.transport or "ssh") == "agent" else h.address


# ------------------------------------------------------------------ one-time session tokens (keep passwords out of URLs)
_tokens: dict[str, dict] = {}


def issue_token(user_id: int, host_id: int, creds: dict) -> str:
    now = time.time()
    for k in [k for k, v in _tokens.items() if v["exp"] < now]:
        _tokens.pop(k, None)
    tok = secrets.token_urlsafe(24)
    _tokens[tok] = {"user": user_id, "host": host_id, "creds": creds, "exp": now + TOKEN_TTL}
    return tok


def take_token(tok: str, user_id: int, host_id: int) -> dict | None:
    t = _tokens.pop(tok or "", None)
    if not t or t["exp"] < time.time() or t["user"] != user_id or t["host"] != host_id:
        return None
    return t["creds"]


# ------------------------------------------------------------------ Guacamole protocol
def encode(*args) -> str:
    return ",".join(f"{len(s)}.{s}" for s in map(str, args)) + ";"


class Parser:
    """Splits a character stream into complete instructions (lengths count Unicode code points, like Python str)."""

    def __init__(self):
        self.buf = ""

    def feed(self, data: str) -> list[str]:
        self.buf += data
        out, pos = [], 0
        start = 0
        while True:
            dot = self.buf.find(".", pos)
            if dot < 0:
                break
            try:
                n = int(self.buf[pos:dot])
            except ValueError as e:
                raise DesktopError("Ungültige Daten von guacd") from e
            end = dot + 1 + n
            if end >= len(self.buf):
                break
            term = self.buf[end]
            pos = end + 1
            if term == ";":
                out.append(self.buf[start:pos])
                start = pos
            elif term != ",":
                raise DesktopError("Ungültige Daten von guacd")
        self.buf = self.buf[start:]
        return out


def decode(instr: str) -> list[str]:
    parts, pos = [], 0
    while pos < len(instr):
        dot = instr.index(".", pos)
        n = int(instr[pos:dot])
        parts.append(instr[dot + 1:dot + 1 + n])
        pos = dot + 2 + n
    return parts


# ------------------------------------------------------------------ per-session relay (guacd -> host)
def _guacd_ips() -> set[str]:
    try:
        return {ai[4][0] for ai in socket.getaddrinfo(GUACD_HOST, None)}
    except OSError:
        return set()


async def _pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            w.close()
        except Exception:  # noqa: BLE001
            pass


async def open_relay(h: Host, cfg: dict) -> asyncio.AbstractServer:
    dest, port = target(h, cfg), int(cfg["port"])
    allowed = _guacd_ips()
    via_agent = (h.transport or "ssh") == "agent"

    async def handle(reader, writer):
        peer = (writer.get_extra_info("peername") or ("",))[0]
        if peer not in allowed and not peer.startswith("127."):
            log.warning("Desktop-Relay: Verbindung von %s abgelehnt", peer)
            writer.close()
            return
        if via_agent:
            await probe._tcp_client(h.id, dest, port, reader, writer)
            return
        try:
            ur, uw = await asyncio.wait_for(asyncio.open_connection(dest, port), 15)
        except Exception as e:  # noqa: BLE001
            log.info("Desktop-Relay %s:%s: %s", dest, port, e)
            writer.close()
            return
        await asyncio.gather(_pipe(reader, uw), _pipe(ur, writer))

    return await asyncio.start_server(handle, "0.0.0.0", 0)


async def test_reachable(h: Host, cfg: dict) -> str:
    """TCP connect to the RDP/VNC port from where the session would connect (agent or server)."""
    dest, port = target(h, cfg), int(cfg["port"])
    if (h.transport or "ssh") == "agent":
        link = probe.link_for(h.id)
        sid = next(link.ids)
        link.streams[sid] = asyncio.Queue()
        try:
            r = await link.request(wait=20, pid=sid, t="tcp_open", host=dest, port=port)
            if not r.get("ok"):
                raise DesktopError(f"{dest}:{port} vom Agent aus nicht erreichbar: {r.get('error')}")
            await link.send(t="tcp_close", id=sid)
        finally:
            link.streams.pop(sid, None)
        return f"{dest}:{port} ist vom Agent auf {h.name} aus erreichbar"
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(dest, port), 10)
        w.close()
    except Exception as e:  # noqa: BLE001
        raise DesktopError(f"{dest}:{port} nicht erreichbar: {e}") from e
    return f"{dest}:{port} ist vom IT-Manager aus erreichbar"


# ------------------------------------------------------------------ guacd handshake
async def _read_instr(reader: asyncio.StreamReader, parser: Parser, pending: list[str], timeout: float = 15) -> list[str]:
    while not pending:
        data = await asyncio.wait_for(reader.read(65536), timeout)
        if not data:
            raise DesktopError("guacd hat die Verbindung beendet")
        pending.extend(parser.feed(data.decode("utf-8", "replace")))
    return decode(pending.pop(0))


async def connect_guacd(h: Host, cfg: dict, creds: dict, relay_port: int, width: int, height: int, dpi: int):
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(GUACD_HOST, GUACD_PORT), 10)
    except Exception as e:  # noqa: BLE001
        raise DesktopError(f"guacd nicht erreichbar ({GUACD_HOST}:{GUACD_PORT}) – Container „guacd“ läuft?") from e
    parser, pending = Parser(), []
    proto = cfg["protocol"]
    writer.write(encode("select", proto).encode())
    await writer.drain()
    args = await _read_instr(reader, parser, pending)
    if not args or args[0] != "args":
        raise DesktopError(f"Unerwartete Antwort von guacd: {args[:1]}")
    values = {
        "hostname": SELF_HOST, "port": str(relay_port),
        "username": creds.get("username") or cfg.get("username") or "", "password": creds.get("password") or "",
        "domain": creds.get("domain") or cfg.get("domain") or "",
        "security": cfg.get("security") or "any", "ignore-cert": "true" if cfg.get("ignore_cert", True) else "false",
        "server-layout": cfg.get("layout") or "de-de-qwertz", "resize-method": "display-update",
        "client-name": "IT-Manager", "timezone": "Europe/Berlin", "disable-audio": "true",
        "enable-font-smoothing": "true", "color-depth": str(cfg.get("color_depth") or 24),
        "autoretry": "2", "clipboard-encoding": "UTF-8",
        # graphics pipeline (H.264) only where required: krdp (KDE Plasma) refuses clients without it; Windows stays on
        # the classic bitmap path as before
        "disable-gfx": "false" if cfg.get("kde") else "true",
    }
    connect = [a if a.startswith("VERSION_") else values.get(a, "") for a in args[1:]]
    for instr in (encode("size", width, height, dpi), encode("audio"), encode("video"),
                  encode("image", "image/png", "image/jpeg", "image/webp"), encode("timezone", "Europe/Berlin"),
                  encode("connect", *connect)):
        writer.write(instr.encode())
    await writer.drain()
    ready = await _read_instr(reader, parser, pending, timeout=30)
    if ready[0] == "error":
        raise DesktopError(f"guacd: {ready[1] if len(ready) > 1 else 'Fehler'}")
    if ready[0] != "ready":
        raise DesktopError(f"Unerwartete Antwort von guacd: {ready[0]}")
    return reader, writer, parser, pending


def session_creds(h: Host, cfg: dict, given: dict) -> dict:
    saved = decrypt_json(h.desktop_secrets)
    return {"username": given.get("username") or cfg.get("username") or "",
            "password": given.get("password") or saved.get("password") or "",
            "domain": given.get("domain") or cfg.get("domain") or ""}


def new_uuid() -> str:
    return str(uuid.uuid4())
