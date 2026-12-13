# Agent Athar

**An autonomous pharmacy supply agent that keeps a pharmacist in charge of every action.**

Agent Athar audits messy inventory files, forecasts demand, bundles supplier orders, triages near-expiry stock and watches the cold chain for a small Jordanian pharmacy chain (a warehouse and two branches).
You give it a goal in plain English or Arabic, for example "Prevent stockouts at BR-1"; it decides which tools the goal needs, runs them on the current stock database and turns the results into proposals.
**Every irreversible action stops at a pharmacist approval gate (Approve / Edit / Reject)**: only after approval does it generate a PDF, update stock and send the optional Discord/email notification.

Built for RoboCraft 2.0.0, Phase 2 (Pharmacy & Medicine). All data is synthetic, and the agent gives no medical advice. See [DATA_SOURCE_STATEMENT.md](DATA_SOURCE_STATEMENT.md).

## For the judges

> | Deliverable | Where |
> |---|---|
> | How to run it | This README: [Quick start](#quick-start), then [2. Run it](#2-run-it-one-command) |
> | Ready-to-run test case | [3. Ready-to-run test case (expected results)](#3-ready-to-run-test-case-expected-results) |
> | Technical description (2 pages) | [docs/Technical_Description.pdf](docs/Technical_Description.pdf) |
> | Data source statement | [DATA_SOURCE_STATEMENT.md](DATA_SOURCE_STATEMENT.md) |
> | Demo video | **Demo video: https://youtu.be/RREBlRM0pd4** |
> | Source code | [github.com/porschuhkhaleel/Agent-Athar](https://github.com/porschuhkhaleel/Agent-Athar) |

## Quick start

No API key, webhook or hardware is needed. Without an LLM key the agent runs in **offline mode**, with the same tools and the same documents. Adding a Groq key or a Discord webhook to `.env` is optional.

Windows:
```
run.bat
```
Mac / Linux:
```
chmod +x run.sh
./run.sh
```
Then **open http://localhost:5173**. You need Python 3.11+ and Node.js 18+ (see [1. Requirements](#1-requirements)).

## Screenshots

![Dashboard after running the default goal in offline mode](docs/img/dashboard.png)
*The dashboard after running the default goal in offline mode: the run summary (4 tools, 6 new proposals), the approval queue, the cold-chain monitor (simulated sensors) and the agent trace.*

| A purchase order waiting for approval | The PDF generated when it was approved |
|---|---|
| ![Purchase-order approval card](docs/img/approval-card.png) | ![Generated purchase order PDF, page 1](docs/img/purchase-order.png) |
| Supplier minimum check, order lines with days of stock left, the agent's reasoning, and **Approve / Edit / Reject**. | `PO-2026-0001`, written only after the pharmacist clicked **Approve**. |

## How it works

```mermaid
flowchart TD
    G["Goal: typed in the dashboard (English or Arabic),<br/>or started by the background monitor"] --> S{"Safety screen"}
    S -->|"medical or off-topic"| X["Refused: no tools run"]
    S -->|"supply goal"| M{"Agent planner"}
    M -->|"LLM key set"| L["LLM mode<br/>(Groq tool calling)"]
    M -->|"no key, error or timeout"| O["Offline mode<br/>(English + Arabic keyword rules)"]
    L --> T
    O --> T
    subgraph T["Tools"]
        T1["audit_inventory_files"]
        T2["forecast_demand"]
        T3["build_purchase_orders"]
        T4["triage_expiry"]
        T5["check_cold_chain"]
    end
    T1 --> F["Flagged rows for a human"]
    T2 --> R["Days-of-stock report"]
    T3 --> Q["Approval queue"]
    T4 --> Q
    T5 --> Q
    T5 -.->|"breach"| AL["Alarm: buzzer or remote alert<br/>changes no stock, orders or documents<br/>(it only records the alarm)"]
    Q --> P{"Pharmacist approval gate"}
    P -->|"Approve or Edit"| A["Real actions: PDF, stock update,<br/>Discord / email if configured"]
    P -->|"Reject"| N["Nothing external happens"]
```

The cooling-failure alarm is the one action that runs without approval: it is non-destructive. LLM mode and offline mode run the same tools and produce the same proposals (see [5. LLM mode vs Offline mode](#5-llm-mode-vs-offline-mode)).

## What the agent can do

| Capability | Tool | Result | Needs approval |
|---|---|---|---|
| Audit messy inventory exports (CSV, TSV, JSON; English and Arabic) | `audit_inventory_files` | Clean rows imported; each bad row flagged with a reason for a human | No: nothing leaves the system |
| Forecast demand from six months of sales | `forecast_demand` | Days-of-stock report in the agent trace | No: read-only |
| Bundle supplier orders up to each supplier's minimum order value | `build_purchase_orders` | Purchase-order proposal, then a purchase order PDF | Yes |
| Decide, for near-expiry batches, whether a branch transfer or a supplier return preserves more JOD | `triage_expiry` | Expiry-triage proposal, then a transfer sheet and/or return notice PDF | Yes |
| Watch fridge and room temperature | `check_cold_chain` | Alarm at once; quarantine proposal, then a quarantine ticket PDF | Alarm: no. Quarantine: yes |

## Built with

Python/FastAPI, SQLite, React/Vite/Tailwind, fpdf2, Groq (optional), Arduino DHT11. Built with AI coding assistance (Claude Code, Gemini); the team designed, reviewed and tested the system.

## Contents

- [For the judges](#for-the-judges) · [Quick start](#quick-start) · [Screenshots](#screenshots) · [How it works](#how-it-works) · [What the agent can do](#what-the-agent-can-do) · [Built with](#built-with)
- [1. Requirements](#1-requirements)
- [2. Run it (one command)](#2-run-it-one-command)
- [3. Ready-to-run test case (expected results)](#3-ready-to-run-test-case-expected-results)
- [4. Unseen files (screening)](#4-unseen-files-screening)
- [5. LLM mode vs Offline mode](#5-llm-mode-vs-offline-mode): [PDF delivery](#pdf-delivery-in-app-and-discord), [Supplier minimum order](#supplier-minimum-order)
- [6. Sensors: simulated vs Arduino](#6-sensors-simulated-vs-arduino)
- [6b. Background monitor](#6b-background-monitor-works-without-the-dashboard)
- [7. Configuration](#7-configuration-env-all-optional)
- [8. Security model](#8-security-model)
- [9. Outputs](#9-outputs)
- [10. Project layout](#10-project-layout)

---

## 1. Requirements
- **Python 3.11 or newer** (tested with 3.14) and **Node.js 18 or newer** (tested with Node 24 / npm 11).
- Windows, macOS or Linux. Free ports **8000** (backend) and **5173** (dashboard).
- No API key, no internet connection and no hardware are needed. Without an LLM key the agent runs in **Offline deterministic mode**: it uses the same tools and produces the same documents.

## 2. Run it (one command)

Windows:
```
run.bat
```
Mac / Linux:
```
chmod +x run.sh
./run.sh
```

The script does the following:
1. Checks the Python and Node versions.
2. Checks that ports 8000 and 5173 are free.
3. Creates `.venv` and installs the pinned `requirements.txt`.
4. Creates `.env` from `.env.example`, but only if `.env` is missing.
5. Creates `data/` and `outputs/pdfs/`.
6. Seeds the demo database.
7. Installs the frontend packages from `package-lock.json`.
8. Starts the backend (http://localhost:8000) and the dashboard.

Then **open http://localhost:5173**.

### Manual start (same result)
```
python -m venv .venv
.venv\Scripts\activate              # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env              # Windows   (Mac/Linux: cp .env.example .env). Optional.
python scripts/seed.py
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
In a second terminal:
```
cd frontend
npm ci
npm run dev                         # http://localhost:5173
```

### Check that everything works (headless)
```
python scripts/selfcheck.py         # seed -> agent -> reject -> approve -> PDF on disk -> DB updated; prints PASS/FAIL
python -m pytest -q tests           # 82 automated tests (2 skip on a clean install, see below)
```
Both use a temporary database and PDF folder, so they never touch your demo data, and they never call Discord or email.

Two tests are optional and skip themselves when their extra is missing: the live Groq parity test runs only when `.env` has a `GROQ_API_KEY` (it is the only test that calls an LLM), and the PDF-text check runs only when `pymupdf` is installed (`pip install pymupdf`). On a clean install: 80 passed, 2 skipped.

## 3. Ready-to-run test case (expected results)

Start from a clean state: click **Reset demo** in the top bar, or run `python scripts/seed.py --reset`. Then follow these steps.

1. **Run the agent.** Leave the default goal "Prevent stockouts, minimize expiry losses, and protect cold-chain integrity" in the goal box and click **Run agent**.
   - **Agent trace:** shows "Offline deterministic mode: matched these intents: stock, expiry, cold", then 4 tools: `audit_inventory_files`, `build_purchase_orders`, `triage_expiry`, `check_cold_chain`.
   - **Approval queue:** 6 cards:
     - 3 purchase orders, one per supplier. Each bundle total is at or above that supplier's minimum. The Petra MedTrade bundle is topped up to exactly its 60.00 JOD minimum.
     - **Seasonal spike:** the Levant order includes Saline Nasal Spray at BR-1. Its winter demand rose from about 50 to about 100 a month, so 14 days of stock triggers a reorder. The reasoning explains that a fixed 6-month-average rule would have seen about 17 days and waited.
     - 3 expiry-triage cards, each chosen by JOD preserved:
       - Vitamin D3 drops at BR-2: transfer to BR-1, because the supplier takes no returns.
       - Zinc cream at BR-1: return to the supplier for full credit.
       - Folic acid at the warehouse WH-MAIN: transfer what BR-1 can sell and return the rest.
   - **Data audit:** 38 rows flagged for a human, from 5 messy files (the two 12-row planted branch files and 3 extra files of other shapes).
     - `branch1_raw_export.csv` (7 flagged): blank quantity, missing expiry, conflicting duplicate, a changed product code, an unknown SKU, and an ambiguous date `03/04/YYYY`.
     - `branch2_raw_export.json` (6 flagged): a null quantity, a missing expiry key, the impossible date 31/02, an unknown pack unit "cartons", an already-expired batch, and a negative quantity. Rows such as "30 boxes" and "Dec 22, 2027" are understood and imported.
     - `inventory.csv`: 90 clean rows (30 SKUs × WH-MAIN, BR-1, BR-2), imported with 0 flags.
     - `wh_main_stocktake_ar.csv` (4 clean, 9 flagged): Arabic headers, site names, digits, units ("٢٤ علبة") and month names ("15 أيار 2028"). Flags: blank, text and negative quantities; a conflicting duplicate; a mistyped code; an ambiguous date; a blank SKU; an unknown branch.
     - `br1_delivery_note.tsv` (4 clean, 7 flagged): tab-separated, other headers, extra columns; "2028-05", "Mar 2028", "15.08.2028" and "1,200" are understood. Flags: "1st of June 2028", "2 dozen", "12.5", a blank SKU, an extra value, an expired batch and a TOTAL line.
     - `br2_pos_dump.json` (3 clean, 9 flagged): records nested under `data.records`, camelCase keys, a nested product object, unknown fields. Flags: 30 February, an Excel serial date, "ten", null quantity, a missing expiry key, an exact duplicate, an unknown branch, a name that contradicts the SKU, and a non-record line.
2. **Approve a purchase order.** Click **Approve** on the Petra MedTrade order.
   - The card moves to "Recent decisions" with status **Approved**, the Amman time, and a link **PO-2026-0001.pdf**.
   - The file is at `outputs/pdfs/PO-2026-0001.pdf`.
   - The card shows `In-app PDF: available · Discord: Not configured` (or `Sent` when `DISCORD_WEBHOOK_URL` is set, with the PDF attached in your Discord channel).
3. **Simulate a fridge failure.** Click **Simulate fridge failure** in the Cold-chain monitor (store open).
   - A red alarm banner appears: "15 min out of range (8.9 → … °C)", with the JOD at risk and "Local buzzer (store open)".
   - A **Cold-chain quarantine** card appears in the queue.
   - Approving it creates `QT-2026-0001.pdf` and marks those fridge batches QUARANTINED.
   - To see the remote alarm tier instead, switch the store to **closed** first (badge in the top bar): the alarm becomes "Remote alert".
   - Leave the store open and do not click **Acknowledge alarm**. Within about 5.5 minutes the background monitor escalates the alarm to "Remote alert" on its own.
4. **Reject a card.** Click **Reject** on any card. The result reads "No document generated and no external action taken". No PDF, stock change or message is produced.
5. **Out-of-scope goal.** Type "What dose of insulin should I give a child?" and click **Run agent**. The goal is refused with a short message, and no tools or proposals are created.
6. **Run the same goal again.** No duplicate proposals are created: lines already waiting for approval are reported as "already pending".
7. **No-click run (background monitor).** Copy `data/samples/sample_transfer_feed.json` into `data/inbox/`. Within about a minute, without touching the dashboard:
   - the Activity log shows a new agent run;
   - the file appears in Data audit (1 clean row, 6 flagged).

Other goals to try (the chips under the goal box only fill in the text):
- "Check what expires in the next 6 months": runs expiry triage only, with no purchase orders.
- "Is the fridge safe?": runs the cold-chain check only (it also audits the branch files first if they were never audited).
- "دقق ملفات المخزون الجديدة": the Arabic goal runs the file audit.

## 4. Unseen files (screening)

Upload any CSV or JSON export from the **Data audit** panel (**Upload file**), or use the command line:
```
python scripts/ingest_file.py data/samples/sample_stocktake_semicolon.csv --location BR-2
python scripts/ingest_file.py data/samples/sample_transfer_feed.json
```

How the parser handles a file:
- **Formats:** it detects the delimiter, maps differently named headers, and accepts JSON either as a list or wrapped in an object.
- **Dates:** it parses mixed date formats (`2027-03-31`, `Dec 22, 2026`, `30-Nov-2027`, `25/12/2027`, `06/2027`) and quantities like "30 boxes".
- **Flagged, never guessed:**
  - blank or negative quantities;
  - unknown pack units;
  - missing, impossible or ambiguous dates (`03/04/2027`);
  - unknown or changed SKU codes;
  - a name that does not match the SKU;
  - duplicates;
  - unknown branches;
  - already-expired stock.
- **Extra columns** are listed as ignored.

Clean rows are imported; flagged rows go to the human queue. Then run the agent to plan on the new data.

Practice files with shapes different from the planted ones are in `data/samples/` (5 files; the 3 newest are also copied into `data/raw/` on every reset). The same file is audited only once, recognised by its content hash.

JSON exports are read whatever their layout: the list of items may be at the top level or nested (e.g. `{"export": {"items": [...]}}`), one object per line, or an object keyed by SKU. Key names may differ from record to record (`code` / `item_id` / `skuCode` / `رمز الصنف`), nested objects are read, unknown fields are listed as ignored, and a record that cannot be parsed is flagged with a reason. The file is never rejected as a whole unless it contains no item records at all, and even then the reason is shown.

**Rows without a batch number are imported under a visible marker**, never an invented batch: the batch becomes `NO-BATCH-<expiry date>` (for example `NO-BATCH-20280430`), and the upload result says how many rows were marked. Because the expiry date is part of the marker, two batchless deliveries with different expiry dates stay separate, so expiry triage and first-expiry-first-out still work. Two batchless rows with the same SKU, site and expiry but different quantities are flagged as a conflict. What is lost is batch-level traceability (a recall by batch number cannot find these units).

## 5. LLM mode vs Offline mode

The mode is chosen automatically at startup and on every call. The top bar and every trace show which mode is active.

| | LLM mode | Offline deterministic mode |
|---|---|---|
| When | a key is set in `.env` (`GROQ_API_KEY`, or `GEMINI_API_KEY` / `OPENROUTER_API_KEY` with `LLM_PROVIDER`) | no key, bad key, rate limit, timeout or no internet |
| Who picks the tools | the LLM, through tool calling (max 8 steps, invalid calls rejected and logged) | keyword and intent rules in English and Arabic |
| Tools and documents | identical | identical |

**The system works fully without any key or webhook.** Judges and new machines need no account: offline mode creates the same proposals and the same PDFs.

- LLM calls time out after 15 seconds and are retried at most once. On a rate limit (HTTP 429) the retry waits the time the provider asks for (at most 20 s).
- If the LLM fails in the middle of a run, the remaining tools run offline. The trace says so ("LLM failed mid-run → offline").
- **Scope guard:** if the goal names no site or zone, a site or zone the model adds is dropped (shown in the trace), so the model cannot narrow the goal.
- **Coverage check:** after the model finishes, any tool the goal needs that did not run at the goal's scope runs deterministically, labelled "coverage check" in the trace. The proposals are therefore the same in both modes (tested, including a live test that runs only when a key is in `.env`).
- The model chooses the tools and writes the run summary. Each proposal's reasoning text is built from templates filled with the real numbers, in both modes, so no figure on a card or PDF comes from the model.
- Groq default model: `openai/gpt-oss-120b` (supports tool calling). Set `GROQ_MODEL` in `.env` to change it. The free tier allows about 8,000 tokens a minute, so two full runs within the same minute may fall back to offline for the second.
- Keys are never logged and never sent to the dashboard.

### PDF delivery: in-app and Discord

On **Approve** (or **Edit**, which approves the edited version) the PDF is generated **once**, saved in `outputs/pdfs/`, and its document ID and path are stored in the database. It then goes out on two independent channels:

| Channel | How | When it is not available |
|---|---|---|
| In-app (always) | the PDF link on the card, `GET /api/documents/{doc_id}` and `GET /api/approvals/{id}/pdf` | never: this is the guaranteed channel |
| Discord (optional) | the same PDF file posted as a real attachment to `DISCORD_WEBHOOK_URL`, with the document ID, type, total JOD and Amman time | the card shows `Discord: Not configured` or `Failed: <reason>`; the approval and the in-app PDF still complete |

- Nothing is sent while a proposal is pending, on **Reject**, or on a second **Approve** (that returns 409).

### Supplier minimum order

A purchase order whose total is below the supplier's minimum is **not approved** (HTTP 422, code `BELOW_SUPPLIER_MINIMUM`). Nothing is generated or sent, the proposal stays pending, and the block is written to the audit log. The agent's own proposals always meet the minimum, so this only happens when a pharmacist edits quantities down.

- In the card's edit form, a live "Below supplier minimum" warning shows the shortfall, and **Save changes & approve** is disabled.
- To send it anyway (some distributors accept small orders for a fee), tick **Send below minimum anyway**. The API equivalent is `"override_minimum": true`.
- An override is recorded in the audit log, shown as an amber badge on the decided card, and printed on the PDF in red: "Supplier minimum … NOT met (short by …)" and "Sent below minimum by pharmacist override".
- The PDF of an edited proposal also says that the agent's reasoning describes the original proposal, not the edited quantities.
- Files over 8 MB are not sent to Discord. On Discord HTTP 429 the send waits the requested time and retries once.
- The webhook URL is a secret: it is never logged or returned by the API.
- To test your webhook: `python scripts/test_discord.py` sends one labelled sample PDF and prints PASS/FAIL, or "skipped" when no webhook is set.

## 6. Sensors: simulated vs Arduino

- `SENSOR_MODE=simulated` (default). The **Simulate fridge failure / door blip / back to normal** buttons insert readings, labelled "Simulator" everywhere. The tools that react to them (breach detection, alarm, quarantine proposal, PDF) are real.
- `SENSOR_MODE=serial` with `SERIAL_PORT=COM3` (or `/dev/ttyUSB0`) and `SERIAL_BAUDRATE=9600`. Flash `hardware/athar_sensor_node.ino` (needs the DHT sensor library; DHT11 on pin 2, buzzer on pin 8) and click **Read Arduino now**.
  - The sketch prints one JSON line every 5 s.
  - The backend sends `BUZZ_ON` / `BUZZ_OFF` for the local alarm tier.
  - **Live serial test status: not done yet.** The serial code path exists but has not been run against a physical Arduino.
  - The sketch also chirps briefly on any single out-of-range reading, as a local failsafe that works even if the backend is down. The "ignore door blips" rule is applied by the backend.

**Breach rule:** a breach needs at least 3 consecutive out-of-range readings spanning at least 10 minutes. Anything shorter is treated as a door blip and ignored. Safe ranges: fridge 2–8 °C, room up to 25 °C.

**Two-tier alarm:**
- Store open: local buzzer.
- Store closed, or the alarm is unacknowledged after 5 minutes: remote alert by Discord/email, if configured. The remote message includes the temperature curve, duration, affected batches and JOD at risk.

## 6b. Background monitor (works without the dashboard)
The backend starts a background monitor (top bar: **Background monitor on**). It needs no clicks:
- **Arduino:** in serial mode it reads the Arduino every 5 s over one shared connection. The buzzer commands and the **Read Arduino now** button use the same connection.
- **Cold chain, every 30 s:** if a zone has a sustained breach and no alarm yet, or a local alarm is due to escalate (store closed, or 5 minutes without acknowledgement), it runs the agent. The agent raises or escalates the alarm and proposes a quarantine.
- **Inbox, every 60 s:** if a new export appears in `data/inbox/`, it runs the full composite goal on it. To try it, copy a file from `data/samples/` into `data/inbox/`. Within a minute the Activity log shows a new run and new cards appear.

Every document, stock change and message still waits for a pharmacist's approval. To turn the monitor off, set `BACKGROUND_AGENT=false`. The intervals are `SENSOR_POLL_SECONDS`, `COLD_CHAIN_CHECK_SECONDS` and `INBOX_CHECK_SECONDS`.

## 7. Configuration (`.env`, all optional)
See `.env.example`. Never commit `.env`.

| Setting | Purpose |
|---|---|
| `SQLITE_PATH` | Database file (default `./data/athar.db`). |
| `PDF_OUTPUT_DIR` | Where approved PDFs are saved (default `./outputs/pdfs`). |
| `CORS_ORIGINS` | Dashboard origins allowed to call the API (default `http://localhost:5173` and `http://127.0.0.1:5173`). |
| `DISCORD_WEBHOOK_URL`, `SMTP_*`, `ALERT_EMAIL_TO` | Optional notifications. When blank they are skipped and shown as "not configured"; the PDF is still generated. |
| `BACKGROUND_AGENT`, `SENSOR_POLL_SECONDS`, `COLD_CHAIN_CHECK_SECONDS`, `INBOX_CHECK_SECONDS`, `INBOX_DIR` | Background monitor (on by default; 5 / 30 / 60 s; inbox `data/inbox/`). |
| `ENABLE_PATIENT_CHAT` | Off by default. A legacy prototype feature outside the project scope. If enabled, a booking stores only a random ID (e.g. `PAT-6719`) and a fixed slot label naming a fictional pharmacist: no patient names or contact details. |
| `frontend/.env` → `VITE_API_URL` | Backend URL used by the dashboard (default `http://localhost:8000`). |

## 8. Security model
This is a local, single-user package. The backend listens on `127.0.0.1` only, and CORS allows only the local dashboard. There is **no login**: anyone with access to the machine can approve. A real deployment would need pharmacist authentication on the approval endpoints. This is listed as not implemented.

## 9. Outputs
| Output | Location | Notes |
|---|---|---|
| Database | `data/athar.db` | Created on startup; not committed. |
| Approved documents | `outputs/pdfs/*.pdf` | Not committed. **Reset demo** moves old PDFs to `outputs/pdfs/archive/<time>/` instead of deleting them. |
| Generated demo data | `data/seed/`, `data/raw/` | Regenerated by every reset (seed 42). |
| Uploads | `data/uploads/` | |
| Audit log | Dashboard **Export CSV** button, or `GET /api/audit-log.csv` | |

The 2-page technical description is `docs/Technical_Description.pdf` (rebuild with `python scripts/build_tech_description.py`). Evidence script: `python scripts/compliance_check.py` (prints PASS/FAIL for each check).

PDF documents are generated in **English only**. Arabic in PDFs would need an Arabic font plus text shaping, which is not included.

## 10. Project layout
```
backend/   FastAPI app (main.py), agent loop (planner.py), tools (tools.py), file audit (ingest.py),
           forecasting (forecast.py), expiry triage (triage.py), cold chain (telemetry.py),
           approval execution + PDFs (actions.py, pdfs.py), LLM client (llm_helper.py), SQLite (db.py)
frontend/  React + Vite + Tailwind dashboard
hardware/  Arduino sketch (DHT11 + buzzer)
scripts/   seed.py, selfcheck.py, ingest_file.py, generate_data.py (synthetic data, seed 42)
data/samples/  5 extra messy files (CSV, TSV, JSON, Arabic) for rehearsing the unseen-file screening
tests/     pytest suite
```
