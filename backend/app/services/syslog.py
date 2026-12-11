"""Receive syslog (RFC 3164 / RFC 5424) from network devices (e.g. Sophos Firewall) and keep a live, in-memory
tail per source IP. Strictly read-only: nothing is persisted, nothing is ever sent back to the device.

One UDP and one TCP listener on ITM_SYSLOG_BIND_PORT (default 5514; the compose file publishes the host's
standard port 514 → 5514). The browser views the tail via the network router (GET + WebSocket stream).
"""
import asyncio
import logging
import os
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

log = logging.getLogger("itm.syslog")

BIND_PORT = int(os.environ.get("ITM_SYSLOG_BIND_PORT", "5514"))
ADVERTISED_PORT = int(os.environ.get("ITM_SYSLOG_PORT", "514"))  # host port shown in the UI (for firewall config)
MAX_LINES = int(os.environ.get("ITM_SYSLOG_BUFFER", "2000"))     # ring-buffer length per source
MAX_SOURCES = int(os.environ.get("ITM_SYSLOG_SOURCES", "128"))   # distinct source IPs kept (flood guard)

SEVERITY = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]
FACILITY = ["kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "cron", "authpriv",
            "ftp", "ntp", "audit", "alert", "clock", "local0", "local1", "local2", "local3", "local4",
            "local5", "local6", "local7"]

_buffers: dict[str, deque] = {}
_last_seen: dict[str, float] = {}
_subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
_seq = 0
_servers: list = []

_PRI = re.compile(rb"^<(\d{1,3})>")
# RFC 3164 header: "Mmm dd hh:mm:ss host tag…" – strip it to a cleaner message while keeping host/tag.
_RFC3164 = re.compile(r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+(\S+)\s+(.*)$", re.S)


def _buf(ip: str) -> deque:
    b = _buffers.get(ip)
    if b is None:
        if len(_buffers) >= MAX_SOURCES:  # evict the source we have not heard from for the longest
            old = min(_last_seen, key=_last_seen.get)
            _buffers.pop(old, None)
            _last_seen.pop(old, None)
        b = _buffers[ip] = deque(maxlen=MAX_LINES)
    return b


def _parse(raw: bytes) -> dict:
    global _seq
    _seq += 1
    pri = fac = sev = None
    body = raw
    m = _PRI.match(raw)
    if m:
        pri = int(m.group(1))
        fac, sev = pri >> 3, pri & 7
        body = raw[m.end():]
    text = body.decode("utf-8", "replace").rstrip("\r\n")
    host = None
    m2 = _RFC3164.match(text)
    if m2:
        host, text = m2.group(2), m2.group(3)
    return {"id": _seq, "ts": datetime.now(timezone.utc).isoformat(), "sev": sev,
            "sev_label": SEVERITY[sev] if sev is not None else None,
            "facility": FACILITY[fac] if fac is not None and fac < len(FACILITY) else fac,
            "host": host, "msg": text}


def feed(ip: str, raw: bytes):
    _last_seen[ip] = time.time()
    buf = _buf(ip)
    subs = _subs.get(ip)
    for line in raw.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        rec = _parse(line)
        buf.append(rec)
        if subs:
            for q in list(subs):
                try:
                    q.put_nowait(rec)
                except asyncio.QueueFull:
                    pass


def tail(ip: str, limit: int = 500) -> list[dict]:
    b = _buffers.get(ip)
    return list(b)[-limit:] if b else []


def sources() -> list[dict]:
    """All source IPs we currently hold logs for (helps the user find the firewall's sending IP)."""
    return sorted(({"ip": ip, "lines": len(b), "last": _last_seen.get(ip)} for ip, b in _buffers.items() if b),
                  key=lambda s: s["last"] or 0, reverse=True)


def subscribe(ip: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=2000)
    _subs[ip].add(q)
    return q


def unsubscribe(ip: str, q: asyncio.Queue):
    s = _subs.get(ip)
    if s:
        s.discard(q)
        if not s:
            _subs.pop(ip, None)


class _UDP(asyncio.DatagramProtocol):
    def datagram_received(self, data, addr):
        feed(addr[0], data)


async def _tcp_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    peer = writer.get_extra_info("peername")
    ip = peer[0] if peer else "?"
    try:
        while True:
            data = await reader.readline()
            if not data:
                break
            feed(ip, data)
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


async def start():
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(_UDP, local_addr=("0.0.0.0", BIND_PORT))
        _servers.append(transport)
        log.info("Syslog-Empfänger (UDP) lauscht auf :%d", BIND_PORT)
    except Exception as e:  # noqa: BLE001 – a busy port must not stop the app
        log.warning("Syslog UDP :%d konnte nicht gestartet werden: %s", BIND_PORT, e)
    try:
        server = await asyncio.start_server(_tcp_client, "0.0.0.0", BIND_PORT)
        _servers.append(server)
        log.info("Syslog-Empfänger (TCP) lauscht auf :%d", BIND_PORT)
    except Exception as e:  # noqa: BLE001
        log.warning("Syslog TCP :%d konnte nicht gestartet werden: %s", BIND_PORT, e)
