"""Revalidate account/session/workspace grants at writes and response publication."""
from contextlib import closing
from dataclasses import dataclass
from .permissions import permits


class AccessRevoked(Exception):
    def __init__(self, status=401, message='Bitte anmelden.'):
        super().__init__(message)
        self.status, self.message = status, message


def active_account(conn, user_id):
    return conn.execute('SELECT 1 FROM users u WHERE u.id=? AND NOT EXISTS '
                        '(SELECT 1 FROM account_controls a WHERE a.user_id=u.id AND a.disabled_at IS NOT NULL)',
                        (user_id,)).fetchone() is not None


def membership(conn, workspace_id, user_id):
    return conn.execute('SELECT m.rowid,m.role FROM workspace_members m WHERE m.workspace_id=? AND m.user_id=? '
                        'AND NOT EXISTS (SELECT 1 FROM account_controls a WHERE a.user_id=m.user_id AND a.disabled_at IS NOT NULL)',
                        (workspace_id, user_id)).fetchone()


def operator(conn, user_id):
    return conn.execute('SELECT 1 FROM account_controls WHERE user_id=? AND is_operator AND disabled_at IS NULL',
                        (user_id,)).fetchone() is not None


@dataclass(repr=False)
class RequestGrant:
    user_id: str
    session_hash: str
    workspace_id: str | None = None
    membership_id: int | None = None
    owner_required: bool = False
    operator_required: bool = False
    permission_required: str | None = None

    def check(self, conn):
        from .security import now_iso
        if not active_account(conn, self.user_id) or not conn.execute(
                'SELECT 1 FROM sessions WHERE token_hash=? AND user_id=? AND expires_at>?',
                (self.session_hash, self.user_id, now_iso())).fetchone():
            raise AccessRevoked()
        if self.operator_required and not operator(conn, self.user_id):
            raise AccessRevoked(403, 'Diese Funktion ist dem Betreiber vorbehalten.')
        if self.workspace_id:
            row = membership(conn, self.workspace_id, self.user_id)
            if row is None or row['rowid'] != self.membership_id:
                raise AccessRevoked(404, 'Nicht gefunden.')
            if self.owner_required and row['role'] != 'owner':
                raise AccessRevoked(403, 'Nur der Besitzer des Workspaces darf das.')
            if self.permission_required and not permits(row['role'], self.permission_required):
                raise AccessRevoked(403, 'Deine Workspace-Rolle erlaubt diese Aktion nicht.')

    def scope_workspace(self, conn, workspace_id, owner=False):
        self.check(conn)
        row = membership(conn, workspace_id, self.user_id)
        if row is None:
            raise AccessRevoked(404, 'Nicht gefunden.')
        if self.workspace_id and (self.workspace_id != workspace_id or self.membership_id != row['rowid']):
            raise AccessRevoked(404, 'Nicht gefunden.')
        self.workspace_id, self.membership_id = workspace_id, row['rowid']
        self.owner_required = self.owner_required or owner
        self.check(conn)


class ResponseAccessMiddleware:
    """Check immediately before HTTP headers. Already-started streams may finish."""
    def __init__(self, app, settings):
        self.app, self.settings = app, settings

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        denied = False

        async def checked_send(message):
            nonlocal denied
            if denied:
                return
            grant = scope.get('state', {}).get('access_grant')
            if message['type'] == 'http.response.start' and message['status'] < 400 and grant:
                from starlette.concurrency import run_in_threadpool
                from starlette.responses import JSONResponse
                from .db import connect
                def verify():
                    scope['app'].state.database_lease.check()
                    with closing(connect(self.settings.database_url)) as conn:
                        grant.check(conn)
                try:
                    await run_in_threadpool(verify)
                except AccessRevoked as exc:
                    denied = True
                    await JSONResponse({'detail': exc.message}, status_code=exc.status,
                                       headers={'Cache-Control': 'no-store'})(scope, receive, send)
                    return
                except Exception:
                    denied = True
                    await JSONResponse({'detail': 'Die Zugriffsprüfung ist derzeit nicht verfügbar.'}, status_code=503,
                                       headers={'Cache-Control': 'no-store'})(scope, receive, send)
                    return
            await send(message)
        await self.app(scope, receive, checked_send)
