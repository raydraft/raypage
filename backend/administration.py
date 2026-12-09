"""Explicit host/operator authority and transactional administrative events."""
import json

from .access import active_account, operator
from .security import new_id, now_iso
from .storage.schema import DOCUMENT_ACTIONS


class AdministrationError(ValueError):
    pass


def record(conn, action, actor_id=None, target_id=None, workspace_id=None, actor_kind='account',
           invitation_id=None, invitation_email=None, document_id=None, version_id=None,
           version_number=None, changed_fields=(), origin=None):
    if not conn.in_transaction:
        raise RuntimeError('Administrative events must share the action transaction')
    conn.execute('INSERT INTO admin_events(id,created_at,actor_id,actor_kind,action,target_id,workspace_id,invitation_id,invitation_email,'
                 'document_id,version_id,version_number,changed_fields,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                 (new_id(), now_iso(), actor_id, actor_kind, action, target_id, workspace_id, invitation_id, invitation_email,
                  document_id, version_id, version_number, json.dumps(list(changed_fields)), origin))


def record_document(conn, action, workspace_id, actor_id, document_id, *, version_id=None,
                    version_number=None, changed_fields=(), origin=None):
    """Keep stable identifiers and field names, never document text or metadata values."""
    if action not in DOCUMENT_ACTIONS or not set(changed_fields) <= {'title', 'sender', 'designation', 'document_date'}:
        raise ValueError('Invalid document event')
    if origin not in (None, 'upload', 'inbox', 'demo', 'scan'):
        raise ValueError('Invalid document event origin')
    record(conn, action, actor_id=actor_id, actor_kind='account' if actor_id else 'host',
           workspace_id=workspace_id, document_id=document_id, version_id=version_id,
           version_number=version_number, changed_fields=changed_fields, origin=origin)


def cancel_jobs(conn, user_id, workspace_id=None):
    sql = "UPDATE upload_jobs SET status='failed',stage='failed',error=?,updated_at=? WHERE user_id=? AND status IN ('queued','running')"
    args = ['Der Auftrag wurde wegen eines Rechteentzugs beendet.', now_iso(), user_id]
    if workspace_id:
        sql += ' AND workspace_id=?'
        args.append(workspace_id)
    conn.execute(sql, args)


def change_account(conn, target_id, disabled, actor_id=None):
    """Caller holds WRITE_LOCK and verifies operator credentials, or holds host maintenance locks."""
    if not conn.in_transaction:
        raise RuntimeError('Account changes require a transaction')
    if not conn.execute('SELECT 1 FROM users WHERE id=?', (target_id,)).fetchone():
        raise AdministrationError('Konto nicht gefunden.')
    if disabled and actor_id == target_id:
        raise AdministrationError('Du kannst dein eigenes Konto nicht sperren.')
    current = not active_account(conn, target_id)
    if current == disabled:
        return False
    if disabled and operator(conn, target_id) and conn.execute(
            'SELECT COUNT(*) FROM account_controls WHERE is_operator AND disabled_at IS NULL').fetchone()[0] <= 1:
        raise AdministrationError('Der letzte aktive Betreiber kann nicht gesperrt werden.')
    conn.execute('INSERT INTO account_controls(user_id,disabled_at) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET disabled_at=excluded.disabled_at',
                 (target_id, now_iso() if disabled else None))
    if disabled:
        conn.execute('DELETE FROM sessions WHERE user_id=?', (target_id,))
        conn.execute('DELETE FROM password_resets WHERE user_id=?', (target_id,))
        invitations = conn.execute('DELETE FROM workspace_invites WHERE created_by=? OR email=(SELECT email FROM users WHERE id=?) '
                                   'RETURNING id,workspace_id,email', (target_id, target_id)).fetchall()
        for invitation in invitations:
            # Workspace owners see the automatic revocation, not an unrelated
            # operator's identity. The instance account event retains the actor.
            record(conn, 'invitation.revoked', target_id=invitation['id'], workspace_id=invitation['workspace_id'],
                   actor_kind='host', invitation_id=invitation['id'], invitation_email=invitation['email'])
        cancel_jobs(conn, target_id)
        conn.execute('UPDATE inbox_bindings SET enabled=0,notice=? WHERE user_id=?',
                     ('Der Eingangsordner wurde wegen einer Kontosperre pausiert.', target_id))
    record(conn, 'account.disabled' if disabled else 'account.enabled', actor_id, target_id,
           actor_kind='account' if actor_id else 'host')
    return True


def set_operator(conn, target_id, enabled):
    if not conn.in_transaction:
        raise RuntimeError('Operator changes require a transaction')
    if (not conn.execute('SELECT 1 FROM users WHERE id=?', (target_id,)).fetchone()
            or (enabled and not active_account(conn, target_id))):
        raise AdministrationError('Das Konto fehlt oder ist gesperrt.')
    row = conn.execute('SELECT is_operator FROM account_controls WHERE user_id=?', (target_id,)).fetchone()
    current = bool(row and row['is_operator'])
    if current == enabled:
        return False
    if not enabled and active_account(conn, target_id) and conn.execute('SELECT COUNT(*) FROM account_controls WHERE is_operator AND disabled_at IS NULL').fetchone()[0] <= 1:
        raise AdministrationError('Die Rechte des letzten aktiven Betreibers können nicht entzogen werden.')
    conn.execute('INSERT INTO account_controls(user_id,is_operator) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET is_operator=excluded.is_operator',
                 (target_id, enabled))
    # Privilege changes require a fresh login; old sessions never gain operator rights.
    conn.execute('DELETE FROM sessions WHERE user_id=?', (target_id,))
    conn.execute('DELETE FROM password_resets WHERE user_id=?', (target_id,))
    record(conn, 'operator.granted' if enabled else 'operator.revoked', target_id=target_id, actor_kind='host')
    return True
