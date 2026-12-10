"""Approval gate (nothing external before Approve, Reject does nothing) and cold-chain breach vs door blip."""
from pathlib import Path

import pytest

from backend import actions, main
from backend.db import connect
from conftest import pending

COMPOSITE = "Prevent stockouts, minimize expiry losses, and protect cold-chain integrity"


def snapshot():
    with connect(main.DB_PATH) as c:
        return {
            "stock": c.execute("SELECT COALESCE(SUM(quantity), 0), COUNT(*) FROM inventory WHERE status = 'ACTIVE'").fetchone()[:],
            "moves": c.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0],
            "docs": c.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "quarantined": c.execute("SELECT COUNT(*) FROM inventory WHERE status = 'QUARANTINED'").fetchone()[0],
        }


def pdf_files():
    return sorted(p.name for p in Path(main.config.pdf_dir()).glob("*.pdf"))


@pytest.fixture()
def dispatched(monkeypatch):
    calls = []
    real = actions.dispatch
    monkeypatch.setattr(main, "dispatch", lambda *a, **k: calls.append(a) or real(*a, **k))
    return calls


def test_nothing_external_before_approve_and_reject_does_nothing(client, dispatched):
    client.post("/api/agent/run", json={"goal_text": COMPOSITE})
    before, pdfs = snapshot(), pdf_files()
    assert pending(client) and before["docs"] == 0 and pdfs == [] and dispatched == []

    for a in pending(client):
        r = client.post(f"/api/approvals/{a['id']}/decision", json={"decision": "REJECT"})
        assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert snapshot() == before and pdf_files() == [] and dispatched == []


def test_approve_creates_pdf_and_blocks_second_decision(client, dispatched):
    client.post("/api/agent/run", json={"goal_text": COMPOSITE})
    triage = pending(client, "EXPIRY_TRIAGE")[0]
    before = snapshot()
    r = client.post(f"/api/approvals/{triage['id']}/decision", json={"decision": "APPROVE"}).json()
    assert r["status"] == "APPROVED" and r["documents"]
    for d in r["documents"]:
        assert Path(d["path"]).read_bytes()[:5] == b"%PDF-"
    after = snapshot()
    assert after["docs"] > before["docs"] and after["moves"] > before["moves"]
    assert len(dispatched) == 1  # Discord/email attempted only after approval (skipped: not configured)
    assert client.post(f"/api/approvals/{triage['id']}/decision", json={"decision": "REJECT"}).status_code == 409


def test_edit_applies_the_edited_payload_and_rejects_bad_input(client):
    client.post("/api/agent/run", json={"goal_text": "Prevent stockouts"})
    po = pending(client, "PURCHASE_ORDER")[0]
    bad = dict(po["payload"], items=[dict(po["payload"]["items"][0], proposed_qty=-5)])
    assert client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "EDIT", "edited_payload": bad}).status_code == 422
    assert client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "MAYBE"}).status_code == 422
    assert pending(client, "PURCHASE_ORDER")[0]["id"] == po["id"]  # still pending

    item = dict(po["payload"]["items"][0])
    item["proposed_qty"] += 10
    edited = dict(po["payload"], items=[item] + po["payload"]["items"][1:])
    r = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "EDIT", "edited_payload": edited}).json()
    assert r["status"] == "APPROVED"
    doc = client.get("/api/documents").json()[0]
    assert doc["doc_id"].startswith("PO-")


def test_door_blip_is_ignored(client):
    r = client.post("/api/sensor/simulate", json={"zone": "fridge", "scenario": "door_blip"}).json()
    assert client.get("/api/cold-chain/status").json()["zones"]["fridge"]["status"] != "BREACH"
    assert client.get("/api/alarms").json() == [] and pending(client, "COLD_CHAIN_QUARANTINE") == []
    assert r is not None


def test_sustained_breach_store_open_rings_local_buzzer(client):
    client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"})  # load stock so batches are at risk
    client.post("/api/sensor/simulate", json={"zone": "fridge", "scenario": "breach"})
    alarms = client.get("/api/alarms").json()
    assert alarms and alarms[0]["tier"] == "TIER_1_LOCAL_BUZZER" and alarms[0]["status"] == "ACTIVE"
    qt = pending(client, "COLD_CHAIN_QUARANTINE")
    assert len(qt) == 1 and qt[0]["payload"]["jod_at_risk"] > 0

    before = snapshot()
    r = client.post(f"/api/approvals/{qt[0]['id']}/decision", json={"decision": "APPROVE"}).json()
    assert r["documents"][0]["doc_id"].startswith("QT-")
    assert snapshot()["quarantined"] > before["quarantined"]


def test_sustained_breach_store_closed_goes_remote(client):
    client.post("/api/store", json={"status": "closed"})
    client.post("/api/sensor/simulate", json={"zone": "fridge", "scenario": "breach"})
    alarms = client.get("/api/alarms").json()
    assert alarms and alarms[0]["tier"] == "TIER_2_REMOTE"


@pytest.mark.parametrize("body", [{"zone": "freezer", "scenario": "breach"}, {"zone": "fridge", "scenario": "explode"}])
def test_sensor_input_is_validated(client, body):
    assert client.post("/api/sensor/simulate", json=body).status_code == 422
