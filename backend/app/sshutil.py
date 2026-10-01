"""SSH helpers: connection with trust-on-first-use host key pinning, command & script execution."""
import asyncio
import secrets
import shlex
from dataclasses import dataclass

import asyncssh

from .crypto import decrypt
from .db import session
from .models import Credential, Host


class SSHError(Exception):
    pass


@dataclass
class Result:
    exit_status: int
    stdout: str
    stderr: str

    @property
    def ok(self):
        return self.exit_status == 0

    def as_dict(self):
        return {"exit": self.exit_status, "stdout": self.stdout, "stderr": self.stderr}


def _client_keys(cred: Credential):
    if cred.auth_type != "key":
        return None
    key = decrypt(cred.secret)
    if not key:
        raise SSHError("Kein privater Schlüssel hinterlegt")
    return [asyncssh.import_private_key(key, decrypt(cred.passphrase))]


async def connect(host: Host, timeout: int = 15) -> asyncssh.SSHClientConnection:
    cred = host.credential
    if not cred:
        raise SSHError(f"Host {host.name} hat keine Zugangsdaten")
    kwargs = dict(
        host=host.address, port=host.port, username=cred.username, known_hosts=None,
        connect_timeout=timeout, keepalive_interval=30,
    )
    if cred.auth_type == "key":
        kwargs["client_keys"] = _client_keys(cred)
        kwargs["password"] = None
    else:
        kwargs["password"] = decrypt(cred.secret)
        kwargs["client_keys"] = None
    try:
        conn = await asyncssh.connect(**kwargs)
    except (OSError, asyncssh.Error, asyncio.TimeoutError) as e:
        raise SSHError(f"Verbindung zu {host.address}:{host.port} fehlgeschlagen: {e}") from e

    fp = conn.get_server_host_key().get_fingerprint("sha256")
    if host.host_key and host.host_key != fp:
        conn.close()
        raise SSHError(
            f"Host-Key von {host.name} hat sich geändert! Erwartet {host.host_key}, erhalten {fp}. "
            "Falls gewollt, Host-Key in den Host-Einstellungen zurücksetzen."
        )
    if not host.host_key:
        with session() as db:
            h = db.get(Host, host.id)
            if h:
                h.host_key = fp
                db.commit()
        host.host_key = fp
    return conn


def _sudo_prefix(cred: Credential) -> tuple[str, str | None]:
    if cred.username == "root":
        return "", None
    pw = decrypt(cred.sudo_password) or (decrypt(cred.secret) if cred.auth_type == "password" else None)
    if pw:
        return "sudo -S -p '' ", pw + "\n"
    return "sudo -n ", None


async def run(host: Host, command: str, sudo: bool = False, timeout: int = 120,
              conn: asyncssh.SSHClientConnection | None = None) -> Result:
    own = conn is None
    if own:
        conn = await connect(host)
    try:
        stdin = None
        if sudo:
            prefix, stdin = _sudo_prefix(host.credential)
            command = f"{prefix}sh -c {shlex.quote(command)}"
        try:
            r = await asyncio.wait_for(conn.run(command, input=stdin, check=False), timeout)
        except asyncio.TimeoutError:
            return Result(124, "", f"Timeout nach {timeout}s")
        return Result(r.exit_status if r.exit_status is not None else -1, str(r.stdout or ""), str(r.stderr or ""))
    finally:
        if own:
            conn.close()


INTERPRETERS = {"bash": "bash", "sh": "sh", "python3": "python3", "perl": "perl", "powershell": "pwsh -NoProfile -File"}


async def run_script(host: Host, content: str, interpreter: str = "bash", sudo: bool = False,
                     timeout: int = 600, env: dict | None = None) -> Result:
    conn = await connect(host)
    try:
        path = f"/tmp/.itm-{secrets.token_hex(8)}"
        async with conn.start_sftp_client() as sftp:
            async with sftp.open(path, "w") as f:
                await f.write(content.replace("\r\n", "\n"))
            await sftp.chmod(path, 0o700)
        exports = " ".join(f"{k}={shlex.quote(str(v))}" for k, v in (env or {}).items())
        cmd = f"{exports + ' ' if exports else ''}{INTERPRETERS.get(interpreter, 'bash')} {path}"
        try:
            return await run(host, cmd, sudo=sudo, timeout=timeout, conn=conn)
        finally:
            await conn.run(f"rm -f {path}", check=False)
    finally:
        conn.close()


async def put_file(conn: asyncssh.SSHClientConnection, path: str, data: bytes, mode: int | None = None):
    async with conn.start_sftp_client() as sftp:
        async with sftp.open(path, "wb") as f:
            await f.write(data)
        if mode is not None:
            await sftp.chmod(path, mode)


def generate_keypair(comment: str = "it-manager") -> tuple[str, str]:
    key = asyncssh.generate_private_key("ssh-ed25519", comment=comment)
    return key.export_private_key().decode(), key.export_public_key().decode().strip()


# ---------------------------------------------------------------- detached execution
# Commands run on the host via setsid/nohup with output going to a log file, so they survive
# SSH disconnects and restarts of this server. We stream the log back with tail and can re-attach later.
RUN_DIR = "/var/tmp/itm-runs"
EXIT_MARK = "__ITM_EXIT__:"
PID_MARK = "__ITM_PID__:"


def _follow_script(log: str, pid: str) -> str:
    """Stream log until pid exits (works with GNU tail and busybox)."""
    return f"""LOG={shlex.quote(log)}; PID={pid}
if tail --help 2>&1 | grep -q -- --pid; then
  tail -n +1 -f --pid=$PID "$LOG"
else
  tail -n +1 -f "$LOG" & T=$!
  while kill -0 $PID 2>/dev/null; do sleep 1; done
  sleep 1; kill $T 2>/dev/null
fi
"""


def _wrapper(inner: str, tag: str) -> str:
    log = f"{RUN_DIR}/{tag}.log"
    # subshell: an `exit` in the command must not skip writing the exit code
    body = f'(\n{inner}\n)\necho "{EXIT_MARK}$?" >> "$0"'
    return f"""mkdir -p {RUN_DIR} && chmod 700 {RUN_DIR}
find {RUN_DIR} -type f -mtime +14 -delete 2>/dev/null
LOG={shlex.quote(log)}; : > "$LOG"
setsid nohup sh -c {shlex.quote(body)} "$LOG" >> "$LOG" 2>&1 < /dev/null &
PID=$!
echo "{PID_MARK}$PID"
{_follow_script(log, '$PID')}"""


async def _stream(conn: asyncssh.SSHClientConnection, host: Host, command: str, sudo: bool, on_chunk,
                  timeout: int) -> tuple[str, bool]:
    stdin = None
    if sudo:
        prefix, stdin = _sudo_prefix(host.credential)
        command = f"{prefix}sh -c {shlex.quote(command)}"
    proc = await conn.create_process(command, stderr=asyncssh.STDOUT)
    if stdin:
        proc.stdin.write(stdin)
    proc.stdin.write_eof()
    out = []
    try:
        async with asyncio.timeout(timeout):
            while True:
                chunk = await proc.stdout.read(8192)
                if not chunk:
                    break
                out.append(chunk)
                if on_chunk:
                    await on_chunk(chunk)
        return "".join(out), False
    except TimeoutError:
        return "".join(out), True
    finally:
        proc.close()


def _parse(output: str) -> tuple[str, int | None, str | None]:
    pid, code, lines = None, None, []
    for line in output.splitlines(keepends=True):
        if line.startswith(PID_MARK):
            pid = line[len(PID_MARK):].strip()
        elif line.startswith(EXIT_MARK):
            try:
                code = int(line[len(EXIT_MARK):].strip())
            except ValueError:
                code = -1
        else:
            lines.append(line)
    return "".join(lines), code, pid


class _Filter:
    """Removes marker lines from the live stream, reports the pid as soon as it is known."""

    def __init__(self, on_chunk, on_pid):
        self.buf, self.on_chunk, self.on_pid = "", on_chunk, on_pid

    async def __call__(self, chunk: str):
        self.buf += chunk
        *lines, self.buf = self.buf.split("\n")
        out = []
        for line in lines:
            if line.startswith(PID_MARK):
                if self.on_pid:
                    await self.on_pid(line[len(PID_MARK):].strip())
            elif not line.startswith(EXIT_MARK):
                out.append(line + "\n")
        if out and self.on_chunk:
            await self.on_chunk("".join(out))


# Docker packages are never part of regular updates (own action "Docker aktualisieren"): every run holds the
# installed docker/containerd/runc packages for its duration; the trap releases only what it held.
DOCKER_PKGS = "dpkg-query -W -f='${Package} ${Status}\\n' 'docker*' 'containerd*' 'runc' 'moby-*' 2>/dev/null | awk '/ok installed/{print $1}'"
DOCKER_HOLD = r"""if [ "$(id -u)" = 0 ] && command -v apt-mark >/dev/null 2>&1; then
  ITM_HELD=""
  for p in $(""" + DOCKER_PKGS + r"""); do
    apt-mark showhold | grep -qx "$p" || ITM_HELD="$ITM_HELD $p"
  done
  if [ -n "$ITM_HELD" ]; then
    apt-mark hold $ITM_HELD >/dev/null && echo ">>> Docker-Pakete bleiben unverändert (eigener Befehl „Docker aktualisieren“):$ITM_HELD"
    trap 'apt-mark unhold $ITM_HELD >/dev/null' EXIT
  fi
fi
"""
# On the host that runs IT-Manager itself, needrestart must not restart services (docker, systemd-networkd …) mid-run.
SELF_GUARD = "export NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l\n"


async def run_detached(host: Host, tag: str, *, command: str | None = None, script: str | None = None,
                       interpreter: str = "bash", sudo: bool = False, timeout: int = 3600, env: dict | None = None,
                       on_chunk=None, on_pid=None, self_guard: bool = False, hold_docker: bool = True) -> Result:
    conn = await connect(host)
    try:
        exports = "".join(f"export {k}={shlex.quote(str(v))}\n" for k, v in (env or {}).items())
        if self_guard:
            exports = SELF_GUARD + exports
        if hold_docker:
            exports = DOCKER_HOLD + exports
        if script is not None:
            path = f"/tmp/.itm-{secrets.token_hex(8)}"
            async with conn.start_sftp_client() as sftp:
                async with sftp.open(path, "w") as f:
                    await f.write(script.replace("\r\n", "\n"))
                await sftp.chmod(path, 0o755)
            inner = f"{exports}{INTERPRETERS.get(interpreter, 'bash')} {path}; rc=$?; rm -f {path}; (exit $rc)"
        else:
            inner = f"{exports}{command}"
        output, timed_out = await _stream(conn, host, _wrapper(inner, tag), sudo, _Filter(on_chunk, on_pid), timeout)
        text, code, pid = _parse(output)
        if timed_out:
            if pid:
                await _stream(conn, host, f"kill -TERM -{pid} 2>/dev/null || kill -TERM {pid}", sudo, None, 30)
            return Result(124, text, f"Timeout nach {timeout}s – Prozess beendet")
        if code is None:
            return Result(-1, text, "Prozess ohne Exit-Code beendet (abgebrochen?)")
        return Result(code, text, "")
    finally:
        conn.close()


async def reattach(host: Host, tag: str, pid: str, sudo: bool, on_chunk=None, timeout: int = 6 * 3600) -> Result:
    """Follow a detached run again (e.g. after a restart of this server)."""
    conn = await connect(host)
    try:
        log = f"{RUN_DIR}/{tag}.log"
        output, timed_out = await _stream(conn, host, _follow_script(log, shlex.quote(pid)), sudo,
                                          _Filter(on_chunk, None), timeout)
        text, code, _ = _parse(output)
        if code is None:
            return Result(-1, text, "Prozess wurde auf dem Host beendet, Exit-Code unbekannt")
        return Result(code, text, "")
    finally:
        conn.close()
