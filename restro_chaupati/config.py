"""Application configuration for Restro Chaupati."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


_RAILWAY_VOL = (os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or "").strip()
_DATA_DIR = Path(_RAILWAY_VOL) if _RAILWAY_VOL else (BASE_DIR / "instance")


def _load_or_create_secret_key() -> str:
    env_key = (os.environ.get("SECRET_KEY") or "").strip()
    if env_key:
        return env_key
    secret_file = _DATA_DIR / ".secret_key"
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_hex(32)
    secret_file.write_text(generated, encoding="utf-8")
    return generated


def _resolve_database_path() -> str:
    raw = (os.environ.get("DATABASE_PATH") or "").strip()
    if raw:
        return str((BASE_DIR / raw).resolve() if not os.path.isabs(raw) else Path(raw))
    return str((_DATA_DIR / "restro_chaupati.db").resolve())


def _resolve_upload_folder() -> str:
    raw = (os.environ.get("UPLOAD_FOLDER") or "").strip()
    if raw:
        return str((BASE_DIR / raw).resolve() if not os.path.isabs(raw) else Path(raw))
    if _RAILWAY_VOL:
        return str((Path(_RAILWAY_VOL) / "uploads").resolve())
    return str((BASE_DIR / "uploads").resolve())


def _resolve_app_base_url() -> str:
    explicit = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    railway_domain = (os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "").strip().strip("/")
    if railway_domain:
        return f"https://{railway_domain}"
    return ""


class Config:
    """Base configuration loaded from environment variables."""

    BASE_DIR = BASE_DIR
    SECRET_KEY = _load_or_create_secret_key()
    FLASK_ENV = os.environ.get("FLASK_ENV", "production")
    # Never expose interactive debugger or stack traces unless explicitly enabled
    DEBUG = _as_bool(os.environ.get("FLASK_DEBUG"), default=False)

    DATABASE_PATH = _resolve_database_path()
    UPLOAD_FOLDER = _resolve_upload_folder()
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB upload limit
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

    # Session & CSRF security
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600 * 8
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _as_bool(
        os.environ.get("SESSION_COOKIE_SECURE"),
        default=(FLASK_ENV == "production"),
    )

    # Deployment URL (required before generating production table QR codes)
    APP_BASE_URL = _resolve_app_base_url()

    # Bootstrap credentials read strictly from environment variables (no hardcoded defaults)
    DEFAULT_ADMIN_USERNAME = os.environ.get("DEFAULT_ADMIN_USERNAME", "admin")
    DEFAULT_ADMIN_PASSWORD = os.environ.get("DEFAULT_ADMIN_PASSWORD", "")
    DEFAULT_STAFF_PIN = os.environ.get("DEFAULT_STAFF_PIN", "")
    STAFF_SHARED_DEVICE_ALLOWLIST = [
        ip.strip()
        for ip in os.environ.get("STAFF_SHARED_DEVICE_ALLOWLIST", "").split(",")
        if ip.strip()
    ]

    # Payment gateway (configured via environment variables)
    PAYMENT_GATEWAY_PROVIDER = os.environ.get("PAYMENT_GATEWAY_PROVIDER", "mock_sandbox")
    PAYMENT_GATEWAY_KEY_ID = os.environ.get("PAYMENT_GATEWAY_KEY_ID", "")
    PAYMENT_GATEWAY_KEY_SECRET = os.environ.get("PAYMENT_GATEWAY_KEY_SECRET", "")
    PAYMENT_WEBHOOK_SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "")

    # WhatsApp Business Platform / provider integration (optional, decoupled)
    WHATSAPP_ENABLED = _as_bool(os.environ.get("WHATSAPP_ENABLED"), default=False)
    WHATSAPP_PROVIDER = os.environ.get("WHATSAPP_PROVIDER", "disabled")
    WHATSAPP_API_URL = os.environ.get("WHATSAPP_API_URL", "")
    WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
    WHATSAPP_STAFF_RECIPIENT = os.environ.get("WHATSAPP_STAFF_RECIPIENT", "")


class TestingConfig(Config):
    """Isolated configuration for automated pytest runs only."""

    TESTING = True
    DEBUG = False
    WTF_CSRF_ENABLED = False
    SESSION_COOKIE_SECURE = False
    SECRET_KEY = "pytest-ephemeral-secret-key"
    DEFAULT_ADMIN_PASSWORD = "TestAdminPassword!123"
    DEFAULT_STAFF_PIN = "2468"
    APP_BASE_URL = "https://menu.restrochaupati.example"
