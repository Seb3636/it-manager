"""Alert evaluation: opens/resolves AlertEvents and sends notifications on state change."""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..db import session
from ..models import AlertEvent, AlertRule, Certificate, Host
from ..ws import hub
from . import tenancy
from .mail import route_event

log = logging.getLogger("itm.alerts")

# A host's agent may be silent this long (minutes) before "offline" becomes an alert – brief link flaps
# (WAN failover, reboots, agent self-update) should not raise a critical. Per rule override: AlertRule.threshold.
HOST_OFFLINE_GRACE = 5

# Flapping: a host that recovers from an outage repeatedly within this window is unstable (power, reboot loop,
# failing hardware). The single brief outages stay debounced; the pattern gets its own alert.
FLAP_WINDOW_HOURS = 6
FLAP_DEFAULT_COUNT = 3  # recoveries within the window before "instabil" fires; per rule override: AlertRule.threshold

HOST_KINDS = {"cpu", "mem", "disk", "load", "offline", "flapping", "service", "container", "updates", "reboot",
              "hv_replication", "hv_checkpoint", "veeam_failed", "veeam_overdue"}
LABELS = {
    "cpu": "CPU-Last", "mem": "RAM-Auslastung", "disk": "Festplattenbelegung", "load": "Load",
    "offline": "Host offline", "flapping": "Host instabil (wiederholte Neustarts)",
    "service": "Fehlgeschlagene Dienste", "container": "Container gestoppt/unhealthy",
    "updates": "Ausstehende Updates", "reboot": "Neustart erforderlich", "cert_expiry": "Zertifikat läuft ab",
    "cert_error": "Zertifikats-/Verteilungsfehler", "job_failed": "Job fehlgeschlagen",
    "update_available": "Update verfügbar",
    "switch_offline": "Netzwerkgerät nicht erreichbar", "port_down": "Überwachter Port down",
    "port_errors": "Port-Fehler (pro Abfrage)", "ping_latency": "Ping-Antwortzeit hoch",
    "packet_loss": "Paketverlust",
    "fw_service": "Firewall-Dienst ausgefallen", "fw_license": "Firewall-Lizenz läuft ab",
    "fw_vpn": "VPN-Tunnel down", "fw_resource": "Firewall-Auslastung (CPU/RAM/Disk)", "fw_ha": "Firewall-HA gestört",
    "fw_update": "Firewall-Firmware-Update verfügbar",
    "fw_cert": "Firewall-Zertifikat läuft ab / passt nicht", "fw_backup": "Firewall: kein geplantes Konfigurations-Backup",
    "px_node": "Proxmox-Node offline / Quorum verloren", "px_guest": "Überwachte VM/Container gestoppt",
    "px_storage": "Proxmox-Storage voll", "px_backup": "Proxmox-Backup fehlgeschlagen",
    "px_disk": "Proxmox-Festplatte meldet Fehler (SMART)", "px_updates": "Proxmox-Updates verfügbar",
    "ui_device": "UniFi-Gerät offline", "ui_firmware": "UniFi-Firmware-Update verfügbar",
    "fb_wan": "FRITZ!Box: Internet getrennt", "fb_update": "FRITZ!OS-Update verfügbar",
    "hv_replication": "Hyper-V-Replikation gestört", "hv_checkpoint": "Hyper-V-Prüfpunkt zu alt",
    "veeam_failed": "Veeam-Backup fehlgeschlagen", "veeam_overdue": "Veeam-Backup überfällig",
    "user_report": "Problem vom Benutzer gemeldet",
    "ups_power": "USV im Batteriebetrieb", "ups_battery": "USV-Batterie: niedrig, Fehler oder Austausch nötig",
    "ups_load": "USV-Last hoch", "ups_runtime": "USV-Restlaufzeit niedrig",
    "backup_failed": "Backup fehlgeschlagen",
    "web_vuln": "Sicherheitslücke auf Website",
    "breach_found": "Datenleck (E-Mail/Domain betroffen)",
    "rss_keyword": "RSS-Schlüsselbegriff gefunden",
    "check": "Eigener Check nicht OK",
    "trigger": "Trigger auf einem Client ausgelöst",
}


def _applies(rule: AlertRule, host: Host) -> bool:
    if (rule.device_ids or []) and not rule.host_ids and not rule.tags:
        return False
    if rule.host_ids and host.id not in rule.host_ids:
        return False
    if rule.tags and not set(rule.tags) & set(host.tags or []):
        return False
    return True


def _hyperv_checks(rule: AlertRule, host: Host) -> list[tuple[str, str | None]]:
    hv = host.hyperv or {}
    vms = ((hv.get("data") or {}).get("vms")) or []
    if not hv.get("installed") or not vms:
        return []
    out = []
    if rule.kind == "hv_replication":
        for v in vms:
            rep = v.get("replication") or {}
            if rep:
                bad = rep.get("health") not in ("Normal", "", None) or rep.get("state") in ("Error", "Critical", "Suspended")
                out.append((f"hvrep:{v['id']}", f"{host.name}: Replikation von VM {v['name']} {rep.get('health')}/{rep.get('state')}"
                            if bad else None))
    elif rule.kind == "hv_checkpoint":
        now = datetime.now(timezone.utc)
        for v in vms:
            ts = v.get("oldest_checkpoint")
            if not ts:
                out.append((f"hvcp:{v['id']}", None))
                continue
            age = (now - datetime.fromisoformat(ts.replace("Z", "+00:00"))).days
            out.append((f"hvcp:{v['id']}", f"{host.name}: VM {v['name']} hat {v.get('checkpoints')} Prüfpunkt(e), ältester {age} Tage "
                        f"(Schwelle {rule.threshold:g})" if age >= rule.threshold else None))
    return out


def _iso(ts) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None


def _veeam_checks(rule: AlertRule, host: Host) -> list[tuple[str, str | None]]:
    v = host.veeam or {}
    jobs = ((v.get("data") or {}).get("jobs")) or []
    if not v.get("installed") or not jobs:
        return []
    out = []
    now = datetime.now(timezone.utc)
    for j in jobs:
        name = j.get("name") or "Backup"
        key = f"veeam:{name}"
        if rule.kind == "veeam_failed":
            bad = (j.get("last_result") or "").lower() in ("failed", "error")
            msg = j.get("message") or j.get("last_state") or ""
            out.append((key, (f"Veeam-Backup {name} auf {host.name} fehlgeschlagen"
                        + (f": {msg}" if msg else "")) if bad else None))
        elif rule.kind == "veeam_overdue":
            # Überfällig nur für zeitgesteuerte Jobs mit berechnetem Fälligkeitszeitpunkt (prev_run).
            # Kontinuierliche / „nach anderem Job“ / unbekannte Zeitpläne liefern keinen prev_run
            # → nicht überfällig-warnen (nur veeam_failed greift dort).
            prev = _iso(j.get("prev_run"))
            if prev is None:
                out.append((key, None))
                continue
            if (j.get("last_state") or "").lower() in ("working", "running", "postprocessing", "inprogress", "pending", "starting"):
                out.append((key, None))  # läuft gerade
                continue
            last = _iso(j.get("last_start")) or _iso(j.get("last_end"))
            if last and last >= prev:
                out.append((key, None))  # der fällige Lauf wurde ausgeführt
                continue
            grace = rule.threshold if rule.threshold and rule.threshold > 0 else 6
            if now >= prev + timedelta(hours=grace):
                sched = j.get("schedule")
                late = (now - prev).total_seconds() / 3600
                out.append((key, f"Veeam-Backup {name} auf {host.name}: geplanter Lauf"
                            + (f" ({sched})" if sched else "")
                            + f" seit {late:.0f} h fällig, aber nicht gelaufen (Karenz {grace:g} h)"))
            else:
                out.append((key, None))  # innerhalb der Karenz nach dem geplanten Zeitpunkt
    return out


def _host_checks(rule: AlertRule, host: Host) -> list[tuple[str, str | None]]:
    """Returns list of (key-suffix, message or None if ok)."""
    s = host.snapshot or {}
    t = rule.threshold
    if rule.kind == "offline":
        from .monitor import alert_offline_effective
        if not alert_offline_effective(host):
            return [("", None)]  # offline alert disabled (explicit, or client by default) – resolve, never fire
        if host.status != "offline":
            return [("", None)]  # back online – resolve any open alert
        grace = rule.threshold if rule.threshold and rule.threshold > 0 else HOST_OFFLINE_GRACE
        since = host.last_seen
        if since and since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        mins = (datetime.now(timezone.utc) - since).total_seconds() / 60 if since else 1e9
        if mins < grace:
            return []  # offline, but not long enough yet – don't open (and nothing to resolve)
        return [("", f"{host.name} ist offline" + (f": {host.last_error}" if host.last_error else ""))]
    if rule.kind == "flapping":
        thr = int(rule.threshold) if rule.threshold and rule.threshold >= 2 else FLAP_DEFAULT_COUNT
        cutoff = datetime.now(timezone.utc) - timedelta(hours=FLAP_WINDOW_HOURS)
        n = 0
        for ts in host.flaps or []:
            try:
                dt = datetime.fromisoformat(ts)
            except (ValueError, TypeError):
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt >= cutoff:
                n += 1
        return [("", f"{host.name} ist in den letzten {FLAP_WINDOW_HOURS} h {n}× ausgefallen und wieder "
                     f"hochgekommen – Host instabil (Strom/Reboot/Hardware prüfen)" if n >= thr else None)]
    if rule.kind.startswith("hv_"):
        return _hyperv_checks(rule, host)
    if rule.kind.startswith("veeam_"):
        return _veeam_checks(rule, host)
    if host.status != "online" or not s:
        return []
    if rule.kind == "cpu":
        return [("", f"CPU auf {host.name} bei {s.get('cpu')}% (Schwelle {t:g}%)" if (s.get("cpu") or 0) >= t else None)]
    if rule.kind == "mem":
        v = (s.get("mem") or {}).get("percent") or 0
        return [("", f"RAM auf {host.name} bei {v}% (Schwelle {t:g}%)" if v >= t else None)]
    if rule.kind == "load":
        v = (s.get("load") or [0])[0]
        return [("", f"Load auf {host.name} bei {v} (Schwelle {t:g})" if v >= t else None)]
    if rule.kind == "disk":
        return [(d["mount"], f"{d['mount']} auf {host.name} zu {d['percent']}% belegt (Schwelle {t:g}%)"
                 if d["percent"] >= t else None) for d in s.get("disks") or []]
    if rule.kind == "service":
        units = s.get("failed_units") or []
        return [("", f"Fehlgeschlagene Dienste auf {host.name}: {', '.join(units)}" if units else None)]
    if rule.kind == "container":
        out = []
        for c in ((s.get("docker") or {}).get("containers") or []):
            bad = c["state"] in ("exited", "dead", "restarting") or c.get("health") == "unhealthy"
            # exited with code 0 is usually an intentional one-shot container
            if c["state"] == "exited" and "Exited (0)" in (c.get("status") or ""):
                bad = False
            out.append((c["name"], f"Container {c['name']} auf {host.name}: {c['status']}" if bad else None))
        return out
    if rule.kind == "updates":
        n = (s.get("updates") or {}).get("count") or 0
        return [("", f"{n} Updates ausstehend auf {host.name}" if n >= t else None)]
    if rule.kind == "reboot":
        r = (s.get("updates") or {}).get("reboot_required")
        return [("", f"{host.name} benötigt einen Neustart" if r else None)]
    return []


async def _apply(db, rule: AlertRule, results: list[tuple[str, str | None]], scope_prefix: str, severity="warning"):
    now = datetime.now(timezone.utc)
    for suffix, message in results:
        key = f"{scope_prefix}:{suffix}"
        ev = db.scalar(select(AlertEvent).where(AlertEvent.rule_id == rule.id, AlertEvent.key == key,
                                                AlertEvent.resolved.is_(None)))
        if message and not ev:
            ev = AlertEvent(rule_id=rule.id, key=key, message=message, severity=severity)
            db.add(ev)
            db.commit()
            hub.publish("alert", {"id": ev.id, "message": message, "state": "open", "customer_id": tenancy.of_key(key)})
            await route_event(rule.kind, severity, rule.name, message, key=key, event_id=ev.id)
        elif message and ev and ev.message != message:
            ev.message = message
            db.commit()
        elif not message and ev:
            ev.resolved = now
            db.commit()
            hub.publish("alert", {"id": ev.id, "message": ev.message, "state": "resolved", "customer_id": tenancy.of_key(key)})
            await route_event(rule.kind, ev.severity, rule.name, ev.message, key=key, event_id=ev.id, resolved=True)


async def evaluate_host(host_id: int):
    with session() as db:
        host = db.get(Host, host_id)
        if not host:
            return
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind.in_(HOST_KINDS))).all()
        for rule in rules:
            if not _applies(rule, host):
                continue
            results = _host_checks(rule, host)
            # resolve events for keys that disappeared (e.g. removed container / mount)
            open_keys = db.scalars(select(AlertEvent.key).where(
                AlertEvent.rule_id == rule.id, AlertEvent.resolved.is_(None),
                AlertEvent.key.like(f"host{host.id}:%"))).all()
            present = {f"host{host.id}:{k}" for k, _ in results}
            results += [(k.split(":", 1)[1], None) for k in open_keys if k not in present]
            sev = "critical" if rule.kind in ("offline", "flapping", "disk") else "warning"
            try:
                await _apply(db, rule, results, f"host{host.id}", sev)
            except Exception:
                log.exception("Alert-Auswertung fehlgeschlagen")


async def evaluate_checks(host_id: int):
    """Rules of kind "check": one event per check and host while it is warn/crit (unknown keeps the state)."""
    from ..models import CheckResult, HostCheck
    with session() as db:
        host = db.get(Host, host_id)
        if not host:
            return
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "check")).all()
        if not rules:
            return
        rows = db.execute(select(CheckResult, HostCheck).join(HostCheck, HostCheck.id == CheckResult.check_id)
                          .where(CheckResult.host_id == host_id)).all()
        rows = [(cr, chk) for cr, chk in rows if chk.type != "trigger"]  # triggers raise their own "trigger" alerts
        for rule in rules:
            if not _applies(rule, host):
                continue
            # threshold 1 = only critical results raise an alarm
            levels = ("crit",) if (rule.threshold or 0) >= 1 else ("warn", "crit")
            open_keys = set(db.scalars(select(AlertEvent.key).where(
                AlertEvent.rule_id == rule.id, AlertEvent.resolved.is_(None),
                AlertEvent.key.like(f"host{host.id}:check%"))).all())
            seen = set()
            for cr, chk in rows:
                key = f"check{chk.id}"
                seen.add(f"host{host.id}:{key}")
                if cr.status == "unknown":
                    continue
                bad = chk.enabled and cr.status in levels
                text = cr.output or cr.status
                if cr.value is not None and chk.unit and text.strip().replace(".", "", 1).isdigit():
                    text = f"{cr.value:g} {chk.unit}"
                msg = (f"Check „{chk.name}“ auf {host.name}: {text}"[:500]) if bad else None
                try:
                    await _apply(db, rule, [(key, msg)], f"host{host.id}", "critical" if cr.status == "crit" else "warning")
                except Exception:
                    log.exception("Check-Alarm fehlgeschlagen")
            # checks that were deleted or no longer apply
            for k in open_keys - seen:
                await _apply(db, rule, [(k.split(":", 1)[1], None)], f"host{host.id}")


async def fire_trigger(host_id: int, check_id: int, check_name: str, host_name: str, severity: str,
                       title: str, detail: str | None, te_id: int):
    """One AlertEvent + notification per trigger firing (rule kind "trigger"). Each firing is its own event."""
    sev = "critical" if severity == "crit" else "warning"
    msg = f"Trigger „{check_name}“ auf {host_name}: {title}"
    if detail:
        msg = f"{msg}\n\n{detail}"
    with session() as db:
        host = db.get(Host, host_id)
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "trigger")).all()
        for rule in rules:
            if not host or not _applies(rule, host):
                continue
            try:
                await _apply(db, rule, [(f"trig{te_id}", msg[:4000])], f"host{host_id}", sev)
            except Exception:
                log.exception("Trigger-Alarm fehlgeschlagen")
        from ..models import TriggerEvent
        ev = db.scalar(select(AlertEvent).where(AlertEvent.key == f"host{host_id}:trig{te_id}"))
        te = db.get(TriggerEvent, te_id)
        if ev and te:
            te.event_id = ev.id
            db.commit()


async def cool_trigger_alerts():
    """Silently resolve open trigger alerts once their auto-resolve window has passed (no "Behoben"-notification)."""
    from ..models import HostCheck, TriggerEvent
    now = datetime.now(timezone.utc)
    with session() as db:
        rule_ids = db.scalars(select(AlertRule.id).where(AlertRule.kind == "trigger")).all()
        if not rule_ids:
            return
        open_evs = db.scalars(select(AlertEvent).where(AlertEvent.rule_id.in_(list(rule_ids)),
                                                       AlertEvent.resolved.is_(None))).all()
        changed = []
        for ev in open_evs:
            suffix = ev.key.split(":", 1)[-1]
            te = db.get(TriggerEvent, int(suffix[4:])) if suffix.startswith("trig") and suffix[4:].isdigit() else None
            chk = db.get(HostCheck, te.check_id) if te else None
            ar = (chk.config or {}).get("auto_resolve") if chk else None
            window = int(ar) if str(ar).strip() not in ("", "None") else 900
            if window <= 0:  # keep open until acknowledged
                continue
            started = ev.started.replace(tzinfo=timezone.utc) if ev.started and ev.started.tzinfo is None else ev.started
            if started and (now - started).total_seconds() >= window:
                ev.resolved = now
                changed.append(ev)
        if changed:
            db.commit()
            for ev in changed:
                hub.publish("alert", {"id": ev.id, "message": ev.message, "state": "resolved",
                                      "customer_id": tenancy.of_key(ev.key)})


async def evaluate_certs():
    with session() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind.in_(["cert_expiry", "cert_error"]))).all()
        certs = db.scalars(select(Certificate)).all()
        now = datetime.now(timezone.utc)
        for rule in rules:
            for c in certs:
                if rule.kind == "cert_expiry":
                    msg = None
                    if c.not_after:
                        days = (c.not_after - now).days
                        if days <= rule.threshold:
                            msg = f"Zertifikat {c.name} ({', '.join(c.domains)}) läuft in {days} Tagen ab"
                else:
                    msg = f"Zertifikat {c.name}: {c.last_error}" if c.status == "error" else None
                await _apply(db, rule, [("", msg)], f"cert{c.id}", "critical")


async def notify_event(kind: str, title: str, message: str, severity="warning", *,
                       host_ids: list[int] | None = None, cert_id: int | None = None, path: str | None = None):
    """One-shot notification (no state) for rules of the given kind, e.g. job_failed."""
    with session() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == kind)).all()
        if not rules:
            return
    await route_event(kind, severity, title, message, host_ids=host_ids, cert_id=cert_id, path=path)


SWITCH_KINDS = {"switch_offline", "port_down", "port_errors", "ping_latency", "packet_loss",
                "fw_service", "fw_license", "fw_vpn", "fw_resource", "fw_ha", "fw_update", "fw_cert", "fw_backup",
                "px_node", "px_guest", "px_storage", "px_backup", "px_disk", "px_updates", "ui_device", "ui_firmware",
                "fb_wan", "fb_update", "ups_power", "ups_battery", "ups_load", "ups_runtime"}
DEVICE_KINDS = SWITCH_KINDS


def _port_label(p: dict) -> str:
    return p["name"] + (f" ({p['alias']})" if p.get("alias") else "")


def _device_in_scope(rule, d) -> bool:
    """Explicit devices, or tags; rules limited to hosts only do not apply to devices."""
    if rule.device_ids:
        return d.id in rule.device_ids
    if rule.tags:
        return bool(set(rule.tags) & set(d.tags or []))
    return not rule.host_ids


def _close_quietly(db, rule, prefix: str):
    """Resolve open events without a "Behoben" notification (another entry reports the same problem)."""
    for ev in db.scalars(select(AlertEvent).where(AlertEvent.rule_id == rule.id, AlertEvent.resolved.is_(None),
                                                  AlertEvent.key.like(f"{prefix}:%"))).all():
        ev.resolved = datetime.now(timezone.utc)
        db.commit()
        hub.publish("alert", {"id": ev.id, "message": ev.message, "state": "resolved", "customer_id": tenancy.of_key(ev.key)})


async def evaluate_device(device_id: int):
    from ..models import NetworkDevice
    with session() as db:
        d = db.get(NetworkDevice, device_id)
        if not d:
            return
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind.in_(SWITCH_KINDS))).all()
        s = d.snapshot or {}
        watched = set(d.watched_ports or [])
        pg = s.get("ping") or {}
        is_ping = (d.method or "snmp") == "ping"
        from .network import cluster_leader
        leader = cluster_leader(d, db)
        for rule in rules:
            if not _device_in_scope(rule, d):
                continue
            if leader and rule.kind.startswith("px_") and _device_in_scope(rule, leader):
                _close_quietly(db, rule, f"sw{d.id}")  # the cluster entry reports this for all nodes
                continue
            results: list[tuple[str, str | None]] = []
            if rule.kind == "switch_offline":
                from .network import offline_delay
                if d.status == "offline":
                    since = d.last_seen or d.created
                    if since and since.tzinfo is None:
                        since = since.replace(tzinfo=timezone.utc)
                    mins = (datetime.now(timezone.utc) - since).total_seconds() / 60 if since else 1e9
                    if mins < offline_delay(d):
                        continue  # not long enough yet – no event (and nothing to resolve)
                    results = [("", f"{d.name} ({d.address}) seit {int(mins)} min nicht erreichbar: {d.last_error}"
                                if mins >= 1 else f"{d.name} ({d.address}) nicht erreichbar: {d.last_error}")]
                else:
                    results = [("", None)]
            elif rule.kind == "ping_latency" and is_ping and d.status == "online":
                v = pg.get("rtt_avg")
                results = [("", f"Ping zu {d.name}: {v} ms (Schwelle {rule.threshold:g} ms)"
                            if v is not None and v >= rule.threshold else None)]
            elif rule.kind == "packet_loss" and is_ping:
                v = pg.get("loss")
                # 100 % loss is covered by "nicht erreichbar"
                results = [("", f"Paketverlust zu {d.name}: {v} % (Schwelle {rule.threshold:g} %)"
                            if v is not None and rule.threshold <= v < 100 else None)]
            elif rule.kind.startswith(("px_", "ui_")):
                want = "proxmox" if rule.kind.startswith("px_") else "unifi"
                if d.integration != want or not ((s.get(want) or {}).get("api")):
                    continue
                results = (_proxmox_checks if want == "proxmox" else _unifi_checks)(rule, d, s)
            elif rule.kind.startswith("ups_"):
                u = s.get("ups")
                if d.integration != "ups" or not u or d.status != "online":
                    continue
                results = _ups_checks(rule, d, u)
            elif rule.kind.startswith("fb_"):
                fb = (s.get("fritzbox") or {}).get("api")
                if d.integration != "fritzbox" or not fb or d.status != "online" or (s.get("fritzbox") or {}).get("api_error"):
                    continue
                if rule.kind == "fb_wan":
                    w = fb.get("wan") or {}
                    results = [("", f"{d.name}: Internetverbindung getrennt ({w.get('access_type') or 'WAN'}"
                                    f"{', kein Link' if not w.get('linked') else ''})" if not w.get("connected") else None)]
                else:
                    u = fb.get("update") or {}
                    results = [("", f"{d.name}: FRITZ!OS-Update {u.get('version') or ''} verfügbar (installiert {fb.get('firmware')})"
                                if u.get("available") else None)]
            elif rule.kind.startswith("fw_"):
                if d.integration != "sophos" or d.status != "online":
                    continue
                results = _firewall_checks(rule, d, s)
            elif is_ping and rule.kind == "port_down" and d.integration == "sophos" and d.status == "online":
                results = _watched_iface_checks(d, s)
            elif is_ping and rule.kind in ("port_down", "port_errors"):
                continue
            elif d.status == "online" and rule.kind == "port_down":
                if d.integration == "sophos":
                    results += _watched_iface_checks(d, s)
                for p in s.get("ports", []):
                    if p["index"] in watched:
                        down = p["oper"] != "up"
                        results.append((str(p["index"]), f"Port {_port_label(p)} auf {d.name} ist {p['oper']}"
                                        f"{' (admin down)' if p['admin'] == 'down' else ''}" if down else None))
            elif d.status == "online" and rule.kind == "port_errors":
                for p in s.get("ports", []):
                    if p.get("physical") and p.get("err_delta") is not None:
                        bad = p["err_delta"] >= max(rule.threshold, 1)
                        results.append((str(p["index"]), f"Port {_port_label(p)} auf {d.name}: {p['err_delta']} "
                                        f"Fehler seit letzter Abfrage" if bad else None))
            open_keys = db.scalars(select(AlertEvent.key).where(
                AlertEvent.rule_id == rule.id, AlertEvent.resolved.is_(None),
                AlertEvent.key.like(f"sw{d.id}:%"))).all()
            present = {f"sw{d.id}:{k}" for k, _ in results}
            if d.status == "online" or rule.kind == "switch_offline":
                results += [(k.split(":", 1)[1], None) for k in open_keys if k not in present]
            sev = "critical" if rule.kind in ("switch_offline", "port_down", "fw_service", "fw_vpn", "fw_ha", "ups_power",
                                              "px_node", "px_guest", "px_disk", "ui_device") else "warning"
            if not results:
                continue
            try:
                await _apply(db, rule, results, f"sw{d.id}", sev)
            except Exception:
                log.exception("Switch-Alarm-Auswertung fehlgeschlagen")


def _ups_checks(rule, d, u: dict) -> list[tuple[str, str | None]]:
    t = rule.threshold
    if rule.kind == "ups_power":
        rt = f"{u['runtime_min']:g} min" if u.get("runtime_min") is not None else "unbekannt"
        ch = f"{u['charge']:g} %" if u.get("charge") is not None else "unbekannt"
        return [("power", f"{d.name}: USV im Batteriebetrieb seit {u.get('on_battery_min') or 0:g} min – Ladung {ch}, "
                          f"Restlaufzeit {rt}" if u.get("on_battery") else None)]
    if rule.kind == "ups_battery":
        out = [("low", f"{d.name}: USV-Batterie {u.get('battery_state')}" if u.get("battery_low") else None),
               ("replace", f"{d.name}: USV-Batterie muss ersetzt werden" if u.get("battery_replace") else None),
               ("test", f"{d.name}: USV-Selbsttest {u.get('test_result')}" if u.get("test_failed") else None)]
        return out
    if rule.kind == "ups_load":
        v = u.get("load")
        return [("load", f"{d.name}: USV-Last {v:g} % (Schwelle {t:g} %)" if v is not None and v >= t else None)]
    if rule.kind == "ups_runtime":
        v = u.get("runtime_min")
        return [("runtime", f"{d.name}: USV-Restlaufzeit {v:g} min (Schwelle {t:g} min)" if v is not None and v <= t else None)]
    return []


def _watched_iface_checks(d, s) -> list[tuple[str, str | None]]:
    api = ((s.get("sophos") or {}).get("api")) or {}
    watched = set(d.watched_names or [])
    return [(f"if:{i['name']}", f"Interface {i['name']} auf {d.name} ohne Link" if not i["connected"] else None)
            for i in api.get("interfaces", []) if i["name"] in watched]


def _firewall_checks(rule, d, s) -> list[tuple[str, str | None]]:
    from .network import license_days
    so = s.get("sophos") or {}
    api, fw = so.get("api") or {}, so.get("snmp") or {}
    t = rule.threshold
    out: list[tuple[str, str | None]] = []
    if rule.kind == "fw_service":
        for svc in api.get("services", []):
            bad = svc["status"] not in ("RUNNING", "UNREGISTERED", "UNTOUCHED")  # UNTOUCHED = nie konfiguriert, kein Fehler
            out.append((f"svc:{svc['name']}", f"Dienst {svc['name']} auf {d.name}: {svc['status']}" if bad else None))
        for svc in fw.get("services", []):
            bad = svc["state"] in ("dead", "frozen")
            out.append((f"snmpsvc:{svc['name']}", f"Dienst {svc['name']} auf {d.name}: {svc['state']}" if bad else None))
    elif rule.kind == "fw_license":
        for lic in fw.get("licenses", []):
            if lic["status"] not in ("abonniert", "Evaluierung", "abgelaufen"):
                continue
            days = license_days(lic)
            bad = lic["status"] == "abgelaufen" or (days is not None and days <= t)
            txt = "abgelaufen" if lic["status"] == "abgelaufen" or (days is not None and days < 0) else f"läuft in {days} Tagen ab"
            out.append((f"lic:{lic['name']}", f"{d.name}: Lizenz {lic['name']} {txt} ({lic['expires_raw']})" if bad else None))
    elif rule.kind == "fw_cert":
        for c in (so.get("certs") or {}).get("results", []):
            key = f"cert:{c['usage']}"
            if c.get("error"):
                out.append((key, None))  # unreachable endpoint is not a certificate problem
                continue
            problems = []
            if c["days"] < 0:
                problems.append(f"abgelaufen seit {-c['days']} Tagen")
            elif c["days"] <= t:
                problems.append(f"läuft in {c['days']} Tagen ab")
            if c.get("domain_ok") is False:
                problems.append(f"passt nicht zu {', '.join(c['domains'])}")
            out.append((key, f"{d.name}: Zertifikat „{c['certificate']}“ ({c['usage']}) {' und '.join(problems)}"
                        if problems else None))
    elif rule.kind == "fw_backup":
        b = api.get("backup")
        if b is not None:
            out.append(("backup", None if b["scheduled"] else f"{d.name}: kein geplantes Konfigurations-Backup eingerichtet"))
    elif rule.kind == "fw_vpn":
        for tun in fw.get("ipsec", []):
            out.append((f"vpn:{tun['name']}", f"VPN {tun['name']} auf {d.name} ist {tun['status']}"
                        if tun["status"] == "inaktiv" else None))
    elif rule.kind == "fw_resource":
        for key, label in (("cpu_percent", "CPU"), ("mem_percent", "RAM"), ("disk_percent", "Festplatte"), ("swap_percent", "Swap")):
            v = fw.get(key)
            if v is not None:
                out.append((f"res:{key}", f"{label} auf {d.name} bei {v}% (Schwelle {t:g}%)" if v >= t else None))
    elif rule.kind == "fw_update":
        upd = so.get("updates") or {}
        new = upd.get("newest") or {}
        if upd.get("source_ok"):
            out.append(("fw", f"{d.name}: SFOS {new.get('version')} (Build {new.get('build')}, {new.get('released')}) verfügbar – "
                              f"installiert {upd.get('installed')} (Build {upd.get('installed_build')})"
                              + (" · neue Hauptversion" if upd.get("new_major") else "") if upd.get("update_available") else None))
    elif rule.kind == "fw_ha":
        if fw.get("ha_enabled") == 1:
            bad = fw.get("ha_state") == 4 or fw.get("ha_peer_state") in (0, 4)
            out.append(("ha", f"HA auf {d.name}: lokal {fw.get('ha_state_txt')}, Peer {fw.get('ha_peer_state_txt')}" if bad else None))
    return out


def _proxmox_checks(rule, d, s) -> list[tuple[str, str | None]]:
    api = (s.get("proxmox") or {}).get("api") or {}
    t = rule.threshold
    out: list[tuple[str, str | None]] = []
    if rule.kind == "px_node":
        for n in api.get("nodes", []):
            out.append((f"node:{n['name']}", f"Proxmox-Node {n['name']} ({d.name}) ist offline" if not n.get("online") else None))
        cl = api.get("cluster")
        if cl:
            out.append(("quorum", f"Cluster {cl.get('name')} hat kein Quorum" if not cl.get("quorate") else None))
    elif rule.kind == "px_guest":
        watched = set(d.watched_names or [])
        for g in api.get("guests", []):
            if f"vm:{g['vmid']}" in watched:
                kind = "VM" if g["type"] == "qemu" else "Container"
                out.append((f"vm:{g['vmid']}", f"{kind} {g['vmid']} {g['name']} auf {g['node']} ist {g['status']}" if not g["running"] else None))
    elif rule.kind == "px_storage":
        storages = [st for st in api.get("storages", []) if st.get("percent") is not None]
        if (d.integration_config or {}).get("cluster"):  # shared storage is listed once per node – report it once
            shared: dict[str, dict] = {}
            for st in storages:
                if st.get("shared") and st["percent"] >= shared.get(st["name"], st)["percent"]:
                    shared[st["name"]] = {**st, "node": "Cluster"}
            storages = [st for st in storages if not st.get("shared")] + list(shared.values())
        for st in storages:
            if st.get("percent") is not None:
                out.append((f"st:{st['node']}:{st['name']}", f"Storage {st['name']} auf {st['node']} zu {st['percent']}% belegt "
                            f"(Schwelle {t:g}%)" if st["percent"] >= t else None))
    elif rule.kind == "px_backup":
        latest: dict[str, dict] = {}
        for b in api.get("backups", []):  # newest first
            if b.get("end") and b.get("vmid") is not None:
                latest.setdefault(f"{b['node']}:{b['vmid']}", b)
        for key, b in latest.items():
            out.append((f"bk:{key}", f"Backup von {b['vmid'] or 'Job'} auf {b['node']} fehlgeschlagen: {b['status']}" if not b["ok"] else None))
    elif rule.kind == "px_disk":
        for n in api.get("nodes", []):
            for dk in n.get("disks", []):
                bad = dk.get("health") not in (None, "", "PASSED", "OK", "UNKNOWN")
                out.append((f"disk:{n['name']}:{dk.get('dev')}", f"Festplatte {dk.get('dev')} ({dk.get('model')}) auf {n['name']}: "
                            f"SMART {dk.get('health')}" if bad else None))
    elif rule.kind == "px_updates":
        for n in api.get("nodes", []):
            cnt = n.get("updates")
            if cnt is not None:
                out.append((f"upd:{n['name']}", f"{cnt} Updates auf Proxmox-Node {n['name']}"
                            + (f" (pve-manager {n['pve_update']})" if n.get("pve_update") else "") if cnt >= max(t, 1) else None))
    return out


def _unifi_checks(rule, d, s) -> list[tuple[str, str | None]]:
    api = (s.get("unifi") or {}).get("api") or {}
    out: list[tuple[str, str | None]] = []
    site = (api.get("site") or {}).get("name")
    for x in api.get("devices", []):
        if rule.kind == "ui_device":
            out.append((f"dev:{x['id']}", f"UniFi-Gerät {x['name']} ({x.get('model')}, Site {site}) ist {x.get('state')}"
                        if not x["online"] else None))
        elif rule.kind == "ui_firmware":
            out.append((f"fw:{x['id']}", f"Firmware-Update für {x['name']} ({x.get('model')}) verfügbar – installiert {x.get('firmware')}"
                        if x.get("firmware_updatable") else None))
    return out


async def evaluate_backup(job_id: int, name: str, failed: bool, details: str):
    with session() as db:
        for rule in db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "backup_failed")).all():
            err = details.split("FEHLER:")[-1].strip()[:400] if failed else ""
            await _apply(db, rule, [("", f"Backup „{name}“ fehlgeschlagen: {err}" if failed else None)], f"bkjob{job_id}", "critical")


async def evaluate_backup_log(log_id: int, name: str, bad: bool, details: str):
    """Stateful alert for a watched external backup log (open while failed/overdue, resolve when OK)."""
    with session() as db:
        for rule in db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "backup_failed")).all():
            msg = f"Backup „{name}“: {details or 'Problem im Protokoll'}" if bad else None
            await _apply(db, rule, [("", msg)], f"bklog{log_id}", "critical")


async def evaluate_web_scan(target_id: int, name: str, bad: bool, details: str):
    """Stateful alert for a website security scan (open while high/critical findings exist, resolve when clean)."""
    with session() as db:
        for rule in db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "web_vuln")).all():
            msg = f"Website „{name}“: {details or 'Sicherheitslücke gefunden'}" if bad else None
            await _apply(db, rule, [("", msg)], f"web{target_id}", "critical")


async def evaluate_breach(target_id: int, label: str, bad: bool, details: str):
    """Stateful alert for breach monitoring (open while an e-mail/domain is exposed, resolve when clean)."""
    with session() as db:
        for rule in db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "breach_found")).all():
            msg = f"Datenleck „{label}“: {details or 'in einem Leak gefunden'}" if bad else None
            await _apply(db, rule, [("", msg)], f"brw{target_id}", "critical")
