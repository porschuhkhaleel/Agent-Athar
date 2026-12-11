"""Near-expiry triage: transfer vs supplier return, chosen by JOD preserved.

For each active batch expiring within the horizon:
  sellable here = daily demand at its site x days left, minus same-SKU stock there that expires first (FEFO)
  excess        = units that will not sell here before expiry
Options for the excess (each valued in JOD preserved):
  TRANSFER to the site with the most spare demand before expiry:  units x price - transfer cost
  RETURN to the supplier, only if the supplier return window allows it: units x price x credit %
The option (or transfer + return of the remainder) that preserves the most JOD wins.
No option -> HOLD: listed for a human, never invented.

Return window rule (one place, easy to change): a supplier with a window of N months
accepts returns of a batch once it is within N months of expiry, and at least
MIN_RETURN_DAYS before expiry. N = 0 means the supplier accepts no returns.
"""
from __future__ import annotations

from datetime import date
import math
import sqlite3
from typing import Any

from backend.forecast import demand_table

TRANSFER_COST_JOD = 2.0   # courier cost per transfer line between branches
MIN_TRANSFER_DAYS = 14    # need two weeks left for a transfer to be worth it
MIN_RETURN_DAYS = 14      # supplier needs the goods back before expiry
TRANSIT_DAYS = 2


def return_allowed(window_months: int | None, days_left: int) -> bool:
    if not window_months:
        return False
    return MIN_RETURN_DAYS <= days_left <= window_months * 30


def triage(conn: sqlite3.Connection, horizon_days: int = 180, site: str | None = None) -> dict[str, Any]:
    today = date.today()
    demand = {(r["sku"], r["site"]): r for r in demand_table(conn)}
    suppliers = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM suppliers")}
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM inventory WHERE status = 'ACTIVE' AND quantity > 0 ORDER BY expiry_date, id"
    )]
    stock_by_sku: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        stock_by_sku.setdefault(r["sku"], []).append(r)

    decisions, sells_through, holds = [], [], []
    for b in rows:
        if site and b["location"] != site:
            continue
        try:
            exp = date.fromisoformat(b["expiry_date"][:10])
        except ValueError:
            continue
        days_left = (exp - today).days
        if days_left <= 0 or days_left > horizon_days:
            continue
        price = float(b["unit_price_jod"])
        here = demand.get((b["sku"], b["location"]))
        daily_here = here["daily_demand"] if here else 0.0
        earlier_here = sum(o["quantity"] for o in stock_by_sku[b["sku"]]
                           if o["location"] == b["location"] and o["expiry_date"] < b["expiry_date"])
        sellable = max(0, math.floor(daily_here * days_left) - earlier_here)
        excess = b["quantity"] - min(b["quantity"], sellable)
        base = {"sku": b["sku"], "name": b["name"], "batch": b["batch"], "location": b["location"],
                "expiry_date": b["expiry_date"][:10], "days_left": days_left, "on_hand": b["quantity"],
                "unit_price_jod": price, "supplier": b["supplier"], "sellable_here": min(b["quantity"], sellable),
                "excess": excess}
        if excess == 0:
            sells_through.append(base)
            continue

        # Best transfer site: most spare demand before this batch expires.
        best_site, best_units = None, 0
        if days_left >= MIN_TRANSFER_DAYS:
            for (sku, other), d in demand.items():
                if sku != b["sku"] or other == b["location"]:
                    continue
                earlier_there = sum(o["quantity"] for o in stock_by_sku[b["sku"]]
                                    if o["location"] == other and o["expiry_date"] <= b["expiry_date"])
                spare = math.floor(d["daily_demand"] * (days_left - TRANSIT_DAYS)) - earlier_there
                units = min(excess, max(0, spare))
                if units > best_units:
                    best_site, best_units = other, units

        sup = suppliers.get(b["supplier"], {})
        window = sup.get("return_window_months")
        credit = float(sup.get("return_credit_pct") or 0) / 100.0
        can_return = return_allowed(window, days_left)
        options = []
        if best_units > 0:
            rest = excess - best_units
            jod = best_units * price - TRANSFER_COST_JOD + (rest * price * credit if can_return and rest > 0 else 0)
            lines = [{"action": "TRANSFER", "to_location": best_site, "quantity": best_units}]
            if can_return and rest > 0:
                lines.append({"action": "RETURN", "quantity": rest})
            options.append((round(jod, 2), lines))
        if can_return:
            options.append((round(excess * price * credit, 2), [{"action": "RETURN", "quantity": excess}]))
        base["return_window_months"] = window
        base["return_credit_pct"] = sup.get("return_credit_pct")
        base["return_allowed_now"] = can_return
        if not options or max(o[0] for o in options) <= 0:
            reason = ("no other site can sell it before expiry" if best_units == 0 else "transfer not worth the cost") + (
                "; supplier return window " + (f"is {window} months and does not cover {days_left} days left"
                                               if window else "is none (supplier accepts no returns)"))
            holds.append({**base, "action": "HOLD", "reason": reason, "jod_at_risk": round(excess * price, 2)})
            continue
        jod, lines = max(options, key=lambda o: (o[0], o[1][0]["action"] == "TRANSFER"))
        alternatives = [{"plan": "+".join(l["action"] for l in ls), "jod_preserved": j} for j, ls in options]
        for ln in lines:
            decisions.append({**base, **ln, "jod_preserved_plan": jod, "alternatives": alternatives})
    return {"horizon_days": horizon_days, "decisions": decisions, "holds": holds, "sells_through": sells_through}
