"""The auditor never crashes on a messy JSON export: valid rows are imported, bad rows are flagged with a reason."""
import json

import pytest

NESTED = {
    "export": {
        "branch": "BR-2",
        "system": "LegacyPOS v3",
        "items": [
            {"code": "SKU-102", "product": "Ibuprofen 400mg Tablets (20s)", "lot": "J-1", "expires": "Dec 22, 2027", "quantity": "30 boxes"},
            {"item_id": "SKU-111", "title": "Salbutamol Inhaler 100mcg", "batch_no": "J-2", "expiry_date": "2027-11-30", "qty_on_hand": 12,
             "shelf": "C2", "supplier_note": "fragile"},                                                       # other key names + extra fields
            {"sku": "SKU-114", "name": "Oral Rehydration Salts (10 sachets)", "lot": "J-3", "expiry": "2027-10-31", "qty": None},   # null qty
            {"sku": "SKU-113", "name": "Vitamin C 1000mg Effervescent (20s)", "lot": "J-4", "qty": 8},                              # no expiry key
            {"sku": "SKU-119", "name": "Hydrocortisone 1% Cream 15g", "lot": "J-5", "expiry": "2027-09-30", "qty": "a few"},        # text qty
            {"product": {"code": "SKU-109", "name": "Atorvastatin 20mg Tablets (30s)"}, "lot": "J-6",
             "expiry": "20271231", "stock": "15 pcs"},                                                          # nested product object
            {"sku": "SKU-888", "name": "Unknown Syrup", "lot": "J-7", "expiry": "2027-08-31", "qty": 5},       # unknown SKU
            "not a record",                                                                                     # junk item
        ],
    }
}


def _upload(client, name, content):
    r = client.post("/api/ingest/upload", json={"filename": name, "content": content})
    assert r.status_code == 200, r.text
    return r.json()


def _reasons(client, name):
    return {f["row_number"]: f["reasons"] for f in client.get("/api/flagged-rows").json() if f["file_name"] == name}


def test_nested_messy_json_is_audited_not_rejected(client):
    res = _upload(client, "branch2_nested_export.json", json.dumps(NESTED))
    assert res["status"] == "AUDITED" and res["location"] == "BR-2"  # branch found inside the nested object
    assert (res["rows_total"], res["rows_clean"], res["rows_flagged"]) == (8, 3, 5)
    reasons = _reasons(client, "branch2_nested_export.json")
    assert "blank quantity" in reasons[3]
    assert "missing expiry date" in reasons[4]
    assert "quantity 'a few' is not a number" in reasons[5]
    assert "unknown SKU code 'SKU-888'" in reasons[7]
    assert "not an item record" in reasons[8]
    stock = {(r["sku"], r["batch"]): r["quantity"] for r in client.get("/api/inventory").json() if r["batch"].startswith("J-")}
    assert stock == {("SKU-102", "J-1"): 30, ("SKU-111", "J-2"): 12, ("SKU-109", "J-6"): 15}


@pytest.mark.parametrize("name,content,clean,flagged", [
    ("ndjson_BR1.json",
     '{"sku": "SKU-102", "lot": "N-1", "expiry": "2027-12-31", "qty": 4}\n{"sku": "SKU-102", "lot": "N-2", "qty": 4}\n', 1, 1),
    ("keyed_BR1.json",
     json.dumps({"SKU-102": {"lot": "K-1", "expiry": "2027-12-31", "qty": 3}, "SKU-106": {"lot": "K-2", "expiry": "", "qty": 3}}), 1, 1),
    ("branch1_arabic.json",
     json.dumps({"الأصناف": [{"رمز الصنف": "SKU-102", "رقم التشغيلة": "A-1", "تاريخ الانتهاء": "٢٢/١٢/٢٠٢٧", "الكمية": "٣٠ علبة"},
                             {"رمز الصنف": "SKU-106", "رقم التشغيلة": "A-2", "تاريخ الانتهاء": "", "الكمية": "٥"}]}, ensure_ascii=False), 1, 1),
    ("empty_object_BR1.json", '{"export": {"note": "nothing here"}}', 0, 1),
    ("broken_BR1.json", '{"items": [ {"sku": "SKU-102", ', 0, 1),
])
def test_other_json_shapes_never_crash(client, name, content, clean, flagged):
    res = _upload(client, name, content)
    assert (res["rows_clean"], res["rows_flagged"]) == (clean, flagged)
    assert all(r for r in _reasons(client, name).values())  # every flag has a reason


def test_rows_without_batch_are_imported_under_a_visible_marker(client):
    doc = {"items": [
        {"sku": "SKU-105", "expiry": "2028-03-31", "qty": 6},                 # no batch field at all
        {"sku": "SKU-105", "lot": "", "expiry": "2028-09-30", "qty": 4},      # blank batch, other expiry
        {"sku": "SKU-105", "lot": "", "expiry": "2028-09-30", "qty": 9},      # same marker, different qty: conflict
    ]}
    res = _upload(client, "nobatch_BR2.json", json.dumps(doc))
    assert (res["rows_clean"], res["rows_flagged"], res["rows_no_batch"]) == (1, 2, 1)
    rows = [r for r in client.get("/api/inventory").json() if r["sku"] == "SKU-105" and r["batch"].startswith("NO-BATCH")]
    assert [(r["batch"], r["location"], r["quantity"]) for r in rows] == [("NO-BATCH-20280331", "BR-2", 6)]
    assert "cannot tell which is right" in " ".join(_reasons(client, "nobatch_BR2.json").values())
