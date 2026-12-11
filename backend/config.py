"""Central configuration. Paths default to the repo folder so the app works from any working directory."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _path(env_name: str, default: str) -> Path:
    raw = (os.getenv(env_name) or "").strip()
    p = Path(raw) if raw else Path(default)
    return p if p.is_absolute() else (BASE_DIR / p)


def db_path() -> str:
    return str(_path("SQLITE_PATH", "data/athar.db"))


def pdf_dir() -> Path:
    return _path("PDF_OUTPUT_DIR", "outputs/pdfs")


RAW_DIR = BASE_DIR / "data" / "raw"
UPLOAD_DIR = BASE_DIR / "data" / "uploads"
SEED_DIR = BASE_DIR / "data" / "seed"
SAMPLES_DIR = BASE_DIR / "data" / "samples"
INBOX_DIR = Path(os.getenv("INBOX_DIR") or BASE_DIR / "data" / "inbox")  # drop new exports here; the background monitor audits them


def sensor_mode() -> str:
    mode = (os.getenv("SENSOR_MODE") or "simulated").strip().lower()
    return mode if mode in {"simulated", "serial"} else "simulated"


def patient_chat_enabled() -> bool:
    return (os.getenv("ENABLE_PATIENT_CHAT") or "false").strip().lower() in {"1", "true", "yes"}


def discord_configured() -> bool:
    return bool((os.getenv("DISCORD_WEBHOOK_URL") or "").strip())


def email_configured() -> bool:
    return all((os.getenv(k) or "").strip() for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "ALERT_EMAIL_TO"))


def cors_origins() -> list[str]:
    """Dashboard origins allowed to call the API. Default: the Vite dev server only."""
    raw = (os.getenv("CORS_ORIGINS") or "").strip()
    return [o.strip() for o in raw.split(",") if o.strip()] or ["http://localhost:5173", "http://127.0.0.1:5173"]
