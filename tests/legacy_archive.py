"""Frozen, fictional v0.1 archive builder, used only to test migration."""
from contextlib import closing
import hashlib
import json

from backend.security import new_id, hash_password, token_hash, COOKIE_NAME
from backend.storage import legacy_sqlite as legacy


def insert(conn, table, **values):
    fields = ','.join(values)
    conn.execute(f'INSERT INTO {table}({fields}) VALUES({",".join("?" for _ in values)})', tuple(values.values()))


def make_archive(root, pdf, password, *, pending=None):
    (root / 'db').mkdir(parents=True)
    (root / 'uploads').mkdir()
    (root / 'jobs').mkdir()
    uid, did, vid, cid = [new_id() for _ in range(4)]
    token = 'fictional-session-token-for-migration'
    with closing(legacy.connect(root / 'db/app.db')) as conn:
        conn.executescript(legacy.SCHEMA)
        conn.execute('PRAGMA user_version=8')
        insert(conn, 'users', id=uid, email='migration@example.test', password_hash=hash_password(password), created_at='2026')
        wid = legacy.create_personal_workspace(conn, uid)
        insert(conn, 'sessions', token_hash=token_hash(token), user_id=uid, created_at='2026', expires_at='2999-01-01T00:00:00+00:00')
        insert(conn, 'documents', id=did, user_id=uid, title='Fictional document', created_at='2026', workspace_id=wid)
        path = root / 'uploads' / (vid + '.pdf')
        path.write_bytes(pdf)
        insert(conn, 'versions', id=vid, document_id=did, number=1, filename='fictional.pdf', file_path=str(path),
               mime_type='application/pdf', sha256=hashlib.sha256(pdf).hexdigest(), page_count=1, created_at='2026', index_status='ready')
        insert(conn, 'chunks', id=new_id(), version_id=vid, page=1, text='Fictional migration document.', boxes='[]',
               embedding='[0.1, 0.2, 0.3]', embedding_space='fictional-space')
        insert(conn, 'conversations', id=cid, user_id=uid, title='Fictional question', created_at='2026', workspace_id=wid)
        for role in ('user', 'assistant'):
            insert(conn, 'messages', id=new_id(), conversation_id=cid, role=role, content='Fictional message', citations='[]', created_at='2026')
        jid = None
        if pending:
            jid = new_id()
            (root / 'jobs' / (jid + '.upload')).write_bytes(pending)
            insert(conn, 'upload_jobs', id=jid, workspace_id=wid, user_id=uid, filename='pending.pdf', status='running', created_at='2026', updated_at='2026')
    return {'pdf':pdf, 'did':did, 'vid':vid, 'uid':uid, 'wid':wid, 'jid':jid, 'cookies':{COOKIE_NAME:token}}
