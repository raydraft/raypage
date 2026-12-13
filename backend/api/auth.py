"""Initial setup, login and sessions."""
from __future__ import annotations
import ipaddress
import logging
from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response
from .. import mailer, mfa
from ..account_recovery import deliver_reset, replace_password
from ..access import active_account
from ..administration import record
from ..db import create_personal_workspace
from ..security import session_token, COOKIE_NAME, DUMMY_HASH, LoginLimiter, create_session, delete_session, hash_password, lookup_session, new_id, now_iso, purge_expired, verify_password, token_hash
from .dependencies import EMAIL_RE, NO_STORE, get_conn, secure_cookie, set_session_cookie
from .schemas import Credentials, PasswordChangeIn, PasswordResetRequestIn, PasswordResetIn, RevokeSessionsIn

login_log = logging.getLogger("uvicorn.error.raypage.login")


def _log_address(value):
    # Never include arbitrary header text or an IPv6 zone identifier in logs.
    try:
        return str(ipaddress.ip_address(value.split("%", 1)[0]))
    except ValueError:
        return "?"


def register_routes(app):
    settings = app.state.settings
    def profile(conn, user):
        result = {"id": user["id"], "email": user["email"]}
        if mfa.needs_setup(conn, user["id"]):
            result["mfa_setup_required"] = True
        return result

    @app.get("/api/auth/status")
    def auth_status(request: Request, conn=Depends(get_conn)):
        user = lookup_session(conn, session_token(request))
        setup_required = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
        return {"setup_required": setup_required,
                "user": profile(conn, user) if user else None}

    @app.post("/api/auth/setup")
    def auth_setup(body: Credentials, request: Request, response: Response, conn=Depends(get_conn)):
        email = body.email.strip().lower()
        if not EMAIL_RE.match(email):
            raise HTTPException(422, "Bitte eine gültige E-Mail-Adresse angeben.")
        if len(body.password) < 10:
            raise HTTPException(422, "Das Passwort muss mindestens 10 Zeichen lang sein.")
        pw_hash = hash_password(body.password)
        uid = new_id()
        conn.begin_write()
        try:
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                conn.execute("ROLLBACK")
                raise HTTPException(409, "Die Einrichtung wurde bereits abgeschlossen.")
            conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)",
                         (uid, email, pw_hash, now_iso()))
            create_personal_workspace(conn, uid)
            conn.execute('INSERT INTO account_controls(user_id,is_operator) VALUES(?,TRUE)', (uid,))
            record(conn, 'operator.granted', target_id=uid, actor_kind='setup')
            token = create_session(conn, settings, uid, request)
            conn.execute("COMMIT")
        except HTTPException:
            raise
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        set_session_cookie(request, response, settings, token)
        response.headers.update(NO_STORE)
        return {"id": uid, "email": email}

    @app.post("/api/auth/login")
    def auth_login(body: Credentials, request: Request, response: Response, conn=Depends(get_conn)):
        email = body.email.strip().lower()
        ip = request.client.host if request.client else "?"
        proxy = request.scope.get("raypage_proxy")

        def log_login(outcome, reason):
            login_log.info("LOGIN %s client=%s proxy=%s reason=%s", outcome,
                           _log_address(ip), _log_address(proxy) if proxy else "-", reason)

        keys = (f"ip:{ip}", f"mail:{email}")
        limiter: LoginLimiter = app.state.limiter
        blocked = limiter.blocked_key(*keys)
        if blocked is not None:
            log_login("BLOCKED", "ip_rate_limit" if blocked == keys[0] else "email_rate_limit")
            raise HTTPException(429, "Zu viele Anmeldeversuche. Bitte später erneut versuchen.")
        row = conn.execute("SELECT id,email,password_hash FROM users WHERE email=?", (email,)).fetchone()
        ok = verify_password(row["password_hash"] if row else DUMMY_HASH, body.password) and row is not None
        ok = ok and active_account(conn, row['id'])
        if not ok:
            limiter.fail(*keys)
            log_login("FAILED", "credentials")
            raise HTTPException(401, "E-Mail oder Passwort ist falsch.")
        purge_expired(conn)
        conn.begin_write()
        try:
            current = conn.execute('SELECT password_hash FROM users WHERE id=?', (row['id'],)).fetchone()
            if current is None or current['password_hash'] != row['password_hash'] or not active_account(conn, row['id']):
                log_login("FAILED", "credentials")
                raise HTTPException(401, "E-Mail oder Passwort ist falsch.")
            if mfa.enabled(conn, row['id']):
                if not body.mfa_code:
                    conn.rollback()
                    log_login("PENDING", "mfa_required")
                    response.headers.update(NO_STORE)
                    return {"mfa_required": True}
                if not app.state.mfa_limiter.consume(row['id']):
                    log_login("BLOCKED", "mfa_rate_limit")
                    raise HTTPException(429, "Zu viele Versuche. Bitte später erneut versuchen.")
                if not mfa.verify_factor(conn, settings.data_dir, row['id'], body.mfa_code):
                    limiter.fail(*keys)
                    log_login("FAILED", "mfa")
                    raise HTTPException(401, "Der Sicherheitscode ist ungültig oder wurde bereits verwendet. Bitte verwende einen neuen Code.")
            token = create_session(conn, settings, row["id"], request)
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise
        limiter.reset(*keys)
        app.state.mfa_limiter.reset(row['id'])
        set_session_cookie(request, response, settings, token)
        log_login("SUCCESS", "authenticated")
        response.headers.update(NO_STORE)
        return profile(conn, row)

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response, conn=Depends(get_conn)):
        delete_session(conn, session_token(request))
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict",
                               secure=secure_cookie(request, settings))
        return {"ok": True}


    # Separate quotas avoid locking users out of login via the public recovery form.
    reset_ip = LoginLimiter(limit=10, window=900)
    reset_email = LoginLimiter(limit=3, window=900)
    reset_global = LoginLimiter(limit=100, window=900)
    credentials_limiter = app.state.credentials_limiter
    reset_attempts = LoginLimiter(limit=20, window=300)

    @app.get("/api/auth/recovery-options")
    def recovery_options():
        return mailer.status()

    @app.post("/api/auth/password-reset/request", status_code=202)
    def request_reset(body: PasswordResetRequestIn, request: Request, background_tasks: BackgroundTasks):
        email = body.email.strip().lower()
        ip = request.client.host if request.client else '?'
        if (EMAIL_RE.match(email) and mailer.address_valid(email)
                and reset_ip.consume(ip) and reset_email.consume(token_hash(email))):
            background_tasks.add_task(deliver_reset, settings, app.state.database_lease, email, reset_global)
        return {"ok": True}

    def checked_credentials(conn, request, password):
        # Called with the write lock: a concurrent reset/revocation cannot slip
        # between validating a session/password and changing credentials.
        user = lookup_session(conn, session_token(request))
        if user is None:
            raise HTTPException(401, "Bitte anmelden.")
        # A stolen session must not exhaust the owner's independent recovery budget.
        key = token_hash(session_token(request))
        if not credentials_limiter.consume(key):
            raise HTTPException(429, "Zu viele Versuche. Bitte später erneut versuchen.")
        row = conn.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()
        if not verify_password(row['password_hash'], password):
            raise HTTPException(403, "Das aktuelle Passwort ist falsch.")
        credentials_limiter.reset(key)
        return user

    @app.post("/api/auth/password")
    def change_password(body: PasswordChangeIn, request: Request, response: Response, conn=Depends(get_conn)):
        # Reject unauthenticated requests before performing the expensive hash.
        if lookup_session(conn, session_token(request)) is None:
            raise HTTPException(401, "Bitte anmelden.")
        conn.begin_write()
        try:
            user = checked_credentials(conn, request, body.current_password)
            replace_password(conn, user['id'], hash_password(body.new_password))
            token = create_session(conn, settings, user['id'], request)
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise
        set_session_cookie(request, response, settings, token)
        return {"ok": True}

    @app.post("/api/auth/sessions/revoke-others")
    def revoke_sessions(body: RevokeSessionsIn, request: Request, conn=Depends(get_conn)):
        conn.begin_write()
        try:
            user = checked_credentials(conn, request, body.current_password)
            conn.execute('DELETE FROM sessions WHERE user_id=? AND token_hash<>?',
                         (user['id'], token_hash(session_token(request))))
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise
        return {"ok": True}

    @app.post("/api/auth/password-reset/complete")
    def complete_reset(body: PasswordResetIn, request: Request, conn=Depends(get_conn)):
        ip = request.client.host if request.client else '?'
        if not reset_attempts.consume(ip):
            raise HTTPException(429, "Zu viele Versuche. Bitte später erneut versuchen.")
        conn.begin_write()
        try:
            row = conn.execute('SELECT user_id FROM password_resets WHERE token_hash=? AND expires_at>?',
                               (token_hash(body.token), now_iso())).fetchone()
            if row is None or not active_account(conn, row['user_id']):
                raise HTTPException(400, "Der Reset-Link ist ungültig oder abgelaufen.")
            replace_password(conn, row['user_id'], hash_password(body.new_password))
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise
        # Reset is not login, and must not sign out an unrelated account in this browser.
        return {"ok": True}

    from . import mfa as mfa_api
    mfa_api.register_routes(app, checked_credentials)
