from datetime import date, timedelta
import sqlite3
from typing import Any


SAMPLE_SUPPLIERS = [
    ("Hikma Pharma", 50.0, 6, 2),
    ("Tabuk / Astra Med", 60.0, 3, 3),
    ("Dar Al Dawa", 45.0, 6, 2),
]


def _build_sample_inventory() -> list[tuple[Any, ...]]:
    far = (date.today() + timedelta(days=400)).isoformat()
    in20 = (date.today() + timedelta(days=20)).isoformat()
    return [
        # Fridge cold-chain batch (2-8 C)
        (
            "INS-100",
            "Insulin Glargine 100U/mL Pen",
            "BATCH-F01",
            "BR-1",
            6,
            "2027-04-15",
            14.5,
            "Hikma Pharma",
            "fridge",
        ),
        # Low-stock room item -> triggers planner PURCHASE_ORDER
        (
            "AMX-500",
            "Amoxicillin 500mg Capsules (20s)",
            "BATCH-R12",
            "BR-1",
            4,
            "2028-02-10",
            4.25,
            "Dar Al Dawa",
            "room",
        ),
        # Near-expiry item -> triggers planner EXPIRY_TRIAGE
        (
            "AUG-625",
            "Co-Amoxiclav 625mg Tablets (14s)",
            "BATCH-E04",
            "BR-1",
            15,
            "2027-03-20",
            5.8,
            "Hikma Pharma",
            "room",
        ),
        # Member 2 & 3 SKUs: Panadol Extra (out of stock at BR-1, available at BR-2 & WH-MAIN)
        (
            "SKU-100",
            "Panadol Extra",
            "BATCH-P01",
            "BR-1",
            0,
            far,
            2.5,
            "Hikma Pharma",
            "room",
        ),
        (
            "SKU-100",
            "Panadol Extra",
            "BATCH-P02",
            "BR-2",
            40,
            far,
            2.5,
            "Hikma Pharma",
            "room",
        ),
        (
            "SKU-100",
            "Panadol Extra",
            "BATCH-P03",
            "WH-MAIN",
            300,
            far,
            2.5,
            "Hikma Pharma",
            "room",
        ),
        # Member 3 Arduino Smart Shelf SKU (low stock at BR-1)
        (
            "SKU-101",
            "Vitamin C Effervescent",
            "BATCH-V01",
            "BR-1",
            4,
            far,
            3.75,
            "Dar Al Dawa",
            "room",
        ),
        (
            "SKU-101",
            "Vitamin C Effervescent",
            "BATCH-V02",
            "WH-MAIN",
            100,
            far,
            3.75,
            "Dar Al Dawa",
            "room",
        ),
        # Member 2 Expiry Redistribution SKU (in stock at BR-1, expiring soon at BR-2)
        (
            "SKU-102",
            "Vitamin D Drops",
            "BATCH-D01",
            "BR-1",
            50,
            far,
            6.0,
            "Tabuk / Astra Med",
            "room",
        ),
        (
            "SKU-102",
            "Vitamin D Drops",
            "BATCH-D02",
            "BR-2",
            30,
            in20,
            6.0,
            "Tabuk / Astra Med",
            "room",
        ),
    ]


SAMPLE_SALES = [
    ("2026-11", "BR-1", "INS-100", 18, 14.5),
    ("2026-11", "BR-1", "AMX-500", 32, 4.25),
    ("2026-11", "BR-1", "AUG-625", 9, 5.8),
    ("2026-11", "BR-1", "SKU-100", 120, 2.5),
    ("2026-11", "BR-1", "SKU-101", 60, 3.75),
    ("2026-11", "BR-1", "SKU-102", 45, 6.0),
]


def seed_demo_data(db_path: str, reset: bool = False) -> dict[str, Any]:
    """Populate sample pharmacy data idempotently (or reset first if reset=True)."""
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()

        if reset:
            cur.execute("DELETE FROM sales_history")
            cur.execute("DELETE FROM inventory")
            cur.execute("DELETE FROM suppliers")
            cur.execute("DELETE FROM approval_queue WHERE status = 'PENDING_APPROVAL'")

        existing_inv = cur.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
        existing_sup = cur.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0]
        existing_sales = cur.execute("SELECT COUNT(*) FROM sales_history").fetchone()[0]

        if existing_sup == 0:
            cur.executemany(
                """
                INSERT INTO suppliers (name, min_order_jod, return_window_months, lead_time_days)
                VALUES (?, ?, ?, ?)
                """,
                SAMPLE_SUPPLIERS,
            )

        if existing_inv == 0:
            cur.executemany(
                """
                INSERT INTO inventory
                    (sku, name, batch, location, quantity, expiry_date, unit_price_jod, supplier, storage_zone)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _build_sample_inventory(),
            )

        if existing_sales == 0:
            cur.executemany(
                """
                INSERT INTO sales_history (period_label, location, sku, quantity_sold, unit_price_jod)
                VALUES (?, ?, ?, ?, ?)
                """,
                SAMPLE_SALES,
            )

        conn.commit()

        return {
            "seeded": True,
            "reset": reset,
            "counts": {
                "suppliers": cur.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0],
                "inventory": cur.execute("SELECT COUNT(*) FROM inventory").fetchone()[0],
                "sales_history": cur.execute("SELECT COUNT(*) FROM sales_history").fetchone()[0],
            },
        }