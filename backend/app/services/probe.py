"""Probe: reach network devices through the agent of a host in the device's network.

The rest of the code stays unchanged: local forwarders on 127.0.0.1 relay TCP (HTTP APIs, TR-064) and UDP (SNMP)
through the agent channel; ping is executed by the agent itself.
"""
import asyncio
import base64
import logging
import time
from urllib.parse import urlparse, urlunparse

from ..db import session
from ..models import Host
from . import agentlink

log = logging.getLogger("itm.probe")
_tcp: dict[tuple, tuple[asyncio.AbstractServer, int]] = {}
_udp: dict[tuple, tuple[asyncio.DatagramTransport, int]] = {}
IDLE_TIMEOUT = 300  # relay without traffic in either direction is closed

# When an agent drops, callers (e.g. the Sophos integration) retry several relay connects per second and each one
# logs the same failure. Collapse repeats of an identical message per target to at most one line per this window.
_LOG_WINDOW = 120
_last_log: dict[tuple, float] = {}


def _log_throttled(key: tuple, msg: str, *args) -> None:
    now = time.monotonic()
    if now - _last_log.get(key, 0.0) < _LOG_WINDOW:
        return
    _last_log[key] = now
    log.info(msg, *args)


class ProbeError(OSError):
    pass


def link_for(host_id: int) -> agentlink.AgentLink:
    link = agentlink.links.get(host_id)
    with session() as db:
        h = db.get(Host, host_id)
        name, approved = (h.name, h.approved) if h else (f"#{host_id}", True)
    if not link or link.closed:
        raise ProbeError(f"Sonde {name}: Agent nicht verbunden")
    if approved is False:
        raise ProbeError(f"Sonde {name}: Host wartet auf Freigabe")
    return link


async def ping(host_id: int, address: str, count: int = 4, timeout: float = 1.5) -> dict:
    r = await link_for(host_id).request(wait=count * (timeout + 0.5) + 10, t="ping", host=address, count=count,
                                         timeout=timeout)
    if not r.get("ok"):
        raise ProbeError(r.get("error") or "Ping über Sonde fehlgeschlagen")
    return {k: r.get(k) for k in ("address", "sent", "received", "loss", "rtt_min", "rtt_avg", "rtt_max")}


# ------------------------------------------------------------------ TCP relay
async def _tcp_client(host_id: int, target: str, port: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        link = link_for(host_id)
        sid = next(link.ids)
        q: asyncio.Queue = asyncio.Queue()
        link.streams[sid] = q
        r = await link.request(wait=20, pid=sid, t="tcp_open", host=target, port=port)
        if not r.get("ok"):
            raise ProbeError(r.get("error") or "Verbindung fehlgeschlagen")
    except Exception as e:  # noqa: BLE001
        _log_throttled((host_id, target, port, str(e)), "Sonde TCP %s:%s: %s", target, port, e)
        writer.close()
        return

    async def upstream():
        try:
            while data := await reader.read(65536):
                await link.send(t="tcp_data", id=sid, d=base64.b64encode(data).decode())
        except Exception:  # noqa: BLE001
            pass
        try:
            await link.send(t="tcp_close", id=sid)
        except Exception:  # noqa: BLE001
            pass
        q.put_nowait(None)  # client is done – don't wait for the agent to confirm, or the socket leaks

    async def downstream():
        while True:
            data = await asyncio.wait_for(q.get(), IDLE_TIMEOUT)
            if data is None:
                break
            writer.write(data)
            await writer.drain()

    up = asyncio.create_task(upstream())
    try:
        await downstream()
    except Exception:  # noqa: BLE001 – idle timeout or client gone: release the agent side too
        if not up.done():
            asyncio.ensure_future(_quiet(link.send(t="tcp_close", id=sid)))
    finally:
        up.cancel()
        link.streams.pop(sid, None)
        writer.close()


async def _quiet(coro):
    try:
        await coro
    except Exception:  # noqa: BLE001
        pass


async def tcp_check(host_id: int, target: str, port: int, timeout: float = 10) -> tuple[bool, str | None]:
    """Open (and immediately close) a TCP connection to target:port through the agent, to test reachability.
    Returns (ok, error) where error is the agent's message (DNS failure, refused, timeout …)."""
    link = link_for(host_id)
    sid = next(link.ids)
    link.streams[sid] = asyncio.Queue()
    try:
        r = await link.request(wait=timeout, pid=sid, t="tcp_open", host=target, port=port)
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    finally:
        try:
            await link.send(t="tcp_close", id=sid)
        except Exception:  # noqa: BLE001
            pass
        link.streams.pop(sid, None)
    return bool(r.get("ok")), r.get("error")


async def tcp_forward(host_id: int, target: str, port: int) -> int:
    """Local port on 127.0.0.1 that tunnels to target:port inside the probe's network."""
    key = (host_id, target, port)
    if key in _tcp:
        return _tcp[key][1]
    server = await asyncio.start_server(lambda r, w: _tcp_client(host_id, target, port, r, w), "127.0.0.1", 0)
    local = server.sockets[0].getsockname()[1]
    _tcp[key] = (server, local)
    return local


async def rewrite_url(host_id: int, url: str) -> str:
    """https://192.168.1.1:4444/x -> https://127.0.0.1:<forwarder>/x (TLS name checks then can't match the IP)."""
    u = urlparse(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    local = await tcp_forward(host_id, u.hostname, port)
    return urlunparse(u._replace(netloc=f"127.0.0.1:{local}"))


# ------------------------------------------------------------------ UDP relay (SNMP)
class _UdpRelay(asyncio.DatagramProtocol):
    def __init__(self, host_id: int, target: str, port: int):
        self.host_id, self.target, self.port = host_id, target, port
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        asyncio.ensure_future(self._relay(data, addr))

    async def _relay(self, data, addr):
        try:
            r = await link_for(self.host_id).request(wait=12, t="udp", host=self.target, port=self.port, timeout=5,
                                                     d=base64.b64encode(data).decode())
            for rep in r.get("replies") or []:
                self.transport.sendto(base64.b64decode(rep), addr)
        except Exception as e:  # noqa: BLE001
            log.debug("Sonde UDP %s:%s: %s", self.target, self.port, e)


async def udp_forward(host_id: int, target: str, port: int) -> int:
    key = (host_id, target, port)
    if key in _udp and not _udp[key][0].is_closing():
        return _udp[key][1]
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(lambda: _UdpRelay(host_id, target, port), local_addr=("127.0.0.1", 0))
    local = transport.get_extra_info("sockname")[1]
    _udp[key] = (transport, local)
    return local


def probe_name(host_id: int | None) -> str | None:
    if not host_id:
        return None
    with session() as db:
        h = db.get(Host, host_id)
        return h.name if h else None
