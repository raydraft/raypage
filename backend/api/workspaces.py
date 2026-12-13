"""Shared workspace membership and optional invitation delivery."""
from __future__ import annotations
from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from .. import mailer, mfa, token_budget
from ..administration import AdministrationError, cancel_jobs, change_member_role, record
from ..upload_jobs import try_cleanup_finished_jobs
from ..db import ensure_personal_workspace
from .admin import require_operator
from ..security import session_token, LoginLimiter, create_session, hash_password, lookup_session, new_id, now_iso, token_hash, verify_password
from datetime import datetime, timedelta, timezone
import secrets
from .dependencies import EMAIL_RE, INVITE_DAYS, NO_STORE, get_conn, get_user, member_role, nf, require_member, require_owner, set_session_cookie, valid_id, workspace_shape
from .schemas import AcceptIn, InviteIn, MemberRoleIn, TokenIn, WorkspaceIn



def register_routes(app):
    settings = app.state.settings
    # ---------- Workspaces ----------
    def tx_begin(conn):
        conn.begin_write()

    def tx_abort(conn):
        if conn.in_transaction:
            conn.execute("ROLLBACK")

    @app.get("/api/workspaces")
    def list_workspaces(user=Depends(get_user), conn=Depends(get_conn)):
        ids = conn.execute("SELECT workspace_id FROM workspace_members WHERE user_id=? ORDER BY created_at, rowid",
                           (user["id"],)).fetchall()
        return [workspace_shape(conn, r["workspace_id"], user["id"]) for r in ids]

    @app.post("/api/workspaces")
    def create_workspace(body: WorkspaceIn, user=Depends(require_operator), conn=Depends(get_conn)):
        name = body.name.strip()
        if not name or len(name) > 80:
            raise HTTPException(422, "Der Name muss zwischen 1 und 80 Zeichen lang sein.")
        wid, now = new_id(), now_iso()
        tx_begin(conn)
        try:
            conn.execute("INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)", (wid, name, now))
            conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,?,?)",
                         (wid, user["id"], "owner", now))
            record(conn, 'workspace.created', actor_id=user['id'], target_id=user['id'], workspace_id=wid)
            conn.execute("COMMIT")
        except BaseException:
            tx_abort(conn)
            raise
        return JSONResponse(workspace_shape(conn, wid, user["id"]), headers=NO_STORE)

    @app.get('/api/workspaces/{workspace_id}/token-budget')
    def budget_status(workspace_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_member(conn, user, workspace_id)
        token_budget.flush_pending(settings, app.state.database_lease.check, workspace_id)
        return JSONResponse(token_budget.status(conn, workspace_id, details=True), headers=NO_STORE)

    @app.get("/api/workspaces/{workspace_id}/members")
    def list_members(workspace_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_member(conn, user, workspace_id)
        return [{"id": r["id"], "email": r["email"], "role": r["role"], "created_at": r["created_at"],
                 **({"require_mfa": True} if r["require_mfa"] else {})}
                for r in conn.execute(
                    "SELECT u.id,u.email,m.role,m.created_at,m.require_mfa FROM workspace_members m JOIN users u ON u.id=m.user_id "
                    "WHERE m.workspace_id=? ORDER BY (m.role='owner') DESC, m.created_at, m.rowid", (workspace_id,))]

    @app.put("/api/workspaces/{workspace_id}/members/{member_id}/role")
    def member_role_change(workspace_id: str, member_id: str, body: MemberRoleIn,
                           user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        valid_id(member_id)
        if not body.confirmed:
            raise HTTPException(422, 'Bitte bestätige die Rollenänderung.')
        credentials = app.state.credentials_limiter
        if not credentials.consume(conn.request_grant.session_hash):
            raise HTTPException(429, 'Zu viele Versuche. Bitte später erneut versuchen.')
        password_hash = conn.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()[0]
        if not verify_password(password_hash, body.current_password):
            raise HTTPException(403, 'Das aktuelle Passwort ist falsch.')
        credentials.reset(conn.request_grant.session_hash)
        conn.begin_write()
        try:
            if conn.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()[0] != password_hash:
                raise HTTPException(401, 'Bitte anmelden.')
            changed = change_member_role(conn, workspace_id, member_id, body.role, user['id'])
            conn.execute('COMMIT')
        except AdministrationError as exc:
            conn.rollback()
            raise HTTPException(409, str(exc)) from None
        except BaseException:
            conn.rollback()
            raise
        app.state.upload_worker.wake.set()
        try_cleanup_finished_jobs(conn, settings.data_dir)
        return {'ok': True, 'changed': changed, 'role': body.role}

    @app.delete("/api/workspaces/{workspace_id}/members/{member_id}")
    def remove_member(workspace_id: str, member_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        valid_id(member_id)
        tx_begin(conn)
        try:
            if member_role(conn, workspace_id, user["id"]) != "owner":
                raise HTTPException(403, "Nur der Besitzer des Workspaces darf das.")
            membership = conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (workspace_id, member_id)).fetchone()
            if membership is None:
                raise nf("Mitglied nicht gefunden.")
            if membership['role'] == "owner":
                raise HTTPException(400, "Der Besitzer kann nicht entfernt werden.")
            conn.execute("DELETE FROM workspace_members WHERE workspace_id=? AND user_id=?", (workspace_id, member_id))
            cancel_jobs(conn, member_id, workspace_id)
            record(conn, 'member.removed', user['id'], member_id, workspace_id)
            conn.execute("COMMIT")
        except BaseException:
            tx_abort(conn)
            raise
        app.state.upload_worker.wake.set()
        try_cleanup_finished_jobs(conn, settings.data_dir)
        return {"ok": True}

    @app.get("/api/workspaces/{workspace_id}/invites")
    def list_invites(workspace_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        return [{"id": r["id"], "email": r["email"], "expires_at": r["expires_at"], "role": r["role"], "require_mfa": r["require_mfa"]} for r in conn.execute(
            "SELECT id,email,expires_at,role,require_mfa FROM workspace_invites WHERE workspace_id=? AND expires_at>? "
            "ORDER BY created_at, rowid", (workspace_id, now_iso()))]

    mail_limiter = LoginLimiter(limit=10, window=3600)

    @app.get("/api/workspaces/{workspace_id}/invitation-options")
    def invitation_options(workspace_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        options = mailer.status()
        if settings.local_origin:
            options.update(public=settings.app_origin, local=settings.local_origin)
        return options

    @app.post("/api/workspaces/{workspace_id}/invites")
    def create_invite(workspace_id: str, body: InviteIn, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        email = body.email.strip().lower()
        if not EMAIL_RE.match(email) or not mailer.address_valid(email):
            raise HTTPException(422, "Bitte eine gültige E-Mail-Adresse angeben.")
        local = settings.local_origin if body.address == "local" else None
        if body.address == "local" and not local:
            raise HTTPException(422, "Keine lokale Adresse eingerichtet.")
        if body.send_email:
            if not mailer.status()["email_available"]:
                raise HTTPException(422, "Mailversand ist nicht eingerichtet. Bitte einen Einladungslink erstellen.")
        token = secrets.token_urlsafe(32)
        iid, now = new_id(), datetime.now(timezone.utc)
        expires = (now + timedelta(days=INVITE_DAYS)).isoformat()
        tx_begin(conn)
        try:
            if member_role(conn, workspace_id, user["id"]) != "owner":
                raise HTTPException(403, "Nur der Besitzer des Workspaces darf das.")
            if conn.execute('SELECT 1 FROM users u JOIN account_controls a ON a.user_id=u.id '
                            'WHERE u.email=? AND a.disabled_at IS NOT NULL', (email,)).fetchone():
                raise HTTPException(409, 'Diese Adresse kann derzeit nicht eingeladen werden.')
            if conn.execute("SELECT 1 FROM users u JOIN workspace_members m ON m.user_id=u.id "
                            "WHERE m.workspace_id=? AND u.email=?", (workspace_id, email)).fetchone():
                raise HTTPException(409, "Diese Person ist bereits Mitglied des Workspaces.")
            if body.send_email and not mail_limiter.consume(user["id"]):
                raise HTTPException(429, "Zu viele Einladungsmails. Bitte später erneut versuchen.")
            previous = conn.execute('DELETE FROM workspace_invites WHERE workspace_id=? AND email=? RETURNING id,email,expires_at',
                                    (workspace_id, email)).fetchall()
            for invitation in previous:
                if invitation['expires_at'] > now.isoformat():
                    record(conn, 'invitation.revoked', user['id'], invitation['id'], workspace_id,
                           invitation_id=invitation['id'], invitation_email=invitation['email'])
            conn.execute('DELETE FROM workspace_invites WHERE workspace_id=? AND expires_at<=?', (workspace_id, now.isoformat()))
            conn.execute("INSERT INTO workspace_invites(id,workspace_id,email,token_hash,created_at,expires_at,created_by,role,require_mfa) "
                         "VALUES(?,?,?,?,?,?,?,?,?)", (iid, workspace_id, email, token_hash(token), now.isoformat(),
                                                   expires, user["id"], body.role, body.require_mfa))
            record(conn, 'invitation.created', user['id'], iid, workspace_id, invitation_id=iid, invitation_email=email, new_role=body.role)
            conn.execute("COMMIT")
        except BaseException:
            tx_abort(conn)
            raise
        delivery = "not_requested"
        error = None
        link = mailer.invitation_url(token, local)
        if body.send_email:
            try:
                name = conn.execute("SELECT name FROM workspaces WHERE id=?", (workspace_id,)).fetchone()["name"]
                mailer.send_invitation(email, name, token, local)
                delivery = "sent"
            except Exception:  # Never lose the committed invitation link to a delivery failure.
                delivery = "failed"
                error = "Die E-Mail konnte nicht versendet werden. Die Einladung ist gültig. Bitte den Link weitergeben."
        return JSONResponse({"id": iid, "email": email, "expires_at": expires, "role": body.role, "token": token,
                             "url": link, "email_delivery": delivery, "email_error": error}, headers=NO_STORE)

    @app.delete("/api/workspaces/{workspace_id}/invites/{invite_id}")
    def revoke_invite(workspace_id: str, invite_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        valid_id(invite_id)
        tx_begin(conn)
        try:
            if member_role(conn, workspace_id, user["id"]) != "owner":
                raise HTTPException(403, "Nur der Besitzer des Workspaces darf das.")
            invitation = conn.execute("DELETE FROM workspace_invites WHERE id=? AND workspace_id=? RETURNING email",
                                      (invite_id, workspace_id)).fetchone()
            if invitation is None:
                raise nf("Einladung nicht gefunden.")
            record(conn, 'invitation.revoked', user['id'], invite_id, workspace_id,
                   invitation_id=invite_id, invitation_email=invitation['email'])
            conn.execute("COMMIT")
        except BaseException:
            tx_abort(conn)
            raise
        return {"ok": True}

    # ---------- Einladungen (öffentlich, Token ist die Berechtigung) ----------
    invite_limiter = LoginLimiter(limit=10, window=300)
    app.state.invite_limiter = invite_limiter

    def find_invite(conn, token: str):
        if len(token) < 20:
            return None
        return conn.execute(
            "SELECT i.id,i.workspace_id,i.email,i.expires_at,i.role,i.require_mfa,w.name FROM workspace_invites i "
            "JOIN workspaces w ON w.id=i.workspace_id WHERE i.token_hash=? AND i.expires_at>?",
            (token_hash(token), now_iso())).fetchone()

    def invite_guard(request: Request, conn, token: str):
        key = f"invite:{request.client.host if request.client else '?'}"
        if invite_limiter.blocked(key):
            raise HTTPException(429, "Zu viele Versuche. Bitte später erneut versuchen.")
        inv = find_invite(conn, token)
        if inv is None:
            invite_limiter.fail(key)
            raise nf("Die Einladung ist ungültig oder abgelaufen.")
        return inv

    @app.post("/api/invites/inspect")
    def inspect_invite(body: TokenIn, request: Request, conn=Depends(get_conn)):
        inv = invite_guard(request, conn, body.token)
        return JSONResponse({"workspace_name": inv["name"], "email": inv["email"],
                             "expires_at": inv["expires_at"], "role": inv["role"], "require_mfa": inv["require_mfa"]}, headers=NO_STORE)

    @app.post("/api/invites/accept")
    def accept_invite(body: AcceptIn, request: Request, response: Response, conn=Depends(get_conn)):
        inv = invite_guard(request, conn, body.token)
        email = inv["email"]
        session_user = lookup_session(conn, session_token(request))
        pw_hash = None
        if session_user is not None:
            session_user = get_user(request, conn)
            if session_user["email"].lower() != email:
                raise HTTPException(403, "Diese Einladung gilt für eine andere E-Mail-Adresse. "
                                         "Bitte melde dich ab und öffne den Link erneut.")
            uid = session_user["id"]
            ensure_personal_workspace(conn, uid)
        else:
            if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                raise HTTPException(409, "Für diese E-Mail-Adresse existiert bereits ein Konto. "
                                         "Bitte melde dich an und öffne den Einladungslink erneut.")
            if not body.password or len(body.password) < 10:
                raise HTTPException(422, "Das Passwort muss mindestens 10 Zeichen lang sein.")
            uid, pw_hash = new_id(), hash_password(body.password)
        token = None
        tx_begin(conn)
        try:
            # Unter Schreibsperre erneut: Einladung noch gültig (nicht widerrufen/abgelaufen/verbraucht)?
            cur = conn.execute("DELETE FROM workspace_invites WHERE id=? AND token_hash=? AND expires_at>?",
                               (inv["id"], token_hash(body.token), now_iso()))
            if cur.rowcount != 1:
                raise nf("Die Einladung ist ungültig oder abgelaufen.")
            if pw_hash is not None:
                if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                    raise HTTPException(409, "Für diese E-Mail-Adresse existiert bereits ein Konto. "
                                             "Bitte melde dich an und öffne den Einladungslink erneut.")
                conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)",
                             (uid, email, pw_hash, now_iso()))
                # This account starts with the invited workspace only. Mark bootstrap
                # complete so subsequent logins cannot create an unlimited archive.
                conn.execute("INSERT INTO workspace_bootstrap(user_id) VALUES(?)", (uid,))
            elif conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone() is None:
                raise nf()
            if inv["require_mfa"] and pw_hash is None and not mfa.enabled(conn, uid):
                raise HTTPException(403, "Bitte richte zuerst die Zwei-Faktor-Authentifizierung ein.")
            if member_role(conn, inv["workspace_id"], uid):
                raise HTTPException(409, "Diese Person ist bereits Mitglied des Workspaces.")
            conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at,require_mfa) "
                         "VALUES(?,?,?,?,?)",
                         (inv["workspace_id"], uid, inv["role"], now_iso(), inv["require_mfa"]))
            if pw_hash is not None:
                token = create_session(conn, settings, uid, request)
            record(conn, 'invitation.accepted', uid, uid, inv['workspace_id'], invitation_id=inv['id'], invitation_email=email, new_role=inv['role'])
            conn.execute("COMMIT")
        except BaseException:
            tx_abort(conn)  # der Versuch verbraucht die Einladung nicht
            raise
        if token:
            set_session_cookie(request, response, settings, token)
        response.headers.update(NO_STORE)
        profile = {"id": uid, "email": email}
        if pw_hash is not None and inv["require_mfa"]:
            profile["mfa_setup_required"] = True
        return {"user": profile, "workspace_id": inv["workspace_id"]}

