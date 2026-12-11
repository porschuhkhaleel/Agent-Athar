from datetime import datetime, timezone
from email.message import EmailMessage
import json
import os
import re
import smtplib
import time
from typing import Any

import httpx


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


DISCORD_MAX_FILE_BYTES = 8 * 1024 * 1024   # stay under Discord's 10 MB webhook upload limit
DISCORD_TIMEOUT_S = 10.0
DISCORD_MAX_429_WAIT_S = 10.0


def _discord_url(webhook_url: str | None) -> str:
    return (webhook_url or os.getenv("DISCORD_WEBHOOK_URL") or "").strip()


def _discord_result(status: str, reason: str = "", http_status: int | None = None, **extra: Any) -> dict[str, Any]:
    """Status record for one Discord attempt. Never contains the webhook URL."""
    label = {"SENT": "Sent", "NOT_CONFIGURED": "Not configured"}.get(status, f"Failed: {reason}")
    return {"ok": status == "SENT", "channel": "discord", "status": status, "label": label, "reason": reason or None,
            "http_status": http_status, "timestamp": _now_iso(), **extra}


def _safe(text: str, url: str) -> str:
    """Remove the webhook URL (and any webhook path) from error text before it is returned or logged."""
    text = text.replace(url, "<webhook>") if url else text
    return re.sub(r"https?://\S*discord(?:app)?\.com/api/webhooks/\S+", "<webhook>", text)[:200]


def _discord_post(url: str, data: dict[str, Any], files: list | None = None) -> dict[str, Any]:
    """POST to the webhook; on HTTP 429 wait the time Discord asks for (capped) and retry once."""
    for attempt in range(2):
        try:
            resp = httpx.post(url, params={"wait": "true"}, data=data, files=files, timeout=DISCORD_TIMEOUT_S)
        except httpx.HTTPError as exc:
            return _discord_result("FAILED", _safe(f"{type(exc).__name__}: {exc}", url))
        if resp.status_code == 429 and attempt == 0:
            try:
                wait = float(resp.json().get("retry_after") or resp.headers.get("retry-after") or 1)
            except (ValueError, AttributeError):
                wait = 1.0
            time.sleep(max(0.2, min(wait, DISCORD_MAX_429_WAIT_S)))
            continue
        if 200 <= resp.status_code < 300:
            return _discord_result("SENT", http_status=resp.status_code)
        return _discord_result("FAILED", _safe(f"HTTP {resp.status_code}: {resp.text}", url), resp.status_code)
    return _discord_result("FAILED", "HTTP 429: still rate limited after one retry", 429)


def send_discord_alert(message: str, webhook_url: str | None = None) -> dict[str, Any]:
    """Text-only Discord message (cold-chain alarms). Skips cleanly if not configured."""
    url = _discord_url(webhook_url)
    if not url:
        return _discord_result("NOT_CONFIGURED")
    return _discord_post(url, {"payload_json": json.dumps({"content": message[:1900], "allowed_mentions": {"parse": []}})})


def send_discord_files(message: str, paths: list[str], webhook_url: str | None = None) -> dict[str, Any]:
    """Post a message with the given PDF files as real attachments (multipart upload). One request, never repeated
    except for a single retry after HTTP 429."""
    url = _discord_url(webhook_url)
    if not url:
        return _discord_result("NOT_CONFIGURED")
    names = [os.path.basename(p) for p in paths]
    for p in paths:
        if not os.path.isfile(p):
            return _discord_result("FAILED", f"file missing: {os.path.basename(p)}")
        size = os.path.getsize(p)
        if size > DISCORD_MAX_FILE_BYTES:
            return _discord_result("FAILED", f"{os.path.basename(p)} is {size / 1048576:.1f} MB (limit 8 MB)")
    files = []
    try:
        for i, p in enumerate(paths):
            with open(p, "rb") as f:
                files.append((f"files[{i}]", (os.path.basename(p), f.read(), "application/pdf")))
    except OSError as exc:
        return _discord_result("FAILED", f"cannot read PDF: {type(exc).__name__}")
    payload = {"content": message[:1900], "allowed_mentions": {"parse": []},
               "attachments": [{"id": i, "filename": n} for i, n in enumerate(names)]}
    res = _discord_post(url, {"payload_json": json.dumps(payload)}, files)
    res["attachments"] = names
    return res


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