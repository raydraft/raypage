"""Psycopg adapter for Raypage's small, parameterized DB-API query surface.

Business queries use a single parameterized PostgreSQL interface. Only parameter markers
are translated; user values always go through the driver. PostgreSQL has an
explicit identity column named rowid to preserve SQLite insertion ordering.
"""
from __future__ import annotations

import re

import psycopg
from psycopg.pq import TransactionStatus

# Keep existing check-then-write invariants while moving off SQLite. Long OCR and
# model calls happen outside these short transactions. Narrower locks are future work.
WRITE_LOCK = 731280201
SCHEMA_LOCK = 731280202
SERVICE_LOCK = 731280203


class Row(tuple):
    def __new__(cls, columns, values):
        row = super().__new__(cls, values)
        row.columns = columns
        return row

    def keys(self):
        return list(self.columns)

    def __getitem__(self, key):
        if isinstance(key, str):
            key = self.columns.index(key)
        return super().__getitem__(key)


def row_factory(cursor):
    columns = tuple(c.name for c in cursor.description) if cursor.description else ()
    return lambda values: Row(columns, values)


_SQL_TOKEN = re.compile(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\n]*|/\*[\s\S]*?\*/|\?")


def parameters(sql):
    # Percent signs are literal in our SQL, including inside LIKE patterns.
    return _SQL_TOKEN.sub(lambda m: "%s" if m[0] == "?" else m[0], sql.replace("%", "%%"))


class InvalidText(ValueError):
    pass


def validate_text(args):
    if args and any(isinstance(value, str) and '\x00' in value for value in args):
        raise InvalidText('Text contains an unsupported control character')


class Connection:
    def __init__(self, url, guard=None):
        self.guard = guard
        self.access_guard = None
        try:
            self.raw = psycopg.connect(url, autocommit=True, row_factory=row_factory,
                                       connect_timeout=10, application_name="raypage",
                                       keepalives_idle=5, keepalives_interval=1, keepalives_count=2, tcp_user_timeout=5000)
            self.raw.execute("SET lock_timeout = '10s'")
        except psycopg.Error:
            # Driver errors can include credentials, host names or connection URLs.
            raise RuntimeError("PostgreSQL connection failed; check DATABASE_URL and server availability") from None

    @property
    def in_transaction(self):
        return self.raw.info.transaction_status in (TransactionStatus.INTRANS, TransactionStatus.INERROR)

    def begin_write(self):
        self.raw.execute("BEGIN")
        try:
            result = self.raw.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
            if self.guard:
                self.guard()
            self.check_access()
            return result
        except BaseException:
            self.raw.execute("ROLLBACK")
            raise

    def check_access(self):
        if self.access_guard:
            self.access_guard()

    def execute(self, sql, args=None):
        validate_text(args)
        if sql.strip().upper() == 'COMMIT' and self.raw.info.transaction_status == TransactionStatus.INERROR:
            raise psycopg.InternalError('Cannot commit an aborted transaction')
        if not self.in_transaction and re.match(r"\s*(INSERT|UPDATE|DELETE)\b", sql, re.I):
            self.begin_write()
            try:
                result = self.raw.execute(parameters(sql) if args is not None else sql, args)
                self.raw.execute("COMMIT")
                return result
            except BaseException:
                self.raw.execute("ROLLBACK")
                raise
        return self.raw.execute(parameters(sql) if args is not None else sql, args)

    def executemany(self, sql, args):
        args = list(args)
        for row in args:
            validate_text(row)
        if not self.in_transaction:
            self.begin_write()
            try:
                result = self.executemany(sql, args)
                self.raw.execute("COMMIT")
                return result
            except BaseException:
                self.raw.execute("ROLLBACK")
                raise
        cursor = self.raw.cursor()
        cursor.executemany(parameters(sql), args)
        return cursor

    def close(self):
        self.raw.close()

    def commit(self):
        if self.in_transaction:
            self.execute('COMMIT')

    def rollback(self):
        if self.in_transaction:
            self.raw.execute('ROLLBACK')

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.in_transaction:
            self.execute("ROLLBACK" if exc_type else "COMMIT")
        self.close()


def table_names(version=None):
    from .schema import TABLES, BASELINE_TABLE_NAMES
    if version == 1:
        return list(BASELINE_TABLE_NAMES)
    if version == 2:
        return [*BASELINE_TABLE_NAMES, 'password_resets']
    if version in (3, 4, 5):
        return [*BASELINE_TABLE_NAMES, 'password_resets', 'account_controls', 'admin_events']
    if version in (6, 7):
        return [*BASELINE_TABLE_NAMES, 'password_resets', 'account_controls', 'admin_events', 'user_mfa', 'mfa_recovery_codes']
    if version == 8:
        return [*BASELINE_TABLE_NAMES, 'password_resets', 'account_controls', 'admin_events', 'user_mfa', 'mfa_recovery_codes',
                'workspace_token_budgets', 'workspace_token_months', 'workspace_token_calls']
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)\(", TABLES)


def initialize(conn):
    """Versioned PG schema; DDL and version publication share one transaction."""
    from .schema import SCHEMA, SCHEMA_VERSION, PASSWORD_RESETS, ADMINISTRATION, WORKSPACE_AUDIT, MFA, RBAC, TOKEN_BUDGETS, WORKSPACE_DEFAULTS, ANSWER_CHECKS
    conn.execute("BEGIN")
    try:
        conn.execute("SELECT pg_advisory_xact_lock(?)", (SCHEMA_LOCK,))
        conn.execute("CREATE TABLE IF NOT EXISTS raypage_schema (singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL, archive_id TEXT NOT NULL)")
        row = conn.execute("SELECT version FROM raypage_schema WHERE singleton=1").fetchone()
        if row and row[0] not in range(1, SCHEMA_VERSION + 1):
            raise ValueError("Unsupported PostgreSQL schema version; use matching Raypage code")
        if row and row[0] == 1:
            conn.execute(PASSWORD_RESETS)
        if row and row[0] < SCHEMA_VERSION:
            for statement in ADMINISTRATION.split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('ALTER TABLE admin_events ADD COLUMN IF NOT EXISTS invitation_id TEXT')
            conn.execute('ALTER TABLE admin_events ADD COLUMN IF NOT EXISTS invitation_email TEXT')
            for statement in WORKSPACE_AUDIT.split(';'):
                if statement.strip():
                    conn.execute(statement)
            for statement in MFA.split(';'):
                if statement.strip():
                    conn.execute(statement)
            for statement in RBAC.split(';'):
                if statement.strip():
                    conn.execute(statement)
            for statement in (TOKEN_BUDGETS + WORKSPACE_DEFAULTS).split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute(ANSWER_CHECKS)
            conn.execute("UPDATE raypage_schema SET version=? WHERE singleton=1", (SCHEMA_VERSION,))
        if not row:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    conn.execute(statement)
            from ..security import new_id
            conn.execute("INSERT INTO raypage_schema(singleton,version,archive_id) VALUES(1,?,?)", (SCHEMA_VERSION, new_id()))
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
