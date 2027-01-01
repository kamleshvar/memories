"""Application configuration.

All secrets and environment-specific values are read from environment
variables (optionally loaded from `.env`).  The defaults below are intended
for local development only; production refuses to start with them.
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _database_uri() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    return f"sqlite:///{BASE_DIR / 'instance' / 'memories.db'}"


class Config:
    # --- Identity / signing -------------------------------------------------
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me-please-0000000000000000")
    APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
    SITE_NAME = "The Year We Lived"
    SITE_YEAR = 2026
    SITE_DOMAIN = os.environ.get("SITE_DOMAIN", "kamleshvar.online")

    # --- Database -----------------------------------------------------------
    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "connect_args": {"timeout": 30},
    }

    # --- Administrator (exactly one) ---------------------------------------
    # Prefer ADMIN_PASSWORD_HASH in production; ADMIN_PASSWORD is hashed at
    # startup.  "2k26" is the requested interim development password.
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "2k26")
    ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "")

    # --- Sessions -----------------------------------------------------------
    SESSION_COOKIE_NAME = "twl_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=_int("SESSION_HOURS", 8))
    SESSION_REFRESH_EACH_REQUEST = True
    ADMIN_IDLE_TIMEOUT = timedelta(minutes=_int("ADMIN_IDLE_MINUTES", 60))
    ADMIN_ABSOLUTE_TIMEOUT = timedelta(hours=_int("ADMIN_ABSOLUTE_HOURS", 12))
    GROUP_UNLOCK_LIFETIME = timedelta(hours=_int("GROUP_UNLOCK_HOURS", 12))

    # --- CSRF ---------------------------------------------------------------
    # Flask-WTF expects this value in seconds (not a timedelta).
    WTF_CSRF_TIME_LIMIT = _int("CSRF_HOURS", 12) * 3600
    WTF_CSRF_SSL_STRICT = True

    # --- Rate limiting ------------------------------------------------------
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True
    RATELIMIT_ENABLED = _bool("RATELIMIT_ENABLED", True)
    RATELIMIT_FAIL_OPEN = False
    ADMIN_LOGIN_LIMIT = os.environ.get("ADMIN_LOGIN_LIMIT", "5 per minute;20 per hour")
    GROUP_UNLOCK_LIMIT = os.environ.get("GROUP_UNLOCK_LIMIT", "8 per minute;30 per hour")

    # --- Storage ------------------------------------------------------------
    STORAGE_ROOT = os.environ.get("STORAGE_ROOT", str(BASE_DIR / "storage"))
    MAX_CONTENT_LENGTH = _int("MAX_UPLOAD_TOTAL_MB", 600) * 1024 * 1024
    MAX_PHOTO_SIZE = _int("MAX_PHOTO_MB", 25) * 1024 * 1024
    MAX_VIDEO_SIZE = _int("MAX_VIDEO_MB", 500) * 1024 * 1024
    MAX_COVER_SIZE = _int("MAX_COVER_MB", 20) * 1024 * 1024
    MAX_FILES_PER_UPLOAD = _int("MAX_FILES_PER_UPLOAD", 30)
    MAX_IMAGE_PIXELS = _int("MAX_IMAGE_PIXELS", 60_000_000)
    IMAGE_QUALITY = _int("IMAGE_QUALITY", 86)
    THUMBNAIL_MAX = _int("THUMBNAIL_MAX", 960)
    DISPLAY_MAX = _int("DISPLAY_MAX", 2000)
    COVER_MAX = _int("COVER_MAX", 2400)
    FFMPEG_TIMEOUT = _int("FFMPEG_TIMEOUT", 30)

    # --- Gallery ------------------------------------------------------------
    MEMORIES_PER_PAGE = _int("MEMORIES_PER_PAGE", 12)
    MAX_PAGE_SIZE = 24

    # --- Startup behaviour --------------------------------------------------
    SYNC_ADMIN_ON_STARTUP = _bool("SYNC_ADMIN_ON_STARTUP", True)
    AUTO_CREATE_TABLES = _bool("AUTO_CREATE_TABLES", False)

    # --- Reverse proxy ------------------------------------------------------
    TRUST_PROXY_COUNT = _int("TRUST_PROXY_COUNT", 1)
    PREFERRED_URL_SCHEME = "https" if APP_ENV == "production" else "http"

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def max_files(self) -> int:  # pragma: no cover - convenience
        return self.MAX_FILES_PER_UPLOAD
