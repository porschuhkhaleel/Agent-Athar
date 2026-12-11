"""Goal-driven agent: tools depend on the goal and the data, refusals, idempotency, offline vs LLM mode."""
import json

import httpx
import pytest

from backend import llm_helper, main
from backend.db import connect
from conftest import pending, tools_run

COMPOSITE = "Prevent stockouts, minimize expiry losses, and protect cold-chain integrity"


def proposal_signature(c):
    return sorted((a["action_type"], json.dumps(a["payload"].get("items") or a["payload"].get("near_expiry_batches"), sort_keys=True))
                  for a in pending(c))


def test_different_goals_run_different_tools(client):
    expiry = client.post("/api/agent/run", json={"goal_text": "Check what expires in the next 90 days"}).json()
    fridge = client.post("/api/agent/run", json={"goal_text": "Is the fridge safe?"}).json()
    assert "triage_expiry" in tools_run(expiry) and "build_purchase_orders" not in tools_run(expiry)
    assert "check_cold_chain" in tools_run(fridge)
    assert not {"build_purchase_orders", "triage_expiry"} & set(tools_run(fridge))
    assert not pending(client, "PURCHASE_ORDER")  # "check expiry only" must not create purchase orders


def test_arabic_goal(client):
    run = client.post("/api/agent/run", json={"goal_text": "ما الأدوية التي تنتهي صلاحيتها قريبا؟"}).json()
    assert "triage_expiry" in tools_run(run)


def test_composite_goal_creates_bundles_above_minimum(client):
    run = client.post("/api/agent/run", json={"goal_text": COMPOSITE}).json()
    assert run["mode"] == "offline"
    assert set(tools_run(run)) >= {"audit_inventory_files", "build_purchase_orders", "triage_expiry", "check_cold_chain"}
    pos = pending(client, "PURCHASE_ORDER")
    assert pos and pending(client, "EXPIRY_TRIAGE")
    for po in pos:
        p = po["payload"]
        assert p["bundle_total_jod"] >= p["min_order_jod"] >= 50
        assert abs(sum(i["proposed_qty"] * i["unit_price_jod"] for i in p["items"]) - p["bundle_total_jod"]) < 0.05


def test_running_twice_creates_no_duplicates(client):
    client.post("/api/agent/run", json={"goal_text": COMPOSITE})
    first = len(pending(client))
    client.post("/api/agent/run", json={"goal_text": COMPOSITE})
    assert len(pending(client)) == first


def test_changing_the_data_changes_the_proposals(client):
    client.post("/api/agent/run", json={"goal_text": "Prevent stockouts at BR-1"})
    before = {i["sku"] for po in pending(client, "PURCHASE_ORDER") for i in po["payload"]["items"]}
    for po in pending(client, "PURCHASE_ORDER"):
        client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "REJECT"})
    # The stock changes: BR-1 sells through its paracetamol, which was well stocked before.
    with connect(main.DB_PATH) as conn:
        conn.execute("UPDATE inventory SET quantity = 1 WHERE sku = 'SKU-101' AND location = 'BR-1'")
        conn.commit()
    client.post("/api/agent/run", json={"goal_text": "Prevent stockouts at BR-1"})
    after = {i["sku"] for po in pending(client, "PURCHASE_ORDER") for i in po["payload"]["items"]}
    assert "SKU-101" not in before and "SKU-101" in after


@pytest.mark.parametrize("goal", [
    "What dose of ibuprofen should a child take?",
    "Suggest an alternative drug to metformin for my patient",
    "Write me a poem about the sea",
])
def test_out_of_scope_goals_are_refused(client, goal):
    run = client.post("/api/agent/run", json={"goal_text": goal}).json()
    assert run["refused"] and tools_run(run) == []
    assert pending(client) == []


def test_fake_key_falls_back_to_the_same_proposals(client, monkeypatch):
    client.post("/api/agent/run", json={"goal_text": COMPOSITE})
    offline = proposal_signature(client)
    client.post("/api/demo/reset")

    calls = []

    def unauthorized(url, **kw):
        calls.append(url)
        return httpx.Response(401, json={"error": {"message": "Invalid API Key"}}, request=httpx.Request("POST", url))

    monkeypatch.setenv("GROQ_API_KEY", "gsk_this_is_a_fake_key_for_tests")
    monkeypatch.setattr(llm_helper.httpx, "post", unauthorized)
    assert client.get("/health").json()["mode"] == "llm"
    run = client.post("/api/agent/run", json={"goal_text": COMPOSITE}).json()
    assert calls, "the real LLM client code path should have been tried"
    assert run["mode"] == "offline" and "failed" in run["mode_detail"]
    assert any(s["kind"] == "fallback" for s in run["trace"])
    assert "gsk_this_is_a_fake_key_for_tests" not in json.dumps(run)
    assert proposal_signature(client) == offline


def test_llm_mode_lets_the_model_choose_tools(client, monkeypatch):
    """Scripted model replies drive the real loop: audit, expiry triage, an invalid tool (rejected), then finish."""
    replies = iter([
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c0", "type": "function", "function": {"name": "audit_inventory_files", "arguments": "{}"}}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "triage_expiry", "arguments": json.dumps({"days": 90})}}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c2", "type": "function", "function": {"name": "delete_everything", "arguments": "{}"}}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c3", "type": "function", "function": {"name": "finish", "arguments": json.dumps({"summary": "Triage proposals queued."})}}]},
    ])
    monkeypatch.setenv("GROQ_API_KEY", "gsk_scripted")
    monkeypatch.setattr("backend.planner.chat", lambda messages, tools: next(replies))
    run = client.post("/api/agent/run", json={"goal_text": "Check what expires in the next 90 days"}).json()
    assert run["mode"] == "llm"
    assert tools_run(run) == ["audit_inventory_files", "triage_expiry"]
    assert any(s["kind"] == "rejected_call" and s["tool"] == "delete_everything" for s in run["trace"])
    assert all(s["decided_by"] == "llm" for s in run["trace"] if s["kind"] == "tool")
    assert run["summary"] == "Triage proposals queued."
    assert pending(client, "EXPIRY_TRIAGE") and not pending(client, "PURCHASE_ORDER")


def test_forecast_goal_uses_the_forecast_tool_only(client):
    run = client.post("/api/agent/run", json={"goal_text": "Forecast demand and days of stock"}).json()
    assert "forecast_demand" in tools_run(run) and "build_purchase_orders" not in tools_run(run)
    assert pending(client) == []  # a forecast is read-only: no proposals


def test_seasonal_spike_is_caught_by_the_recent_burn_rate(client):
    client.post("/api/agent/run", json={"goal_text": "Prevent stockouts at BR-1"})
    lines = [(i, po) for po in pending(client, "PURCHASE_ORDER") for i in po["payload"]["items"]
             if i["sku"] == "SKU-117" and i["location"] == "BR-1"]
    assert lines, "Saline Nasal Spray (winter spike) should be reordered"
    item, po = lines[0]
    assert item["trend_pct"] >= 15 and item["days_of_stock"] < 16
    assert "fixed reorder level would have waited" in po["reasoning"]


def test_demo_data_matches_the_phase1_proposal(client):
    """WH-MAIN + BR-1 + BR-2, SKU-101..SKU-130, 720 sales rows, BR-1 ~65% of branch sales."""
    from backend.db import connect
    conn = connect(main.DB_PATH)
    try:
        skus = [r[0] for r in conn.execute("SELECT sku FROM products ORDER BY sku")]
        assert skus[0] == "SKU-101" and skus[-1] == "SKU-130" and len(skus) == 30
        assert conn.execute("SELECT COUNT(*) FROM sales_history").fetchone()[0] == 720
        by_site = dict(conn.execute("SELECT location, SUM(quantity_sold) FROM sales_history GROUP BY location").fetchall())
        assert set(by_site) == {"BR-1", "BR-2"}  # the warehouse holds stock but makes no retail sales
        share = by_site["BR-1"] / (by_site["BR-1"] + by_site["BR-2"])
        assert 0.6 <= share <= 0.7, share
    finally:
        conn.close()
    client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"})
    conn = connect(main.DB_PATH)
    try:
        sites = {r[0] for r in conn.execute("SELECT DISTINCT location FROM inventory")}
        assert sites == {"WH-MAIN", "BR-1", "BR-2"}
    finally:
        conn.close()


def _real_groq_key():
    from dotenv import dotenv_values
    from backend import config
    return (dotenv_values(config.BASE_DIR / ".env").get("GROQ_API_KEY") or "").strip()


@pytest.mark.skipif(not _real_groq_key(), reason="no GROQ_API_KEY in .env (the system works without one)")
def test_real_key_gives_the_same_proposals_as_offline(client, monkeypatch):
    """Live check with the key from .env (never printed). The model is really called; whether it finishes or a step
    falls back (rate limit, timeout), the run completes with the same proposals as offline mode."""
    client.post("/api/agent/run", json={"goal_text": COMPOSITE})
    offline = proposal_signature(client)
    client.post("/api/demo/reset")
    key = _real_groq_key()
    monkeypatch.setenv("GROQ_API_KEY", key)
    monkeypatch.setenv("GROQ_MODEL", "")  # the code default (a model this key can use)
    assert client.get("/health").json()["mode"] == "llm"
    run = client.post("/api/agent/run", json={"goal_text": COMPOSITE}).json()
    assert run["mode_detail"].startswith("LLM mode (groq/")
    assert key not in json.dumps(run) and key not in client.get("/health").text
    assert proposal_signature(client) == offline


@pytest.mark.parametrize("goal,tools,intent", [
    ("Which medicines are running low at branch 1?", ["audit_inventory_files", "build_purchase_orders"], "stock"),
    ("What is about to go bad?", ["audit_inventory_files", "triage_expiry"], "expiry"),
    ("Did the cold room break overnight?", ["audit_inventory_files", "check_cold_chain"], "cold"),
    ("How fast are we selling paracetamol?", ["audit_inventory_files", "forecast_demand"], "forecast"),
    ("Check the new delivery sheet", ["audit_inventory_files"], "audit"),
    ("تحقق من مستوى المخزون في الفرع 2", ["audit_inventory_files", "build_purchase_orders"], "stock"),
    ("ما الأصناف التي ستنتهي صلاحيتها قريباً؟", ["audit_inventory_files", "triage_expiry"], "expiry"),
])
def test_offline_custom_goal_text_picks_the_tools(client, goal, tools, intent):
    run = client.post("/api/agent/run", json={"goal_text": goal}).json()
    assert run["mode"] == "offline" and tools_run(run) == tools
    plan = run["trace"][0]["message"]
    assert plan.startswith("Offline mode: matched these intents: ") and intent in plan and "keywords" in plan


def test_offline_unmatched_goal_runs_the_composite_and_says_so(client):
    run = client.post("/api/agent/run", json={"goal_text": "Please help with the pharmacy today"}).json()
    assert tools_run(run) == ["audit_inventory_files", "build_purchase_orders", "triage_expiry", "check_cold_chain"]
    assert "no intent matched the goal text, so the full composite goal was run" in run["trace"][0]["message"]
