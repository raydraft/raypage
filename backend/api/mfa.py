"""Optional account MFA enrollment, verification and recovery-code replacement."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
import pyotp

from .. import mfa
from ..administration import record
from ..security import session_token, create_session, lookup_session, new_id, now_iso, token_hash
from .dependencies import get_conn, authenticated_user, set_session_cookie


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=256)


class FactorIn(PasswordIn):
    code: str = Field(min_length=1, max_length=100)


class ConfirmIn(FactorIn):
    setup_id: str = Field(min_length=36, max_length=36)


class CancelIn(BaseModel):
    setup_id: str = Field(min_length=36, max_length=36)


def register_routes(app, checked_credentials):
    settings = app.state.settings
    attempts = app.state.mfa_limiter

    @contextmanager
    def confirmed(conn, request, password):
        conn.begin_write()
        try:
            yield checked_credentials(conn, request, password)
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise

    def rotate_sessions(conn, user_id, request):
        conn.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
        conn.execute('DELETE FROM password_resets WHERE user_id=?', (user_id,))
        return create_session(conn, settings, user_id, request)

    def require_factor(conn, user_id, code):
        if not attempts.consume(user_id):
            raise HTTPException(429, "Zu viele Versuche. Bitte später erneut versuchen.")
        if not mfa.verify_factor(conn, settings.data_dir, user_id, code):
            raise HTTPException(403, "Der Sicherheitscode ist ungültig oder wurde bereits verwendet. Bitte verwende einen neuen Code.")

    @app.get('/api/auth/mfa')
    def status(user=Depends(authenticated_user), conn=Depends(get_conn)):
        return {**({'required': True} if mfa.required(conn, user['id']) else {}),
                'enabled': bool(mfa.enabled(conn, user['id'])), 'recovery_codes_remaining':
                conn.execute('SELECT COUNT(*) FROM mfa_recovery_codes WHERE user_id=?', (user['id'],)).fetchone()[0]}

    @app.post('/api/auth/mfa/setup')
    def setup(body: PasswordIn, request: Request, conn=Depends(get_conn)):
        with confirmed(conn, request, body.current_password) as user:
            if mfa.enabled(conn, user['id']):
                raise HTTPException(409, 'Die Zwei-Faktor-Authentifizierung ist bereits aktiviert.')
            mfa.purge_pending(conn)
            mfa.validate_secrets(conn, settings.data_dir)
            secret, setup_id = pyotp.random_base32(), new_id()
            encrypted = mfa.encrypt_secret(settings.data_dir, user['id'], secret)
            expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
            conn.execute('INSERT INTO user_mfa(user_id,secret,setup_id,setup_session_hash,setup_expires_at) VALUES(?,?,?,?,?) '
                         'ON CONFLICT(user_id) DO UPDATE SET secret=excluded.secret,setup_id=excluded.setup_id,'
                         'setup_session_hash=excluded.setup_session_hash,setup_expires_at=excluded.setup_expires_at',
                         (user['id'], encrypted, setup_id, token_hash(session_token(request)), expires))
            qr = mfa.provisioning(secret, user['email'])
        return {'setup_id': setup_id, 'secret': secret, 'qr_image': qr, 'expires_at': expires}

    @app.post('/api/auth/mfa/setup/cancel')
    def cancel(body: CancelIn, request: Request, conn=Depends(get_conn)):
        conn.begin_write()
        try:
            user = lookup_session(conn, session_token(request))
            if user is None:
                raise HTTPException(401, 'Bitte anmelden.')
            conn.execute('DELETE FROM user_mfa WHERE user_id=? AND setup_id=? AND enabled_at IS NULL AND setup_session_hash=?',
                         (user['id'], body.setup_id, token_hash(session_token(request))))
            conn.execute('COMMIT')
        except BaseException:
            conn.rollback()
            raise
        return {'ok': True}

    @app.post('/api/auth/mfa/enable')
    def enable(body: ConfirmIn, request: Request, response: Response, conn=Depends(get_conn)):
        with confirmed(conn, request, body.current_password) as user:
            row = conn.execute('SELECT * FROM user_mfa WHERE user_id=? AND enabled_at IS NULL AND setup_id=? '
                               'AND setup_session_hash=? AND setup_expires_at>?',
                               (user['id'], body.setup_id, token_hash(session_token(request)), now_iso())).fetchone()
            if row is None:
                raise HTTPException(409, 'Die MFA-Einrichtung ist abgelaufen. Bitte starte sie erneut.')
            if not attempts.consume(user['id']):
                raise HTTPException(429, 'Zu viele Versuche. Bitte später erneut versuchen.')
            counter = mfa.matching_counter(mfa.decrypt_secret(settings.data_dir, user['id'], row['secret']), body.code)
            if counter is None:
                raise HTTPException(403, 'Der Sicherheitscode ist ungültig oder wurde bereits verwendet. Bitte verwende einen neuen Code.')
            conn.execute('UPDATE user_mfa SET enabled_at=?,last_counter=?,setup_id=NULL,setup_session_hash=NULL,setup_expires_at=NULL '
                         'WHERE user_id=?', (now_iso(), counter, user['id']))
            codes = mfa.replace_recovery_codes(conn, user['id'])
            token = rotate_sessions(conn, user['id'], request)
            record(conn, 'mfa.enabled', actor_id=user['id'], target_id=user['id'])
        attempts.reset(user['id'])
        set_session_cookie(request, response, settings, token)
        return {'recovery_codes': codes}

    @app.post('/api/auth/mfa/disable')
    def disable(body: FactorIn, request: Request, response: Response, conn=Depends(get_conn)):
        with confirmed(conn, request, body.current_password) as user:
            if mfa.required(conn, user['id']):
                raise HTTPException(403, "Ein Workspace erfordert Zwei-Faktor-Authentifizierung.")
            require_factor(conn, user['id'], body.code)
            conn.execute('DELETE FROM user_mfa WHERE user_id=?', (user['id'],))
            token = rotate_sessions(conn, user['id'], request)
            record(conn, 'mfa.disabled', actor_id=user['id'], target_id=user['id'])
        attempts.reset(user['id'])
        set_session_cookie(request, response, settings, token)
        return {'ok': True}

    @app.post('/api/auth/mfa/recovery-codes')
    def recovery_codes(body: FactorIn, request: Request, conn=Depends(get_conn)):
        with confirmed(conn, request, body.current_password) as user:
            require_factor(conn, user['id'], body.code)
            codes = mfa.replace_recovery_codes(conn, user['id'])
            record(conn, 'mfa.recovery_codes_replaced', actor_id=user['id'], target_id=user['id'])
        attempts.reset(user['id'])
        return {'recovery_codes': codes}
