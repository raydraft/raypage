"""Offline account recovery. Passwords are read only from a hidden terminal prompt."""
from __future__ import annotations

import argparse
import getpass
from pathlib import Path
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.account_recovery import replace_password
from backend.config import load_settings
from backend.security import hash_password
from scripts.backup import offline_database


def reset_password(root, database_url, email, password):
    if not 10 <= len(password) <= 256:
        raise ValueError('Password must contain 10 to 256 characters')
    with offline_database(root.resolve(), database_url) as conn:
        conn.begin_write()
        try:
            row = conn.execute('SELECT id FROM users WHERE email=?', (email.strip().lower(),)).fetchone()
            if row is None:
                raise ValueError('Account not found; no account was created')
            replace_password(conn, row['id'], hash_password(password))
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--email', required=True)
    parser.add_argument('--data-dir', type=Path)
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.exit(2, 'Use an interactive terminal; passwords cannot be passed as arguments or piped.\n')
    try:
        settings = load_settings(args.data_dir)
        password = getpass.getpass('New password (10–256 characters): ')
        if password != getpass.getpass('Repeat new password: '):
            parser.exit(2, 'Passwords do not match; nothing changed.\n')
        reset_password(settings.data_dir, settings.database_url, args.email, password)
    except ValueError as exc:
        parser.exit(2, str(exc) + '\n')
    except Exception:
        parser.exit(2, 'Recovery failed. Check database availability and use the matching Raypage release.\n')
    print('Password replaced. All existing sessions and reset links were revoked.')


if __name__ == '__main__':
    main()
