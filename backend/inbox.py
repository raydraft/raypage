"""Read-only inbox imports. Only operator-approved folders can be assigned."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import time

from . import extraction
from .ingest import IngestError, clean_filename
from .security import new_id, now_iso

INTERVAL = 30
EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg'}


class InboxError(Exception):
    pass


def sources():
    filename = os.environ.get('INBOX_CONFIG_FILE', '').strip()
    if not filename:
        return {}
    try:
        data = json.loads(Path(filename).read_text())
        if not isinstance(data, dict) or len(data) > 50:
            raise ValueError()
        result = {}
        paths = set()
        for key, value in data.items():
            if not isinstance(key, str) or not key or len(key) > 80:
                raise ValueError()
            path = Path(value['path'])
            owner = value['owner_email'].strip().lower()
            label = value.get('label', key).strip()
            if not path.is_absolute() or path != path.resolve() or not owner or not label or len(label) > 100:
                raise ValueError()
            if str(path) in paths:
                raise ValueError()
            paths.add(str(path))
            result[key] = {'id': key, 'label': label, 'path': path, 'owner_email': owner,
                           'path_key': hashlib.sha256(str(path).encode()).hexdigest()}
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise InboxError('Die Eingangsordner sind serverseitig nicht gültig eingerichtet.') from None


def authorized(conn, binding, configured):
    source = configured.get(binding['source_id'])
    user = conn.execute('SELECT u.email FROM users u JOIN workspace_members m ON m.user_id=u.id '
                        "WHERE u.id=? AND m.workspace_id=? AND m.role='owner' AND NOT EXISTS (SELECT 1 FROM account_controls a WHERE a.user_id=u.id AND a.disabled_at IS NOT NULL)",
                        (binding['user_id'], binding['workspace_id'])).fetchone()
    return bool(source and user and user['email'].lower() == source['owner_email']
                and binding['path_key'] == source['path_key'])


def status(conn, workspace_id, user):
    binding = conn.execute('SELECT * FROM inbox_bindings WHERE workspace_id=?', (workspace_id,)).fetchone()
    setup_error = None
    try:
        configured = sources()
    except InboxError as exc:
        configured = {}
        setup_error = str(exc)
    choices = []
    for key, source in configured.items():
        if source['owner_email'] != user['email'].lower():
            continue
        claimed = conn.execute('SELECT * FROM inbox_bindings WHERE source_id=?', (key,)).fetchone()
        if not claimed or claimed['workspace_id'] == workspace_id or not authorized(conn, claimed, configured):
            choices.append({'id': key, 'label': source['label']})
    current = None
    if binding:
        valid = authorized(conn, binding, configured)
        current = {'source_id': binding['source_id'], 'enabled': bool(binding['enabled']),
                   'authorized': valid, 'last_checked': binding['last_checked'], 'notice': binding['notice'],
                   'error': binding['error'] if valid else 'Die serverseitige Freigabe wurde geändert. Bitte den Ordner erneut zuordnen.'}
    recent = [dict(r) for r in conn.execute(
        "SELECT r.filename,r.created_at,r.sha256,COALESCE(j.status,CASE WHEN r.existing=1 THEN 'known' ELSE 'unavailable' END) AS status,j.error, "
        "(j.status='failed' AND j.saved_at IS NULL) AS can_retry "
        'FROM inbox_receipts r LEFT JOIN upload_jobs j ON j.id=r.job_id '
        'WHERE r.workspace_id=? ORDER BY r.created_at DESC,r.rowid DESC LIMIT 10', (workspace_id,))]
    from .upload_jobs import shape
    for item in recent:
        job = conn.execute('SELECT j.* FROM upload_jobs j JOIN inbox_receipts r ON r.job_id=j.id '
                           'WHERE r.workspace_id=? AND r.sha256=? AND j.workspace_id=?',
                           (workspace_id, item['sha256'], workspace_id)).fetchone()
        if job and item['status'] == 'done':
            details = shape(conn, job)
            item['status'] = ('split' if details['split_complete'] else 'review' if details['needs_review']
                              else 'done' if details['available'] else 'unavailable')
    return {'choices': choices, 'binding': current, 'recent': recent, 'interval_seconds': INTERVAL,
            'setup_error': setup_error}


def assign(conn, workspace_id, user, source_id, enabled):
    configured = sources()
    source = configured.get(source_id)
    if not source or source['owner_email'] != user['email'].lower():
        raise IngestError(404, 'Eingangsordner nicht verfügbar.')
    conn.begin_write()
    try:
        owner = conn.execute("SELECT 1 FROM workspace_members WHERE workspace_id=? AND user_id=? AND role='owner'",
                             (workspace_id, user['id'])).fetchone()
        if not owner:
            raise IngestError(403, 'Nur der Besitzer darf einen Eingangsordner zuordnen.')
        claimed = conn.execute('SELECT * FROM inbox_bindings WHERE source_id=?', (source_id,)).fetchone()
        if claimed and claimed['workspace_id'] != workspace_id:
            if authorized(conn, claimed, configured):
                raise IngestError(409, 'Dieser Eingangsordner ist bereits einem Workspace zugeordnet.')
            conn.execute('DELETE FROM inbox_bindings WHERE source_id=?', (source_id,))
        conn.execute('INSERT INTO inbox_bindings(workspace_id,source_id,user_id,path_key,enabled) VALUES(?,?,?,?,?) '
                     'ON CONFLICT(workspace_id) DO UPDATE SET source_id=excluded.source_id,user_id=excluded.user_id,'
                     'path_key=excluded.path_key,enabled=excluded.enabled,last_checked=NULL,error=NULL,notice=NULL',
                     (workspace_id, source_id, user['id'], source['path_key'], int(enabled)))
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def reserve(conn, binding, digest, filename, job_id):
    """Called under enqueue's transaction, together with the durable job insert."""
    current = conn.execute('SELECT * FROM inbox_bindings WHERE workspace_id=?', (binding['workspace_id'],)).fetchone()
    if (not current or not current['enabled'] or current['source_id'] != binding['source_id']
            or current['user_id'] != binding['user_id'] or current['path_key'] != binding['path_key']
            or not authorized(conn, current, sources())):
        raise IngestError(409, 'Die Zuordnung des Eingangsordners wurde geändert.')
    if conn.execute('SELECT 1 FROM inbox_receipts WHERE workspace_id=? AND sha256=?',
                    (binding['workspace_id'], digest)).fetchone():
        return False
    existing = conn.execute('SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id '
                            'WHERE d.workspace_id=? AND v.sha256=?', (binding['workspace_id'], digest)).fetchone()
    conn.execute('INSERT INTO inbox_receipts(workspace_id,sha256,filename,job_id,created_at,existing) VALUES(?,?,?,?,?,?)',
                 (binding['workspace_id'], digest, filename, None if existing else job_id, now_iso(), int(bool(existing))))
    return not existing


def signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class Monitor:
    def __init__(self, settings):
        self.settings = settings
        self.next_check = 0.0
        self.observed = {}
        self.failures = {}

    def tick(self, conn, clock=None):
        now = time.monotonic() if clock is None else clock
        if now < self.next_check:
            return
        self.next_check = now + INTERVAL
        try:
            configured = sources()
        except InboxError as exc:
            conn.execute('UPDATE inbox_bindings SET last_checked=?,error=? WHERE enabled=1', (now_iso(), str(exc)))
            return
        bindings = conn.execute('SELECT * FROM inbox_bindings WHERE enabled=1').fetchall()
        seen = set()
        complete = set()
        active = set()
        for binding in bindings:
            error = notice = None
            prefix = (binding["workspace_id"], binding["source_id"], binding["path_key"])
            active.add(prefix)
            try:
                if not authorized(conn, binding, configured):
                    raise InboxError('Die Freigabe für diesen Eingangsordner ist nicht mehr gültig.')
                error = self.scan(conn, binding, configured[binding['source_id']], now, seen)
                complete.add(prefix)
            except (OSError, InboxError, IngestError) as exc:
                if isinstance(exc, IngestError) and exc.status == 429:
                    notice = exc.message
                else:
                    error = exc.message if isinstance(exc, IngestError) else str(exc) if isinstance(exc, InboxError) else 'Der Eingangsordner ist nicht lesbar. Bitte Einbindung und Leserechte prüfen.'
            conn.execute('UPDATE inbox_bindings SET last_checked=?,error=?,notice=? WHERE workspace_id=? AND source_id=? AND enabled=1',
                         (now_iso(), error, notice, binding['workspace_id'], binding['source_id']))
        def keep(key):
            return key[:3] in active and (key[:3] not in complete or key in seen)
        self.observed = {key: value for key, value in self.observed.items() if keep(key)}
        self.failures = {key: value for key, value in self.failures.items() if keep(key)}

    def scan(self, conn, binding, source, now, seen):
        from .upload_jobs import enqueue
        path = source['path']
        if path != path.resolve() or path.is_relative_to(self.settings.data_dir):
            raise InboxError('Der Eingangsordner darf kein symbolischer Link oder Teil des Raypage-Archivs sein.')
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        errors = []
        read_bytes = 0
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.startswith('.') or Path(entry.name).suffix.lower() not in EXTENSIONS:
                        continue
                    key = None
                    current = None
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if not stat.S_ISREG(info.st_mode):
                            continue
                        key = (binding['workspace_id'], source['id'], source['path_key'], entry.name)
                        seen.add(key)
                        current = signature(info)
                        cache_key = (*key[:3], hashlib.sha256(os.fsencode(entry.name)).hexdigest())
                        encoded_signature = json.dumps(current)
                        cached = conn.execute(
                            'SELECT c.sha256 FROM inbox_file_cache c JOIN inbox_receipts r '
                            'ON r.workspace_id=c.workspace_id AND r.sha256=c.sha256 '
                            'WHERE c.workspace_id=? AND c.source_id=? AND c.path_key=? AND c.entry_key=? AND c.signature=?',
                            (*cache_key, encoded_signature)).fetchone()
                        if cached:
                            self.observed[key] = (current, now, cached['sha256'])
                            continue
                        previous = self.observed.get(key)
                        if previous is None or previous[0] != current:
                            self.observed[key] = (current, now, False)
                            continue
                        if previous[2] and conn.execute('SELECT 1 FROM inbox_receipts WHERE workspace_id=? AND sha256=?',
                                                        (binding['workspace_id'], previous[2])).fetchone():
                            continue
                        if now - previous[1] < INTERVAL:
                            continue
                        if self.failures.get(key, (None,))[0] == current:
                            errors.append(f'{clean_filename(entry.name)}: {self.failures[key][1]}')
                            continue
                        if read_bytes >= 50 * 1024 * 1024:
                            raise IngestError(429, 'Weitere Dateien werden beim nächsten Durchlauf geprüft.')
                        if info.st_size == 0:
                            raise InboxError('Die Datei ist leer.')
                        if info.st_size > extraction.MAX_BYTES:
                            raise InboxError('Die Datei ist größer als 25 MB.')
                        fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                        with os.fdopen(fd, 'rb') as handle:
                            before = os.fstat(handle.fileno())
                            if not stat.S_ISREG(before.st_mode) or signature(before) != current:
                                continue
                            data = handle.read(extraction.MAX_BYTES + 1)
                            read_bytes += len(data)
                            after = os.fstat(handle.fileno())
                            if signature(after) != current or len(data) != info.st_size:
                                self.observed.pop(key, None)
                                continue
                        digest = hashlib.sha256(data).hexdigest()
                        enqueue(conn, self.settings, binding['workspace_id'], binding['user_id'], new_id(), entry.name,
                                data, inbox=(binding, digest))
                        self.observed[key] = (current, now, digest)
                        conn.execute('INSERT INTO inbox_file_cache(workspace_id,source_id,path_key,entry_key,signature,sha256) VALUES(?,?,?,?,?,?) '
                                     'ON CONFLICT(workspace_id,source_id,path_key,entry_key) DO UPDATE '
                                     'SET signature=excluded.signature,sha256=excluded.sha256',
                                     (*cache_key, encoded_signature, digest))
                        self.failures.pop(key, None)
                    except (OSError, IngestError, InboxError) as exc:
                        if isinstance(exc, IngestError) and exc.status in {409, 429}:
                            raise
                        reason = exc.message if isinstance(exc, IngestError) else str(exc) if isinstance(exc, InboxError) else 'Die Datei ist nicht lesbar. Bitte Leserechte prüfen.'
                        if key and current and isinstance(exc, (InboxError, IngestError)):
                            self.failures[key] = (current, reason)
                        errors.append(f'{clean_filename(entry.name)}: {reason}')
            return ('Nicht übernommen: ' + ' '.join(errors[:3]) + ' Weitere Dateien werden verarbeitet.') if errors else None
        finally:
            os.close(directory)


def retry(conn, workspace_id, user, digest):
    """Explicitly retry unsaved failures; never start an automatic retry loop."""
    conn.begin_write()
    try:
        binding = conn.execute('SELECT * FROM inbox_bindings WHERE workspace_id=?', (workspace_id,)).fetchone()
        if (not binding or binding['user_id'] != user['id'] or not authorized(conn, binding, sources())):
            raise IngestError(403, 'Bitte zuerst einen freigegebenen Eingangsordner zuordnen.')
        receipt = conn.execute("SELECT r.job_id FROM inbox_receipts r JOIN upload_jobs j ON j.id=r.job_id "
                               "WHERE r.workspace_id=? AND r.sha256=? AND j.status='failed' AND j.saved_at IS NULL",
                               (workspace_id, digest)).fetchone()
        if not receipt:
            raise IngestError(409, 'Diese Übernahme kann nicht erneut gestartet werden.')
        conn.execute('DELETE FROM inbox_receipts WHERE workspace_id=? AND sha256=?', (workspace_id, digest))
        conn.execute('UPDATE upload_jobs SET dismissed_at=? WHERE id=?', (now_iso(), receipt['job_id']))
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
