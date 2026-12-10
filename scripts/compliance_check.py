"""Compliance evidence: real tools, approval gate, unseen input. Prints what each step really produced.

Runs on a throwaway database and PDF folder (your demo data is untouched), with no LLM key,
no Discord and no SMTP. Usage: python scripts/compliance_check.py
"""
import os
from pathlib import Path
import re
import sys
import tempfile

tmp = Path(tempfile.mkdtemp(prefix="athar_compliance_"))
os.environ.update({"SQLITE_PATH": str(tmp / "c.db"), "PDF_OUTPUT_DIR": str(tmp / "pdfs"), "GROQ_API_KEY": "",
                   "GEMINI_API_KEY": "", "OPENROUTER_API_KEY": "", "DISCORD_WEBHOOK_URL": "", "SMTP_HOST": ""})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import warnings  # noqa: E402

warnings.filterwarnings("ignore")
from fastapi.testclient import TestClient  # noqa: E402

from backend import main  # noqa: E402
from backend.db import connect  # noqa: E402
from backend.tools import TOOLS  # noqa: E402

ok_all = True


def check(name, ok, detail=""):
    global ok_all
    ok_all &= bool(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


def counts():
    with connect(main.DB_PATH) as c:
        q = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
        return {"inventory_rows": q("SELECT COUNT(*) FROM inventory"), "units": q("SELECT COALESCE(SUM(quantity),0) FROM inventory WHERE status='ACTIVE'"),
                "flagged_rows": q("SELECT COUNT(*) FROM flagged_rows"), "approval_rows": q("SELECT COUNT(*) FROM approval_queue"),
                "documents": q("SELECT COUNT(*) FROM documents"), "stock_movements": q("SELECT COUNT(*) FROM stock_movements"),
                "alarms": q("SELECT COUNT(*) FROM alarms"), "quarantined": q("SELECT COUNT(*) FROM inventory WHERE status='QUARANTINED'"),
                "audit_log": q("SELECT COUNT(*) FROM audit_log")}


def pdfs():
    return sorted(p.name for p in (tmp / "pdfs").glob("*.pdf"))


c = TestClient(main.app)
c.post("/api/demo/reset")

print("\n3. Every tool the agent can call, and what it really produced")
for name, spec in TOOLS.items():
    fn = spec["fn"] if isinstance(spec, dict) and "fn" in spec else spec
    print(f"  - {name}: {getattr(fn, '__module__', '?')}.{getattr(fn, '__name__', '?')}")
steps = [("audit_inventory_files", "Audit the inventory files"), ("forecast_demand", "Forecast demand"),
         ("build_purchase_orders", "Prevent stockouts"), ("triage_expiry", "Check what expires in the next 90 days")]
for tool, goal in steps:
    before = counts()
    run = c.post("/api/agent/run", json={"goal_text": goal}).json()
    after = counts()
    ran = [s["tool"] for s in run["trace"] if s["kind"] == "tool"]
    delta = {k: after[k] - before[k] for k in after if after[k] != before[k]}
    check(f"{tool} ran for goal '{goal}'", tool in ran, f"tools={ran}; DB changes={delta}")
before = counts()
c.post("/api/sensor/simulate", json={"zone": "fridge", "scenario": "breach"})
after = counts()
check("check_cold_chain on a simulated sustained breach", after["alarms"] > before["alarms"] and after["approval_rows"] > before["approval_rows"],
      f"alarms +{after['alarms'] - before['alarms']}, proposals +{after['approval_rows'] - before['approval_rows']}")

print("\n4. Approval gate")
state, files = counts(), pdfs()
pending = [a for a in c.get("/api/approvals").json() if a["status"] == "PENDING_APPROVAL"]
check("proposals waiting, but nothing external happened yet", pending and files == [] and state["documents"] == 0 and state["stock_movements"] == 0
      and state["quarantined"] == 0, f"{len(pending)} pending, PDFs={files}, documents={state['documents']}, stock_movements={state['stock_movements']}")
by_type = {}
for a in pending:
    by_type.setdefault(a["action_type"], []).append(a)
rej = by_type["PURCHASE_ORDER"][0]
c.post(f"/api/approvals/{rej['id']}/decision", json={"decision": "REJECT"})
check("Reject does nothing", counts() == {**state, "audit_log": counts()["audit_log"]} and pdfs() == [],
      f"approval #{rej['id']} rejected; documents, stock and PDFs unchanged")
made = []
for t in ["PURCHASE_ORDER", "EXPIRY_TRIAGE", "COLD_CHAIN_QUARANTINE"]:
    for a in by_type[t][1:] if t == "PURCHASE_ORDER" else by_type[t]:
        r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "APPROVE"}).json()
        made += [d["doc_id"] for d in r["documents"]]
after = counts()
check("Approve executes for real", pdfs() and after["stock_movements"] > 0 and after["quarantined"] > 0,
      f"PDFs: {', '.join(pdfs())}; stock_movements={after['stock_movements']}; quarantined batches={after['quarantined']}")
kinds = {d.split("-")[0] for d in made}
check("all four document types produced", kinds >= {"PO", "TS", "RN", "QT"}, ", ".join(sorted(kinds)))

print("\n5. Unseen input: a brand-new messy file")
unseen = ("Item No|Drug Label|LOT|Use By|Packs|Cost/Pack|Branch|Remarks|Supervisor\n"
          "ATH-1002|Ibuprofen 400mg Tablets (20s)|NEW-01|2027/10/31|40|1.80|BR-1|ok|x\n"
          "ATH-1001|Paracetamol 500mg Tablets (24s)|NEW-02|31.12.2027|25|1.20|BR-1||x\n"
          "ATH-7777|Unknown Cream 30g|NEW-03|2027-06-30|10|2.50|BR-1||x\n"
          "ATH-1006|Omeprazole 20mg Capsules (14s)|NEW-04||12|2.60|BR-1||x\n"
          "ATH-1008|Amlodipine 5mg Tablets (30s)|NEW-05|2027-W40|8|2.40|BR-1||x\n"
          "ATH-1009|Atorvastatin 20mg Tablets (30s)|NEW-06|2027-08-31||4.30|BR-1||x\n"
          "ATH-1011|Salbutamol Inhaler 100mcg|NEW-07|2027-05-31|3 dozen|3.20|BR-7||x\n"
          "ATH-1012|Vitamin D3 Drops 400IU 15ml|NEW-08|07/08/2027|5|6.00|BR-1||x\n"
          ",,,,,,,,\n"
          "ATH-1003|Amoxicillin 500mg Capsules (20s)|NEW-09|2027-09-30|six|3.40|BR-1||x|extra\n")
r = c.post("/api/ingest/upload", json={"filename": "never_seen_before_export.txt", "content": unseen})
res = r.json()
check("no crash", r.status_code == 200, f"HTTP {r.status_code}, status {res.get('status')}")
print(f"  rows: {res.get('rows_total')} total, {res.get('rows_clean')} clean, {res.get('rows_flagged')} flagged; ignored columns: {res.get('ignored_columns')}")
for f in [x for x in c.get("/api/flagged-rows").json() if x["file_name"].endswith("never_seen_before_export.txt")][::-1]:
    print(f"    row {f['row_number']}: {f['reasons']}")
with connect(main.DB_PATH) as conn:
    imported = [r[0] for r in conn.execute("SELECT batch FROM inventory WHERE source_file LIKE '%never_seen_before_export.txt'")]
check("only unambiguous rows imported", set(imported) <= {"NEW-01", "NEW-02"}, f"imported batches: {imported}")
run = c.post("/api/agent/run", json={"goal_text": "Prevent stockouts at BR-1"}).json()
check("agent runs on the new data", not any(s.get("status") == "error" for s in run["trace"]), run["summary"][:120])

print("\n2b. Generated PDFs: no personal data, no medical advice")
try:
    import pymupdf
except ImportError:
    pymupdf = None
if pymupdf:
    bad = []
    for p in sorted((tmp / "pdfs").glob("*.pdf")):
        text = "".join(pg.get_text() for pg in pymupdf.open(p))
        if re.search(r"[\w.+-]+@[\w-]+\.\w+|\+?962\d|07[789]\d{7}|patient|dosage|\bdose\b", text, re.I):
            bad.append(p.name)
    check(f"{len(pdfs())} PDFs scanned for e-mail, phone, patient and dosage text", not bad, f"hits: {bad}" if bad else "none found")
else:
    print("  (skipped: pip install pymupdf to scan PDF text)")

print(f"\nRESULT: {'PASS' if ok_all else 'FAIL'}   (scratch data in {tmp})")
sys.exit(0 if ok_all else 1)
