"""Virtual browser: reach a device's web UI through the agent of a client in the device's network.

A session fixes a vantage client (an agent host) and a target origin (scheme/host/port of the device). Requests are
tunneled with probe.tcp_forward (a local 127.0.0.1 forwarder that relays TCP through the agent), fetched with httpx
(TLS not verified – device certs are self-signed), and the HTML/CSS is rewritten so every follow-up request of the
page comes back through this proxy. Cookies are kept in a per-session jar on the server, so device logins work and the
IT-Manager session cookie is never sent to the device."""
import asyncio
import logging
import re
import secrets
import time
from urllib.parse import urlparse

import httpx

from ..db import session as db_session
from ..models import Customer, Host
from . import probe

log = logging.getLogger("itm.webproxy")
TTL = 1800  # seconds a session may sit idle before it is closed
_sessions: dict[str, "Session"] = {}
# request headers that must not be forwarded to the device
_DROP_REQ = {"host", "content-length", "connection", "keep-alive", "proxy-authorization", "proxy-authenticate",
             "te", "trailer", "transfer-encoding", "upgrade", "accept-encoding", "cookie", "origin", "referer"}
_DROP_RESP = {"content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive",
              "content-security-policy", "content-security-policy-report-only", "x-frame-options",
              "strict-transport-security", "set-cookie", "public-key-pins", "cross-origin-opener-policy",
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
    sid = secrets.token_urlsafe(12)
    s = Session(sid, customer_id, host_id, scheme, host, port, user)
    _sessions[sid] = s
    s.entry = s.prefix + path
    return s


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
