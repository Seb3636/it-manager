"""Receive syslog (RFC 3164 / RFC 5424) from network devices (e.g. Sophos Firewall) and store it durably.

One UDP and one TCP listener on ITM_SYSLOG_BIND_PORT (default 5514; the compose file publishes the host's
standard port 514 → 5514). Lines are parsed, binary/non-syslog traffic (e.g. someone sending TLS to the port)
is dropped, and the rest is written to a dedicated SQLite database /data/syslog.db (batched) with age-based
retention. The browser reads the tail and streams new lines via the network router.
"""
import asyncio
import logging
import os
import re
import sqlite3
import time
from collections import defaultdict
from datetime import datetime, timezone
from itertools import count

from ..config import DATA_DIR

log = logging.getLogger("itm.syslog")

BIND_PORT = int(os.environ.get("ITM_SYSLOG_BIND_PORT", "5514"))
ADVERTISED_PORT = int(os.environ.get("ITM_SYSLOG_PORT", "514"))   # host port shown in the UI (firewall config)
MAX_LINES = int(os.environ.get("ITM_SYSLOG_TAIL", "2000"))        # default tail length served to the browser
RETENTION_DAYS = int(os.environ.get("ITM_SYSLOG_RETENTION_DAYS", "30"))
MAX_ROWS = int(os.environ.get("ITM_SYSLOG_MAX_ROWS", "2000000"))  # hard cap (disk guard), oldest pruned beyond it
DB_PATH = str(DATA_DIR / "syslog.db")

SEVERITY = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]
FACILITY = ["kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "cron", "authpriv",
            "ftp", "ntp", "audit", "alert", "clock", "local0", "local1", "local2", "local3", "local4",
            "local5", "local6", "local7"]
# severity words some devices (e.g. Sophos) put in the message, mapped to the syslog severity index
SEV_WORD = {"emergency": 0, "emerg": 0, "alert": 1, "critical": 2, "crit": 2, "error": 3, "err": 3,
            "warning": 4, "warn": 4, "notice": 5, "notification": 5, "information": 6, "informational": 6,
            "info": 6, "debug": 7}

_PRI = re.compile(rb"^<(\d{1,3})>")
_VER = re.compile(rb"^\d{1,2}\s")                                  # RFC 5424 version digit right after <PRI>
# RFC 3164 header: "Mmm dd hh:mm:ss host tag…" – strip to a cleaner message while keeping the host.
_RFC3164 = re.compile(r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+(\S+)\s+(.*)$", re.S)
# RFC 5424 header remainder after <PRI>: "VER TIMESTAMP HOST APP PROCID MSGID [SD|-] MSG"
_RFC5424 = re.compile(r"^\d{1,2}\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(?:-\s+)?(.*)$", re.S)


def _field(text: str, key: str) -> str | None:
    """Extract a key=value / key=\"value\" field (Sophos & co. send key=value messages)."""
    m = re.search(rf'\b{key}=(?:"([^"]*)"|(\S+))', text)
    return (m.group(1) if m.group(1) is not None else m.group(2)) if m else None

_subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
_pending: list[tuple] = []          # rows waiting to be flushed to disk
_seq = count(1)
_db: sqlite3.Connection | None = None


# ------------------------------------------------------------------ parsing
def _printable_ratio_ok(body: bytes) -> bool:
    """Reject binary / non-syslog traffic (e.g. a TLS ClientHello hitting the port): a real syslog line is
    almost entirely printable text."""
    if not body:
        return False
    bad = sum(1 for b in body if b < 9 or (13 < b < 32))   # control chars except \t,\n,\v,\f,\r
    return bad / len(body) <= 0.10


def _parse(raw: bytes) -> dict | None:
    pri = fac = sev = None
    body = raw
    m = _PRI.match(raw)
    if m:
        pri = int(m.group(1))
        fac, sev = pri >> 3, pri & 7
        body = raw[m.end():]
    elif not _printable_ratio_ok(raw):
        return None                 # no <PRI> and looks binary → not syslog, drop it
    if not _printable_ratio_ok(body):
        return None
    text = body.decode("utf-8", "replace").replace("\x00", "").rstrip("\r\n")
    if not text.strip():
        return None
    host = None
    if m and _VER.match(body):                       # RFC 5424
        m5 = _RFC5424.match(text)
        if m5:
            host = m5.group(2) if m5.group(2) != "-" else None
            text = m5.group(6)
    else:                                            # RFC 3164
        m3 = _RFC3164.match(text)
        if m3:
            host, text = m3.group(2), m3.group(3)
    text = "".join(ch for ch in text if ch >= " " or ch == "\t").strip()
    if not text:
        return None
    log_type = _field(text, "log_type")
    subtype = _field(text, "log_subtype")
    sev_word = (_field(text, "severity") or "").lower()
    if sev_word in SEV_WORD:                 # a device-provided severity word is more meaningful than the facility PRI
        sev = SEV_WORD[sev_word]
    return {"id": next(_seq), "ts": time.time(), "sev": sev,
            "sev_label": SEVERITY[sev] if sev is not None else None,
            "facility": FACILITY[fac] if fac is not None and fac < len(FACILITY) else fac,
            "host": host, "msg": text, "log_type": log_type, "subtype": subtype}


def _row_to_dict(r) -> dict:
    return {"id": r[0], "ts": datetime.fromtimestamp(r[1], timezone.utc).isoformat(), "sev": r[2],
            "sev_label": SEVERITY[r[2]] if r[2] is not None and r[2] < len(SEVERITY) else None,
            "facility": r[3], "host": r[4], "msg": r[5], "log_type": r[6], "subtype": r[7]}


# ------------------------------------------------------------------ ingest
def feed(ip: str, raw: bytes):
    subs = _subs.get(ip)
    for line in raw.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        rec = _parse(line)
        if not rec:
            continue
        _pending.append((rec["id"], ip, rec["ts"], rec["sev"], rec["facility"], rec["host"], rec["msg"],
                         rec["log_type"], rec["subtype"]))
        if subs:
            for q in list(subs):
                try:
                    q.put_nowait(rec)
                except asyncio.QueueFull:
                    pass


# ------------------------------------------------------------------ queries
_COLS = "id, ts, sev, facility, host, msg, log_type, subtype"


def tail(ip: str, limit: int = 500, log_type: str | None = None, q: str | None = None,
         max_sev: int | None = None, subtype: str | None = None) -> list[dict]:
    if not _db:
        return []
    where = ["ip=?"]
    args: list = [ip]
    if log_type:
        where.append("log_type=?")
        args.append(log_type)
    if subtype:
        where.append("subtype=?")
        args.append(subtype)
    if max_sev is not None:          # only lines at this severity or worse (lower number = worse)
        where.append("sev IS NOT NULL AND sev<=?")
        args.append(max_sev)
    if q:
        where.append("msg LIKE ?")
        args.append(f"%{q}%")
    args.append(max(1, min(limit, MAX_LINES)))
    cur = _db.execute(f"SELECT {_COLS} FROM lines WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", args)
    return [_row_to_dict(r) for r in reversed(cur.fetchall())]


def types(ip: str) -> list[dict]:
    """Distinct log types seen for a source (for the filter dropdown), most frequent first."""
    if not _db:
        return []
    cur = _db.execute("SELECT COALESCE(log_type,'—'), COUNT(*) FROM lines WHERE ip=? GROUP BY log_type "
                      "ORDER BY COUNT(*) DESC", (ip,))
    return [{"type": r[0], "lines": r[1]} for r in cur.fetchall()]


def subtypes(ip: str, log_type: str) -> list[dict]:
    """Distinct subtypes (e.g. Allowed/Denied) for a given log type – drives the per-tab action filter."""
    if not _db or not log_type:
        return []
    cur = _db.execute("SELECT subtype, COUNT(*) FROM lines WHERE ip=? AND log_type=? AND subtype IS NOT NULL "
                      "GROUP BY subtype ORDER BY COUNT(*) DESC", (ip, log_type))
    return [{"subtype": r[0], "lines": r[1]} for r in cur.fetchall()]


def sources() -> list[dict]:
    if not _db:
        return []
    cur = _db.execute("SELECT ip, COUNT(*), MAX(ts) FROM lines GROUP BY ip ORDER BY MAX(ts) DESC")
    return [{"ip": r[0], "lines": r[1], "last": r[2]} for r in cur.fetchall()]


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


# ------------------------------------------------------------------ storage
def _init_db():
    global _db, _seq
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("CREATE TABLE IF NOT EXISTS lines "
                 "(id INTEGER PRIMARY KEY, ip TEXT NOT NULL, ts REAL NOT NULL, sev INTEGER, "
                 " facility TEXT, host TEXT, msg TEXT NOT NULL, log_type TEXT, subtype TEXT)")
    for col in ("log_type", "subtype"):   # additive migration for an existing table
        try:
            conn.execute(f"ALTER TABLE lines ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    conn.execute("CREATE INDEX IF NOT EXISTS ix_lines_ip_id ON lines(ip, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_lines_ts ON lines(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_lines_ip_type ON lines(ip, log_type)")
    conn.commit()
    _db = conn
    mx = conn.execute("SELECT COALESCE(MAX(id), 0) FROM lines").fetchone()[0]
    _seq = count(mx + 1)


async def _writer():
    """Flush buffered lines to disk in batches and prune old rows – keeps the event loop responsive."""
    last_prune = 0.0
    while True:
        await asyncio.sleep(1.0)
        if _pending:
            batch, _pending[:] = _pending[:], []
            try:
                _db.executemany("INSERT OR REPLACE INTO lines (id, ip, ts, sev, facility, host, msg, log_type, subtype) "
                                "VALUES (?,?,?,?,?,?,?,?,?)", batch)
                _db.commit()
            except Exception as e:  # noqa: BLE001
                log.warning("Syslog-Schreiben fehlgeschlagen: %s", e)
        now = time.time()
        if now - last_prune > 300:   # retention every 5 min
            last_prune = now
            try:
                _db.execute("DELETE FROM lines WHERE ts < ?", (now - RETENTION_DAYS * 86400,))
                over = _db.execute("SELECT COUNT(*) FROM lines").fetchone()[0] - MAX_ROWS
                if over > 0:
                    _db.execute("DELETE FROM lines WHERE id IN (SELECT id FROM lines ORDER BY id LIMIT ?)", (over,))
                _db.commit()
            except Exception as e:  # noqa: BLE001
                log.warning("Syslog-Aufräumen fehlgeschlagen: %s", e)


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
    _init_db()
    asyncio.create_task(_writer())
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(_UDP, local_addr=("0.0.0.0", BIND_PORT))
        log.info("Syslog-Empfänger (UDP) lauscht auf :%d → %s", BIND_PORT, DB_PATH)
    except Exception as e:  # noqa: BLE001 – a busy port must not stop the app
        log.warning("Syslog UDP :%d konnte nicht gestartet werden: %s", BIND_PORT, e)
    try:
        await asyncio.start_server(_tcp_client, "0.0.0.0", BIND_PORT)
        log.info("Syslog-Empfänger (TCP) lauscht auf :%d", BIND_PORT)
    except Exception as e:  # noqa: BLE001
        log.warning("Syslog TCP :%d konnte nicht gestartet werden: %s", BIND_PORT, e)
