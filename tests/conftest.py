"""Shared test setup: a throwaway database and PDF folder, no LLM key, no Discord/SMTP.

The environment is set before the app is imported, so a developer's own .env never leaks into the tests
(python-dotenv does not override variables that are already set).
"""
import os
from pathlib import Path
import sys
import tempfile
import warnings

TMP = Path(tempfile.mkdtemp(prefix="athar_tests_"))
os.environ.update({
    "SQLITE_PATH": str(TMP / "test.db"),
    "PDF_OUTPUT_DIR": str(TMP / "pdfs"),
    "LLM_PROVIDER": "groq",
    "GROQ_API_KEY": "", "GEMINI_API_KEY": "", "OPENROUTER_API_KEY": "",
    "DISCORD_WEBHOOK_URL": "", "SMTP_HOST": "", "SMTP_USER": "", "SMTP_PASSWORD": "", "ALERT_EMAIL_TO": "",
    "SENSOR_MODE": "simulated",
    "ENABLE_PATIENT_CHAT": "false",
    "BACKGROUND_AGENT": "false",  # tests drive the monitor directly, one cycle at a time
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.filterwarnings("ignore")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402


@pytest.fixture()
def client():
    c = TestClient(app)
    assert c.post("/api/demo/reset").status_code == 200
    return c


def pending(c, action_type=None):
    rows = [a for a in c.get("/api/approvals").json() if a["status"] == "PENDING_APPROVAL"]
    return [a for a in rows if action_type is None or a["action_type"] == action_type]


def tools_run(run):
    return [s["tool"] for s in run["trace"] if s["kind"] == "tool"]
