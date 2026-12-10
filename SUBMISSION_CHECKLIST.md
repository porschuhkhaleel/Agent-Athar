# Submission checklist: Agent Athar

Deadline: **Tue Dec 15, 2026, 23:59 Amman time**. Audit run on Dec 10, 2026, on branch `p0-hygiene-pdf-approvals`.

Re-run the evidence any time:
```
python scripts/selfcheck.py
python scripts/compliance_check.py
python -m pytest -q tests
```

## P4 audit results

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | Secrets (working tree + full git history, 7 commits) | **PASS** | No API keys, tokens, webhook URLs or SMTP passwords in `git log -p --all` or the working tree. Only placeholders (`your_groq_api_key_here`, demo `ADMIN_PASSWORD=1234`) were ever committed, and both were removed in P0. `.env`, `*.db` and `outputs/` were never committed and are git-ignored (`git check-ignore` confirmed). No Phase 2 access code appears anywhere. |
| 2 | Personal data (code, data, DB, PDFs) | **PASS, with a note** | See below the table. |
| 3 | Mocked tools | **PASS** | See below the table. |
| 4 | Approval gate | **PASS** | See below the table. |
| 5 | Unseen input | **PASS** (after 2 fixes) | See below the table. |
| 6 | Clean-machine test | **PASS** | See below the table. |

**2. Personal data.**
- No e-mail addresses or phone numbers in the code, the data files, the generated data, the local DB or the 6 generated PDFs. No patient, dosage or medical text in the PDFs.
- Note: the local (uncommitted) `data/athar.db` had 4 rows from the old patient-chat prototype. They hold random IDs plus a fixed slot label naming a fictional pharmacist; no real data.
- Reset now clears that table. The patient chat is disabled by default.

**3. Mocked tools.** All 5 agent tools are real functions in `backend/tools.py`. Each run changed real DB rows:
- `audit_inventory_files`: +164 inventory rows, +12 flagged rows.
- `build_purchase_orders`: +3 proposals.
- `triage_expiry`: +3 proposals.
- `check_cold_chain`: +1 alarm, +1 proposal.
- `forecast_demand`: read-only report.

**4. Approval gate.**
- With 7 proposals pending: 0 PDFs, 0 documents, 0 stock movements.
- Reject: nothing changed.
- Approve: PO, TS, RN and QT PDFs were written, with 10 stock movements and 7 batches quarantined.
- Discord/email are only attempted after approval (pytest asserts this).

**5. Unseen input.** The new file had a pipe delimiter, new headers, a week date, an unknown SKU, an unknown branch, an unknown unit, an ambiguous date, a junk row and an extra value.
- Result: no crash; 2 rows imported; 8 rows flagged, each with its own reason.
- The audit found and fixed 2 problems: (a) a junk `,,,,` row fooled delimiter detection; (b) "Forecast demand" goals did not call the forecast tool offline.

**6. Clean-machine test.**
- Fresh `git clone` into a new folder with a new virtualenv. Following the README: seed OK, `selfcheck` PASS, 44/44 tests passed, `npm ci` + `npm run build` OK.
- `run.bat`: the version checks and the port check work. It stopped with a clear message because port 5173 was taken by another project on this machine. The full start (two server windows) was **not** run by Claude.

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
- [ ] **Optional real-key test:** put a Groq key in `.env`, run the agent once, and check that the trace says "decided by llm". If it works, update the limitation line about the LLM loop in the technical PDF.
- [ ] **Optional Discord/e-mail test** with real credentials in `.env`.
- [ ] **Key rotation:** no keys leaked, so none needed. Still, never commit `.env`.
- [ ] **Team-leader decision:** keep or delete the legacy patient chat (`backend/agents.py`, `PatientKiosk.jsx`). It is currently disabled, not deleted.
- [ ] **Pre-recording check:** run `python scripts/selfcheck.py` right before recording; it should print `RESULT: PASS`.
