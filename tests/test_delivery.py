"""PDF delivery: in-app (always) and Discord (when configured), from one PDF generated once on approval.

Only the outgoing Discord HTTP request is replaced by a recorder; PDF generation, the database and the
in-app download endpoint run for real.
"""
import json
from pathlib import Path

import httpx
import pytest

from backend import notifier
from conftest import pending

FAKE_WEBHOOK = "https://discord.com/api/webhooks/123456/fake-token-for-tests"


class DiscordRecorder:
    def __init__(self, responses=None, error=None):
        self.calls, self.responses, self.error = [], list(responses or [200]), error

    def __call__(self, url, **kw):
        self.calls.append({"url": url, **kw})
        if self.error:
            raise self.error
        code = self.responses.pop(0) if self.responses else 200
        body = {"retry_after": 0.01, "message": "rate limited"} if code == 429 else {"id": "1"}
        return httpx.Response(code, json=body, request=httpx.Request("POST", url))


@pytest.fixture()
def discord(monkeypatch):
    rec = DiscordRecorder()
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", FAKE_WEBHOOK)
    monkeypatch.setattr(notifier.httpx, "post", rec)
    monkeypatch.setattr(notifier.time, "sleep", lambda s: None)
    return rec


def _po(client):
    client.post("/api/agent/run", json={"goal_text": "Prevent stockouts"})
    return pending(client, "PURCHASE_ORDER")[0]


def test_approve_creates_one_pdf_served_in_app_and_posted_to_discord_once(client, discord):
    po = _po(client)
    assert discord.calls == []  # proposals waiting: nothing sent yet
    r = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"})
    assert r.status_code == 200
    res = r.json()
    doc = res["document"]
    assert res["status"] == "APPROVED" and doc["type"] == "PURCHASE_ORDER" and doc["id"].startswith("PO-")
    pdf = Path(doc["path"])
    assert pdf.is_file() and pdf.read_bytes()[:4] == b"%PDF"
    # Channel A: in-app (both URLs serve the same file)
    for url in (f"/api/approvals/{po['id']}/pdf", doc["download_url"]):
        got = client.get(url)
        assert got.status_code == 200 and got.headers["content-type"] == "application/pdf"
        assert got.content == pdf.read_bytes()
    # Channel B: Discord, exactly one call, the same file attached
    assert res["discord"]["status"] == "SENT" and res["discord"]["http_status"] == 200
    assert len(discord.calls) == 1
    (field, (name, content, mime)), = discord.calls[0]["files"]
    assert name == pdf.name and content == pdf.read_bytes() and mime == "application/pdf"
    msg = json.loads(discord.calls[0]["data"]["payload_json"])["content"]
    assert doc["id"] in msg and "JOD" in msg and "(Amman)" in msg
    # The webhook URL is a secret: not in any API response
    assert FAKE_WEBHOOK not in r.text and "fake-token" not in client.get("/api/approvals").text
    assert "fake-token" not in client.get("/health").text and "fake-token" not in client.get("/api/audit-log").text
    # Generated once
    assert len([d for d in client.get("/api/documents").json() if d["approval_id"] == po["id"]]) == 1


def test_reject_and_second_approve_send_nothing(client, discord):
    po = _po(client)
    other = pending(client, "PURCHASE_ORDER")[1]
    r = client.post(f"/api/approvals/{other['id']}/decision", json={"decision": "REJECT"})
    assert r.json()["status"] == "REJECTED" and discord.calls == []
    assert client.get(f"/api/approvals/{other['id']}/pdf").status_code == 404
    client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"})
    assert len(discord.calls) == 1
    again = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"})
    assert again.status_code == 409 and len(discord.calls) == 1


def test_edit_approves_with_edited_payload_and_sends_once(client, discord):
    po = _po(client)
    payload = json.loads(po["payload_json"]) if isinstance(po.get("payload_json"), str) else po["payload"]
    r = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "EDIT", "edited_payload": payload})
    assert r.status_code == 200 and r.json()["edited"] is True and len(discord.calls) == 1


def test_in_app_works_when_discord_not_configured(client, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "")
    po = _po(client)
    res = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"}).json()
    assert res["status"] == "APPROVED" and res["discord"]["status"] == "NOT_CONFIGURED"
    assert res["discord"]["label"] == "Not configured"
    assert client.get(f"/api/approvals/{po['id']}/pdf").status_code == 200


def test_in_app_works_when_discord_fails_and_reason_hides_the_url(client, monkeypatch):
    rec = DiscordRecorder(error=httpx.ConnectError(f"cannot reach {FAKE_WEBHOOK}"))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", FAKE_WEBHOOK)
    monkeypatch.setattr(notifier.httpx, "post", rec)
    po = _po(client)
    r = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"})
    res = r.json()
    assert res["status"] == "APPROVED" and res["discord"]["status"] == "FAILED"
    assert res["discord"]["label"].startswith("Failed: ConnectError")
    assert "fake-token" not in r.text
    assert client.get(f"/api/approvals/{po['id']}/pdf").status_code == 200


def test_discord_429_waits_and_retries_once(client, discord):
    discord.responses = [429, 200]
    po = _po(client)
    res = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"}).json()
    assert res["discord"]["status"] == "SENT" and len(discord.calls) == 2


def test_oversized_pdf_is_not_sent(client, discord, monkeypatch):
    monkeypatch.setattr(notifier, "DISCORD_MAX_FILE_BYTES", 100)
    po = _po(client)
    res = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE"}).json()
    assert res["discord"]["status"] == "FAILED" and "limit" in res["discord"]["reason"] and discord.calls == []
    assert client.get(f"/api/approvals/{po['id']}/pdf").status_code == 200


def _petra(client):
    client.post("/api/agent/run", json={"goal_text": "Prevent stockouts"})
    return next(a for a in pending(client, "PURCHASE_ORDER") if a["payload"]["supplier"] == "Petra MedTrade")


def _shrunk(po):
    return dict(po["payload"], items=[dict(po["payload"]["items"][0], proposed_qty=1)])  # 4.50 JOD vs 60 JOD minimum


def test_order_below_supplier_minimum_is_blocked(client, discord):
    po = _petra(client)
    r = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "EDIT", "edited_payload": _shrunk(po)})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "BELOW_SUPPLIER_MINIMUM" and detail["shortfalls"][0]["shortfall_jod"] == 55.5
    assert "still pending; nothing was generated or sent" in detail["message"]
    assert next(a for a in client.get("/api/approvals").json() if a["id"] == po["id"])["status"] == "PENDING_APPROVAL"
    assert discord.calls == [] and client.get(f"/api/approvals/{po['id']}/pdf").status_code == 404
    assert any(e["event_type"] == "APPROVAL_BLOCKED_BELOW_MINIMUM" for e in client.get("/api/audit-log").json())


def _approve_below_minimum_with_override(client):
    po = _petra(client)
    r = client.post(f"/api/approvals/{po['id']}/decision",
                    json={"decision": "EDIT", "edited_payload": _shrunk(po), "override_minimum": True})
    assert r.status_code == 200
    return r.json()


def test_below_minimum_override_is_explicit_and_logged(client, discord):
    res = _approve_below_minimum_with_override(client)
    assert res["status"] == "APPROVED" and res["below_minimum_override"] is True and len(discord.calls) == 1
    logged = [e for e in client.get("/api/audit-log").json() if e["event_type"] == "APPROVAL_APPROVED"]
    assert logged and logged[0]["details"]["below_minimum_override"] is True


def test_below_minimum_override_is_printed_on_the_pdf(client, discord):
    pymupdf = pytest.importorskip("pymupdf")  # optional, used only to read PDF text
    res = _approve_below_minimum_with_override(client)
    text = " ".join(" ".join(pg.get_text() for pg in pymupdf.open(res["document"]["path"])).split())
    assert "NOT met (short by 55.50 JOD)" in text and "pharmacist override" in text
    assert "Edited by the pharmacist" in text  # the agent's original reasoning is not presented as describing the edit


def test_override_flag_changes_nothing_when_the_minimum_is_met(client, discord):
    po = _petra(client)
    res = client.post(f"/api/approvals/{po['id']}/decision", json={"decision": "APPROVE", "override_minimum": True}).json()
    assert res["status"] == "APPROVED" and res["below_minimum_override"] is False
