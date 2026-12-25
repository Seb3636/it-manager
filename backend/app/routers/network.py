import asyncio
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import decrypt_json, encrypt_json
from ..db import get_db, session
from ..iputil import by_ip
from ..models import DeployTarget, Host, NetMetric, NetworkDevice, SnmpCredential
from ..security import audit, current_user, require
from ..services import catalog, network, ping, proxmox, snmp, sophos, tenancy, unifi

router = APIRouter(prefix="/api/network", tags=["network"])


def _get(db, model, oid):
    o = db.get(model, oid)
    if not o:
        raise HTTPException(404, "Nicht gefunden")
    return o


def _check_v3(auth, priv):
    if auth and auth not in snmp.AUTH or priv and priv not in snmp.PRIV:
        raise HTTPException(400, "Ungültiges v3-Protokoll")


def _merge_secrets(current: str | None, data) -> str | None:
    sec = decrypt_json(current)
    for k in ("community", "auth_password", "priv_password", "api_password", "pve_token_secret", "unifi_api_key",
              "fritz_password"):
        v = getattr(data, k, None)
        if v:  # empty = keep
            sec[k] = v
    return encrypt_json(sec)


# ------------------------------------------------------------------ SNMP profiles
class SnmpCredIn(BaseModel):
    name: str
    version: str = "2c"
    community: str | None = None
    v3_user: str | None = None
    v3_auth: str | None = "SHA"
    v3_priv: str | None = "AES"
    auth_password: str | None = None
    priv_password: str | None = None


def cred_dict(c: SnmpCredential, db=None) -> dict:
    used = 0
    if db is not None:
        used = len(db.scalars(select(NetworkDevice.id).where(NetworkDevice.credential_id == c.id)).all())
    return {"id": c.id, "name": c.name, "version": c.version, "v3_user": c.v3_user, "v3_auth": c.v3_auth,
            "v3_priv": c.v3_priv, "secret_keys": sorted(decrypt_json(c.secrets).keys()), "used_by": used}


@router.get("/credentials")
def list_creds(db: Session = Depends(get_db), _=Depends(require("operator"))):
    return [cred_dict(c, db) for c in db.scalars(select(SnmpCredential).order_by(SnmpCredential.name))]


def _apply_cred(c: SnmpCredential, data: SnmpCredIn):
    if data.version not in ("2c", "3"):
        raise HTTPException(400, "SNMP-Version muss 2c oder 3 sein")
    _check_v3(data.v3_auth, data.v3_priv)
    c.name, c.version, c.v3_user, c.v3_auth, c.v3_priv = data.name, data.version, data.v3_user, data.v3_auth, data.v3_priv
    c.secrets = _merge_secrets(c.secrets, data)


@router.post("/credentials")
def create_cred(data: SnmpCredIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = SnmpCredential()
    _apply_cred(c, data)
    db.add(c)
    db.commit()
    audit(user, "snmp_credential_created", c.name)
    return cred_dict(c, db)


@router.put("/credentials/{cid}")
def update_cred(cid: int, data: SnmpCredIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = _get(db, SnmpCredential, cid)
    _apply_cred(c, data)
    db.commit()
    audit(user, "snmp_credential_updated", c.name)
    return cred_dict(c, db)


@router.delete("/credentials/{cid}")
def delete_cred(cid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = _get(db, SnmpCredential, cid)
    db.delete(c)
    db.commit()
    audit(user, "snmp_credential_deleted", c.name)
    return {"ok": True}


# ------------------------------------------------------------------ devices
class DeviceIn(BaseModel):
    name: str
    address: str
    kind: str = "switch"
    method: str = "snmp"
    port: int = 161
    credential_id: int | None = None
    version: str = "2c"
    community: str | None = None
    v3_user: str | None = None
    v3_auth: str | None = "SHA"
    v3_priv: str | None = "AES"
    auth_password: str | None = None
    priv_password: str | None = None
    tags: list[str] = []
    customer_id: int | None = None
    description: str | None = None
    interval: int = 60
    integration: str | None = None
    sophos_url: str | None = None
    sophos_user: str | None = None
    api_password: str | None = None
    sophos_verify_tls: bool = False
    sophos_from_target: int | None = None
    # Proxmox VE (API token)
    pve_url: str | None = None
    pve_token_id: str | None = None
    pve_token_secret: str | None = None
    pve_verify_tls: bool = False
    pve_from_target: int | None = None
    pve_cluster: bool | None = None  # one entry for the whole cluster; None = keep
    pve_nodes: list[dict] | None = None  # fallback nodes [{url, host_id}]; None = keep
    # UniFi Network (integration API key)
    unifi_url: str | None = None
    unifi_api_key: str | None = None
    unifi_site: str | None = None
    unifi_verify_tls: bool = False
    probe_host_id: int | None = None  # poll through the agent of this host
    host_id: int | None = None  # integration runs on this host (UniFi/Proxmox) – shown as a tab there
    # AVM FRITZ!Box (TR-064)
    fritz_user: str | None = None
    fritz_password: str | None = None
    fritz_tls: bool = False
    fritz_control: bool = False  # allow reboot, WLAN on/off, WPS, WOL … from the UI
    snmp_profile: str = "auto"  # auto | fast | gentle | minimal
    vendor: int | None = None  # SNMP enterprise number of the manufacturer; None = detect from sysObjectID
    unifi_ctrl_id: int | None = None  # method "unifi": controller device …
    unifi_mac: str | None = None  # … and the UniFi device's MAC
    offline_delay: int | None = None  # minutes before the offline alert; None = default (ping 5, otherwise immediately)


def _cluster_config(old: dict, data: DeviceIn) -> dict:
    """Cluster switch and fallback nodes for integration_config."""
    if not (old.get("cluster") if data.pve_cluster is None else data.pve_cluster):
        return {}
    if data.pve_nodes is None:
        return {"cluster": True, "cluster_nodes": old.get("cluster_nodes") or []}
    nodes, seen = [], {data.pve_url.rstrip("/").lower()}
    for n in data.pve_nodes[:32]:
        url, host_id = str(n.get("url") or "").strip().rstrip("/"), n.get("host_id") or None
        if host_id:
            with session() as db:
                h = db.get(Host, host_id)
            if not h:
                raise HTTPException(400, "Cluster-Node: Host nicht gefunden")
            url = url or f"https://{h.address}:8006"
        if not url:
            continue
        try:
            ok = url.startswith("https://") and urlparse(url).hostname and (urlparse(url).port or True)
        except ValueError:
            ok = False
        if not ok:
            raise HTTPException(400, f"Cluster-Node „{url}“: URL z.B. https://192.168.1.11:8006")
        if url.lower() not in seen:
            seen.add(url.lower())
            nodes.append({"url": url, "host_id": host_id})
    return {"cluster": True, "cluster_nodes": nodes}


def _apply(d: NetworkDevice, data: DeviceIn):
    if data.integration == "ups" and data.method != "snmp":
        raise HTTPException(400, "Die USV wird per SNMP (nur lesend) abgefragt")
    if data.method not in ("snmp", "ping", "unifi"):
        raise HTTPException(400, "Methode muss snmp, ping oder unifi sein")
    if data.method == "unifi":
        with session() as db:
            ctrl = db.get(NetworkDevice, data.unifi_ctrl_id) if data.unifi_ctrl_id else None
            if not ctrl or ctrl.integration != "unifi":
                raise HTTPException(400, "UniFi-Controller wählen")
            if not data.unifi_mac or not any((x.get("mac") or "").lower() == data.unifi_mac.lower() for x in network.unifi_devices(ctrl)):
                raise HTTPException(400, "Gerät im UniFi-Controller nicht gefunden")
            taken = db.scalar(select(NetworkDevice).where(NetworkDevice.unifi_ctrl_id == ctrl.id,
                                                          NetworkDevice.unifi_mac == data.unifi_mac.lower(),
                                                          NetworkDevice.id != (d.id or 0)))
            if taken:
                raise HTTPException(400, f"Dieses UniFi-Gerät ist bereits als „{taken.name}“ angelegt")
        d.unifi_ctrl_id, d.unifi_mac = ctrl.id, data.unifi_mac.lower()
    else:
        d.unifi_ctrl_id = d.unifi_mac = None
    if data.kind not in catalog.kinds():
        raise HTTPException(400, "Unbekannter Gerätetyp")
    if data.version not in ("2c", "3"):
        raise HTTPException(400, "SNMP-Version muss 2c oder 3 sein")
    _check_v3(data.v3_auth, data.v3_priv)
    d.name, d.address, d.kind, d.method, d.port = data.name.strip(), data.address.strip(), data.kind, data.method, data.port
    d.credential_id = data.credential_id if data.method == "snmp" else None
    d.version, d.v3_user, d.v3_auth, d.v3_priv = data.version, data.v3_user, data.v3_auth, data.v3_priv
    d.tags, d.description = data.tags, data.description
    if data.probe_host_id:
        with session() as db:
            ph = db.get(Host, data.probe_host_id)
            if not ph or not ph.agent_token_hash:
                raise HTTPException(400, "Sonde: Host ohne Agent")
    d.probe_host_id = data.probe_host_id or None
    if data.integration in ("unifi", "proxmox") and data.host_id:
        with session() as db:
            owner = db.get(Host, data.host_id)
            if not owner:
                raise HTTPException(400, "Host nicht gefunden")
            # host only reachable through its agent: talk to the API through that agent
            if (owner.transport or "ssh") == "agent" and not d.probe_host_id:
                d.probe_host_id = owner.id
        d.host_id = data.host_id
    else:
        d.host_id = None
    d.interval = max(15 if data.method in ("ping", "unifi") else 30, min(data.interval, 3600))
    d.offline_delay = None if data.offline_delay is None else max(0, min(int(data.offline_delay), 1440))
    if data.integration not in (None, "", *network.INTEGRATIONS):
        raise HTTPException(400, "Unbekannte Integration")
    old_pve = (d.integration_config or {}) if d.integration == "proxmox" else {}
    d.integration = data.integration or None
    if data.integration == "sophos" and data.sophos_from_target:
        # take URL/user/password from the existing Sophos deploy target
        with session() as db:
            t = db.get(DeployTarget, data.sophos_from_target)
        if not t or t.type != "sophos":
            raise HTTPException(400, "Verteilziel nicht gefunden")
        data.sophos_url, data.sophos_user = t.config.get("url"), t.config.get("username")
        data.sophos_verify_tls = bool(t.config.get("verify_tls", False))
        data.api_password = decrypt_json(t.secrets).get("password")
    if data.integration == "proxmox" and data.pve_from_target:
        # reuse the API token of an existing Proxmox certificate deploy target
        with session() as db:
            t = db.get(DeployTarget, data.pve_from_target)
        if not t or t.type != "proxmox":
            raise HTTPException(400, "Verteilziel nicht gefunden")
        data.pve_url, data.pve_token_id = t.config.get("url"), t.config.get("token_id")
        data.pve_verify_tls = bool(t.config.get("verify_tls", False))
        data.pve_token_secret = decrypt_json(t.secrets).get("token_secret")
    if data.integration == "sophos":
        if not data.sophos_url or not data.sophos_url.startswith("https://"):
            raise HTTPException(400, "Sophos-URL muss mit https:// beginnen, z.B. https://192.168.250.254:4444")
        d.integration_config = {"url": data.sophos_url.rstrip("/"), "username": data.sophos_user or "",
                                "verify_tls": data.sophos_verify_tls}
    elif data.integration == "proxmox":
        if not data.pve_url or not data.pve_url.startswith("https://"):
            raise HTTPException(400, "Proxmox-URL muss mit https:// beginnen, z.B. https://192.168.1.10:8006")
        if not data.pve_token_id or "!" not in data.pve_token_id:
            raise HTTPException(400, "Token-ID im Format benutzer@realm!tokenname, z.B. monitoring@pve!itm")
        d.integration_config = {"url": data.pve_url.rstrip("/"), "token_id": data.pve_token_id.strip(),
                                "verify_tls": data.pve_verify_tls, **_cluster_config(old_pve, data)}
    elif data.integration == "unifi":
        if not data.unifi_url or not data.unifi_url.startswith(("https://", "http://")):
            raise HTTPException(400, "UniFi-URL z.B. https://192.168.1.1 (UniFi OS) oder https://controller:8443")
        d.integration_config = {"url": data.unifi_url.rstrip("/"), "site": (data.unifi_site or "").strip(),
                                "verify_tls": data.unifi_verify_tls}
    elif data.integration == "fritzbox":
        d.integration_config = {"user": (data.fritz_user or "").strip(), "tls": data.fritz_tls, "control": data.fritz_control}
    else:
        d.integration_config = {}
    if data.snmp_profile in ("fast", "gentle", "minimal"):
        d.integration_config = {**(d.integration_config or {}), "snmp_profile": data.snmp_profile}
    from ..services import snmp as _snmp
    if data.vendor in _snmp.VENDORS:
        d.integration_config = {**(d.integration_config or {}), "vendor": data.vendor}
    d.secrets = _merge_secrets(d.secrets, data)


@router.get("/meta")
def meta(_=Depends(current_user)):
    k = catalog.kinds()
    return {"kinds": {key: v["label"] for key, v in k.items()}, "icons": {key: v["icon"] for key, v in k.items()}}


@router.get("/devices")
def list_devices(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    q = tenancy.where(select(NetworkDevice).order_by(NetworkDevice.name), NetworkDevice, tenancy.selection(request, user))
    return [network.device_summary(d) for d in by_ip(db.scalars(q))]


@router.post("/devices")
async def create_device(data: DeviceIn, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = NetworkDevice()
    _apply(d, data)
    if data.customer_id is None and (data.host_id or data.probe_host_id):  # same customer as the host it belongs to
        data.customer_id = tenancy.of_host(data.host_id or data.probe_host_id)
    d.customer_id = tenancy.assign(request, user, data.customer_id)
    db.add(d)
    db.commit()
    audit(user, "netdev_created", d.name, f"{d.method} {d.address}")
    asyncio.create_task(network.poll(d.id))
    return network.device_summary(d)


async def _test_cluster(data: DeviceIn, device_id: int | None) -> dict:
    """Ask every node of the list: does it answer, and is it the same cluster?"""
    d = NetworkDevice(secrets=None)
    if device_id:
        with session() as db:
            d.secrets = _get(db, NetworkDevice, device_id).secrets
    _apply(d, data)

    async def one(v):
        host = urlparse(v.integration_config["url"]).hostname
        try:
            api = network.proxmox_api(await network._probe_view(v) if v.probe_host_id else v)
            async with api.client() as c:
                st = await asyncio.wait_for(api.get(c, "/cluster/status"), 20)
        except Exception as e:  # noqa: BLE001
            return host, None, str(e) or e.__class__.__name__
        return host, next((x.get("name") for x in st or [] if x.get("type") == "cluster"), None), None
    res = await asyncio.gather(*(one(v) for v in network.cluster_views(d)))
    names = {name for _, name, err in res if not err}
    bad = [f"{host}: {err}" for host, _, err in res if err]
    bad += [f"{host}: gehört zu keinem Cluster" for host, name, err in res if not err and not name]
    if len(names - {None}) > 1:
        bad.append("Die Nodes gehören zu verschiedenen Clustern: " + ", ".join(sorted(names - {None})))
    if bad:
        raise HTTPException(400, "Proxmox-Cluster: " + " · ".join(bad))
    return {"name": names.pop(), "descr": f"{len(res)} von {len(res)} Nodes erreichbar: " + ", ".join(h for h, _, _ in res)}


@router.post("/test")
async def test_device(data: DeviceIn, device_id: int | None = None, _=Depends(require("admin"))):
    """Test before saving (stored secrets are used when fields are left empty)."""
    if data.integration == "proxmox" and data.pve_cluster:
        return await _test_cluster(data, device_id)
    if data.probe_host_id:  # through a probe: run one complete poll
        d = NetworkDevice(secrets=None)
        if device_id:
            with session() as db:
                d.secrets = _get(db, NetworkDevice, device_id).secrets
        _apply(d, data)
        try:
            snap = await asyncio.wait_for(network._collect(d, {}), 120)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Über Sonde {network.probe.probe_name(data.probe_host_id)}: {e}")
        parts = []
        if snap.get("ping"):
            parts.append(f"Ping {snap['ping'].get('rtt_avg')} ms")
        if snap.get("system"):
            parts.append(f"SNMP: {snap['system'].get('name') or ''} {len(snap.get('ports') or [])} Ports")
        for k in ("sophos", "proxmox", "unifi", "fritzbox"):
            if snap.get(k):
                parts.append(f"{network.INTEGRATIONS[k]}-API: {snap[k].get('api_error') or 'ok'}")
        return {"name": f"über {network.probe.probe_name(data.probe_host_id)}", "descr": " · ".join(parts) or "erreichbar"}
    if data.integration == "sophos":
        d = NetworkDevice(secrets=None)
        if device_id:
            with session() as db:
                d.secrets = _get(db, NetworkDevice, device_id).secrets
        _apply(d, data)
        api = network.sophos_api(d)
        try:
            info = await asyncio.wait_for(sophos.collect_api(api), 90)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Sophos-API: {e}")
        base = ""
        try:
            base = (await test_device(data.model_copy(update={"integration": None}), device_id, None))["descr"]
        except HTTPException as e:
            base = f"⚠ {data.method.upper()}: {e.detail}"
        return {"name": info.get("hostname") or "Sophos", "descr": f"API {info.get('api_version')}: "
                f"{len(info['interfaces'])} Interfaces, {len(info['services'])} Dienste, "
                f"{info['counts']['firewall_rules']} Regeln · {base}"}
    if data.integration == "fritzbox":
        d = NetworkDevice(secrets=None)
        if device_id:
            with session() as db:
                d.secrets = _get(db, NetworkDevice, device_id).secrets
        _apply(d, data)
        try:
            info = await asyncio.wait_for(network.fritz_collect(d), 90)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"FRITZ!Box: {e}")
        w = info["wan"]
        return {"name": info.get("model") or "FRITZ!Box", "descr": (
            f"{info.get('model')} · FRITZ!OS {info.get('firmware')} · Internet {'verbunden' if w['connected'] else 'getrennt'}"
            f"{' (' + w['ipv4'] + ')' if w.get('ipv4') else ''} · {sum(1 for h in info['hosts'] if h['active'])} aktive Geräte")}
    if data.integration in ("proxmox", "unifi"):
        d = NetworkDevice(secrets=None)
        if device_id:
            with session() as db:
                d.secrets = _get(db, NetworkDevice, device_id).secrets
        _apply(d, data)
        try:
            if data.integration == "proxmox":
                info = await asyncio.wait_for(proxmox.collect(network.proxmox_api(d)), 90)
                g = info["guests"]
                descr = (f"PVE {info.get('version')}" + (f", Cluster {info['cluster']['name']}" if info.get("cluster") else "")
                         + f": {len(info['nodes'])} Node(s), {sum(1 for x in g if x['type'] == 'qemu')} VMs, "
                         f"{sum(1 for x in g if x['type'] == 'lxc')} Container, {len(info['storages'])} Storages")
                name = (info.get("cluster") or {}).get("name") or ", ".join(n["name"] for n in info["nodes"])
            else:
                info = await asyncio.wait_for(unifi.collect(network.unifi_api(d)), 90)
                descr = (f"Network {info.get('version')}, Site {info['site']['name']}: {len(info['devices'])} Geräte, "
                         f"{info['clients_total']} Clients")
                name = info["site"]["name"]
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"{network.INTEGRATIONS[data.integration]}: {e}")
        return {"name": name, "descr": descr}
    if data.method == "ping":
        try:
            r = await ping.ping(data.address, count=3, timeout=1.5)
        except OSError as e:
            raise HTTPException(400, str(e))
        if not r["received"]:
            raise HTTPException(400, f"Keine Antwort von {r['address']} (Gerät aus, ICMP gesperrt oder Firewall?)")
        return {"name": r["address"], "descr": f"{r['received']}/{r['sent']} Antworten, Ø {r['rtt_avg']} ms"}
    d = NetworkDevice(secrets=None)
    if device_id:
        with session() as db:
            d.secrets = _get(db, NetworkDevice, device_id).secrets
    _apply(d, data)
    sess = network.make_session(d, timeout=4)
    try:
        return await asyncio.wait_for(snmp.test(sess), 20)
    except Exception as e:  # noqa: BLE001
        msg = str(e) or e.__class__.__name__
        raise HTTPException(400, f"SNMP-Test fehlgeschlagen: {msg} – Adresse, Port 161/UDP, Community bzw. v3-Zugang "
                                 "und ACL auf dem Gerät prüfen")
    finally:
        sess.close()


@router.get("/devices/{did}")
def get_device(did: int, db: Session = Depends(get_db), _=Depends(current_user)):
    d = _get(db, NetworkDevice, did)
    snap = {k: v for k, v in (d.snapshot or {}).items() if k != "counters"}
    leader = network.cluster_leader(d, db)
    return {**network.device_summary(d), "port": d.port, "description": d.description, "interval": d.interval,
            "credential_id": d.credential_id, "v3_user": d.v3_user, "v3_auth": d.v3_auth, "v3_priv": d.v3_priv,
            "integration_config": d.integration_config or {}, "watched_names": (leader or d).watched_names or [],
            "secret_keys": sorted(decrypt_json(d.secrets).keys()), "watched_ports": d.watched_ports or [],
            "last_poll": d.last_poll, "snapshot": snap}


@router.put("/devices/{did}")
def update_device(did: int, data: DeviceIn, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _get(db, NetworkDevice, did)
    _apply(d, data)
    if "customer_id" in data.model_fields_set and data.customer_id != d.customer_id:
        d.customer_id = tenancy.assign(request, user, data.customer_id)
    db.commit()
    audit(user, "netdev_updated", d.name)
    return network.device_summary(d)


@router.delete("/devices/{did}")
def delete_device(did: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _get(db, NetworkDevice, did)
    from ..models import PortLink
    db.query(PortLink).filter(PortLink.target_type == "device", PortLink.target_id == did).delete()
    db.delete(d)
    db.commit()
    audit(user, "netdev_deleted", d.name)
    return {"ok": True}


@router.post("/devices/{did}/poll")
async def poll_device(did: int, _=Depends(require("operator"))):
    await network.poll(did)
    with session() as db:
        return get_device(did, db, None)


@router.get("/devices/{did}/metrics")
def device_metrics(did: int, hours: float = 6, port: int | None = None, db: Session = Depends(get_db),
                   _=Depends(current_user)):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    q = select(NetMetric).where(NetMetric.device_id == did, NetMetric.ts >= since)
    q = q.where(NetMetric.port_index == port) if port is not None else q.where(NetMetric.port_index.is_(None))
    rows = db.scalars(q.order_by(NetMetric.ts)).all()
    bucket = max(1, len(rows) // 400)
    out = []
    for i in range(0, len(rows), bucket):
        chunk = rows[i:i + bucket]

        def avg(attr, agg=None):
            vals = [getattr(r, attr) for r in chunk if getattr(r, attr) is not None]
            if not vals:
                return None
            return round(agg(vals) if agg else sum(vals) / len(vals), 2)
        out.append({"ts": chunk[-1].ts, "in_rate": avg("in_rate"), "out_rate": avg("out_rate"),
                    "ports_up": avg("ports_up", min), "errors": avg("errors", sum), "rtt": avg("rtt"),
                    "loss": avg("loss", max), "cpu": avg("cpu"), "mem": avg("mem"),
                    "ups_charge": avg("ups_charge", min), "ups_load": avg("ups_load", max),
                    "ups_runtime": avg("ups_runtime", min), "ups_input_v": avg("ups_input_v")})
    return out


@router.post("/unifi-sites")
async def unifi_sites(data: DeviceIn, device_id: int | None = None, _=Depends(require("admin"))):
    """List the sites of a UniFi console (for the site selection before saving)."""
    key = data.unifi_api_key
    if not key and device_id:
        with session() as db:
            key = decrypt_json(_get(db, NetworkDevice, device_id).secrets).get("unifi_api_key")
    if not data.unifi_url or not key:
        raise HTTPException(400, "URL und API-Key angeben")
    try:
        return await unifi.Api(data.unifi_url, key, verify_tls=data.unifi_verify_tls).sites()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"UniFi: {e}")


@router.get("/proxmox-targets")
def proxmox_targets(db: Session = Depends(get_db), _=Depends(require("admin"))):
    return [{"id": t.id, "name": t.name, "url": t.config.get("url"), "token_id": t.config.get("token_id")}
            for t in db.scalars(select(DeployTarget).where(DeployTarget.type == "proxmox"))]


class GuestActionIn(BaseModel):
    node: str
    type: str
    vmid: int
    action: str


@router.post("/devices/{did}/proxmox/action")
async def proxmox_action(did: int, data: GuestActionIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, NetworkDevice, did)
    try:
        api = await network.proxmox_live_api(d)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Proxmox: {e}")
    if not api:
        raise HTTPException(400, "Keine Proxmox-Integration")
    guests = (((d.snapshot or {}).get("proxmox") or {}).get("api") or {}).get("guests", [])
    g = next((x for x in guests if x["vmid"] == data.vmid and x["node"] == data.node and x["type"] == data.type), None)
    if not g:
        raise HTTPException(404, "VM/Container nicht gefunden")
    audit(user, f"proxmox_{data.action}", f"{d.name}/{data.node}/{data.vmid} {g['name']}")
    try:
        upid = await proxmox.guest_action(api, data.node, data.type, data.vmid, data.action)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Proxmox: {e}")
    asyncio.create_task(_repoll_later(did))
    return {"ok": True, "task": upid}


class FritzActionIn(BaseModel):
    action: str
    wlan: str | None = None
    enable: bool | None = None
    mac: str | None = None
    ain: str | None = None
    state: str | None = None


FRITZ_ADMIN_ACTIONS = {"reboot", "update"}


@router.post("/devices/{did}/fritzbox/action")
async def fritzbox_action(did: int, data: FritzActionIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    from ..security import ROLES
    d = _get(db, NetworkDevice, did)
    if d.integration != "fritzbox":
        raise HTTPException(400, "Keine FRITZ!Box-Integration")
    if not (d.integration_config or {}).get("control"):
        raise HTTPException(403, "Steuerung ist für diese FRITZ!Box nicht freigegeben (Gerät bearbeiten → „Steuerung erlauben“)")
    if data.action in FRITZ_ADMIN_ACTIONS and ROLES.get(user.role, -1) < ROLES["admin"]:
        raise HTTPException(403, "Neustart und FRITZ!OS-Update nur für Administratoren")
    api = ((d.snapshot or {}).get("fritzbox") or {}).get("api") or {}
    detail = data.action
    if data.wlan:
        w = next((x for x in api.get("wlans", []) if x["id"] == data.wlan), None)
        detail += f" {w['ssid'] if w else data.wlan}{'' if data.enable is None else ' an' if data.enable else ' aus'}"
    if data.mac:
        detail += f" {data.mac}"
    if data.ain:
        detail += f" {data.ain} {data.state}"
    audit(user, "fritzbox_action", d.name, detail)
    try:
        msg = await asyncio.wait_for(network.fritz_action(d, data.action, wlan=data.wlan, enable=data.enable, mac=data.mac,
                                                          ain=data.ain, state=data.state), 60)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"FRITZ!Box: {e}")
    if data.action not in ("reboot", "update"):
        asyncio.create_task(_repoll_later(did))
    return {"ok": True, "message": msg}


@router.get("/unifi-devices")
def unifi_device_list(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    """UniFi controllers with their devices and – if already present – the matching network device."""
    linked = {(d.unifi_ctrl_id, d.unifi_mac): {"id": d.id, "name": d.name}
              for d in db.scalars(select(NetworkDevice).where(NetworkDevice.unifi_ctrl_id.is_not(None)))}
    out = []
    scope = tenancy.selection(request, user)
    for c in db.scalars(select(NetworkDevice).where(NetworkDevice.integration == "unifi").order_by(NetworkDevice.name)):
        if not tenancy.visible(c.customer_id, scope):
            continue
        devs = [{"mac": (x.get("mac") or "").lower(), "name": x.get("name"), "model": x.get("model"), "ip": x.get("ip"),
                 "online": x.get("online"), "kind": network.unifi_kind(x.get("features")),
                 "linked": linked.get((c.id, (x.get("mac") or "").lower()))}
                for x in by_ip(network.unifi_devices(c), addr=lambda x: x.get("ip"), name=lambda x: x.get("name"))]
        out.append({"id": c.id, "name": c.name, "host_id": c.host_id, "devices": devs})
    return out


class UnifiImportIn(BaseModel):
    ctrl_id: int
    macs: list[str]


@router.post("/unifi-import")
async def unifi_import(data: UnifiImportIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Create network devices for UniFi devices (status/ports via the controller, no own polling traffic)."""
    ctrl = _get(db, NetworkDevice, data.ctrl_id)
    if ctrl.integration != "unifi":
        raise HTTPException(400, "Kein UniFi-Controller")
    devs = {(x.get("mac") or "").lower(): x for x in network.unifi_devices(ctrl)}
    exist = {d.unifi_mac for d in db.scalars(select(NetworkDevice).where(NetworkDevice.unifi_ctrl_id == ctrl.id))}
    created = []
    for mac in {m.lower() for m in data.macs}:
        x = devs.get(mac)
        if not x or mac in exist:
            continue
        nd = NetworkDevice(name=x.get("name") or mac, address=x.get("ip") or "", kind=network.unifi_kind(x.get("features")),
                           method="unifi", interval=60, unifi_ctrl_id=ctrl.id, unifi_mac=mac, tags=list(ctrl.tags or []),
                           customer_id=ctrl.customer_id,
                           description=f"{x.get('model') or 'UniFi'} – verwaltet von {ctrl.name}", integration_config={})
        db.add(nd)
        db.flush()
        created.append((nd.id, nd.name, mac))
    db.commit()
    for i, name, mac in created:  # audit after commit (its own session must not wait for our write lock)
        audit(user, "netdev_created", name, f"unifi {mac} via {ctrl.name}")
        asyncio.create_task(network.poll(i))
    return {"created": len(created)}


@router.get("/snmp-vendors")
def snmp_vendors(_=Depends(current_user)):
    from ..services import snmp
    return sorted(({"id": k, "name": v["name"], "profile": v["profile"]} for k, v in snmp.VENDORS.items()
                   if k not in (2604, 8072)), key=lambda v: v["name"].lower())


class PauseIn(BaseModel):
    paused: bool


@router.put("/devices/{did}/pause")
def pause_device(did: int, data: PauseIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, NetworkDevice, did)
    d.paused = data.paused or None
    db.commit()
    audit(user, "netdev_paused" if data.paused else "netdev_resumed", d.name)
    return network.device_summary(d)


class SnmpReleaseIn(BaseModel):
    profile: str = "minimal"


@router.post("/devices/{did}/snmp-release")
def snmp_release(did: int, data: SnmpReleaseIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Lift the SNMP emergency stop – by default with the minimal profile."""
    from ..services import snmp
    d = _get(db, NetworkDevice, did)
    if data.profile not in snmp.PROFILES:
        raise HTTPException(400, "Unbekanntes Profil")
    d.snmp_blocked = None
    d.integration_config = {**(d.integration_config or {}), "snmp_profile": data.profile}
    d.snapshot = {**(d.snapshot or {}), "snmp_silent": 0}
    db.commit()
    audit(user, "snmp_released", d.name, data.profile)
    return network.device_summary(d)


async def _repoll_later(did: int):
    await asyncio.sleep(4)
    await network.poll(did)


@router.get("/sophos-targets")
def sophos_targets(db: Session = Depends(get_db), _=Depends(require("admin"))):
    """Sophos deploy targets whose API access can be reused for monitoring."""
    return [{"id": t.id, "name": t.name, "url": t.config.get("url"), "username": t.config.get("username")}
            for t in db.scalars(select(DeployTarget).where(DeployTarget.type == "sophos"))]


class WatchNamesIn(BaseModel):
    names: list[str]


@router.put("/devices/{did}/watch-names")
async def set_watch_names(did: int, data: WatchNamesIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, NetworkDevice, did)
    for x in network.cluster_group(d, db):  # same list for all entries of a Proxmox cluster
        x.watched_names = sorted(set(data.names))
    db.commit()
    audit(user, "netdev_watch", d.name, ", ".join(d.watched_names))
    from ..services.alerts import evaluate_device
    leader = network.cluster_leader(d, db)
    await evaluate_device(leader.id if leader else did)
    return {"watched_names": d.watched_names}


class WatchIn(BaseModel):
    ports: list[int]


@router.put("/devices/{did}/watch")
async def set_watch(did: int, data: WatchIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, NetworkDevice, did)
    d.watched_ports = sorted(set(data.ports))
    db.commit()
    audit(user, "netdev_watch", d.name, ", ".join(map(str, d.watched_ports)))
    from ..services.alerts import evaluate_device
    await evaluate_device(did)
    return {"watched_ports": d.watched_ports}


@router.get("/mac/{mac}")
def find_mac(mac: str, request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    """Search a MAC (or part of it) across all devices (of the selected customer)."""
    needle = mac.lower().replace("-", ":").replace(".", "")
    out = []
    for d in db.scalars(tenancy.where(select(NetworkDevice), NetworkDevice, tenancy.selection(request, user))):
        ports = {p["index"]: p for p in (d.snapshot or {}).get("ports", [])}
        for row in (d.snapshot or {}).get("macs", []):
            if needle in row["mac"] or needle.replace(":", "") in row["mac"].replace(":", ""):
                p = ports.get(row["port"], {})
                out.append({"device_id": d.id, "device": d.name, "mac": row["mac"], "vlan": row["vlan"],
                            "port": p.get("name") or row["port"], "port_index": row["port"], "alias": p.get("alias"),
                            "macs_on_port": p.get("macs")})
    return out[:200]
