"""One active service per archive. Loss of the lease requires an app restart."""
from contextlib import contextmanager
import threading

from .postgres import SERVICE_LOCK


class LeaseLost(RuntimeError):
    pass


def acquire(conn):
    # Fence handover behind all writes that already started under the old lease.
    conn.begin_write()
    locked = False
    try:
        locked = bool(conn.execute('SELECT pg_try_advisory_lock(?)', (SERVICE_LOCK,)).fetchone()[0])
        if not locked:
            raise ValueError('This PostgreSQL archive already has an active Raypage service or maintenance task')
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        if locked:
            conn.close()  # includes uncertain acquisition/commit outcomes
        raise


@contextmanager
def maintenance_lock(conn):
    acquire(conn)
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        if not conn.raw.closed:
            conn.execute('SELECT pg_advisory_unlock(?)', (SERVICE_LOCK,))


class DatabaseLease:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.users = 0
        self.conn = None
        self.lost = False

    def __enter__(self):
        from ..db import connect
        with self.lock:
            if self.lost:
                raise LeaseLost('Database lease lost; restart Raypage')
            if self.users == 0:
                conn = connect(self.settings.database_url)
                try:
                    acquire(conn)
                    conn.execute("SET statement_timeout = '2s'")
                except BaseException:
                    conn.close()
                    raise
                self.conn = conn
            self.users += 1
        return self

    def check(self):
        with self.lock:
            if self.lost or not self.conn or not self.users:
                raise LeaseLost('Database lease lost; restart Raypage')
            try:
                owned = self.conn.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' "
                    "AND pid=pg_backend_pid() AND classid=0 AND objid=? AND objsubid=1 AND granted)",
                    (SERVICE_LOCK,)).fetchone()[0]
                if not owned:
                    raise LeaseLost('Database lease lost; restart Raypage')
            except Exception:
                self.lost = True
                self.conn.close()
                raise LeaseLost('Database lease lost; restart Raypage') from None

    @property
    def healthy(self):
        try:
            self.check()
            return True
        except LeaseLost:
            return False

    def __exit__(self, *exc):
        with self.lock:
            self.users -= 1
            if self.users == 0:
                self.conn.close()
                self.conn = None
