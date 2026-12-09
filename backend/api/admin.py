"""Instance account controls; operator privileges never grant document access."""
from datetime import datetime, timezone
import json
from uuid import UUID

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictBool

from ..access import operator
from ..administration import AdministrationError, change_account, set_operator
from ..security import verify_password
from ..storage.schema import DOCUMENT_ACTIONS, ADMIN_ACTIONS, ROLE_ACTIONS
from ..upload_jobs import try_cleanup_finished_jobs
from .dependencies import get_conn, get_user, require_owner, valid_id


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
        if action not in DOCUMENT_ACTIONS + ADMIN_ACTIONS + ROLE_ACTIONS:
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
