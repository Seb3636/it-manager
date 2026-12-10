"""Customers (tenants): who owns an object, which customers a user may see, and the customer selected in the UI.

- Objects with a customer: hosts, network devices, certificates, enroll tokens (alerts/reports via their host/device).
- Users with an empty customer list see everything; otherwise only their customers (never admin, no global areas).
- The UI sends the selected customer in the X-Customer header; lists are narrowed to it.
"""
import re

from fastapi import HTTPException
from sqlalchemy import select
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse

from ..db import session
from ..models import AlertEvent, BackupJob, Certificate, Customer, Host, NetworkDevice, User, UserReport

HEADER = "x-customer"
_restricted: set[int] = set()  # ids of users limited to certain customers (cache – avoids lookups when there are none)
_page_users: dict[int, list[str]] = {}  # user id -> allowed areas, for users confined to single app areas

# areas a user can be confined to: key -> (label, API prefix regex, frontend path)
PAGE_AREAS = {
    "webscan": {"label": "Web-Sicherheit", "rx": re.compile(r"^/api/webscan(/|$)"), "path": "/webscan"},
    "breachwatch": {"label": "Datenleck-Überwachung", "rx": re.compile(r"^/api/breachwatch(/|$)"), "path": "/breachwatch"},
}
# endpoints a confined user may always reach (login, own profile, theming, live updates, customer names)
_PAGE_ALWAYS = re.compile(r"^/api/(auth(/|$)|health$|branding$|ws$|customers$|catalog(/|$)|push(/|$)|notifications(/|$))")


def refresh():
    """Reload the caches of restricted / page-confined users (after user changes and at startup)."""
    global _restricted, _page_users
    with session() as db:
        users = list(db.scalars(select(User)))
    _restricted = {u.id for u in users if u.customers}
    _page_users = {u.id: list(u.pages) for u in users if u.pages}


def allowed(user) -> set[int] | None:
    """Customer ids the user may see; None = all."""
    ids = {int(i) for i in (getattr(user, "customers", None) or [])}
    return ids or None


def selection(conn: HTTPConnection, user) -> set[int] | None:
    """Customers a list should show: the UI's selection, narrowed to what the user may see; None = no filter."""
    allow = allowed(user)
    raw = (conn.headers.get(HEADER) or "").strip()
    if raw.isdigit():
        sel = {int(raw)}
        return sel if allow is None else sel & allow
    return allow


def visible(customer_id: int | None, scope: set[int] | None) -> bool:
    return scope is None or customer_id in scope


def where(q, model, scope: set[int] | None):
    """Narrow a select() on a model with customer_id to the scope."""
    return q if scope is None else q.where(model.customer_id.in_(scope or {-1}))


def own_id() -> int | None:
    with session() as db:
        c = db.scalar(select(Customer).where(Customer.own).order_by(Customer.id)) or db.scalar(select(Customer).order_by(Customer.id))
        return c.id if c else None


def default_for(conn: HTTPConnection, user) -> int | None:
    """Customer for a new object without explicit choice: the selected one, else the user's first, else the own company."""
    sel = selection(conn, user)
    if sel and len(sel) == 1:
        return next(iter(sel))
    allow = allowed(user)
    return min(allow) if allow else own_id()


def assign(conn: HTTPConnection, user, wanted: int | None) -> int | None:
    """Validate the customer chosen for a new/changed object (exists and is allowed for the user)."""
    if wanted is None:
        return default_for(conn, user)
    with session() as db:
        if not db.get(Customer, wanted):
            raise HTTPException(400, "Unbekannter Kunde")
    allow = allowed(user)
    if allow is not None and wanted not in allow:
        raise HTTPException(403, "Kein Zugriff auf diesen Kunden")
    return wanted


def names() -> dict[int, dict]:
    with session() as db:
        return {c.id: {"id": c.id, "name": c.name, "short": c.short, "color": c.color} for c in db.scalars(select(Customer))}


# --- ownership lookups -------------------------------------------------------------------------------------------

def of_host(hid) -> int | None:
    with session() as db:
        h = db.get(Host, int(hid))
        return h.customer_id if h else None


def of_device(did) -> int | None:
    with session() as db:
        d = db.get(NetworkDevice, int(did))
        return d.customer_id if d else None


def of_cert(cid) -> int | None:
    with session() as db:
        c = db.get(Certificate, int(cid))
        return c.customer_id if c else None


def of_key(key: str) -> int | None:
    """Customer of an alert event from its key (host3:…, sw2:…, cert1:…, bkjob4:…, web5:…)."""
    m = re.match(r"(host|sw|cert|bkjob|web|brw|cust)(\d+)", key or "")
    if not m:
        return None
    kind, oid = m.group(1), int(m.group(2))
    if kind == "cust":              # host-less ticket scoped directly to a customer
        return oid
    if kind == "host":
        return of_host(oid)
    if kind == "sw":
        return of_device(oid)
    if kind == "cert":
        return of_cert(oid)
    if kind == "web":
        from ..models import WebScanTarget
        with session() as db:
            t = db.get(WebScanTarget, oid)
            return t.customer_id if t else None
    if kind == "brw":
        from ..models import BreachWatch
        with session() as db:
            t = db.get(BreachWatch, oid)
            return t.customer_id if t else None
    with session() as db:
        j = db.get(BackupJob, oid)
        return of_host(j.host_id) if j and j.host_id else None


def of_event(eid) -> int | None:
    with session() as db:
        e = db.get(AlertEvent, int(eid))
        return of_key(e.key) if e else None


def of_report(rid) -> int | None:
    with session() as db:
        r = db.get(UserReport, int(rid))
        return of_host(r.host_id) if r else None


# --- request guard for restricted users ----------------------------------------------------------------------------

# global areas (configuration, automation over all hosts, credentials …) – closed for users limited to customers
DENY = re.compile(r"^/api/(scripts|commands|jobs|runs|discovery|docker|enroll-tokens|mail|credentials|network/credentials|"
                  r"channels|checks($|/(?!problems))|backup|dns|targets|deployments|tokens|users|settings|audit|"
                  r"network/(proxmox-targets|sophos-targets|unifi-sites|unifi-import|test)|help-settings|"
                  r"catalog/(kinds|tags)|customers/|push/test|widget|certificates/\d+/(download|issue|deploy|deployments))")
OBJECTS = [  # path → owner lookup; anything not visible is answered with 404
    (re.compile(r"^/api/hosts/(\d+)"), of_host),
    (re.compile(r"^/api/network/devices/(\d+)"), of_device),
    (re.compile(r"^/api/certificates/(\d+)"), of_cert),
    (re.compile(r"^/api/events/(\d+)"), of_event),
    (re.compile(r"^/api/reports/(\d+)"), of_report),
]
READ_ONLY = re.compile(r"^/api/(certificates|rules)")  # visible (alert page, own certificates), not changeable


def _user(conn: HTTPConnection) -> User | None:
    from ..security import COOKIE, _user_from_token
    with session() as db:
        u = _user_from_token(db, conn.cookies.get(COOKIE))
        if u:
            db.expunge(u)
        return u


def check(conn: HTTPConnection, path: str, method: str = "GET") -> str | None:
    """Error text if the restricted user behind this request must not access the path, else None."""
    if not _restricted and not _page_users:
        return None
    u = _user(conn)
    if not u:
        return None
    # users confined to single areas (e.g. a web-security-only account): allow only those areas + essentials
    areas = _page_users.get(u.id)
    if areas:
        allowed_here = _PAGE_ALWAYS.match(path) or any(
            PAGE_AREAS[a]["rx"].match(path) for a in areas if a in PAGE_AREAS)
        if not allowed_here:
            return "Kein Zugriff (auf diesen Bereich beschränkt)"
    if u.id not in _restricted:
        return None
    scope = allowed(u)
    if DENY.match(path) or (READ_ONLY.match(path) and method != "GET"):
        return "Kein Zugriff (eingeschränkt auf Kunden)"
    for rx, owner in OBJECTS:
        m = rx.match(path)
        if m and not visible(owner(m.group(1)), scope):
            return "Nicht gefunden"
    return None


async def middleware(request, call_next):
    if request.url.path.startswith("/api/") and (_restricted or _page_users):
        from starlette.concurrency import run_in_threadpool
        err = await run_in_threadpool(check, request, request.url.path, request.method)
        if err:
            return JSONResponse({"detail": err}, status_code=404 if err == "Nicht gefunden" else 403)
    return await call_next(request)


def ws_allowed(conn: HTTPConnection, hid: int) -> bool:
    """For WebSocket endpoints of a host (terminal, desktop) – the HTTP middleware does not see them."""
    return check(conn, f"/api/hosts/{hid}") is None


# --- live events ----------------------------------------------------------------------------------------------------

def of_live_event(event: str, data) -> int | None | bool:
    """Customer of a hub event; True = not customer-specific (everyone may see it), None = unknown/hidden."""
    if not isinstance(data, dict):
        return None
    if "customer_id" in data:
        return data["customer_id"]
    if event in ("host",) and data.get("id"):
        return of_host(data["id"])
    if event == "netdev" and data.get("id"):
        return of_device(data["id"])
    if event in ("check", "report", "jobrun_output", "jobrun_host", "notice") and data.get("host_id"):
        return of_host(data["host_id"])
    if event == "cert" and data.get("id"):
        return of_cert(data["id"])
    if event == "alert" and data.get("id"):
        return of_event(data["id"])
    return None
