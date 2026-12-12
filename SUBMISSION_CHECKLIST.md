# Submission checklist: Agent Athar

Deadline: **Tue Dec 15, 2026, 23:59 Amman time**. Audit first run on Dec 10, 2026; evidence re-run on Dec 12, 2026 on branch `p0-hygiene-pdf-approvals` (selfcheck PASS with 13 checks, compliance_check PASS, pytest 82 passed; 80 passed and 2 skipped on a clean install with no Groq key and no pymupdf).

Re-run the evidence any time:
```
python scripts/selfcheck.py
python scripts/compliance_check.py
python -m pytest -q tests
```

## P4 audit results

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | Secrets (working tree + full git history, 16 commits, re-scanned Dec 12) | **PASS** | No API keys, tokens, webhook URLs or SMTP passwords in `git log -p --all` or the working tree. Only placeholders (`your_groq_api_key_here`, demo `ADMIN_PASSWORD=1234`) were ever committed, and both were removed in P0. `.env`, `*.db` and `outputs/` were never committed and are git-ignored (`git check-ignore` confirmed). No Phase 2 access code was found (searched by wording; the exact code was not available to search for). |
| 2 | Personal data (code, data, DB, PDFs) | **PASS, with a note** | See below the table. |
| 3 | Mocked tools | **PASS** | See below the table. |
| 4 | Approval gate | **PASS** | See below the table. |
| 5 | Unseen input | **PASS** (after 2 fixes) | See below the table. |
| 6 | Clean-machine test | **PASS** | See below the table. |

**2. Personal data.**
- No e-mail addresses or phone numbers in the code, the data files, the generated data, the local DB or the 7 generated PDFs. No patient, dosage or medical text in the PDFs.
- Note: the local (uncommitted) `data/athar.db` had 4 rows from the old patient-chat prototype. They hold random IDs plus a fixed slot label naming a fictional pharmacist; no real data.
- Reset now clears that table. The patient chat is disabled by default.

**3. Mocked tools.** All 5 agent tools are real functions in `backend/tools.py`. Each run changed real DB rows:
- `audit_inventory_files`: +112 inventory rows, +38 flagged rows (re-run Dec 12 with the 3 extra messy files in data/raw).
- `build_purchase_orders`: +3 proposals.
- `triage_expiry`: +3 proposals.
- `check_cold_chain`: +1 alarm, +1 proposal.
- `forecast_demand`: read-only report.

**4. Approval gate.**
- With 7 proposals pending: 0 PDFs, 0 documents, 0 stock movements.
- Reject: nothing changed.
- Approve: 7 PDFs were written (PO, TS, RN and QT types), with 11 stock movements and 7 batches quarantined (re-run Dec 12).
- Discord/email are only attempted after approval (pytest asserts this).

**5. Unseen input.** The new file had a pipe delimiter, new headers, a week date, an unknown SKU, an unknown branch, an unknown unit, an ambiguous date, a junk row and an extra value.
- Result: no crash; 2 rows imported; 8 rows flagged, each with its own reason.
- The audit found and fixed 2 problems: (a) a junk `,,,,` row fooled delimiter detection; (b) "Forecast demand" goals did not call the forecast tool offline.

**6. Clean-machine test.**
- Fresh `git clone` into a new folder with a new virtualenv. Following the README: seed OK, `selfcheck` PASS, 44/44 tests passed at the time (now 82: 80 pass and 2 skip on a clean install), `npm ci` + `npm run build` OK.
- `run.bat`: the version checks and the port check work. It stopped with a clear message because port 5173 was taken by another project on this machine. The full start (two server windows) was **not** run by Claude.

## Check against the Phase 1 proposal (Dec 11)

| Proposal promise | Status |
|---|---|
| Goal-driven agent: one composite goal decomposed into audit, forecast, expiry triage, cold chain; the LLM chooses tools | Done (LLM mode plus an offline fallback) |
| Loop keeps working without the UI (incoming files, live sensors) | **Added Dec 11:** background monitor (Arduino every 5 s, cold chain every 30 s, `data/inbox/` every 60 s). Tested live with no clicks. |
| Audit: blank qty, missing expiry, mixed dates, duplicate SKUs, changed codes, "30 boxes", "Dec 22, 2026"; never guessed | Done |
| Forecast: monthly burn rate, 3- vs 6-month trend, days of stock, bundle to the minimum (>= 50 JOD) | Done |
| Autumn/winter demand shift; planted "seasonal spike" scenario | **Added Dec 11:** seasonal uplift on 3 items; nasal spray spike caught (test included) |
| Expiry triage over a 6-month horizon; transfer vs return by JOD preserved; 6 / 3 / no return windows | Done. **Default horizon changed from 90 to 180 days on Dec 11.** |
| Cold chain: door blips ignored; 2-tier alarm (buzzer if open; remote if closed or unacknowledged) | Done. Unacknowledged escalation now fires without any click. |
| Remote alarm: temperature curve, duration, affected batches, JOD at risk | **Message completed Dec 11.** Not sent for real (no Discord/SMTP credentials). |
| Approval card: item, SKU, qty, expiry, supplier policy, JOD, sensor reading, reasoning, Approve / Edit / Reject | Done |
| PDFs (order, transfer, return, quarantine) plus email/Discord plus SQLite commit | Done. Discord (PDF attached) tested live Dec 11; email untested (no SMTP credentials). |
| No medical advice / no personal data / no irreversible action without approval | Done (tests and the compliance check) |
| Arduino DHT11 + buzzer over serial | Code done; **not tested on a physical board** |
| Data: WH-MAIN + BR-1 + BR-2 (65/35), SKU-101..130, 720 sales rows, 90-row inventory, 12-row messy files | **Aligned Dec 11.** Sales rows are dated twice a month (still 720 rows). Covered by a test. |
| Dashboard in React + TypeScript | **Different:** React in JavaScript. Listed in the technical PDF. |

## Deliverables

The mandatory list below is taken from `CLAUDE.md`. **Confirm it against the official portal.**

| Deliverable | Status | Where / who |
|---|---|---|
| Runnable source package | **Done** | This repo: `run.bat` / `run.sh`, pinned `requirements.txt`, `package-lock.json`. |
| README with reproduction steps and a test case | **Done** | `README.md` |
| Data Source Statement | **Done** | `DATA_SOURCE_STATEMENT.md` (also section 5 of the technical PDF) |
| 2-page Technical Description PDF | **Draft done; team must review for honesty** | `docs/Technical_Description.pdf` (rebuild: `python scripts/build_tech_description.py`) |
| Demo video (screen recording showing the approval point) | **Missing (human)** | Team records it. Follow README section 3. Click **Reset demo** first. |
| Portal submission and judge repo access | **Missing (human)** | Team submits before Dec 15 23:59 and grants access if the repo is private. |

## Open items for the human team
- [ ] **Merge and push.** Claude did not push anything. All work is on branch `p0-hygiene-pdf-approvals`; merge to `main` and push.
- [ ] **Run `run.bat` once yourself** on a machine where ports 8000 and 5173 are free.
- [ ] **Arduino:** flash `hardware/athar_sensor_node.ino`, set `SENSOR_MODE=serial` and `SERIAL_PORT`, then click **Read Arduino now**. Afterwards, update the "Live serial test" line in the README and the technical PDF (`scripts/build_tech_description.py`).
- [x] **Real-key test (Dec 11):** a full run in LLM mode with Groq `openai/gpt-oss-120b`; the trace shows "by=llm", and the summary was written by the model.
- [ ] **Change `GROQ_MODEL` in your `.env`** to `openai/gpt-oss-120b` (or delete the line). Your current value, `llama-3.3-70b-versatile`, returns 404 for this key, so the app silently runs offline.
- [x] **Discord test (Dec 11):** the approved PO PDF arrived as an attachment (HTTP 200). Re-check any time with `python scripts/test_discord.py`.
- [ ] **Optional e-mail test** with real SMTP credentials in `.env`.
- [ ] **Key rotation:** no keys leaked, so none needed. Still, never commit `.env`.
- [ ] **Team-leader decision:** keep or delete the legacy patient chat (`backend/agents.py`, `PatientKiosk.jsx`). It is currently disabled, not deleted.
- [ ] **Pre-recording check:** run `python scripts/selfcheck.py` right before recording; it should print `RESULT: PASS`.
