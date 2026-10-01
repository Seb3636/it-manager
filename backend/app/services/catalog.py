"""Display-only master data: device types (built-in + custom) and tag metadata (colour, description)."""
import re

from ..security import get_setting, set_setting

# built-in device types; label and icon can be overridden, custom types are added via the "device_kinds" setting
BUILTIN_KINDS = {
    "switch": ("Switch", "⇄"), "router": ("Router", "⇆"), "firewall": ("Firewall", "⛨"), "ap": ("Access Point", "◎"),
    "printer": ("Drucker", "⎙"), "camera": ("Kamera", "◉"), "ups": ("USV", "ϟ"), "iot": ("IoT/Smart-Home", "⌂"),
    "server": ("Server/Appliance", "▤"), "hypervisor": ("Hypervisor", "▦"), "controller": ("Controller", "⊞"),
    "other": ("Sonstiges", "●"),
}
TAG_COLORS = ["", "#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#a855f7", "#06b6d4", "#ec4899", "#84cc16", "#64748b"]


def kinds() -> dict[str, dict]:
    """key -> {label, icon, builtin} – built-ins first (in their order), then custom types by label."""
    custom = get_setting("device_kinds") or {}
    out = {}
    for k, (label, icon) in BUILTIN_KINDS.items():
        o = custom.get(k) or {}
        out[k] = {"label": o.get("label") or label, "icon": o.get("icon") or icon, "builtin": True}
    for k, o in sorted(((k, o) for k, o in custom.items() if k not in BUILTIN_KINDS), key=lambda x: x[1].get("label", "").lower()):
        out[k] = {"label": o.get("label") or k, "icon": o.get("icon") or "●", "builtin": False}
    return out


def kind_label(k: str | None) -> str:
    return kinds().get(k or "other", {}).get("label", k or "")


def slug(label: str) -> str:
    s = label.lower().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:16] or "typ"


def save_kind(key: str, label: str, icon: str):
    custom = get_setting("device_kinds") or {}
    custom[key] = {"label": label.strip()[:40], "icon": (icon or "●").strip()[:4]}
    set_setting("device_kinds", custom)


def delete_kind(key: str):
    custom = get_setting("device_kinds") or {}
    custom.pop(key, None)
    set_setting("device_kinds", custom)


def tag_meta() -> dict[str, dict]:
    return get_setting("tag_meta") or {}


def set_tag_meta(meta: dict):
    set_setting("tag_meta", {k: v for k, v in meta.items() if k})
