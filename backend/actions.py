"""Execution of pharmacist-approved actions.

Nothing in this module runs before a pharmacist approves a proposal. For each
approved proposal it really: writes the PDF(s) to disk, records them in
`documents`, applies stock changes (`inventory`, `stock_movements`), and then
dispatches a summary to Discord / email when those are configured.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime, timezone
import os
from pathlib import Path
import sqlite3
from typing import Any

from backend import config
from backend.notifier import send_discord_files, send_email_alert
from backend.pdfs import RED, SOFT_RED, DocSpec, jod, render_document, to_amman

APPROVER_LABEL = "Pharmacist on duty"

DOC_PREFIX = {
    "PURCHASE_ORDER": "PO",
    "TRANSFER_SHEET": "TS",
    "RETURN_NOTICE": "RN",
    "QUARANTINE_TICKET": "QT",
}

# Legacy proposal types queued by backend/agents.py are mapped onto the three core types.
TYPE_ALIASES = {
    "supplier_order": "PURCHASE_ORDER",
    "expiry_redistribution": "EXPIRY_TRIAGE",
    "branch_transfer": "EXPIRY_TRIAGE",
    "storage_quarantine": "COLD_CHAIN_QUARANTINE",
}


class BelowMinimumError(Exception):
    """An order total is under the supplier's minimum and the pharmacist did not override it."""

    def __init__(self, shortfalls: list[dict[str, Any]]):
        self.shortfalls = shortfalls
        parts = [f"{s['supplier']} minimum is {jod(s['minimum_jod'])} JOD; this order totals {jod(s['total_jod'])} JOD "
                 f"(add {jod(s['shortfall_jod'])} JOD of items)" for s in shortfalls]
        super().__init__("; ".join(parts) + ". Increase the quantities, reject the order, or approve with "
                         "'send below minimum anyway'.")


def minimum_check(conn, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per supplier: total vs minimum order. Used before any purchase-order document is generated."""
    totals: "OrderedDict[str, float]" = OrderedDict()
    for ln in lines:
        s = ln.get("supplier") or "Unknown supplier"
        totals[s] = round(totals.get(s, 0.0) + ln["line_jod"], 2)
    out = []
    for s, total in totals.items():
        minimum = float(_supplier(conn, s)["min_order_jod"] or 50.0)
        out.append({"supplier": s, "total_jod": total, "minimum_jod": minimum, "met": total >= minimum,
                    "shortfall_jod": round(max(0.0, minimum - total), 2)})
    return out


class ActionError(ValueError):
    """A proposal payload that cannot be executed safely (bad quantity, unknown batch, ...)."""


def pdf_dir() -> Path:
    return config.pdf_dir()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _next_doc_id(conn: sqlite3.Connection, doc_type: str, year: int) -> str:
    prefix = f"{DOC_PREFIX[doc_type]}-{year}-"
    row = conn.execute(
        "SELECT doc_id FROM documents WHERE doc_id LIKE ? ORDER BY doc_id DESC LIMIT 1", (prefix + "%",)
    ).fetchone()
    seq = int(row[0].rsplit("-", 1)[1]) + 1 if row else 1
    return f"{prefix}{seq:04d}"


def _qty(value: Any, what: str) -> int:
    try:
        q = int(value)
    except (TypeError, ValueError):
        raise ActionError(f"{what}: quantity {value!r} is not a whole number")
    if q <= 0:
        raise ActionError(f"{what}: quantity must be greater than 0 (got {q})")
    return q


def _supplier(conn: sqlite3.Connection, name: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT name, min_order_jod, return_window_months, lead_time_days FROM suppliers WHERE name = ?", (name,)
    ).fetchone()
    if row:
        return dict(zip(("name", "min_order_jod", "return_window_months", "lead_time_days"), row))
    return {"name": name, "min_order_jod": 50.0, "return_window_months": None, "lead_time_days": None}


def _inventory_row(conn, sku: str, location: str, batch: str | None = None) -> dict[str, Any] | None:
    sql = "SELECT * FROM inventory WHERE sku = ? AND location = ?"
    params: list[Any] = [sku, location]
    if batch:
        sql += " AND batch = ?"
        params.append(batch)
    sql += " ORDER BY expiry_date ASC LIMIT 1"
    cur = conn.execute(sql, params)
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([c[0] for c in cur.description], row))


# ---------------------------------------------------------------------------
# Normalising payloads (handles pharmacist edits and legacy agent payloads)
# ---------------------------------------------------------------------------

def _po_lines(conn, action_type: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    if action_type == "supplier_order":
        inv = conn.execute(
            "SELECT name, supplier, unit_price_jod FROM inventory WHERE sku = ? ORDER BY id LIMIT 1",
            (payload.get("sku"),),
        ).fetchone()
        if not inv:
            raise ActionError(f"Unknown SKU {payload.get('sku')!r}: cannot price the order")
        raw = [{"sku": payload["sku"], "name": payload.get("name") or inv[0], "supplier": inv[1],
                "location": payload.get("branch", "BR-1"), "proposed_qty": payload.get("order_qty"),
                "unit_price_jod": inv[2]}]
    else:
        raw = payload.get("items") or []
    if not raw:
        raise ActionError("Purchase order has no items")
    lines = []
    for it in raw:
        q = _qty(it.get("proposed_qty"), f"PO line {it.get('sku')}")
        price = it.get("unit_price_jod")
        if price is None:  # older payloads only carry line_jod for the original quantity
            row = conn.execute("SELECT unit_price_jod FROM inventory WHERE sku = ? LIMIT 1", (it.get("sku"),)).fetchone()
            if not row:
                raise ActionError(f"Unknown SKU {it.get('sku')!r}: cannot price the order")
            price = row[0]
        price = float(price)
        lines.append({**it, "proposed_qty": q, "unit_price_jod": price, "line_jod": round(q * price, 2)})
    return lines


def triage_decision(conn, batch: dict[str, Any]) -> dict[str, Any]:
    """Interim transfer-vs-return rule (P0). Replaced by the JOD-weighted triage in P1.

    TRANSFER if another site has sales for this SKU (send to the best seller),
    otherwise RETURN if the supplier accepts returns, otherwise HOLD (human decides).
    """
    row = conn.execute(
        """SELECT location, SUM(quantity_sold) AS sold FROM sales_history
           WHERE sku = ? AND location != ? GROUP BY location ORDER BY sold DESC LIMIT 1""",
        (batch["sku"], batch["location"]),
    ).fetchone()
    if row and row[1] and row[1] > 0:
        return {"action": "TRANSFER", "to_location": row[0]}
    window = _supplier(conn, batch.get("supplier") or "").get("return_window_months")
    if window:
        return {"action": "RETURN"}
    return {"action": "HOLD"}


def _triage_lines(conn, action_type: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    if action_type in ("expiry_redistribution", "branch_transfer"):
        src = _inventory_row(conn, payload.get("sku"), payload.get("from_branch"))
        if not src:
            raise ActionError(f"No stock of {payload.get('sku')} at {payload.get('from_branch')}")
        raw = [{**src, "quantity": payload.get("qty"), "action": "TRANSFER", "to_location": payload.get("to_branch")}]
    else:
        raw = payload.get("near_expiry_batches") or []
    if not raw:
        raise ActionError("Expiry triage has no batches")
    out = []
    for b in raw:
        b = dict(b)
        if not b.get("action"):
            b.update(triage_decision(conn, b))
        b["action"] = str(b["action"]).upper()
        if b["action"] not in {"TRANSFER", "RETURN", "HOLD"}:
            raise ActionError(f"Unknown triage action {b['action']!r} for {b.get('sku')}")
        if b["action"] == "TRANSFER" and not b.get("to_location"):
            raise ActionError(f"Transfer of {b.get('sku')} has no destination")
        b["quantity"] = _qty(b.get("qty", b.get("quantity")), f"Batch {b.get('sku')}/{b.get('batch')}")
        cur = _inventory_row(conn, b["sku"], b["location"], b.get("batch"))
        if not cur:
            raise ActionError(f"Batch {b.get('batch')} of {b['sku']} not found at {b['location']}")
        if b["action"] != "HOLD" and b["quantity"] > int(cur["quantity"]):
            raise ActionError(
                f"Cannot move {b['quantity']} units of {b['sku']}/{b.get('batch')}: only {cur['quantity']} on hand"
            )
        b.setdefault("unit_price_jod", cur["unit_price_jod"])
        b.setdefault("expiry_date", cur["expiry_date"])
        b.setdefault("supplier", cur["supplier"])
        b.setdefault("name", cur["name"])
        out.append(b)
    # A batch may be split (part transfer, part return): the parts together must fit the stock.
    totals: dict[tuple, int] = {}
    for b in out:
        if b["action"] != "HOLD":
            k = (b["sku"], b["location"], b.get("batch"))
            totals[k] = totals.get(k, 0) + b["quantity"]
    for (sku, loc, batch), q in totals.items():
        cur = _inventory_row(conn, sku, loc, batch)
        if q > int(cur["quantity"]):
            raise ActionError(f"Cannot move {q} units of {sku}/{batch} from {loc}: only {cur['quantity']} on hand")
    return out


def _quarantine_info(conn, action_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    if action_type == "storage_quarantine":
        cur = conn.execute(
            "SELECT * FROM inventory WHERE sku = ? AND location = ? AND quantity > 0", (payload.get("sku"), payload.get("branch"))
        )
        cols = [c[0] for c in cur.description]
        batches = [dict(zip(cols, r)) for r in cur.fetchall()]
        return {
            "zone": f"shelf ({payload.get('branch')})",
            "store_status": "-",
            "trajectory_c": [payload.get("temp_c")],
            "limit": f"max {payload.get('max_temp')} C / {payload.get('max_humidity')}% RH",
            "affected_batches": batches,
            "jod_at_risk": round(sum(b["quantity"] * b["unit_price_jod"] for b in batches), 2),
        }
    return {**payload, "affected_batches": payload.get("affected_batches") or []}


# ---------------------------------------------------------------------------
# Document builders
# ---------------------------------------------------------------------------

def _row(sku, name, batch, expiry, qty, price) -> list[str]:
    return [sku, name, batch or "-", expiry or "-", str(qty), jod(price), jod(float(qty) * float(price))]


def _write_doc(conn, doc_type: str, spec_kwargs: dict[str, Any], approval_id: int, approved_at: str) -> dict[str, Any]:
    doc_id = _next_doc_id(conn, doc_type, datetime.fromisoformat(approved_at).year)
    spec = DocSpec(doc_id=doc_id, approved_by=APPROVER_LABEL, approved_at=approved_at,
                   proposal_ref=f"Proposal #{approval_id}", **spec_kwargs)
    path = render_document(spec, pdf_dir() / f"{doc_id}.pdf")
    conn.execute(
        "INSERT INTO documents (doc_id, doc_type, approval_id, file_path, total_jod, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (doc_id, doc_type, approval_id, str(path), spec.grand_total_jod, _now_iso()),
    )
    return {"doc_id": doc_id, "doc_type": doc_type, "path": str(path), "url": f"/api/documents/{doc_id}",
            "total_jod": spec.grand_total_jod}


def _execute_purchase_order(conn, approval_id, lines, reasoning, approved_at, override: bool = False) -> tuple[list, list]:
    by_supplier: "OrderedDict[str, list]" = OrderedDict()
    for ln in lines:
        by_supplier.setdefault(ln.get("supplier") or "Unknown supplier", []).append(ln)
    docs = []
    for supplier, group in by_supplier.items():
        sup = _supplier(conn, supplier)
        total = round(sum(l["line_jod"] for l in group), 2)
        minimum = float(sup["min_order_jod"] or 50.0)
        locations = sorted({l.get("location") or "-" for l in group})
        details = [
            ("Supplier", supplier),
            ("Supplier minimum order", f"{jod(minimum)} JOD"),
            ("Lead time", f"{sup['lead_time_days']} days" if sup["lead_time_days"] else "Not on file"),
            ("Supplier return window", "Not on file" if sup["return_window_months"] is None
             else "None (supplier accepts no returns)" if sup["return_window_months"] == 0
             else f"{sup['return_window_months']} months"),
            ("Deliver to", ", ".join(locations)),
            ("Bundle", f"{len(group)} line(s), {sum(l['proposed_qty'] for l in group)} units"),
        ]
        met = total >= minimum
        docs.append(_write_doc(conn, "PURCHASE_ORDER", dict(
            title="Purchase Order",
            from_block=("From (buyer)", ["Agent Athar Pharmacy", f"Receiving site: {', '.join(locations)}", "Amman, Jordan"]),
            to_block=("To (supplier)", [supplier, "Pharmaceutical distributor", "Jordan"]),
            rows=[_row(l["sku"], l.get("name", l["sku"]), "NEW", "-", l["proposed_qty"], l["unit_price_jod"]) for l in group],
            grand_total_label="Bundle total",
            grand_total_jod=total,
            notes_after_total=[(f"Supplier minimum {jod(minimum)} JOD met", True)] if met else [
                (f"Supplier minimum {jod(minimum)} JOD NOT met (short by {jod(minimum - total)} JOD)", False),
                ("Sent below minimum by pharmacist override: the supplier may refuse it or charge a fee", False)],
            details_title="Supplier terms",
            details=details,
            reasoning=reasoning,
        ), approval_id, approved_at))
    return docs, []


def _move_stock(conn, b: dict[str, Any], movement: str, doc_id: str, approval_id: int, to_location: str | None) -> dict:
    src = _inventory_row(conn, b["sku"], b["location"], b.get("batch"))
    conn.execute("UPDATE inventory SET quantity = quantity - ? WHERE id = ?", (b["quantity"], src["id"]))
    if to_location:
        dest = _inventory_row(conn, b["sku"], to_location, b.get("batch"))
        if dest:
            conn.execute("UPDATE inventory SET quantity = quantity + ? WHERE id = ?", (b["quantity"], dest["id"]))
        else:
            conn.execute(
                """INSERT INTO inventory (sku, name, batch, location, quantity, expiry_date, unit_price_jod, supplier, storage_zone, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE')""",
                (src["sku"], src["name"], src["batch"], to_location, b["quantity"], src["expiry_date"],
                 src["unit_price_jod"], src["supplier"], src["storage_zone"]),
            )
    value = round(b["quantity"] * float(b["unit_price_jod"]), 2)
    conn.execute(
        """INSERT INTO stock_movements (movement_type, sku, batch, from_location, to_location, quantity, value_jod, doc_id, approval_id, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (movement, b["sku"], b.get("batch"), b["location"], to_location or (b.get("supplier") if movement == "RETURN" else None),
         b["quantity"], value, doc_id, approval_id, _now_iso()),
    )
    return {"movement": movement, "sku": b["sku"], "batch": b.get("batch"), "from": b["location"],
            "to": to_location or b.get("supplier"), "quantity": b["quantity"], "value_jod": value}


def _days_left(expiry: str) -> str:
    try:
        return f"{(date.fromisoformat(str(expiry)[:10]) - date.today()).days} days"
    except ValueError:
        return "unknown"


def _execute_expiry_triage(conn, approval_id, lines, reasoning, approved_at) -> tuple[list, list]:
    docs, changes = [], []
    transfers = [b for b in lines if b["action"] == "TRANSFER"]
    returns = [b for b in lines if b["action"] == "RETURN"]

    # One transfer sheet per (from, to) pair.
    pairs: "OrderedDict[tuple[str, str], list]" = OrderedDict()
    for b in transfers:
        pairs.setdefault((b["location"], b["to_location"]), []).append(b)
    for (src, dst), group in pairs.items():
        total = round(sum(b["quantity"] * float(b["unit_price_jod"]) for b in group), 2)
        doc = _write_doc(conn, "TRANSFER_SHEET", dict(
            title="Stock Transfer Sheet",
            from_block=("From site", [src, "Dispatching site"]),
            to_block=("To site", [dst, "Receiving site"]),
            rows=[_row(b["sku"], b["name"], b.get("batch"), b.get("expiry_date"), b["quantity"], b["unit_price_jod"]) for b in group],
            grand_total_label="JOD preserved",
            grand_total_jod=total,
            details_title="Transfer details",
            details=[
                ("Reason", "Near-expiry stock moved to a site that sells this item before it expires"),
                ("Units moved", str(sum(b["quantity"] for b in group))),
                ("Earliest expiry", min(str(b.get("expiry_date")) for b in group) + f" ({_days_left(min(str(b.get('expiry_date')) for b in group))} left)"),
                ("JOD preserved", f"{jod(total)} JOD (value that would be lost if the stock expired on the shelf)"),
            ],
            reasoning=reasoning,
        ), approval_id, approved_at)
        docs.append(doc)
        changes += [_move_stock(conn, b, "TRANSFER", doc["doc_id"], approval_id, dst) for b in group]

    # One return notice per supplier.
    by_sup: "OrderedDict[str, list]" = OrderedDict()
    for b in returns:
        by_sup.setdefault(b.get("supplier") or "Unknown supplier", []).append(b)
    for supplier, group in by_sup.items():
        sup = _supplier(conn, supplier)
        total = round(sum(b["quantity"] * float(b["unit_price_jod"]) for b in group), 2)
        sites = sorted({b["location"] for b in group})
        doc = _write_doc(conn, "RETURN_NOTICE", dict(
            title="Supplier Return Notice",
            from_block=("From (returning site)", ["Agent Athar Pharmacy", f"Site: {', '.join(sites)}"]),
            to_block=("To (supplier)", [supplier, "Returns department"]),
            rows=[_row(b["sku"], b["name"], b.get("batch"), b.get("expiry_date"), b["quantity"], b["unit_price_jod"]) for b in group],
            grand_total_label="Return value",
            grand_total_jod=total,
            details_title="Return terms",
            details=[
                ("Supplier return window", f"{sup['return_window_months']} months (returns accepted once a batch is within this window of expiry)" if sup["return_window_months"] else "None: supplier accepts no returns"),
                ("Expiry date(s)", ", ".join(sorted({str(b.get('expiry_date')) for b in group}))),
                ("JOD value", f"{jod(total)} JOD credit requested"),
                ("Reason", "No site can sell this stock before expiry; supplier return recovers the value"),
            ],
            reasoning=reasoning,
        ), approval_id, approved_at)
        docs.append(doc)
        changes += [_move_stock(conn, b, "RETURN", doc["doc_id"], approval_id, None) for b in group]
    return docs, changes


def _execute_quarantine(conn, approval_id, info, reasoning, approved_at) -> tuple[list, list]:
    batches = info["affected_batches"]
    traj = info.get("trajectory_c") or []
    traj_txt = " -> ".join(f"{float(t):.1f} C" for t in traj if t is not None) or "-"
    samples = len([t for t in traj if t is not None])
    total = float(info.get("jod_at_risk") or 0)
    zone = str(info.get("zone", "fridge"))
    doc = _write_doc(conn, "QUARANTINE_TICKET", dict(
        title="Quarantine Ticket",
        from_block=("Location", [f"Zone: {zone}", f"Store status at breach: {info.get('store_status', '-')}"]),
        to_block=("Action", ["Hold all listed batches", "Pending quality inspection"]),
        rows=[_row(b["sku"], b["name"], b.get("batch"), b.get("expiry_date"), b["quantity"], b["unit_price_jod"]) for b in batches],
        grand_total_label="JOD at risk",
        grand_total_jod=total,
        details_title="Excursion record",
        details=[
            ("Zone", zone),
            ("Safe range", info.get("limit") or ("2-8 C" if zone == "fridge" else "max 25 C")),
            ("Temperature trajectory", traj_txt),
            ("Duration", f"{samples} consecutive out-of-range readings" if samples else "-"),
            ("Detected", to_amman(info.get("detected_at")) if info.get("detected_at") else "-"),
            ("Affected batches", str(len(batches))),
        ],
        warning=("A sustained temperature excursion was recorded in this storage zone. The batches below are "
                 "quarantined and must not be dispensed or transferred until a pharmacist completes a quality inspection."),
        accent=RED, soft=SOFT_RED,
        reasoning=reasoning,
    ), approval_id, approved_at)
    changes = []
    for b in batches:
        cur = conn.execute(
            "UPDATE inventory SET status = 'QUARANTINED' WHERE sku = ? AND batch = ? AND location = ?",
            (b["sku"], b.get("batch"), b.get("location")),
        )
        conn.execute(
            """INSERT INTO stock_movements (movement_type, sku, batch, from_location, to_location, quantity, value_jod, doc_id, approval_id, created_at)
               VALUES ('QUARANTINE', ?, ?, ?, 'QUARANTINE', ?, ?, ?, ?, ?)""",
            (b["sku"], b.get("batch"), b.get("location"), b["quantity"],
             round(b["quantity"] * float(b["unit_price_jod"]), 2), doc["doc_id"], approval_id, _now_iso()),
        )
        changes.append({"movement": "QUARANTINE", "sku": b["sku"], "batch": b.get("batch"),
                        "location": b.get("location"), "rows_marked": cur.rowcount})
    return [doc], changes


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def execute_approved(conn: sqlite3.Connection, approval_id: int, action_type: str, payload: dict[str, Any],
                     reasoning: str, approved_at: str, override_minimum: bool = False) -> dict[str, Any]:
    """Generate documents and apply stock changes inside the caller's transaction.

    Raises ActionError for payloads that cannot be executed; the caller rolls back.
    Does NOT dispatch: call `dispatch()` after the transaction commits.
    """
    core = TYPE_ALIASES.get(action_type, action_type)
    if core == "PURCHASE_ORDER":
        lines = _po_lines(conn, action_type, payload)
        check = minimum_check(conn, lines)
        short = [c for c in check if not c["met"]]
        if short and not override_minimum:
            raise BelowMinimumError(short)  # nothing generated; the caller rolls back and the proposal stays pending
        docs, changes = _execute_purchase_order(conn, approval_id, lines, reasoning, approved_at, bool(short))
        return {"documents": docs, "stock_changes": changes, "minimum_check": check,
                "below_minimum_override": bool(short)}
    elif core == "EXPIRY_TRIAGE":
        docs, changes = _execute_expiry_triage(conn, approval_id, _triage_lines(conn, action_type, payload), reasoning, approved_at)
    elif core == "COLD_CHAIN_QUARANTINE":
        docs, changes = _execute_quarantine(conn, approval_id, _quarantine_info(conn, action_type, payload), reasoning, approved_at)
    else:
        raise ActionError(f"No executor for action type {action_type!r}")
    return {"documents": docs, "stock_changes": changes}


def dispatch(approval_id: int, action_type: str, documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Send the already generated PDFs out: Discord (as attachments) and email. Each channel is independent and
    skips cleanly if not configured. The PDFs are never regenerated here; the in-app link does not depend on this."""
    if not documents:
        return {"discord": {"status": "SKIPPED_NO_DOCUMENTS"}, "email": {"status": "SKIPPED_NO_DOCUMENTS"}}
    lines = [f"- {d['doc_id']} ({d['doc_type'].replace('_', ' ').title()}): {jod(d['total_jod'])} JOD" for d in documents]
    text = (f"[AGENT ATHAR] Proposal #{approval_id} ({action_type}) approved by pharmacist at {to_amman(None)}.\n"
            + "\n".join(lines) + "\nSynthetic demo data. No medical advice.")
    return {
        "discord": send_discord_files(text, [d["path"] for d in documents]),
        "email": send_email_alert(
            f"Agent Athar: approved {action_type} #{approval_id}", text,
            attachment_paths=[d["path"] for d in documents],
        ),
    }
