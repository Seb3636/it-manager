"""Lists & types: device types and tags (display-only master data)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AlertRule, Host, HostCheck, Job, MailRoute, NetworkDevice
from ..security import audit, current_user, require
from ..services import catalog

router = APIRouter(prefix="/api/catalog", tags=["catalog"])
TAGGED = {"hosts": Host, "devices": NetworkDevice, "checks": HostCheck, "rules": AlertRule, "routes": MailRoute, "jobs": Job}


class KindIn(BaseModel):
    label: str
    icon: str = "●"


class TagIn(BaseModel):
    name: str
    color: str = ""
    description: str = ""


def _tag_usage(db) -> dict[str, dict]:
    use: dict[str, dict] = {}
    for key, model in TAGGED.items():
        for obj in db.scalars(select(model)).all():
            for t in obj.tags or []:
                use.setdefault(t, {k: 0 for k in TAGGED})[key] += 1
    return use


@router.get("/public")
def public(_=Depends(current_user)):
    """For display everywhere: icons/labels of device types and tag colours."""
    return {"kinds": catalog.kinds(), "tags": catalog.tag_meta()}


@router.get("")
def overview(db: Session = Depends(get_db), _=Depends(require("admin"))):
    counts: dict[str, int] = {}
    for d in db.scalars(select(NetworkDevice)).all():
        counts[d.kind] = counts.get(d.kind, 0) + 1
    kinds = [{"key": k, **v, "count": counts.get(k, 0)} for k, v in catalog.kinds().items()]
    meta, use = catalog.tag_meta(), _tag_usage(db)
    names = sorted(set(meta) | set(use), key=str.lower)
    tags = [{"name": n, "color": (meta.get(n) or {}).get("color", ""), "description": (meta.get(n) or {}).get("description", ""),
             "usage": use.get(n, {k: 0 for k in TAGGED}), "total": sum(use.get(n, {}).values())} for n in names]
    return {"kinds": kinds, "tags": tags, "colors": catalog.TAG_COLORS}


# ------------------------------------------------------------------ device types
@router.post("/kinds")
def add_kind(data: KindIn, user=Depends(require("admin"))):
    if not data.label.strip():
        raise HTTPException(400, "Name fehlt")
    existing = catalog.kinds()
    if any(v["label"].lower() == data.label.strip().lower() for v in existing.values()):
        raise HTTPException(400, "Diesen Gerätetyp gibt es schon")
    key, base, i = catalog.slug(data.label), catalog.slug(data.label), 2
    while key in existing:
        key, i = f"{base[:13]}_{i}", i + 1
    catalog.save_kind(key, data.label, data.icon)
    audit(user, "kind_created", data.label)
    return {"key": key}


@router.put("/kinds/{key}")
def edit_kind(key: str, data: KindIn, user=Depends(require("admin"))):
    if key not in catalog.kinds():
        raise HTTPException(404)
    if not data.label.strip():
        raise HTTPException(400, "Name fehlt")
    catalog.save_kind(key, data.label, data.icon)
    audit(user, "kind_updated", key, detail=data.label)
    return {"ok": True}


@router.delete("/kinds/{key}")
def remove_kind(key: str, replace: str = "other", db: Session = Depends(get_db), user=Depends(require("admin"))):
    kinds = catalog.kinds()
    if key not in kinds:
        raise HTTPException(404)
    if kinds[key]["builtin"]:
        # built-ins can't be removed – deleting only resets label/icon
        catalog.delete_kind(key)
        return {"ok": True, "reset": True}
    if replace not in kinds or replace == key:
        raise HTTPException(400, "Ersatztyp ungültig")
    moved = 0
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.kind == key)).all():
        d.kind, moved = replace, moved + 1
    db.commit()
    catalog.delete_kind(key)
    audit(user, "kind_deleted", kinds[key]["label"], detail=f"{moved} Geräte → {replace}")
    return {"ok": True, "moved": moved}


# ------------------------------------------------------------------ tags
def _rewrite_tags(db, fn) -> int:
    changed = 0
    for model in TAGGED.values():
        for obj in db.scalars(select(model)).all():
            new = fn(list(obj.tags or []))
            if new != (obj.tags or []):
                obj.tags, changed = new, changed + 1
    db.commit()
    return changed


@router.post("/tags")
def add_tag(data: TagIn, user=Depends(require("admin"))):
    name = data.name.strip()
    if not name:
        raise HTTPException(400, "Name fehlt")
    meta = catalog.tag_meta()
    meta[name] = {"color": data.color, "description": data.description.strip()}
    catalog.set_tag_meta(meta)
    audit(user, "tag_created", name)
    return {"ok": True}


@router.put("/tags/{name}")
def edit_tag(name: str, data: TagIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    new = data.name.strip()
    if not new:
        raise HTTPException(400, "Name fehlt")
    meta = catalog.tag_meta()
    info = {"color": data.color, "description": data.description.strip()}
    changed = 0
    if new != name:  # rename – or merge, if the new name already exists
        changed = _rewrite_tags(db, lambda tags: list(dict.fromkeys(new if t == name else t for t in tags)))
        meta.pop(name, None)
        audit(user, "tag_renamed", name, detail=f"→ {new}, {changed} Einträge")
    meta[new] = info
    catalog.set_tag_meta(meta)
    return {"ok": True, "changed": changed}


@router.delete("/tags/{name}")
def delete_tag(name: str, db: Session = Depends(get_db), user=Depends(require("admin"))):
    changed = _rewrite_tags(db, lambda tags: [t for t in tags if t != name])
    meta = catalog.tag_meta()
    meta.pop(name, None)
    catalog.set_tag_meta(meta)
    audit(user, "tag_deleted", name, detail=f"aus {changed} Einträgen entfernt")
    return {"ok": True, "changed": changed}
