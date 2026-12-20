"""Settings are loaded from the environment or the project's private .env."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


def settings():
    return {
        "DEBUG": False,
        "REQUIRE_WEB_ROLE": bool(os.getenv("RENDER")),
        "MFA_KEY": os.getenv("LIBRARY_MFA_KEY"),
        "TRUST_RENDER": bool(os.getenv("RENDER")),
        "SESSION_COOKIE_NAME": "library_sid",
        "SESSION_REFRESH_EACH_REQUEST": True,
        "MAX_FORM_PARTS": 12,
        "SECRET_KEY": os.getenv("SECRET_KEY"),
        "DATABASE_URL": os.getenv("DATABASE_URL"),
        "SESSION_COOKIE_SECURE": bool(os.getenv("RENDER")) or os.getenv("HTTPS_ONLY") == "1",
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": 60 * 60 * 8,
        "MAX_CONTENT_LENGTH": 13 * 1024 * 1024,
        "SMTP_SERVER": os.getenv("SMTP_SERVER"),
        "SMTP_PORT": os.getenv("SMTP_PORT", "587"),
        "EMAIL_ADDRESS": os.getenv("EMAIL_ADDRESS"),
        "EMAIL_PASSWORD": os.getenv("EMAIL_PASSWORD"),
    }
