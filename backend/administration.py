"""Explicit host/operator authority and transactional administrative events."""
import json

from .access import active_account, operator
from .security import new_id, now_iso
from .storage.schema import DOCUMENT_ACTIONS


class AdministrationError(ValueError):
    pass


def record(conn, action, actor_id=None, target_id=None, workspace_id=None, actor_kind='account',
           invitation_id=None, invitation_email=None, document_id=None, version_id=None,
           version_number=None, changed_fields=(), origin=None, previous_role=None, new_role=None):
    if not conn.in_transaction:
        raise RuntimeError('Administrative events must share the action transaction')
    conn.execute('INSERT INTO admin_events(id,created_at,actor_id,actor_kind,action,target_id,workspace_id,invitation_id,invitation_email,'
                 'document_id,version_id,version_number,changed_fields,origin,previous_role,new_role) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                 (new_id(), now_iso(), actor_id, actor_kind, action, target_id, workspace_id, invitation_id, invitation_email,
                  document_id, version_id, version_number, json.dumps(list(changed_fields)), origin, previous_role, new_role))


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


def set_operator(conn, target_id, enabled, actor_id=None):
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
    record(conn, 'operator.granted' if enabled else 'operator.revoked', actor_id=actor_id, target_id=target_id,
           actor_kind='account' if actor_id else 'host')
    return True


def change_member_role(conn, workspace_id, target_id, role, actor_id, *, operator_authority=False):
    from .permissions import ROLE_PERMISSIONS, permits
    if not conn.in_transaction:
        raise RuntimeError('Role changes require a transaction')
    if operator_authority:
        if not operator(conn, actor_id):
            raise AdministrationError('Nur Betreiber dürfen das.')
    else:
        actor = conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (workspace_id, actor_id)).fetchone()
        if not active_account(conn, actor_id) or actor is None or actor['role'] != 'owner':
            raise AdministrationError('Nur der Besitzer des Workspaces darf das.')
    if role not in ROLE_PERMISSIONS:
        raise AdministrationError('Ungültige Workspace-Rolle.')
    row = conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (workspace_id, target_id)).fetchone()
    if row is None:
        raise AdministrationError('Das Mitglied fehlt oder ist gesperrt.')
    target_active = active_account(conn, target_id)
    rank = {'viewer': 0, 'member': 1, 'owner': 2}
    if not target_active and rank[role] > rank[row['role']]:
        raise AdministrationError('Das Mitglied fehlt oder ist gesperrt.')
    if row['role'] == role:
        return False
    if target_id == actor_id:
        raise AdministrationError('Du kannst deine eigene Workspace-Rolle nicht ändern.')
    if row['role'] == 'owner' and role != 'owner' and conn.execute(
            "SELECT COUNT(*) FROM workspace_members WHERE workspace_id=? AND role='owner'",
            (workspace_id,)).fetchone()[0] <= 1:
        raise AdministrationError('Der letzte Eigentümer muss erhalten bleiben.')
    if target_active and row['role'] == 'owner' and role != 'owner' and conn.execute(
            "SELECT COUNT(*) FROM workspace_members m WHERE m.workspace_id=? AND m.role='owner' "
            'AND NOT EXISTS (SELECT 1 FROM account_controls a WHERE a.user_id=m.user_id AND a.disabled_at IS NOT NULL)',
            (workspace_id,)).fetchone()[0] <= 1:
        raise AdministrationError('Der letzte aktive Eigentümer muss erhalten bleiben.')
    conn.execute('UPDATE workspace_members SET role=? WHERE workspace_id=? AND user_id=?', (role, workspace_id, target_id))
    if not permits(role, 'documents.write'):
        cancel_jobs(conn, target_id, workspace_id)
    if row['role'] == 'owner':
        conn.execute('UPDATE inbox_bindings SET enabled=0,notice=? WHERE workspace_id=? AND user_id=?',
                     ('Der Eingangsordner wurde wegen eines Rechteentzugs pausiert.', workspace_id, target_id))
        invitations = conn.execute('DELETE FROM workspace_invites WHERE workspace_id=? AND created_by=? RETURNING id,email',
                                   (workspace_id, target_id)).fetchall()
        for invitation in invitations:
            record(conn, 'invitation.revoked', actor_id, invitation['id'], workspace_id,
                   invitation_id=invitation['id'], invitation_email=invitation['email'])
    record(conn, 'member.role_changed', actor_id, target_id, workspace_id, previous_role=row['role'], new_role=role)
    return True
