"""Account mails: password reset, invitation, password-changed notice.

Reset/invite links are signed JWTs bound to the current password hash, so they
become invalid as soon as the password is set (single use) or changed otherwise.
"""
import hashlib
import logging
from datetime import datetime, timezone

from fastapi import Request

from ..db import session
from ..models import User
from ..security import get_setting, hash_password, make_token, read_token, set_setting
from .mail import MailError, _html, send_mail, smtp_config

log = logging.getLogger("itm.account")

RESET_MINUTES = 30
INVITE_MINUTES = 72 * 60
MIN_LENGTH = 10


def is_local(u: User) -> bool:
    return not u.oidc_sub


def smtp_ready() -> bool:
    return bool(smtp_config()[0].get("server"))


def _fingerprint(u: User) -> str:
    return hashlib.sha256(f"{u.id}:{u.password_hash or ''}".encode()).hexdigest()[:24]


def make_link_token(u: User, minutes: int, kind: str) -> str:
    return make_token({"sub": str(u.id), "purpose": "pwreset", "fp": _fingerprint(u), "kind": kind}, minutes)


def user_for_token(db, token: str) -> tuple[User | None, str]:
    data = read_token(token or "", "pwreset")
    u = db.get(User, int(data["sub"])) if data else None
    if not u or not u.active or not is_local(u) or data.get("fp") != _fingerprint(u):
        return None, ""
    return u, data.get("kind", "reset")


def set_password(db, u: User, password: str):
    u.password_hash = hash_password(password)
    u.pw_changed = datetime.now(timezone.utc)
    db.commit()


def remember_origin(request: Request):
    """Without a configured public URL, remember the origin admins log in through –
    links in unauthenticated reset mails are never built from a request's Host header."""
    if get_setting("public_url"):
        return
    origin = str(request.base_url).rstrip("/")
    if get_setting("login_origin") != origin:
        set_setting("login_origin", origin)


def public_base(request: Request | None = None) -> str | None:
    base = get_setting("public_url") or get_setting("login_origin")
    if not base and request is not None:
        base = str(request.base_url)
    return base.rstrip("/") if base else None


async def send_link(u: User, kind: str, base: str):
    """kind: reset (self-service) | admin (reset triggered by an admin) | invite (new user)."""
    from ..routers.branding import branding
    name = branding()["name"]
    minutes = INVITE_MINUTES if kind == "invite" else (24 * 60 if kind == "admin" else RESET_MINUTES)
    link = f"{base}/reset-password?token={make_link_token(u, minutes, kind)}"
    valid = f"{minutes // 60} Stunden" if minutes >= 120 else f"{minutes} Minuten"
    if kind == "invite":
        subject = f"Einladung zu {name}"
        title = f"Willkommen bei {name}"
        message = (f"Für dich wurde ein Zugang angelegt. Lege über den Button dein Passwort fest – danach kannst du dich "
                   f"mit dem Benutzernamen „{u.username}“ anmelden.")
        button = "Passwort festlegen"
    else:
        subject = f"Passwort zurücksetzen – {name}"
        title = "Passwort zurücksetzen"
        message = (f"Für den Benutzer „{u.username}“ wurde das Zurücksetzen des Passworts angefordert"
                   + (" (durch einen Administrator)" if kind == "admin" else "") +
                   ". Über den Button legst du ein neues Passwort fest.\n\n"
                   "Wenn du das nicht angefordert hast, kannst du diese Mail ignorieren – dein Passwort bleibt unverändert.")
        button = "Neues Passwort festlegen"
    facts = [("Benutzer", u.username), ("Link gültig", valid)]
    if u.totp_enabled:
        facts.append(("2FA", "bleibt aktiv – nach dem Zurücksetzen weiterhin Code erforderlich"))
    note = f"Sicherheitsnachricht von {name}. Der Link funktioniert nur einmal."
    text = f"{title}\n\n{message}\n\n{button}: {link}\n\nGültig: {valid}"
    body = _html(title, message, "info", facts, link, button=button, badge="Konto", note=note)
    await send_mail([u.email], subject, text, body, route="Konto: " + ("Einladung" if kind == "invite" else "Passwort-Reset"))


async def notify_changed(user_id: int, how: str, ip: str | None = None):
    """Inform the user that their password was changed (best effort)."""
    from ..routers.branding import branding
    with session() as db:
        u = db.get(User, user_id)
        if not u or not u.email or not smtp_ready():
            return
        username, email = u.username, u.email
    name = branding()["name"]
    title = "Dein Passwort wurde geändert"
    message = (f"Das Passwort für „{username}“ wurde {how} geändert. Alle bestehenden Anmeldungen wurden abgemeldet.\n\n"
               "Warst du das nicht? Dann wende dich sofort an deinen Administrator.")
    when = datetime.now().astimezone().strftime("%d.%m.%Y %H:%M")
    facts = [("Benutzer", username), ("Zeitpunkt", when), ("IP-Adresse", ip or "")]
    body = _html(title, message, "info", facts, None, badge="Konto", note=f"Sicherheitsnachricht von {name}.")
    try:
        await send_mail([email], f"Passwort geändert – {name}", f"{title}\n\n{message}\n\nZeitpunkt: {when}", body,
                        route="Konto: Passwort geändert")
    except MailError:
        pass
