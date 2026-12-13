"""TOTP credentials and single-use recovery codes. Call mutations under the write lock."""
import base64
import os
from pathlib import Path
import re
import secrets
import tempfile
import time

from cryptography.fernet import Fernet, InvalidToken
import pyotp
import qrcode
from qrcode.image.svg import SvgPathFillImage

from .security import now_iso, token_hash


class MFAKeyError(ValueError):
    pass


def cipher(root, *, create=False):
    directory = Path(root) / 'security'
    path = directory / 'mfa.key'
    if directory.is_symlink() or path.is_symlink():
        raise MFAKeyError('MFA key must not be a symlink')
    if create and not path.exists():
        directory.mkdir(mode=0o700, exist_ok=True)
        # Enrollment holds the database write lock, including the first key creation.
        fd, temporary = tempfile.mkstemp(prefix='.mfa-', dir=directory)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(Fernet.generate_key())
                handle.flush()
                os.fsync(handle.fileno())
            os.link(temporary, path)
            for parent in (directory, Path(root)):
                descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        finally:
            os.unlink(temporary)
    try:
        return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise MFAKeyError('MFA key is missing or invalid; restore the matching archive backup') from None


def encrypt_secret(root, user_id, secret):
    return cipher(root, create=True).encrypt(f'{user_id}:{secret}'.encode()).decode()


def decrypt_secret(root, user_id, encrypted):
    key = cipher(root)
    try:
        value = key.decrypt(encrypted.encode()).decode()
        owner, secret = value.split(':', 1)
        if owner != user_id:
            raise ValueError
        return secret
    except (InvalidToken, UnicodeError, ValueError):
        raise MFAKeyError('MFA key does not match the stored credentials; restore the matching archive backup') from None


def purge_pending(conn):
    conn.execute('DELETE FROM user_mfa WHERE enabled_at IS NULL AND setup_expires_at<=?', (now_iso(),))


def validate_secrets(conn, root):
    for row in conn.execute('SELECT user_id,secret FROM user_mfa'):
        decrypt_secret(root, row['user_id'], row['secret'])


def provisioning(secret, email):
    uri = pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name='Raypage')
    svg = qrcode.make(uri, image_factory=SvgPathFillImage).to_string()
    return 'data:image/svg+xml;base64,' + base64.b64encode(svg).decode()


def matching_counter(secret, code, last_counter=-1):
    code = code.strip().replace(' ', '')
    if not re.fullmatch(r'[0-9]{6}', code):
        return None
    counter = int(time.time()) // 30
    totp = pyotp.TOTP(secret)
    for candidate in (counter, counter - 1, counter + 1):
        if candidate > last_counter and secrets.compare_digest(totp.at(candidate * 30), code):
            return candidate
    return None


def required(conn, user_id):
    return conn.execute('SELECT 1 FROM workspace_members WHERE user_id=? AND require_mfa LIMIT 1',
                        (user_id,)).fetchone() is not None


def needs_setup(conn, user_id):
    return required(conn, user_id) and not enabled(conn, user_id)


def enabled(conn, user_id):
    return conn.execute('SELECT * FROM user_mfa WHERE user_id=? AND enabled_at IS NOT NULL', (user_id,)).fetchone()


def verify_factor(conn, root, user_id, code):
    if not conn.in_transaction:
        raise RuntimeError('MFA verification requires a transaction')
    row = enabled(conn, user_id)
    if row is None:
        return False
    normalized = re.sub(r'[\s-]', '', code).upper()
    if re.fullmatch(r'[0-9A-F]{32}', normalized):
        return conn.execute('DELETE FROM mfa_recovery_codes WHERE user_id=? AND code_hash=?',
                            (user_id, token_hash(user_id + ':' + normalized))).rowcount == 1
    counter = matching_counter(decrypt_secret(root, user_id, row['secret']), code, row['last_counter'])
    if counter is None:
        return False
    conn.execute('UPDATE user_mfa SET last_counter=? WHERE user_id=?', (counter, user_id))
    return True


def replace_recovery_codes(conn, user_id):
    if not conn.in_transaction:
        raise RuntimeError('Recovery codes require a transaction')
    codes = [secrets.token_hex(16).upper() for _ in range(10)]
    conn.execute('DELETE FROM mfa_recovery_codes WHERE user_id=?', (user_id,))
    conn.executemany('INSERT INTO mfa_recovery_codes(code_hash,user_id,created_at) VALUES(?,?,?)',
                     [(token_hash(user_id + ':' + code), user_id, now_iso()) for code in codes])
    return ['-'.join(code[i:i + 8] for i in range(0, 32, 8)) for code in codes]
