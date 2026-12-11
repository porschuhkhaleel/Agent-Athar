"""File audit: planted messy exports, unseen sample files, and the date/quantity parsers."""
from datetime import date
from pathlib import Path

import pytest

from backend import config
from backend.ingest import parse_date, parse_quantity

SAMPLES = Path(config.SAMPLES_DIR)


def test_planted_files_flag_every_problem(client):
    run = client.post("/api/agent/run", json={"goal_text": "Audit the new inventory files"}).json()
    files = {f["file"]: f for f in next(s for s in run["trace"] if s.get("tool") == "audit_inventory_files")["result"]["new_files_audited"]}
    assert files["branch1_raw_export.csv"]["rows_flagged"] == 7
    assert files["branch2_raw_export.json"]["rows_flagged"] == 6
    assert files["inventory.csv"]["rows_flagged"] == 0
    # Phase 1 proposal sizes: 12 messy rows per branch file, 90 clean inventory rows.
    assert [files[n]["rows_total"] for n in ("branch1_raw_export.csv", "branch2_raw_export.json", "inventory.csv")] == [12, 12, 90]
    reasons = " | ".join(r["reasons"] for r in client.get("/api/flagged-rows").json())
    for expected in ["blank quantity", "missing expiry date", "ambiguous date", "unknown SKU code", "has changed",
                     "negative quantity", "unknown quantity unit", "invalid calendar date", "already expired", "duplicate"]:
        assert expected in reasons, expected


def test_reaudit_is_idempotent(client):
    client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"})
    n = len(client.get("/api/flagged-rows").json())
    run = client.post("/api/agent/run", json={"goal_text": "Audit the inventory files"}).json()
    assert next(s for s in run["trace"] if s.get("tool") == "audit_inventory_files")["result"]["new_files_audited"] == []
    assert len(client.get("/api/flagged-rows").json()) == n


@pytest.mark.parametrize("name,total,clean", [("sample_stocktake_semicolon.csv", 9, 0), ("sample_transfer_feed.json", 7, 1)])
def test_unseen_files_flag_instead_of_guessing(client, name, total, clean):
    content = (SAMPLES / name).read_text(encoding="utf-8")
    r = client.post("/api/ingest/upload", json={"filename": name, "content": content})
    assert r.status_code == 200
    res = r.json()
    assert (res["rows_total"], res["rows_clean"], res["rows_flagged"]) == (total, clean, total - clean)
    assert res["ignored_columns"]  # extra columns are reported, not silently used


def test_garbage_upload_does_not_crash(client):
    r = client.post("/api/ingest/upload", json={"filename": "weird.csv", "content": "\x00\x01 not a table at all"})
    assert r.status_code == 200
    assert r.json()["rows_clean"] == 0


@pytest.mark.parametrize("raw,expected", [
    ("2027-03-31", date(2027, 3, 31)), ("Dec 22, 2026", date(2026, 12, 22)), ("30-Nov-2027", date(2027, 11, 30)),
    ("25/12/2027", date(2027, 12, 25)), ("06/2027", date(2027, 6, 30)), ("2027.09.30", date(2027, 9, 30)),
])
def test_parse_date_ok(raw, expected):
    assert parse_date(raw) == (expected, None)


@pytest.mark.parametrize("raw", ["03/04/2027", "31/02/2027", "", "soon", "2027-13-01"])
def test_parse_date_refuses_to_guess(raw):
    d, reason = parse_date(raw)
    assert d is None and reason


@pytest.mark.parametrize("raw,expected", [("30", 30), ("30 boxes", 30), (" 12 units ", 12)])
def test_parse_quantity_ok(raw, expected):
    assert parse_quantity(raw)[0] == expected


@pytest.mark.parametrize("raw", ["", "-3", "about 30", "12 cartons", "1.5"])
def test_parse_quantity_flags(raw):
    q, reason = parse_quantity(raw)
    assert q is None and reason


def test_pipe_delimited_file_with_junk_row(client):
    content = ("Item No|Drug Label|LOT|Use By|Packs|Cost/Pack|Branch\n"
               "SKU-102|Ibuprofen 400mg Tablets (20s)|P-01|2027/10/31|40|1.80|BR-1\n"
               ",,,,,,\n")
    res = client.post("/api/ingest/upload", json={"filename": "pipe_export.txt", "content": content}).json()
    assert res["rows_clean"] == 1 and res["rows_flagged"] == 1


@pytest.mark.parametrize("name,total,clean,expected", [
    ("wh_main_stocktake_ar.csv", 13, 3, ["blank quantity", "quantity 'خمسة' is not a number", "with a different quantity",
                                         "unknown SKU code 'SKU-1O8'", "missing batch number", "ambiguous date",
                                         "negative quantity", "missing SKU code", "unknown location 'BR-9'"]),
    ("br1_delivery_note.tsv", 11, 4, ["unrecognised date format '1st of June 2028'", "unknown quantity unit 'dozen'",
                                      "not a whole number", "missing SKU code", "more values than the header", "already expired"]),
    ("br2_pos_dump.json", 12, 3, ["invalid calendar date '2028-02-30'", "unrecognised date format '47000'",
                                  "quantity 'ten' is not a number", "blank quantity", "missing expiry date", "exact duplicate",
                                  "unknown location 'BR-9'", "in the catalog but the file says", "not an item record"]),
])
def test_new_sample_shapes_import_valid_rows_and_flag_the_rest(client, name, total, clean, expected):
    content = (SAMPLES / name).read_text(encoding="utf-8")
    res = client.post("/api/ingest/upload", json={"filename": name, "content": content}).json()
    assert (res["status"], res["rows_total"], res["rows_clean"], res["rows_flagged"]) == ("AUDITED", total, clean, total - clean)
    reasons = " | ".join(f["reasons"] for f in client.get("/api/flagged-rows").json() if f["file_name"] == name)
    for e in expected:
        assert e in reasons, e
