# Agent Athar

An autonomous pharmacy supply agent for Jordanian pharmacies (RoboCraft 2.0.0, Phase 2: Pharmacy & Medicine).
It audits inventory, forecasts demand, bundles supplier orders to the 50 JOD minimum, triages near-expiry
batches, and watches fridge/room temperature. Every irreversible action stops at a pharmacist approval gate
(Approve / Edit / Reject). On approval the backend generates a real PDF document in `outputs/pdfs/`.

All data is synthetic. The agent gives no medical advice.

> This README is being completed step by step. A full reproduction guide (one-command run, test case,
> simulated vs serial sensor mode) is added in a later phase.

## Requirements
- Python 3.11 or newer
- Node.js 18 or newer

## Backend
```
python -m venv .venv
.venv\Scripts\activate            # Windows
source .venv/bin/activate         # Mac / Linux
pip install -r requirements.txt
copy .env.example .env            # Windows (cp on Mac/Linux). Optional: works without any API key.
uvicorn backend.main:app --port 8000
```
Seed demo data (in another terminal, or from the dashboard's "Reset & Seed Data" button):
```
curl -X POST http://localhost:8000/api/demo/seed -H "Content-Type: application/json" -d "{\"reset\": true}"
```

## Frontend
```
cd frontend
npm install
npm run dev                       # http://localhost:5173
```

## Outputs
- SQLite database: `data/athar.db` (created on startup, not committed)
- Approved documents: `outputs/pdfs/*.pdf` (not committed)

## Language
PDF documents are generated in English only.
