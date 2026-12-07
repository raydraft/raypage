import os
import sys
import tempfile
import types

_TMP = tempfile.mkdtemp(prefix="raypage-test-")
os.environ["DATA_DIR"] = _TMP  # verhindert Schreiben nach repo/data beim Import von backend.main

import pymupdf as fitz  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.main import create_app  # noqa: E402

PASSWORD = "correct-horse-battery"


def make_pdf(pages: list[str], rotate: int = 0) -> bytes:
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        y = 80
        for line in text.split("\n"):
            page.insert_text((60, y), line, fontsize=7)
            y += 9
        if rotate:
            page.set_rotation(rotate)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def fake_rag(monkeypatch):
    calls = {"index": [], "answer": []}
    mod = types.ModuleType("backend.rag")

    def index_version(conn, version_id):
        calls["index"].append(version_id)
        return None

    def answer_question(conn, workspace_id, question, include_history, history):
        calls["answer"].append((workspace_id, question, include_history, history))
        if mod.hook:
            mod.hook(conn, workspace_id)
        # Zitiert ein echtes aktives Dokument des Workspaces (Quellenstatus-Tests brauchen echte IDs).
        row = conn.execute(
            "SELECT d.id AS did, d.title, v.id AS vid, v.number FROM documents d JOIN versions v ON v.document_id=d.id "
            "WHERE d.workspace_id=? AND d.deleted_at IS NULL AND d.purge_pending=0 "
            "ORDER BY d.rowid, v.number DESC LIMIT 1", (workspace_id,)).fetchone()
        ref = ({"document_id": row["did"], "version_id": row["vid"], "title": row["title"], "version": row["number"]}
               if row else {"document_id": "d", "version_id": "v", "title": "t", "version": 1})
        return {"answer": "Antwort [1]", "citations": [
            {"id": 1, **ref, "page": 1, "quote": "q", "boxes": [[0, 0, 1, 1]], "is_latest": True}], "warnings": []}

    mod.hook = None  # Tests können hier gleichzeitige Änderungen während der "Antwort" simulieren

    mod.index_version = index_version
    mod.answer_question = answer_question
    mod.get_config_status = lambda: {"token_configured": True, "configured": True, "provider": "hetzner", "chat_model": "chat-x", "embedding_model": "emb-y",
                                     "secret": "nope"}
    monkeypatch.setitem(sys.modules, "backend.rag", mod)
    mod.calls = calls
    return mod


@pytest.fixture
def app(tmp_path, fake_rag):
    return create_app(tmp_path / "data")


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://localhost") as c:
        r = c.post("/api/auth/setup", json={"email": "a@example.org", "password": PASSWORD})
        assert r.status_code == 200, r.text
        yield c


@pytest.fixture
def second_client(app, client):
    """Zweiter Nutzer (direkt in der DB angelegt) mit eigener Session."""
    from backend.db import connect
    from backend.security import hash_password, new_id, now_iso
    conn = connect(app.state.settings.db_path)
    conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)",
                 (new_id(), "b@example.org", hash_password(PASSWORD), now_iso()))
    conn.close()
    with TestClient(app, base_url="http://localhost") as c:
        r = c.post("/api/auth/login", json={"email": "b@example.org", "password": PASSWORD})
        assert r.status_code == 200
        yield c


def upload(client, data, name="a.pdf", **form):
    return client.post("/api/documents", files={"file": (name, data, "application/octet-stream")}, data=form)
