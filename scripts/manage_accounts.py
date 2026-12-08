"""Host-only account and operator administration; requires a stopped archive."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.administration import AdministrationError, change_account, set_operator
from backend.config import load_settings
from backend.storage.postgres import initialize
from backend.upload_jobs import try_cleanup_finished_jobs
from scripts.backup import offline_database


def manage(root, database_url, action, email=None):
    with offline_database(root.resolve(), database_url) as conn:
        initialize(conn)
        if action == 'list':
            return [dict(row) for row in conn.execute('SELECT u.id,u.email,a.disabled_at,COALESCE(a.is_operator,FALSE) AS is_operator '
                                                      'FROM users u LEFT JOIN account_controls a ON a.user_id=u.id ORDER BY u.rowid')]
        conn.begin_write()
        try:
            row = conn.execute('SELECT id FROM users WHERE email=?', (email.strip().lower(),)).fetchone()
            if row is None:
                raise AdministrationError('Konto nicht gefunden.')
            if action in ('grant-operator', 'revoke-operator'):
                changed = set_operator(conn, row['id'], action == 'grant-operator')
            else:
                changed = change_account(conn, row['id'], action == 'disable')
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise
        if action == 'disable' and changed:
            try_cleanup_finished_jobs(conn, root)
        return {'ok': True, 'changed': changed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['list', 'grant-operator', 'revoke-operator', 'disable', 'enable'])
    parser.add_argument('--email')
    parser.add_argument('--data-dir', type=Path)
    args = parser.parse_args()
    if args.action != 'list' and not args.email:
        parser.error('--email is required for account changes')
    try:
        settings = load_settings(args.data_dir)
        result = manage(settings.data_dir, settings.database_url, args.action, args.email)
    except (ValueError, RuntimeError) as exc:
        parser.exit(2, str(exc) + '\n')
    except Exception:
        parser.exit(2, 'Account administration failed; check the stopped archive and database.\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
