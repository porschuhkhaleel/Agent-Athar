#!/usr/bin/env bash
# Agent Athar - one-command local run (Mac / Linux). Needs Python 3.11+ and Node.js 18+.
set -euo pipefail
cd "$(dirname "$0")"

PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "[ERROR] Python 3.11+ is not installed: https://www.python.org/downloads/"; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || { echo "[ERROR] Python 3.11 or newer is required (found $("$PY" --version))."; exit 1; }
command -v node >/dev/null || { echo "[ERROR] Node.js 18+ is not installed: https://nodejs.org/"; exit 1; }
node -e "process.exit(+process.versions.node.split('.')[0] >= 18 ? 0 : 1)" || { echo "[ERROR] Node.js 18 or newer is required (found $(node --version))."; exit 1; }

port_busy() { (command -v lsof >/dev/null && lsof -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1) || (command -v ss >/dev/null && ss -ltn | grep -q ":$1 "); }
for p in 8000 5173; do
  if port_busy "$p"; then echo "[ERROR] Port $p is already in use. Stop the other program (or an earlier Agent Athar run) first."; exit 1; fi
done

[ -x .venv/bin/python ] || { echo "Creating virtual environment..."; "$PY" -m venv .venv; }
echo "Installing Python requirements..."
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
[ -f .env ] || { cp .env.example .env; echo "Created .env from .env.example (works without any API key: offline mode)."; }
mkdir -p data outputs/pdfs
.venv/bin/python scripts/seed.py
[ -d frontend/node_modules ] || { echo "Installing frontend packages..."; (cd frontend && npm ci --no-audit --no-fund); }

.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 &
BACK=$!
(cd frontend && npm run dev -- --port 5173 --strictPort) &
FRONT=$!
trap 'kill $BACK $FRONT 2>/dev/null' EXIT INT TERM

echo
echo "=============================================="
echo "  Open http://localhost:5173 in your browser"
echo "  Press Ctrl+C here to stop both servers."
echo "=============================================="
wait
