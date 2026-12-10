from datetime import datetime, timezone
import json
import sqlite3
from typing import Any

from backend.llm_helper import generate_planner_summary
from backend.notifier import send_discord_alert, send_email_alert
from backend.telemetry import evaluate_temperature_breach


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_same_pending_proposal(
    action_type: str,
    existing_payload: dict[str, Any],
    new_payload: dict[str, Any],
) -> bool:
    if action_type == "COLD_CHAIN_QUARANTINE":
        return str(existing_payload.get("zone", "")).lower() == str(new_payload.get("zone", "")).lower()
    if action_type == "PURCHASE_ORDER":
        old_skus = [x.get("sku") for x in existing_payload.get("items", [])]
        new_skus = [x.get("sku") for x in new_payload.get("items", [])]
        return old_skus == new_skus
    if action_type == "EXPIRY_TRIAGE":
        old_batches = [(x.get("sku"), x.get("batch")) for x in existing_payload.get("near_expiry_batches", [])]
        new_batches = [(x.get("sku"), x.get("batch")) for x in new_payload.get("near_expiry_batches", [])]
        return old_batches == new_batches
    return existing_payload == new_payload


def _enqueue_approval(
    db_path: str,
    action_type: str,
    payload: dict[str, Any],
    reasoning: str,
) -> int:
    """Insert a proposal into approval_queue if an identical pending item does not already exist."""
    with sqlite3.connect(db_path) as conn:
        cur = conn.cursor()
        existing_rows = cur.execute(
            """
            SELECT id, payload_json
            FROM approval_queue
            WHERE action_type = ? AND status = 'PENDING_APPROVAL'
            ORDER BY id DESC
            """,
            (action_type,),
        ).fetchall()

        for row_id, payload_raw in existing_rows:
            try:
                existing_payload = json.loads(payload_raw)
            except Exception:
                continue
            if isinstance(existing_payload, dict) and _is_same_pending_proposal(
                action_type, existing_payload, payload
            ):
                return int(row_id)

        cur.execute(
            """
            INSERT INTO approval_queue
                (action_type, payload_json, reasoning, status, created_at)
            VALUES (?, ?, ?, 'PENDING_APPROVAL', ?)
            """,
            (action_type, json.dumps(payload), reasoning, _now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)


def _lookup_zone_inventory(db_path: str, zone: str) -> dict[str, Any]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT sku, name, batch, location, quantity, expiry_date, unit_price_jod
            FROM inventory
            WHERE LOWER(storage_zone) = LOWER(?)
            """,
            (zone,),
        ).fetchall()

    batches = [dict(r) for r in rows]
    total_jod = sum(float(b["quantity"]) * float(b["unit_price_jod"]) for b in batches)
    return {"batches": batches, "total_jod_at_risk": round(total_jod, 2)}


def _audit_snapshot(db_path: str, branch: str | None = None) -> dict[str, Any]:
    with sqlite3.connect(db_path) as conn:
        if branch:
            count = conn.execute(
                "SELECT COUNT(*) FROM inventory WHERE location = ?",
                (branch,),
            ).fetchone()[0]
        else:
            count = conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]

    return {
        "clean_rows_in_db": count,
        "flagged_rows": [],
        "branch_scope": branch or "ALL",
    }


def _build_supplier_bundle(
    db_path: str,
    branch: str | None = None,
    min_order_jod: float = 50.0,
) -> dict[str, Any]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        sql = """
            SELECT sku, name, supplier, location, quantity, unit_price_jod
            FROM inventory
            WHERE quantity <= 8
        """
        params: list[Any] = []
        if branch:
            sql += " AND location = ?"
            params.append(branch)

        rows = conn.execute(sql, params).fetchall()

    items: list[dict[str, Any]] = []
    total_jod = 0.0
    for r in rows:
        qty_to_order = max(10, 20 - int(r["quantity"]))
        line_jod = round(qty_to_order * float(r["unit_price_jod"]), 2)
        total_jod += line_jod
        items.append(
            {
                "sku": r["sku"],
                "name": r["name"],
                "supplier": r["supplier"],
                "location": r["location"],
                "proposed_qty": qty_to_order,
                "unit_price_jod": float(r["unit_price_jod"]),
                "line_jod": line_jod,
            }
        )

    total_jod = round(total_jod, 2)
    return {
        "min_order_jod": min_order_jod,
        "bundle_total_jod": total_jod,
        "meets_minimum": total_jod >= min_order_jod,
        "items": items,
    }


def _find_near_expiry(db_path: str, branch: str | None = None) -> dict[str, Any]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        sql = """
            SELECT sku, name, batch, location, quantity, expiry_date, unit_price_jod, supplier
            FROM inventory
            WHERE expiry_date <= '2027-06-03'
        """
        params: list[Any] = []
        if branch:
            sql += " AND location = ?"
            params.append(branch)
        rows = conn.execute(sql, params).fetchall()

    return {"near_expiry_batches": [dict(r) for r in rows]}


def run_planner_loop(
    db_path: str,
    trigger_type: str = "goal",
    goal_text: str | None = None,
    branch: str | None = None,
    readings: list[dict[str, Any]] | None = None,
    store_status: str = "open",
) -> dict[str, Any]:
    """Dynamically route tools based on trigger and pause at human approval."""
    trace: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []

    if trigger_type == "sensor_event":
        batch = readings or []
        zone = batch[-1].get("zone", "fridge") if batch else "fridge"
        check = evaluate_temperature_breach(batch, zone=zone, store_status=store_status)
        trace.append({"tool": "cold_chain_verifier", "result": check})

        if check.get("breach"):
            at_risk = _lookup_zone_inventory(db_path, zone=zone)
            alert_text = (
                f"[AGENT ATHAR ALERT] Zone={zone} | Store={store_status} | "
                f"Temps={check.get('trajectory_c')} | At Risk={at_risk['total_jod_at_risk']:.2f} JOD"
            )

            if check.get("tier") == "TIER_2_REMOTE_ADMIN":
                discord_out = send_discord_alert(alert_text)
                email_out = send_email_alert("Cold-Chain Breach Alert (Store Closed)", alert_text)
                trace.append(
                    {
                        "tool": "remote_alarm_dispatcher",
                        "result": {"discord": discord_out, "email": email_out},
                    }
                )
            else:
                trace.append(
                    {
                        "tool": "local_buzzer_signal",
                        "result": {"buzzer": "ACTIVE_OPEN_STORE", "zone": zone},
                    }
                )

            approval_id = _enqueue_approval(
                db_path=db_path,
                action_type="COLD_CHAIN_QUARANTINE",
                payload={
                    "zone": zone,
                    "store_status": store_status,
                    "trajectory_c": check.get("trajectory_c"),
                    "limit": check.get("limit"),
                    "breach_samples": check.get("breach_samples"),
                    "detected_at": _now_iso(),
                    "affected_batches": at_risk["batches"],
                    "jod_at_risk": at_risk["total_jod_at_risk"],
                },
                reasoning=(
                    f"Sustained breach in {zone} ({check.get('trajectory_c')}). "
                    f"Warning sent; waiting for pharmacist decision before batch quarantine."
                ),
            )
            proposals.append({"id": approval_id, "action_type": "COLD_CHAIN_QUARANTINE"})

        result = {
            "trigger_type": trigger_type,
            "goal": goal_text or "Protect cold-chain integrity",
            "trace": trace,
            "proposals_created": proposals,
        }
        result["llm_summary"] = generate_planner_summary(result)
        return result

    audit_res = _audit_snapshot(db_path, branch=branch)
    trace.append({"tool": "audit_reconciler", "result": audit_res})

    bundle_res = _build_supplier_bundle(db_path, branch=branch, min_order_jod=50.0)
    trace.append({"tool": "demand_forecaster_bundler", "result": bundle_res})

    if bundle_res["items"]:
        pid = _enqueue_approval(
            db_path=db_path,
            action_type="PURCHASE_ORDER",
            payload=bundle_res,
            reasoning=(
                f"Evaluated low-stock items for branch={branch or 'ALL'} "
                f"(bundle total: {bundle_res['bundle_total_jod']:.2f} JOD, min: 50.00 JOD)."
            ),
        )
        proposals.append({"id": pid, "action_type": "PURCHASE_ORDER"})

    expiry_res = _find_near_expiry(db_path, branch=branch)
    trace.append({"tool": "expiry_triage_engine", "result": expiry_res})

    if expiry_res["near_expiry_batches"]:
        pid = _enqueue_approval(
            db_path=db_path,
            action_type="EXPIRY_TRIAGE",
            payload=expiry_res,
            reasoning="Found batches approaching expiry; queued for transfer/return review.",
        )
        proposals.append({"id": pid, "action_type": "EXPIRY_TRIAGE"})

    result = {
        "trigger_type": trigger_type,
        "goal": goal_text or "Prevent stockouts, minimize expiry losses, and protect cold-chain integrity",
        "trace": trace,
        "proposals_created": proposals,
    }
    result["llm_summary"] = generate_planner_summary(result)
    return result