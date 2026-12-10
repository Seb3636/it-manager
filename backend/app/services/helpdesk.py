"""User problem reports from the "Hilfe" shortcut: alert event + notifications, closed manually ("Erledigt")."""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from ..db import session
from ..models import AlertEvent, AlertRule, Host, UserReport
from ..ws import hub

log = logging.getLogger("itm.helpdesk")
KIND = "user_report"
SCOPES = {"user": "einzelner Benutzer", "department": "Abteilung", "company": "ganzes Unternehmen",
          "system": "einzelnes System"}  # "system" nur für Tickets aus APIs, im manuellen Dialog nicht wählbar
MANUAL_SCOPES = ("user", "department", "company")  # was Bediener von Hand wählen dürfen
PRIORITIES = {"high": ("critical", "sehr wichtig"), "normal": ("warning", "wichtig"), "low": ("info", "nicht wichtig")}
RATE_LIMIT = 10  # reports per host and hour


def _scope_prefix(r: UserReport) -> str:
    """Alert-event key prefix for this report: host-based, else customer-based, else a host-less marker.
    Must parse cleanly in mail._scope / tenancy.of_key (no "hostNone")."""
    if r.host_id:
        return f"host{r.host_id}"
    if r.customer_id:
        return f"cust{r.customer_id}"
    return "ticket"


def config() -> dict:
    from ..security import get_setting
    cfg = get_setting("help_shortcut") or {}
    return {"enabled": cfg.get("enabled", False), "name": cfg.get("name") or "Hilfe"}  # off until switched on (servers!)


RASTER = {"png", "jpg", "gif", "ico", "bmp"}  # what System.Drawing on the PC can read (no SVG/WebP)
IMAGES = {"icon": ("favicon", "logo", "logo_dark"), "logo": ("logo", "logo_dark")}  # form background is light → normal logo first


def image(which: str) -> str | None:
    """Branding file used for the shortcut/window icon or the form header (name includes a version → change detection)."""
    from ..routers.branding import branding
    files = branding()["files"]
    return next((files[k] for k in IMAGES[which] if files.get(k) and files[k].rsplit(".", 1)[-1].lower() in RASTER), None)


def agent_config() -> dict:
    from ..routers.branding import branding
    return {**config(), "company": branding().get("name") or "IT-Support", "icon": image("icon") or "", "logo": image("logo") or ""}


async def push_config() -> int:
    """Send the current help_config to all connected GUI-capable agents (Windows + Linux); otherwise only on reconnect."""
    from . import agentlink
    with session() as db:
        gui = set(db.scalars(select(Host.id).where(Host.platform.in_(("windows", "linux")))))
    msg, sent = agent_config(), 0
    for hid, link in list(agentlink.links.items()):
        if hid in gui and not link.closed:
            try:
                await link.send(t="help_config", **msg)
                sent += 1
            except Exception:  # noqa: BLE001 – the agent gets it on reconnect
                pass
    return sent


def _rule(db) -> AlertRule:
    rule = db.scalar(select(AlertRule).where(AlertRule.kind == KIND))
    if not rule:
        rule = AlertRule(name="Problem vom Benutzer gemeldet", kind=KIND, threshold=0)
        db.add(rule)
        db.commit()
    return rule


def message(r: UserReport, host: Host | None) -> str:
    who = r.reporter_name or r.reporter or "unbekannt"
    head = f"{host.name}: {r.short}" if host else (f"{r.source}: {r.short}" if r.source else r.short)
    lines = [head, "", r.details or "(keine Details)", "",
             f"Gemeldet von: {who}" + (f" ({r.reporter})" if r.reporter and r.reporter != who else ""),
             f"Betrifft: {SCOPES.get(r.scope, r.scope)} · Wichtigkeit: {PRIORITIES.get(r.priority, ('', r.priority))[1]}"]
    if r.contact:
        lines.append(f"Kontakt: {r.contact}")
    return "\n".join(lines)


async def create(host_id: int | None, data: dict) -> UserReport:
    from .alerts import _apply
    now = datetime.now(timezone.utc)
    with session() as db:
        host = db.get(Host, host_id) if host_id else None
        recent = db.scalar(select(func.count()).select_from(UserReport).where(
            UserReport.host_id == host_id, UserReport.created >= now - timedelta(hours=1))) or 0
        if recent >= RATE_LIMIT:
            raise ValueError("Zu viele Meldungen in der letzten Stunde – bitte telefonisch melden")
        cust = host.customer_id if host else data.get("customer_id")
        r = UserReport(host_id=host_id, customer_id=cust, reporter=(data.get("user") or "")[:128] or None,
                       reporter_name=(data.get("name") or "")[:128] or None, contact=(data.get("contact") or "")[:128] or None,
                       source=(data.get("source") or "").strip()[:128] or None,
                       scope=data.get("scope") if data.get("scope") in SCOPES else "user",
                       short=(data.get("short") or "").strip()[:160] or "(ohne Titel)",
                       details=(data.get("details") or "").strip()[:8000] or None,
                       priority=data.get("priority") if data.get("priority") in PRIORITIES else "normal")
        db.add(r)
        db.commit()
        rule = _rule(db)
        if rule.enabled:
            sev = PRIORITIES[r.priority][0]
            prefix = _scope_prefix(r)
            await _apply(db, rule, [(f"report{r.id}", message(r, host))], prefix, sev)
            ev = db.scalar(select(AlertEvent).where(AlertEvent.rule_id == rule.id, AlertEvent.key == f"{prefix}:report{r.id}"))
            r.event_id = ev.id if ev else None
            db.commit()
        db.refresh(r)
        db.expunge(r)
    hub.publish("report", {"host_id": host_id, "id": r.id})
    log.info("Meldung #%s von %s auf Host %s: %s", r.id, r.reporter, host_id, r.short)
    return r


async def resolve(report_id: int, user: str, note: str | None = None) -> UserReport:
    from .alerts import _apply
    with session() as db:
        r = db.get(UserReport, report_id)
        if not r:
            raise LookupError
        r.status, r.done_at, r.done_by, r.note = "done", datetime.now(timezone.utc), user, (note or None)
        db.commit()
        rule = _rule(db)
        ev = db.get(AlertEvent, r.event_id) if r.event_id else None
        if ev and ev.resolved is None:  # the "Behoben" notification carries who closed it and the note
            ev.message = f"{ev.message}\n\nErledigt von {user}" + (f": {note}" if note else "")
            db.commit()
        await _apply(db, rule, [(f"report{r.id}", None)], _scope_prefix(r), PRIORITIES.get(r.priority, ("warning",))[0])
        db.refresh(r)
        db.expunge(r)
    hub.publish("report", {"host_id": r.host_id, "id": r.id})
    return r


def as_dict(r: UserReport, atts: list | None = None) -> dict:
    from . import attachments
    return {"id": r.id, "host_id": r.host_id, "customer_id": r.customer_id, "source": r.source, "created": r.created, "reporter": r.reporter, "reporter_name": r.reporter_name,
            "contact": r.contact, "scope": r.scope, "scope_label": SCOPES.get(r.scope, r.scope), "short": r.short,
            "details": r.details, "priority": r.priority, "priority_label": PRIORITIES.get(r.priority, ("", r.priority))[1],
            "status": r.status, "done_at": r.done_at, "done_by": r.done_by, "note": r.note, "event_id": r.event_id,
            "attachments": atts if atts is not None else attachments.list_for(r.id)}
