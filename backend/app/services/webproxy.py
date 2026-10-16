"""Virtual browser: reach a device's web UI through the agent of a client in the device's network.

A session fixes a vantage client (an agent host) and a target origin (scheme/host/port of the device). Requests are
tunneled with probe.tcp_forward (a local 127.0.0.1 forwarder that relays TCP through the agent), fetched with httpx
(TLS not verified – device certs are self-signed), and the HTML/CSS is rewritten so every follow-up request of the
page comes back through this proxy. Cookies are kept in a per-session jar on the server, so device logins work and the
IT-Manager session cookie is never sent to the device."""
import asyncio
import logging
import os
import re
import secrets
import socket
import ssl as ssllib
import time
from urllib.parse import urlparse

import httpx

from ..db import session as db_session
from ..models import Customer, Host
from . import probe

log = logging.getLogger("itm.webproxy")
TTL = 1800  # seconds a session may sit idle before it is closed
_sessions: dict[str, "Session"] = {}
# optional wildcard base domain: each session is served at https://<sid>.<DOMAIN>/, so the device runs at the
# root "/" of its own origin – SPA routers work, no URL rewriting is needed, and WebSockets can be tunneled.
DOMAIN = os.environ.get("ITM_WEBPROXY_DOMAIN", "").strip().lower().rstrip(".")
# request headers that must not be forwarded to the device
_DROP_REQ = {"host", "content-length", "connection", "keep-alive", "proxy-authorization", "proxy-authenticate",
             "te", "trailer", "transfer-encoding", "upgrade", "accept-encoding", "cookie", "origin", "referer"}
_DROP_RESP = {"content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive",
              "content-security-policy", "content-security-policy-report-only", "x-frame-options",
              "strict-transport-security", "set-cookie", "public-key-pins", "cross-origin-opener-policy",
              "cross-origin-embedder-policy", "cross-origin-resource-policy"}
# subdomain mode: the device owns its origin, so cookies are kept (and re-scoped to the subdomain); only the
# headers that would break embedding or confuse our transport are dropped
_DROP_REQ_SD = {"host", "content-length", "connection", "keep-alive", "proxy-authorization", "proxy-authenticate",
                "te", "trailer", "transfer-encoding", "upgrade", "accept-encoding"}
_DROP_RESP_SD = {"content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive",
                 "content-security-policy", "content-security-policy-report-only", "x-frame-options",
                 "strict-transport-security", "public-key-pins", "cross-origin-opener-policy",
                 "cross-origin-embedder-policy", "cross-origin-resource-policy"}


class ProxyError(Exception):
    pass


class Session:
    def __init__(self, sid, customer_id, host_id, scheme, host, port, user):
        self.sid, self.customer_id, self.host_id = sid, customer_id, host_id
        self.scheme, self.host, self.port = scheme, host, port
        self.user = user
        self.created = self.last = time.time()
        self.client = httpx.AsyncClient(verify=False, follow_redirects=False, timeout=30.0)

    @property
    def origin(self) -> str:
        default = 443 if self.scheme == "https" else 80
        return f"{self.scheme}://{self.host}" + ("" if self.port == default else f":{self.port}")

    @property
    def prefix(self) -> str:
        return f"/api/webproxy/go/{self.sid}/"

    @property
    def sub_origin(self) -> str:
        """The browser-visible origin of this session when subdomain mode is active."""
        return f"https://{self.sid}.{DOMAIN}" if DOMAIN else ""

    async def aclose(self):
        try:
            await self.client.aclose()
        except Exception:  # noqa: BLE001
            pass


def _parse(url: str):
    url = (url or "").strip()
    if not re.match(r"^[a-zA-Z]+://", url):
        url = "https://" + url
    u = urlparse(url)
    if not u.hostname:
        raise ProxyError("Ungültige Adresse")
    scheme = u.scheme if u.scheme in ("http", "https") else "https"
    port = u.port or (443 if scheme == "https" else 80)
    path = u.path or "/"
    if u.query:
        path += "?" + u.query
    return scheme, u.hostname, port, path.lstrip("/")


def default_client(customer_id: int) -> int | None:
    with db_session() as db:
        c = db.get(Customer, customer_id)
        if c and c.proxy_client_id:
            h = db.get(Host, c.proxy_client_id)
            if h and h.customer_id == customer_id:
                return h.id
    return None


def clients_for(customer_id: int) -> list[dict]:
    """Agent hosts of this customer that can serve as a vantage point, with their online state."""
    out = []
    with db_session() as db:
        c = db.get(Customer, customer_id)
        default = c.proxy_client_id if c else None
        for h in db.query(Host).filter(Host.customer_id == customer_id, Host.transport == "agent").all():
            if h.approved is False or h.monitor_only:
                continue
            out.append({"id": h.id, "name": h.name, "online": probe_connected(h.id), "default": h.id == default})
    out.sort(key=lambda x: (not x["online"], x["name"].lower()))
    return out


def probe_connected(host_id: int) -> bool:
    from . import agentlink
    return agentlink.is_connected(host_id)


def create(customer_id: int, host_id: int, url: str, user: str | None) -> "Session":
    scheme, host, port, path = _parse(url)
    sid = secrets.token_hex(10)  # hex only – a valid DNS label for subdomain mode
    s = Session(sid, customer_id, host_id, scheme, host, port, user)
    _sessions[sid] = s
    s.ipath = path  # initial device path (no leading slash), incl. query
    s.entry = entry_url(s)
    return s


def entry_url(s: "Session") -> str:
    """Browser URL the iframe loads: a per-session subdomain when configured (device at root '/'), else the
    in-app path proxy as a fallback so it still works before wildcard DNS is set up."""
    if DOMAIN:
        return f"{s.sub_origin}/{s.ipath}"
    return s.prefix + s.ipath


def host_sid(host_header: str | None) -> str | None:
    """Extract the session id from a request's Host header, if it is a webproxy subdomain (<sid>.<DOMAIN>)."""
    if not DOMAIN or not host_header:
        return None
    h = host_header.split(":", 1)[0].strip().lower()
    suffix = "." + DOMAIN
    if h.endswith(suffix):
        label = h[: -len(suffix)]
        if label and "." not in label:
            return label
    return None


def get(sid: str) -> "Session | None":
    s = _sessions.get(sid)
    if not s:
        return None
    if time.time() - s.last > TTL:
        asyncio.ensure_future(close(sid))
        return None
    return s


async def switch(sid: str, host_id: int) -> None:
    s = _sessions.get(sid)
    if s:
        s.host_id = host_id
        s.last = time.time()


def _friendly(err: str | None, host: str) -> str:
    e = (err or "").lower()
    if any(x in e for x in ("name or service", "no address", "not known", "getaddrinfo", "resolve")):
        return (f"Der gewählte Client kann den Namen „{host}“ nicht auflösen (DNS). "
                f"Wähle einen Client im selben Netz/DNS – oder gib die IP-Adresse statt des Namens ein.")
    if "refused" in e:
        return f"Verbindung zu „{host}“ wurde abgelehnt (Dienst/Port nicht erreichbar vom gewählten Client)."
    if "timed out" in e or "timeout" in e:
        return f"Zeitüberschreitung beim Verbinden zu „{host}“ vom gewählten Client."
    return err or f"„{host}“ ist vom gewählten Client nicht erreichbar."


async def open_reachable(customer_id: int, preferred: int | None, url: str, user: str | None):
    """Create a session on a client that can actually reach the target. Tries the preferred/default client first,
    then falls back to the customer's other online clients (so a vantage point that can't resolve the name does not
    make the whole thing fail). Raises ProxyError with a clear reason if none can reach it."""
    scheme, host, port, _ = _parse(url)  # validate early
    candidates: list[int] = []
    if preferred:
        candidates.append(preferred)
    for c in clients_for(customer_id):
        if c["online"] and c["id"] not in candidates:
            candidates.append(c["id"])
    if not candidates:
        raise ProxyError("Kein online Client für diesen Kunden verfügbar.")
    last_err = None
    for hid in candidates:
        if not probe_connected(hid):
            continue
        try:
            ok, err = await probe.tcp_check(hid, host, port)
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            continue
        if ok:
            return create(customer_id, hid, url, user), (hid != (preferred or candidates[0]))
        last_err = err
    raise ProxyError(_friendly(last_err, host))


async def close(sid: str) -> None:
    s = _sessions.pop(sid, None)
    if s:
        await s.aclose()


async def sweep() -> None:
    now = time.time()
    for sid in [k for k, v in _sessions.items() if now - v.last > TTL]:
        await close(sid)


# ------------------------------------------------------------------ the proxy itself
def _rewrite_url(raw: str, s: Session) -> str:
    u = (raw or "").strip()
    if not u or u.startswith(("data:", "blob:", "javascript:", "mailto:", "tel:", "#", s.prefix)):
        return raw
    low = u.lower()
    if low.startswith(s.origin.lower()):
        return s.prefix + u[len(s.origin):].lstrip("/")
    for alt in (f"{s.scheme}://{s.host}", f"http://{s.host}", f"https://{s.host}"):
        if low.startswith(alt.lower() + "/") or low == alt.lower():
            rest = u[len(alt):]
            return s.prefix + rest.lstrip("/")
    if u.startswith("//"):  # protocol-relative to another host – leave untouched
        return raw
    if u.startswith("/"):
        return s.prefix + u.lstrip("/")
    return raw  # relative – resolves correctly against the proxied path


_ATTR_RE = re.compile(r"""(\s(?:href|src|action|formaction|poster|data-src|data-href)\s*=\s*)(["'])(.*?)\2""",
                      re.IGNORECASE | re.DOTALL)
_URLFUNC_RE = re.compile(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", re.IGNORECASE | re.DOTALL)
_SRCSET_RE = re.compile(r"""(\ssrcset\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL)


def _rewrite_css(text: str, s: Session) -> str:
    return _URLFUNC_RE.sub(lambda m: f"url({m.group(1)}{_rewrite_url(m.group(2), s)}{m.group(1)})", text)


def _rewrite_srcset(value: str, s: Session) -> str:
    parts = []
    for item in value.split(","):
        seg = item.strip().split(None, 1)
        if not seg:
            continue
        seg[0] = _rewrite_url(seg[0], s)
        parts.append(" ".join(seg))
    return ", ".join(parts)


_SHIM = """<script>(function(){var P=%(prefix)s,O=%(origin)s;function fix(u){try{if(typeof u!=='string'||!u)return u;\
if(u.indexOf(P)===0)return u;if(u.toLowerCase().indexOf(O.toLowerCase())===0)return P+u.slice(O.length).replace(/^\\//,'');\
if(u.indexOf('//')===0)return u;if(u[0]==='/')return P+u.slice(1);return u;}catch(e){return u;}}\
var f=window.fetch;if(f)window.fetch=function(i,o){if(typeof i==='string')i=fix(i);else if(i&&i.url)try{i=new Request(fix(i.url),i);}catch(e){}return f.call(this,i,o);};\
var xo=XMLHttpRequest.prototype.open;XMLHttpRequest.prototype.open=function(m,u){try{arguments[1]=fix(u);}catch(e){}return xo.apply(this,arguments);};\
var sa=Element.prototype.setAttribute;Element.prototype.setAttribute=function(n,v){if(/^(src|href|action)$/i.test(n)){try{v=fix(v);}catch(e){}}return sa.call(this,n,v);};\
})();</script>"""


def _rewrite_html(text: str, s: Session) -> str:
    text = _ATTR_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{_rewrite_url(m.group(3), s)}{m.group(2)}", text)
    text = _SRCSET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{_rewrite_srcset(m.group(3), s)}{m.group(2)}", text)
    text = _URLFUNC_RE.sub(lambda m: f"url({m.group(1)}{_rewrite_url(m.group(2), s)}{m.group(1)})", text)
    import json
    shim = _SHIM % {"prefix": json.dumps(s.prefix), "origin": json.dumps(s.origin)}
    if re.search(r"<head[^>]*>", text, re.IGNORECASE):
        text = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + shim, text, count=1, flags=re.IGNORECASE)
    else:
        text = shim + text
    return text


async def fetch(s: "Session", path: str, method: str, headers: dict, query: str, body: bytes):
    """Perform one proxied request; returns (status, headers_list, content_bytes)."""
    s.last = time.time()
    try:
        local = await probe.tcp_forward(s.host_id, s.host, s.port)
    except Exception as e:  # noqa: BLE001
        raise ProxyError(str(e)) from e
    target = f"{s.scheme}://127.0.0.1:{local}/{path}"
    if query:
        target += "?" + query
    fwd = {k: v for k, v in headers.items() if k.lower() not in _DROP_REQ}
    fwd["host"] = s.host if s.port in (80, 443) else f"{s.host}:{s.port}"
    try:
        # connection goes to the local forwarder (127.0.0.1); send the device's real name as TLS SNI, otherwise
        # name-based TLS servers answer "unrecognized_name" for DNS-named devices
        req = s.client.build_request(method, target, headers=fwd, content=body or None)
        req.extensions["sni_hostname"] = s.host
        r = await s.client.send(req)
    except Exception as e:  # noqa: BLE001
        detail = str(e).strip() or type(e).__name__
        log.info("webproxy %s %s://%s:%s/%s -> %s", method, s.scheme, s.host, s.port, path, repr(e))
        raise ProxyError(f"Zielgerät nicht erreichbar: {detail}") from e
    ctype = r.headers.get("content-type", "")
    content = r.content
    if "text/html" in ctype or "application/xhtml" in ctype:
        content = _rewrite_html(content.decode(r.encoding or "utf-8", "replace"), s).encode("utf-8")
    elif "text/css" in ctype:
        content = _rewrite_css(content.decode(r.encoding or "utf-8", "replace"), s).encode("utf-8")
    out_headers = [(k, v) for k, v in r.headers.items() if k.lower() not in _DROP_RESP]
    loc = r.headers.get("location")
    if loc:
        out_headers = [(k, v) for k, v in out_headers if k.lower() != "location"]
        out_headers.append(("location", _rewrite_url(loc, s)))
    return r.status_code, out_headers, content


# ------------------------------------------------------------ subdomain mode (device served at its own origin root)
def _rewrite_location_sd(loc: str, s: "Session") -> str:
    """Keep redirects inside the session's subdomain: the device's own absolute origin -> the subdomain origin."""
    low = loc.strip().lower()
    for alt in (s.origin, f"{s.scheme}://{s.host}", f"http://{s.host}", f"https://{s.host}"):
        if low == alt.lower() or low.startswith(alt.lower() + "/"):
            return s.sub_origin + loc[len(alt):]
    return loc  # relative, or an external host – leave as is


_COOKIE_DOMAIN_RE = re.compile(r";\s*domain=[^;]*", re.IGNORECASE)


def _rewrite_setcookie_sd(value: str) -> str:
    """Drop any Domain= attribute so the device cookie becomes host-only for the session subdomain."""
    return _COOKIE_DOMAIN_RE.sub("", value)


def _fix_origin_sd(value: str, s: "Session") -> str:
    """Browser sends the subdomain as Origin/Referer; present the device's own origin so CSRF/same-origin checks pass."""
    if value and value.lower().startswith(s.sub_origin.lower()):
        return s.origin + value[len(s.sub_origin):]
    return value


def _tunnel_sock(s: "Session", local: int):
    sock = socket.create_connection(("127.0.0.1", local), timeout=20)
    sock.settimeout(None)
    return sock


async def _asgi_http(scope, receive, send, s: "Session"):
    s.last = time.time()
    body = b""
    while True:
        msg = await receive()
        if msg["type"] == "http.request":
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        elif msg["type"] == "http.disconnect":
            return
    raw = scope.get("raw_path") or scope["path"].encode()
    path = raw.decode("latin1")
    qs = scope["query_string"].decode("latin1")
    in_headers = {}
    for k, v in scope["headers"]:
        in_headers[k.decode("latin1").lower()] = v.decode("latin1")
    try:
        local = await probe.tcp_forward(s.host_id, s.host, s.port)
    except Exception as e:  # noqa: BLE001
        await _send_simple(send, 502, f"Verbindung nicht möglich: {e}")
        return
    target = f"{s.scheme}://127.0.0.1:{local}{path}" + (f"?{qs}" if qs else "")
    fwd = {k: v for k, v in in_headers.items() if k not in _DROP_REQ_SD}
    fwd["host"] = s.host if s.port in (80, 443) else f"{s.host}:{s.port}"
    if "origin" in fwd:
        fwd["origin"] = _fix_origin_sd(fwd["origin"], s)
    if "referer" in fwd:
        fwd["referer"] = _fix_origin_sd(fwd["referer"], s)
    try:
        req = s.client.build_request(scope["method"], target, headers=fwd, content=body or None)
        req.extensions["sni_hostname"] = s.host
        r = await s.client.send(req)
    except Exception as e:  # noqa: BLE001
        log.info("webproxy[sd] %s %s -> %s", scope["method"], target, repr(e))
        await _send_simple(send, 502, f"Zielgerät nicht erreichbar: {str(e).strip() or type(e).__name__}")
        return
    out = []
    for k, v in r.headers.multi_items():
        lk = k.lower()
        if lk in _DROP_RESP_SD:
            continue
        if lk == "location":
            v = _rewrite_location_sd(v, s)
        elif lk == "set-cookie":
            v = _rewrite_setcookie_sd(v)
        out.append((k.encode("latin1"), v.encode("latin1")))
    data = r.content
    out.append((b"content-length", str(len(data)).encode()))
    await send({"type": "http.response.start", "status": r.status_code, "headers": out})
    await send({"type": "http.response.body", "body": data})


async def _send_simple(send, status: int, text: str):
    body = f"<h3>Verbindungsfehler</h3><p>{text}</p>".encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/html; charset=utf-8"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


async def _asgi_ws(scope, receive, send, s: "Session"):
    import websockets  # local import – only needed for the virtual browser
    s.last = time.time()
    first = await receive()
    if first["type"] != "websocket.connect":
        return
    raw = scope.get("raw_path") or scope["path"].encode()
    path = raw.decode("latin1")
    qs = scope["query_string"].decode("latin1")
    in_headers = {}
    for k, v in scope["headers"]:
        in_headers[k.decode("latin1").lower()] = v.decode("latin1")
    subprotos = [p.strip() for p in in_headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    extra = {}
    if in_headers.get("cookie"):
        extra["Cookie"] = in_headers["cookie"]
    https = s.scheme == "https"
    uri = f"{'wss' if https else 'ws'}://{s.host}:{s.port}{path}" + (f"?{qs}" if qs else "")
    try:
        local = await probe.tcp_forward(s.host_id, s.host, s.port)
        sock = await asyncio.get_running_loop().run_in_executor(None, _tunnel_sock, s, local)
    except Exception as e:  # noqa: BLE001
        log.info("webproxy[ws] tunnel %s -> %s", uri, repr(e))
        await send({"type": "websocket.close", "code": 1011})
        return
    kw = {"additional_headers": extra, "origin": s.origin, "subprotocols": subprotos or None,
          "open_timeout": 20, "max_size": None, "ping_interval": None, "sock": sock}
    if https:
        ctx = ssllib.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssllib.CERT_NONE
        kw["ssl"] = ctx
        kw["server_hostname"] = s.host
    try:
        client = await websockets.connect(uri, **kw)
    except Exception as e:  # noqa: BLE001
        log.info("webproxy[ws] connect %s -> %s", uri, repr(e))
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass
        await send({"type": "websocket.close", "code": 1011})
        return
    await send({"type": "websocket.accept",
                **({"subprotocol": client.subprotocol} if client.subprotocol else {})})

    async def browser_to_device():
        try:
            while True:
                m = await receive()
                t = m["type"]
                if t == "websocket.receive":
                    if m.get("bytes") is not None:
                        await client.send(m["bytes"])
                    elif m.get("text") is not None:
                        await client.send(m["text"])
                elif t == "websocket.disconnect":
                    break
        except Exception:  # noqa: BLE001
            pass
        finally:
            await client.close()

    async def device_to_browser():
        try:
            async for msg in client:
                if isinstance(msg, (bytes, bytearray)):
                    await send({"type": "websocket.send", "bytes": bytes(msg)})
                else:
                    await send({"type": "websocket.send", "text": msg})
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                await send({"type": "websocket.close"})
            except Exception:  # noqa: BLE001
                pass

    b2d = asyncio.create_task(browser_to_device())
    try:
        await device_to_browser()
    finally:
        b2d.cancel()
        try:
            await client.close()
        except Exception:  # noqa: BLE001
            pass


async def asgi(scope, receive, send, sid: str):
    """ASGI entrypoint for a webproxy subdomain request (dispatched by the outer app on the Host header)."""
    s = get(sid)
    if not s:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 1008})
        else:
            await _send_simple(send, 404, "Sitzung abgelaufen – bitte den virtuellen Browser neu öffnen.")
        return
    if scope["type"] == "websocket":
        await _asgi_ws(scope, receive, send, s)
    else:
        await _asgi_http(scope, receive, send, s)
