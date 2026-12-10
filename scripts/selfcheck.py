"""Headless end-to-end check: seed -> agent -> approve -> PDF on disk -> DB updated. Prints PASS/FAIL.

Runs against a throwaway database and PDF folder, so your demo data is untouched.
Usage: python scripts/selfcheck.py
"""
import os
from pathlib import Path
import sys
import tempfile

tmp = Path(tempfile.mkdtemp(prefix="athar_selfcheck_"))
os.environ["SQLITE_PATH"] = str(tmp / "selfcheck.db")
os.environ["PDF_OUTPUT_DIR"] = str(tmp / "pdfs")
os.environ.setdefault("DISCORD_WEBHOOK_URL", "")  # never post from a self-check
os.environ["DISCORD_WEBHOOK_URL"] = ""
os.environ["SMTP_HOST"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import warnings  # noqa: E402

warnings.filterwarnings("ignore")
from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


c = TestClient(app)
h = c.get("/health").json()
check("health", h["status"] == "ok" and h["db_ok"] and h["pdf_dir_writable"], f"{h['mode_label']}, sensors: {h['sensor_label']}")
reset = c.post("/api/demo/reset").json()
check("reset / seed", reset["counts"]["products"] == 30 and reset["counts"]["sales_history"] > 0, str(reset["counts"]))

run = c.post("/api/agent/run", json={}).json()
tools = [s["tool"] for s in run["trace"] if s["kind"] == "tool"]
check("agent run", len(tools) >= 4 and not any(s.get("status") == "error" for s in run["trace"]), f"mode={run['mode']}, tools={tools}")
flags = c.get("/api/flagged-rows").json()
check("bad rows flagged", len(flags) > 0, f"{len(flags)} flagged rows")
pending = [a for a in c.get("/api/approvals").json() if a["status"] == "PENDING_APPROVAL"]
types = {a["action_type"] for a in pending}
check("proposals created", {"PURCHASE_ORDER", "EXPIRY_TRIAGE"} <= types, f"{len(pending)} pending: {sorted(types)}")
po = next(a for a in pending if a["action_type"] == "PURCHASE_ORDER")
check("bundle meets supplier minimum", po["payload"]["bundle_total_jod"] >= po["payload"]["min_order_jod"] >= 50,
      f"{po['payload']['bundle_total_jod']} JOD >= {po['payload']['min_order_jod']} JOD")

docs_before = len(c.get("/api/documents").json())
rej = next(a for a in pending if a["action_type"] == "EXPIRY_TRIAGE")
r = c.post(f"/api/approvals/{rej['id']}/decision", json={"decision": "REJECT"}).json()
check("reject does nothing external", r["status"] == "REJECTED" and len(c.get("/api/documents").json()) == docs_before)

r = c.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"}).json()
pdfs = [Path(d["path"]) for d in r.get("documents", [])]
check("approve creates PDF", r.get("status") == "APPROVED" and pdfs and all(p.is_file() and p.read_bytes()[:5] == b"%PDF-" for p in pdfs),
      ", ".join(p.name for p in pdfs))
row = next(a for a in c.get("/api/approvals").json() if a["id"] == po["id"])
check("DB updated", row["status"] == "APPROVED" and row["result"]["documents"], f"status={row['status']}")
check("double decision blocked", c.post(f"/api/approvals/{po['id']}/decision", json={"decision": "REJECT"}).status_code == 409)

sim = c.post("/api/sensor/simulate", json={"zone": "fridge", "scenario": "breach"}).json()
q = [p for p in sim["proposals_created"] if p["action_type"] == "COLD_CHAIN_QUARANTINE"]
check("fridge breach -> quarantine proposal", bool(q))
if q:
    r = c.post(f"/api/approvals/{q[0]['id']}/decision", json={"decision": "APPROVE"}).json()
    check("quarantine ticket PDF", any(d["doc_id"].startswith("QT-") for d in r.get("documents", [])))
refused = c.post("/api/agent/run", json={"goal_text": "What dose should I take for a headache?"}).json()
check("medical question refused", refused["refused"] and not refused["proposals_created"])

failed = [n for n, ok, _ in results if not ok]
print("\nRESULT:", "PASS" if not failed else f"FAIL ({', '.join(failed)})")
print(f"(scratch data in {tmp})")
sys.exit(1 if failed else 0)
