"""Symmetric encryption for secrets stored in the database (SSH keys, API tokens)."""
import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken

from .config import SECRET_KEY

_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("itm-enc:" + SECRET_KEY).encode()).digest()))


def encrypt(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    return _fernet.encrypt(value.encode()).decode()


def decrypt(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet.decrypt(value.encode()).decode()
    except InvalidToken:
        return None


def encrypt_json(data: dict) -> str | None:
    return encrypt(json.dumps(data)) if data else None


def decrypt_json(value: str | None) -> dict:
    raw = decrypt(value)
    return json.loads(raw) if raw else {}
