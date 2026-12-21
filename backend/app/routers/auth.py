import io
import secrets
from datetime import datetime, timezone

import pyotp
import segno
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.jose import JsonWebKey, jwt as jose_jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
import httpx

from ..config import COOKIE_SECURE, SESSION_HOURS
from ..crypto import decrypt, decrypt_json, encrypt
from ..db import get_db
from ..models import User
from ..services import account
from .branding import branding
from ..security import (COOKIE, audit, current_user, get_setting, hash_password, make_token, read_token,
                        session_token, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])
_fails: dict[str, list[float]] = {}
_resets: dict[str, list[float]] = {}  # self-service reset requests per IP
_last_mail: dict[int, float] = {}  # per user, against mail flooding


def user_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "email": u.email, "role": u.role, "totp_enabled": u.totp_enabled,
            "oidc": bool(u.oidc_sub), "active": u.active, "last_login": u.last_login, "created": u.created,
            "local": not u.oidc_sub, "has_password": bool(u.password_hash),
            "invite_pending": not u.oidc_sub and not u.password_hash, "customers": u.customers or [],
            "pages": u.pages or []}


def _set_session(resp: Response, user: User, db: Session, request: Request | None = None):
    user.last_login = datetime.now(timezone.utc)
    db.commit()
    if request is not None and user.role == "admin":
        account.remember_origin(request)
    resp.set_cookie(COOKIE, session_token(user), httponly=True, samesite="lax", secure=COOKIE_SECURE,
                    max_age=SESSION_HOURS * 3600)


def _throttle(ip: str):
    now = datetime.now().timestamp()
    attempts = [t for t in _fails.get(ip, []) if now - t < 300]
    _fails[ip] = attempts
    if len(attempts) >= 10:
        raise HTTPException(429, "Zu viele Fehlversuche, bitte 5 Minuten warten")


class LoginIn(BaseModel):
    username: str
    password: str


class TotpIn(BaseModel):
    ticket: str
    code: str


@router.get("/config")
def auth_config():
    oidc = get_setting("oidc") or {}
    return {"oidc_enabled": bool(oidc.get("enabled") and oidc.get("issuer")),
            "oidc_name": oidc.get("button_label") or "SSO",
            "local_enabled": not oidc.get("disable_local", False),
            "reset_enabled": account.smtp_ready() and bool(account.public_base())}


@router.post("/login")
def login(data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    _throttle(ip)
    user = db.scalar(select(User).where(User.username == data.username))
    if not user or not user.active or not verify_password(data.password, user.password_hash):
        _fails.setdefault(ip, []).append(datetime.now().timestamp())
        audit(data.username, "login_failed", request=request)
        raise HTTPException(401, "Benutzername oder Passwort falsch")
    # with local login disabled, admins can still log in locally as break-glass
    if (get_setting("oidc") or {}).get("disable_local") and user.role != "admin":
        raise HTTPException(403, "Lokaler Login deaktiviert, bitte SSO verwenden")
    if user.totp_enabled:
        return {"totp_required": True, "ticket": make_token({"sub": str(user.id), "purpose": "2fa"}, 5)}
    _set_session(response, user, db, request)
    audit(user, "login", request=request)
    return {"user": user_dict(user)}


@router.post("/login/totp")
def login_totp(data: TotpIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    _throttle(ip)
    t = read_token(data.ticket, "2fa")
    user = db.get(User, int(t["sub"])) if t else None
    if not user or not user.totp_enabled:
        raise HTTPException(401, "Anmeldung abgelaufen")
    if not pyotp.TOTP(decrypt(user.totp_secret)).verify(data.code.replace(" ", ""), valid_window=1):
        _fails.setdefault(ip, []).append(datetime.now().timestamp())
        raise HTTPException(401, "Code ungültig")
    _set_session(response, user, db, request)
    audit(user, "login", detail="totp", request=request)
    return {"user": user_dict(user)}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/me")
def me(request: Request, user: User = Depends(current_user)):
    if user.role == "admin":
        account.remember_origin(request)
    return user_dict(user)


class PasswordIn(BaseModel):
    current: str
    new: str


@router.post("/password")
def change_password(data: PasswordIn, request: Request, response: Response, background: BackgroundTasks,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    if u.password_hash and not verify_password(data.current, u.password_hash):
        raise HTTPException(400, "Aktuelles Passwort falsch")
    if len(data.new) < account.MIN_LENGTH:
        raise HTTPException(400, f"Mindestens {account.MIN_LENGTH} Zeichen")
    account.set_password(db, u, data.new)
    _set_session(response, u, db)  # keep this session, all others are logged out
    audit(user, "password_changed", request=request)
    background.add_task(account.notify_changed, u.id, "von dir selbst", request.client.host if request.client else None)
    return {"ok": True}


# ------------------------------------------------------------------ password reset
class ForgotIn(BaseModel):
    login: str


class ResetIn(BaseModel):
    token: str
    password: str | None = None


@router.post("/forgot")
def forgot_password(data: ForgotIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Always answers the same way, so it can't be used to find out which accounts exist."""
    ip = request.client.host if request.client else "?"
    now = datetime.now().timestamp()
    recent = [t for t in _resets.get(ip, []) if now - t < 900]
    if len(recent) >= 5:
        raise HTTPException(429, "Zu viele Anfragen, bitte später erneut versuchen")
    _resets[ip] = recent + [now]
    base = account.public_base()
    login_ = data.login.strip()
    audit(login_[:64], "password_reset_requested", request=request)
    if not login_ or not base or not account.smtp_ready():
        return {"ok": True}
    user = db.scalar(select(User).where(or_(User.username == login_, func.lower(User.email) == login_.lower())))
    if (user and user.active and user.email and account.is_local(user)
            and not ((get_setting("oidc") or {}).get("disable_local") and user.role != "admin")
            and now - _last_mail.get(user.id, 0) > 120):
        _last_mail[user.id] = now
        db.expunge(user)
        background.add_task(_send_quietly, user, "reset", base)
    return {"ok": True}


async def _send_quietly(user: User, kind: str, base: str):
    try:
        await account.send_link(user, kind, base)
    except account.MailError:
        pass


@router.post("/reset/check")
def reset_check(data: ResetIn, db: Session = Depends(get_db)):
    u, kind = account.user_for_token(db, data.token)
    if not u:
        raise HTTPException(400, "Der Link ist ungültig, abgelaufen oder wurde bereits verwendet")
    return {"username": u.username, "kind": kind, "totp": u.totp_enabled, "min_length": account.MIN_LENGTH}


@router.post("/reset")
def reset_password(data: ResetIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    _throttle(ip)
    u, kind = account.user_for_token(db, data.token)
    if not u:
        _fails.setdefault(ip, []).append(datetime.now().timestamp())
        raise HTTPException(400, "Der Link ist ungültig, abgelaufen oder wurde bereits verwendet")
    if not data.password or len(data.password) < account.MIN_LENGTH:
        raise HTTPException(400, f"Mindestens {account.MIN_LENGTH} Zeichen")
    first = not u.password_hash
    account.set_password(db, u, data.password)
    audit(u, "password_set" if first else "password_reset", detail=kind, request=request)
    if not first:
        background.add_task(account.notify_changed, u.id, "über einen Zurücksetzen-Link", ip)
    return {"ok": True, "username": u.username}


@router.post("/totp/setup")
def totp_setup(user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    secret = pyotp.random_base32()
    u.totp_secret = encrypt(secret)
    u.totp_enabled = False
    db.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(name=u.username, issuer_name=branding()["name"])
    buf = io.BytesIO()
    segno.make(uri).save(buf, kind="svg", scale=5, dark="#111", light="#fff")
    return {"secret": secret, "uri": uri, "qr_svg": buf.getvalue().decode()}


class CodeIn(BaseModel):
    code: str


@router.post("/totp/enable")
def totp_enable(data: CodeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    if not u.totp_secret or not pyotp.TOTP(decrypt(u.totp_secret)).verify(data.code.replace(" ", ""), valid_window=1):
        raise HTTPException(400, "Code ungültig")
    u.totp_enabled = True
    db.commit()
    audit(user, "totp_enabled")
    return {"ok": True}


@router.post("/totp/disable")
def totp_disable(data: CodeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    if u.totp_enabled and not pyotp.TOTP(decrypt(u.totp_secret)).verify(data.code.replace(" ", ""), valid_window=1):
        raise HTTPException(400, "Code ungültig")
    u.totp_enabled = False
    u.totp_secret = None
    db.commit()
    audit(user, "totp_disabled")
    return {"ok": True}


# ------------------------------------------------------------------ OIDC
async def _discovery(issuer: str) -> dict:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
        r.raise_for_status()
        return r.json()


def _redirect_uri(request: Request) -> str:
    base = get_setting("public_url") or str(request.base_url).rstrip("/")
    return base.rstrip("/") + "/api/auth/oidc/callback"


def _safe_next(target: str | None) -> str:
    # only same-site absolute paths; never "//host" (open redirect) or external URLs
    return target if target and target.startswith("/") and not target.startswith("//") else "/"


@router.get("/oidc/login")
async def oidc_login(request: Request, next: str = "/"):
    cfg = get_setting("oidc") or {}
    if not cfg.get("enabled"):
        raise HTTPException(404, "OIDC nicht aktiviert")
    disc = await _discovery(cfg["issuer"])
    state, nonce = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    client = AsyncOAuth2Client(cfg["client_id"], redirect_uri=_redirect_uri(request),
                               scope=cfg.get("scopes") or "openid profile email")
    url, _ = client.create_authorization_url(disc["authorization_endpoint"], state=state, nonce=nonce)
    resp = RedirectResponse(url)
    resp.set_cookie("itm_oidc", make_token({"purpose": "oidc", "state": state, "nonce": nonce, "next": _safe_next(next)}, 10),
                    httponly=True, samesite="lax", secure=COOKIE_SECURE, max_age=600)
    return resp


@router.get("/oidc/callback")
async def oidc_callback(request: Request, code: str = "", state: str = "", db: Session = Depends(get_db)):
    cfg = get_setting("oidc") or {}
    sec = decrypt_json(get_setting("oidc_secret"))
    st = read_token(request.cookies.get("itm_oidc", ""), "oidc")
    nxt = _safe_next((st or {}).get("next"))
    login_url = next((f"{ui}/login" for ui in ("/classic", "/app") if nxt == ui or nxt.startswith(f"{ui}/")), "/login")
    if not st or st["state"] != state or not code:
        return RedirectResponse(f"{login_url}?error=oidc_state")
    disc = await _discovery(cfg["issuer"])
    async with AsyncOAuth2Client(cfg["client_id"], sec.get("client_secret"), redirect_uri=_redirect_uri(request)) as client:
        token = await client.fetch_token(disc["token_endpoint"], code=code, grant_type="authorization_code")
        jwks = (await client.get(disc["jwks_uri"])).json()
    claims = jose_jwt.decode(token["id_token"], JsonWebKey.import_key_set(jwks),
                             claims_options={"iss": {"essential": True, "value": disc["issuer"]},
                                             "aud": {"essential": True, "value": cfg["client_id"]},
                                             "nonce": {"essential": True, "value": st["nonce"]}})
    claims.validate()
    sub = claims["sub"]
    username = claims.get(cfg.get("username_claim") or "preferred_username") or claims.get("email") or sub
    groups = claims.get(cfg.get("groups_claim") or "groups") or []
    role = cfg.get("default_role") or "viewer"
    if cfg.get("admin_group") and cfg["admin_group"] in groups:
        role = "admin"
    elif cfg.get("operator_group") and cfg["operator_group"] in groups:
        role = "operator"
    elif cfg.get("required_group") and cfg["required_group"] not in groups:
        return RedirectResponse(f"{login_url}?error=oidc_forbidden")
    user = db.scalar(select(User).where(User.oidc_sub == sub))
    if not user:
        user = db.scalar(select(User).where(User.username == username, User.oidc_sub.is_(None)))
        if user and not cfg.get("link_existing"):
            username = f"{username}-sso"
            user = None
        if user:
            user.oidc_sub = sub
        else:
            if not cfg.get("auto_create", True):
                return RedirectResponse(f"{login_url}?error=oidc_unknown_user")
            user = User(username=username, oidc_sub=sub, role=role, email=claims.get("email"), active=True)
            db.add(user)
    if cfg.get("sync_roles", True) and (cfg.get("admin_group") or cfg.get("operator_group")):
        user.role = role
    if not user.active:
        return RedirectResponse(f"{login_url}?error=disabled")
    db.commit()
    resp = RedirectResponse(nxt)
    _set_session(resp, user, db, request)
    resp.delete_cookie("itm_oidc")
    audit(user, "login", detail="oidc", request=request)
    return resp
