from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any


def init_db(db_path: str) -> None:
    """Create the SQLite database and tables if they do not exist yet."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()

        cur.execute("""
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            batch TEXT NOT NULL,
            location TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            expiry_date TEXT NOT NULL,
            unit_price_jod REAL NOT NULL,
            supplier TEXT NOT NULL,
            storage_zone TEXT NOT NULL DEFAULT 'room'
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS sales_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            period_label TEXT NOT NULL,
            location TEXT NOT NULL,
            sku TEXT NOT NULL,
            quantity_sold INTEGER NOT NULL,
            unit_price_jod REAL NOT NULL
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS suppliers (
            name TEXT PRIMARY KEY,
            min_order_jod REAL NOT NULL,
            return_window_months INTEGER NOT NULL,
            lead_time_days INTEGER NOT NULL
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS sensor_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone TEXT NOT NULL,
            temp_c REAL NOT NULL,
            humidity_pct REAL NOT NULL,
            store_status TEXT NOT NULL,
            source_mode TEXT NOT NULL,
            recorded_at TEXT NOT NULL
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS approval_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            reasoning TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
            reviewer_note TEXT,
            created_at TEXT NOT NULL,
            decided_at TEXT
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            details_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS consultations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            slot TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'booked',
            created_at TEXT NOT NULL
        )
        """)

        conn.commit()


def add_log(conn: sqlite3.Connection, actor: str, step: str, detail: str) -> None:
    """Adapter for backend/agents.py logging into audit_log."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO audit_log (event_type, details_json, created_at) VALUES (?, ?, ?)",
        (
            f"{actor}:{step}",
            json.dumps({"actor": actor, "step": step, "detail": detail}, ensure_ascii=False),
            now,
        ),
    )


def queue_action(
    conn: sqlite3.Connection,
    action_type: str,
    payload: Any,
    reason: str = "",
) -> int:
    """Adapter for backend/agents.py to enqueue HITL proposals into approval_queue."""
    now = datetime.now(timezone.utc).isoformat()
    payload_str = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO approval_queue
            (action_type, payload_json, reasoning, status, created_at)
        VALUES (?, ?, ?, 'PENDING_APPROVAL', ?)
        """,
        (action_type, payload_str, reason, now),
    )
    return int(cur.lastrowid)