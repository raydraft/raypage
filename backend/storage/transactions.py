"""Preserve file bytes when a PostgreSQL commit acknowledgement is lost."""
import psycopg


class CommitUncertain(RuntimeError):
    """The connection is discarded; only a fresh transaction can establish outcome."""


class CommitInterrupted(BaseException):
    """Preserve files on cancellation too, without turning it into a worker retry."""


COMMIT_FAILURES = (CommitUncertain, CommitInterrupted)


def commit_files(conn):
    try:
        conn.execute('COMMIT')
    except psycopg.IntegrityError:
        # A deferred constraint rejection proves the transaction did not commit.
        raise
    except BaseException as exc:
        conn.close()
        failure = CommitUncertain if isinstance(exc, Exception) else CommitInterrupted
        raise failure('Database commit outcome is unknown; preserve files for recovery') from None
