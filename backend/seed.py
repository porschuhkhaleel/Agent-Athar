"""Demo reset: regenerate the synthetic data and restore a clean, known database state.

Loads reference data (products, suppliers, 6 months of sales) and a short baseline of
in-range simulated sensor readings. Inventory is NOT loaded here: the agent's
`audit_inventory_files` tool reads the raw branch exports in data/raw/, flags bad rows
and imports the clean ones, exactly as it would with a real pharmacy's files.
Previously generated PDFs are moved to outputs/pdfs/archive/<timestamp>/ (never deleted).
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import importlib.util
import json
import shutil
import sqlite3
from typing import Any

from backend import config
from backend.db import connect, init_db, set_state

RESET_TABLES = ["inventory", "sales_history", "suppliers", "products", "approval_queue", "documents",
                "stock_movements", "flagged_rows", "ingested_files", "agent_runs", "alarms", "sensor_readings",
                "audit_log", "app_state", "consultations"]


def _load_generator():
    spec = importlib.util.spec_from_file_location("generate_data", config.BASE_DIR / "scripts" / "generate_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _archive_pdfs() -> str | None:
    folder = config.pdf_dir()
    pdfs = list(folder.glob("*.pdf")) if folder.is_dir() else []
    if not pdfs:
        return None
    dest = folder / "archive" / datetime.now().strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for p in pdfs:
        shutil.move(str(p), dest / p.name)
    return str(dest)


def reset_demo(db_path: str, anchor: date | None = None) -> dict[str, Any]:
    anchor = anchor or date.today()
    generated = _load_generator().generate(anchor)
    archived = _archive_pdfs()
    init_db(db_path)
    seed_dir = config.SEED_DIR
    products = json.loads((seed_dir / "products.json").read_text(encoding="utf-8"))
    suppliers = json.loads((seed_dir / "suppliers.json").read_text(encoding="utf-8"))
    with (seed_dir / "sales_history.csv").open(encoding="utf-8") as f:
        sales = list(csv.DictReader(f))
    # Rows are dated (two per month); the forecast aggregates them by calendar month.
    sales = [{"period_label": (r.get("sale_date") or r.get("period_label") or "")[:7], "location": r["location"], "sku": r["sku"],
              "quantity_sold": r["quantity_sold"], "unit_price_jod": r.get("price") or r.get("unit_price_jod")} for r in sales]

    conn = connect(db_path)
    try:
        with conn:
            for t in RESET_TABLES:
                conn.execute(f"DELETE FROM {t}")
            conn.execute("DELETE FROM sqlite_sequence WHERE name IN (%s)" % ",".join("?" for _ in RESET_TABLES), RESET_TABLES)
            conn.executemany(
                "INSERT INTO products (sku, name, supplier, unit_price_jod, storage_zone, old_codes) VALUES (?, ?, ?, ?, ?, ?)",
                [(p["sku"], p["name"], p["supplier"], p["unit_price_jod"], p["storage_zone"], p["old_codes"]) for p in products])
            conn.executemany(
                "INSERT INTO suppliers (name, min_order_jod, return_window_months, lead_time_days, return_credit_pct) VALUES (?, ?, ?, ?, ?)",
                [(s["name"], s["min_order_jod"], s["return_window_months"], s["lead_time_days"], s["return_credit_pct"]) for s in suppliers])
            conn.executemany(
                "INSERT INTO sales_history (period_label, location, sku, quantity_sold, unit_price_jod) VALUES (?, ?, ?, ?, ?)",
                [(r["period_label"], r["location"], r["sku"], int(r["quantity_sold"]), float(r["unit_price_jod"])) for r in sales])
            now = datetime.now(timezone.utc)
            baseline = []
            for i in range(6):  # last 30 minutes, every 5 minutes, in range
                ts = (now - timedelta(minutes=5 * (5 - i))).isoformat()
                baseline.append(("fridge", round(4.2 + 0.1 * (i % 3), 1), 45.0, "open", "simulated", ts, "BR-1"))
                baseline.append(("room", round(22.0 + 0.2 * (i % 2), 1), 40.0, "open", "simulated", ts, "BR-1"))
            conn.executemany(
                "INSERT INTO sensor_readings (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at, location) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", baseline)
            set_state(conn, "store_status", "open")
            conn.execute("INSERT INTO audit_log (event_type, details_json, created_at) VALUES ('DEMO_RESET', ?, ?)",
                         (json.dumps({"anchor_date": anchor.isoformat(), "generated": generated, "archived_pdfs": archived}),
                          now.isoformat()))
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("products", "suppliers", "sales_history", "inventory", "sensor_readings")}
    finally:
        conn.close()
    return {"reset": True, "anchor_date": anchor.isoformat(), "generated": generated, "counts": counts,
            "archived_pdfs": archived}


def seed_demo_data(db_path: str, reset: bool = True) -> dict[str, Any]:
    """Backwards-compatible name used by older callers: always a full reset."""
    return reset_demo(db_path)


def ensure_seeded(db_path: str) -> bool:
    """Seed on first start (empty database). Returns True if it seeded."""
    init_db(db_path)
    with sqlite3.connect(db_path, timeout=10) as c:
        empty = c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0
    if empty:
        reset_demo(db_path)
    return empty
