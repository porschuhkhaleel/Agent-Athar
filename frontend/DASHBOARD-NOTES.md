# Dashboard - React / Vite / Tailwind

## Requirements
- Node.js 18 or newer

## Run
```
npm install
npm run dev
```
Opens at http://localhost:5173. The Vite dev server proxies `/api` to the backend (`vite.config.js`, default http://localhost:8000).

## Backend contract (what the backend really exposes)
All calls live in `src/api.js`, which maps backend rows to the fields the components use.

| Purpose | Endpoint |
|---|---|
| Proposals (pending + decided) | `GET /api/approvals` -> rows with `id, action_type, payload, reasoning, status, decided_at, result` |
| Decide | `POST /api/approvals/{id}/decision` body `{decision: "APPROVE"\|"EDIT"\|"REJECT", edited_payload?, note?}` |
| Generated PDFs | `GET /api/documents` (list), `GET /api/documents/{doc_id}` (the PDF file) |
| Telemetry | `GET /api/sensors/latest?limit=20` |
| Simulate sensor readings | `POST /api/sensor/simulate` |
| Flagged rows | read from `GET /api/audit-log` (`details.flagged_rows`); a dedicated endpoint comes with the file parser |
| Run the agent | `POST /api/agent/run` |
| Seed demo data | `POST /api/demo/seed` |

Decision rules enforced by the backend:
- Only a `PENDING_APPROVAL` proposal can be decided, once. A second decision returns HTTP 409 and does nothing.
- APPROVE / EDIT generate the PDF(s), apply stock changes, then post to Discord / email if configured.
  `result.documents[]` holds `{doc_id, doc_type, url, total_jod}`; `result.dispatch` shows `SENT` or `SKIPPED_*` (not configured).
- REJECT records the decision only: no document, no stock change, no message.
- Invalid edits (e.g. quantity <= 0) return HTTP 422 with a readable message; the proposal stays pending.

## Notes
- No hardcoded data: if the backend is down, the UI shows the error message.
- The dashboard only sends the pharmacist's decision. Irreversible actions are executed by the backend only after approval.
