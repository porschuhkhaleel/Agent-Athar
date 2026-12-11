"""Generate Agent Athar's synthetic demo data (random seed 42).

All data is synthetic: fictional distributors, generic product names, no people.
Dates are anchored to the day the script runs (so near-expiry batches stay near
expiry whenever the demo is run); with the same date the output is identical.

Writes:
  data/seed/products.json, data/seed/suppliers.json, data/seed/sales_history.csv
  data/raw/branch1_raw_export.csv    messy BR-1 export (planted problems)
  data/raw/branch2_raw_export.json   messy BR-2 export (planted problems)
  data/raw/branch3_inventory.csv     clean BR-3 export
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
SITES = ["BR-1", "BR-2", "BR-3"]
SITE_FACTOR = {"BR-1": 1.0, "BR-2": 0.45, "BR-3": 0.7}

SUPPLIERS = [
    {"name": "Levant Pharma Supply", "min_order_jod": 50.0, "return_window_months": 6, "lead_time_days": 2, "return_credit_pct": 100},
    {"name": "Jordan Valley Distributors", "min_order_jod": 75.0, "return_window_months": 3, "lead_time_days": 3, "return_credit_pct": 50},
    {"name": "Petra MedTrade", "min_order_jod": 60.0, "return_window_months": 0, "lead_time_days": 4, "return_credit_pct": 0},
]
L, J, P = (s["name"] for s in SUPPLIERS)

# sku, name, zone, unit price (JOD), supplier, BR-1 monthly base demand
PRODUCTS = [
    ("ATH-1001", "Paracetamol 500mg Tablets (24s)", "room", 1.20, L, 170),
    ("ATH-1002", "Ibuprofen 400mg Tablets (20s)", "room", 1.80, L, 120),
    ("ATH-1003", "Amoxicillin 500mg Capsules (20s)", "room", 3.40, J, 70),
    ("ATH-1004", "Co-Amoxiclav 625mg Tablets (14s)", "room", 5.80, J, 45),
    ("ATH-1005", "Azithromycin 250mg Capsules (6s)", "room", 4.90, J, 40),
    ("ATH-1006", "Omeprazole 20mg Capsules (14s)", "room", 2.60, L, 90),
    ("ATH-1007", "Metformin 500mg Tablets (30s)", "room", 2.10, L, 110),
    ("ATH-1008", "Amlodipine 5mg Tablets (30s)", "room", 2.40, P, 80),
    ("ATH-1009", "Atorvastatin 20mg Tablets (30s)", "room", 4.30, P, 75),
    ("ATH-1010", "Losartan 50mg Tablets (30s)", "room", 3.90, P, 30),
    ("ATH-1011", "Salbutamol Inhaler 100mcg", "room", 3.20, J, 35),
    ("ATH-1012", "Vitamin D3 Drops 400IU 15ml", "room", 6.00, P, 120),
    ("ATH-1013", "Vitamin C 1000mg Effervescent (20s)", "room", 3.75, L, 95),
    ("ATH-1014", "Oral Rehydration Salts (10 sachets)", "room", 1.50, L, 60),
    ("ATH-1015", "Cetirizine 10mg Tablets (20s)", "room", 1.90, J, 85),
    ("ATH-1016", "Loratadine 10mg Tablets (20s)", "room", 2.20, J, 55),
    ("ATH-1017", "Saline Nasal Spray 30ml", "room", 2.80, L, 50),
    ("ATH-1018", "Chlorhexidine Mouthwash 250ml", "room", 3.10, L, 35),
    ("ATH-1019", "Hydrocortisone 1% Cream 15g", "room", 2.50, J, 40),
    ("ATH-1020", "Zinc Oxide Cream 50g", "room", 2.30, L, 6),
    ("ATH-1021", "Insulin Glargine 100U/mL Pen", "fridge", 14.50, L, 22),
    ("ATH-1022", "Insulin Aspart 100U/mL Pen", "fridge", 13.80, L, 18),
    ("ATH-1023", "Hepatitis B Vaccine 10mcg/0.5mL", "fridge", 9.50, J, 12),
    ("ATH-1024", "Liraglutide 6mg/mL Pen", "fridge", 19.00, P, 10),
    ("ATH-1025", "Folic Acid 5mg Tablets (30s)", "room", 1.10, J, 60),
    ("ATH-1026", "Ferrous Sulfate 200mg Tablets (28s)", "room", 1.40, J, 50),
    ("ATH-1027", "Glucose Test Strips (50s)", "room", 11.00, P, 25),
    ("ATH-1028", "Elastic Bandage 10cm", "room", 1.60, P, 6),
    ("ATH-1029", "Digital Thermometer", "room", 4.50, P, 9),
    ("ATH-1030", "Antiseptic Wipes (100s)", "room", 3.30, L, 45),
]
OLD_CODES = {"ATH-1001": "PAR-500"}

# Planted scenarios (all relative to the run date)
LOW_STOCK_DAYS = {("ATH-1002", "BR-1"): 4, ("ATH-1006", "BR-1"): 6, ("ATH-1013", "BR-1"): 5, ("ATH-1014", "BR-1"): 8,
                  ("ATH-1003", "BR-1"): 5, ("ATH-1015", "BR-1"): 7, ("ATH-1016", "BR-1"): 9,
                  ("ATH-1029", "BR-1"): 5, ("ATH-1010", "BR-1"): 45, ("ATH-1007", "BR-2"): 6}
# Autumn/winter demand shift: peak multiplier for cold-season items, scaled by month weight below.
SEASONAL_PEAK = {"ATH-1017": 1.8, "ATH-1013": 1.5, "ATH-1001": 1.25}
SEASON_WEIGHT = {9: 0.2, 10: 0.6, 11: 1.0, 12: 1.0, 1: 1.0, 2: 0.6, 3: 0.3}
# Planted seasonal spike: Saline Nasal Spray at BR-1 holds 14 days at the recent (winter) rate. The agent's 3-month
# burn rate flags it (14 < lead time 2 + 14 review days); a fixed 6-month-average rule would see ~17 days and wait.
LOW_STOCK_DAYS[("ATH-1017", "BR-1")] = 14
DEMAND_OVERRIDE = {("ATH-1012", "BR-2"): 0.1, ("ATH-1028", "BR-2"): 0.0, ("ATH-1028", "BR-3"): 0.0}
# (sku, site, batch, qty, days until expiry): extra near-expiry batches
NEAR_EXPIRY = [
    ("ATH-1012", "BR-2", "VD-2409", 30, 40),    # slow at BR-2, busy BR-1, supplier takes no returns -> transfer
    ("ATH-1020", "BR-1", "ZO-2411", 40, 60),    # slow everywhere, supplier 6-month window, full credit -> return
    ("ATH-1025", "BR-3", "FA-2410", 200, 75),   # 3-month window but only 50% credit -> transfer beats return
    ("ATH-1028", "BR-1", "EB-2408", 25, 50),    # no other site sells it, supplier takes no returns -> hold for human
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


def generate(today: date) -> dict[str, int]:
    rng = random.Random(42)
    seed_dir, raw_dir = BASE / "data" / "seed", BASE / "data" / "raw"
    seed_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    products = [{"sku": s, "name": n, "storage_zone": z, "unit_price_jod": p, "supplier": sup,
                 "old_codes": OLD_CODES.get(s, "")} for s, n, z, p, sup, _ in PRODUCTS]
    (seed_dir / "products.json").write_text(json.dumps(products, indent=2), encoding="utf-8")
    (seed_dir / "suppliers.json").write_text(json.dumps(SUPPLIERS, indent=2), encoding="utf-8")

    # --- 6 months of sales, 30 SKUs x 3 sites --------------------------------
    months = month_labels(today)
    sales_rows, recent_daily = [], {}
    for sku, name, zone, price, sup, base in PRODUCTS:
        slope = rng.uniform(-0.04, 0.06)
        for site in SITES:
            factor = DEMAND_OVERRIDE.get((sku, site), SITE_FACTOR[site])
            qtys = []
            for i, mlabel in enumerate(months):
                season = 1 + (SEASONAL_PEAK.get(sku, 1.0) - 1) * SEASON_WEIGHT.get(int(mlabel[5:7]), 0.0)
                q = max(0, round(base * factor * season * (1 + slope * (i - 5)) * rng.uniform(0.85, 1.15)))
                qtys.append(q)
                if factor > 0:
                    sales_rows.append([mlabel, site, sku, q, price])
            recent_daily[(sku, site)] = sum(qtys[-3:]) / 3 / 30.0
    with (seed_dir / "sales_history.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["period_label", "location", "sku", "quantity_sold", "unit_price_jod"])
        w.writerows(sales_rows)

    # --- inventory batches -----------------------------------------------------
    inv: dict[str, list[dict]] = {s: [] for s in SITES}
    for idx, (sku, name, zone, price, sup, base) in enumerate(PRODUCTS):
        for site in SITES:
            daily = recent_daily[(sku, site)]
            days = LOW_STOCK_DAYS.get((sku, site), rng.uniform(35, 120))
            total = max(1 if (sku, site) in LOW_STOCK_DAYS else 0, round(daily * days))
            if total == 0:
                continue
            n_batches = 1 if total < 20 else 2
            split = [total] if n_batches == 1 else [total // 2, total - total // 2]
            for b, q in enumerate(split):
                inv[site].append({"sku": sku, "name": name, "batch": f"{sku[-4:]}-{site[-1]}{b + 1}{rng.randint(10, 99)}",
                                  "expiry": today + timedelta(days=rng.randint(200, 700)), "qty": q, "price": price})
    for sku, site, batch, qty, d in NEAR_EXPIRY:
        name, price = next((n, p) for s, n, _, p, _, _ in PRODUCTS if s == sku)
        inv[site].append({"sku": sku, "name": name, "batch": batch, "expiry": today + timedelta(days=d), "qty": qty, "price": price})

    # --- BR-1: messy CSV ---------------------------------------------------------
    def fmt_date(d: date, i: int) -> str:
        style = i % 4
        if style == 0:
            return iso(d)
        if style == 1:  # dd/mm/yyyy, only when unambiguous (day > 12)
            return d.strftime("%d/%m/%Y") if d.day > 12 else iso(d)
        if style == 2:
            return d.strftime("%b %d, %Y")
        return d.strftime("%d %b %Y")

    def fmt_qty(q: int, i: int) -> str:
        return [str(q), f"{q} boxes", f"{q} pcs", f"{q}"][i % 4]

    rows1 = [["Item Code", "Description", "Batch No", "Exp. Date", "Qty On Hand", "Unit Cost", "Shelf"]]
    for i, r in enumerate(inv["BR-1"]):
        rows1.append([r["sku"], r["name"], r["batch"], fmt_date(r["expiry"], i), fmt_qty(r["qty"], i), f"{r['price']:.2f}",
                      f"A{rng.randint(1, 9)}"])
    far = today + timedelta(days=420)
    planted1 = [
        ["ATH-1017", "Saline Nasal Spray 30ml", "SN-1-77", iso(far), "", "2.80", "B2"],                         # blank qty
        ["ATH-1018", "Chlorhexidine Mouthwash 250ml", "CH-1-31", "", "14", "3.10", "B3"],                       # missing expiry
        ["ATH-1030", "Antiseptic Wipes (100s)", "AW-1-50", iso(far), "18", "3.30", "C1"],                       # duplicate ...
        ["ATH-1030", "Antiseptic Wipes (100s)", "AW-1-50", iso(far), "81", "3.30", "C1"],                       # ... different qty
        ["PAR-500", "Paracetamol 500mg Tablets (24s)", "PA-1-09", iso(far), "60 boxes", "1.20", "A1"],          # changed code
        ["ATH-9999", "Herbal Throat Lozenges", "HL-1-02", iso(far), "25", "1.90", "D4"],                        # unknown SKU
        ["ATH-1019", "Hydrocortisone 1% Cream 15g", "HC-1-12", f"03/04/{far.year}", "10", "2.50", "B1"],        # ambiguous date
    ]
    rows1[3:3] = planted1[:2]
    rows1[9:9] = planted1[2:4]
    rows1[15:15] = planted1[4:]
    with (raw_dir / "branch1_raw_export.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows1)

    # --- BR-2: messy JSON --------------------------------------------------------
    items2 = []
    for i, r in enumerate(inv["BR-2"]):
        exp = r["expiry"]
        items2.append({"code": r["sku"], "product": r["name"], "lot": r["batch"],
                       "expires": [iso(exp), exp.strftime("%Y/%m/%d"), exp.strftime("%d-%m-%Y") if exp.day > 12 else iso(exp)][i % 3],
                       "quantity": str(r["qty"]) if i % 2 else r["qty"], "price_jod": f"{r['price']:.2f}"})
    planted2 = [
        {"code": "ATH-1026", "product": "Ferrous Sulfate 200mg Tablets (28s)", "lot": "FS-2-40", "expires": iso(far), "quantity": "-12", "price_jod": "1.40"},
        {"code": "ATH-1027", "product": "Glucose Test Strips (50s)", "lot": "GT-2-11", "expires": f"31/02/{far.year}", "quantity": 8, "price_jod": "11.00"},
        {"code": "ATH-1016", "product": "Loratadine 10mg Tablets (20s)", "lot": "LO-2-05", "expires": iso(far), "quantity": "12 cartons", "price_jod": "2.20"},
        {"code": "ATH-1005", "product": "Azithromycin 250mg Capsules (6s)", "lot": "AZ-2-01", "expires": iso(today - timedelta(days=20)), "quantity": 9, "price_jod": "4.90"},
    ]
    dup = dict(items2[4])
    items2[2:2] = planted2[:2]
    items2[8:8] = [dup] + planted2[2:]
    (raw_dir / "branch2_raw_export.json").write_text(
        json.dumps({"export": "POS v2 stock snapshot", "branch": "Branch 2", "exported_on": iso(today), "items": items2}, indent=2),
        encoding="utf-8")

    # --- BR-3: clean CSV -------------------------------------------------------
    with (raw_dir / "branch3_inventory.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sku", "name", "batch", "location", "expiry_date", "quantity", "unit_price_jod"])
        for r in inv["BR-3"]:
            w.writerow([r["sku"], r["name"], r["batch"], "BR-3", iso(r["expiry"]), r["qty"], f"{r['price']:.2f}"])

    return {"products": len(products), "suppliers": len(SUPPLIERS), "sales_rows": len(sales_rows),
            "br1_rows": len(rows1) - 1, "br2_rows": len(items2), "br3_rows": len(inv["BR-3"])}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="anchor date YYYY-MM-DD (default: today)")
    args = ap.parse_args()
    anchor = date.fromisoformat(args.date) if args.date else date.today()
    print(json.dumps(generate(anchor), indent=2))
    sys.exit(0)
