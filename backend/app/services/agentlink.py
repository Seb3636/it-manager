"""Agent channel: the agent keeps an outbound WebSocket to the server; commands travel back over it.

AgentConnection mimics the subset of asyncssh.SSHClientConnection the rest of the code uses (run, create_process,
start_sftp_client, close), so updates, scripts, services, logs, docker, checks, backups, certificate deployment and the
terminal work unchanged for hosts with transport "agent".
"""
import asyncio
import base64
import codecs
import itertools
import json
import logging
import shlex

from fastapi import WebSocket

log = logging.getLogger("itm.agentlink")
STDOUT = object()  # stand-in for asyncssh.STDOUT when callers pass it
links: dict[int, "AgentLink"] = {}


class LinkError(Exception):
    pass


class AgentLink:
    def __init__(self, host_id: int, ws: WebSocket, version: str | None, allow_commands: bool):
        self.host_id, self.ws, self.version, self.allow_commands = host_id, ws, version, allow_commands
        self.ids = itertools.count(1)
        self.procs: dict[int, "AgentProcess"] = {}
        self.pending: dict[int, asyncio.Future] = {}
        self.streams: dict[int, asyncio.Queue] = {}  # probe TCP relays
        self.lock = asyncio.Lock()
        self.closed = False

    async def send(self, **msg):
        if self.closed:
            raise LinkError("Agent-Verbindung getrennt")
        async with self.lock:
            await self.ws.send_text(json.dumps(msg))

    def dispatch(self, m: dict):
        t, pid = m.get("t"), m.get("id")
        if t == "out" and pid in self.procs:
            self.procs[pid].feed(m.get("s", "o"), base64.b64decode(m.get("d", "")))
        elif t == "exit" and pid in self.procs:
            self.procs.pop(pid).finish(int(m.get("code", -1)))
        elif t == "tcp_data" and pid in self.streams:
            self.streams[pid].put_nowait(base64.b64decode(m.get("d", "")))
        elif t == "tcp_close" and pid in self.streams:
            self.streams[pid].put_nowait(None)
        elif t == "res" and pid in self.pending:
            fut = self.pending.pop(pid)
            if not fut.done():
                fut.set_result(m)

    def shutdown(self):
        self.closed = True
        for p in list(self.procs.values()):
            p.finish(-1, "Agent-Verbindung getrennt")
        self.procs.clear()
        for q in self.streams.values():
            q.put_nowait(None)
        self.streams.clear()
        for f in self.pending.values():
            if not f.done():
                f.set_exception(LinkError("Agent-Verbindung getrennt"))
        self.pending.clear()

    async def request(self, wait: float = 120, pid: int | None = None, **msg) -> dict:
        pid = pid or next(self.ids)
        fut = asyncio.get_running_loop().create_future()
        self.pending[pid] = fut
        await self.send(id=pid, **msg)
        try:
            return await asyncio.wait_for(fut, wait)
        finally:
            self.pending.pop(pid, None)


class _Stream:
    def __init__(self, encoding):
        self.q: asyncio.Queue = asyncio.Queue()
        self.buf = b""
        self.eof = False
        self.dec = codecs.getincrementaldecoder(encoding)(errors="replace") if encoding else None

    def put(self, data: bytes | None):
        self.q.put_nowait(data)

    async def read(self, n: int = -1):
        while not self.eof and (n < 0 or not self.buf):
            data = await self.q.get()
            if data is None:
                self.eof = True
                break
            self.buf += data
            if n >= 0:
                break
        if n < 0:
            out, self.buf = self.buf, b""
        else:
            out, self.buf = self.buf[:n], self.buf[n:]
        if self.dec is None:
            return out
        return self.dec.decode(out, final=self.eof and not self.buf)


class _Stdin:
    def __init__(self, proc):
        self.proc = proc

    def write(self, data):
        if isinstance(data, str):
            data = data.encode()
        asyncio.ensure_future(self.proc.link.send(t="stdin", id=self.proc.id, d=base64.b64encode(data).decode()))

    def write_eof(self):
        asyncio.ensure_future(self.proc.link.send(t="eof", id=self.proc.id))


class AgentProcess:
    def __init__(self, link: AgentLink, merge: bool, encoding: str | None):
        self.link, self.id = link, next(link.ids)
        self.merge = merge
        self.stdout, self.stderr = _Stream(encoding), _Stream(encoding)
        self.stdin = _Stdin(self)
        self.exit_status: int | None = None
        self.done = asyncio.Event()
        link.procs[self.id] = self

    def feed(self, stream: str, data: bytes):
        (self.stderr if stream == "e" and not self.merge else self.stdout).put(data)

    def finish(self, code: int, error: str | None = None):
        if error:
            self.stderr.put(f"{error}\n".encode())
        self.exit_status = code
        self.stdout.put(None)
        self.stderr.put(None)
        self.done.set()

    async def wait(self):
        await self.done.wait()
        return self

    def change_terminal_size(self, cols, rows, *_):
        asyncio.ensure_future(self.link.send(t="resize", id=self.id, cols=int(cols), rows=int(rows)))

    def close(self):
        if not self.done.is_set():
            asyncio.ensure_future(self._kill())

    async def _kill(self):
        try:
            await self.link.send(t="kill", id=self.id)
        except LinkError:
            pass


class _Result:
    def __init__(self, exit_status, stdout, stderr):
        self.exit_status, self.stdout, self.stderr = exit_status, stdout, stderr
        self.returncode = exit_status


class _SFTPFile:
    def __init__(self, conn, path, mode):
        self.conn, self.path, self.binary, self.data = conn, path, "b" in mode, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        if exc[0] is None:
            payload = b"".join(x if isinstance(x, bytes) else x.encode() for x in self.data)
            await self.conn.write_file(self.path, payload)

    async def write(self, data):
        self.data.append(data)


class _SFTP:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    def open(self, path, mode="r"):
        if "w" not in mode:
            raise LinkError("Über den Agent-Kanal können Dateien nur geschrieben werden")
        return _SFTPFile(self.conn, path, mode)

    async def chmod(self, path, mode):
        await self.conn.run(f"chmod {mode:o} {shlex.quote(path)}")

    async def makedirs(self, path, exist_ok=True):
        await self.conn.run(f"mkdir -p {shlex.quote(path)}")


class AgentConnection:
    """asyncssh-like facade over an AgentLink (the agent runs as root/SYSTEM – no sudo needed)."""

    def __init__(self, link: AgentLink):
        self.link = link

    async def create_process(self, command: str | None = None, stderr=None, encoding: str | None = "utf-8",
                             term_type: str | None = None, term_size=None, **_):
        merge = stderr is not None and stderr is not False  # asyncssh.STDOUT or our STDOUT
        proc = AgentProcess(self.link, merge, encoding)
        cols, rows = (term_size or (120, 32))[:2]
        await self.link.send(t="spawn", id=proc.id, cmd=command, pty=bool(term_type), term=term_type,
                             cols=cols, rows=rows, merge=merge)
        return proc

    async def run(self, command: str, input: str | bytes | None = None, check: bool = False,
                  encoding: str | None = "utf-8", errors: str = "replace", **_):
        proc = await self.create_process(command, encoding=encoding)
        try:
            if input is not None:
                proc.stdin.write(input)
            proc.stdin.write_eof()
            out, err = await asyncio.gather(proc.stdout.read(), proc.stderr.read())
            await proc.wait()
        except asyncio.CancelledError:
            proc.close()
            raise
        if check and proc.exit_status != 0:
            raise LinkError(f"Befehl fehlgeschlagen (Exit {proc.exit_status}): {err or out}")
        return _Result(proc.exit_status, out, err)

    async def write_file(self, path: str, data: bytes, mode: int | None = None):
        r = await self.link.request(wait=300, t="write", path=path, d=base64.b64encode(data).decode(), mode=mode)
        if not r.get("ok"):
            raise LinkError(f"Datei {path} konnte nicht geschrieben werden: {r.get('error')}")

    def start_sftp_client(self):
        return _SFTP(self)

    def close(self):
        pass  # the channel stays open


def get_connection(host) -> AgentConnection:
    link = links.get(host.id)
    if not link or link.closed:
        raise LinkError(f"Agent von {host.name} ist nicht verbunden")
    if host.approved is False:
        raise LinkError(f"{host.name} wartet auf Freigabe – erst danach sind Befehle möglich")
    if host.monitor_only or not link.allow_commands:
        raise LinkError(f"{host.name} ist im Nur-Monitoring-Modus – Befehle sind deaktiviert")
    return AgentConnection(link)


def is_connected(host_id: int) -> bool:
    link = links.get(host_id)
    return bool(link and not link.closed)

