"""Workspace chat-token accounting, independent of chat retention and account identity."""
from contextlib import contextmanager, closing
from contextvars import ContextVar
from datetime import datetime
from threading import Lock
from zoneinfo import ZoneInfo

from .administration import record
from .db import DATABASE_ERRORS, connect
from .security import new_id, now_iso
from .storage.lease import LeaseLost

ZONE = ZoneInfo('Europe/Berlin')
MAX_LIMIT = 10**12
_context = ContextVar('workspace_chat_meter', default=None)
_pending = {}
_pending_lock = Lock()


class BudgetError(Exception):
    def __init__(self, message, status=429):
        self.message, self.status = message, status
        super().__init__(message)


def _connection(settings, guard):
    try:
        return connect(settings.database_url, guard=guard)
    except RuntimeError:
        # The storage adapter sanitizes connection failures as RuntimeError.
        raise BudgetError('Der Tokenverbrauch konnte noch nicht gespeichert werden. Bitte versuche es später erneut.', 503) from None


def month():
    now = datetime.now(ZONE)
    following = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=ZONE)
    return now.strftime('%Y-%m'), following.isoformat()


def status(conn, workspace_id, *, details=False, history=False):
    period, resets_at = month()
    row = conn.execute('SELECT monthly_limit FROM workspace_token_budgets WHERE workspace_id=?', (workspace_id,)).fetchone()
    limit = row['monthly_limit'] if row else None
    row = conn.execute('SELECT total_tokens,unreported_requests FROM workspace_token_months WHERE workspace_id=? AND period=?',
                       (workspace_id, period)).fetchone()
    used, unknown = (row['total_tokens'], row['unreported_requests']) if row else (0, 0)
    exhausted = limit is not None and used >= limit
    blocked = limit is not None and (exhausted or unknown > 0)
    state = ('exhausted' if exhausted else 'unmetered' if blocked else
             'warning' if limit is not None and used * 5 >= limit * 4 else 'available')
    result = {'period': period, 'resets_at': resets_at, 'limited': limit is not None,
              'status': state, 'blocked': blocked}
    if details:
        result.update(monthly_limit=limit, total_tokens=used, unreported_requests=unknown)
    if history:
        result['history'] = [dict(r) for r in conn.execute('SELECT period,total_tokens,unreported_requests FROM workspace_token_months '
                                                'WHERE workspace_id=? ORDER BY period DESC LIMIT 12', (workspace_id,))]
    return result


def check(conn, workspace_id):
    current = status(conn, workspace_id)
    if current['status'] == 'exhausted':
        raise BudgetError('Das Chat-Budget dieses Workspaces ist aufgebraucht. Bitte wende dich an einen Betreiber.')
    if current['status'] == 'unmetered':
        raise BudgetError('Der KI-Dienst hat keinen vollständigen Tokenverbrauch gemeldet. Weitere Chat-Anfragen sind bei gesetztem Budget gesperrt. Bitte wende dich an einen Betreiber.')


def set_limit(conn, workspace_id, actor_id, value):
    """Operator authorization is checked by the caller under the write lock."""
    if not conn.in_transaction:
        raise RuntimeError('Budget changes require a transaction')
    if value is not None and (type(value) is not int or not 0 <= value <= MAX_LIMIT):
        raise ValueError('Invalid token budget')
    row = conn.execute('SELECT monthly_limit FROM workspace_token_budgets WHERE workspace_id=?', (workspace_id,)).fetchone()
    if (row['monthly_limit'] if row else None) == value:
        return False
    conn.execute('INSERT INTO workspace_token_budgets(workspace_id,monthly_limit,updated_at) VALUES(?,?,?) '
                 'ON CONFLICT(workspace_id) DO UPDATE SET monthly_limit=excluded.monthly_limit,updated_at=excluded.updated_at',
                 (workspace_id, value, now_iso()))
    record(conn, 'workspace.budget_changed', actor_id=actor_id, actor_kind='account' if actor_id else 'host',
           target_id=workspace_id, workspace_id=workspace_id,
           changed_fields=('monthly_token_limit',))
    return True


def recover_interrupted(conn):
    """Run once after acquiring the exclusive service lease, before accepting requests."""
    conn.begin_write()
    try:
        rows = conn.execute('DELETE FROM workspace_token_calls RETURNING workspace_id,period').fetchall()
        for row in rows:
            conn.execute('UPDATE workspace_token_months SET unreported_requests=unreported_requests+1 '
                         'WHERE workspace_id=? AND period=?', (row['workspace_id'], row['period']))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


class Meter:
    def __init__(self, settings, workspace_id, guard, access_check):
        self.settings, self.workspace_id = settings, workspace_id
        self.guard, self.access_check = guard, access_check

    def begin(self):
        key = new_id()
        try:
            self._begin(key)
        except DATABASE_ERRORS:
            # A lost commit acknowledgment may leave an admitted call even
            # though no provider request was sent. Reconcile it as zero usage.
            try:
                self.finish(key, {'total_tokens': 0})
            except (BudgetError, LeaseLost):
                pass  # Queued zero counters can be retried after recovery.
            raise
        return key

    def _begin(self, key):
        self.access_check()
        with closing(_connection(self.settings, self.guard)) as conn:
            conn.begin_write()
            try:
                self.access_check()
                check(conn, self.workspace_id)
                period, _ = month()
                conn.execute('INSERT INTO workspace_token_months(workspace_id,period) VALUES(?,?) ON CONFLICT DO NOTHING',
                             (self.workspace_id, period))
                conn.execute('INSERT INTO workspace_token_calls(id,workspace_id,period,started_at) VALUES(?,?,?,?)',
                             (key, self.workspace_id, period, now_iso()))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def finish(self, key, usage):
        # Retain exact counters for a later request if the database is temporarily
        # unavailable. The durable call row supports recovery after a restart.
        identity = (self.settings.database_url, key)
        for attempt in range(3):
            try:
                self._persist(key, usage)
                with _pending_lock:
                    _pending.pop(identity, None)
                return
            except (*DATABASE_ERRORS, BudgetError):
                with _pending_lock:
                    _pending[identity] = (self.workspace_id, usage)
                if attempt == 2:
                    raise BudgetError('Der Tokenverbrauch konnte noch nicht gespeichert werden. Bitte versuche es später erneut.', 503) from None

    def _persist(self, key, usage):
        total = usage.get('total_tokens') if isinstance(usage, dict) else None
        known = type(total) is int and 0 <= total <= 2**53 - 1
        # Provider cost still counts after membership revocation or a rejected answer.
        with closing(_connection(self.settings, self.guard)) as conn:
            conn.begin_write()
            try:
                row = conn.execute('DELETE FROM workspace_token_calls WHERE id=? AND workspace_id=? RETURNING period',
                                   (key, self.workspace_id)).fetchone()
                if row:
                    conn.execute('UPDATE workspace_token_months SET total_tokens=total_tokens+?,unreported_requests=unreported_requests+? '
                                 'WHERE workspace_id=? AND period=?', (total if known else 0, 0 if known else 1, self.workspace_id, row['period']))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise


def flush_pending(settings, guard, workspace_id=None):
    """Retry completed calls before reading status or admitting another request."""
    with _pending_lock:
        pending = [(wid, key, usage) for (url, key), (wid, usage) in _pending.items()
                   if url == settings.database_url and (workspace_id is None or wid == workspace_id)]
    for wid, key, usage in pending:
        Meter(settings, wid, guard, lambda: None).finish(key, usage)


@contextmanager
def chat_scope(settings, workspace_id, guard, access_check):
    token = _context.set(Meter(settings, workspace_id, guard, access_check))
    try:
        yield
    finally:
        _context.reset(token)


def current_meter():
    return _context.get()
