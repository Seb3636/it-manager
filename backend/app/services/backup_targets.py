"""Backup storage backends: local folder, SFTP, SMB/CIFS, WebDAV (e.g. Nextcloud), S3-compatible."""
import asyncio
import os
import posixpath
import shutil
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree as ET

import asyncssh
import httpx

from ..crypto import decrypt_json
from ..db import session
from ..models import BackupTarget, Host

TYPES = {"local": "Lokaler Ordner", "sftp": "SFTP / SSH", "smb": "SMB / Windows-Freigabe", "webdav": "WebDAV / Nextcloud",
         "s3": "S3-kompatibel (MinIO, Hetzner, Wasabi, AWS)", "email": "E-Mail (Anhang)"}


class TargetError(Exception):
    pass


def _ts(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return v.timestamp()


class Backend:
    def __init__(self, t: BackupTarget):
        self.t, self.cfg, self.sec = t, t.config or {}, decrypt_json(t.secrets)

    async def put(self, local: str, name: str): ...
    async def get(self, name: str, local: str): ...
    async def list(self) -> list[dict]: ...
    async def delete(self, name: str): ...

    async def test(self) -> str:
        import tempfile
        name = f".itm-write-test-{int(datetime.now().timestamp())}"
        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            f.write(b"IT-Manager Schreibtest")
        try:
            await self.put(f.name, name)
            files = await self.list()
            if not any(x["name"] == name for x in files):
                raise TargetError("Testdatei geschrieben, aber nicht in der Auflistung gefunden")
            await self.delete(name)
        finally:
            os.unlink(f.name)
        n = len([x for x in files if not x["name"].startswith(".itm-")])
        return f"Schreiben, Auflisten und Löschen ok · {n} vorhandene Sicherung(en)"


# ------------------------------------------------------------------ local
class Local(Backend):
    @property
    def dir(self) -> Path:
        p = Path(self.cfg.get("path") or "/data/backups")
        if not p.is_absolute() or ".." in p.parts:
            raise TargetError("Pfad muss absolut sein")
        p.mkdir(parents=True, exist_ok=True)
        return p

    async def put(self, local, name):
        await asyncio.to_thread(shutil.copyfile, local, self.dir / name)

    async def get(self, name, local):
        await asyncio.to_thread(shutil.copyfile, self.dir / name, local)

    async def list(self):
        return [{"name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime}
                for f in self.dir.iterdir() if f.is_file()]

    async def delete(self, name):
        (self.dir / name).unlink(missing_ok=True)


# ------------------------------------------------------------------ SFTP
class Sftp(Backend):
    async def _conn(self):
        if self.t.host_id:  # reuse the SSH credential of a managed host
            from ..sshutil import connect
            with session() as db:
                h = db.get(Host, self.t.host_id)
            if not h:
                raise TargetError("Host nicht gefunden")
            return await connect(h)
        kw = dict(host=self.cfg["host"], port=int(self.cfg.get("port") or 22), username=self.cfg.get("username"),
                  known_hosts=None, connect_timeout=20)
        if self.sec.get("private_key"):
            kw["client_keys"] = [asyncssh.import_private_key(self.sec["private_key"])]
        else:
            kw["password"], kw["client_keys"] = self.sec.get("password"), None
        try:
            return await asyncssh.connect(**kw)
        except (OSError, asyncssh.Error) as e:
            raise TargetError(f"SFTP-Verbindung fehlgeschlagen: {e}") from e

    @property
    def path(self) -> str:
        return (self.cfg.get("path") or "backups").rstrip("/") or "/"

    async def put(self, local, name):
        conn = await self._conn()
        try:
            async with conn.start_sftp_client() as s:
                await s.makedirs(self.path, exist_ok=True)
                await s.put(local, posixpath.join(self.path, name))
        finally:
            conn.close()

    async def get(self, name, local):
        conn = await self._conn()
        try:
            async with conn.start_sftp_client() as s:
                await s.get(posixpath.join(self.path, name), local)
        finally:
            conn.close()

    async def list(self):
        conn = await self._conn()
        try:
            async with conn.start_sftp_client() as s:
                await s.makedirs(self.path, exist_ok=True)
                return [{"name": e.filename, "size": e.attrs.size, "mtime": e.attrs.mtime}
                        for e in await s.readdir(self.path) if e.filename not in (".", "..") and e.attrs.type == 1]
        finally:
            conn.close()

    async def delete(self, name):
        conn = await self._conn()
        try:
            async with conn.start_sftp_client() as s:
                await s.remove(posixpath.join(self.path, name))
        finally:
            conn.close()


# ------------------------------------------------------------------ SMB
class Smb(Backend):
    def _base(self) -> str:
        import smbclient
        server = self.cfg["server"]
        smbclient.register_session(server, username=self.cfg.get("username") or None, password=self.sec.get("password") or None,
                                   port=int(self.cfg.get("port") or 445), encrypt=bool(self.cfg.get("encrypt", False)))
        path = (self.cfg.get("path") or "").strip("/\\").replace("/", "\\")
        base = f"\\\\{server}\\{self.cfg['share']}" + (f"\\{path}" if path else "")
        smbclient.makedirs(base, exist_ok=True)
        return base

    def _put(self, local, name):
        import smbclient
        with open(local, "rb") as fi, smbclient.open_file(f"{self._base()}\\{name}", mode="wb") as fo:
            shutil.copyfileobj(fi, fo, 1024 * 1024)

    def _get(self, name, local):
        import smbclient
        with smbclient.open_file(f"{self._base()}\\{name}", mode="rb") as fi, open(local, "wb") as fo:
            shutil.copyfileobj(fi, fo, 1024 * 1024)

    def _list(self):
        import smbclient
        return [{"name": e.name, "size": e.stat().st_size, "mtime": e.stat().st_mtime}
                for e in smbclient.scandir(self._base()) if e.is_file()]

    def _delete(self, name):
        import smbclient
        smbclient.remove(f"{self._base()}\\{name}")

    async def put(self, local, name):
        await asyncio.to_thread(self._wrap, self._put, local, name)

    async def get(self, name, local):
        await asyncio.to_thread(self._wrap, self._get, name, local)

    async def list(self):
        return await asyncio.to_thread(self._wrap, self._list)

    async def delete(self, name):
        await asyncio.to_thread(self._wrap, self._delete, name)

    @staticmethod
    def _wrap(fn, *a):
        try:
            return fn(*a)
        except Exception as e:  # noqa: BLE001
            raise TargetError(f"SMB: {e}") from e


# ------------------------------------------------------------------ WebDAV
class WebDav(Backend):
    def _client(self):
        return httpx.AsyncClient(auth=(self.cfg.get("username", ""), self.sec.get("password", "")),
                                 verify=bool(self.cfg.get("verify_tls", True)), timeout=httpx.Timeout(30, read=600, write=600))

    @property
    def url(self) -> str:
        return self.cfg["url"].rstrip("/") + "/"

    async def _ensure_dir(self, c):
        r = await c.request("PROPFIND", self.url, headers={"Depth": "0"})
        if r.status_code == 404:
            # create missing folders one by one (MKCOL is not recursive)
            parsed = urlparse(self.url)
            parts = [p for p in parsed.path.split("/") if p]
            for i in range(1, len(parts) + 1):
                u = f"{parsed.scheme}://{parsed.netloc}/" + "/".join(parts[:i]) + "/"
                rr = await c.request("PROPFIND", u, headers={"Depth": "0"})
                if rr.status_code == 404:
                    await c.request("MKCOL", u)
        elif r.status_code == 401:
            raise TargetError("WebDAV: Anmeldung fehlgeschlagen (bei Nextcloud ein App-Passwort verwenden)")

    async def put(self, local, name):
        async with self._client() as c:
            await self._ensure_dir(c)

            async def body():
                with open(local, "rb") as f:
                    while chunk := f.read(1024 * 1024):
                        yield chunk
            r = await c.put(self.url + quote(name), content=body(), headers={"Content-Length": str(os.path.getsize(local))})
            if r.status_code >= 300:
                raise TargetError(f"WebDAV-Upload: HTTP {r.status_code}")

    async def get(self, name, local):
        async with self._client() as c, c.stream("GET", self.url + quote(name)) as r:
            if r.status_code >= 300:
                raise TargetError(f"WebDAV-Download: HTTP {r.status_code}")
            with open(local, "wb") as f:
                async for chunk in r.aiter_bytes():
                    f.write(chunk)

    async def list(self):
        async with self._client() as c:
            await self._ensure_dir(c)
            r = await c.request("PROPFIND", self.url, headers={"Depth": "1"})
            if r.status_code >= 300:
                raise TargetError(f"WebDAV-Auflistung: HTTP {r.status_code}")
        ns = {"d": "DAV:"}
        out = []
        base = urlparse(self.url).path.rstrip("/")
        for resp in ET.fromstring(r.content).findall("d:response", ns):
            href = unquote(resp.findtext("d:href", "", ns)).rstrip("/")
            prop = resp.find("d:propstat/d:prop", ns)
            if href == base or prop is None or prop.find("d:resourcetype/d:collection", ns) is not None:
                continue
            mod = prop.findtext("d:getlastmodified", None, ns)
            out.append({"name": href.rsplit("/", 1)[-1], "size": int(prop.findtext("d:getcontentlength", "0", ns) or 0),
                        "mtime": parsedate_to_datetime(mod).timestamp() if mod else None})
        return out

    async def delete(self, name):
        async with self._client() as c:
            r = await c.delete(self.url + quote(name))
            if r.status_code >= 300 and r.status_code != 404:
                raise TargetError(f"WebDAV-Löschen: HTTP {r.status_code}")


# ------------------------------------------------------------------ S3
class S3(Backend):
    def _client(self):
        from minio import Minio
        ep = self.cfg["endpoint"].replace("https://", "").replace("http://", "").rstrip("/")
        return Minio(ep, access_key=self.sec.get("access_key"), secret_key=self.sec.get("secret_key"),
                     secure=bool(self.cfg.get("secure", True)), region=self.cfg.get("region") or None)

    @property
    def prefix(self) -> str:
        p = (self.cfg.get("prefix") or "").strip("/")
        return f"{p}/" if p else ""

    def _wrap(self, fn):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            raise TargetError(f"S3: {e}") from e

    async def put(self, local, name):
        await asyncio.to_thread(self._wrap, lambda: self._client().fput_object(self.cfg["bucket"], self.prefix + name, local))

    async def get(self, name, local):
        await asyncio.to_thread(self._wrap, lambda: self._client().fget_object(self.cfg["bucket"], self.prefix + name, local))

    async def list(self):
        def fn():
            return [{"name": o.object_name[len(self.prefix):], "size": o.size, "mtime": _ts(o.last_modified)}
                    for o in self._client().list_objects(self.cfg["bucket"], prefix=self.prefix)
                    if not o.is_dir and "/" not in o.object_name[len(self.prefix):]]
        return await asyncio.to_thread(self._wrap, fn)

    async def delete(self, name):
        await asyncio.to_thread(self._wrap, lambda: self._client().remove_object(self.cfg["bucket"], self.prefix + name))


# ------------------------------------------------------------------ e-mail
class Email(Backend):
    """Sends the backup as attachment via the central SMTP server. A mailbox cannot be listed or cleaned up,
    so retention does not apply and restores happen via file upload."""

    @property
    def recipients(self) -> list[str]:
        return [a.strip() for a in str(self.cfg.get("recipients", "")).replace(";", ",").replace("\n", ",").split(",") if a.strip()]

    async def put(self, local, name):
        from .mail import MailError, _html, send_mail
        if not self.recipients:
            raise TargetError("Keine Empfänger angegeben")
        size = os.path.getsize(local)
        limit = float(self.cfg.get("max_mb") or 20) * 1024 * 1024
        if size > limit:
            raise TargetError(f"Sicherung ist {size / 1048576:.2f} MB groß – Limit für E-Mail-Versand {limit / 1048576:g} MB "
                              "(Limit erhöhen, falls der Mailserver größere Anhänge annimmt, oder ein anderes Ziel nutzen)")
        with open(local, "rb") as f:
            data = f.read()
        text = (f"Anbei die automatische Sicherung {name} ({size / 1048576:.2f} MB).\n\n"
                "Wiederherstellen: IT-Manager → Backups → Wiederherstellen → Datei hochladen (mit Backup-Passwort).")
        prefix = self.cfg.get("subject") or "Backup"
        try:
            await send_mail(self.recipients, f"{prefix}: {name}", text,
                            _html(f"Sicherung {name}", text, "info", [("Größe", f"{size / 1048576:.2f} MB"), ("Datei", name)], None),
                            route=f"Backup-Ziel: {self.t.name}", attachments=[(name, data)])
        except MailError as e:
            raise TargetError(f"E-Mail-Versand fehlgeschlagen: {e}") from e

    async def get(self, name, local):
        raise TargetError("Sicherungen per E-Mail liegen im Postfach – Datei dort speichern und unter Wiederherstellen hochladen")

    async def list(self):
        return []

    async def delete(self, name):
        return None

    async def test(self) -> str:
        from .mail import smtp_config
        if not smtp_config()[0].get("server"):
            raise TargetError("Kein zentraler SMTP-Server eingerichtet (Integrationen → E-Mail)")
        import tempfile
        with tempfile.NamedTemporaryFile("wb", delete=False, suffix=".txt") as f:
            f.write(b"IT-Manager: Test des Backup-Ziels per E-Mail")
        try:
            await self.put(f.name, "itm-backup-test.txt")
        finally:
            os.unlink(f.name)
        return f"Test-Mail mit Anhang an {', '.join(self.recipients)} gesendet"


BACKENDS = {"local": Local, "sftp": Sftp, "smb": Smb, "webdav": WebDav, "s3": S3, "email": Email}


def backend(t: BackupTarget) -> Backend:
    cls = BACKENDS.get(t.type)
    if not cls:
        raise TargetError(f"Unbekannter Zieltyp {t.type}")
    return cls(t)


def describe(t: BackupTarget) -> str:
    c = t.config or {}
    return {"local": c.get("path") or "/data/backups",
            "sftp": f"{c.get('username', '')}@{c.get('host', '')}:{c.get('path', '')}" if not t.host_id else f"Host #{t.host_id}:{c.get('path', '')}",
            "smb": f"\\\\{c.get('server', '')}\\{c.get('share', '')}\\{c.get('path', '')}",
            "webdav": c.get("url", ""), "s3": f"{c.get('endpoint', '')}/{c.get('bucket', '')}/{c.get('prefix', '')}",
            "email": f"✉ {c.get('recipients', '')} (max. {c.get('max_mb') or 20} MB)"}.get(t.type, "")

