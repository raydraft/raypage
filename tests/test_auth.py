from fastapi.testclient import TestClient

from backend.main import create_app
from backend import __version__
from conftest import PASSWORD


def test_health_public_and_no_secrets(app):
    with TestClient(app, base_url="http://localhost") as c:
        r = c.get("/api/health")
        assert r.json() == {"ok": True, "worker_ready": True, "version": __version__, "token_configured": True, "configured": True, "provider": "hetzner", "chat_model": "chat-x", "embedding_model": "emb-y"}


def test_status_setup_login_logout(app):
    with TestClient(app, base_url="http://localhost") as c:
        assert c.get("/api/auth/status").json() == {"setup_required": True, "user": None}
        assert c.post("/api/auth/setup", json={"email": "a@example.org", "password": "short"}).status_code == 422
        r = c.post("/api/auth/setup", json={"email": "A@Example.org", "password": PASSWORD})
        assert r.status_code == 200 and r.json()["email"] == "a@example.org"
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        st = c.get("/api/auth/status").json()
        assert st["setup_required"] is False and st["user"]["email"] == "a@example.org"
        # zweites Setup verboten
        assert c.post("/api/auth/setup", json={"email": "b@example.org", "password": PASSWORD}).status_code == 409
        token = c.cookies.get("fundstelle_session")
        assert c.post("/api/auth/logout").json() == {"ok": True}
        assert c.get("/api/documents").status_code == 401
        c.cookies.set("fundstelle_session", token)  # alte Session ist serverseitig ungültig
        assert c.get("/api/documents").status_code == 401
        c.cookies.clear()
        assert c.post("/api/auth/login", json={"email": "a@example.org", "password": PASSWORD}).status_code == 200
        assert c.get("/api/documents").status_code == 200


def test_login_generic_error_and_rate_limit(app):
    with TestClient(app, base_url="http://localhost") as c:
        c.post("/api/auth/setup", json={"email": "a@example.org", "password": PASSWORD})
        c.post("/api/auth/logout")
        msgs = set()
        for i in range(5):
            r = c.post("/api/auth/login", json={"email": "a@example.org" if i % 2 else "x@example.org",
                                                "password": "wrong-password-1"})
            assert r.status_code == 401
            msgs.add(r.json()["detail"])
        assert len(msgs) == 1
        assert c.post("/api/auth/login", json={"email": "a@example.org", "password": PASSWORD}).status_code == 429


def test_validation_error_does_not_echo_password(app):
    with TestClient(app, base_url="http://localhost") as c:
        r = c.post("/api/auth/login", json={"email": 5, "password": "geheim-geheim"})
        assert r.status_code == 422 and "geheim" not in r.text


def test_foreign_and_dev_origins_rejected_but_same_allowed(client):
    assert client.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/auth/logout", headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/conversations", headers={"Origin": "http://localhost"}).status_code == 200
    assert client.post("/api/conversations", headers={"Origin": "http://localhost:5173"}).status_code == 403
    assert client.get("/api/documents", headers={"Origin": "https://evil.example"}).status_code == 200


def test_app_origin_env(tmp_path, monkeypatch, fake_rag):
    monkeypatch.setenv("APP_ORIGIN", "https://raypage.example")
    app = create_app(tmp_path / "d")
    with TestClient(app, base_url="https://raypage.example") as c:
        assert c.post("/api/auth/logout", headers={"Origin": "https://raypage.example"}).status_code == 200
    with TestClient(app, base_url="http://testserver") as c:  # testserver ist in Produktion nicht erlaubt
        assert c.get("/api/health").status_code == 400


def test_dns_rebinding_host_rejected_before_setup(app):
    with TestClient(app, base_url="http://evil.example") as c:
        for headers in ({}, {"Host": "evil.example:8000"}, {"Host": "localhost.evil.example"}):
            r = c.get("/api/auth/status", headers=headers)
            assert r.status_code == 400 and "no-store" in r.headers["cache-control"]
        r = c.post("/api/auth/setup", json={"email": "a@example.org", "password": PASSWORD})
        assert r.status_code == 400
    for host in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000"):
        with TestClient(app, base_url="http://" + host) as c:
            assert c.get("/api/auth/status").status_code == 200, host
    with TestClient(app, base_url="http://localhost") as c:
        assert c.get("/api/auth/status").json()["setup_required"] is True


def test_api_responses_are_no_store(client):
    cid = client.post("/api/conversations").json()["id"]
    for url in ("/api/auth/status", "/api/health", "/api/documents", "/api/conversations",
                f"/api/conversations/{cid}/messages", "/api/nope"):
        assert "no-store" in client.get(url).headers["cache-control"], url
    assert "no-store" in client.post("/api/auth/logout").headers["cache-control"]
    assert "no-store" in client.get("/api/documents").headers["cache-control"]


def test_body_size_cap(client):
    big = b"x" * (1024 * 1024 + 10)
    r = client.post("/api/chat", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413
    r = client.post("/api/documents", files={"file": ("a.pdf", b"%PDF-" + b"0" * (27 * 1024 * 1024))})
    assert r.status_code == 413


def test_unknown_api_is_404_and_static_traversal(client):
    assert client.get("/api/nope").status_code == 404
    assert client.post("/api/nope").status_code == 404
    r = client.get("/..%2f..%2fpyproject.toml")
    assert r.status_code == 404
    assert "[project]" not in r.text
    assert client.get("/%2e%2e/%2e%2e/pyproject.toml").status_code == 404
    assert "[project]" not in client.get("/%2e%2e/%2e%2e/pyproject.toml").text
