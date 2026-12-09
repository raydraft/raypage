"""Instance account controls; operator privileges never grant document access."""
from datetime import datetime, timezone
import json
from uuid import UUID
from typing import Annotated

from fastapi import Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from ..access import operator
from .. import token_budget
from ..administration import AdministrationError, change_account, change_member_role, set_operator
from ..security import verify_password, new_id, now_iso
from ..access import active_account
from ..storage.schema import DOCUMENT_ACTIONS, ADMIN_ACTIONS, ROLE_ACTIONS, BUDGET_ACTIONS
from ..upload_jobs import try_cleanup_finished_jobs
from .dependencies import EMAIL_RE, NO_STORE, get_conn, get_user, require_owner, valid_id, nf
from .schemas import MemberRoleIn, TokenBudgetIn


class AdminWorkspaceIn(BaseModel):
    monthly_limit: Annotated[StrictInt, Field(ge=0, le=10**12)] | None = None
    name: str = Field(min_length=1, max_length=80)
    owner_email: str = Field(max_length=254)
    personal: StrictBool = False


class AccountStateIn(BaseModel):
    disabled: StrictBool
    confirmed: StrictBool
    current_password: str = Field(max_length=256)


class OperatorStateIn(BaseModel):
    is_operator: StrictBool
    confirmed: StrictBool
    current_password: str = Field(max_length=256)


def require_operator(user=Depends(get_user), conn=Depends(get_conn)):
    conn.request_grant.operator_required = True
    conn.check_access()
    return user


def events(conn, before, workspace_id=None, action=None, since=None, until=None):
    where, args = [], []
    if workspace_id:
        where.append('e.workspace_id=?')
        args.append(workspace_id)
    else:
        # Instance operators do not gain access to document activity.
        where.append("e.document_id IS NULL AND e.action NOT LIKE 'document.%'")
    if before != '0':
        try:
            if str(UUID(before)) != before:
                raise ValueError
        except ValueError:
            raise HTTPException(422, 'Ungültiger Protokoll-Cursor.') from None
        # A visible event's random ID is the cursor. Never expose global sequence
        # values or resolve another workspace's/hidden document event as a boundary.
        boundary = conn.execute('SELECT e.rowid FROM admin_events e WHERE ' + ' AND '.join(where) + ' AND e.id=?',
                                [*args, before]).fetchone()
        if boundary is None:
            raise HTTPException(422, 'Ungültiger Protokoll-Cursor.')
        where.append('e.rowid<?')
        args.append(boundary['rowid'])
    if action:
        if action not in DOCUMENT_ACTIONS + ADMIN_ACTIONS + ROLE_ACTIONS + BUDGET_ACTIONS:
            raise HTTPException(422, 'Ungültige Protokollaktion.')
        where.append('e.action=?')
        args.append(action)
    for boundary in (since, until):
        if boundary is not None and boundary.tzinfo is None:
            raise HTTPException(422, 'Der Zeitraum benötigt eine Zeitzone.')
    if since is not None and until is not None and since >= until:
        raise HTTPException(422, 'Das Ende muss nach dem Beginn liegen.')
    for value, comparison in ((since, '>='), (until, '<')):
        if value is not None:
            where.append(f'e.created_at::timestamptz{comparison}?::timestamptz')
            try:
                args.append(value.astimezone(timezone.utc).isoformat())
            except (OverflowError, ValueError):
                raise HTTPException(422, 'Ungültiger Protokollzeitraum.') from None
    sql = ('SELECT e.*,a.email AS actor_email,t.email AS target_email,'
           'd.title AS document_title FROM admin_events e '
           'LEFT JOIN documents d ON d.id=e.document_id AND d.workspace_id=e.workspace_id AND d.purge_pending=0 '
           'LEFT JOIN users a ON a.id=e.actor_id LEFT JOIN users t ON t.id=e.target_id')
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    rows = conn.execute(sql + ' ORDER BY e.rowid DESC LIMIT 101', args).fetchall()
    items = [{**{key: r[key] for key in r.keys() if key != 'rowid'},
              'changed_fields': json.loads(r['changed_fields'])} for r in rows[:100]]
    return {'items': items, 'next_cursor': rows[99]['id'] if len(rows) > 100 else None}


def register_routes(app):
    credentials = app.state.credentials_limiter

    @app.post('/api/admin/workspaces')
    def provision_workspace(body: AdminWorkspaceIn, user=Depends(require_operator), conn=Depends(get_conn)):
        from ..administration import record
        name, email = body.name.strip(), body.owner_email.strip().lower()
        if not name or not EMAIL_RE.match(email):
            raise HTTPException(422, 'Bitte Workspace-Namen und gültige E-Mail-Adresse angeben.')
        wid, now = new_id(), now_iso()
        conn.begin_write()
        try:
            owner = conn.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
            if not owner or not active_account(conn, owner['id']):
                raise HTTPException(404, 'Das Konto fehlt oder ist gesperrt.')
            conn.execute('INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)', (wid, name, now))
            conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,'owner',?)",
                         (wid, owner['id'], now))
            # Provisioning another account's archive does not give the operator membership.
            limit = body.monthly_limit
            token_budget.set_limit(conn, wid, user['id'], limit)
            record(conn, 'workspace.created', actor_id=user['id'], target_id=owner['id'], workspace_id=wid)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return JSONResponse({'id': wid, 'name': name, 'monthly_limit': limit}, headers=NO_STORE)

    @app.get('/api/admin/workspaces')
    def budget_workspaces(user=Depends(require_operator), conn=Depends(get_conn)):
        # Owner addresses distinguish identically named personal workspaces.
        token_budget.flush_pending(app.state.settings, app.state.database_lease.check)
        period, _ = token_budget.month()
        rows = [dict(r) for r in conn.execute(
            "SELECT w.id,w.name,? AS period,b.monthly_limit,COALESCE(t.total_tokens,0) AS total_tokens,"
            "COALESCE(t.unreported_requests,0) AS unreported_requests,"
            "ARRAY(SELECT u.email FROM workspace_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.workspace_id=w.id AND m.role='owner' ORDER BY u.email) AS owner_emails "
            "FROM workspaces w LEFT JOIN workspace_token_budgets b ON b.workspace_id=w.id "
            "LEFT JOIN workspace_token_months t ON t.workspace_id=w.id AND t.period=? "
            "ORDER BY w.name,w.id", (period, period))]
        return JSONResponse(rows, headers=NO_STORE)

    def budget_workspace(conn, workspace_id):
        valid_id(workspace_id)
        if not conn.execute('SELECT 1 FROM workspaces WHERE id=?', (workspace_id,)).fetchone():
            raise nf()
        token_budget.flush_pending(app.state.settings, app.state.database_lease.check, workspace_id)

    @app.get('/api/admin/workspaces/{workspace_id}/token-budget')
    def budget_status(workspace_id: str, user=Depends(require_operator), conn=Depends(get_conn)):
        budget_workspace(conn, workspace_id)
        return JSONResponse(token_budget.status(conn, workspace_id, details=True, history=True), headers=NO_STORE)

    @app.put('/api/admin/workspaces/{workspace_id}/token-budget')
    def budget_update(workspace_id: str, body: TokenBudgetIn, user=Depends(require_operator), conn=Depends(get_conn)):
        budget_workspace(conn, workspace_id)
        conn.begin_write()
        try:
            changed = token_budget.set_limit(conn, workspace_id, user['id'], body.monthly_limit)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return JSONResponse({**token_budget.status(conn, workspace_id, details=True, history=True), 'changed': changed}, headers=NO_STORE)

    @app.get('/api/admin/workspace-roles')
    def role_workspaces(user=Depends(require_operator), conn=Depends(get_conn)):
        rows = [dict(r) for r in conn.execute(
            "SELECT w.id,w.name,ARRAY(SELECT u.email FROM workspace_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.workspace_id=w.id AND m.role='owner' ORDER BY u.email) AS owner_emails "
            "FROM workspaces w ORDER BY w.name,w.id")]
        return JSONResponse(rows, headers=NO_STORE)

    def role_workspace(conn, workspace_id):
        valid_id(workspace_id)
        if not conn.execute('SELECT 1 FROM workspaces WHERE id=?', (workspace_id,)).fetchone():
            raise nf()

    @app.get('/api/admin/workspaces/{workspace_id}/members')
    def role_members(workspace_id: str, user=Depends(require_operator), conn=Depends(get_conn)):
        role_workspace(conn, workspace_id)
        rows = [dict(r) for r in conn.execute(
            "SELECT u.id,u.email,m.role,m.created_at FROM workspace_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.workspace_id=? ORDER BY (m.role='owner') DESC,m.created_at,m.rowid", (workspace_id,))]
        return JSONResponse(rows, headers=NO_STORE)

    @app.put('/api/admin/workspaces/{workspace_id}/members/{member_id}/role')
    def role_change(workspace_id: str, member_id: str, body: MemberRoleIn,
                    user=Depends(require_operator), conn=Depends(get_conn)):
        role_workspace(conn, workspace_id)
        valid_id(member_id)
        if not body.confirmed:
            raise HTTPException(422, 'Bitte bestätige die Rollenänderung.')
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
            changed = change_member_role(conn, workspace_id, member_id, body.role, user['id'], operator_authority=True)
            conn.commit()
        except AdministrationError as exc:
            conn.rollback()
            raise HTTPException(409, str(exc)) from None
        except BaseException:
            conn.rollback()
            raise
        app.state.upload_worker.wake.set()
        try_cleanup_finished_jobs(conn, app.state.settings.data_dir)
        return JSONResponse({'ok': True, 'changed': changed, 'role': body.role}, headers=NO_STORE)

    @app.get('/api/admin/updates')
    def updates(user=Depends(require_operator)):
        return app.state.update_checker.status()

    @app.post('/api/admin/updates/check')
    def check_updates(user=Depends(require_operator)):
        return app.state.update_checker.status(force=True)

    @app.get('/api/admin/status')
    def status(user=Depends(get_user), conn=Depends(get_conn)):
        configured = conn.execute('SELECT 1 FROM account_controls WHERE is_operator AND disabled_at IS NULL LIMIT 1').fetchone()
        return {'is_operator': operator(conn, user['id']), 'operator_setup_required': configured is None}

    @app.get('/api/admin/accounts')
    def accounts(after: int = Query(default=0, ge=0, le=2**63-1), user=Depends(require_operator), conn=Depends(get_conn)):
        rows = conn.execute('SELECT u.rowid,u.id,u.email,u.created_at,a.disabled_at,COALESCE(a.is_operator,FALSE) AS is_operator '
                            'FROM users u LEFT JOIN account_controls a ON a.user_id=u.id WHERE u.rowid>? '
                            'ORDER BY u.rowid LIMIT 101', (after,)).fetchall()
        return {'items': [dict(r) for r in rows[:100]], 'next_cursor': rows[99]['rowid'] if len(rows) > 100 else None}

    @app.post('/api/admin/accounts/{user_id}/state')
    def account_state(user_id: str, body: AccountStateIn, user=Depends(require_operator), conn=Depends(get_conn)):
        valid_id(user_id)
        if not body.confirmed:
            raise HTTPException(422, 'Bitte bestätige die Kontoänderung.')
        if not credentials.consume(conn.request_grant.session_hash):
            raise HTTPException(429, 'Zu viele Versuche. Bitte später erneut versuchen.')
        # Argon2 runs before the global write lock; the verified hash is rechecked under it.
        password_hash = conn.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()[0]
        if not verify_password(password_hash, body.current_password):
            raise HTTPException(403, 'Das aktuelle Passwort ist falsch.')
        credentials.reset(conn.request_grant.session_hash)
        conn.begin_write()
        try:
            if conn.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()[0] != password_hash:
                raise HTTPException(401, 'Bitte anmelden.')
            changed = change_account(conn, user_id, body.disabled, actor_id=user['id'])
            account = dict(conn.execute('SELECT u.id,u.email,a.disabled_at,COALESCE(a.is_operator,FALSE) AS is_operator '
                                        'FROM users u LEFT JOIN account_controls a ON a.user_id=u.id WHERE u.id=?', (user_id,)).fetchone())
            conn.execute('COMMIT')
        except AdministrationError as exc:
            conn.rollback()
            raise HTTPException(409, str(exc)) from None
        except BaseException:
            conn.rollback()
            raise
        app.state.upload_worker.wake.set()
        if changed and body.disabled:
            try_cleanup_finished_jobs(conn, app.state.settings.data_dir)
        return {'ok': True, 'changed': changed, 'account': account}

    @app.post('/api/admin/accounts/{user_id}/operator')
    def operator_state(user_id: str, body: OperatorStateIn, user=Depends(require_operator), conn=Depends(get_conn)):
        valid_id(user_id)
        if user_id == user['id']:
            raise HTTPException(409, 'Du kannst deine eigenen Betreiberrechte nicht ändern.')
        if not body.confirmed:
            raise HTTPException(422, 'Bitte bestätige die Rollenänderung.')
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
            changed = set_operator(conn, user_id, body.is_operator, actor_id=user['id'])
            account = dict(conn.execute('SELECT u.id,u.email,a.disabled_at,COALESCE(a.is_operator,FALSE) AS is_operator FROM users u '
                                        'LEFT JOIN account_controls a ON a.user_id=u.id WHERE u.id=?', (user_id,)).fetchone())
            conn.execute('COMMIT')
        except AdministrationError as exc:
            conn.rollback()
            raise HTTPException(409, str(exc)) from None
        except BaseException:
            conn.rollback()
            raise
        return {'ok': True, 'changed': changed, 'account': account}

    @app.get('/api/admin/events')
    def all_events(before: str = Query(default='0', max_length=36), user=Depends(require_operator), conn=Depends(get_conn)):
        return events(conn, before)

    @app.get('/api/workspaces/{workspace_id}/events')
    def workspace_events(workspace_id: str, before: str = Query(default='0', max_length=36),
                         action: str | None = Query(default=None, max_length=80),
                         since: datetime | None = None, until: datetime | None = None,
                         user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        return events(conn, before, workspace_id, action, since, until)
