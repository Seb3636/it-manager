"""Virtual browser: a real Chromium rendered in the network vantage of a customer's client.

Instead of rewriting a device's web UI through a proxy (fragile with modern SPAs/WebSockets), a real browser is
started inside this container and its network access is tunneled through the chosen client's agent via an in-process
SOCKS5 proxy (so DNS is resolved in the client's network too – the true "as if sitting at that client" behaviour).
The browser's screen is exposed with x11vnc and streamed to the operator through guacd and the Guacamole client –
exactly the pipeline the remote-desktop feature uses. No wildcard DNS, no certificate, no reverse-proxy rewriting;
any web UI (SPA, WebSockets, logins, downloads) just works because it is an actual browser.
"""
import asyncio
import logging
import os
import secrets
import shutil
import socket
import time

from ..db import session as db_session
from ..models import Customer, Host
from . import desktop, probe

log = logging.getLogger("itm.vbrowser")

TTL = 1800                     # idle seconds before a session is torn down
MAX_SESSIONS = int(os.environ.get("ITM_VBROWSER_MAX", "4"))
CHROMIUM = (shutil.which("chromium") or shutil.which("chromium-browser")
            or shutil.which("google-chrome") or "chromium")
HAVE_BROWSER = bool(shutil.which("Xvfb") and shutil.which("x11vnc")
                    and (shutil.which("chromium") or shutil.which("chromium-browser")
                         or shutil.which("google-chrome")))
_sessions: dict[str, "BrowserSession"] = {}
_tokens: dict[str, dict] = {}
TOKEN_TTL = 60


class VBrowserError(Exception):
    pass


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _free_display() -> int:
    used = {s.display for s in _sessions.values()}
    for n in range(101, 101 + MAX_SESSIONS + 4):
        if n not in used and not os.path.exists(f"/tmp/.X{n}-lock"):
            return n
    raise VBrowserError("Kein freier Display")


# ---------------------------------------------------------------- vantage clients (shared with the device proxy)
def default_client(customer_id: int) -> int | None:
    from . import webproxy
    return webproxy.default_client(customer_id)


def clients_for(customer_id: int) -> list[dict]:
    from . import webproxy
    return webproxy.clients_for(customer_id)


def probe_connected(host_id: int) -> bool:
    from . import webproxy
    return webproxy.probe_connected(host_id)


# ---------------------------------------------------------------- SOCKS5 proxy -> agent tunnel
async def _socks_server(host_id: int) -> asyncio.AbstractServer:
    """A minimal SOCKS5 server (no auth) whose CONNECTs are tunneled through the agent of `host_id`. Chromium does
    remote DNS over SOCKS5, so names are resolved in the client's network."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            # greeting: VER NMETHODS METHODS...
            hdr = await reader.readexactly(2)
            if hdr[0] != 0x05:
                writer.close(); return
            await reader.readexactly(hdr[1])
            writer.write(b"\x05\x00")  # no auth
            await writer.drain()
            # request: VER CMD RSV ATYP ADDR PORT
            req = await reader.readexactly(4)
            ver, cmd, _, atyp = req
            if ver != 0x05 or cmd != 0x01:  # CONNECT only
                writer.write(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00"); await writer.drain(); writer.close(); return
            if atyp == 0x01:
                host = socket.inet_ntoa(await reader.readexactly(4))
            elif atyp == 0x03:
                ln = (await reader.readexactly(1))[0]
                raw = await reader.readexactly(ln)
                try:
                    host = raw.decode("idna")
                except Exception:  # noqa: BLE001
                    host = raw.decode("utf-8", "replace")
            elif atyp == 0x04:
                host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
            else:
                writer.write(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00"); await writer.drain(); writer.close(); return
            port = int.from_bytes(await reader.readexactly(2), "big")
        except Exception:  # noqa: BLE001
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
            return
        # success reply, then tunnel the raw stream through the agent (probe handles tcp_open/relay/close)
        writer.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
        try:
            await writer.drain()
        except Exception:  # noqa: BLE001
            return
        await probe._tcp_client(host_id, host, port, reader, writer)

    return await asyncio.start_server(handle, "127.0.0.1", 0)


# ---------------------------------------------------------------- session
class BrowserSession:
    def __init__(self, sid, customer_id, host_id, url, user):
        self.sid, self.customer_id, self.host_id = sid, customer_id, host_id
        self.url, self.user = url, user
        self.created = self.last = time.time()
        self.display = 0
        self.vnc_port = 0
        self.socks = None            # asyncio server
        self.socks_port = 0
        self.procs: dict[str, asyncio.subprocess.Process] = {}
        self.profile = f"/tmp/vb-{sid}"

    async def start(self, width=1360, height=900):
        self.display = _free_display()
        self.vnc_port = _free_port()
        self.socks = await _socks_server(self.host_id)
        self.socks_port = self.socks.sockets[0].getsockname()[1]
        env = {**os.environ, "DISPLAY": f":{self.display}", "HOME": self.profile}
        os.makedirs(self.profile, exist_ok=True)
        self.procs["xvfb"] = await asyncio.create_subprocess_exec(
            "Xvfb", f":{self.display}", "-screen", "0", f"{width}x{height}x24", "-ac", "-nolisten", "tcp",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await self._wait_display()
        self.procs["chromium"] = await asyncio.create_subprocess_exec(
            CHROMIUM,
            "--no-sandbox", "--test-type", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run",
            "--no-default-browser-check", "--disable-translate", "--disable-infobars",
            "--disable-features=TranslateUI,Translate,OptimizationHints,MediaRouter",
            "--password-store=basic", "--start-maximized", f"--window-size={width},{height}",
            "--window-position=0,0", f"--user-data-dir={self.profile}/chrome",
            f"--proxy-server=socks5://127.0.0.1:{self.socks_port}",
            "--proxy-bypass-list=<-loopback>",         # loopback also goes through the proxy (= through the agent)
            "--ignore-certificate-errors",             # device certs are self-signed
            # keep load on the client network minimal: no Google update/telemetry/safe-browsing traffic
            "--disable-background-networking", "--disable-component-update", "--disable-domain-reliability",
            "--disable-sync", "--disable-breakpad", "--disable-client-side-phishing-detection",
            "--metrics-recording-only", "--no-pings", "--disable-crash-reporter",
            self.url,
            env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        self.procs["x11vnc"] = await asyncio.create_subprocess_exec(
            "x11vnc", "-display", f":{self.display}", "-rfbport", str(self.vnc_port), "-localhost",
            "-nopw", "-forever", "-shared", "-noxdamage", "-ncache", "0", "-quiet", "-nopw",
            env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await self._wait_port(self.vnc_port)

    async def _wait_display(self, timeout=10):
        lock = f"/tmp/.X{self.display}-lock"
        for _ in range(int(timeout * 20)):
            if os.path.exists(lock):
                return
            await asyncio.sleep(0.05)

    async def _wait_port(self, port, timeout=12):
        for _ in range(int(timeout * 10)):
            try:
                r, w = await asyncio.open_connection("127.0.0.1", port)
                w.close()
                return
            except OSError:
                await asyncio.sleep(0.1)
        raise VBrowserError("VNC-Server (Browser) nicht bereit")

    async def close(self):
        for name in ("chromium", "x11vnc", "xvfb"):
            p = self.procs.get(name)
            if p and p.returncode is None:
                try:
                    p.terminate()
                except Exception:  # noqa: BLE001
                    pass
        await asyncio.sleep(0.2)
        for p in self.procs.values():
            if p.returncode is None:
                try:
                    p.kill()
                except Exception:  # noqa: BLE001
                    pass
        if self.socks:
            self.socks.close()
        try:
            shutil.rmtree(self.profile, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass


async def create(customer_id: int, host_id: int, url: str, user: str | None) -> BrowserSession:
    if not HAVE_BROWSER:
        raise VBrowserError("Browser-Komponenten fehlen im Container")
    await sweep()
    if len([s for s in _sessions.values()]) >= MAX_SESSIONS:
        raise VBrowserError(f"Zu viele offene virtuelle Browser (max. {MAX_SESSIONS}) – bitte eine Sitzung schließen.")
    url = (url or "").strip() or "about:blank"
    if not url.startswith(("http://", "https://", "about:")):
        url = "https://" + url
    sid = secrets.token_urlsafe(12)
    s = BrowserSession(sid, customer_id, host_id, url, user)
    try:
        await s.start()
    except Exception:
        await s.close()
        raise
    _sessions[sid] = s
    return s


def get(sid: str) -> "BrowserSession | None":
    s = _sessions.get(sid)
    if not s:
        return None
    if time.time() - s.last > TTL:
        asyncio.ensure_future(close(sid))
        return None
    return s


async def close(sid: str) -> None:
    s = _sessions.pop(sid, None)
    if s:
        await s.close()


async def sweep() -> None:
    now = time.time()
    for sid in [k for k, v in _sessions.items() if now - v.last > TTL]:
        await close(sid)
    # also drop sessions whose browser died
    for sid, s in list(_sessions.items()):
        p = s.procs.get("chromium")
        if p and p.returncode is not None:
            await close(sid)


# ---------------------------------------------------------------- one-time WS tokens (keep ids out of logs/URLs minimal)
def issue_token(user_id: int, sid: str) -> str:
    now = time.time()
    for k in [k for k, v in _tokens.items() if v["exp"] < now]:
        _tokens.pop(k, None)
    tok = secrets.token_urlsafe(24)
    _tokens[tok] = {"user": user_id, "sid": sid, "exp": now + TOKEN_TTL}
    return tok


def take_token(tok: str, user_id: int, sid: str) -> bool:
    t = _tokens.pop(tok or "", None)
    return bool(t and t["exp"] >= time.time() and t["user"] == user_id and t["sid"] == sid)


# ---------------------------------------------------------------- guacd (VNC) – mirrors services.desktop
async def open_local_relay(vnc_port: int) -> asyncio.AbstractServer:
    """A relay guacd connects to (it has no direct route to our loopback VNC); forwards to 127.0.0.1:vnc_port."""
    allowed = desktop._guacd_ips()

    async def handle(reader, writer):
        peer = (writer.get_extra_info("peername") or ("",))[0]
        if peer not in allowed and not peer.startswith("127."):
            log.warning("vbrowser relay: Verbindung von %s abgelehnt", peer)
            writer.close()
            return
        try:
            ur, uw = await asyncio.open_connection("127.0.0.1", vnc_port)
        except Exception as e:  # noqa: BLE001
            log.info("vbrowser relay 127.0.0.1:%s: %s", vnc_port, e)
            writer.close()
            return
        await asyncio.gather(desktop._pipe(reader, uw), desktop._pipe(ur, writer))

    return await asyncio.start_server(handle, "0.0.0.0", 0)


async def connect_guacd(relay_port: int, width: int, height: int, dpi: int):
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(desktop.GUACD_HOST, desktop.GUACD_PORT), 10)
    except Exception as e:  # noqa: BLE001
        raise VBrowserError(f"guacd nicht erreichbar ({desktop.GUACD_HOST}:{desktop.GUACD_PORT})") from e
    parser, pending = desktop.Parser(), []
    writer.write(desktop.encode("select", "vnc").encode())
    await writer.drain()
    args = await desktop._read_instr(reader, parser, pending)
    if not args or args[0] != "args":
        raise VBrowserError(f"Unerwartete Antwort von guacd: {args[:1]}")
    values = {"hostname": desktop.SELF_HOST, "port": str(relay_port), "password": "",
              "color-depth": "24", "swap-red-blue": "false", "cursor": "local", "autoretry": "2",
              "clipboard-encoding": "UTF-8"}
    connect = [a if a.startswith("VERSION_") else values.get(a, "") for a in args[1:]]
    for instr in (desktop.encode("size", width, height, dpi), desktop.encode("audio"), desktop.encode("video"),
                  desktop.encode("image", "image/png", "image/jpeg", "image/webp"),
                  desktop.encode("timezone", "Europe/Berlin"), desktop.encode("connect", *connect)):
        writer.write(instr.encode())
    await writer.drain()
    ready = await desktop._read_instr(reader, parser, pending, timeout=30)
    if ready and ready[0] == "error":
        raise VBrowserError(f"guacd: {ready[1] if len(ready) > 1 else 'Fehler'}")
    if not ready or ready[0] != "ready":
        raise VBrowserError(f"Unerwartete Antwort von guacd: {ready[:1]}")
    return reader, writer, parser, pending
