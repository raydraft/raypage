import json

import pytest

from backend import extraction, scan_capture, document_lifecycle as lifecycle
from backend import rag as real_rag
from backend.db import connect, init_db
from backend.config import Settings
from conftest import make_pdf, upload
from scripts.generate_scan_fixture import create_scan


@pytest.fixture
def scan(client, monkeypatch):
    monkeypatch.setattr(extraction, "_ocr_units", lambda page: [])
    response = upload(client, create_scan(), "duplex.pdf", title="Scan-Stapel")
    assert response.status_code == 200
    return response.json()


def begin(client, scan, plan=None, **kwargs):
    return client.post(f"/api/versions/{scan['version']['id']}/scan-import", json=plan or {
        "groups": [{"pages": [3, 4]}, {"pages": [7]}], "excluded_pages": [1, 2, 5, 6, 8],
    }, **kwargs)


def progress(client, scan, **kwargs):
    return client.get(f"/api/versions/{scan['version']['id']}/scan-import", **kwargs)


def save(client, job, index=0, fields=None, **kwargs):
    return client.post(f"/api/scan-imports/{job['id']}/items/{job['items'][index]['id']}", json=fields or {
        "sender": "Stadtwerke Beispiel", "designation": "Stromabrechnung", "document_date": "2025",
    }, **kwargs)


def db(app):
    return connect(app.state.settings.db_path)


def test_plan_only_then_partial_save_resume_and_finish(client, scan, app):
    original_id = scan["document"]["id"]
    original_bytes = client.get(f"/api/versions/{scan['version']['id']}/file").content
    assert progress(client, scan).json() is None
    job = begin(client, scan).json()
    assert len(client.get("/api/documents").json()) == 1
    assert len(job["items"]) == 2 and not job["complete"]
    assert all(not item["saved"] for item in job["items"])
    assert begin(client, scan).json()["id"] == job["id"]
    assert client.get("/api/documents").json()[0]["capture_pending"] is True

    result = save(client, job)
    assert result.status_code == 200, result.text
    state = result.json()["import"]
    assert state["items"][0]["saved"] and not state["items"][1]["saved"]
    assert not state["complete"] and not state["source_trashed"]
    docs = client.get("/api/documents").json()
    assert len(docs) == 2
    child = next(d for d in docs if d["id"] != original_id)
    assert (child["sender"], child["designation"], child["document_date"]) == ("Stadtwerke Beispiel", "Stromabrechnung", "2025")
    assert child["title"] == "Stadtwerke Beispiel · Stromabrechnung · 2025"
    assert child["latest_version"]["page_count"] == 2
    # A new DB connection / app startup retains the precise progress.
    init_db(app.state.settings)
    resumed = progress(client, scan).json()
    assert resumed == state
    # Retry even with different fields returns the committed result, never duplicates or overwrites it.
    assert save(client, resumed, fields={"designation": "Überschreiben?"}).json()["import"] == resumed
    assert len(client.get("/api/documents").json()) == 2

    done = save(client, resumed, 1, {"sender": "Amt", "designation": "Bescheid", "document_date": "04.03.2026"}).json()["import"]
    assert done["complete"] and done["source_trashed"]
    assert len(client.get("/api/documents").json()) == 2
    assert client.get("/api/documents?trashed=true").json()[0]["id"] == original_id
    assert progress(client, scan).json() == done
    assert begin(client, scan).json() == done
    assert save(client, done, 1).json()["import"] == done
    client.post(f"/api/documents/{original_id}/restore")
    assert client.get(f"/api/versions/{scan['version']['id']}/file").content == original_bytes
    c = db(app)
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()


def test_one_document_no_split_updates_original_and_preserves_versions(client, app):
    original = upload(client, make_pdf(["Eine Rechnung mit ausreichend lesbarem Text"])).json()
    newer = upload(client, make_pdf(["Eine korrigierte Rechnung mit ausreichend lesbarem Text"]), document_id=original["document"]["id"]).json()
    job = begin(client, newer, {"groups": [{"pages": [1]}], "excluded_pages": []}).json()
    result = save(client, job, fields={"designation": "Rechnung"}).json()["import"]
    assert result["complete"] and not result["source_trashed"]
    docs = client.get("/api/documents").json()
    assert len(docs) == 1 and docs[0]["id"] == original["document"]["id"]
    assert docs[0]["designation"] == "Rechnung" and docs[0]["title"] == "Rechnung"
    assert docs[0]["sender"] == "" and docs[0]["document_date"] == ""
    assert docs[0]["version_count"] == 2 and not docs[0]["capture_pending"]
    assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 2


def test_source_excluded_from_rag_until_done_saved_children_available(client, scan, app):
    job = begin(client, scan).json()
    c = db(app)
    ws = c.execute("SELECT workspace_id FROM documents WHERE id=?", (scan["document"]["id"],)).fetchone()[0]
    assert lifecycle.source_status(c, ws, scan["document"]["id"]) == "processing"
    assert real_rag._retrieve(c, ws, "TESTRECHNUNG", False, [])[0] == []
    save(client, job)
    rows = real_rag._retrieve(c, ws, "TESTRECHNUNG", False, [])[0]
    assert rows and all(r["document_id"] != scan["document"]["id"] for r in rows)
    save(client, job, 1)
    assert lifecycle.source_status(c, ws, scan["document"]["id"]) == "trashed"
    c.close()


@pytest.mark.parametrize("plan", [
    {"groups": [{"pages": [3, 4]}], "excluded_pages": []},
    {"groups": [{"pages": [3, 3]}], "excluded_pages": [1, 2, 5, 6, 7, 8]},
    {"groups": [{"pages": [7]}, {"pages": [3, 4]}], "excluded_pages": [1, 2, 5, 6, 8]},
    {"groups": [{"pages": [0, 3, 4, 7]}], "excluded_pages": [1, 2, 5, 6]},
    {"groups": [{"pages": [True, 3, 4, 7]}], "excluded_pages": [2, 5, 6, 8]},
    {"groups": [], "excluded_pages": list(range(1, 9))},
])
def test_complete_page_partition_required(client, scan, plan):
    assert begin(client, scan, plan).status_code == 422
    assert progress(client, scan).json() is None


def test_plan_locked_and_version_upload_blocked(client, scan):
    job = begin(client, scan).json()
    changed = {"groups": [{"pages": [3, 4, 7]}], "excluded_pages": [1, 2, 5, 6, 8]}
    assert begin(client, scan, changed).status_code == 409
    assert upload(client, make_pdf(["Neue konkurrierende Fassung"]), document_id=scan["document"]["id"]).status_code == 409
    legacy = {"groups": [{"title": "Alt", "pages": [3, 4, 7]}], "excluded_pages": [1, 2, 5, 6, 8]}
    assert client.post(f"/api/versions/{scan['version']['id']}/scan-commit", json=legacy).status_code == 409
    assert progress(client, scan).json() == job


def test_workspace_isolation_before_and_after_save(client, second_client, scan):
    job = begin(client, scan).json()
    assert progress(second_client, scan).status_code == 404
    assert begin(second_client, scan).status_code == 404
    assert save(second_client, job).status_code == 404
    other = client.post("/api/workspaces", json={"name": "Andere Ablage"}).json()["id"]
    assert save(client, job, headers={"X-Workspace-ID": other}).status_code == 404
    save(client, job)
    assert save(second_client, job).status_code == 404  # Idempotence must not bypass membership.
    assert progress(second_client, scan).status_code == 404


def test_second_save_failure_preserves_first_and_retry_finishes(client, app, scan, monkeypatch):
    job = begin(client, scan).json()
    save(client, job)
    real = scan_capture._write
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(scan_capture, "_write", fail)
    assert save(client, job, 1).status_code == 500
    state = progress(client, scan).json()
    assert state["items"][0]["saved"] and not state["items"][1]["saved"]
    assert len(client.get("/api/documents").json()) == 2
    assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 2
    monkeypatch.setattr(scan_capture, "_write", real)
    assert save(client, job, 1).json()["import"]["complete"]


def test_permission_rechecked_after_file_preparation_without_partial_file(client, app, scan, monkeypatch):
    job = begin(client, scan).json()
    real = scan_capture._write
    def revoke(path, data):
        real(path, data)
        c = db(app)
        c.execute("DELETE FROM workspace_members")
        c.close()
    monkeypatch.setattr(scan_capture, "_write", revoke)
    assert save(client, job).status_code == 404
    c = db(app)
    assert c.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM scan_items WHERE saved_at IS NOT NULL").fetchone()[0] == 0
    c.close()
    assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 1


def test_concurrent_retry_creates_one_copy_and_keeps_winning_metadata(client, app, scan, monkeypatch):
    job = begin(client, scan).json()
    real = scan_capture._write
    def concurrent(path, data):
        real(path, data)
        monkeypatch.setattr(scan_capture, "_write", real)
        c = db(app)
        row = c.execute("SELECT workspace_id,user_id FROM documents").fetchone()
        scan_capture.save_item(c, app.state.settings, row["workspace_id"], row["user_id"], job["id"], job["items"][0]["id"],
                               {"designation": "Gewinner", "sender": "", "document_date": ""})
        c.close()
    monkeypatch.setattr(scan_capture, "_write", concurrent)
    response = save(client, job)
    assert response.status_code == 200
    assert response.json()["import"]["items"][0]["designation"] == "Gewinner"
    assert len(client.get("/api/documents").json()) == 2
    assert len(list(app.state.settings.uploads_dir.glob("*.pdf"))) == 2


def test_saved_child_deleted_before_finish_never_recreated_by_retry(client, scan):
    job = begin(client, scan).json()
    state = save(client, job).json()["import"]
    child = state["items"][0]["document_id"]
    client.post(f"/api/documents/{child}/trash")
    assert client.request("DELETE", f"/api/documents/{child}/permanent",
                          json={"confirm_title": "Stadtwerke Beispiel · Stromabrechnung · 2025"}).status_code == 200
    state = save(client, job).json()["import"]
    assert state["items"][0]["saved"] and state["items"][0]["document_id"] is None
    assert len(client.get("/api/documents").json()) == 1


def test_v2_metadata_migration_preserves_existing_values(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    init_db(settings)
    c = connect(settings.db_path)
    for column in ("sender", "designation", "document_date"):
        c.execute(f"ALTER TABLE documents DROP COLUMN {column}")
    c.execute("PRAGMA user_version=2")
    c.execute("INSERT INTO users VALUES('u','u@example.test','hash','today')")
    c.execute("INSERT INTO documents(id,user_id,title,created_at) VALUES('d','u','Alter Titel','today')")
    c.close()
    init_db(settings); init_db(settings)
    c = connect(settings.db_path)
    assert c.execute("PRAGMA user_version").fetchone()[0] == 8
    assert tuple(c.execute("SELECT title,sender,designation,document_date FROM documents").fetchone()) == ("Alter Titel", "", "", "")
    c.close()


def test_textless_group_is_saved_with_warning_and_does_not_block_capture(client, scan, app):
    job = begin(client, scan, {"groups": [{"pages": [2]}, {"pages": [3, 4, 7]}], "excluded_pages": [1, 5, 6, 8]}).json()
    response = save(client, job, fields={"designation": "Bewusst leere Rückseite"})
    assert response.status_code == 200 and response.json()["warnings"]
    child = response.json()["import"]["items"][0]["document_id"]
    c = db(app)
    assert c.execute("SELECT COUNT(*) FROM chunks WHERE version_id IN (SELECT id FROM versions WHERE document_id=?)", (child,)).fetchone()[0] == 0
    c.close()
    assert save(client, job, 1).json()["import"]["complete"]


def test_last_item_retry_after_concurrent_completion_returns_saved_result(client, scan, monkeypatch):
    job = begin(client, scan, {"groups": [{"pages": [3, 4, 7]}], "excluded_pages": [1, 2, 5, 6, 8]}).json()
    real = scan_capture.scan_import.source
    def concurrent(*args):
        monkeypatch.setattr(scan_capture.scan_import, "source", real)
        assert save(client, job, fields={"designation": "Erster Speichervorgang"}).status_code == 200
        return real(*args)  # Original is now trashed; outer retry must return saved state.
    monkeypatch.setattr(scan_capture.scan_import, "source", concurrent)
    result = save(client, job)
    assert result.status_code == 200
    assert result.json()["import"]["items"][0]["designation"] == "Erster Speichervorgang"
    assert len(client.get("/api/documents").json()) == 1


def test_split_preserves_embedding_identity(client,scan,app):
    c=db(app)
    c.execute("UPDATE chunks SET embedding='[1,0]',embedding_space='original-model-space' WHERE version_id=?",(scan['version']['id'],))
    job=begin(client,scan).json()
    result=save(client,job).json()['import']
    child=result['items'][0]['document_id']
    rows=c.execute("SELECT c.embedding,c.embedding_space FROM chunks c JOIN versions v ON v.id=c.version_id WHERE v.document_id=?",(child,)).fetchall()
    assert rows and all(tuple(r)==('[1,0]','original-model-space') for r in rows)
    # Copied vectors retain their provenance, but must not be advertised as current.
    versions=client.get(f'/api/documents/{child}/versions').json()
    assert versions[0]['index_status']=='keyword_only'
    c.close()
