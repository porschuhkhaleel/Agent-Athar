"""Generate Agent Athar's synthetic demo data (random seed 42).

All data is synthetic: fictional distributors, generic product names, no people.
Dates are anchored to the day the script runs (so near-expiry batches stay near
expiry whenever the demo is run); with the same date the output is identical.

Sites (as in the Phase 1 proposal): a warehouse WH-MAIN (no retail sales), a high-demand branch BR-1
(~65% of sales) and a slower branch BR-2 (~35%). 30 SKUs, SKU-101 to SKU-130.

Writes:
  data/seed/products.json, data/seed/suppliers.json
  data/seed/sales_history.csv        720 rows: 30 SKUs x 2 branches x 12 half-months (sale_date, location, sku, quantity_sold, price)
  data/raw/inventory.csv             90 rows: 30 SKUs x 3 sites, clean
  data/raw/branch1_raw_export.csv    12 messy rows from BR-1 (planted problems)
  data/raw/branch2_raw_export.json   12 messy entries from BR-2 (planted problems)
  data/raw/<3 extra messy files>     copied from data/samples/ (Arabic stocktake, tab-separated delivery note, nested POS dump)
Usage:  python scripts/generate_data.py [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import random
import sys

BASE = Path(__file__).resolve().parent.parent
WAREHOUSE = "WH-MAIN"
BRANCHES = ["BR-1", "BR-2"]
SITES = [WAREHOUSE] + BRANCHES
# Hand-written messy files (different shapes from the planted ones); copied into data/raw on every reset.
EXTRA_RAW_SAMPLES = ["wh_main_stocktake_ar.csv", "br1_delivery_note.tsv", "br2_pos_dump.json"]
SITE_FACTOR = {"BR-1": 1.0, "BR-2": 0.54}  # ~65% / ~35% of sales

SUPPLIERS = [
    {"name": "Levant Pharma Supply", "min_order_jod": 50.0, "return_window_months": 6, "lead_time_days": 2, "return_credit_pct": 100},
    {"name": "Jordan Valley Distributors", "min_order_jod": 75.0, "return_window_months": 3, "lead_time_days": 3, "return_credit_pct": 50},
    {"name": "Petra MedTrade", "min_order_jod": 60.0, "return_window_months": 0, "lead_time_days": 4, "return_credit_pct": 0},
]
L, J, P = (s["name"] for s in SUPPLIERS)

# sku, name, zone, unit price (JOD), supplier, BR-1 monthly base demand
PRODUCTS = [
    ("SKU-101", "Paracetamol 500mg Tablets (24s)", "room", 1.20, L, 170),
    ("SKU-102", "Ibuprofen 400mg Tablets (20s)", "room", 1.80, L, 120),
    ("SKU-103", "Amoxicillin 500mg Capsules (20s)", "room", 3.40, J, 70),
    ("SKU-104", "Co-Amoxiclav 625mg Tablets (14s)", "room", 5.80, J, 45),
    ("SKU-105", "Azithromycin 250mg Capsules (6s)", "room", 4.90, J, 40),
    ("SKU-106", "Omeprazole 20mg Capsules (14s)", "room", 2.60, L, 90),
    ("SKU-107", "Metformin 500mg Tablets (30s)", "room", 2.10, L, 110),
    ("SKU-108", "Amlodipine 5mg Tablets (30s)", "room", 2.40, P, 80),
    ("SKU-109", "Atorvastatin 20mg Tablets (30s)", "room", 4.30, P, 75),
    ("SKU-110", "Losartan 50mg Tablets (30s)", "room", 3.90, P, 30),
    ("SKU-111", "Salbutamol Inhaler 100mcg", "room", 3.20, J, 35),
    ("SKU-112", "Vitamin D3 Drops 400IU 15ml", "room", 6.00, P, 120),
    ("SKU-113", "Vitamin C 1000mg Effervescent (20s)", "room", 3.75, L, 95),
    ("SKU-114", "Oral Rehydration Salts (10 sachets)", "room", 1.50, L, 60),
    ("SKU-115", "Cetirizine 10mg Tablets (20s)", "room", 1.90, J, 85),
    ("SKU-116", "Loratadine 10mg Tablets (20s)", "room", 2.20, J, 55),
    ("SKU-117", "Saline Nasal Spray 30ml", "room", 2.80, L, 50),
    ("SKU-118", "Chlorhexidine Mouthwash 250ml", "room", 3.10, L, 35),
    ("SKU-119", "Hydrocortisone 1% Cream 15g", "room", 2.50, J, 40),
    ("SKU-120", "Zinc Oxide Cream 50g", "room", 2.30, L, 6),
    ("SKU-121", "Insulin Glargine 100U/mL Pen", "fridge", 14.50, L, 22),
    ("SKU-122", "Insulin Aspart 100U/mL Pen", "fridge", 13.80, L, 18),
    ("SKU-123", "Hepatitis B Vaccine 10mcg/0.5mL", "fridge", 9.50, J, 12),
    ("SKU-124", "Liraglutide 6mg/mL Pen", "fridge", 19.00, P, 10),
    ("SKU-125", "Folic Acid 5mg Tablets (30s)", "room", 1.10, J, 60),
    ("SKU-126", "Ferrous Sulfate 200mg Tablets (28s)", "room", 1.40, J, 50),
    ("SKU-127", "Glucose Test Strips (50s)", "room", 11.00, P, 25),
    ("SKU-128", "Elastic Bandage 10cm", "room", 1.60, P, 6),
    ("SKU-129", "Digital Thermometer", "room", 4.50, P, 9),
    ("SKU-130", "Antiseptic Wipes (100s)", "room", 3.30, L, 45),
]
OLD_CODES = {"SKU-101": "PAR-500"}

# Planted scenarios (all relative to the run date)
LOW_STOCK_DAYS = {("SKU-102", "BR-1"): 4, ("SKU-106", "BR-1"): 6, ("SKU-113", "BR-1"): 5, ("SKU-114", "BR-1"): 8,
                  ("SKU-103", "BR-1"): 5, ("SKU-115", "BR-1"): 7, ("SKU-116", "BR-1"): 9,
                  ("SKU-129", "BR-1"): 5, ("SKU-110", "BR-1"): 45, ("SKU-107", "BR-2"): 6}
# Autumn/winter demand shift: peak multiplier for cold-season items, scaled by month weight below.
SEASONAL_PEAK = {"SKU-117": 1.8, "SKU-113": 1.5, "SKU-101": 1.25}
SEASON_WEIGHT = {9: 0.2, 10: 0.6, 11: 1.0, 12: 1.0, 1: 1.0, 2: 0.6, 3: 0.3}
# Planted seasonal spike: Saline Nasal Spray at BR-1 holds 14 days at the recent (winter) rate. The agent's 3-month
# burn rate flags it (14 < lead time 2 + 14 review days); a fixed 6-month-average rule would see ~17 days and wait.
LOW_STOCK_DAYS[("SKU-117", "BR-1")] = 14
DEMAND_OVERRIDE = {("SKU-112", "BR-2"): 0.1, ("SKU-128", "BR-2"): 0.0}
# (sku, site, batch, qty, days until expiry): extra near-expiry batches
NEAR_EXPIRY = [
    ("SKU-112", "BR-2", "VD-2409", 30, 40),    # slow at BR-2, busy BR-1, supplier takes no returns -> transfer
    ("SKU-120", "BR-1", "ZO-2411", 40, 60),    # slow everywhere, supplier 6-month window, full credit -> return
    ("SKU-125", "WH-MAIN", "FA-2410", 200, 75),  # warehouse sells nothing: transfer what BR-1 can sell, return the rest (3-month window)
    ("SKU-128", "BR-1", "EB-2408", 25, 50),    # no other site sells it, supplier takes no returns -> hold for human
]


def iso(d: date) -> str:
    return d.isoformat()


def month_labels(today: date, n: int = 6) -> list[str]:
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y:04d}-{m:02d}")
    return sorted(out)


def _archive_stale(raw_dir: Path, keep: set[str], today: date) -> list[str]:
    """Move files in data/raw that this generator no longer writes (e.g. an older layout) out of the way. Nothing is deleted."""
    moved = []
    stale = [p for p in raw_dir.iterdir() if p.is_file() and p.name not in keep]
    if stale:
        dest = BASE / "data" / "raw_archive" / today.isoformat()
        dest.mkdir(parents=True, exist_ok=True)
        for p in stale:
            p.replace(dest / p.name)
            moved.append(p.name)
    return moved


def generate(today: date) -> dict[str, int]:
    rng = random.Random(42)
    seed_dir, raw_dir = BASE / "data" / "seed", BASE / "data" / "raw"
    seed_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    stale = _archive_stale(raw_dir, {"inventory.csv", "branch1_raw_export.csv", "branch2_raw_export.json", *EXTRA_RAW_SAMPLES}, today)
    for name in EXTRA_RAW_SAMPLES:
        src = BASE / "data" / "samples" / name
        if src.is_file():
            (raw_dir / name).write_bytes(src.read_bytes())

    products = [{"sku": s, "name": n, "storage_zone": z, "unit_price_jod": p, "supplier": sup,
                 "old_codes": OLD_CODES.get(s, "")} for s, n, z, p, sup, _ in PRODUCTS]
    (seed_dir / "products.json").write_text(json.dumps(products, indent=2), encoding="utf-8")
    (seed_dir / "suppliers.json").write_text(json.dumps(SUPPLIERS, indent=2), encoding="utf-8")

    # --- 6 months of sales: 30 SKUs x 2 branches x 12 half-months = 720 rows -------------
    months = month_labels(today)
    sales_rows, recent_daily = [], {}
    for sku, name, zone, price, sup, base in PRODUCTS:
        slope = rng.uniform(-0.04, 0.06)
        for site in BRANCHES:
            factor = DEMAND_OVERRIDE.get((sku, site), SITE_FACTOR[site])
            qtys = []
            for i, mlabel in enumerate(months):
                season = 1 + (SEASONAL_PEAK.get(sku, 1.0) - 1) * SEASON_WEIGHT.get(int(mlabel[5:7]), 0.0)
                q = max(0, round(base * factor * season * (1 + slope * (i - 5)) * rng.uniform(0.85, 1.15)))
                qtys.append(q)
                first = q // 2 if q < 2 else round(q * rng.uniform(0.42, 0.58))
                sales_rows.append([f"{mlabel}-01", site, sku, first, price])
                sales_rows.append([f"{mlabel}-16", site, sku, q - first, price])
            recent_daily[(sku, site)] = sum(qtys[-3:]) / 3 / 30.0
    with (seed_dir / "sales_history.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sale_date", "location", "sku", "quantity_sold", "price"])
        w.writerows(sales_rows)

    # --- inventory.csv: one batch per SKU and site (90 rows) ---------------------------
    near = {(sku, site): (batch, qty, d) for sku, site, batch, qty, d in NEAR_EXPIRY}
    low_skus = {sku for sku, _ in LOW_STOCK_DAYS}
    inv_rows = []
    for sku, name, zone, price, sup, base in PRODUCTS:
        for site in SITES:
            if (sku, site) in near:
                batch, qty, d = near[(sku, site)]
                expiry = today + timedelta(days=d)
            else:
                if site == WAREHOUSE:
                    # Warehouse reserve: ~3-6 weeks of total branch demand; out of stock for the SKUs the branches are short of.
                    daily = sum(recent_daily[(sku, b)] for b in BRANCHES)
                    qty = 0 if sku in low_skus else round(daily * rng.uniform(20, 45))
                else:
                    daily = recent_daily[(sku, site)]
                    days = LOW_STOCK_DAYS.get((sku, site), rng.uniform(35, 120))
                    qty = max(1 if (sku, site) in LOW_STOCK_DAYS else 0, round(daily * days))
                batch = f"{sku[-3:]}-{site.replace('-', '')[:2]}{rng.randint(100, 999)}"
                expiry = today + timedelta(days=rng.randint(200, 700))
            inv_rows.append([sku, name, batch, site, qty, iso(expiry), f"{price:.2f}", sup, zone,
                             "2-8" if zone == "fridge" else "<=25"])
    with (raw_dir / "inventory.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sku", "name", "batch", "location", "quantity", "expiry_date", "unit_price_jod", "supplier",
                    "storage_zone", "storage_temp_c"])
        w.writerows(inv_rows)

    far = today + timedelta(days=420)
    later = today + timedelta(days=510)

    # --- branch1_raw_export.csv: 12 messy rows (new deliveries at BR-1) ----------------
    # Mismatched headers, extra spaces, mixed date formats, "boxes", plus planted problems.
    rows1 = [["Item Code", " Description ", "Batch No", "Exp. Date", "Qty On Hand", "Unit Cost", "Shelf"],
             ["SKU-104", "  Co-Amoxiclav 625mg Tablets (14s) ", "104-D1", later.strftime("%d/%m/%Y") if later.day > 12 else iso(later), "20", "5.80", "A2"],
             ["SKU-108", "Amlodipine 5mg Tablets (30s)", " 108-D1 ", later.strftime("%b %d, %Y"), "30 boxes", "2.40", "A4"],
             ["SKU-117", "Saline Nasal Spray 30ml", "117-D7", iso(far), "", "2.80", "B2"],                                  # blank qty
             ["SKU-118", "Chlorhexidine Mouthwash 250ml", "118-D3", "", "14", "3.10", "B3"],                                # missing expiry
             [" SKU-122 ", "Insulin Aspart 100U/mL Pen", "122-D2", later.strftime("%d %b %Y"), "6", "13.80", "F1"],
             ["SKU-130", "Antiseptic Wipes (100s)", "130-D5", iso(far), "18", "3.30", "C1"],                               # duplicate ...
             ["SKU-130", "Antiseptic Wipes (100s)", "130-D5", iso(far), "81", "3.30", "C1"],                               # ... different qty
             ["PAR-500", "Paracetamol 500mg Tablets (24s)", "101-D9", iso(far), "60 boxes", "1.20", "A1"],                  # updated code
             ["SKU-999", "Herbal Throat Lozenges", "999-D2", iso(far), "25", "1.90", "D4"],                                  # unknown SKU
             ["SKU-119", "Hydrocortisone 1% Cream 15g", "119-D2", f"03/04/{far.year}", "10", "2.50", "B1"],               # ambiguous date
             ["SKU-127", "Glucose Test Strips (50s)", "127-D4", later.strftime("%Y/%m/%d"), "12 pcs", "11.00", "E2"],
             ["SKU-109", "Atorvastatin 20mg Tablets (30s)", "109-D1", later.strftime("%B %d, %Y"), "15", "4.30", "A5"]]
    with (raw_dir / "branch1_raw_export.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows1)

    # --- branch2_raw_export.json: 12 messy entries (new deliveries at BR-2) ------------
    # Different keys, null quantities, a missing expiry key, text quantities ("30 boxes"), text dates ("Dec 22, 2026").
    items2 = [
        {"code": "SKU-102", "product": "Ibuprofen 400mg Tablets (20s)", "lot": "102-E1", "expires": later.strftime("%b %d, %Y"), "quantity": "30 boxes", "price_jod": "1.80"},
        {"code": "SKU-111", "product": "Salbutamol Inhaler 100mcg", "lot": "111-E1", "expires": iso(later), "quantity": 12, "price_jod": "3.20"},
        {"code": "SKU-126", "product": "Ferrous Sulfate 200mg Tablets (28s)", "lot": "126-E4", "expires": iso(far), "quantity": None, "price_jod": "1.40"},      # null quantity
        {"code": "SKU-121", "product": "Insulin Glargine 100U/mL Pen", "lot": "121-E2", "quantity": 4, "price_jod": "14.50"},                                    # no expiry key
        {"code": "SKU-114", "product": "Oral Rehydration Salts (10 sachets)", "lot": "114-E3", "expires": later.strftime("%d-%m-%Y") if later.day > 12 else iso(later), "quantity": "24", "price_jod": "1.50"},
        {"code": "SKU-127", "product": "Glucose Test Strips (50s)", "lot": "127-E1", "expires": f"31/02/{far.year}", "quantity": 8, "price_jod": "11.00"},      # impossible date
        {"code": "SKU-116", "product": "Loratadine 10mg Tablets (20s)", "lot": "116-E5", "expires": iso(far), "quantity": "12 cartons", "price_jod": "2.20"},  # unknown pack unit
        {"code": "SKU-105", "product": "Azithromycin 250mg Capsules (6s)", "lot": "105-E1", "expires": iso(today - timedelta(days=20)), "quantity": 9, "price_jod": "4.90"},  # already expired
        {"code": "SKU-123", "product": "Hepatitis B Vaccine 10mcg/0.5mL", "lot": "123-E2", "expires": later.strftime("%B %d, %Y"), "quantity": "5 boxes", "price_jod": "9.50"},
        {"code": "SKU-113", "product": "Vitamin C 1000mg Effervescent (20s)", "lot": "113-E6", "expires": later.strftime("%Y/%m/%d"), "quantity": "10", "price_jod": "3.75"},
        {"code": "SKU-119", "product": "Hydrocortisone 1% Cream 15g", "lot": "119-E1", "expires": iso(later), "quantity": "-6", "price_jod": "2.50"},     # negative quantity
        {"code": "SKU-110", "product": "Losartan 50mg Tablets (30s)", "lot": "110-E2", "expires": f"Dec 22, {later.year}", "quantity": 7, "price_jod": "3.90"},
    ]
    (raw_dir / "branch2_raw_export.json").write_text(
        json.dumps({"export": "POS v2 stock snapshot", "branch": "Branch 2", "exported_on": iso(today), "items": items2}, indent=2),
        encoding="utf-8")

    return {"products": len(products), "suppliers": len(SUPPLIERS), "sales_rows": len(sales_rows),
            "inventory_rows": len(inv_rows), "br1_rows": len(rows1) - 1, "br2_rows": len(items2), "archived_stale_raw_files": stale}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="anchor date YYYY-MM-DD (default: today)")
    args = ap.parse_args()
    anchor = date.fromisoformat(args.date) if args.date else date.today()
    print(json.dumps(generate(anchor), indent=2))
    sys.exit(0)
