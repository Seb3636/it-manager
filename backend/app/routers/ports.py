"""Port mapping: which host/device is connected to which switch or firewall port – visible on both sides."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..iputil import by_ip
from ..models import Host, NetworkDevice, PortLink
from ..security import audit, current_user, require
from ..services import tenancy

router = APIRouter(prefix="/api", tags=["ports"])


class LinkIn(BaseModel):
    port: str
    target_type: str  # host | device | other
    target_id: int | None = None
    target_port: str | None = None
    label: str | None = None


def _port_info(dev: NetworkDevice | None, port: str | None) -> dict | None:
    """Live state of a port from the device's last poll (SNMP ports or Sophos interfaces)."""
    if not dev or not port:
        return None
    snap = dev.snapshot or {}
    for p in snap.get("ports") or []:
        if p.get("name") == port:
            return {"oper": p.get("oper"), "admin": p.get("admin"), "speed": p.get("speed"), "pvid": p.get("pvid"),
                    "tagged": p.get("tagged") or [], "alias": p.get("alias"), "poe": p.get("poe")}
    for i in (((snap.get("sophos") or {}).get("api") or {}).get("interfaces") or []):
        if port in (i.get("hardware"), i.get("name")):
            return {"oper": "up" if i.get("connected") else "down", "speed": None, "alias": i.get("name"),
                    "zone": i.get("zone"), "ip": i.get("ip")}
    return None


def _target(db, link: PortLink) -> dict | None:
    if link.target_type == "host":
        h = db.get(Host, link.target_id) if link.target_id else None
        return {"type": "host", "id": h.id, "name": h.name, "link": f"/hosts/{h.id}", "status": h.status,
                "port": link.target_port} if h else None
    if link.target_type == "device":
        d = db.get(NetworkDevice, link.target_id) if link.target_id else None
        return {"type": "device", "id": d.id, "name": d.name, "link": f"/network/{d.id}", "status": d.status,
                "kind": d.kind, "port": link.target_port} if d else None
    return {"type": "other", "name": link.label or "–"}


def _covers(device_id: int, port: str):
    """Links that occupy this port – recorded on this device or as the remote end of another device's link."""
    return or_(and_(PortLink.device_id == device_id, PortLink.port == port),
               and_(PortLink.target_type == "device", PortLink.target_id == device_id, PortLink.target_port == port))


@router.get("/network/devices/{did}/links")
def device_links(did: int, db: Session = Depends(get_db), _=Depends(current_user)):
    """Port -> what is connected (both directions), plus where this device itself is plugged in."""
    ports = {}
    for l in db.scalars(select(PortLink).where(PortLink.device_id == did)).all():
        t = _target(db, l)
        if t:
            ports[l.port] = {"id": l.id, "target": t, "label": l.label}
    uplinks = []
    for l in db.scalars(select(PortLink).where(PortLink.target_type == "device", PortLink.target_id == did)).all():
        other = db.get(NetworkDevice, l.device_id)
        if not other:
            continue
        info = {"id": l.id, "device": {"id": other.id, "name": other.name, "link": f"/network/{other.id}",
                                       "kind": other.kind, "status": other.status},
                "port": l.port, "port_info": _port_info(other, l.port), "local_port": l.target_port, "label": l.label}
        uplinks.append(info)
        if l.target_port:  # remote end shows up in this device's port list too
            ports.setdefault(l.target_port, {"id": l.id, "label": l.label, "remote": True, "target": {
                "type": "device", "id": other.id, "name": other.name, "link": f"/network/{other.id}",
                "status": other.status, "kind": other.kind, "port": l.port}})
    return {"ports": ports, "connected_to": uplinks}


@router.put("/network/devices/{did}/links")
def set_link(did: int, data: LinkIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    dev = db.get(NetworkDevice, did)
    if not dev:
        raise HTTPException(404)
    port = data.port.strip()
    if not port:
        raise HTTPException(400, "Port fehlt")
    if data.target_type not in ("host", "device", "other"):
        raise HTTPException(400, "Ungültiger Typ")
    if data.target_type == "host" and not db.get(Host, data.target_id or 0):
        raise HTTPException(400, "Host nicht gefunden")
    if data.target_type == "device":
        if not db.get(NetworkDevice, data.target_id or 0):
            raise HTTPException(400, "Gerät nicht gefunden")
        if data.target_id == did:
            raise HTTPException(400, "Ein Gerät kann nicht mit sich selbst verbunden werden")
    if data.target_type == "other" and not (data.label or "").strip():
        raise HTTPException(400, "Beschreibung fehlt")
    # device: port on the other device (uplink); host: its network interface, e.g. eno1 (documentation only)
    target_port = (data.target_port or "").strip() or None if data.target_type in ("device", "host") else None
    # a port holds one cable: drop whatever occupied this port (and the target port on the other side)
    for l in db.scalars(select(PortLink).where(_covers(did, port))).all():
        db.delete(l)
    if target_port and data.target_type == "device":
        for l in db.scalars(select(PortLink).where(_covers(data.target_id, target_port))).all():
            db.delete(l)
    db.add(PortLink(device_id=did, port=port, target_type=data.target_type,
                    target_id=data.target_id if data.target_type != "other" else None, target_port=target_port,
                    label=(data.label or "").strip() or None))
    db.commit()
    audit(user, "port_link_set", f"{dev.name}:{port}", detail=f"{data.target_type} {data.target_id or data.label}")
    return device_links(did, db)


@router.delete("/network/devices/{did}/links")
def delete_link(did: int, port: str, db: Session = Depends(get_db), user=Depends(require("operator"))):
    for l in db.scalars(select(PortLink).where(_covers(did, port))).all():
        db.delete(l)
    db.commit()
    audit(user, "port_link_deleted", f"{did}:{port}")
    return device_links(did, db)


@router.get("/hosts/{hid}/links")
def host_links(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    out = []
    for l in db.scalars(select(PortLink).where(PortLink.target_type == "host", PortLink.target_id == hid)).all():
        d = db.get(NetworkDevice, l.device_id)
        if d:
            out.append({"id": l.id, "device": {"id": d.id, "name": d.name, "link": f"/network/{d.id}", "kind": d.kind,
                                               "status": d.status},
                        "port": l.port, "port_info": _port_info(d, l.port), "nic": l.target_port, "label": l.label})
    return out


def _coerce_nics(snap: dict) -> list[dict]:
    """Normalise the agent's nics field (PowerShell's JSON unrolls single-element arrays to scalars)."""
    nics = snap.get("nics")
    if isinstance(nics, dict):
        nics = [nics]
    if not isinstance(nics, list):
        return []
    out = []
    for n in nics:
        if not isinstance(n, dict):
            continue
        ips = n.get("ips")
        ips = [ips] if isinstance(ips, str) else (ips if isinstance(ips, list) else [])
        out.append({**n, "ips": [i for i in ips if i], "mac": (n.get("mac") or "").lower()})
    return out


@router.get("/hosts/{hid}/nics")
def host_nics(hid: int, request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    """Physical adapters of the host with their IPs and the switch port each is plugged into
    (documented cabling first, otherwise auto-detected via the switches' MAC tables)."""
    host = db.get(Host, hid)
    if not host:
        raise HTTPException(404)
    nics = _coerce_nics(host.snapshot or {})
    scope = tenancy.selection(request, user)
    devices = [d for d in db.scalars(select(NetworkDevice)).all() if tenancy.visible(d.customer_id, scope)]
    # mac -> [(device, port)] from every switch's forwarding table
    index: dict[str, list] = {}
    for d in devices:
        snap = d.snapshot or {}
        pmap = {p.get("index"): p for p in (snap.get("ports") or []) if p.get("index") is not None}
        for row in snap.get("macs") or []:
            p = pmap.get(row.get("port"))
            if p and row.get("mac"):
                index.setdefault(row["mac"].lower(), []).append((d, p))
    # documented host -> switch port links, keyed by the recorded NIC name
    doc: dict[str, list] = {}
    for l in db.scalars(select(PortLink).where(PortLink.target_type == "host", PortLink.target_id == hid)).all():
        d = db.get(NetworkDevice, l.device_id)
        if d:
            doc.setdefault((l.target_port or "").strip().lower(), []).append((l, d))

    def sw_dict(d, port, via, mac_count=None):
        return {"device_id": d.id, "device_name": d.name, "device_link": f"/network/{d.id}", "status": d.status,
                "kind": d.kind, "port": port, "port_info": _port_info(d, port), "mac_count": mac_count, "via": via}

    out = []
    for nic in nics:
        sw = None
        key = (nic.get("name") or "").strip().lower()
        if key and key in doc:
            l, d = doc[key][0]
            sw = sw_dict(d, l.port, "doc")
        if not sw and nic.get("mac") and nic["mac"] in index:
            # the port with the fewest MACs is the most likely access (edge) port, not an uplink/trunk
            d, p = sorted(index[nic["mac"]], key=lambda t: (t[1].get("macs") if t[1].get("macs") is not None else 1 << 30))[0]
            sw = sw_dict(d, p.get("name"), "mac", p.get("macs"))
        out.append({**nic, "switch": sw})
    return out


@router.get("/port-links/candidates")
def candidates(request: Request, customer: int | None = None, db: Session = Depends(get_db), user=Depends(current_user)):
    """Everything that can be connected: hosts and devices (with their port names for uplinks) – of one customer:
    the customer of the object being edited, else the one selected in the UI."""
    allow = tenancy.allowed(user)
    scope = ({customer} if allow is None else {customer} & allow) if customer else tenancy.selection(request, user)
    devs = []
    all_devs = by_ip(db.scalars(select(NetworkDevice)).all())
    names_by_id = {d.id: d.name for d in all_devs}
    hosts_by_id = {h.id: h.name for h in db.scalars(select(Host)).all()}
    taken: dict[tuple[int, str], str] = {}  # (device, port) -> what is connected there
    for l in db.scalars(select(PortLink)).all():
        other = hosts_by_id.get(l.target_id) if l.target_type == "host" else names_by_id.get(l.target_id) \
            if l.target_type == "device" else (l.label or "belegt")
        taken[(l.device_id, l.port)] = other or "belegt"
        if l.target_type == "device" and l.target_port:
            taken[(l.target_id, l.target_port)] = names_by_id.get(l.device_id, "belegt")
    for d in all_devs:
        if not tenancy.visible(d.customer_id, scope):
            continue
        snap = d.snapshot or {}
        state: dict[str, dict] = {}
        for p in snap.get("ports") or []:
            if p.get("physical") and p.get("name"):
                state.setdefault(p["name"], {"up": p.get("oper") == "up", "speed": p.get("speed"), "poe": p.get("poe"),
                                             "alias": p.get("alias") or None, "admin_down": p.get("admin") == "down"})
        for i in (((snap.get("sophos") or {}).get("api") or {}).get("interfaces") or []):
            if i.get("type") in ("Port", "LAG"):
                state.setdefault(i.get("hardware") or i.get("name"), {"up": bool(i.get("connected")), "speed": i.get("speed"),
                                                                       "alias": i.get("name"), "poe": None, "admin_down": False})
        for name, st in state.items():
            st["taken"] = taken.get((d.id, name))
        devs.append({"id": d.id, "name": d.name, "kind": d.kind, "address": d.address,
                     "sys_name": (snap.get("system") or {}).get("name"), "ports": [n for n in state if n], "port_state": state})
    hosts = [{"id": h.id, "name": h.name, "address": h.address} for h in by_ip(db.scalars(select(Host)).all())
             if tenancy.visible(h.customer_id, scope)]
    return {"hosts": hosts, "devices": devs}
