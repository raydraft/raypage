"""Authentication, workspace scope and shared HTTP helpers."""
from __future__ import annotations
import logging
import re
from fastapi import Depends, HTTPException, Request, Response
from ..config import Settings
from ..db import connect, ensure_personal_workspace
from ..security import session_token, COOKIE_NAME, lookup_session, token_hash
from ..access import RequestGrant, membership


INVITE_DAYS = 7

log = logging.getLogger("raypage")

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s.]{2,}$")

NO_STORE = {"Cache-Control": "no-store"}

DEFAULT_CONV_TITLE = "Neue Unterhaltung"


def nf(msg="Nicht gefunden."):
    return HTTPException(404, msg)

def valid_id(value: str | None) -> str:
    if not value or not UUID_RE.match(value):
        raise nf()
    return value

def get_conn(request: Request):
    lease = request.app.state.database_lease
    lease.check()
    conn = connect(request.app.state.settings.database_url, guard=lease.check)
    try:
        yield conn
    finally:
        conn.close()

def authenticated_user(request: Request, conn=Depends(get_conn)):
    user = lookup_session(conn, session_token(request))
    if user is None:
        raise HTTPException(401, "Bitte anmelden.")
    grant = RequestGrant(user['id'], token_hash(session_token(request)))
    request.state.access_grant = grant
    conn.request_grant = grant
    conn.access_guard = lambda: grant.check(conn)
    return {"id": user["id"], "email": user["email"]}


def get_user(request: Request, conn=Depends(get_conn)):
    from ..mfa import needs_setup
    user = authenticated_user(request, conn)
    if needs_setup(conn, user["id"]):
        raise HTTPException(403, "Bitte richte zuerst die Zwei-Faktor-Authentifizierung ein.")
    ensure_personal_workspace(conn, user["id"])  # Altnutzer ohne Workspace (einmalig)
    return {"id": user["id"], "email": user["email"]}

def member_role(conn, workspace_id: str, user_id: str) -> str | None:
    row = membership(conn, workspace_id, user_id)
    return row["role"] if row else None

def get_ctx(request: Request, user=Depends(get_user), conn = Depends(get_conn)):
    """Workspace-Kontext aus X-Workspace-ID oder ?workspace_id; Datenumfang nie aus Nutzerangaben im Body."""
    header = (request.headers.get("x-workspace-id") or "").strip()
    query = (request.query_params.get("workspace_id") or "").strip()
    if header and query and header != query:
        raise HTTPException(400, "Widersprüchliche Workspace-Angaben.")
    wid = header or query
    if wid:
        role = member_role(conn, valid_id(wid), user["id"])
        if role is None:
            raise nf()
    else:  # Abwärtskompatibilität: erster Workspace des Nutzers
        row = conn.execute("SELECT workspace_id, role FROM workspace_members WHERE user_id=? "
                           "ORDER BY created_at, rowid LIMIT 1", (user["id"],)).fetchone()
        if row is None:
            raise nf()
        wid, role = row["workspace_id"], row["role"]
    conn.request_grant.scope_workspace(conn, wid)
    return {**user, "workspace_id": wid, "role": role}

def require_member(conn, user, workspace_id: str) -> str:
    if getattr(conn, 'request_grant', None):
        conn.request_grant.scope_workspace(conn, valid_id(workspace_id))
    role = member_role(conn, valid_id(workspace_id), user["id"])
    if role is None:
        raise nf()
    return role

def get_write_ctx(ctx=Depends(get_ctx), conn=Depends(get_conn)):
    conn.request_grant.permission_required = 'documents.write'
    conn.check_access()
    return ctx

def get_owner_ctx(ctx=Depends(get_ctx), conn=Depends(get_conn)):
    conn.request_grant.owner_required = True
    conn.check_access()
    return ctx

def require_owner(conn, user, workspace_id: str) -> None:
    if require_member(conn, user, workspace_id) != "owner":
        raise HTTPException(403, "Nur der Besitzer des Workspaces darf das.")
    if getattr(conn, 'request_grant', None):
        conn.request_grant.scope_workspace(conn, workspace_id, owner=True)

def workspace_shape(conn, workspace_id: str, user_id: str) -> dict:
    r = conn.execute(
        "SELECT w.id,w.name,w.created_at,m.role,(SELECT COUNT(*) FROM workspace_members x WHERE x.workspace_id=w.id) AS n "
        "FROM workspaces w JOIN workspace_members m ON m.workspace_id=w.id AND m.user_id=? WHERE w.id=?",
        (user_id, workspace_id)).fetchone()
    return {"id": r["id"], "name": r["name"], "role": r["role"], "member_count": r["n"], "created_at": r["created_at"]}

def secure_cookie(request: Request, settings: Settings) -> bool:
    return settings.cookie_secure and request.scope.get("raypage_session") != "lan"


def set_session_cookie(request: Request, response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(COOKIE_NAME, token, max_age=settings.session_hours * 3600, httponly=True,
                        samesite="strict", secure=secure_cookie(request, settings), path="/")

