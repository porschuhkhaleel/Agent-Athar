# Dashboard (Member 4) - React / Vite / Tailwind

## Requirements
- Node.js LTS (18 or newer)

## Run
```
npm install
npm run dev
```
Opens at http://localhost:5173

## Backend connection
- Backend URL/port is set at the top of `vite.config.js` (default http://localhost:8000). Change it to match the real backend.
- All API calls are in `src/api.js`. Endpoints expected:
  - GET  /api/proposals
  - POST /api/proposals/:id/decision   body: {action: "approve"|"edit"|"reject", qty?}
  - GET  /api/flagged-rows
  - GET  /api/telemetry
  - POST /api/telemetry/simulate-breach
  - POST /api/telemetry/reset
- Expected JSON field names (change in the components if the backend differs):
  - proposal: id, item, sku, proposedQty, batchExpiry, supplierPolicy, valueJod, risk, aiReasoning, status
  - flagged row: id, file, rowNumber, reason, rawRow
  - telemetry: fridgeC, roomC, source ("arduino"|"simulator"), breach, updatedAt

## Notes
- No hardcoded data: if the backend is down, the UI shows an error message.
- The dashboard only sends the pharmacist's decision. Irreversible actions must be executed by the backend only after approval.
- The simulate button only triggers the backend; the alarm logic lives in the backend.
