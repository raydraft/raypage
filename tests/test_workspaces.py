from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.db import connect, init_db
from conftest import PASSWORD, make_pdf, upload


def ws_id(c):
    return c.get("/api/workspaces").json()[0]["id"]


def H(wid):
    return {"X-Workspace-ID": wid}


def test_fresh_setup_has_one_personal_workspace(client):
    r = client.get("/api/workspaces").json()
    assert len(r) == 1 and r[0]["name"] == "Persönlicher Workspace" and r[0]["role"] == "owner"
    assert r[0]["member_count"] == 1


def test_create_workspace_validation(client):
    assert client.post("/api/workspaces", json={"name": "   "}).status_code == 422
    assert client.post("/api/workspaces", json={"name": "x" * 81}).status_code == 422
    r = client.post("/api/workspaces", json={"name": "  Team  "}).json()
    assert r["name"] == "Team" and r["role"] == "owner" and r["member_count"] == 1


def test_documents_scoped_by_workspace_and_header_conflicts(client):
    personal = ws_id(client)
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    r = client.post("/api/documents", files={"file": ("a.pdf", make_pdf(["Hallo Welt Text hier"]), "application/pdf")},
                    headers=H(team))
    assert r.status_code == 200
    assert client.get("/api/documents", headers=H(team)).json()[0]["id"] == r.json()["document"]["id"]
    assert client.get("/api/documents").json() == []  # Standard = erster (persönlicher) Workspace
    assert client.get(f"/api/documents?workspace_id={team}").json() != []
    assert client.get(f"/api/documents?workspace_id={personal}", headers=H(team)).status_code == 400
    assert client.get("/api/documents", headers=H("nope")).status_code == 404
    vid = r.json()["version"]["id"]
    assert client.get(f"/api/versions/{vid}/file").status_code == 404  # falscher Workspace
    assert client.get(f"/api/versions/{vid}/file", headers=H(team)).status_code == 200


def test_nonmember_gets_404(client, second_client):
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    assert second_client.get("/api/documents", headers=H(team)).status_code == 404
    assert second_client.get(f"/api/workspaces/{team}/members").status_code == 404
    assert second_client.post("/api/chat", json={"question": "x"}, headers=H(team)).status_code == 404


def _invite(client, wid, email):
    r = client.post(f"/api/workspaces/{wid}/invites", json={"email": email})
    assert r.status_code == 200, r.text
    return r.json()


def test_invite_flow_existing_user_and_chat_privacy(app, client, second_client):
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    inv = _invite(client, team, "B@Example.org")
    assert inv["email"] == "b@example.org" and len(inv["token"]) >= 30
    conn = connect(app.state.settings.db_path)
    stored = conn.execute("SELECT token_hash FROM workspace_invites").fetchone()["token_hash"]
    assert stored != inv["token"] and inv["token"] not in stored
    conn.close()
    insp = second_client.post("/api/invites/inspect", json={"token": inv["token"]}).json()
    assert insp["workspace_name"] == "Team" and insp["email"] == "b@example.org"
    r = second_client.post("/api/invites/accept", json={"token": inv["token"]})
    assert r.status_code == 200 and r.json()["workspace_id"] == team
    assert second_client.post("/api/invites/accept", json={"token": inv["token"]}).status_code == 404  # einmalig
    # gemeinsame Dokumente, private Chats
    client.post("/api/documents", headers=H(team),
                files={"file": ("a.pdf", make_pdf(["Gemeinsamer Text im Team"]), "application/pdf")})
    assert len(second_client.get("/api/documents", headers=H(team)).json()) == 1
    client.post("/api/chat", json={"question": "Frage"}, headers=H(team))
    assert len(client.get("/api/conversations", headers=H(team)).json()) == 1
    assert second_client.get("/api/conversations", headers=H(team)).json() == []
    members = client.get(f"/api/workspaces/{team}/members").json()
    assert {m["email"]: m["role"] for m in members} == {"a@example.org": "owner", "b@example.org": "member"}
    # nur Besitzer
    assert second_client.get(f"/api/workspaces/{team}/invites").status_code == 403
    assert second_client.delete(f"/api/workspaces/{team}/members/{members[0]['id']}").status_code == 403
    # Owner kann nicht entfernt werden, Mitglied schon; danach kein Zugriff mehr
    assert client.delete(f"/api/workspaces/{team}/members/{members[0]['id']}").status_code == 400
    bid = next(m["id"] for m in members if m["role"] == "member")
    assert client.delete(f"/api/workspaces/{team}/members/{bid}").json() == {"ok": True}
    assert second_client.get("/api/documents", headers=H(team)).status_code == 404
    assert second_client.post("/api/chat", json={"question": "x"}, headers=H(team)).status_code == 404


def test_invite_new_account(app, client):
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    inv = _invite(client, team, "neu@example.org")
    with TestClient(app, base_url="http://localhost") as c:
        assert c.post("/api/invites/accept", json={"token": inv["token"]}).status_code == 422
        assert c.post("/api/invites/accept", json={"token": inv["token"], "password": "kurz"}).status_code == 422
        r = c.post("/api/invites/accept", json={"token": inv["token"], "password": PASSWORD})
        assert r.status_code == 200 and r.json()["user"]["email"] == "neu@example.org"
        names = [w["name"] for w in c.get("/api/workspaces").json()]
        assert names == ["Persönlicher Workspace", "Team"]
        assert c.get("/api/auth/status").json()["user"]["email"] == "neu@example.org"
    # Setup bleibt gesperrt, kein offenes Signup
    assert client.post("/api/auth/setup", json={"email": "x@example.org", "password": PASSWORD}).status_code == 409


def test_invite_rejections(app, client, second_client):
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    assert client.post(f"/api/workspaces/{team}/invites", json={"email": "kaputt"}).status_code == 422
    assert client.post(f"/api/workspaces/{team}/invites", json={"email": "a@example.org"}).status_code == 409
    inv = _invite(client, team, "c@example.org")
    # falsch angemeldet: nicht konsumiert
    assert second_client.post("/api/invites/accept", json={"token": inv["token"]}).status_code == 403
    assert len(client.get(f"/api/workspaces/{team}/invites").json()) == 1
    # Ersetzen: neuer Token macht den alten ungültig
    inv2 = _invite(client, team, "c@example.org")
    assert len(client.get(f"/api/workspaces/{team}/invites").json()) == 1
    with TestClient(app, base_url="http://localhost") as anon:
        assert anon.post("/api/invites/inspect", json={"token": inv["token"]}).status_code == 404
        assert anon.post("/api/invites/inspect", json={"token": inv2["token"]}).status_code == 200
        # widerrufen
        assert client.delete(f"/api/workspaces/{team}/invites/{inv2['id']}").json() == {"ok": True}
        assert anon.post("/api/invites/inspect", json={"token": inv2["token"]}).status_code == 404
    # abgelaufen
    inv3 = _invite(client, team, "d@example.org")
    conn = connect(app.state.settings.db_path)
    conn.execute("UPDATE workspace_invites SET expires_at=? WHERE id=?",
                 ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), inv3["id"]))
    conn.close()
    with TestClient(app, base_url="http://localhost") as anon:
        assert anon.post("/api/invites/accept", json={"token": inv3["token"], "password": PASSWORD}).status_code == 404
    assert client.get(f"/api/workspaces/{team}/invites").json() == []


def test_invite_for_existing_email_requires_login(app, client, second_client):
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    inv = _invite(client, team, "b@example.org")
    with TestClient(app, base_url="http://localhost") as anon:
        r = anon.post("/api/invites/accept", json={"token": inv["token"], "password": PASSWORD})
        assert r.status_code == 409 and "melde dich an" in r.json()["detail"]
    assert len(client.get(f"/api/workspaces/{team}/invites").json()) == 1  # nicht verbraucht


def test_demo_isolated_per_workspace(client):
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    assert client.post("/api/demo").json()["count"] == 4
    assert client.post("/api/demo", headers=H(team)).json()["count"] == 4
    assert client.post("/api/demo", headers=H(team)).json()["count"] == 0
    assert len(client.get("/api/documents", headers=H(team)).json()) == 3  # 4 Versionen in 3 Dokumenten


def test_ingest_rechecks_membership(app, client, second_client):
    from backend.ingest import IngestError, ingest
    team = client.post("/api/workspaces", json={"name": "Team"}).json()["id"]
    conn = connect(app.state.settings.db_path)
    uid = conn.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()["id"]
    try:
        ingest(conn, app.state.settings, team, uid, "a.pdf", make_pdf(["Text für den Test hier"]))
        raise AssertionError("expected IngestError")
    except IngestError as e:
        assert e.status == 404
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    conn.close()


def test_migration_legacy_data_to_personal_workspaces(tmp_path):
    from backend.config import Settings
    s = Settings(data_dir=tmp_path / "d")
    init_db(s)
    conn = connect(s.db_path)
    # Altzustand simulieren: Workspace-Schema zurückbauen
    conn.executescript("""
        DROP TABLE workspace_invites; DROP TABLE workspace_members; DROP TABLE workspace_bootstrap;
        DROP INDEX ux_documents_ws_demo; DROP INDEX ix_documents_ws; DROP INDEX ix_conv_user;
        DROP INDEX ix_documents_ws_deleted;
        ALTER TABLE documents DROP COLUMN deleted_at; ALTER TABLE documents DROP COLUMN purge_pending;
        ALTER TABLE documents DROP COLUMN workspace_id; ALTER TABLE conversations DROP COLUMN workspace_id;
        DROP TABLE workspaces;
        CREATE UNIQUE INDEX ux_documents_demo ON documents(user_id, demo_key) WHERE demo_key IS NOT NULL;
        PRAGMA user_version=0;""")
    for u in ("u1", "u2"):
        conn.execute("INSERT INTO users VALUES(?,?,?,?)", (u, u + "@x.de", "h", "t"))
        conn.execute("INSERT INTO documents(id,user_id,title,created_at,demo_key) VALUES(?,?,?,?,?)",
                     ("d" + u, u, "t", "t", "k"))
        conn.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at)"
                     " VALUES(?,?,1,'f','p','application/pdf','s',1,'t')", ("v" + u, "d" + u))
        conn.execute("INSERT INTO conversations(id,user_id,title,created_at) VALUES(?,?,?,?)", ("c" + u, u, "t", "t"))
    conn.close()
    init_db(s)
    init_db(s)  # idempotent
    conn = connect(s.db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 8
    assert {"deleted_at", "purge_pending"} <= {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    assert conn.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0] == 2
    for u in ("u1", "u2"):
        ws = conn.execute("SELECT workspace_id FROM workspace_members WHERE user_id=?", (u,)).fetchall()
        assert len(ws) == 1
        assert conn.execute("SELECT workspace_id FROM documents WHERE id=?", ("d" + u,)).fetchone()[0] == ws[0][0]
        assert conn.execute("SELECT workspace_id FROM conversations WHERE id=?", ("c" + u,)).fetchone()[0] == ws[0][0]
    assert conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0] == 2
    # nach Austritt aus allen Workspaces kein neuer Workspace
    conn.execute("DELETE FROM workspace_members WHERE user_id='u1'")
    conn.close()
    init_db(s)
    conn = connect(s.db_path)
    assert conn.execute("SELECT COUNT(*) FROM workspace_members WHERE user_id='u1'").fetchone()[0] == 0
    conn.close()


def test_legacy_direct_user_bootstrapped_on_login(app, client):
    from backend.security import hash_password, new_id, now_iso
    conn = connect(app.state.settings.db_path)
    conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)",
                 (new_id(), "z@example.org", hash_password(PASSWORD), now_iso()))
    conn.close()
    with TestClient(app, base_url="http://localhost") as c:
        c.post("/api/auth/login", json={"email": "z@example.org", "password": PASSWORD})
        assert len(c.get("/api/workspaces").json()) == 1
        assert len(c.get("/api/workspaces").json()) == 1
