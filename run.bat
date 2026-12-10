@echo off
rem Agent Athar - one-command local run (Windows). Needs Python 3.11+ and Node.js 18+.
setlocal
cd /d "%~dp0"

where python >nul 2>nul || (echo [ERROR] Python 3.11+ is not installed or not on PATH: https://www.python.org/downloads/ & pause & exit /b 1)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" || (echo [ERROR] Python 3.11 or newer is required. Found: & python --version & pause & exit /b 1)
where node >nul 2>nul || (echo [ERROR] Node.js 18+ is not installed or not on PATH: https://nodejs.org/ & pause & exit /b 1)
node -e "process.exit(+process.versions.node.split('.')[0] >= 18 ? 0 : 1)" || (echo [ERROR] Node.js 18 or newer is required. Found: & node --version & pause & exit /b 1)

netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul && (echo [ERROR] Port 8000 is already in use. Close the other program, or stop an earlier Agent Athar window. & pause & exit /b 1)
netstat -ano | findstr /R /C:":5173 .*LISTENING" >nul && (echo [ERROR] Port 5173 is already in use. Close the other program, or stop an earlier Agent Athar window. & pause & exit /b 1)

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  python -m venv .venv || (echo [ERROR] Could not create .venv & pause & exit /b 1)
)
echo Installing Python requirements...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || (echo [ERROR] pip install failed & pause & exit /b 1)

if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example ^(works without any API key: offline mode^).
)
if not exist "data" mkdir "data"
if not exist "outputs\pdfs" mkdir "outputs\pdfs"

".venv\Scripts\python.exe" scripts\seed.py || (echo [ERROR] Seeding failed & pause & exit /b 1)

if not exist "frontend\node_modules" (
  echo Installing frontend packages...
  pushd frontend
  call npm ci --no-audit --no-fund || (echo [ERROR] npm ci failed & popd & pause & exit /b 1)
  popd
)

echo Starting backend on http://localhost:8000 ...
start "Agent Athar backend" cmd /k ".venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"
echo Starting dashboard on http://localhost:5173 ...
start "Agent Athar dashboard" cmd /k "cd frontend && npm run dev -- --port 5173 --strictPort"

echo.
echo ==============================================
echo   Open http://localhost:5173 in your browser
echo   Close the two new windows to stop.
echo ==============================================
endlocal
