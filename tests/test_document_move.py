"""Moving documents between workspaces: permissions, isolation of the source, duplicates and bookkeeping."""
from contextlib import closing
import json

from backend import rag as real_rag
from backend.db import connect
from backend.security import new_id, now_iso
from conftest import make_pdf, upload
from test_rbac import change, shared


def mk(client, title, text, headers=None):
    """text may be finished PDF bytes, to upload exactly the same file twice."""
    data = text if isinstance(text, bytes) else make_pdf([text])
    response = client.post("/api/documents", headers=headers or {}, data={"title": title},
                           files={"file": ("a.pdf", data, "application/octet-stream")})
    assert response.status_code == 200, response.text
    return response.json()


def move(client, target, documents, source=None):
    return client.post("/api/documents/move", headers={"X-Workspace-ID": source} if source else {},
                       json={"target_workspace_id": target, "document_ids": documents})


def titles(client, workspace=None, **query):
    headers = {"X-Workspace-ID": workspace} if workspace else {}
    return sorted(item["title"] for item in client.get("/api/documents", headers=headers, params=query).json())


def test_move_takes_all_versions_and_leaves_nothing_usable_in_the_source(client, app):
    home = client.get("/api/workspaces").json()[0]["id"]
    payroll = client.post("/api/workspaces", json={"name": "Payroll"}).json()["id"]
    created = mk(client, "Lohn", "Lohnabrechnung Januar Gesamtbetrag 100 Euro")
    doc, first = created["document"]["id"], created["version"]["id"]
    second = upload(client, make_pdf(["Lohnabrechnung Januar korrigiert"]), "b.pdf", document_id=doc).json()["version"]["id"]
    mk(client, "Strom", "Stromrechnung 2025")
    conversation = client.post("/api/chat", json={"question": "Wie hoch?"}).json()["conversation_id"]
    messages = f"/api/conversations/{conversation}/messages"
    assert client.get(messages).json()[1]["citations"][0]["document_id"] == doc
    with closing(connect(app.state.settings.database_url)) as conn:
        revisions = dict(conn.execute("SELECT id,archive_revision FROM workspaces").fetchall())
        files = sorted(path.name for path in app.state.settings.uploads_dir.iterdir())

        assert move(client, payroll, [doc]).json() == {"moved": [doc], "skipped": []}
        assert titles(client) == ["Strom"] and titles(client, payroll) == ["Lohn"]
        target = {"X-Workspace-ID": payroll}
        assert [item["id"] for item in client.get(f"/api/documents/{doc}/versions", headers=target).json()] == [second, first]
        for version in (first, second):
            assert client.get(f"/api/versions/{version}/file", headers=target).status_code == 200
            assert client.get(f"/api/versions/{version}/file").status_code == 404
            assert client.get(f"/api/versions/{version}/pages/1").status_code == 404
        assert client.get(f"/api/documents/{doc}/versions").status_code == 404
        assert client.post(f"/api/documents/{doc}/trash").status_code == 404
        assert sorted(path.name for path in app.state.settings.uploads_dir.iterdir()) == files

        # The answer text stays; quote and marks of the moved source are gone, as after a permanent deletion.
        answer = client.get(messages).json()[1]
        citation = answer["citations"][0]
        assert answer["content"] == "Antwort [1]" and citation["source_status"] == "deleted"
        assert citation["quote"] == "" and citation["boxes"] == []
        conn.execute("UPDATE chunks SET embedding='[1.0,0.0]'")
        for history in (False, True):
            assert not [row for row in real_rag._retrieve(conn, home, "Lohnabrechnung Gesamtbetrag", history, [])[0]
                        if row["document_id"] == doc]
            assert real_rag._retrieve(conn, payroll, "Lohnabrechnung Gesamtbetrag", history, [])[0]
        after = dict(conn.execute("SELECT id,archive_revision FROM workspaces").fetchall())
        assert after[home] == revisions[home] + 1 and after[payroll] == revisions[payroll] + 1

    events = lambda workspace: [(item["action"], item["document_title"]) for item in client.get(
        f"/api/workspaces/{workspace}/events", params={"action": "document.moved_out" if workspace == home else "document.moved_in"}).json()["items"]]
    assert events(home) == [("document.moved_out", None)] and events(payroll) == [("document.moved_in", "Lohn")]
    # Moving back works the same way, because the account owns both workspaces.
    assert move(client, home, [doc], source=payroll).json()["moved"] == [doc]
    assert titles(client) == ["Lohn", "Strom"] and titles(client, payroll) == []


def test_move_needs_ownership_of_the_source_and_write_access_to_the_target(client, second_client):
    home = client.get("/api/workspaces").json()[0]["id"]
    team, member = shared(client, second_client, "viewer")
    foreign = [item["id"] for item in second_client.get("/api/workspaces").json() if item["id"] != team][0]
    in_team = mk(client, "Team", "Ein Teamdokument", {"X-Workspace-ID": team})["document"]["id"]
    private = mk(second_client, "Privat", "Ein privates Dokument", {"X-Workspace-ID": foreign})["document"]["id"]
    own = mk(client, "Eigenes", "Ein eigenes Dokument")["document"]["id"]

    # Readers and editors of the source may not move; a reader of the target may not move into it.
    assert move(second_client, foreign, [in_team], source=team).status_code == 403
    assert move(second_client, team, [private], source=foreign).status_code == 403
    assert change(client, team, member, "member").status_code == 200
    assert move(second_client, foreign, [in_team], source=team).status_code == 403
    assert move(second_client, team, [private], source=foreign).json()["moved"] == [private]
    # A workspace the account does not belong to is indistinguishable from a missing one.
    for target in (foreign, new_id(), home):
        assert move(client, target, [own]).status_code == 404
    assert move(client, team, [own], source=foreign).status_code == 404
    assert move(client, team, ["not-an-id"]).status_code == 404
    assert move(client, team, []).status_code == 422
    assert titles(client) == ["Eigenes"] and titles(client, team) == ["Privat", "Team"]
    # Documents of another workspace are reported as missing, without their title.
    assert move(client, team, [private, own], source=home).json() == {
        "moved": [own], "skipped": [{"id": private, "title": None, "reason": "missing"}]}


def test_bulk_move_skips_duplicates_trashed_and_busy_documents(client, app):
    payroll = client.post("/api/workspaces", json={"name": "Payroll"}).json()["id"]
    target = {"X-Workspace-ID": payroll}
    first, second = make_pdf(["Dokument A"]), make_pdf(["Dokument B"])
    plain = mk(client, "A", first)["document"]["id"]
    same = mk(client, "B", second)["document"]["id"]
    mk(client, "B im Ziel", second, target)
    twin = mk(client, "A Kopie", first)["document"]["id"]  # Same bytes as a document moved in the same request.
    trashed = mk(client, "C", "Dokument C")["document"]["id"]
    busy = mk(client, "D", "Dokument D")["document"]["id"]
    capturing = mk(client, "E", "Dokument E")
    assert client.post(f"/api/documents/{trashed}/trash").status_code == 200
    with closing(connect(app.state.settings.database_url)) as conn:
        user = conn.execute("SELECT id FROM users").fetchone()[0]
        home = conn.execute("SELECT workspace_id FROM documents WHERE id=?", (plain,)).fetchone()[0]
        conn.execute("INSERT INTO upload_jobs(id,workspace_id,user_id,filename,target_document_id,status,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,'queued',?,?)", (new_id(), home, user, "neu.pdf", busy, now_iso(), now_iso()))
        capture = new_id()
        conn.execute("INSERT INTO scan_imports(id,workspace_id,source_version_id,plan,created_at) VALUES(?,?,?,?,?)",
                     (capture, home, capturing["version"]["id"], json.dumps({"groups": [[1]], "excluded": []}), now_iso()))
        conn.execute("INSERT INTO scan_items(id,import_id,position,pages) VALUES(?,?,1,'[1]')", (new_id(), capture))

        selection = [plain, same, twin, trashed, busy, capturing["document"]["id"], plain]
        result = move(client, payroll, selection).json()
        assert result["moved"] == [plain]
        assert [(item["title"], item["reason"]) for item in result["skipped"]] == [
            ("B", "duplicate"), ("A Kopie", "duplicate"), ("C", "trashed"), ("D", "busy"), ("E", "busy")]
        assert titles(client) == ["A Kopie", "B", "D", "E"] and titles(client, payroll) == ["A", "B im Ziel"]
        assert titles(client, trashed="true") == ["C"]

        # A finished capture moves with its scan; links to documents left behind are cut.
        conn.execute("UPDATE scan_items SET saved_at=?,document_id=? WHERE import_id=?", (now_iso(), capturing["document"]["id"], capture))
        conn.execute("INSERT INTO scan_items(id,import_id,position,pages,saved_at,document_id) VALUES(?,?,2,'[1]',?,?)",
                     (new_id(), capture, now_iso(), same))
        assert move(client, payroll, [capturing["document"]["id"]]).json()["moved"] == [capturing["document"]["id"]]
        assert conn.execute("SELECT workspace_id FROM scan_imports WHERE id=?", (capture,)).fetchone()[0] == payroll
        assert [row[0] for row in conn.execute("SELECT document_id FROM scan_items WHERE import_id=? ORDER BY position",
                                               (capture,))] == [capturing["document"]["id"], None]
        version = capturing["version"]["id"]
        assert client.get(f"/api/versions/{version}/scan-import", headers=target).json()["complete"] is True
        assert client.get(f"/api/versions/{version}/scan-import").status_code == 404


def test_moved_inbox_document_is_not_imported_again(client, app, tmp_path, monkeypatch):
    from backend import inbox
    folder = (tmp_path / "scanner").resolve()
    folder.mkdir()
    config = tmp_path / "inboxes.json"
    config.write_text(json.dumps({"scanner": {"path": str(folder), "label": "Scanner", "owner_email": "a@example.org"}}))
    monkeypatch.setenv("INBOX_CONFIG_FILE", str(config))
    home = client.get("/api/workspaces").json()[0]["id"]
    payroll = client.post("/api/workspaces", json={"name": "Payroll"}).json()["id"]
    assert client.put(f"/api/workspaces/{home}/inbox", json={"source_id": "scanner"}).status_code == 200
    (folder / "lohn.pdf").write_bytes(make_pdf(["Lohnabrechnung aus dem Scanner"]))
    with closing(connect(app.state.settings.database_url)) as conn:
        monitor = inbox.Monitor(app.state.settings)
        monitor.tick(conn, 0)
        monitor.tick(conn, 30)
        assert app.state.upload_worker.process_next(conn)
        doc = conn.execute("SELECT result_document_id FROM upload_jobs WHERE status='done'").fetchone()[0]
        assert move(client, payroll, [doc]).json()["moved"] == [doc]
        monitor = inbox.Monitor(app.state.settings)  # As after a restart: nothing is remembered in memory.
        monitor.tick(conn, 60)
        monitor.tick(conn, 90)
        assert conn.execute("SELECT COUNT(*) FROM upload_jobs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM inbox_receipts WHERE workspace_id=?", (home,)).fetchone()[0] == 1
        assert titles(client) == [] and len(titles(client, payroll)) == 1
        assert (folder / "lohn.pdf").is_file()
