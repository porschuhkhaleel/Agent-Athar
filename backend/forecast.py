"""Demand forecasting and supplier bundling (plain Python + SQL).

Per SKU and site, from monthly `sales_history`:
  burn rate     = average units/month over the last 3 months (recent demand)
  trend         = (3-month average - 6-month average) / 6-month average
  days of stock = (active on-hand units + units on approved orders) / (burn rate / 30)
Reorder when days of stock < supplier lead time + review period. Order enough to
cover lead time + COVER_DAYS. Lines are bundled per supplier; a bundle below the
supplier minimum is topped up with that supplier's next-lowest-cover items, or
deferred (and reported) when nothing is urgent.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import sqlite3
from typing import Any

REVIEW_DAYS = 14        # we look again in two weeks, so anything that runs out before then needs ordering now
COVER_DAYS = 30         # an order covers 30 days of demand after it arrives
TOPUP_MAX_DAYS = 60     # items with < 60 days of stock may be pulled forward to reach a supplier minimum
DEFAULT_MIN_ORDER = 50.0
ON_ORDER_DAYS = 30      # approved orders count as incoming stock for 30 days


def _months(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT period_label FROM sales_history ORDER BY period_label DESC LIMIT 6").fetchall()
    return sorted(r[0] for r in rows)


def demand_table(conn: sqlite3.Connection, site: str | None = None) -> list[dict[str, Any]]:
    """One row per (sku, site) with burn rate, trend and days of stock."""
    months = _months(conn)
    if not months:
        return []
    last3 = months[-3:]
    sales: dict[tuple[str, str], dict[str, int]] = {}
    marks = ",".join("?" for _ in months)
    for sku, loc, period, qty in conn.execute(
        f"SELECT sku, location, period_label, SUM(quantity_sold) FROM sales_history WHERE period_label IN ({marks}) "
        "GROUP BY sku, location, period_label", months,
    ):
        sales.setdefault((sku, loc), {})[period] = int(qty)

    on_hand = {
        (r[0], r[1]): int(r[2])
        for r in conn.execute(
            "SELECT sku, location, SUM(quantity) FROM inventory WHERE status = 'ACTIVE' AND expiry_date >= date('now') "
            "GROUP BY sku, location"
        )
    }
    products = {r["sku"]: dict(r) for r in conn.execute("SELECT * FROM products")}
    suppliers = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM suppliers")}
    on_order = open_orders(conn)

    out = []
    for (sku, loc), per in sorted(sales.items()):
        if site and loc != site:
            continue
        avg6 = sum(per.get(m, 0) for m in months) / len(months)
        avg3 = sum(per.get(m, 0) for m in last3) / len(last3)
        prod = products.get(sku)
        if prod is None:
            continue  # sales for an SKU we do not know: never guess a price or supplier
        sup = suppliers.get(prod["supplier"], {})
        daily = avg3 / 30.0
        stock = on_hand.get((sku, loc), 0)
        incoming = on_order.get((sku, loc), 0)
        days = round((stock + incoming) / daily, 1) if daily > 0 else None
        out.append({
            "sku": sku, "name": prod["name"], "site": loc, "supplier": prod["supplier"],
            "unit_price_jod": float(prod["unit_price_jod"]),
            "lead_time_days": int(sup.get("lead_time_days") or 3),
            "burn_rate_month": round(avg3, 1), "avg_6m": round(avg6, 1),
            "trend_pct": round((avg3 - avg6) / avg6 * 100, 1) if avg6 > 0 else 0.0,
            "daily_demand": round(daily, 2), "on_hand": stock, "on_order": incoming, "days_of_stock": days,
        })
    return out


def open_orders(conn: sqlite3.Connection) -> dict[tuple[str, str], int]:
    """Units on approved purchase orders from the last ON_ORDER_DAYS days (no goods-receipt step exists yet)."""
    out: dict[tuple[str, str], int] = {}
    for (payload,) in conn.execute(
        "SELECT payload_json FROM approval_queue WHERE action_type = 'PURCHASE_ORDER' AND status = 'APPROVED' "
        "AND decided_at >= ?", ((datetime.now(timezone.utc) - timedelta(days=ON_ORDER_DAYS)).isoformat(),)):
        try:
            for it in json.loads(payload).get("items", []):
                k = (it["sku"], it["location"])
                out[k] = out.get(k, 0) + int(it["proposed_qty"])
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _order_qty(row: dict[str, Any]) -> int:
    need = row["daily_demand"] * (row["lead_time_days"] + COVER_DAYS) - row["on_hand"] - row.get("on_order", 0)
    return max(0, math.ceil(need))


def reorder_lines(table: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lines = []
    for r in table:
        if r["days_of_stock"] is None:
            continue
        if r["days_of_stock"] < r["lead_time_days"] + REVIEW_DAYS:
            q = _order_qty(r)
            if q > 0:
                lines.append(_line(r, q, "reorder"))
    return lines


def _line(r: dict[str, Any], qty: int, reason: str) -> dict[str, Any]:
    return {
        "sku": r["sku"], "name": r["name"], "supplier": r["supplier"], "location": r["site"],
        "proposed_qty": qty, "unit_price_jod": r["unit_price_jod"], "line_jod": round(qty * r["unit_price_jod"], 2),
        "on_hand": r["on_hand"], "days_of_stock": r["days_of_stock"], "burn_rate_month": r["burn_rate_month"],
        "trend_pct": r["trend_pct"], "avg_6m": r["avg_6m"], "urgent": r["days_of_stock"] is not None and r["days_of_stock"] < r["lead_time_days"],
        "reason": reason,
    }


def bundle_by_supplier(conn: sqlite3.Connection, table: list[dict[str, Any]],
                       exclude: set[tuple[str, str]] | None = None) -> dict[str, Any]:
    """Group reorder lines per supplier and make each bundle reach the supplier minimum.

    `exclude` holds (sku, site) pairs already in a pending purchase order: they are not ordered twice.
    """
    exclude = exclude or set()
    suppliers = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM suppliers")}
    table = [r for r in table if (r["sku"], r["site"]) not in exclude]
    lines = reorder_lines(table)
    bundles, deferred = [], []
    for supplier in sorted({l["supplier"] for l in lines}):
        group = [l for l in lines if l["supplier"] == supplier]
        minimum = float(suppliers.get(supplier, {}).get("min_order_jod") or DEFAULT_MIN_ORDER)
        total = sum(l["line_jod"] for l in group)
        topped = []
        if total < minimum:
            taken = {(l["sku"], l["location"]) for l in group}
            sites = {l["location"] for l in group}
            candidates = sorted(  # same delivery site first, then the lowest cover
                (r for r in table if r["supplier"] == supplier and (r["sku"], r["site"]) not in taken
                 and r["days_of_stock"] is not None and r["days_of_stock"] < TOPUP_MAX_DAYS),
                key=lambda r: (r["site"] not in sites, r["days_of_stock"]),
            )
            for r in candidates:
                if total >= minimum:
                    break
                cover = _order_qty(r) or math.ceil(r["daily_demand"] * COVER_DAYS)
                q = min(cover, math.ceil((minimum - total) / r["unit_price_jod"]))  # only what closes the gap
                if q <= 0:
                    continue
                ln = _line(r, q, "top-up to reach supplier minimum")
                group.append(ln)
                topped.append(ln["sku"])
                total += ln["line_jod"]
        total = round(total, 2)
        meets = total >= minimum
        urgent = any(l["urgent"] for l in group)
        entry = {"supplier": supplier, "min_order_jod": minimum, "bundle_total_jod": total, "meets_minimum": meets,
                 "urgent": urgent, "items": group, "topped_up_skus": topped}
        if meets or urgent:
            bundles.append(entry)
        else:
            deferred.append(entry)
    return {"bundles": bundles, "deferred": deferred, "lines_considered": len(lines)}
