import pytest

from backend import extraction
from backend.db import connect
from conftest import make_pdf


@pytest.fixture
def shared(app, client, second_client):
    workspace = client.post("/api/workspaces", json={"name": "Shared"}).json()["id"]
    invite = client.post(f"/api/workspaces/{workspace}/invites", json={"email": "b@example.org"}).json()
    accepted = second_client.post("/api/invites/accept", json={"token": invite["token"]}).json()
    headers = {"X-Workspace-ID": workspace}
    result = client.post("/api/documents", headers=headers,
                         files={"file": ("shared.pdf", make_pdf(["Gemeinsame Stromabrechnung 2025 Gesamtkosten 100 Euro."]), "application/pdf")})
    assert result.status_code == 200
    return workspace, accepted["user"]["id"], headers, result.json()


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/documents/{doc}/versions"),
    ("GET", "/api/versions/{version}/file"),
    ("GET", "/api/versions/{version}/pages/1"),
    ("GET", "/api/versions/{version}/pages/1/image"),
    ("POST", "/api/versions/{version}/reindex"),
])
def test_all_source_routes_enforce_workspace_and_revocation(client, second_client, shared, method, path):
    workspace, member, headers, result = shared
    url = path.format(doc=result["document"]["id"], version=result["version"]["id"])
    # Even the document creator cannot access it in their other workspace.
    assert client.request(method, url).status_code == 404
    assert second_client.request(method, url, headers=headers).status_code == 200
    assert client.delete(f"/api/workspaces/{workspace}/members/{member}").status_code == 200
    assert second_client.request(method, url, headers=headers).status_code == 404
    assert second_client.request(method, url + f"?workspace_id={workspace}").status_code == 404


def test_version_and_conversation_cannot_cross_workspaces(client, second_client, shared):
    workspace, member, headers, result = shared
    attempt = client.post("/api/documents", data={"document_id": result["document"]["id"]},
                          files={"file": ("v2.pdf", make_pdf(["Neue Version mit genug Text hier"]), "application/pdf")})
    assert attempt.status_code == 404
    chat = client.post("/api/chat", headers=headers, json={"question": "Stromkosten?"}).json()
    cid = chat["conversation_id"]
    for who, scope in ((client, {}), (second_client, headers)):
        assert who.get(f"/api/conversations/{cid}/messages", headers=scope).status_code == 404
        assert who.post("/api/chat", headers=scope, json={"question": "Weiter?", "conversation_id": cid}).status_code == 404


def test_membership_revoked_while_answer_runs_returns_no_answer(app, client, second_client, shared, fake_rag):
    workspace, member, headers, result = shared

    def answer(conn, scope, *args):
        assert scope == workspace
        other = connect(app.state.settings.database_url)
        other.execute("DELETE FROM workspace_members WHERE workspace_id=? AND user_id=?", (workspace, member))
        other.close()
        return {"answer": "Private Antwort", "citations": [], "warnings": []}

    fake_rag.answer_question = answer
    response = second_client.post("/api/chat", headers=headers, json={"question": "Stromkosten?"})
    assert response.status_code == 404
    assert "Private Antwort" not in response.text
    db = connect(app.state.settings.database_url)
    assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    db.close()


def test_membership_revoked_during_extraction_does_not_save(app, client, second_client, shared, monkeypatch):
    workspace, member, headers, result = shared
    original = extraction.prepare
    before = set(app.state.settings.uploads_dir.iterdir())

    def prepare(data):
        extracted = original(data)
        other = connect(app.state.settings.database_url)
        other.execute("DELETE FROM workspace_members WHERE workspace_id=? AND user_id=?", (workspace, member))
        other.close()
        return extracted

    monkeypatch.setattr(extraction, "prepare", prepare)
    response = second_client.post("/api/documents", headers=headers,
                                  files={"file": ("a.pdf", make_pdf(["Nicht mehr speichern nach Mitgliedschaftsentzug"]), "application/pdf")})
    assert response.status_code == 404
    assert set(app.state.settings.uploads_dir.iterdir()) == before
    assert len(client.get("/api/documents", headers=headers).json()) == 1
