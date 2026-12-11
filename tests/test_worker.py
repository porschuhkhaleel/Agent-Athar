"""Background monitor: works without the dashboard (cold-chain escalation, inbox files, serial readings)."""
from datetime import datetime, timedelta, timezone

import pytest

from backend import config, main
from backend.db import connect
from backend.worker import Monitor, cold_chain_due, store_serial_samples
from conftest import pending


def add_breach(minutes=(0, 5, 10, 15), temps=(9.0, 10.0, 10.6, 11.2), zone="fridge"):
    start = datetime.now(timezone.utc) - timedelta(minutes=max(minutes))
    with connect(main.DB_PATH) as c:
        for m, t in zip(minutes, temps):
            c.execute("INSERT INTO sensor_readings (zone, temp_c, humidity_pct, store_status, source_mode, recorded_at, location) "
                      "VALUES (?, ?, 40, 'closed', 'simulated', ?, 'BR-1')", (zone, t, (start + timedelta(minutes=m)).isoformat()))
        c.commit()


def alarms(c):
    return c.get("/api/alarms").json()


@pytest.fixture()
def monitor():
    return Monitor(main.DB_PATH)


def test_breach_while_closed_raises_remote_alarm_without_ui(client, monitor):
    client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"})
    client.post("/api/store", json={"status": "closed"})
    add_breach()
    acts = monitor.cycle(do_serial=False, do_cold=True, do_inbox=False)
    assert acts and alarms(client)[0]["tier"] == "TIER_2_REMOTE"
    assert len(pending(client, "COLD_CHAIN_QUARANTINE")) == 1
    assert monitor.cycle(do_serial=False, do_cold=True, do_inbox=False) == []  # nothing new to do: no repeat runs


def test_unacknowledged_local_alarm_escalates_after_5_minutes(client, monitor):
    client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"})
    add_breach()
    monitor.cycle(do_serial=False, do_cold=True, do_inbox=False)
    assert alarms(client)[0]["tier"] == "TIER_1_LOCAL_BUZZER"
    with connect(main.DB_PATH) as c:
        assert cold_chain_due(c) == []  # fresh local alarm: wait for the pharmacist
        old = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(timespec="seconds")
        c.execute("UPDATE alarms SET created_at = ?", (old,))
        c.commit()
    monitor.cycle(do_serial=False, do_cold=True, do_inbox=False)
    assert alarms(client)[0]["tier"] == "TIER_2_REMOTE"


def test_door_blip_triggers_nothing(client, monitor):
    add_breach(minutes=(0,), temps=(10.5,))
    assert monitor.cycle(do_serial=False, do_cold=True, do_inbox=False) == []
    assert alarms(client) == []


def test_file_dropped_in_inbox_runs_the_agent(client, monitor, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "INBOX_DIR", tmp_path)
    assert monitor.cycle(do_serial=False, do_cold=False, do_inbox=True) == []
    (tmp_path / "br2_stocktake.csv").write_text(
        "sku,name,batch,expiry,qty,branch\nATH-1002,Ibuprofen 400mg Tablets (20s),IN-01,2028-01-31,30,BR-2\n", encoding="utf-8")
    acts = monitor.cycle(do_serial=False, do_cold=False, do_inbox=True)
    assert acts and acts[0].startswith("inbox file")
    files = {f["file_name"] for f in client.get("/api/ingest/files").json()}
    assert "br2_stocktake.csv" in files and pending(client)  # composite goal ran and proposed actions
    assert monitor.cycle(do_serial=False, do_cold=False, do_inbox=True) == []  # same file is not re-run


def test_serial_samples_are_validated(client):
    with connect(main.DB_PATH) as c:
        n = store_serial_samples(c, [{"zone": "fridge", "temp_c": 5.2, "humidity_pct": 41},
                                     {"zone": "fridge", "temp_c": 999}, {"zone": "freezer", "temp_c": 3},
                                     {"temp_c": "nan?"}, {"zone": "room", "temp_c": 22.1}])
        c.commit()
    assert n == 2


def test_inbox_file_already_audited_by_another_run_still_gets_a_full_run(client, monitor, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "INBOX_DIR", tmp_path)
    (tmp_path / "late_export.csv").write_text(
        "sku,name,batch,expiry,qty,branch\nATH-1002,Ibuprofen 400mg Tablets (20s),IN-02,2028-01-31,30,BR-2\n", encoding="utf-8")
    client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"})  # e.g. a cold-chain run audited it first
    acts = monitor.cycle(do_serial=False, do_cold=False, do_inbox=True)
    assert acts and "late_export.csv" in acts[0]
