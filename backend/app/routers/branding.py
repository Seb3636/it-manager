"""White-labeling: name, logos, colors, login page, menu visibility."""
import re
import time

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..config import DATA_DIR
from ..security import audit, get_setting, require, set_setting

router = APIRouter(prefix="/api/branding", tags=["branding"])
BRANDING_DIR = DATA_DIR / "branding"
KINDS = {"logo", "logo_dark", "favicon", "login_bg"}
TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg",
         "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico", "image/gif": "gif"}
MAX_SIZE = 3 * 1024 * 1024

DEFAULTS = {
    "name": "IT-Manager",
    "short_name": "IT",
    "tagline": "",
    "accent": "#3b82f6",
    "sidebar_bg": "",
    "sidebar_bg_light": "",
    "logo_height": 28,
    "show_name": True,
    "radius": 8,
    "font": "system",
    "default_theme": "dark",
    "login_title": "",
    "login_subtitle": "",
    "login_bg_color": "",
    "footer": "",
    "support_url": "",
    "support_label": "Support",
    "custom_css": "",
    "hidden_modules": [],
    "files": {},  # kind -> filename (with version for cache busting)
}


def branding() -> dict:
    return {**DEFAULTS, **(get_setting("branding") or {})}


def public_branding() -> dict:
    b = branding()
    urls = {k: f"/api/branding/file/{k}?v={v.split('.')[0].split('-')[-1]}" for k, v in b["files"].items()}
    return {**{k: v for k, v in b.items() if k != "files"}, "urls": urls}


class BrandingIn(BaseModel):
    name: str = DEFAULTS["name"]
    short_name: str = DEFAULTS["short_name"]
    tagline: str = ""
    accent: str = DEFAULTS["accent"]
    sidebar_bg: str = ""
    sidebar_bg_light: str = ""
    logo_height: int = 28
    show_name: bool = True
    radius: int = 8
    font: str = "system"
    default_theme: str = "dark"
    login_title: str = ""
    login_subtitle: str = ""
    login_bg_color: str = ""
    footer: str = ""
    support_url: str = ""
    support_label: str = "Support"
    custom_css: str = ""
    hidden_modules: list[str] = []


COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{3,8})?$")


async def _push_help():
    """Company name/logos are shown by the help shortcut on Windows PCs."""
    from ..services import helpdesk
    try:
        await helpdesk.push_config()
    except Exception:  # noqa: BLE001 – agents pick it up on reconnect
        pass


@router.get("")
def get_branding():
    return public_branding()


@router.put("")
async def put_branding(data: BrandingIn, user=Depends(require("admin"))):
    for field in ("accent", "sidebar_bg", "sidebar_bg_light", "login_bg_color"):
        if not COLOR_RE.match(getattr(data, field)):
            raise HTTPException(400, f"Ungültige Farbe: {field}")
    if data.default_theme not in ("dark", "light", "auto"):
        raise HTTPException(400, "Ungültiges Theme")
    if not data.name.strip():
        raise HTTPException(400, "Name darf nicht leer sein")
    if data.support_url and not data.support_url.startswith(("https://", "http://", "mailto:")):
        raise HTTPException(400, "Support-Link muss mit https://, http:// oder mailto: beginnen")
    data.logo_height = max(16, min(data.logo_height, 80))
    data.radius = max(0, min(data.radius, 16))
    b = branding()
    set_setting("branding", {**data.model_dump(), "files": b["files"]})
    audit(user, "branding_updated")
    await _push_help()
    return public_branding()


@router.post("/upload/{kind}")
async def upload(kind: str, file: UploadFile, user=Depends(require("admin"))):
    if kind not in KINDS:
        raise HTTPException(400, "Unbekannter Typ")
    ext = TYPES.get(file.content_type or "")
    if not ext:
        raise HTTPException(400, "Nur PNG, JPG, WebP, SVG, GIF oder ICO erlaubt")
    data = await file.read(MAX_SIZE + 1)
    if len(data) > MAX_SIZE:
        raise HTTPException(400, "Datei zu groß (max. 3 MB)")
    if ext == "svg" and re.search(rb"<script|javascript:|\son\w+\s*=", data, re.I):
        raise HTTPException(400, "SVG enthält Skripte und wird abgelehnt")
    BRANDING_DIR.mkdir(parents=True, exist_ok=True)
    b = branding()
    old = b["files"].get(kind)
    if old:
        (BRANDING_DIR / old).unlink(missing_ok=True)
    name = f"{kind}-{int(time.time())}.{ext}"
    (BRANDING_DIR / name).write_bytes(data)
    b["files"] = {**b["files"], kind: name}
    set_setting("branding", b)
    audit(user, "branding_upload", kind)
    await _push_help()
    return public_branding()


@router.delete("/upload/{kind}")
async def remove_upload(kind: str, user=Depends(require("admin"))):
    b = branding()
    old = b["files"].pop(kind, None)
    if old:
        (BRANDING_DIR / old).unlink(missing_ok=True)
    set_setting("branding", b)
    await _push_help()
    return public_branding()


@router.get("/file/{kind}")
def get_file(kind: str):
    name = branding()["files"].get(kind)
    if not name or not (BRANDING_DIR / name).is_file():
        raise HTTPException(404)
    # CSP prevents script execution if an SVG is opened directly
    return FileResponse(BRANDING_DIR / name, headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
        "X-Content-Type-Options": "nosniff",
    })
