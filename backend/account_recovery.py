"""Password replacement and short-lived, single-use recovery links."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import logging
import secrets

from . import mailer
from .db import connect
from .security import now_iso, token_hash
from .access import active_account

RESET_MINUTES = 30
log = logging.getLogger('raypage')


def replace_password(conn, user_id, password_hash):
    """Caller holds the write transaction; invalidate every old credential together."""
    conn.execute('UPDATE users SET password_hash=? WHERE id=?', (password_hash, user_id))
    conn.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
    conn.execute('DELETE FROM password_resets WHERE user_id=?', (user_id,))
    conn.execute('DELETE FROM user_mfa WHERE user_id=? AND enabled_at IS NULL', (user_id,))


def deliver_reset(settings, lease, email, outbound_limiter):
    """Runs after the generic HTTP response; never exposes account existence or SMTP errors."""
    try:
        lease.check()
        if not mailer.status()['email_available']:
            return
        with closing(connect(settings.database_url, guard=lease.check)) as conn:
            conn.begin_write()
            try:
                user = conn.execute('SELECT id,email FROM users WHERE email=?', (email,)).fetchone()
                if user is None or not active_account(conn, user['id']):
                    conn.execute('COMMIT')
                    return
                if not outbound_limiter.consume('outbound'):
                    conn.execute('COMMIT')
                    log.warning('Password reset mail quota exhausted; no mail sent.')
                    return
                token = secrets.token_urlsafe(32)
                digest = token_hash(token)
                conn.execute('DELETE FROM password_resets WHERE expires_at<=?', (now_iso(),))
                conn.execute('DELETE FROM password_resets WHERE user_id=?', (user['id'],))
                now = datetime.now(timezone.utc)
                conn.execute('INSERT INTO password_resets(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)',
                             (digest, user['id'], now.isoformat(), (now + timedelta(minutes=RESET_MINUTES)).isoformat()))
                conn.execute('COMMIT')
            except BaseException:
                conn.rollback()
                raise
        # No database connection is held while waiting for the SMTP server.
        try:
            mailer.send_password_reset(user['email'], token)
        except Exception:
            with closing(connect(settings.database_url, guard=lease.check)) as conn:
                conn.execute('DELETE FROM password_resets WHERE token_hash=?', (digest,))
            raise
    except Exception:
        # Do not log addresses, credentials, links, or raw provider errors.
        log.warning('Password reset delivery failed; check mail and database availability.')
