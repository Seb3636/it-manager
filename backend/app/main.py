import asyncio
import time
import re
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from . import scheduler
from .config import ADMIN_PASSWORD, ADMIN_USER, LEGO_DIR, STATIC_DIR
from .db import Base, engine, migrate, session
from .models import AlertRule, User
import html

from .routers import (agent, alerts, auth, backups, backuplog, branding, breachwatch, catalog, certs, checks, customers, discovery, docker, documents, enroll, hosts, network, notices, notifications, ports,
                      push, rss, scripts, syslog, system, update, users, vbrowser, webproxy, webscan, webtickets, widget)
from .security import hash_password
from .services import webproxy as _webproxy
from .ws import hub
from . import selfcheck

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logging.getLogger("asyncssh").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("smbprotocol").setLevel(logging.WARNING)
log = logging.getLogger("itm")

DEFAULT_RULES = [
    ("Host offline", "offline", 0), ("Festplatte > 90%", "disk", 90), ("Zertifikat läuft in < 14 Tagen ab", "cert_expiry", 14),
    ("Zertifikatsfehler", "cert_error", 0), ("Job fehlgeschlagen", "job_failed", 0),
    ("Fehlgeschlagene Dienste", "service", 0), ("Container gestoppt", "container", 0),
]


NEW_RULES = [("Netzwerkgerät nicht erreichbar", "switch_offline", 0), ("Überwachter Port down", "port_down", 0),
             ("Paketverlust > 20 %", "packet_loss", 20), ("Firewall-Dienst ausgefallen", "fw_service", 0),
             ("Firewall-Lizenz läuft in < 30 Tagen ab", "fw_license", 30), ("VPN-Tunnel down", "fw_vpn", 0),
             ("Firewall-Auslastung > 90 %", "fw_resource", 90), ("Firewall-HA gestört", "fw_ha", 0),
             ("Firewall-Firmware-Update verfügbar", "fw_update", 0),
             ("Firewall-Zertifikat läuft in < 21 Tagen ab", "fw_cert", 21), ("Firewall ohne geplantes Konfigurations-Backup", "fw_backup", 0),
             ("USV im Batteriebetrieb", "ups_power", 0), ("USV-Batterie niedrig / Austausch / Selbsttest", "ups_battery", 0),
             ("USV-Last > 80 %", "ups_load", 80), ("USV-Restlaufzeit < 10 min", "ups_runtime", 10),
             ("Hyper-V-Replikation gestört", "hv_replication", 0), ("Hyper-V-Prüfpunkt älter als 7 Tage", "hv_checkpoint", 7),
             ("Veeam-Backup fehlgeschlagen", "veeam_failed", 0), ("Veeam-Backup überfällig (Zeitplan verpasst)", "veeam_overdue", 6),
             ("Problem vom Benutzer gemeldet", "user_report", 0),
             ("Proxmox-Node offline / Quorum verloren", "px_node", 0), ("Überwachte VM/Container gestoppt", "px_guest", 0),
             ("Proxmox-Storage > 90 %", "px_storage", 90), ("Proxmox-Backup fehlgeschlagen", "px_backup", 0),
             ("Proxmox-Festplatte meldet Fehler", "px_disk", 0), ("Proxmox-Updates verfügbar", "px_updates", 1),
             ("UniFi-Gerät offline", "ui_device", 0), ("UniFi-Firmware-Update verfügbar", "ui_firmware", 0),
             ("FRITZ!Box: Internet getrennt", "fb_wan", 0), ("FRITZ!OS-Update verfügbar", "fb_update", 0),
             ("Backup fehlgeschlagen", "backup_failed", 0), ("Eigener Check nicht OK", "check", 0),
             ("Update verfügbar", "update_available", 0), ("RSS-Schlüsselbegriff gefunden", "rss_keyword", 0)]


def unify_notifications():
    """Once: delivery moved from alert rules (channel_ids) to notification rules. Existing assignments are carried
    over; e-mail channels become recipients; disabled channels are dropped (they never delivered anything)."""
    from .models import MailRoute, NotifyChannel, Setting
    with session() as db:
        if db.get(Setting, "notify_unified"):
            return
        channels = {c.id: c for c in db.scalars(select(NotifyChannel))}
        groups: dict[tuple, list[str]] = {}
        for rule in db.scalars(select(AlertRule)):
            for cid in rule.channel_ids or []:
                ch = channels.get(cid)
                if ch and ch.enabled:
                    groups.setdefault((cid,), []).append(rule.kind)
            rule.channel_ids = []
        for (cid,), kinds in groups.items():
            ch = channels[cid]
            if ch.type == "smtp":
                to = [a.strip() for a in str((ch.config or {}).get("to", "")).replace(";", ",").split(",") if a.strip()]
                db.add(MailRoute(name=f"{ch.name} (aus Kanal übernommen)", recipients=to, kinds=sorted(set(kinds)),
                                 min_severity="info"))
            else:
                db.add(MailRoute(name=f"{ch.name} (aus Kanal übernommen)", recipients=[], channel_ids=[cid],
                                 kinds=sorted(set(kinds)), min_severity="info"))
        for ch in channels.values():
            if ch.type == "smtp":
                db.delete(ch)
        db.add(Setting(key="notify_unified", value=True))
        db.commit()
        log.info("Benachrichtigungen zusammengeführt: %d Regel(n) übernommen", len(groups))


def init_db():
    Base.metadata.create_all(engine)
    migrate()
    unify_notifications()
    LEGO_DIR.mkdir(parents=True, exist_ok=True)
    with session() as db:
        if not db.scalar(select(func.count()).select_from(User)):
            pw = ADMIN_PASSWORD or secrets.token_urlsafe(14)
            db.add(User(username=ADMIN_USER, password_hash=hash_password(pw), role="admin"))
            if not ADMIN_PASSWORD:
                log.warning("=" * 60)
                log.warning("Initialer Admin: %s / %s  (bitte nach Login ändern)", ADMIN_USER, pw)
                log.warning("=" * 60)
        if not db.scalar(select(func.count()).select_from(AlertRule)):
            for name, kind, th in DEFAULT_RULES:
                db.add(AlertRule(name=name, kind=kind, threshold=th))
        # rules added in later versions
        existing = set(db.scalars(select(AlertRule.kind)))
        for name, kind, th in NEW_RULES:
            if kind not in existing:
                db.add(AlertRule(name=name, kind=kind, threshold=th))
        # default rule was renamed when ping devices were added
        for r in db.scalars(select(AlertRule).where(AlertRule.name == "Switch nicht erreichbar")):
            r.name = "Netzwerkgerät nicht erreichbar"
        db.commit()


BOOT_ID = f"{time.time():.0f}"  # changes on every restart – lets the browser tell a restart from a network blip


async def _loop_watchdog():
    """Logs when the event loop was blocked (> 1 s) – blocked loop = stalled pages and dropped live connections."""
    while True:
        t = time.monotonic()
        await asyncio.sleep(0.5)
        lag = time.monotonic() - t - 0.5
        if lag > 1:
            log.warning("Event-Loop war %.1f s blockiert", lag)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    customers.migrate_from_tags()
    from .services import tenancy
    tenancy.refresh()
    hub.loop = asyncio.get_running_loop()
    watchdog = asyncio.create_task(_loop_watchdog())
    scheduler.start()
    from .services.runner import resume_orphans
    await resume_orphans()
    from .services.backup import mark_interrupted
    mark_interrupted()
    selfcheck.report_previous()
    selfcheck.start()
    from .services import syslog as syslog_svc
    await syslog_svc.start()
    from .services import rss as rss_svc
    await rss_svc.start()
    yield
    watchdog.cancel()
    scheduler.scheduler.shutdown(wait=False)


app = FastAPI(title="IT-Manager", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
for r in (auth, users, hosts, agent, certs, scripts, alerts, system, branding, notifications, notices, widget, network, backups,
          checks, push, discovery, ports, catalog, enroll, customers, documents, webproxy, vbrowser, backuplog, webscan, breachwatch, webtickets, update, docker, syslog, rss):
    app.include_router(r.router)


@app.middleware("http")
async def customer_guard(request: Request, call_next):
    """Users limited to customers: no global areas, only their customers' objects."""
    from .services import tenancy
    return await tenancy.middleware(request, call_next)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unbehandelter Fehler bei %s", request.url.path)
    return JSONResponse({"detail": f"Interner Fehler: {exc}"}, status_code=500)


@app.get("/api/health")
async def health():  # async on purpose: answers only while the event loop is alive (used by the watchdog)
    return {"ok": True, "boot": BOOT_ID}


if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        """Lets browsers install the UI as an app (required for push on iOS)."""
        b = branding.public_branding()
        icon = b["urls"].get("favicon") or b["urls"].get("logo")
        icons = [{"src": "/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"}]
        if icon:
            icons.append({"src": icon, "sizes": "any"})
        return JSONResponse({"name": b["name"], "short_name": b["name"][:12], "start_url": "/", "scope": "/",
                             "display": "standalone", "theme_color": b["accent"], "background_color": "#0d1117",
                             "icons": icons},
                            media_type="application/manifest+json")

    @app.get("/app.webmanifest", include_in_schema=False)
    def app_manifest():
        """Manifest der Handy-App (/app) – eigene id/scope, damit sie neben der großen Oberfläche installierbar ist."""
        b = branding.public_branding()
        return JSONResponse({"id": "/app", "name": b["name"], "short_name": b["name"][:12], "lang": "de",
                             "start_url": "/app", "scope": "/app", "display": "standalone",
                             "theme_color": "#0a0e17", "background_color": "#0a0e17",
                             "icons": [{"src": f"/app-icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png"}
                                       for s in (192, 512)]},
                            media_type="application/manifest+json")

    @app.get("/app-icon-{size}.png", include_in_schema=False)
    def app_icon(size: int):
        if size not in (192, 512):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return _icon_png(size)

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    @app.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
    def apple_touch_icon():
        """180×180 PNG für das iOS-Homescreen-Lesezeichen."""
        return _icon_png(180)

    def _icon_png(S: int) -> Response:
        """Quadratisches App-Icon – spiegelt das Favicon (Branding bzw. Default)."""
        import io

        from PIL import Image, ImageDraw

        from .routers import branding as _b
        meta = _b.branding()
        accent = (meta.get("accent") or "#3b82f6").lstrip("#")
        try:
            rgb = (int(accent[0:2], 16), int(accent[2:4], 16), int(accent[4:6], 16))
        except ValueError:
            rgb = (59, 130, 246)
        img = None
        fav = (meta.get("files") or {}).get("favicon")
        if fav and (_b.BRANDING_DIR / fav).is_file():
            try:                                   # ein hochgeladenes (Raster-)Favicon wird übernommen
                src = Image.open(_b.BRANDING_DIR / fav).convert("RGBA")
                img = Image.new("RGBA", (S, S), (255, 255, 255, 255))
                src.thumbnail((S, S))
                img.paste(src, ((S - src.width) // 2, (S - src.height) // 2), src)
            except Exception:                      # noqa: BLE001 – SVG/ICO o. Ä.: Default zeichnen
                img = None
        if img is None:                            # Default-Icon in Akzentfarbe (wie das SVG-Favicon)
            img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle([0, 0, S - 1, S - 1], radius=round(S * 39 / 180), fill=rgb + (255,))
            f = S / 32
            for x in (8, 14.5, 21):                # drei Balken, y 10..22 (wie der Favicon-Pfad)
                d.rectangle([x * f, 10 * f, (x + 3) * f, 22 * f], fill=(255, 255, 255, 255))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        f = STATIC_DIR / path
        if path and f.is_file() and STATIC_DIR in f.resolve().parents:
            return FileResponse(f)
        # SPA shell must always revalidate so a redeploy's new chunk hashes are picked up
        # (a stale cached index.html would reference chunks that no longer exist -> blank page).
        # Hashed assets under /assets stay cacheable via their ETag.
        no_cache = {"Cache-Control": "no-cache"}
        # the modern tile UI (v2) is the default at the root; the classic UI moved to /classic
        # (both share the API & login cookie, completely separate interfaces)
        if (path == "classic" or path.startswith("classic/")) and (STATIC_DIR / "index.html").is_file():
            return HTMLResponse(render_index(), headers=no_cache)
        if (path == "app" or path.startswith("app/")) and (STATIC_DIR / "app" / "index.html").is_file():
            return HTMLResponse(render_index("app"), headers=no_cache)
        if (STATIC_DIR / "v2" / "index.html").is_file():
            return HTMLResponse(render_index("v2"), headers=no_cache)
        return HTMLResponse(render_index(), headers=no_cache)

    def render_index(sub: str = "") -> str:
        """Inject branding (title, favicon, accent) server-side so the first paint is already branded."""
        b = branding.public_branding()
        page = (STATIC_DIR / sub / "index.html").read_text()
        page = re.sub(r"<title>.*?</title>", f"<title>{html.escape(b['name'])}</title>", page, flags=re.S)
        if b["urls"].get("favicon"):
            page = re.sub(r'<link rel="icon" href="[^"]*" />', f'<link rel="icon" href="{b["urls"]["favicon"]}" />', page)
        if sub == "app":  # bringt Manifest und theme-color selbst mit
            return page
        return page.replace("</head>", f'<meta name="theme-color" content="{html.escape(b["accent"])}" />'
                                       '<link rel="manifest" href="/manifest.webmanifest" />'
                                       '<meta name="mobile-web-app-capable" content="yes" /><meta name="apple-mobile-web-app-capable" content="yes" /></head>')


class _HostDispatch:
    """Outer ASGI app: requests whose Host is a webproxy subdomain (<sid>.<DOMAIN>) are served by the virtual
    browser (the device runs at its own origin root, so SPA routers and WebSockets just work); everything else –
    and all lifespan traffic – goes through the normal FastAPI app unchanged."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and _webproxy.DOMAIN:
            host = next((v.decode("latin1") for k, v in scope.get("headers", []) if k == b"host"), None)
            sid = _webproxy.host_sid(host)
            if sid:
                await _webproxy.asgi(scope, receive, send, sid)
                return
        await self.inner(scope, receive, send)


asgi = _HostDispatch(app)
