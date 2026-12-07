"""Disposable PostgreSQL schemas for tests and the local browser test server."""
from contextlib import contextmanager
import os
import signal
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict


@contextmanager
def isolated_database(url=None):
    url = url or os.environ.get('RAYPAGE_TEST_DATABASE_URL', '')
    if not url or conninfo_to_dict(url).get('dbname') != 'raypage_test':
        raise ValueError('Set RAYPAGE_TEST_DATABASE_URL to the disposable raypage_test database')
    schema = 'raypage_test_' + uuid.uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query))
        query['options'] = '-csearch_path=' + schema
        try:
            yield urlunsplit(parts._replace(query=urlencode(query)))
        finally:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


def serve():
    with isolated_database() as url:
        env = dict(os.environ, DATABASE_URL=url)
        process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'backend.main:create_app', '--factory',
                                    '--host', '127.0.0.1', '--port', '8001'], env=env)
        previous = signal.signal(signal.SIGTERM, lambda *_: process.terminate())
        try:
            process.wait()
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            signal.signal(signal.SIGTERM, previous)


if __name__ == '__main__':
    serve()
