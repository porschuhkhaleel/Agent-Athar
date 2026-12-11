"""Agent Athar API (FastAPI). Run: uvicorn backend.main:app --port 8000"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from backend import config
from backend.actions import ActionError, BelowMinimumError, dispatch, execute_approved
from backend.agents import check_iot, patient_reply, run_audit
from backend.db import connect, db_session, get_state, init_db, set_state
from backend.ingest import ingest_bytes
from backend.llm_helper import llm_status
from backend.planner import run_agent
from backend.seed import ensure_seeded, reset_demo
from backend.telemetry import read_serial_batch, send_serial_command
from backend.tools import cold_chain_status
from backend import worker
from backend.worker import Monitor, store_serial_samples

DB_PATH = config.db_path()
init_db(DB_PATH)
ensure_seeded(DB_PATH)
config.pdf_dir().mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Agent Athar API", version="1.0.0")
MONITOR = Monitor(DB_PATH)


@app.on_event("startup")
def _start_monitor() -> None:
    config.INBOX_DIR.mkdir(parents=True, exist_ok=True)
    if worker.enabled():
        MONITOR.start()


@app.on_event("shutdown")
def _stop_monitor() -> None:
    MONITOR.stop()
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
    """Any unexpected error: record it and answer with a readable JSON message instead of a 500 page."""
    try:
        with db_session(DB_PATH) as c:
            c.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('API_ERROR', ?, ?)",
                      (json.dumps({"path": request.url.path, "error": f"{type(exc).__name__}: {exc}"}), _now_iso()))
    except Exception:
        pass
    return JSONResponse(status_code=500, content={"detail": f"Internal error ({type(exc).__name__}). It was logged; nothing was half-applied."})


# ---------------------------------------------------------------------------
# Input models (validated: impossible values are rejected with HTTP 422)
# ---------------------------------------------------------------------------

class AgentRunInput(BaseModel):
    goal_text: str | None = Field(default=None, max_length=500)
    trigger_type: Literal["goal"] = "goal"


class SimulateSensorInput(BaseModel):
    zone: Literal["fridge", "room"] = "fridge"
    scenario: Literal["breach", "door_blip", "normal"] = "breach"


class PollSensorInput(BaseModel):
    samples: int = Field(default=3, ge=1, le=20)


class StoreInput(BaseModel):
    status: Literal["open", "closed"]


class UploadInput(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=5_000_000)
    location: str | None = Field(default=None, max_length=20)


class ApprovalDecisionInput(BaseModel):
    decision: Literal["APPROVE", "EDIT", "REJECT", "approve", "edit", "reject"]
    edited_payload: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=500)
    override_minimum: bool = False  # purchase orders only: approve even if under the supplier minimum (logged)


class PatientChatInput(BaseModel):
    message: str = Field(max_length=500)


class AdminAuditInput(BaseModel):
    goal: str = Field(default="Check low stock and expiring medicines", max_length=500)


class IotReadingInput(BaseModel):
    sku: str = Field(default="SKU-113", max_length=40)
    units: int | None = Field(default=None, ge=0, le=100000)
    temp_c: float | None = Field(default=None, ge=-40, le=80)
    humidity: float | None = Field(default=None, ge=0, le=100)
    branch: str = "BR-1"
    zone: Literal["fridge", "room"] = "room"
    store_status: Literal["open", "closed"] = "open"


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def _pdf_dir_writable() -> bool:
    d = config.pdf_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_test"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


@app.get("/health")
def health_check() -> dict[str, Any]:
    try:
        with db_session(DB_PATH) as c:
            c.execute("SELECT 1 FROM approval_queue LIMIT 1").fetchall()
            store = get_state(c, "store_status", "open")
        db_ok = True
    except sqlite3.Error:
        db_ok, store = False, "unknown"
    llm = llm_status()
    return {
        "status": "ok" if db_ok else "degraded",
        "mode": llm["mode"], "mode_label": llm["label"],
        "sensor_mode": config.sensor_mode(),
        "sensor_label": "Arduino (serial)" if config.sensor_mode() == "serial" else "Simulator",
        "db_ok": db_ok, "pdf_dir_writable": _pdf_dir_writable(), "store_status": store,
        "integrations": {"discord": "configured" if config.discord_configured() else "not configured",
                         "email": "configured" if config.email_configured() else "not configured"},
        "patient_chat_enabled": config.patient_chat_enabled(),
        "background_monitor": {**MONITOR.status, "enabled": worker.enabled(), "inbox": "data/inbox"},
    }


@app.post("/api/store")
def set_store(body: StoreInput) -> dict[str, Any]:
    with db_session(DB_PATH) as c:
        set_state(c, "store_status", body.status)
        c.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('STORE_STATUS', ?, ?)",
                  (json.dumps({"status": body.status}), _now_iso()))
    return {"store_status": body.status}


@app.post("/api/demo/reset")
def demo_reset() -> dict[str, Any]:
    """Restore the seeded demo state (regenerates synthetic data; old PDFs are archived, not deleted)."""
    return reset_demo(DB_PATH)


@app.post("/api/demo/seed")
def seed_endpoint() -> dict[str, Any]:
    """Alias of /api/demo/reset kept for older clients."""
    return reset_demo(DB_PATH)


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------

@app.post("/api/agent/run")
def run_agent_endpoint(body: AgentRunInput) -> dict[str, Any]:
    return run_agent(DB_PATH, body.goal_text, "goal")


def _run_row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["trace"] = json.loads(d.pop("trace_json"))
    d["proposals"] = json.loads(d.pop("proposals_json"))
    d["refused"] = bool(d["refused"])
    return d


@app.get("/api/agent/runs")
def list_runs(limit: int = 10) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        rows = c.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 50)),)).fetchall()
    return [_run_row(r) for r in rows]


# ---------------------------------------------------------------------------
# Inventory, data audit and uploads
# ---------------------------------------------------------------------------

@app.get("/api/inventory")
def get_inventory(branch: str | None = None) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        if branch:
            rows = c.execute("SELECT * FROM inventory WHERE location = ? ORDER BY sku, expiry_date", (branch,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM inventory ORDER BY location, sku, expiry_date").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/flagged-rows")
def get_flagged_rows(limit: int = 200) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        rows = c.execute("SELECT * FROM flagged_rows WHERE status = 'OPEN' ORDER BY id DESC LIMIT ?", (max(1, min(limit, 1000)),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["raw"] = json.loads(d.pop("raw_json"))
        out.append(d)
    return out


@app.get("/api/ingest/files")
def get_ingested_files() -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        return [dict(r) for r in c.execute("SELECT * FROM ingested_files ORDER BY id DESC").fetchall()]


@app.post("/api/ingest/upload")
def upload_file(body: UploadInput) -> dict[str, Any]:
    """Audit an uploaded CSV/JSON file right away: clean rows imported, bad rows flagged. Never guesses."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(body.filename).name)[:120] or "upload.csv"
    if Path(safe).suffix.lower() not in {".csv", ".json", ".txt", ".tsv"}:
        raise HTTPException(status_code=422, detail="Only .csv, .json, .tsv or .txt files can be audited.")
    data = body.content.encode("utf-8")
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (config.UPLOAD_DIR / f"{stamp}_{safe}").write_bytes(data)
    with db_session(DB_PATH) as c:
        result = ingest_bytes(c, safe, data, body.location)
        c.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('FILE_UPLOADED', ?, ?)",
                  (json.dumps({k: result.get(k) for k in ("file", "status", "rows_total", "rows_clean", "rows_flagged")}), _now_iso()))
        result["flagged"] = [dict(r) | {"raw": json.loads(r["raw_json"])} for r in c.execute(
            "SELECT id, row_number, reasons, raw_json FROM flagged_rows WHERE file_name = ? ORDER BY row_number", (safe,)).fetchall()]
    for f in result["flagged"]:
        f.pop("raw_json", None)
    return result


# ---------------------------------------------------------------------------
# Sensors, alarms
# ---------------------------------------------------------------------------

@app.get("/api/sensors/latest")
def get_latest_sensors(limit: int = 40) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        rows = c.execute("SELECT * FROM sensor_readings ORDER BY id DESC LIMIT ?",
                         (max(1, min(limit, 200)),)).fetchall()
    return [dict(r) for r in rows]


SCENARIOS = {  # simulated readings, 5 minutes apart, newest last
    "fridge": {"breach": [7.6, 8.9, 9.8, 10.4, 10.9], "door_blip": [4.3, 9.1, 5.2], "normal": [4.4, 4.2, 4.5]},
    "room": {"breach": [24.1, 26.0, 27.2, 27.9, 28.4], "door_blip": [22.3, 26.2, 22.8], "normal": [22.1, 22.4, 22.2]},
}


@app.post("/api/sensor/simulate")
def simulate_sensor(body: SimulateSensorInput) -> dict[str, Any]:
    """Insert clearly-labelled SIMULATED readings, then let the agent check the cold chain for real."""
    temps = SCENARIOS[body.zone][body.scenario]
    now = datetime.now(timezone.utc)
    with db_session(DB_PATH) as c:
        store = get_state(c, "store_status", "open")
        for i, t in enumerate(temps):
            ts = (now - timedelta(minutes=5 * (len(temps) - 1 - i))).isoformat()
            c.execute("INSERT INTO sensor_readings (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at, location) "
                      "VALUES (?, ?, ?, ?, 'simulated', ?, 'BR-1')", (body.zone, t, 50.0, store, ts))
    out = run_agent(DB_PATH, f"Sensor event: check {body.zone} temperature (cold chain)", "sensor_event")
    out["simulated_readings"] = temps
    return out


@app.post("/api/sensor/poll")
def poll_sensor(body: PollSensorInput) -> dict[str, Any]:
    """SENSOR_MODE=serial: read the Arduino and store real readings, then check the cold chain."""
    if config.sensor_mode() != "serial":
        raise HTTPException(status_code=409, detail="SENSOR_MODE is 'simulated'. Set SENSOR_MODE=serial in .env to read the Arduino.")
    port = (os.getenv("SERIAL_PORT") or "COM3").strip()
    res = read_serial_batch(port, int(os.getenv("SERIAL_BAUDRATE", "9600")), body.samples)
    if not res["samples"]:
        raise HTTPException(status_code=503, detail=f"No readings from Arduino on {port}: {res['error']}")
    with db_session(DB_PATH) as c:
        store_serial_samples(c, res["samples"])
    out = run_agent(DB_PATH, "Sensor event: check fridge temperature (cold chain)", "sensor_event")
    out["serial_samples"] = res["samples"]
    return out


@app.get("/api/cold-chain/status")
def get_cold_chain_status() -> dict[str, Any]:
    with db_session(DB_PATH) as c:
        return cold_chain_status(c)


@app.get("/api/alarms")
def get_alarms(limit: int = 20) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        rows = c.execute("SELECT * FROM alarms ORDER BY id DESC LIMIT ?", (max(1, min(limit, 100)),)).fetchall()
    return [dict(r) | {"details": json.loads(r["details_json"])} for r in rows]


@app.post("/api/alarms/{alarm_id}/ack")
def ack_alarm(alarm_id: int) -> dict[str, Any]:
    with db_session(DB_PATH) as c:
        row = c.execute("SELECT * FROM alarms WHERE id = ?", (alarm_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Alarm not found")
        if row["status"] != "ACTIVE":
            raise HTTPException(status_code=409, detail=f"Alarm already {row['status']}")
        c.execute("UPDATE alarms SET status = 'ACKNOWLEDGED', acked_at = ? WHERE id = ?", (_now_iso(), alarm_id))
        c.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('ALARM_ACK', ?, ?)",
                  (json.dumps({"alarm_id": alarm_id}), _now_iso()))
    buzzer = None
    if config.sensor_mode() == "serial":
        buzzer = send_serial_command((os.getenv("SERIAL_PORT") or "COM3").strip(), int(os.getenv("SERIAL_BAUDRATE", "9600")), "BUZZ_OFF")
    return {"alarm_id": alarm_id, "status": "ACKNOWLEDGED", "buzzer_off": buzzer}


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------

@app.get("/api/audit-log")
def get_audit_log(limit: int = 50) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as c:
        rows = c.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)).fetchall()
    items = []
    for r in rows:
        item = dict(r)
        try:
            item["details"] = json.loads(item.pop("details_json"))
        except ValueError:
            item["details"] = item.pop("details_json")
        items.append(item)
    return items


@app.get("/api/audit-log.csv")
def export_audit_log() -> Response:
    with db_session(DB_PATH) as c:
        rows = c.execute("SELECT id, created_at, event_type, details_json FROM audit_log ORDER BY id").fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "created_at_utc", "event_type", "details"])
    w.writerows([tuple(r) for r in rows])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=audit_log.csv"})


# ---------------------------------------------------------------------------
# Legacy endpoints from the earlier prototype (kept; not part of the main demo)
# ---------------------------------------------------------------------------

@app.post("/api/patient/chat")
def patient_chat_endpoint(body: PatientChatInput) -> dict[str, Any]:
    """Patient chat is outside the Phase 1 proposal: disabled unless ENABLE_PATIENT_CHAT=true."""
    if not config.patient_chat_enabled():
        raise HTTPException(status_code=404, detail="Patient chat is disabled (outside the project scope). Set ENABLE_PATIENT_CHAT=true to enable.")
    with db_session(DB_PATH) as conn:
        return patient_reply(conn, body.message)


@app.post("/api/admin/audit")
def admin_audit_endpoint(body: AdminAuditInput) -> dict[str, Any]:
    """Legacy rule-based audit from the earlier prototype. The main agent is /api/agent/run."""
    with sqlite3.connect(DB_PATH, timeout=10) as conn:
        return run_audit(conn, body.goal)


@app.post("/api/iot/reading")
def iot_reading_endpoint(body: IotReadingInput) -> dict[str, Any]:
    """Smart-shelf reading (legacy prototype format)."""
    reading = body.model_dump()
    with sqlite3.connect(DB_PATH, timeout=10) as conn:
        if body.temp_c is not None:
            conn.execute("INSERT INTO sensor_readings (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at, location) "
                         "VALUES (?, ?, ?, ?, 'iot_shelf', ?, ?)",
                         (body.zone, body.temp_c, body.humidity if body.humidity is not None else 50.0, body.store_status, _now_iso(), body.branch))
            conn.commit()
        return check_iot(conn, reading)


# ---------------------------------------------------------------------------
# Approvals and documents
# ---------------------------------------------------------------------------

def _approval_row_to_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["payload"] = json.loads(d.pop("payload_json"))
    raw = d.pop("result_json", None)
    d["result"] = json.loads(raw) if raw else None
    return d


@app.get("/api/approvals")
def get_approvals() -> list[dict[str, Any]]:
    with db_session(DB_PATH) as conn:
        rows = conn.execute("SELECT * FROM approval_queue ORDER BY id DESC").fetchall()
    return [_approval_row_to_dict(r) for r in rows]


def _audit(conn: sqlite3.Connection, event: str, details: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO audit_log (event_type, details_json, created_at) VALUES (?, ?, ?)",
        (event, json.dumps(details, default=str), _now_iso()),
    )


@app.post("/api/approvals/{approval_id}/decision")
def decide_approval(approval_id: int, body: ApprovalDecisionInput) -> dict[str, Any]:
    """Pharmacist decision. Only a PENDING_APPROVAL item can be decided, exactly once.

    APPROVE / EDIT: generate the PDF(s), apply stock changes, then dispatch Discord/email.
    REJECT: record the decision only. No document, no stock change, no message.
    """
    decision = body.decision.upper()
    if decision == "EDIT" and body.edited_payload is None:
        raise HTTPException(status_code=422, detail="EDIT requires edited_payload")

    now = _now_iso()
    created_paths: list[str] = []
    conn = connect(DB_PATH)
    conn.isolation_level = None  # manual transaction: BEGIN IMMEDIATE serialises concurrent decisions
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM approval_queue WHERE id = ?", (approval_id,)).fetchone()
        if not row:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="Approval item not found")
        if row["status"] != "PENDING_APPROVAL":
            conn.execute("ROLLBACK")
            raise HTTPException(
                status_code=409,
                detail=f"Proposal #{approval_id} was already decided (status {row['status']}). Nothing was done.",
            )

        if decision == "REJECT":
            result = {"decision": "REJECT", "documents": [], "stock_changes": [], "dispatch": None}
            conn.execute(
                "UPDATE approval_queue SET status = 'REJECTED', reviewer_note = ?, decided_at = ?, result_json = ? WHERE id = ?",
                (body.note, now, json.dumps(result), approval_id),
            )
            _audit(conn, "APPROVAL_REJECTED", {"approval_id": approval_id, "action_type": row["action_type"], "note": body.note})
            conn.execute("COMMIT")
            return {"approval_id": approval_id, "status": "REJECTED", "external_action_taken": False, **result}

        original = json.loads(row["payload_json"])
        payload = body.edited_payload if decision == "EDIT" else original
        try:
            reasoning = row["reasoning"] + (" [Edited by the pharmacist before approval: the reasoning above describes the "
                                            "agent's original proposal; the table shows the approved quantities.]"
                                            if decision == "EDIT" else "")
            executed = execute_approved(conn, approval_id, row["action_type"], payload, reasoning, now,
                                        override_minimum=body.override_minimum)
        except BelowMinimumError as exc:
            conn.execute("ROLLBACK")
            with db_session(DB_PATH) as c2:
                _audit(c2, "APPROVAL_BLOCKED_BELOW_MINIMUM", {"approval_id": approval_id, "decision": decision,
                                                             "shortfalls": exc.shortfalls})
            raise HTTPException(status_code=422, detail={
                "code": "BELOW_SUPPLIER_MINIMUM",
                "message": f"Not approved: {exc} Proposal #{approval_id} is still pending; nothing was generated or sent.",
                "shortfalls": exc.shortfalls})
        except ActionError as exc:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=422, detail=f"Cannot execute proposal #{approval_id}: {exc}. It is still pending.")
        created_paths = [d["path"] for d in executed["documents"]]

        result = {"decision": decision, "edited": decision == "EDIT", **executed, "dispatch": None}
        conn.execute(
            """UPDATE approval_queue SET status = 'APPROVED', payload_json = ?, reviewer_note = ?, decided_at = ?, result_json = ?
               WHERE id = ?""",
            (json.dumps(payload), body.note, now, json.dumps(result), approval_id),
        )
        _audit(conn, "APPROVAL_APPROVED", {
            "approval_id": approval_id, "action_type": row["action_type"], "decision": decision,
            "original_payload": original if decision == "EDIT" else None,
            "documents": [d["doc_id"] for d in executed["documents"]], "stock_changes": executed["stock_changes"],
            "below_minimum_override": executed.get("below_minimum_override", False),
            "minimum_check": executed.get("minimum_check"), "note": body.note,
        })
        conn.execute("COMMIT")
    except HTTPException:
        raise
    except Exception as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        for p in created_paths:
            Path(p).unlink(missing_ok=True)
        with db_session(DB_PATH) as c2:
            _audit(c2, "APPROVAL_EXECUTION_FAILED", {"approval_id": approval_id, "error": f"{type(exc).__name__}: {exc}"})
        raise HTTPException(status_code=500, detail=f"Execution failed ({type(exc).__name__}: {exc}). Proposal #{approval_id} is still pending; nothing was changed.")
    finally:
        conn.close()

    # External dispatch only after the decision and stock changes are committed.
    sent = dispatch(approval_id, row["action_type"], result["documents"])
    result["dispatch"] = sent
    with db_session(DB_PATH) as c3:
        c3.execute("UPDATE approval_queue SET result_json = ? WHERE id = ?", (json.dumps(result), approval_id))
        _audit(c3, "APPROVAL_DISPATCHED", {"approval_id": approval_id, **sent})
    return {"approval_id": approval_id, "status": "APPROVED", "external_action_taken": True, **result,
            "document": _doc_summary(result["documents"][0]) if result["documents"] else None,
            "discord": _channel_summary(sent.get("discord"))}


def _doc_summary(d: dict[str, Any]) -> dict[str, Any]:
    return {"id": d["doc_id"], "type": d["doc_type"], "path": d["path"], "download_url": d["url"]}


def _channel_summary(c: dict[str, Any] | None) -> dict[str, Any]:
    c = c or {}
    return {"status": c.get("status"), "label": c.get("label"), "http_status": c.get("http_status"), "reason": c.get("reason")}


@app.get("/api/approvals/{approval_id}/pdf")
def approval_pdf(approval_id: int, index: int = 0) -> FileResponse:
    """In-app channel: the PDF generated when this proposal was approved (index > 0 for the 2nd document, if any)."""
    with db_session(DB_PATH) as conn:
        rows = conn.execute("SELECT doc_id, file_path FROM documents WHERE approval_id = ? ORDER BY id", (approval_id,)).fetchall()
    if not rows or not (0 <= index < len(rows)) or not Path(rows[index]["file_path"]).is_file():
        raise HTTPException(status_code=404, detail=f"No PDF for proposal #{approval_id}")
    return FileResponse(rows[index]["file_path"], media_type="application/pdf", filename=f"{rows[index]['doc_id']}.pdf")


@app.get("/api/documents")
def list_documents(limit: int = 50) -> list[dict[str, Any]]:
    with db_session(DB_PATH) as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall()
    return [{**dict(r), "url": f"/api/documents/{r['doc_id']}"} for r in rows]


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str) -> FileResponse:
    """Serve a generated PDF. The path comes from the documents table, never from the URL."""
    with db_session(DB_PATH) as conn:
        row = conn.execute("SELECT file_path FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if not row or not Path(row["file_path"]).is_file():
        raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")
    return FileResponse(row["file_path"], media_type="application/pdf", filename=f"{doc_id}.pdf")
