"""Initial setup, login and sessions."""
from __future__ import annotations
from fastapi import Depends, HTTPException, Request, Response
from ..db import create_personal_workspace
from ..security import COOKIE_NAME, DUMMY_HASH, LoginLimiter, create_session, delete_session, hash_password, lookup_session, new_id, now_iso, purge_expired, verify_password
from .dependencies import EMAIL_RE, NO_STORE, get_conn, set_session_cookie
from .schemas import Credentials



def register_routes(app):
    settings = app.state.settings
    @app.get("/api/auth/status")
    def auth_status(request: Request, conn=Depends(get_conn)):
        user = lookup_session(conn, request.cookies.get(COOKIE_NAME))
        setup_required = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
        return {"setup_required": setup_required,
                "user": {"id": user["id"], "email": user["email"]} if user else None}

    @app.post("/api/auth/setup")
    def auth_setup(body: Credentials, request: Request, response: Response, conn=Depends(get_conn)):
        email = body.email.strip().lower()
        if not EMAIL_RE.match(email):
            raise HTTPException(422, "Bitte eine gültige E-Mail-Adresse angeben.")
        if len(body.password) < 10:
            raise HTTPException(422, "Das Passwort muss mindestens 10 Zeichen lang sein.")
        pw_hash = hash_password(body.password)
        uid = new_id()
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                conn.execute("ROLLBACK")
                raise HTTPException(409, "Die Einrichtung wurde bereits abgeschlossen.")
            conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)",
                         (uid, email, pw_hash, now_iso()))
            create_personal_workspace(conn, uid)
            token = create_session(conn, settings, uid)
            conn.execute("COMMIT")
        except HTTPException:
            raise
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        set_session_cookie(response, settings, token)
        response.headers.update(NO_STORE)
        return {"id": uid, "email": email}

    @app.post("/api/auth/login")
    def auth_login(body: Credentials, request: Request, response: Response, conn=Depends(get_conn)):
        email = body.email.strip().lower()
        ip = request.client.host if request.client else "?"
        keys = (f"ip:{ip}", f"mail:{email}")
        limiter: LoginLimiter = app.state.limiter
        if limiter.blocked(*keys):
            raise HTTPException(429, "Zu viele Anmeldeversuche. Bitte später erneut versuchen.")
        row = conn.execute("SELECT id,email,password_hash FROM users WHERE email=?", (email,)).fetchone()
        ok = verify_password(row["password_hash"] if row else DUMMY_HASH, body.password) and row is not None
        if not ok:
            limiter.fail(*keys)
            raise HTTPException(401, "E-Mail oder Passwort ist falsch.")
        limiter.reset(*keys)
        purge_expired(conn)
        token = create_session(conn, settings, row["id"])
        set_session_cookie(response, settings, token)
        response.headers.update(NO_STORE)
        return {"id": row["id"], "email": row["email"]}

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response, conn=Depends(get_conn)):
        delete_session(conn, request.cookies.get(COOKIE_NAME))
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict",
                               secure=settings.cookie_secure)
        return {"ok": True}

