"""The agent's tools. Every tool really executes (SQL, file parsing, HTTP, serial).

Tools never perform an irreversible action: they only put proposals in the approval
queue. The one exception allowed by the rules is the non-destructive cooling alarm
(buzzer command / remote warning). Reasoning texts are templates filled with real numbers.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
from typing import Any, Callable

from backend import config, ingest
from backend.db import get_state
from backend.forecast import bundle_by_supplier, demand_table
from backend.notifier import send_discord_alert, send_email_alert
from backend.telemetry import evaluate_zone, limit_text, send_serial_command
from backend.triage import triage

SITES = ["WH-MAIN", "BR-1", "BR-2"]  # central warehouse + two branches (Phase 1 proposal)
ZONES = ["fridge", "room"]
ESCALATE_AFTER_MIN = 5


def pending_items(conn: sqlite3.Connection, action_type: str, list_key: str, fields: tuple[str, ...]) -> dict[tuple, int]:
    """Map item identity -> pending proposal id, so the same line is never proposed twice."""
    out: dict[tuple, int] = {}
    for row in conn.execute("SELECT id, payload_json FROM approval_queue WHERE action_type = ? AND status = 'PENDING_APPROVAL'",
                            (action_type,)):
        try:
            for it in json.loads(row["payload_json"]).get(list_key, []):
                out[tuple(it.get(f) for f in fields)] = row["id"]
        except (ValueError, AttributeError):
            continue
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def enqueue(conn: sqlite3.Connection, action_type: str, payload: dict[str, Any], reasoning: str, key: str) -> dict[str, Any]:
    """Add a proposal unless an identical one (same dedupe key) is already pending."""
    payload = {**payload, "dedupe_key": key}
    for row in conn.execute("SELECT id, payload_json FROM approval_queue WHERE action_type = ? AND status = 'PENDING_APPROVAL'",
                            (action_type,)):
        try:
            if json.loads(row["payload_json"]).get("dedupe_key") == key:
                return {"id": row["id"], "action_type": action_type, "created": False}
        except (ValueError, AttributeError):
            continue
    cur = conn.execute(
        "INSERT INTO approval_queue (action_type, payload_json, reasoning, status, created_at) VALUES (?, ?, ?, 'PENDING_APPROVAL', ?)",
        (action_type, json.dumps(payload, default=str), reasoning, _now()))
    return {"id": cur.lastrowid, "action_type": action_type, "created": True}


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def audit_inventory_files(conn: sqlite3.Connection) -> dict[str, Any]:
    files = ingest.pending_files(conn, [config.RAW_DIR, config.INBOX_DIR])
    results = [ingest.ingest_path(conn, p) for p in files]
    open_flags = conn.execute("SELECT COUNT(*) FROM flagged_rows WHERE status = 'OPEN'").fetchone()[0]
    audited = conn.execute("SELECT COUNT(*) FROM ingested_files").fetchone()[0]
    inv = conn.execute("SELECT COUNT(*) FROM inventory WHERE status = 'ACTIVE'").fetchone()[0]
    return {
        "new_files_audited": [{k: r.get(k) for k in ("file", "status", "location", "rows_total", "rows_clean", "rows_flagged",
                                                     "ignored_columns")} for r in results],
        "files_audited_total": audited, "active_inventory_rows": inv, "open_flagged_rows": open_flags,
        "note": "Flagged rows were NOT imported; they wait for a human in the Data Audit panel." if open_flags else "",
    }


def forecast_demand(conn: sqlite3.Connection, site: str | None = None) -> dict[str, Any]:
    table = demand_table(conn, site)
    low = sorted((r for r in table if r["days_of_stock"] is not None), key=lambda r: r["days_of_stock"])[:10]
    rising = sorted(table, key=lambda r: -r["trend_pct"])[:3]
    return {
        "site": site or "ALL", "sku_site_pairs": len(table),
        "lowest_days_of_stock": [{k: r[k] for k in ("sku", "name", "site", "on_hand", "burn_rate_month", "trend_pct", "days_of_stock")} for r in low],
        "fastest_rising": [{k: r[k] for k in ("sku", "site", "trend_pct")} for r in rising],
        "method": "burn rate = 3-month average; trend = 3-month vs 6-month average; days of stock = on hand / daily burn",
    }


def _rising_note(line: dict[str, Any]) -> str:
    """Explain a seasonal rise: the same stock looks safer at the 6-month average than at recent demand."""
    avg6, rate = line.get("avg_6m") or 0, line.get("burn_rate_month") or 0
    if line.get("trend_pct", 0) < 15 or avg6 <= 0 or rate <= 0:
        return ""
    at_avg6 = line["days_of_stock"] * rate / avg6
    return (f" [demand rising: at the 6-month average of {avg6}/month this stock would look like {at_avg6:.1f} days, "
            f"so a fixed reorder level would have waited]")


def build_purchase_orders(conn: sqlite3.Connection, site: str | None = None) -> dict[str, Any]:
    table = demand_table(conn, site)
    pending = pending_items(conn, "PURCHASE_ORDER", "items", ("sku", "location"))
    res = bundle_by_supplier(conn, table, exclude=set(pending))
    proposals = []
    for b in res["bundles"]:
        lines = "; ".join(f"{l['sku']} @ {l['location']}: {l['on_hand']} on hand = {l['days_of_stock']} days at "
                          f"{l['burn_rate_month']}/month ({l['trend_pct']:+.1f}% trend) -> order {l['proposed_qty']}"
                          + _rising_note(l)
                          for l in b["items"] if l["reason"] == "reorder")
        topup = (f" Bundle was {b['min_order_jod'] - sum(l['line_jod'] for l in b['items'] if l['sku'] in b['topped_up_skus']):.2f} "
                 f"short of the minimum, so {', '.join(b['topped_up_skus'])} was pulled forward.") if b["topped_up_skus"] else ""
        reasoning = (f"{len(b['items'])} line(s) from {b['supplier']} run out before the next delivery plus a 14-day review "
                     f"(lead time included). {lines}.{topup} Bundle total {b['bundle_total_jod']:.2f} JOD vs supplier minimum "
                     f"{b['min_order_jod']:.2f} JOD: {'met' if b['meets_minimum'] else 'NOT met (urgent items)'}.")
        sup = conn.execute("SELECT return_window_months, lead_time_days, return_credit_pct FROM suppliers WHERE name = ?",
                           (b["supplier"],)).fetchone()
        payload = {"supplier": b["supplier"], "min_order_jod": b["min_order_jod"], "bundle_total_jod": b["bundle_total_jod"],
                   "meets_minimum": b["meets_minimum"], "items": b["items"], "topped_up_skus": b["topped_up_skus"],
                   "return_window_months": sup["return_window_months"] if sup else None,
                   "return_credit_pct": sup["return_credit_pct"] if sup else None,
                   "lead_time_days": sup["lead_time_days"] if sup else None}
        key = "PO|" + b["supplier"] + "|" + ",".join(sorted(f"{l['sku']}@{l['location']}" for l in b["items"]))
        proposals.append(enqueue(conn, "PURCHASE_ORDER", payload, reasoning, key))
    return {
        "proposals": proposals,
        "bundles": [{k: b[k] for k in ("supplier", "bundle_total_jod", "min_order_jod", "meets_minimum", "topped_up_skus")} | {"lines": len(b["items"])} for b in res["bundles"]],
        "deferred_below_minimum": [{k: d[k] for k in ("supplier", "bundle_total_jod", "min_order_jod")} for d in res["deferred"]],
        "lines_considered": res["lines_considered"],
        "already_pending": sorted({f"{k[0]}@{k[1]} (proposal #{v})" for k, v in pending.items()
                                   if not site or k[1] == site}),
    }


def triage_expiry(conn: sqlite3.Connection, days: int = 180, site: str | None = None) -> dict[str, Any]:
    res = triage(conn, days, site)
    pending = pending_items(conn, "EXPIRY_TRIAGE", "near_expiry_batches", ("sku", "batch", "location"))
    skipped = [d for d in res["decisions"] if (d["sku"], d["batch"], d["location"]) in pending]
    res["decisions"] = [d for d in res["decisions"] if (d["sku"], d["batch"], d["location"]) not in pending]
    by_site: dict[str, list[dict[str, Any]]] = {}
    for d in res["decisions"]:
        by_site.setdefault(d["location"], []).append(d)
    proposals = []
    for src, lines in sorted(by_site.items()):
        parts = []
        for d in lines:
            alt = ", ".join(f"{a['plan']} {a['jod_preserved']:.2f} JOD" for a in d["alternatives"])
            what = f"transfer {d['quantity']} to {d['to_location']}" if d["action"] == "TRANSFER" else f"return {d['quantity']} to {d['supplier']}"
            window = f"{d['return_window_months']}-month window" if d["return_window_months"] else "no returns"
            parts.append(f"{d['name']} batch {d['batch']} expires in {d['days_left']} days; {d['sellable_here']} of {d['on_hand']} "
                         f"will sell at {src}; {what} (supplier: {window}; options: {alt})")
        reasoning = f"Near-expiry stock at {src} that will not sell there in time. " + " | ".join(parts) + \
                    f". Chosen by JOD preserved: {sum({(d['batch']): d['jod_preserved_plan'] for d in lines}.values()):.2f} JOD."
        payload = {"source_site": src, "horizon_days": days, "near_expiry_batches": [
            {k: d.get(k) for k in ("sku", "name", "batch", "location", "expiry_date", "days_left", "unit_price_jod", "supplier",
                                   "action", "to_location", "quantity", "return_window_months", "jod_preserved_plan")} for d in lines]}
        key = "EXP|" + src + "|" + ",".join(sorted(f"{d['sku']}/{d['batch']}/{d['action']}" for d in lines))
        proposals.append(enqueue(conn, "EXPIRY_TRIAGE", payload, reasoning, key))
    return {
        "horizon_days": days, "proposals": proposals,
        "decisions": [{k: d[k] for k in ("sku", "batch", "location", "days_left", "action", "quantity", "jod_preserved_plan")} | {"to": d.get("to_location")} for d in res["decisions"]],
        "needs_human (hold)": [{k: h[k] for k in ("sku", "batch", "location", "days_left", "reason", "jod_at_risk")} for h in res["holds"]],
        "will_sell_through": len(res["sells_through"]),
        "already_pending": sorted({f"{d['sku']}/{d['batch']}@{d['location']} (proposal #{pending[(d['sku'], d['batch'], d['location'])]})" for d in skipped}),
    }


def cold_chain_status(conn: sqlite3.Connection) -> dict[str, Any]:
    """Read-only view for the dashboard: evaluates both zones, raises nothing."""
    zones = {z: evaluate_zone(_readings(conn, z), z) for z in ZONES}
    alarms = [dict(r) | {"details": json.loads(r["details_json"])} for r in conn.execute(
        "SELECT * FROM alarms WHERE status = 'ACTIVE' ORDER BY id DESC")]
    for a in alarms:
        a.pop("details_json", None)
    return {"zones": zones, "active_alarms": alarms, "store_status": get_state(conn, "store_status", "open"),
            "sensor_mode": config.sensor_mode()}


def _readings(conn: sqlite3.Connection, zone: str, limit: int = 30) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM sensor_readings WHERE zone = ? ORDER BY id DESC LIMIT ?", (zone, limit)).fetchall()
    return [dict(r) for r in reversed(rows)]


def _raise_alarm(conn: sqlite3.Connection, ev: dict[str, Any], store_status: str, at_risk: float, location: str,
                 batches: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    active = conn.execute("SELECT * FROM alarms WHERE zone = ? AND status = 'ACTIVE' ORDER BY id DESC LIMIT 1", (ev["zone"],)).fetchone()
    mode = config.sensor_mode()
    batches = batches or []
    listed = "; ".join(f"{b['name']} batch {b['batch']} x{b['quantity']}" for b in batches[:8])
    more = f" (+{len(batches) - 8} more)" if len(batches) > 8 else ""
    curve = " -> ".join(f"{t:.1f}" for t in ev.get("trajectory_c") or [])
    text = (f"[AGENT ATHAR COLD-CHAIN ALERT] {ev['zone']} at {location}: {ev['latest_temp_c']:.1f} C "
            f"(safe {ev['limit']}), out of range for {ev['duration_min']:.0f} min. Temperature curve: {curve} C. "
            f"Store {store_status}. Affected batches: {listed or 'none recorded in this zone'}{more}. "
            f"Stock at risk {at_risk:.2f} JOD. Quarantine proposal waiting for pharmacist approval.")

    def remote() -> dict[str, Any]:
        return {"discord": send_discord_alert(text), "email": send_email_alert("Agent Athar cold-chain alert", text)}

    def buzzer() -> dict[str, Any]:
        if mode == "serial":
            return send_serial_command((os.getenv("SERIAL_PORT") or "COM3").strip(), int(os.getenv("SERIAL_BAUDRATE", "9600")), "BUZZ_ON")
        return {"ok": False, "status": "SIMULATOR_NO_HARDWARE", "note": "Simulator mode: no buzzer attached; alarm shown on the dashboard."}

    if active:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(active["created_at"])).total_seconds() / 60
        if active["tier"] == "TIER_1_LOCAL_BUZZER" and (store_status == "closed" or age >= ESCALATE_AFTER_MIN):
            sent = remote()
            conn.execute("UPDATE alarms SET tier = 'TIER_2_REMOTE' WHERE id = ?", (active["id"],))
            return {"alarm_id": active["id"], "tier": "TIER_2_REMOTE", "action": "ESCALATED (not acknowledged)", "remote": sent}
        return {"alarm_id": active["id"], "tier": active["tier"], "action": "already active, waiting for acknowledgement"}
    if store_status == "open":
        tier, out = "TIER_1_LOCAL_BUZZER", {"buzzer": buzzer()}
    else:
        tier, out = "TIER_2_REMOTE", {"remote": remote()}
    cur = conn.execute("INSERT INTO alarms (zone, location, tier, status, details_json, created_at) VALUES (?, ?, ?, 'ACTIVE', ?, ?)",
                       (ev["zone"], location, tier, json.dumps({**ev, "jod_at_risk": at_risk, **out}, default=str), _now()))
    return {"alarm_id": cur.lastrowid, "tier": tier, "action": "RAISED", **out}


def check_cold_chain(conn: sqlite3.Connection, zone: str | None = None, location: str = "BR-1") -> dict[str, Any]:
    store_status = get_state(conn, "store_status", "open")
    zones = [zone] if zone else ZONES
    out: dict[str, Any] = {"store_status": store_status, "sensor_mode": config.sensor_mode(), "zones": [], "proposals": []}
    for z in zones:
        ev = evaluate_zone(_readings(conn, z), z)
        entry = {k: ev.get(k) for k in ("zone", "status", "reason", "latest_temp_c", "limit", "duration_min", "trajectory_c", "source_mode")}
        if ev["breach"]:
            batches = [dict(r) for r in conn.execute(
                "SELECT sku, name, batch, location, quantity, expiry_date, unit_price_jod FROM inventory "
                "WHERE storage_zone = ? AND location = ? AND status = 'ACTIVE' AND quantity > 0", (z, location))]
            at_risk = round(sum(b["quantity"] * b["unit_price_jod"] for b in batches), 2)
            entry["alarm"] = _raise_alarm(conn, ev, store_status, at_risk, location, batches)
            entry["jod_at_risk"] = at_risk
            if batches:
                reasoning = (f"{z.capitalize()} at {location} has been out of range ({ev['limit']}) for {ev['breach_readings']} readings over "
                             f"{ev['duration_min']:.0f} min: {' -> '.join(f'{t:.1f}' for t in ev['trajectory_c'])} C. This is sustained, "
                             f"not a door blip. {len(batches)} batch(es) worth {at_risk:.2f} JOD stored there should be held until a "
                             f"quality check. Alarm {entry['alarm']['tier']} ({entry['alarm']['action']}).")
                payload = {"zone": z, "location": location, "store_status": store_status, "trajectory_c": ev["trajectory_c"],
                           "limit": ev["limit"], "breach_samples": ev["breach_readings"], "duration_min": ev["duration_min"],
                           "detected_at": ev["started_at"], "affected_batches": batches, "jod_at_risk": at_risk}
                out["proposals"].append(enqueue(conn, "COLD_CHAIN_QUARANTINE", payload, reasoning, f"QT|{z}|{location}|{ev['started_at']}"))
            else:
                entry["note"] = "No active stock recorded in this zone: alarm raised, nothing to quarantine."
        out["zones"].append(entry)
    return out


# ---------------------------------------------------------------------------
# Registry (names, descriptions and JSON schemas the LLM sees)
# ---------------------------------------------------------------------------

_SITE = {"type": "string", "enum": SITES, "description": "Site code (WH-MAIN warehouse, BR-1, BR-2). Omit for all sites."}
TOOLS: dict[str, dict[str, Any]] = {
    "audit_inventory_files": {
        "fn": audit_inventory_files,
        "description": "Audit new inventory export files (CSV/JSON) in data/raw: import clean rows, flag bad rows for a human. "
                       "Run this first whenever stock, expiry or storage questions depend on current inventory.",
        "parameters": {"type": "object", "properties": {}},
    },
    "forecast_demand": {
        "fn": forecast_demand,
        "description": "Forecast demand per SKU and branch from 6 months of sales: burn rate, trend, days of stock left. Read-only.",
        "parameters": {"type": "object", "properties": {"site": _SITE}},
    },
    "build_purchase_orders": {
        "fn": build_purchase_orders,
        "description": "Find items that will run out, bundle them per supplier up to the supplier minimum order (>= 50 JOD) and "
                       "queue purchase-order proposals for pharmacist approval. Use for stockout / reorder goals.",
        "parameters": {"type": "object", "properties": {"site": _SITE}},
    },
    "triage_expiry": {
        "fn": triage_expiry,
        "description": "Find batches expiring within N days that will not sell in time and propose transfer to another branch or "
                       "return to the supplier (respecting the supplier return window), whichever preserves more JOD. Queues "
                       "proposals for pharmacist approval. Use for expiry / waste goals.",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "integer", "minimum": 7, "maximum": 365, "description": "Horizon in days (default 180 = 6 months, as monthly audits scan 6 months ahead)."},
            "site": _SITE}},
    },
    "check_cold_chain": {
        "fn": check_cold_chain,
        "description": "Check fridge (2-8 C) and room (max 25 C) temperature readings. Ignores brief door-open blips; on a "
                       "sustained breach raises the alarm (buzzer if store open, remote if closed) and queues a quarantine proposal.",
        "parameters": {"type": "object", "properties": {"zone": {"type": "string", "enum": ZONES, "description": "Omit for both zones."}}},
    },
}


def openai_tool_schemas() -> list[dict[str, Any]]:
    schemas = [{"type": "function", "function": {"name": n, "description": t["description"], "parameters": t["parameters"]}}
               for n, t in TOOLS.items()]
    schemas.append({"type": "function", "function": {
        "name": "finish", "description": "Call when the goal is handled. Give a 1-3 sentence summary using only numbers from tool results.",
        "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}})
    return schemas


def validate_args(name: str, args: Any) -> dict[str, Any]:
    """Check LLM-supplied arguments against the schema. Raises ValueError with a readable message."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    props = TOOLS[name]["parameters"]["properties"]
    clean: dict[str, Any] = {}
    for k, v in args.items():
        if k not in props:
            raise ValueError(f"unknown argument '{k}'")
        spec = props[k]
        if v is None:
            continue
        if "enum" in spec and v not in spec["enum"]:
            raise ValueError(f"{k} must be one of {spec['enum']}")
        if spec.get("type") == "integer":
            if not isinstance(v, int) or isinstance(v, bool) or not spec.get("minimum", -10**9) <= v <= spec.get("maximum", 10**9):
                raise ValueError(f"{k} must be a whole number between {spec.get('minimum')} and {spec.get('maximum')}")
        clean[k] = v
    return clean


def run_tool(conn: sqlite3.Connection, name: str, args: dict[str, Any]) -> dict[str, Any]:
    fn: Callable[..., dict[str, Any]] = TOOLS[name]["fn"]
    return fn(conn, **args)
