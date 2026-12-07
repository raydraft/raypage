import json

import pytest

from backend import document_lifecycle as lifecycle, title_suggestions as ts
from backend.db import connect
from conftest import make_pdf, upload


def result(sender=None, kind=None, date=None):
    return json.dumps({key: {"value": val, "quote": val} if val else None for key, val in (
        ("sender", sender), ("document_type", kind), ("date_or_period", date))})


@pytest.fixture
def doc(client):
    return upload(client, make_pdf([
        "Stadtwerke Musterstadt\nStromabrechnung\nAbrechnungszeitraum 01.01.2025 - 31.12.2025",
        "Werkstatt Beispiel\nRechnung\nDatum 04.03.2026\nZahlbar bis 20.03.2026",
    ]), "stapel.pdf").json()


def suggest(client, doc, pages=None, **kwargs):
    return client.post(f"/api/versions/{doc['version']['id']}/title-suggestion",
                       json={"pages": [1] if pages is None else pages}, **kwargs)


def test_provider_gets_only_selected_group_and_uses_existing_chat_model(client, doc, fake_rag):
    calls = []
    def post(endpoint, payload):
        calls.append((endpoint, payload))
        return {"choices": [{"message": {"content": result("Stadtwerke Musterstadt", "Stromabrechnung", "01.01.2025 - 31.12.2025")}}]}
    fake_rag._post = post
    response = suggest(client, doc)
    assert response.status_code == 200
    assert response.json()["title"] == "Stadtwerke Musterstadt · Stromabrechnung · 01.01.2025 - 31.12.2025"
    assert response.json()["fields"] == {"sender": "Stadtwerke Musterstadt", "designation": "Stromabrechnung",
                                          "document_date": "01.01.2025 - 31.12.2025"}
    assert response.headers["cache-control"] == "no-store"
    endpoint, payload = calls[0]
    assert endpoint == "/chat/completions" and payload["model"] == "chat-x"
    sent = json.loads(payload["messages"][1]["content"])["document_text"]
    assert "Stadtwerke" in sent and "Werkstatt" not in sent and "20.03.2026" not in sent
    assert "conversation_context" not in payload["messages"][1]["content"]
    assert fake_rag.calls["answer"] == []


def test_missing_fields_omitted_and_unsupported_values_rejected():
    text = "Stadtwerke Musterstadt\nStromabrechnung für das Jahr 2025"
    assert ts.parse_title(result(None, "Stromabrechnung", None), text) == "Stromabrechnung"
    assert ts.parse_title(result("Geheimer Absender", "Stromabrechnung", "2026"), text) == "Stromabrechnung"
    assert ts.parse_title(result(None, None, "2025"), "Rechnungsnummer 120250") is None
    assert ts.parse_title(result("Stadtwerke Musterstadt", None, None), text) == "Stadtwerke Musterstadt"
    assert ts.parse_title(result(None, None, None), text) is None


@pytest.mark.parametrize("content", ["not json", "[]", "null", '{"sender":42}', '{"sender":{"value":"x","quote":[]}}'])
def test_invalid_model_output_is_not_used(content):
    assert ts.parse_title(content, "x") is None


def test_title_length_and_normalized_evidence():
    assert ts.parse_title(result("A" * 76, "Rechnung", None), "A" * 76 + " Rechnung") == "Rechnung"
    assert ts.parse_title(result("Stadtwerke Musterstadt", "Rechnung", None), "STADTWERKE\n  MUSTERSTADT\nRechnung") == "Stadtwerke Musterstadt · Rechnung"


def test_date_evidence_cannot_drop_digits_or_borrow_them_from_elsewhere():
    content = json.dumps({"date_or_period": {"value": "1.02.2025", "quote": "Dokumentdatum 11.02.2025"}})
    assert ts.parse_title(content, "Dokumentdatum 11.02.2025; Position 1") is None
    assert ts.parse_title(result(None, None, "2025"), "Rechnungsnummer 120250; Datum unbekannt") is None
    assert ts.parse_title(result(None, None, "11.02.2025"), "Dokumentdatum 11.02.2025") == "11.02.2025"


def test_failure_keeps_archive_unchanged_and_does_not_expose_provider_error(client, doc, fake_rag):
    def fail(*args):
        raise RuntimeError("Authorization: secret-key raw response")
    fake_rag._post = fail
    before = client.get("/api/documents").json()
    response = suggest(client, doc)
    assert response.status_code == 200
    assert response.json()["title"] is None and response.json()["warning"]
    assert "secret-key" not in response.text
    assert client.get("/api/documents").json() == before
    assert client.get("/api/documents?trashed=true").json() == []


def test_other_workspace_and_user_never_reach_model(client, second_client, doc, monkeypatch):
    def forbidden(text):
        pytest.fail("Unauthorised document text reached inference")
    monkeypatch.setattr(ts, "generate_fields", forbidden)
    other = client.post("/api/workspaces", json={"name": "Andere Ablage"}).json()["id"]
    assert suggest(client, doc, headers={"X-Workspace-ID": other}).status_code == 404
    assert suggest(second_client, doc).status_code == 404


@pytest.mark.parametrize("pages", [[], [0], [3], [1, 1], [2, 1], [True], ["1"], [1.5], list(range(101))])
def test_invalid_pages_rejected_before_provider(client, doc, pages, monkeypatch):
    monkeypatch.setattr(ts, "generate_fields", lambda text: pytest.fail("Invalid plan reached provider"))
    assert suggest(client, doc, pages).status_code == 422


def test_rechecks_membership_after_provider(client, app, doc, monkeypatch):
    def revoke(text):
        c = connect(app.state.settings.database_url)
        c.execute("DELETE FROM workspace_members")
        c.close()
        return {"designation": "Privater Titel"}
    monkeypatch.setattr(ts, "generate_fields", revoke)
    response = suggest(client, doc)
    assert response.status_code == 404 and "Privater Titel" not in response.text


def test_trash_restore_without_text_change_keeps_suggestion_valid(client, app, doc, monkeypatch):
    def changed(text):
        c = connect(app.state.settings.database_url)
        try:
            d = c.execute("SELECT id,workspace_id,user_id FROM documents").fetchone()
            lifecycle.trash_document(c, d["workspace_id"], d["user_id"], d["id"])
            lifecycle.restore_document(c, d["workspace_id"], d["user_id"], d["id"])
        finally:
            c.close()
        return {"designation": "Veralteter Titel"}
    monkeypatch.setattr(ts, "generate_fields", changed)
    assert suggest(client, doc).status_code == 200


def test_old_version_and_trash_cannot_be_used(client, doc, monkeypatch):
    monkeypatch.setattr(ts, "generate_fields", lambda text: pytest.fail("Inactive source reached provider"))
    new = upload(client, make_pdf(["Aktuelle neue Fassung mit Text"]), document_id=doc["document"]["id"]).json()
    assert suggest(client, doc).status_code == 409
    client.post(f"/api/documents/{doc['document']['id']}/trash")
    assert suggest(client, new).status_code == 409


def test_excerpt_is_bounded_and_empty_text_skips_provider(client, app, doc, monkeypatch):
    c = connect(app.state.settings.database_url)
    c.execute("UPDATE chunks SET text=? WHERE version_id=?", ("x" * 20000, doc["version"]["id"]))
    c.close()
    seen = []
    monkeypatch.setattr(ts, "generate_fields", lambda text: seen.append(text))
    assert suggest(client, doc, [1, 2]).status_code == 200
    assert len(seen) == 1 and len(seen[0]) <= ts.MAX_TEXT
    c = connect(app.state.settings.database_url)
    c.execute("DELETE FROM chunks WHERE version_id=?", (doc["version"]["id"],))
    c.close()
    assert suggest(client, doc).json()["title"] is None
    assert len(seen) == 1
