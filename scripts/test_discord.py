"""Send one sample PDF to the Discord webhook configured in .env, as a real attachment.

    python scripts/test_discord.py

Prints PASS or FAIL with the HTTP status, or "skipped" when DISCORD_WEBHOOK_URL is not set.
The webhook URL is read from the environment only and is never printed.
The sample is a clearly labelled TEST document with synthetic data; it touches no database.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402  (loads .env)
from backend.notifier import send_discord_files  # noqa: E402
from backend.pdfs import DocSpec, render_document, to_amman  # noqa: E402


def main() -> int:
    if not config.discord_configured():
        print("skipped: DISCORD_WEBHOOK_URL is not set (the app works without it; PDFs stay available in-app)")
        return 0
    now = datetime.now(timezone.utc).isoformat()
    spec = DocSpec(
        doc_id="TEST-0001", title="Delivery Test", status="TEST",
        from_block=("From", ["Agent Athar", "scripts/test_discord.py"]),
        to_block=("To", ["Discord channel", "configured webhook"]),
        approved_by="(test, no approval)", approved_at=now, proposal_ref="none",
        rows=[["SKU-101", "Paracetamol 500mg Tablets (24s)", "TEST", "-", "1", "1.20", "1.20"]],
        grand_total_label="Test total", grand_total_jod=1.20,
        reasoning="Connectivity test of the Discord PDF channel. Synthetic data; not an order.",
    )
    pdf = render_document(spec, Path(tempfile.mkdtemp(prefix="athar_discord_")) / "TEST-0001.pdf")
    res = send_discord_files(f"[AGENT ATHAR] Delivery test: TEST-0001 (sample PDF) at {to_amman(None)}. Not an order.", [str(pdf)])
    print(f"sample PDF: {pdf} ({pdf.stat().st_size} bytes)")
    if res["status"] == "SENT":
        print(f"PASS: Discord accepted the PDF attachment (HTTP {res['http_status']})")
        return 0
    print(f"FAIL: {res['label']}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
