"""Papierkorb: Soft-Delete, Wiederherstellen, endgültiges Löschen, Quellenstatus, Migration, Races."""
import json
import os
import sqlite3

import pytest

from backend import document_lifecycle as lc
from backend import rag as real_rag
from backend.config import Settings
from backend.db import connect, init_db
from conftest import make_pdf, upload


def mk(client, title="Strom", pages=("Stromrechnung 2025 Gesamtkosten 100 Euro",), **form):
    r = upload(client, make_pdf(list(pages)), "a.pdf", title=title, **form)
    assert r.status_code == 200, r.text
    return r.json()


def db(app):
    return connect(app.state.settings.db_path)


def files_of(app, doc_id):
    c = db(app)
    rows = c.execute("SELECT file_path,original_path FROM versions WHERE document_id=?", (doc_id,)).fetchall()
    c.close()
    return [p for r in rows for p in (r["file_path"], r["original_path"]) if p]


def trash(client, doc, **kw):
    return client.post(f"/api/documents/{doc}/trash", **kw)


def purge(client, doc, title, **kw):
    return client.request("DELETE", f"/api/documents/{doc}/permanent", json={"confirm_title": title}, **kw)


# ---------- Soft-Delete / Restore ----------
def test_trash_and_restore_all_versions(client, app):
    d = mk(client)["document"]["id"]
    v2 = mk(client, document_id=d)["version"]["id"]
    v1 = client.get(f"/api/documents/{d}/versions").json()[1]["id"]
    active = client.get("/api/documents").json()
    assert active[0]["deleted_at"] is None and active[0]["purge_pending"] is False
    assert trash(client, d).json() == {"ok": True}
    assert trash(client, d).json() == {"ok": True}  # idempotent
    assert client.get("/api/documents").json() == []
    t = client.get("/api/documents?trashed=true").json()
    assert len(t) == 1 and t[0]["id"] == d and t[0]["deleted_at"] and t[0]["purge_pending"] is False
    assert t[0]["version_count"] == 2
    # alle Versionen sind gesperrt
    for v in (v1, v2):
        for path in (f"/api/versions/{v}/file", f"/api/versions/{v}/pages/1", f"/api/versions/{v}/pages/1/image"):
            assert client.get(path).status_code == 404
        assert client.post(f"/api/versions/{v}/reindex").status_code == 404
    assert client.get(f"/api/documents/{d}/versions").status_code == 404
    r = upload(client, make_pdf(["Noch eine Version mit Text"]), "n.pdf", document_id=d)
    assert r.status_code == 409
    assert client.post(f"/api/documents/{d}/restore").json() == {"ok": True}
    assert client.post(f"/api/documents/{d}/restore").json() == {"ok": True}  # idempotent
    assert client.get("/api/documents?trashed=true").json() == []
    assert client.get("/api/documents").json()[0]["version_count"] == 2
    for v in (v1, v2):
        assert client.get(f"/api/versions/{v}/file").status_code == 200
        assert client.get(f"/api/versions/{v}/pages/1").status_code == 200


def test_trashed_sorted_by_deletion_time(client):
    a, b, c = (mk(client, title=t)["document"]["id"] for t in ("A", "B", "C"))
    for d in (b, c, a):
        trash(client, d)
    assert [x["id"] for x in client.get("/api/documents?trashed=true").json()] == [a, c, b]


def test_trash_invalid_and_isolation(client, second_client, app):
    d = mk(client)["document"]["id"]
    assert trash(client, "nope").status_code == 404
    assert trash(second_client, d).status_code == 404  # anderer Nutzer/Workspace
    assert second_client.post(f"/api/documents/{d}/restore").status_code == 404
    assert purge(second_client, d, "Strom").status_code in (403, 404)
    assert client.get("/api/documents").json()[0]["id"] == d
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    # fremder Workspace-Kontext darf das Dokument nicht anfassen
    assert trash(client, d, headers={"X-Workspace-ID": team}).status_code == 404


def test_member_can_trash_restore_but_not_purge(client, second_client):
    ws = client.post("/api/workspaces", json={"name": "Shared"}).json()["id"]
    inv = client.post(f"/api/workspaces/{ws}/invites", json={"email": "b@example.org"}).json()
    second_client.post("/api/invites/accept", json={"token": inv["token"]})
    h = {"X-Workspace-ID": ws}
    d = client.post(
        "/api/documents", headers=h, files={"file": ("g.pdf", make_pdf(["Gemeinsames Dokument mit Text"]), "application/pdf")},
        data={"title": "Geteilt"}).json()["document"]["id"]
    assert trash(second_client, d, headers=h).status_code == 200
    assert purge(second_client, d, "Geteilt", headers=h).status_code == 403
    assert second_client.post(f"/api/documents/{d}/restore", headers=h).status_code == 200
    assert trash(second_client, d, headers=h).status_code == 200
    assert purge(client, d, "Geteilt", headers=h).json() == {"ok": True}


def test_revision_increments(client, app):
    d = mk(client)["document"]["id"]
    ws = client.get("/api/workspaces").json()[0]["id"]

    def rev():
        c = db(app)
        try:
            return lc.archive_revision(c, ws)
        finally:
            c.close()
    r0 = rev()
    trash(client, d)
    r1 = rev()
    client.post(f"/api/documents/{d}/restore")
    r2 = rev()
    assert r0 < r1 < r2


# ---------- Endgültiges Löschen ----------
def test_permanent_requires_trash_title_and_owner(client, app):
    d = mk(client, title="Strom")["document"]["id"]
    assert purge(client, d, "Strom").status_code == 409  # nicht im Papierkorb
    trash(client, d)
    assert purge(client, d, "strom").status_code == 422
    assert purge(client, d, "").status_code == 422
    assert client.request("DELETE", f"/api/documents/{d}/permanent").status_code == 422
    assert client.request("DELETE", f"/api/documents/{d}/permanent", json={}).status_code == 422
    assert files_of(app, d) and all(os.path.exists(p) for p in files_of(app, d))
    assert client.get("/api/documents?trashed=true").json()[0]["purge_pending"] is False


def test_permanent_removes_files_rows_and_chunks(client, app):
    d = mk(client)["document"]["id"]
    v2 = mk(client, document_id=d)["version"]["id"]
    c = db(app)
    orig = app.state.settings.uploads_dir / f"{v2}.orig"
    orig.write_bytes(b"original")
    c.execute("UPDATE versions SET original_path=? WHERE id=?", (str(orig), v2))
    other = mk(client, title="Anderes")["document"]["id"]
    paths = files_of(app, d)
    other_paths = files_of(app, other)
    assert len(paths) == 3
    chunks_other = c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    trash(client, d)
    assert purge(client, d, "Strom").json() == {"ok": True}
    assert not any(os.path.exists(p) for p in paths)
    assert all(os.path.exists(p) for p in other_paths)
    assert c.execute("SELECT COUNT(*) FROM documents WHERE id=?", (d,)).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM versions WHERE document_id=?", (d,)).fetchone()[0] == 0
    remaining = c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    assert 0 < remaining < chunks_other
    assert c.execute("SELECT COUNT(*) FROM chunks WHERE version_id IN (SELECT id FROM versions)").fetchone()[0] == remaining
    c.close()
    assert client.get("/api/documents?trashed=true").json() == []
    assert purge(client, d, "Strom").status_code == 404


def test_purge_failure_keeps_pending_and_retry_finishes(client, app, monkeypatch):
    d = mk(client)["document"]["id"]
    mk(client, document_id=d)
    paths = files_of(app, d)
    trash(client, d)
    real = lc._unlink

    def flaky(p):
        if p == str(app.state.settings.uploads_dir.resolve() / os.path.basename(paths[0])):
            raise PermissionError("nope")
        real(p)
    monkeypatch.setattr(lc, "_unlink", flaky)
    r = purge(client, d, "Strom")
    assert r.status_code == 503 and "ok" not in r.json()
    t = client.get("/api/documents?trashed=true").json()
    assert len(t) == 1 and t[0]["purge_pending"] is True
    c = db(app)
    assert c.execute("SELECT COUNT(*) FROM versions WHERE document_id=?", (d,)).fetchone()[0] == 2  # Inventar bleibt
    assert c.execute("SELECT COUNT(*) FROM chunks WHERE version_id IN (SELECT id FROM versions WHERE document_id=?)",
                     (d,)).fetchone()[0] == 0
    c.close()
    # restore/trash/upload gesperrt, Lesen gesperrt
    assert client.post(f"/api/documents/{d}/restore").status_code == 409
    assert trash(client, d).status_code == 409
    assert upload(client, make_pdf(["noch mehr Text hier"]), "n.pdf", document_id=d).status_code == 409
    assert client.get("/api/documents").json() == []
    # Wiederholung mit demselben Endpunkt
    monkeypatch.setattr(lc, "_unlink", real)
    assert purge(client, d, "Strom").json() == {"ok": True}
    assert not any(os.path.exists(p) for p in paths)
    assert client.get("/api/documents?trashed=true").json() == []


def test_purge_retry_after_restart_state(client, app):
    """Zeile mit purge_pending nach Absturz: derselbe Endpunkt schließt ab, Titelprüfung bleibt."""
    d = mk(client)["document"]["id"]
    trash(client, d)
    c = db(app)
    c.execute("UPDATE documents SET purge_pending=1 WHERE id=?", (d,))
    c.close()
    assert purge(client, d, "falsch").status_code == 422
    assert purge(client, d, "Strom").json() == {"ok": True}


def test_path_guard_never_unlinks_outside_uploads(client, app, tmp_path):
    d = mk(client)["document"]["id"]
    victim = tmp_path / "wichtig.txt"
    victim.write_text("x")
    c = db(app)
    vid = c.execute("SELECT id FROM versions WHERE document_id=?", (d,)).fetchone()["id"]
    real_file = c.execute("SELECT file_path FROM versions WHERE id=?", (vid,)).fetchone()["file_path"]
    trash(client, d)
    for bad in (str(victim), str(app.state.settings.uploads_dir / ".." / "wichtig.txt"),
                str(app.state.settings.uploads_dir / "fremd.pdf"),
                str(app.state.settings.uploads_dir / "sub" / f"{vid}.pdf")):
        c.execute("UPDATE versions SET file_path=? WHERE id=?", (bad, vid))
        r = purge(client, d, "Strom")
        assert r.status_code == 503
        assert victim.exists()
        assert c.execute("SELECT purge_pending FROM documents WHERE id=?", (d,)).fetchone()[0] == 1
    # Symlink im uploads-Ordner: nur der Link wird entfernt, nie das Ziel
    link = app.state.settings.uploads_dir / f"{vid}.pdf"
    os.unlink(link)
    os.symlink(victim, link)
    c.execute("UPDATE versions SET file_path=? WHERE id=?", (str(link), vid))
    assert purge(client, d, "Strom").json() == {"ok": True}
    assert victim.exists() and not os.path.lexists(link)
    c.close()
    assert real_file == str(link)


def test_missing_files_are_fine(client, app):
    d = mk(client)["document"]["id"]
    for p in files_of(app, d):
        os.unlink(p)
    trash(client, d)
    assert purge(client, d, "Strom").json() == {"ok": True}


def test_concurrent_purge_is_idempotent(client, app):
    d = mk(client)["document"]["id"]
    trash(client, d)
    c1, c2 = db(app), db(app)
    ws = c1.execute("SELECT workspace_id FROM documents WHERE id=?", (d,)).fetchone()[0]
    uid = c1.execute("SELECT id FROM users").fetchone()[0]
    inv1 = lc.begin_purge(c1, ws, uid, d, "Strom")
    inv2 = lc.begin_purge(c2, ws, uid, d, "Strom")  # zweite Anfrage kommt während der ersten an
    assert lc.remove_files(app.state.settings.uploads_dir, inv1) == 0
    assert lc.remove_files(app.state.settings.uploads_dir, inv2) == 0  # fehlende Dateien: ok
    lc.finish_purge(c1, ws, uid, d, inv1)
    lc.finish_purge(c2, ws, uid, d, inv2)  # Dokument schon weg: kein Fehler
    assert c1.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    c1.close()
    c2.close()


# ---------- RAG ----------
def _rag_rows(app, include_history):
    c = db(app)
    ws = c.execute("SELECT id FROM workspaces").fetchone()[0]
    rows, _ = real_rag._retrieve(c, ws, "Stromrechnung Gesamtkosten", include_history, [])
    c.close()
    return rows


def test_trashed_and_pending_excluded_from_retrieval(client, app):
    d = mk(client)["document"]["id"]
    mk(client, document_id=d)
    c = db(app)
    # Embeddings vorhanden, damit auch die semantische Seite abgedeckt ist
    c.execute("UPDATE chunks SET embedding='[1.0,0.0]'")
    c.close()
    for hist in (False, True):
        assert _rag_rows(app, hist)
    trash(client, d)
    for hist in (False, True):
        assert _rag_rows(app, hist) == []
    client.post(f"/api/documents/{d}/restore")
    assert _rag_rows(app, True)
    c = db(app)
    c.execute("UPDATE documents SET purge_pending=1 WHERE id=?", (d,))
    c.close()
    assert _rag_rows(app, True) == []


# ---------- Quellenstatus + Scrub ----------
def chat(client, **kw):
    return client.post("/api/chat", json={"question": "Wie hoch?", **kw})


def test_citation_source_status_dynamic(client, app):
    d = mk(client)["document"]["id"]
    cid = chat(client).json()["conversation_id"]
    url = f"/api/conversations/{cid}/messages"

    def status():
        return client.get(url).json()[1]["citations"][0]["source_status"]
    assert status() == "active"
    trash(client, d)
    assert status() == "trashed"
    assert client.get(url).json()[1]["citations"][0]["quote"] == "q"
    client.post(f"/api/documents/{d}/restore")
    assert status() == "active"
    trash(client, d)
    purge(client, d, "Strom")
    cit = client.get(url).json()[1]["citations"][0]
    assert cit["source_status"] == "deleted" and cit["quote"] == "" and cit["boxes"] == []
    assert cit["title"] == "Strom" and cit["page"] == 1 and cit["document_id"] == d  # Grabstein
    assert client.get(url).json()[1]["content"] == "Antwort [1]"  # Prosa bleibt


def test_citation_from_other_workspace_is_deleted(client, app):
    d = mk(client)["document"]["id"]
    cid = chat(client).json()["conversation_id"]
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    c = db(app)
    # Unterhaltung samt zitierter Quelle in anderen Workspace verschieben: Quelle liegt dann außerhalb
    c.execute("UPDATE conversations SET workspace_id=? WHERE id=?", (team, cid))
    c.close()
    cit = client.get(f"/api/conversations/{cid}/messages", headers={"X-Workspace-ID": team}).json()[1]["citations"][0]
    assert cit["source_status"] == "deleted" and cit["quote"] == ""


def test_purge_scrubs_only_affected_citations(client, app):
    a = mk(client, title="A")["document"]["id"]
    cid = chat(client).json()["conversation_id"]  # zitiert A
    b = mk(client, title="B")["document"]["id"]
    c = db(app)
    # B-Antwort manuell, damit A/B klar getrennt sind
    other_cid = client.post("/api/conversations").json()["id"]
    row = c.execute("SELECT v.id vid FROM versions v WHERE v.document_id=?", (b,)).fetchone()
    cites = [{"id": 1, "document_id": b, "version_id": row["vid"], "title": "B", "version": 1, "page": 1,
              "quote": "geheim", "boxes": [[0, 0, 1, 1]]}]
    c.execute("INSERT INTO messages(id,conversation_id,role,content,citations,created_at) VALUES('m1',?,?,?,?,?)",
              (other_cid, "assistant", "Antwort [1]", json.dumps(cites), "2030"))
    trash(client, a)
    purge(client, a, "A")
    m = client.get(f"/api/conversations/{other_cid}/messages").json()[0]["citations"][0]
    assert m["quote"] == "geheim" and m["source_status"] == "active"
    raw = c.execute("SELECT citations FROM messages WHERE conversation_id=?", (cid,)).fetchall()
    assert all('"quote": "q"' not in r[0] for r in raw)
    c.close()


def test_pending_purge_scrubbed_before_files_removed(client, app, monkeypatch):
    d = mk(client)["document"]["id"]
    cid = chat(client).json()["conversation_id"]
    trash(client, d)
    monkeypatch.setattr(lc, "_unlink", lambda p: (_ for _ in ()).throw(OSError("busy")))
    assert purge(client, d, "Strom").status_code == 503
    cit = client.get(f"/api/conversations/{cid}/messages").json()[1]["citations"][0]
    assert cit["quote"] == "" and cit["source_status"] == "deleted"


# ---------- Chat-Kontext ----------
def test_history_with_invalid_source_not_reused(client, app, fake_rag):
    d = mk(client)["document"]["id"]
    cid = chat(client).json()["conversation_id"]
    chat(client, conversation_id=cid)
    assert len(fake_rag.calls["answer"][-1][3]) == 2  # sauberer Kontext bleibt erhalten
    trash(client, d)
    mk(client, title="Neu")
    r = chat(client, conversation_id=cid)
    assert r.status_code == 200
    assert fake_rag.calls["answer"][-1][3] == []
    assert any("Papierkorb" in w for w in r.json()["warnings"])
    # Alte Antworten bleiben lesbar
    assert len(client.get(f"/api/conversations/{cid}/messages").json()) == 6
    client.post(f"/api/documents/{d}/restore")
    chat(client, conversation_id=cid)
    assert len(fake_rag.calls["answer"][-1][3]) == 6


# ---------- Races ----------
def test_revision_change_during_answer_returns_409_and_saves_nothing(client, app, fake_rag):
    d = mk(client)["document"]["id"]
    ws = client.get("/api/workspaces").json()[0]["id"]

    def concurrent(conn, workspace_id):
        other = db(app)
        uid = other.execute("SELECT id FROM users").fetchone()[0]
        lc.trash_document(other, workspace_id, uid, d)
        other.close()
    fake_rag.hook = concurrent
    r = chat(client)
    assert r.status_code == 409
    assert "citations" not in r.json()
    assert client.get("/api/conversations").json() == []
    c = db(app)
    assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    c.close()
    fake_rag.hook = None
    assert ws


def test_revision_change_via_conversation_keeps_old_messages(client, app, fake_rag):
    d = mk(client)["document"]["id"]
    cid = chat(client).json()["conversation_id"]
    fake_rag.hook = lambda conn, ws: lc.bump_revision(db(app), ws)
    assert chat(client, conversation_id=cid).status_code == 409
    assert len(client.get(f"/api/conversations/{cid}/messages").json()) == 2
    fake_rag.hook = None
    assert d


def test_upload_trashed_during_indexing_returns_409(client, app, fake_rag):
    d = mk(client)["document"]["id"]
    orig = fake_rag.index_version

    def index_and_trash(conn, version_id):
        other = db(app)
        ws, uid = other.execute("SELECT workspace_id, user_id FROM documents WHERE id=?", (d,)).fetchone()
        lc.trash_document(other, ws, uid, d)
        other.close()
        return orig(conn, version_id)
    fake_rag.index_version = index_and_trash
    r = upload(client, make_pdf(["Version zwei mit genug Text"]), "n.pdf", document_id=d)
    assert r.status_code == 409


@pytest.mark.parametrize("operation", ["upload", "reindex"])
def test_purge_during_indexing_returns_409_without_recreating_data(client, app, fake_rag, operation):
    original = mk(client)
    d = original["document"]["id"]

    def index_and_purge(conn, version_id):
        other = db(app)
        try:
            ws, uid = other.execute("SELECT workspace_id,user_id FROM documents WHERE id=?", (d,)).fetchone()
            lc.trash_document(other, ws, uid, d)
            lc.purge_document(other, app.state.settings.uploads_dir, ws, uid, d, "Strom")
        finally:
            other.close()
        # A late embedding response must not recreate chunks or the version.
        conn.execute("UPDATE versions SET index_status='ready' WHERE id=?", (version_id,))
        return None

    fake_rag.index_version = index_and_purge
    if operation == "upload":
        response = upload(client, make_pdf(["Neue Version während Löschvorgang"]), "neu.pdf", document_id=d)
    else:
        response = client.post(f"/api/versions/{original['version']['id']}/reindex")
    assert response.status_code == 409
    assert client.get("/api/documents").json() == []
    assert client.get("/api/documents?trashed=true").json() == []
    assert list(app.state.settings.uploads_dir.iterdir()) == []
    conn = db(app)
    try:
        assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0] == 0
    finally:
        conn.close()


def test_trash_during_reindex_returns_409_but_preserves_version(client, app, fake_rag):
    original = mk(client)
    d, v = original["document"]["id"], original["version"]["id"]

    def index_and_trash(conn, version_id):
        other = db(app)
        try:
            ws, uid = other.execute("SELECT workspace_id,user_id FROM documents WHERE id=?", (d,)).fetchone()
            lc.trash_document(other, ws, uid, d)
        finally:
            other.close()
        return None

    fake_rag.index_version = index_and_trash
    assert client.post(f"/api/versions/{v}/reindex").status_code == 409
    assert client.post(f"/api/documents/{d}/restore").status_code == 200
    assert client.get(f"/api/versions/{v}/file").status_code == 200


# ---------- Demo ----------
def test_demo_skips_trashed_demo_documents_with_warning(client, fake_rag):
    assert client.post("/api/demo").json()["count"] == 4
    docs = client.get("/api/documents").json()
    victim = docs[0]
    trash(client, victim["id"])
    r = client.post("/api/demo").json()
    assert r["count"] == 0 and victim["title"] in r["warning"] and "Papierkorb" in r["warning"]
    assert len(client.get("/api/documents").json()) == 2  # nicht still wiederhergestellt oder dupliziert
    assert len(client.get("/api/documents?trashed=true").json()) == 1


# ---------- Migration ----------
def test_migration_v1_to_v2_preserves_data_and_is_idempotent(tmp_path):
    s = Settings(data_dir=tmp_path / "d")
    init_db(s)
    conn = connect(s.db_path)
    conn.executescript("""
        DROP INDEX ix_documents_ws_deleted;
        ALTER TABLE documents DROP COLUMN deleted_at; ALTER TABLE documents DROP COLUMN purge_pending;
        ALTER TABLE workspaces DROP COLUMN archive_revision;
        PRAGMA user_version=1;""")
    conn.execute("INSERT INTO users VALUES('u','u@x.de','h','t')")
    conn.execute("INSERT INTO workspaces(id,name,created_at) VALUES('w','W','t')")
    conn.execute("INSERT INTO documents(id,user_id,title,created_at,workspace_id) VALUES('d','u','T','t','w')")
    conn.close()
    init_db(s)
    init_db(s)
    conn = connect(s.db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 8
    row = conn.execute("SELECT title,deleted_at,purge_pending FROM documents WHERE id='d'").fetchone()
    assert tuple(row) == ("T", None, 0)
    assert conn.execute("SELECT archive_revision FROM workspaces WHERE id='w'").fetchone()[0] == 0
    conn.close()


def test_migration_step_failure_rolls_back(tmp_path):
    s = Settings(data_dir=tmp_path / "d")
    init_db(s)
    conn = connect(s.db_path)
    conn.executescript("""
        DROP INDEX ix_documents_ws_deleted;
        ALTER TABLE documents DROP COLUMN deleted_at; ALTER TABLE documents DROP COLUMN purge_pending;
        PRAGMA user_version=1;""")
    from backend import db as dbmod
    orig = dbmod.INDEX_STATEMENTS_V2
    dbmod.INDEX_STATEMENTS_V2 = ("CREATE INDEX broken ON nope(x)",)
    try:
        with pytest.raises(sqlite3.OperationalError):
            dbmod.migrate(conn)
    finally:
        dbmod.INDEX_STATEMENTS_V2 = orig
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert "deleted_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    dbmod.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 8
    conn.close()
