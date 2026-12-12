"""Build the 2-page Technical Description PDF for the RoboCraft Phase 2 judges.

Same look as the approval documents (backend/pdfs.py): Helvetica, teal accent, shape-drawn logo.
Printable in black and white: every colour cue is also carried by text or line weight.

Usage: python scripts/build_tech_description.py   ->  docs/Technical_Description.pdf
"""
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fpdf.fonts import FontFace  # noqa: E402
from backend.pdfs import AMMAN_TZ, GREEN, INK, LINE, MUTED, RED, SOFT_TEAL, TEAL, ZEBRA, _AtharPDF, _txt  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "docs" / "Technical_Description.pdf"
DOC_ID = "TD-2026-01"
TEAM_ID = "RC2-QRA53RDN"
ISSUED = datetime.now(timezone.utc).astimezone(AMMAN_TZ).strftime("%Y-%m-%d")
AMBER = (161, 72, 8)
ARROW = (71, 85, 105)

BODY = 9.2      # body text size (pt)
SMALL = 8.6     # table text size (pt)
LH = 4.45       # body line height (mm)
X0, W = 15, 180  # left margin, text width (mm)


class _Spec:
    doc_id = DOC_ID
    title = "Technical Description"


class TechPDF(_AtharPDF):
    def header(self) -> None:
        if self.page_no() == 1:
            # Header band: light teal panel (prints near-white) with a solid teal bar underneath.
            self.set_fill_color(*SOFT_TEAL)
            self.rect(X0, 10, W, 27, style="F")
            self.set_fill_color(*TEAL)
            self.rect(X0, 37, W, 1.6, style="F")
            self._logo(19, 14.5, 14)
            self.set_xy(37, 14.2)
            self.set_text_color(*INK)
            self.set_font("Helvetica", "B", 17)
            self.cell(80, 8, "Agent Athar")
            self.set_xy(37, 22.5)
            self.set_font("Helvetica", "", 9)
            self.set_text_color(*MUTED)
            self.cell(80, 4.5, "Autonomous pharmacy supply agent - Jordan")
            self.set_xy(37, 27.2)
            self.cell(80, 4.5, "RoboCraft 2.0.0 - Phase 2 - Pharmacy & Medicine")

            self.set_xy(105, 13.5)
            self.set_font("Helvetica", "B", 14)
            self.set_text_color(*TEAL)
            self.cell(86, 7, "TECHNICAL DESCRIPTION", align="R")
            self.set_text_color(*INK)
            for i, (label, value) in enumerate((("Document", f"No. {DOC_ID}"), ("Team ID", TEAM_ID), ("Issued", ISSUED))):
                self.set_xy(105, 21.2 + i * 4.6)
                self.set_font("Helvetica", "", 8.8)
                self.set_text_color(*MUTED)
                self.cell(58, 4.6, label, align="R")
                self.set_font("Helvetica", "B", 9)
                self.set_text_color(*INK)
                self.cell(28, 4.6, _txt(value), align="R")
            self.set_y(43)
        else:
            # Slim running header on page 2.
            self.set_xy(X0, 11)
            self.set_font("Helvetica", "B", 10)
            self.set_text_color(*TEAL)
            self.cell(90, 5, "Agent Athar - Technical Description")
            self.set_font("Helvetica", "", 8.8)
            self.set_text_color(*MUTED)
            self.cell(90, 5, _txt(f"No. {DOC_ID}   Team ID {TEAM_ID}"), align="R")
            self.set_fill_color(*TEAL)
            self.rect(X0, 17, W, 0.9, style="F")
            self.set_y(22)
        self.set_text_color(*INK)

    def footer(self) -> None:
        self.set_y(-15)
        self.set_draw_color(*LINE)
        self.set_line_width(0.2)
        self.line(X0, self.get_y(), X0 + W, self.get_y())
        self.ln(1.6)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*MUTED)
        self.cell(150, 4, _txt(f"Agent Athar - Team ID {TEAM_ID} - synthetic data only - no medical advice"))
        self.cell(30, 4, f"Page {self.page_no()} of {{nb}}", align="R")


pdf = TechPDF(_Spec())
pdf.set_auto_page_break(auto=True, margin=20)  # anything past the footer spills to a 3rd page (checked below)
pdf.add_page()


# ---------- text helpers ----------
def heading(num: int, text: str) -> None:
    pdf.ln(2.2)
    y = pdf.get_y()
    pdf.set_fill_color(*TEAL)
    pdf.rect(X0, y, 6.2, 6.2, style="F", round_corners=True, corner_radius=1)
    pdf.set_xy(X0, y + 0.2)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(6.2, 5.8, str(num), align="C")
    pdf.set_xy(X0 + 8.5, y)
    pdf.set_font("Helvetica", "B", 11.5)
    pdf.set_text_color(*INK)
    pdf.cell(0, 6.2, _txt(text))
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.25)
    pdf.line(X0, y + 7.8, X0 + W, y + 7.8)
    pdf.set_y(y + 9.6)


def para(text: str, size: float = BODY) -> None:
    pdf.set_font("Helvetica", "", size)
    pdf.set_text_color(*INK)
    pdf.multi_cell(W, LH, _txt(text), new_x="LMARGIN", new_y="NEXT", markdown=True, align="L")
    pdf.ln(1.2)


def bullets(items: list[str], size: float = BODY) -> None:
    pdf.set_font("Helvetica", "", size)
    pdf.set_text_color(*INK)
    for it in items:
        y = pdf.get_y()
        pdf.set_fill_color(*TEAL)
        pdf.rect(X0 + 1, y + 1.65, 1.4, 1.4, style="F")
        pdf.set_xy(X0 + 4.5, y)
        pdf.multi_cell(W - 4.5, LH, _txt(it), new_x="LMARGIN", new_y="NEXT", markdown=True, align="L")
        pdf.ln(0.7)
    pdf.ln(0.6)


def table(head: list[str], rows: list[list], widths: tuple, first_bold: bool = True, align=None) -> None:
    """rows: list of cells; a cell may be (text, FontFace) to style it."""
    pdf.set_font("Helvetica", "", SMALL)
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.2)
    pdf.set_fill_color(*ZEBRA)
    with pdf.table(col_widths=widths, line_height=4.1, padding=(1.05, 1.6), width=W,
                   headings_style=FontFace(emphasis="BOLD", color=INK, fill_color=SOFT_TEAL),
                   first_row_as_headings=True, borders_layout="HORIZONTAL_LINES", cell_fill_color=ZEBRA,
                   cell_fill_mode="ROWS", text_align=align or "LEFT", v_align="TOP") as t:
        r = t.row()
        for c in head:
            r.cell(_txt(c))
        for row in rows:
            r = t.row()
            for i, c in enumerate(row):
                if isinstance(c, tuple):
                    r.cell(_txt(c[0]), style=c[1])
                elif i == 0 and first_bold:
                    r.cell(_txt(c), style=FontFace(emphasis="BOLD", color=INK))
                else:
                    r.cell(_txt(c))
    pdf.ln(2)


# ---------- architecture diagram (shapes only) ----------
def node(x: float, y: float, w: float, h: float, title: str, sub: str = "", gate: bool = False) -> None:
    pdf.set_draw_color(*TEAL)
    pdf.set_line_width(0.75 if gate else 0.35)
    pdf.set_fill_color(*(SOFT_TEAL if gate else (255, 255, 255)))
    pdf.rect(x, y, w, h, style="DF", round_corners=True, corner_radius=1.6)
    pdf.set_font("Helvetica", "B", 8.8)
    t_lines = pdf.multi_cell(w - 3, 3.9, _txt(title), align="C", dry_run=True, output="LINES")
    pdf.set_font("Helvetica", "", 8.2)
    s_lines = pdf.multi_cell(w - 3, 3.6, _txt(sub), align="C", dry_run=True, output="LINES") if sub else []
    block = len(t_lines) * 3.9 + len(s_lines) * 3.6 + (0.6 if sub else 0)
    pdf.set_xy(x + 1.5, y + (h - block) / 2)
    pdf.set_font("Helvetica", "B", 8.8)
    pdf.set_text_color(*INK)
    pdf.multi_cell(w - 3, 3.9, _txt(title), align="C", new_x="LEFT", new_y="NEXT")
    if sub:
        pdf.set_x(x + 1.5)
        pdf.ln(0.6)
        pdf.set_x(x + 1.5)
        pdf.set_font("Helvetica", "", 8.2)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(w - 3, 3.6, _txt(sub), align="C", new_x="LEFT", new_y="NEXT")
    pdf.set_text_color(*INK)


def arrow(x1: float, y1: float, x2: float, y2: float, both: bool = False) -> None:
    import math
    pdf.set_draw_color(*ARROW)
    pdf.set_fill_color(*ARROW)
    pdf.set_line_width(0.35)
    ang = math.atan2(y2 - y1, x2 - x1)
    head, half = 2.0, 1.05

    def tip(xt, yt, a):
        bx, by = xt - head * math.cos(a), yt - head * math.sin(a)
        return [(xt, yt), (bx + half * math.sin(a), by - half * math.cos(a)), (bx - half * math.sin(a), by + half * math.cos(a))]

    sx, sy = (x1 + head * math.cos(ang), y1 + head * math.sin(ang)) if both else (x1, y1)
    pdf.line(sx, sy, x2 - head * math.cos(ang), y2 - head * math.sin(ang))
    pdf.polygon(tip(x2, y2, ang), style="F")
    if both:
        pdf.polygon(tip(x1, y1, ang + math.pi), style="F")


def diagram(top: float) -> float:
    h_in, gap_in = 11.5, 3.0
    tall = 3 * h_in + 2 * gap_in  # 40.5 mm
    # Column A: inputs
    ax, aw = X0, 33
    inputs = [("Dashboard (React)", "goal, approvals"), ("Inventory files", "CSV / JSON exports"),
              ("Sensor node", "Arduino or simulator")]
    for i, (t, s) in enumerate(inputs):
        node(ax, top + i * (h_in + gap_in), aw, h_in, t, s)
    # Column B: API + background monitor
    bx, bw = 55, 31
    node(bx, top, bw, tall, "FastAPI", "REST API\n\nBackground monitor: sensor 5 s, cold chain 30 s, inbox 60 s")
    # Column C: agent planner over tools + SQLite
    cx, cw, ch = 93, 36, 17.5
    node(cx, top, cw, ch, "Agent planner", "LLM (Groq) or offline planner")
    node(cx, top + tall - ch, cw, ch, "5 tools + SQLite", "audit, forecast, order, expiry, cold chain")
    # Column D: approval gate
    dx, dw = 136, 26
    node(dx, top + 6, dw, tall - 12, "Pharmacist approval gate", "Approve\nEdit\nReject", gate=True)
    # Column E: execution and delivery
    ex, ew, eh = 169, 26, 17.5
    node(ex, top, ew, eh, "Execution", "PDF, stock updates")
    node(ex, top + tall - eh, ew, eh, "Delivery", "in-app, Discord, e-mail")
    # Arrows
    for i in range(3):
        yc = top + i * (h_in + gap_in) + h_in / 2
        arrow(ax + aw, yc, bx, yc)
    arrow(bx + bw, top + ch / 2, cx, top + ch / 2)
    arrow(cx + cw / 2, top + ch, cx + cw / 2, top + tall - ch, both=True)
    arrow(cx + cw, top + tall / 2, dx, top + tall / 2)
    arrow(dx + dw, top + ch / 2, ex, top + ch / 2)
    arrow(ex + ew / 2, top + eh, ex + ew / 2, top + tall - eh)
    return top + tall


# ================= PAGE 1 =================
para("**Agent Athar** is an autonomous supply agent for a small Jordanian pharmacy chain (a warehouse and two branches). "
     "From a goal in English or Arabic, it audits messy inventory files, forecasts demand, triages expiring stock and watches "
     "the cold chain, then proposes actions that a pharmacist approves, edits or rejects. It gives no medical advice.")

heading(1, "System architecture")
end = diagram(pdf.get_y() + 1)
pdf.set_y(end + 4)
bullets([
    "**Trigger.** A goal typed in the dashboard, or the background monitor on its own: a new inbox file or a cold-chain breach.",
    "**Plan and act.** The planner (LLM or offline) calls the 5 tools, which read and write SQLite, the agent's memory.",
    "**Stop for a human.** Each result becomes a proposal in the approval queue; nothing leaves the system before a pharmacist "
    "decides. Only the cooling-failure alarm (buzzer or remote alert) runs without approval: it changes no stock, orders or documents (it only records the alarm).",
    "**Execute.** On approval: one PDF and the stock updates, then delivery in-app and, if configured, to Discord and e-mail.",
])

heading(2, "External tools and their roles")
ok = FontFace(color=INK)
table(["Tool", "Role in Agent Athar", "Status"], [
    ["Groq API (openai/gpt-oss-120b)", "Chooses the next agent tool and writes the run summary", "Used, tested live"],
    ["Gemini, OpenRouter APIs", "Alternative LLM providers on the same code path", "Supported, not tested live"],
    ["Discord webhook", "Receives each approved PDF as an attachment", "Used, tested live"],
    ["SMTP e-mail", "Optional second delivery channel for approved PDFs", "Built, not tested live"],
    ["Arduino, DHT11, buzzer (pyserial)", "Fridge and room temperature; local buzzer alarm", "Built, board not tested"],
    ["FastAPI, Pydantic, httpx", "Validated REST API, background monitor, outbound calls", "Used"],
    ["SQLite (WAL)", "Inventory, proposals, alarms, audit log", "Used"],
    ["fpdf2", "Order, transfer, return and quarantine PDFs", "Used"],
    ["React, Vite, Tailwind", "Dashboard: goal box, approval cards, agent trace, sensors", "Used"],
], (52, 88, 40))

heading(3, "Language model and why we chose it")
para("**Engine:** Groq API with **openai/gpt-oss-120b**. Gemini (gemini-2.5-flash) and OpenRouter are supported "
     "alternatives on the same OpenAI-compatible code path.")
bullets([
    "**Tool calling.** The model gets the 5 tool schemas and picks the next call; unknown tools and bad arguments are rejected and logged.",
    "**Free tier.** About 8,000 tokens per minute at no cost, enough for a pilot; tested end-to-end with a real key.",
    "**Speed.** Each call must answer within 15 s (one retry); reasoning effort is set to low to keep calls short.",
    "**No single-provider dependence.** No key, a bad key, a timeout, a rate limit or no internet: an offline planner "
    "(English and Arabic keywords) runs the same tools. Tests show both modes give the same proposals.",
])

# ================= PAGE 2 =================
pdf.add_page()

heading(4, "Human approval point")
para("Every purchase order, transfer, supplier return and quarantine waits as an **approval card** on the dashboard, showing:")
bullets([
    "the action and its JOD value, with key facts (supplier minimum met or not, lead time, expiry horizon);",
    "a line table (item, site, batch, expiry, stock left, quantity, line total) and the agent's reasoning with real numbers;",
    "beside it, the agent trace: every step, and whether the LLM or the offline planner decided it.",
])
green = FontFace(emphasis="BOLD", color=GREEN)
table(["Decision", "What happens"], [
    [("Approve", green), "One PDF is generated, stock is updated, and the PDF is delivered in-app and, if configured, to Discord and e-mail."],
    [("Edit", green), "The pharmacist changes quantities first; the edited version is approved and executed the same way."],
    [("Reject", FontFace(emphasis="BOLD", color=RED)), "Nothing external happens. A second decision on any card is refused."],
], (24, 156))
para("An order below a supplier's minimum is blocked unless the pharmacist ticks an override (logged and printed on the PDF).")

heading(5, "What was done, partly done and not done")
done = FontFace(emphasis="BOLD", color=GREEN)
part = FontFace(emphasis="BOLD", color=AMBER)
nope = FontFace(emphasis="BOLD", color=RED)
table(["Status", "Item"], [
    [("Done", done), "Goal-driven agent with 5 real tools; LLM mode (Groq, tested live) and offline mode give the same proposals; "
                     "approval gate; 4 PDF types; in-app and Discord delivery (tested live); messy-file audit; background monitor."],
    [("Partly", part), "LLM role: the model picks tools and writes the run summary; proposal reasoning is template text with real numbers. "
                       "A scope guard keeps it on the goal. On the free tier, a second run within a minute may fall back to offline."],
    [("Partly", part), "Arduino: sketch and serial code are written, but not yet tested with a physical board; the demo uses the simulator. "
                       "The sketch buzzes on any single out-of-range reading; blip filtering runs in the backend."],
    [("Partly", part), "Forecast: 3-month rate and 3- vs 6-month trend, with no year-over-year seasonality or promotions. "
                       "The 2\u00a0JOD transfer cost and supplier credit rates are assumptions."],
    [("Partly", part), "Import adds batches; there is no full stocktake reconciliation. Rows without a batch number import as "
                       "NO-BATCH-<expiry> and cannot be traced in a recall."],
    [("Not done", nope), "Goods receipt (approved orders count as on order for 30 days); login (single user on 127.0.0.1); "
                         "e-mail tested with real SMTP; opening-hours schedule (manual open/closed switch); Arabic PDFs."],
    [("Not done", nope), "From the Phase 1 plan: per-transaction sales rows (we date them twice a month), a TypeScript dashboard "
                         "(it is JavaScript), and pulling stock from WH-MAIN before ordering. The old patient-chat prototype is off."],
], (22, 158))

heading(6, "Estimated monthly operating cost")
table(["Component", "Pilot (what we built)", "Scaled deployment (estimate)"], [
    ["LLM API", "$0 (Groq free tier)", "about $5-8"],
    ["Hosting and database", "$0 (local PC + SQLite)", "about $5-7 (entry-level VPS)"],
    ["E-mail, webhook, alerts", "$0", "$0-5 (optional SMS fallback)"],
    ["PDF and frontend stack", "$0 (open source)", "$0"],
    [("Total per month", FontFace(emphasis="BOLD", color=INK)), ("0 + 0 + 0 + 0 = $0", FontFace(emphasis="BOLD", color=INK)),
     ("5+5+0+0 = $10 to 8+7+5+0 = $20 (7-14 JOD)", FontFace(emphasis="BOLD", color=INK))],
], (42, 52, 86))
para("The scaled figures are estimates carried over from our Phase 1 proposal; only the LLM line was updated to the Groq free "
     "tier we built on. JOD at the fixed rate 1 USD = 0.709 JOD. One-time hardware: about 10-13 JOD per sensor node (Arduino, "
     "DHT11, piezo buzzer), not part of the monthly total.", size=SMALL + 0.2)

# Data and evidence note
y = pdf.get_y() + 1.5
pdf.set_draw_color(*LINE)
pdf.set_line_width(0.3)
pdf.set_font("Helvetica", "", SMALL)
note = ("**Data and evidence.** All data is synthetic (seed 42): 30 SKUs, a warehouse and 2 branches, 720 sales rows, planted "
        "messy files; no real pharmacy or patient data. 82 automated tests pass (2 optional ones skip on a clean install), "
        "and so do selfcheck and the compliance check (see README).")
n = len(pdf.multi_cell(W - 8, 4.1, _txt(note), dry_run=True, output="LINES", markdown=True))
pdf.rect(X0, y, W, n * 4.1 + 5, style="D", round_corners=True, corner_radius=1.5)
pdf.set_xy(X0 + 4, y + 2.5)
pdf.multi_cell(W - 8, 4.1, _txt(note), new_x="LMARGIN", new_y="NEXT", markdown=True, align="L")

OUT.parent.mkdir(parents=True, exist_ok=True)
pages = pdf.page_no()
if pages != 2:
    sys.exit(f"Technical description is {pages} pages; it must be exactly 2. Not written.")
pdf.output(str(OUT))
print(f"{OUT}  pages={pages}")
