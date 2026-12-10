from datetime import datetime, timezone
from email.message import EmailMessage
import json
import os
import smtplib
from typing import Any
import urllib.request


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def send_discord_alert(message: str, webhook_url: str | None = None) -> dict[str, Any]:
    """Send a Discord webhook notification with graceful fallback if unconfigured/offline."""
    url = (webhook_url or os.getenv("DISCORD_WEBHOOK_URL") or "").strip()
    if not url:
        return {
            "ok": False,
            "channel": "discord",
            "status": "SKIPPED_NO_WEBHOOK_URL",
            "timestamp": _now_iso(),
        }

    payload = json.dumps({"content": message[:1900]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return {
                "ok": 200 <= resp.status < 300,
                "channel": "discord",
                "http_status": resp.status,
                "status": "SENT",
                "timestamp": _now_iso(),
            }
    except Exception as exc:
        return {
            "ok": False,
            "channel": "discord",
            "status": "FALLBACK_LOGGED",
            "error": str(exc),
            "timestamp": _now_iso(),
        }


def send_email_alert(
    subject: str,
    body: str,
    attachment_path: str | None = None,
    attachment_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Send an SMTP email with optional PDF attachment and graceful fallback on error."""
    host = (os.getenv("SMTP_HOST") or "").strip()
    user = (os.getenv("SMTP_USER") or "").strip()
    password = (os.getenv("SMTP_PASSWORD") or "").strip()
    recipient = (os.getenv("ALERT_EMAIL_TO") or "").strip()

    if not all([host, user, password, recipient]):
        return {
            "ok": False,
            "channel": "email",
            "status": "SKIPPED_NO_SMTP_CONFIG",
            "timestamp": _now_iso(),
        }

    port = int(os.getenv("SMTP_PORT", "587"))
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = recipient
    msg.set_content(body)

    paths = list(attachment_paths or []) + ([attachment_path] if attachment_path else [])
    for path in paths:
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                msg.add_attachment(
                    f.read(),
                    maintype="application",
                    subtype="pdf",
                    filename=os.path.basename(path),
                )

    try:
        with smtplib.SMTP(host, port, timeout=6) as server:
            server.starttls()
            server.login(user, password)
            server.send_message(msg)
        return {
            "ok": True,
            "channel": "email",
            "status": "SENT",
            "timestamp": _now_iso(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "channel": "email",
            "status": "FALLBACK_LOGGED",
            "error": str(exc),
            "timestamp": _now_iso(),
        }