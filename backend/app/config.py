import os
import secrets
from pathlib import Path

DATA_DIR = Path(os.environ.get("ITM_DATA_DIR", "/data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
LEGO_DIR = DATA_DIR / "lego"
LEGO_BIN = os.environ.get("ITM_LEGO_BIN", "lego")
STATIC_DIR = Path(os.environ.get("ITM_STATIC_DIR", "/app/static"))
AGENT_FILE = Path(os.environ.get("ITM_AGENT_FILE", "/app/agent/itm-agent.py"))


def _secret_key() -> str:
    key = os.environ.get("ITM_SECRET_KEY")
    if key:
        return key
    f = DATA_DIR / ".secret_key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48))
        f.chmod(0o600)
    return f.read_text().strip()


SECRET_KEY = _secret_key()
SESSION_HOURS = int(os.environ.get("ITM_SESSION_HOURS", "12"))
COOKIE_SECURE = os.environ.get("ITM_COOKIE_SECURE", "false").lower() == "true"
ADMIN_USER = os.environ.get("ITM_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("ITM_ADMIN_PASSWORD", "")
METRIC_RETENTION_DAYS = int(os.environ.get("ITM_METRIC_RETENTION_DAYS", "14"))
