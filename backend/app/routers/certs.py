import asyncio
import io
import re
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import decrypt_json, encrypt_json
from ..db import get_db
from ..models import CertDeployment, Certificate, DeployTarget, DnsProvider
from ..security import audit, current_user, require
from ..services import lego, tenancy
from ..services.deploy import HANDLERS, deploy_certificate, make_pfx, run_deployment

router = APIRouter(prefix="/api", tags=["certificates"])
DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")


def _get(db, model, id_):
    obj = db.get(model, id_)
    if not obj:
        raise HTTPException(404)
    return obj


# ------------------------------------------------------------------ DNS providers
class DnsIn(BaseModel):
    name: str
    code: str
    env: dict[str, str] = {}
    resolvers: str | None = None
    propagation_wait: int | None = None


def dns_dict(p: DnsProvider) -> dict:
    env = decrypt_json(p.env)
    return {"id": p.id, "name": p.name, "code": p.code, "resolvers": p.resolvers,
            "propagation_wait": p.propagation_wait, "env_keys": sorted(env.keys())}


@router.get("/dns/codes")
async def dns_codes(_=Depends(current_user)):
    return await lego.list_providers()


@router.get("/dns/help/{code}")
async def dns_help(code: str, _=Depends(current_user)):
    return await lego.provider_help(code)


@router.get("/dns")
def list_dns(db: Session = Depends(get_db), _=Depends(current_user)):
    return [dns_dict(p) for p in db.scalars(select(DnsProvider).order_by(DnsProvider.name))]


def _apply_dns(p: DnsProvider, data: DnsIn):
    env = decrypt_json(p.env)
    for k, v in data.env.items():
        if not re.fullmatch(r"[A-Z0-9_]+", k):
            raise HTTPException(400, f"Ungültiger Variablenname {k}")
        if v == "":
            continue  # empty = keep existing value
        if v == "__delete__":
            env.pop(k, None)
        else:
            env[k] = v
    p.name, p.code, p.resolvers, p.propagation_wait = data.name, data.code, data.resolvers, data.propagation_wait
    p.env = encrypt_json(env)


@router.post("/dns")
def create_dns(data: DnsIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    p = DnsProvider()
    _apply_dns(p, data)
    db.add(p)
    db.commit()
    audit(user, "dns_created", p.name)
    return dns_dict(p)


@router.put("/dns/{pid}")
def update_dns(pid: int, data: DnsIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    p = _get(db, DnsProvider, pid)
    _apply_dns(p, data)
    db.commit()
    audit(user, "dns_updated", p.name)
    return dns_dict(p)


@router.delete("/dns/{pid}")
def delete_dns(pid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    p = _get(db, DnsProvider, pid)
    db.delete(p)
    db.commit()
    audit(user, "dns_deleted", p.name)
    return {"ok": True}


# ------------------------------------------------------------------ deploy targets
class TargetIn(BaseModel):
    name: str
    type: str
    host_id: int | None = None
    config: dict = {}
    secrets: dict[str, str] = {}


def target_dict(t: DeployTarget) -> dict:
    return {"id": t.id, "name": t.name, "type": t.type, "host_id": t.host_id, "config": t.config,
            "secret_keys": sorted(decrypt_json(t.secrets).keys())}


def _apply_target(t: DeployTarget, data: TargetIn):
    if data.type not in HANDLERS:
        raise HTTPException(400, "Unbekannter Zieltyp")
    sec = decrypt_json(t.secrets)
    for k, v in data.secrets.items():
        if v:
            sec[k] = v
    t.name, t.type, t.host_id, t.config, t.secrets = data.name, data.type, data.host_id, data.config, encrypt_json(sec)


@router.get("/targets")
def list_targets(db: Session = Depends(get_db), _=Depends(current_user)):
    return [target_dict(t) for t in db.scalars(select(DeployTarget).order_by(DeployTarget.name))]


@router.post("/targets")
def create_target(data: TargetIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = DeployTarget()
    _apply_target(t, data)
    db.add(t)
    db.commit()
    audit(user, "target_created", t.name)
    return target_dict(t)


@router.put("/targets/{tid}")
def update_target(tid: int, data: TargetIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = _get(db, DeployTarget, tid)
    _apply_target(t, data)
    db.commit()
    audit(user, "target_updated", t.name)
    return target_dict(t)


@router.delete("/targets/{tid}")
def delete_target(tid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    t = _get(db, DeployTarget, tid)
    db.delete(t)
    db.commit()
    audit(user, "target_deleted", t.name)
    return {"ok": True}


# ------------------------------------------------------------------ certificates
class CertIn(BaseModel):
    name: str
    domains: list[str]
    dns_provider_id: int
    key_type: str = "EC256"
    server: str = "letsencrypt"
    email: str | None = None
    auto_renew: bool = True
    auto_deploy: bool = True
    renew_days: int = 30
    customer_id: int | None = None


def _validate_cert(data: CertIn):
    data.domains = [d.strip().lower() for d in data.domains if d.strip()]
    if not data.domains:
        raise HTTPException(400, "Mindestens eine Domain angeben")
    for d in data.domains:
        if not DOMAIN_RE.match(d):
            raise HTTPException(400, f"Ungültige Domain: {d}")
    if data.key_type not in lego.KEY_TYPES:
        raise HTTPException(400, "Ungültiger Schlüsseltyp")
    if data.server not in lego.SERVERS and not data.server.startswith("https://"):
        raise HTTPException(400, "Ungültiger ACME-Server")


@router.get("/certificates/meta")
def cert_meta(_=Depends(current_user)):
    return {"servers": lego.SERVERS, "key_types": lego.KEY_TYPES, "target_types": list(HANDLERS)}


@router.get("/certificates")
def list_certs(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    q = tenancy.where(select(Certificate).order_by(Certificate.name), Certificate, tenancy.selection(request, user))
    return [lego.cert_dict(c) for c in db.scalars(q)]


@router.get("/certificates/{cid}")
def get_cert(cid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    c = _get(db, Certificate, cid)
    d = lego.cert_dict(c)
    d["last_log"] = c.last_log
    mat = lego.load_material(c)
    if mat:
        info = lego.parse_cert(mat["cert"])
        d["sans"], d["fingerprint"] = info["sans"], info["fingerprint"]
        d["pem"] = mat["cert"]
    return d


@router.post("/certificates")
async def create_cert(data: CertIn, request: Request, issue: bool = True, db: Session = Depends(get_db),
                      user=Depends(require("operator"))):
    _validate_cert(data)
    data.customer_id = tenancy.assign(request, user, data.customer_id)
    c = Certificate(**data.model_dump())
    db.add(c)
    db.commit()
    audit(user, "cert_created", c.name, ", ".join(c.domains))
    if issue:
        asyncio.create_task(lego.issue(c.id))
    return lego.cert_dict(c)


@router.put("/certificates/{cid}")
def update_cert(cid: int, data: CertIn, request: Request, db: Session = Depends(get_db), user=Depends(require("operator"))):
    _validate_cert(data)
    c = _get(db, Certificate, cid)
    data.customer_id = tenancy.assign(request, user, data.customer_id) if "customer_id" in data.model_fields_set \
        and data.customer_id != c.customer_id else c.customer_id
    for k, v in data.model_dump().items():
        setattr(c, k, v)
    db.commit()
    audit(user, "cert_updated", c.name)
    return lego.cert_dict(c)


@router.delete("/certificates/{cid}")
def delete_cert(cid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = _get(db, Certificate, cid)
    lego.delete_files(c)
    db.delete(c)
    db.commit()
    audit(user, "cert_deleted", c.name)
    return {"ok": True}


@router.post("/certificates/{cid}/issue")
async def issue_cert(cid: int, force: bool = False, db: Session = Depends(get_db), user=Depends(require("operator"))):
    c = _get(db, Certificate, cid)
    if c.status == "running":
        raise HTTPException(409, "Läuft bereits")
    audit(user, "cert_issue", c.name, "force" if force else None)
    asyncio.create_task(lego.issue(cid, force=force))
    return {"ok": True}


@router.post("/certificates/{cid}/deploy")
async def deploy_cert(cid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    c = _get(db, Certificate, cid)
    audit(user, "cert_deploy", c.name)
    results = await deploy_certificate(cid)
    return {"results": [{"ok": ok, "message": m} for ok, m in results]}


@router.get("/certificates/{cid}/download")
def download_cert(cid: int, fmt: str = "zip", password: str = "", db: Session = Depends(get_db),
                  user=Depends(require("operator"))):
    c = _get(db, Certificate, cid)
    mat = lego.load_material(c)
    if not mat:
        raise HTTPException(404, "Noch nicht ausgestellt")
    audit(user, "cert_download", c.name, fmt)
    base = re.sub(r"[^A-Za-z0-9._-]", "_", c.domains[0].replace("*", "wildcard"))
    if fmt == "pfx":
        return Response(make_pfx(mat, password, c.name), media_type="application/x-pkcs12",
                        headers={"Content-Disposition": f'attachment; filename="{base}.pfx"'})
    if fmt == "fullchain":
        return Response(mat["fullchain"], media_type="application/x-pem-file",
                        headers={"Content-Disposition": f'attachment; filename="{base}.fullchain.pem"'})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{base}.crt", mat["cert"])
        z.writestr(f"{base}.chain.pem", mat["chain"])
        z.writestr(f"{base}.fullchain.pem", mat["fullchain"])
        z.writestr(f"{base}.key", mat["key"])
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{base}.zip"'})


class DeploymentIn(BaseModel):
    target_id: int
    options: dict = {}
    enabled: bool = True


@router.post("/certificates/{cid}/deployments")
def add_deployment(cid: int, data: DeploymentIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    c = _get(db, Certificate, cid)
    _get(db, DeployTarget, data.target_id)
    d = CertDeployment(cert_id=cid, **data.model_dump())
    db.add(d)
    db.commit()
    audit(user, "deployment_added", c.name)
    db.refresh(c)
    return lego.cert_dict(c)


@router.put("/deployments/{did}")
def update_deployment(did: int, data: DeploymentIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, CertDeployment, did)
    d.target_id, d.options, d.enabled = data.target_id, data.options, data.enabled
    db.commit()
    return lego.cert_dict(d.certificate)


@router.delete("/deployments/{did}")
def delete_deployment(did: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, CertDeployment, did)
    cert = d.certificate
    db.delete(d)
    db.commit()
    db.refresh(cert)
    return lego.cert_dict(cert)


@router.post("/deployments/{did}/run")
async def run_dep(did: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, CertDeployment, did)
    audit(user, "deployment_run", f"{d.certificate.name} → {d.target.name}")
    ok, msg = await run_deployment(did)
    return {"ok": ok, "message": msg}
