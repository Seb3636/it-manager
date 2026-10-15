"""Customers (tenants): list with status counts, create/edit/delete, bulk assignment of objects."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AlertEvent, Certificate, Customer, Document, EnrollToken, Host, NetworkDevice, User
from ..security import audit, current_user, require
from ..services import tenancy

router = APIRouter(prefix="/api/customers", tags=["customers"])
MODELS = {"hosts": Host, "devices": NetworkDevice, "certs": Certificate, "tokens": EnrollToken, "docs": Document}


class CustomerIn(BaseModel):
    name: str
    short: str | None = None
    color: str | None = None
    notes: str | None = None
    own: bool = False
    proxy_client_id: int | None = None


def customer_dict(c: Customer, counts: dict | None = None) -> dict:
    return {"id": c.id, "name": c.name, "short": c.short, "color": c.color, "notes": c.notes, "own": c.own,
            "proxy_client_id": c.proxy_client_id,
            **({"counts": counts} if counts is not None else {})}


@router.get("")
def list_customers(db: Session = Depends(get_db), user=Depends(current_user)):
    allow = tenancy.allowed(user)
    hosts = db.scalars(select(Host)).all()
    devs = db.scalars(select(NetworkDevice)).all()
    certs = db.scalars(select(Certificate)).all()
    docs: dict[int | None, int] = {}
    for cid in db.scalars(select(Document.customer_id)):
        docs[cid] = docs.get(cid, 0) + 1
    alerts: dict[int | None, int] = {}
    for e in db.scalars(select(AlertEvent).where(AlertEvent.resolved.is_(None))):
        cid = tenancy.of_key(e.key)
        alerts[cid] = alerts.get(cid, 0) + 1
    out = []
    for c in db.scalars(select(Customer).order_by(Customer.own.desc(), Customer.name)):
        if allow is not None and c.id not in allow:
            continue
        hs = [h for h in hosts if h.customer_id == c.id]
        ds = [d for d in devs if d.customer_id == c.id and not d.host_id]
        out.append(customer_dict(c, {
            "hosts": len(hs), "hosts_offline": sum(1 for h in hs if h.status == "offline"),
            "devices": len(ds), "devices_offline": sum(1 for d in ds if d.status == "offline" and not d.paused),
            "certs": sum(1 for x in certs if x.customer_id == c.id), "docs": docs.get(c.id, 0), "alerts": alerts.get(c.id, 0)}))
    if allow is None:
        unassigned = {"hosts": sum(1 for h in hosts if not h.customer_id),
                      "devices": sum(1 for d in devs if not d.customer_id and not d.host_id),
                      "certs": sum(1 for x in certs if not x.customer_id)}
        if any(unassigned.values()):
            out.append({"id": 0, "name": "Ohne Kunde", "unassigned": True, "counts": unassigned})
    return out


def _validate(db: Session, data: CustomerIn, cid: int | None = None) -> CustomerIn:
    data.name = data.name.strip()
    if not data.name:
        raise HTTPException(400, "Name fehlt")
    other = db.scalar(select(Customer).where(Customer.name == data.name))
    if other and other.id != cid:
        raise HTTPException(400, "Ein Kunde mit diesem Namen existiert bereits")
    data.short = (data.short or "").strip()[:16] or None
    return data


def _single_own(db: Session, c: Customer):
    if c.own:
        for o in db.scalars(select(Customer).where(Customer.own, Customer.id != c.id)):
            o.own = False


@router.post("")
def create_customer(data: CustomerIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _validate(db, data)
    c = Customer(**data.model_dump())
    db.add(c)
    db.flush()
    _single_own(db, c)
    db.commit()
    audit(user, "customer_created", c.name)
    return customer_dict(c)


@router.put("/{cid}")
def update_customer(cid: int, data: CustomerIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = db.get(Customer, cid)
    if not c:
        raise HTTPException(404)
    _validate(db, data, cid)
    if data.proxy_client_id is not None:
        from ..models import Host
        h = db.get(Host, data.proxy_client_id)
        if not h or h.customer_id != cid:
            raise HTTPException(400, "Standard-Client gehört nicht zu diesem Kunden")
    for k, v in data.model_dump().items():
        setattr(c, k, v)
    _single_own(db, c)
    db.commit()
    audit(user, "customer_updated", c.name)
    return customer_dict(c)


@router.delete("/{cid}")
def delete_customer(cid: int, move_to: int | None = None, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Delete a customer; its objects move to another customer (move_to) – without one only if it is empty."""
    c = db.get(Customer, cid)
    if not c:
        raise HTTPException(404)
    if move_to is not None and (move_to == cid or not db.get(Customer, move_to)):
        raise HTTPException(400, "Ungültiger Ziel-Kunde")
    used = {k: db.scalars(select(m).where(m.customer_id == cid)).all() for k, m in MODELS.items()}
    if any(used.values()) and move_to is None:
        n = sum(len(v) for v in used.values())
        raise HTTPException(400, f"Dem Kunden sind noch {n} Objekte zugeordnet – bitte einen Ziel-Kunden wählen")
    for objs in used.values():
        for o in objs:
            o.customer_id = move_to
    for u in db.scalars(select(User)):
        if cid in (u.customers or []):
            u.customers = [i for i in u.customers if i != cid] or ([move_to] if move_to else [-1])  # never widen access
    db.delete(c)
    db.commit()
    tenancy.refresh()
    audit(user, "customer_deleted", c.name, f"Objekte → {move_to}" if move_to else None)
    return {"ok": True}


class AssignIn(BaseModel):
    hosts: list[int] = []
    devices: list[int] = []
    certs: list[int] = []


@router.post("/{cid}/assign")
def assign(cid: int, data: AssignIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Move objects to this customer (devices of a host follow the host)."""
    c = db.get(Customer, cid)
    if not c:
        raise HTTPException(404)
    n = 0
    for key, ids in (("hosts", data.hosts), ("devices", data.devices), ("certs", data.certs)):
        for o in db.scalars(select(MODELS[key]).where(MODELS[key].id.in_(ids or [-1]))):
            o.customer_id = cid
            n += 1
            if key == "hosts":  # API devices shown at the host (Proxmox …)
                for d in db.scalars(select(NetworkDevice).where(NetworkDevice.host_id == o.id)):
                    d.customer_id = cid
    db.commit()
    audit(user, "customer_assigned", c.name, f"{n} Objekte")
    return {"ok": True, "count": n}


def migrate_from_tags():
    """One-time: customers from tags that name a customer, everything else to the own company."""
    from ..security import get_setting, set_setting
    from ..db import session
    if get_setting("customers_migrated"):
        return
    with session() as db:
        if db.scalar(select(Customer)):
            set_setting("customers_migrated", True)
            return
        # tags used on enroll tokens of other companies: those are customers (e.g. "Elektro-Hansen", "Karst-IT")
        known = {"elektro-hansen": "Elektro-Hansen", "karst-it": "Karst-IT"}
        own = Customer(name="Eigene Firma", own=True)  # renamed in the UI
        db.add(own)
        made: dict[str, Customer] = {}
        for low, name in known.items():
            made[low] = Customer(name=name)
            db.add(made[low])
        db.flush()

        def pick(tags):
            for t in tags or []:
                if (t or "").lower() in made:
                    return made[t.lower()].id
            return None

        hosts = db.scalars(select(Host)).all()
        for h in hosts:
            h.customer_id = pick(h.tags) or own.id
        host_cust = {h.id: h.customer_id for h in hosts}
        for d in db.scalars(select(NetworkDevice)):
            d.customer_id = pick(d.tags) or (host_cust.get(d.host_id) if d.host_id else None) or own.id
        for t in db.scalars(select(EnrollToken)):
            t.customer_id = pick(t.tags) or own.id
        for c in db.scalars(select(Certificate)):
            c.customer_id = own.id
        # customers nobody uses are not kept
        for low, cust in made.items():
            if not any(h.customer_id == cust.id for h in hosts) and \
                    not db.scalar(select(NetworkDevice).where(NetworkDevice.customer_id == cust.id)):
                db.delete(cust)
        db.commit()
    set_setting("customers_migrated", True)
