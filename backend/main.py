from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from backend.actions import ActionError, dispatch, execute_approved
from backend.agents import check_iot, patient_reply, run_audit
from backend.db import connect, init_db
from backend.notifier import send_discord_alert, send_email_alert
from backend.planner import run_planner_loop
from backend.seed import seed_demo_data
from backend.telemetry import read_serial_batch

DB_PATH = os.getenv("SQLITE_PATH", "./data/athar.db")
init_db(DB_PATH)


def _dedupe_pending_approvals(db_path: str) -> None:
    """Remove identical duplicate PENDING_APPROVAL rows while keeping the newest one."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, action_type, payload_json
            FROM approval_queue
            WHERE status = 'PENDING_APPROVAL'
            ORDER BY id DESC
            """
        ).fetchall()
        seen: set[tuple[str, str]] = set()
        to_delete: list[int] = []
        for row_id, action_type, payload_json in rows:
            key = (str(action_type), str(payload_json))
            if key in seen:
                to_delete.append(int(row_id))
            else:
                seen.add(key)
        if to_delete:
            placeholders = ",".join("?" for _ in to_delete)
            conn.execute(f"DELETE FROM approval_queue WHERE id IN ({placeholders})", to_delete)
            conn.commit()


_dedupe_pending_approvals(DB_PATH)

app = FastAPI(title="Agent Athar API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentRunInput(BaseModel):
    trigger_type: str = "goal"
    goal_text: str | None = None
    branch: str | None = None
    store_status: str = "open"
    readings: list[dict[str, Any]] | None = None


class SimulateSensorInput(BaseModel):
    zone: str = "fridge"
    temp_c: float = 10.6
    humidity_pct: float = 65.0
    store_status: str = "closed"
    samples: int = 3


class PollSensorInput(BaseModel):
    zone: str = "fridge"
    temp_c: float = 10.6
    humidity_pct: float = 65.0
    store_status: str = "closed"
    samples: int = 3


class SeedDemoInput(BaseModel):
    reset: bool = False


class ApprovalDecisionInput(BaseModel):
    decision: Literal["APPROVE", "EDIT", "REJECT", "approve", "edit", "reject"]
    edited_payload: dict[str, Any] | None = None
    note: str | None = None


class PatientChatInput(BaseModel):
    message: str


class AdminAuditInput(BaseModel):
    goal: str = "Check low stock and expiring medicines"


class IotReadingInput(BaseModel):
    sku: str = "SKU-101"
    units: int | None = None
    temp_c: float | None = None
    humidity: float | None = None
    branch: str = "BR-1"
    zone: str = "room"
    store_status: str = "open"


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/inventory")
def get_inventory(branch: str | None = None) -> list[dict[str, Any]]:
    """Return inventory rows, optionally filtered by branch/location."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        if branch:
            rows = conn.execute(
                "SELECT * FROM inventory WHERE location = ? ORDER BY id DESC",
                (branch,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM inventory ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/sensors/latest")
def get_latest_sensors(limit: int = 20) -> list[dict[str, Any]]:
    """Return most recent temperature and humidity readings."""
    safe_limit = max(1, min(limit, 200))
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM sensor_readings ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/audit-log")
def get_audit_log(limit: int = 50) -> list[dict[str, Any]]:
    """Return recent audit log events with parsed JSON details."""
    safe_limit = max(1, min(limit, 200))
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()

    items = []
    for r in rows:
        item = dict(r)
        try:
            item["details"] = json.loads(item.pop("details_json"))
        except Exception:
            item["details"] = item.pop("details_json")
        items.append(item)
    return items


@app.post("/api/demo/seed")
def seed_endpoint(body: SeedDemoInput) -> dict[str, Any]:
    """Populate realistic pharmacy sample rows for local testing and demos."""
    return seed_demo_data(DB_PATH, reset=body.reset)


@app.post("/api/patient/chat")
def patient_chat_endpoint(body: PatientChatInput) -> dict[str, Any]:
    """Patient-facing bilingual stock & consultation booking agent with medical red-line guardrails."""
    with sqlite3.connect(DB_PATH) as conn:
        return patient_reply(conn, body.message)


@app.post("/api/admin/audit")
def admin_audit_endpoint(body: AdminAuditInput) -> dict[str, Any]:
    """Run Member 2's deterministic inventory & expiry audit and queue proposals for approval."""
    with sqlite3.connect(DB_PATH) as conn:
        return run_audit(conn, body.goal)


@app.post("/api/iot/reading")
def iot_reading_endpoint(body: IotReadingInput) -> dict[str, Any]:
    """Ingest a smart-shelf JSON reading (Member 3 Arduino format) and run IoT guardrails."""
    now = _now_iso()
    reading = body.model_dump()
    with sqlite3.connect(DB_PATH) as conn:
        if body.temp_c is not None or body.humidity is not None:
            conn.execute(
                """
                INSERT INTO sensor_readings
                    (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at)
                VALUES (?, ?, ?, ?, 'iot_shelf', ?)
                """,
                (
                    body.zone,
                    float(body.temp_c if body.temp_c is not None else 22.0),
                    float(body.humidity if body.humidity is not None else 50.0),
                    body.store_status,
                    now,
                ),
            )
            conn.commit()
        return check_iot(conn, reading)


@app.post("/api/agent/run")
def run_agent(body: AgentRunInput) -> dict[str, Any]:
    return run_planner_loop(
        db_path=DB_PATH,
        trigger_type=body.trigger_type,
        goal_text=body.goal_text,
        branch=body.branch,
        readings=body.readings,
        store_status=body.store_status,
    )


@app.post("/api/sensor/simulate")
def simulate_sensor(body: SimulateSensorInput) -> dict[str, Any]:
    """Simulate sensor readings so judges can test cold-chain alerts without hardware."""
    now = _now_iso()
    count = max(1, body.samples)
    readings = []
    for idx in range(count):
        step_temp = round(body.temp_c - (count - 1 - idx) * 0.5, 2)
        readings.append(
            {
                "zone": body.zone,
                "temp_c": step_temp,
                "humidity_pct": body.humidity_pct,
                "store_status": body.store_status,
                "timestamp": now,
            }
        )

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        for r in readings:
            cur.execute(
                """
                INSERT INTO sensor_readings
                    (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at)
                VALUES (?, ?, ?, ?, 'simulated', ?)
                """,
                (r["zone"], r["temp_c"], r["humidity_pct"], r["store_status"], now),
            )
        conn.commit()

    return run_planner_loop(
        db_path=DB_PATH,
        trigger_type="sensor_event",
        goal_text=f"Monitor {body.zone} temperature limits",
        readings=readings,
        store_status=body.store_status,
    )


@app.post("/api/sensor/poll")
def poll_sensor(body: PollSensorInput) -> dict[str, Any]:
    """Read from serial Arduino when SENSOR_MODE=serial; otherwise use simulated readings."""
    mode = (os.getenv("SENSOR_MODE") or "simulated").strip().lower()
    port = (os.getenv("SERIAL_PORT") or "COM3").strip()
    baudrate = int(os.getenv("SERIAL_BAUDRATE", "9600"))
    count = max(1, body.samples)
    now = _now_iso()

    readings: list[dict[str, Any]] = []
    serial_samples: list[dict[str, Any]] = []
    source_mode = "simulated"
    hardware_status = "SIMULATED_MODE"

    if mode == "serial":
        serial_samples = read_serial_batch(
            port=port,
            baudrate=baudrate,
            count=count,
            timeout_s=2.0,
        )
        if serial_samples:
            source_mode = "serial"
            hardware_status = f"SERIAL_CONNECTED_{port}"
            for item in serial_samples:
                hum_val = item.get("humidity_pct")
                if hum_val is None:
                    hum_val = item.get("humidity", body.humidity_pct)
                readings.append(
                    {
                        "zone": str(item.get("zone") or body.zone),
                        "temp_c": float(item.get("temp_c", body.temp_c)),
                        "humidity_pct": float(hum_val),
                        "store_status": str(item.get("store_status") or body.store_status),
                        "timestamp": str(item.get("timestamp") or now),
                    }
                )
        else:
            hardware_status = f"SERIAL_UNAVAILABLE_FALLBACK_SIM_{port}"

    if not readings:
        for idx in range(count):
            step_temp = round(body.temp_c - (count - 1 - idx) * 0.5, 2)
            readings.append(
                {
                    "zone": body.zone,
                    "temp_c": step_temp,
                    "humidity_pct": body.humidity_pct,
                    "store_status": body.store_status,
                    "timestamp": now,
                }
            )

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        for r in readings:
            cur.execute(
                """
                INSERT INTO sensor_readings
                    (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (r["zone"], r["temp_c"], r["humidity_pct"], r["store_status"], source_mode, now),
            )
        conn.commit()

        for item in serial_samples:
            if "sku" in item or "units" in item:
                check_iot(conn, item)

    planner_out = run_planner_loop(
        db_path=DB_PATH,
        trigger_type="sensor_event",
        goal_text=f"Monitor {body.zone} temperature limits ({mode})",
        readings=readings,
        store_status=body.store_status,
    )
    planner_out["sensor_mode"] = mode
    planner_out["source_mode"] = source_mode
    planner_out["hardware_status"] = hardware_status
    return planner_out


def _approval_row_to_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["payload"] = json.loads(d.pop("payload_json"))
    raw = d.pop("result_json", None)
    d["result"] = json.loads(raw) if raw else None
    return d


@app.get("/api/approvals")
def get_approvals() -> list[dict[str, Any]]:
    with connect(DB_PATH) as conn:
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
            executed = execute_approved(conn, approval_id, row["action_type"], payload, row["reasoning"], now)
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
        })
        conn.execute("COMMIT")
    except HTTPException:
        raise
    except Exception as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        for p in created_paths:
            Path(p).unlink(missing_ok=True)
        with connect(DB_PATH) as c2:
            _audit(c2, "APPROVAL_EXECUTION_FAILED", {"approval_id": approval_id, "error": f"{type(exc).__name__}: {exc}"})
        raise HTTPException(status_code=500, detail=f"Execution failed ({type(exc).__name__}: {exc}). Proposal #{approval_id} is still pending; nothing was changed.")
    finally:
        conn.close()

    # External dispatch only after the decision and stock changes are committed.
    sent = dispatch(approval_id, row["action_type"], result["documents"])
    result["dispatch"] = sent
    with connect(DB_PATH) as c3:
        c3.execute("UPDATE approval_queue SET result_json = ? WHERE id = ?", (json.dumps(result), approval_id))
        _audit(c3, "APPROVAL_DISPATCHED", {"approval_id": approval_id, **sent})
    return {"approval_id": approval_id, "status": "APPROVED", "external_action_taken": True, **result}


@app.get("/api/documents")
def list_documents(limit: int = 50) -> list[dict[str, Any]]:
    with connect(DB_PATH) as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall()
    return [{**dict(r), "url": f"/api/documents/{r['doc_id']}"} for r in rows]


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str) -> FileResponse:
    """Serve a generated PDF. The path comes from the documents table, never from the URL."""
    with connect(DB_PATH) as conn:
        row = conn.execute("SELECT file_path FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
    if not row or not Path(row["file_path"]).is_file():
        raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")
    return FileResponse(row["file_path"], media_type="application/pdf", filename=f"{doc_id}.pdf")
