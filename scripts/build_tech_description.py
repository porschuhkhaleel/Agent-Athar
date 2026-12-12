"""Build the 2-page Technical Description PDF (same visual template as the approval documents).

Usage: python scripts/build_tech_description.py   ->  docs/Technical_Description.pdf
"""
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fpdf.fonts import FontFace  # noqa: E402
from backend.pdfs import INK, LINE, MUTED, SOFT_RED, SOFT_TEAL, TEAL, RED, ZEBRA, _AtharPDF, _txt  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "docs" / "Technical_Description.pdf"


class _Spec:
    doc_id = "TD-2026-01"
    title = "Technical Description"
    accent = TEAL
    approved_at = datetime.now(timezone.utc).isoformat()


class TechPDF(_AtharPDF):
    def footer(self) -> None:
        self.set_y(-16)
        self.set_draw_color(*LINE)
        self.line(15, self.get_y(), 195, self.get_y())
        self.ln(1.5)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(*MUTED)
        self.cell(140, 4, "Agent Athar - RoboCraft 2.0.0 Phase 2 (Pharmacy & Medicine) - synthetic data only - no medical advice")
        self.cell(40, 4, f"Page {self.page_no()} of {{nb}}", align="R")


pdf = TechPDF(_Spec())
pdf.set_auto_page_break(auto=True, margin=20)
pdf.add_page()


def h(text: str) -> None:
    pdf.ln(1.5)
    pdf.set_font("Helvetica", "B", 10.5)
    pdf.set_text_color(*TEAL)
    pdf.cell(0, 5.5, _txt(text), new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(*LINE)
    pdf.line(15, pdf.get_y(), 195, pdf.get_y())
    pdf.ln(1.2)
    pdf.set_text_color(*INK)


def p(text: str, size: float = 8.6) -> None:
    pdf.set_font("Helvetica", "", size)
    pdf.multi_cell(0, 4.05, _txt(text), new_x="LMARGIN", new_y="NEXT", markdown=True)
    pdf.ln(0.6)


def bullets(items: list[str], size: float = 8.4) -> None:
    pdf.set_font("Helvetica", "", size)
    for it in items:
        pdf.set_x(17)
        pdf.cell(3.5, 4, "-")
        pdf.multi_cell(174, 4, _txt(it), new_x="LMARGIN", new_y="NEXT", markdown=True)
    pdf.ln(0.6)


def table(head: list[str], rows: list[list[str]], widths: tuple[int, ...]) -> None:
    pdf.set_font("Helvetica", "", 8)
    pdf.set_draw_color(*LINE)
    with pdf.table(col_widths=widths, line_height=3.9, padding=(0.9, 1.4), headings_style=FontFace(emphasis="BOLD", color=INK, fill_color=SOFT_TEAL),
                   first_row_as_headings=True, borders_layout="HORIZONTAL_LINES", cell_fill_color=ZEBRA,
                   cell_fill_mode="ROWS", text_align="LEFT") as t:
        r = t.row()
        for c in head:
            r.cell(_txt(c))
        for row in rows:
            r = t.row()
            for c in row:
                r.cell(_txt(c))
    pdf.ln(1.5)


def box(title: str, lines: list[str], color, soft) -> None:
    pdf.set_fill_color(*soft)
    pdf.set_draw_color(*color)
    y0 = pdf.get_y()
    pdf.set_font("Helvetica", "", 8.3)
    text = "\n".join(f"- {_txt(x)}" for x in lines)
    # measure, then draw the box behind the text
    n = len(pdf.multi_cell(172, 3.95, text, dry_run=True, output="LINES", markdown=True))
    height = 7 + n * 3.95 + 2
    if y0 + height > 277:
        pdf.add_page()
        y0 = pdf.get_y()
    pdf.rect(15, y0, 180, height, style="DF", round_corners=True, corner_radius=1.5)
    pdf.set_xy(19, y0 + 1.8)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*color)
    pdf.cell(0, 4.5, _txt(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "", 8.3)
    pdf.set_x(19)
    pdf.multi_cell(172, 3.95, text, new_x="LMARGIN", new_y="NEXT", markdown=True)
    pdf.set_y(y0 + height + 2)


h("1. Problem and solution")
p("Jordanian pharmacies lose money to stockouts, expired stock and broken cold chains, and their inventory data arrives as "
  "inconsistent exports. **Agent Athar** is an autonomous supply agent: given a goal in English or Arabic "
  "(e.g. \"Prevent stockouts at BR-1\"), it decides which tools the goal needs, runs them on the current database and "
  "turns the results into concrete proposals. **Every irreversible action waits at a pharmacist approval gate "
  "(Approve / Edit / Reject).** Only after approval does the system write a PDF document, change stock and send optional "
  "notifications. The only unapproved action is a non-destructive cooling-failure alarm. Scope is supply only: inventory, "
  "expiry, storage and ordering. Medical questions (dosing, treatments, alternatives, patients) are refused.")

h("2. Architecture")
table(["Layer", "What it does"], [
    ["Dashboard (React, Vite, Tailwind)", "Goal box, approval cards, agent trace, cold-chain monitor, data audit upload, activity log. Shows LLM vs offline mode and Simulator vs Arduino honestly."],
    ["API (FastAPI, Pydantic)", "Validated endpoints, localhost-only CORS, JSON errors (no 500 pages), health with mode/sensor/DB/PDF status, demo reset."],
    ["Agent (planner.py)", "Safety screen -> LLM tool-calling loop (max 8 steps) or offline intent planner; per-step fallback; every step logged with who decided it."],
    ["Background monitor (worker.py)", "Runs without the dashboard: reads the Arduino every 5 s, checks the cold chain every 30 s (new breach or due escalation -> agent run), and runs the full goal when a new export lands in data/inbox."],
    ["Tools (tools.py)", "audit_inventory_files, forecast_demand, build_purchase_orders, triage_expiry, check_cold_chain. Real SQL and file reads; proposals deduplicated."],
    ["Execution (actions.py, pdfs.py)", "On approval: PO / transfer sheet / return notice / quarantine ticket PDFs (fpdf2), stock movements, quarantine status. The one PDF goes out in-app (always) and to Discord as an attachment (if configured)."],
    ["Storage (SQLite, WAL)", "Products, suppliers, sales history, inventory, flagged rows, approval queue, documents, alarms, audit log. This is the agent's memory."],
    ["Sensor node (Arduino)", "DHT11 + buzzer sketch, JSON over serial at 9600 baud; BUZZ_ON / BUZZ_OFF commands. Simulator is the default."],
], (45, 135))

h("3. How the agent works")
bullets([
    "**Goal -> plan.** A safety screen refuses medical and off-topic goals with no tool calls. In **LLM mode** (Groq, Gemini or OpenRouter key present) the model "
    "receives tool schemas and chooses the next tool; unknown tools and invalid arguments are rejected and logged. In **offline mode** (no key, bad key, timeout, "
    "rate limit) keyword intents in English and Arabic map the goal to tools, e.g. \"check expiry only\" never creates purchase orders. If the LLM fails mid-run, "
    "the remaining tools run offline and the trace says so. Calls time out after 15 s with one retry. A scope guard and a coverage check keep the model's run at the goal's scope.",
    "**File audit.** CSV/JSON exports with different headers, delimiters and date formats are normalised. Blank or negative quantities, unknown units, "
    "missing/impossible/ambiguous dates (03/04/2027 is never guessed), unknown or changed SKU codes, name mismatches, duplicates, unknown branches and "
    "expired stock are flagged to a human queue; only clean rows are imported.",
    "**Forecast and bundling.** Monthly burn rate (3-month average, so autumn/winter rises count), 3- vs 6-month trend, days of stock = (on hand + on order) / daily rate. Lines "
    "below lead time + 14 days are reordered to cover lead time + 30 days, bundled per supplier and topped up with the smallest pull-forward needed "
    "to reach the supplier minimum (50-75 JOD). A planted seasonal spike (nasal spray, winter) is caught at 14 days of cover where a 6-month average would show 17 and wait. Approval of an order below the minimum is refused unless the pharmacist explicitly overrides it (logged, printed on the PDF).",
    "**Expiry triage.** For each batch expiring within the 6-month horizon, FEFO estimates what will sell in time; the rest is either transferred to the branch "
    "that can sell it (value minus 2 JOD handling) or returned to the supplier if its return window allows (6 months / 3 months / none, at its credit %). "
    "The option preserving more JOD wins; batches with no option are held for a human.",
    "**Cold chain.** A breach needs at least 3 consecutive out-of-range readings over at least 10 minutes (fridge 2-8 C, room <= 25 C); shorter door-open "
    "blips are ignored. Store open: local buzzer. Store closed, or unacknowledged after 5 minutes: remote alert with the temperature curve, "
    "affected batches and JOD at risk, raised by the background monitor within one 30-second check. A quarantine proposal waits for approval.",
])

h("4. Evidence (all reproducible from the README)")
table(["Check", "Result"], [
    ["pytest (82 tests)", "82 pass (on a clean install 2 skip: live Groq test without a key, PDF-text check without pymupdf): supplier-minimum block and logged override, messy JSON shapes (nested, NDJSON, keyed, Arabic) and 3 new sample files, offline goal-text mapping (English + Arabic), PDF delivery in-app + Discord (sent once; none on reject/re-approve; in-app works when Discord fails), live Groq key vs offline parity, parser on planted and unseen files, bundles >= minimum, seasonal spike, approval gate, blip vs breach, background escalation and inbox runs, offline vs fake-key fallback with identical proposals, scripted LLM loop, refusals, idempotency."],
    ["scripts/selfcheck.py", "PASS: seed -> agent -> reject -> approve -> PDF on disk -> DB updated (13 checks)."],
    ["scripts/compliance_check.py", "PASS: every tool produces real DB rows or files; nothing external before Approve; Reject changes nothing; unseen pipe-delimited file flagged row by row."],
    ["Clean checkout", "Fresh clone + new virtualenv: seed, self-check, tests and frontend build all succeed following the README only."],
    ["Planted demo data", "Composite goal: 3 purchase orders (each >= supplier minimum), 3 expiry-triage proposals, 38 flagged rows from 5 messy files (2 planted 12-row files plus Arabic CSV, TSV and nested JSON); 90-row clean inventory imported with 0 flags."],
], (45, 135))

h("5. Data source statement")
p("All data is **synthetic**, generated by scripts/generate_data.py with seed 42: 30 SKUs with generic product names, 3 fictional distributors, "
  "a warehouse (WH-MAIN) and 2 branches (BR-1 ~65% of sales, BR-2 ~35%), 720 sales rows over 6 months, and inventory exports with deliberately planted errors. No real pharmacy, supplier, customer or patient data "
  "is used. No personal data is stored; approvals record \"Pharmacist on duty\". Sensor readings are simulated and labelled \"Simulator\" unless an "
  "Arduino is connected in serial mode.")

h("6. Hardware status")
p("The Arduino sketch (DHT11 on pin 2, buzzer on pin 8) and the serial code path (SENSOR_MODE=serial, \"Read Arduino now\", BUZZ_ON/BUZZ_OFF) are written. "
  "**Live serial test with a physical board: not done at the time of writing.** The demo runs in simulated mode; the tools that react to the readings "
  "(breach detection, alarm, quarantine proposal, PDF) are the same real code in both modes.")

box("Not implemented / limitations (honest list)", [
    "No goods-receipt step: an approved purchase order counts as \"on order\" for 30 days instead of being received into stock.",
    "Uploading a file adds batches; there is no full stocktake reconciliation that replaces a branch's stock.",
    "Rows without a batch number are imported as NO-BATCH-<expiry date> (a visible marker, decided by the team): such units cannot be traced by batch in a recall.",
    "E-mail dispatch is implemented but was not tested with real SMTP credentials. Discord (PDF attached) was tested end-to-end on Dec 11 with a real webhook.",
    "LLM mode was run end-to-end with a real Groq key (openai/gpt-oss-120b): the model picks tools and writes the run summary. The model tends to narrow goals to one site, "
    "so a scope guard and a coverage check keep its proposals identical to offline mode. Free-tier rate limits (8,000 tokens/min) can push a second run in the same minute to offline.",
    "Proposal reasoning text is generated from templates filled with real numbers in both modes; only the run summary is LLM-written in LLM mode.",
    "Forecasting uses a 3-month rate and a 3- vs 6-month trend: it follows a seasonal rise once it shows in recent sales, but has no year-over-year seasonal model or promotions. Transfer cost (2 JOD) and supplier credit rates are assumptions.",
    "Differences from the Phase 1 proposal: sales rows are dated twice a month (720 rows) rather than per transaction; the dashboard is React in JavaScript rather than TypeScript; a branch that is short does not first pull from WH-MAIN (it gets a purchase order).",
    "No login: a local single-user package bound to 127.0.0.1. A real deployment needs pharmacist authentication on approvals.",
    "Store open/closed is a manual switch, not opening hours. PDFs are English only (no Arabic shaping).",
    "Arduino sketch also chirps on any single out-of-range reading as a local failsafe; the blip filter applies in the backend only.",
    "A legacy patient-chat prototype (outside the proposal) is disabled by default and not part of the demo.",
], RED, SOFT_RED)

OUT.parent.mkdir(parents=True, exist_ok=True)
pdf.output(str(OUT))
print(f"{OUT}  pages={pdf.page_no()}")
