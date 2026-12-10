from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS products (
        sku TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        supplier TEXT NOT NULL,
        unit_price_jod REAL NOT NULL,
        storage_zone TEXT NOT NULL DEFAULT 'room',
        old_codes TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS inventory (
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
    )""",
    """CREATE TABLE IF NOT EXISTS sales_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        period_label TEXT NOT NULL,
        location TEXT NOT NULL,
        sku TEXT NOT NULL,
        quantity_sold INTEGER NOT NULL,
        unit_price_jod REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS suppliers (
        name TEXT PRIMARY KEY,
        min_order_jod REAL NOT NULL,
        return_window_months INTEGER NOT NULL,
        lead_time_days INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sensor_readings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone TEXT NOT NULL,
        temp_c REAL NOT NULL,
        humidity_pct REAL NOT NULL,
        store_status TEXT NOT NULL,
        source_mode TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS approval_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        action_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        reasoning TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
        reviewer_note TEXT,
        created_at TEXT NOT NULL,
        decided_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL,
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS consultations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        patient_id TEXT NOT NULL,
        slot TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'booked',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        doc_id TEXT NOT NULL UNIQUE,
        doc_type TEXT NOT NULL,
        approval_id INTEGER,
        file_path TEXT NOT NULL,
        total_jod REAL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS stock_movements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        movement_type TEXT NOT NULL,
        sku TEXT NOT NULL,
        batch TEXT,
        from_location TEXT,
        to_location TEXT,
        quantity INTEGER NOT NULL,
        value_jod REAL,
        doc_id TEXT,
        approval_id INTEGER,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS ingested_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT NOT NULL,
        sha256 TEXT NOT NULL UNIQUE,
        location TEXT,
        rows_total INTEGER NOT NULL,
        rows_clean INTEGER NOT NULL,
        rows_flagged INTEGER NOT NULL,
        ignored_columns TEXT,
        ingested_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS flagged_rows (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT NOT NULL,
        row_number INTEGER NOT NULL,
        reasons TEXT NOT NULL,
        raw_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'OPEN',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS agent_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        goal TEXT NOT NULL,
        trigger_type TEXT NOT NULL,
        mode TEXT NOT NULL,
        mode_detail TEXT NOT NULL,
        refused INTEGER NOT NULL DEFAULT 0,
        trace_json TEXT NOT NULL,
        summary TEXT NOT NULL,
        proposals_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS alarms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone TEXT NOT NULL,
        location TEXT NOT NULL,
        tier TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'ACTIVE',
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        acked_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS app_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
]


def init_db(db_path: str) -> None:
    """Create the SQLite database and all tables if they do not exist yet (safe on every start)."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path, timeout=10) as conn:
        cur = conn.cursor()
        for ddl in SCHEMA:
            cur.execute(ddl)
        # Columns added after the first release: add them to existing databases too.
        _ensure_column(cur, "inventory", "status", "TEXT NOT NULL DEFAULT 'ACTIVE'")
        _ensure_column(cur, "inventory", "source_file", "TEXT")
        _ensure_column(cur, "approval_queue", "result_json", "TEXT")
        _ensure_column(cur, "suppliers", "return_credit_pct", "REAL NOT NULL DEFAULT 100")
        _ensure_column(cur, "sensor_readings", "location", "TEXT NOT NULL DEFAULT 'BR-1'")
        conn.commit()


def _ensure_column(cur: sqlite3.Cursor, table: str, column: str, ddl: str) -> None:
    cols = {row[1] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def connect(db_path: str) -> sqlite3.Connection:
    """Single connection helper: rows by name, WAL journal and a busy timeout to avoid 'database is locked'."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def get_state(conn: sqlite3.Connection, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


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

@contextmanager
def db_session(db_path: str) -> Iterator[sqlite3.Connection]:
    """Connection for one request: commit on success, roll back on error, always close."""
    conn = connect(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()
