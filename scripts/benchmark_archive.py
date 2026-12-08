"""Measure synthetic archive HTTP workloads in an isolated raypage_test schema.

No live archive, provider calls or email. Requires the development dependencies.
Results describe metadata/file access, not OCR, browser rendering or AI quality.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.cookiejar
import json
import math
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.test_database import isolated_database

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = 'fictional-benchmark-password'
EMBEDDING_URL = 'http://127.0.0.1:9/v1'
EMBEDDING_MODEL = 'fixture-embedding'


def identifier():
    return str(uuid.uuid4())


def seed(root, url, count, users):
    from backend.config import Settings
    from backend.db import init_db, connect
    from backend.security import hash_password, now_iso
    from backend.inference import InferenceConfig, Endpoint
    import pymupdf
    init_db(Settings(data_dir=root, database_url=url, update_checks=False))
    stamp = now_iso(); password_hash = hash_password(PASSWORD)
    workspace = identifier(); accounts = [identifier() for _ in range(users)]
    documents = [identifier() for _ in range(count)]; versions = []
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 80), 'Fictional Raypage capacity fixture. No personal data.')
        data = pdf.tobytes()
    digest = hashlib.sha256(data).hexdigest()
    endpoint = Endpoint(EMBEDDING_URL, EMBEDDING_MODEL, '')
    space = InferenceConfig('openai', endpoint, endpoint, True, '', '').embedding_space
    conn = connect(url)
    try:
        conn.begin_write()
        conn.execute('INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)', (workspace, 'Synthetic workload', stamp))
        for index, uid in enumerate(accounts):
            conn.execute('INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)', (uid, f'bench{index}@example.test', password_hash, stamp))
            conn.execute('INSERT INTO workspace_bootstrap(user_id) VALUES(?)', (uid,))
            conn.execute('INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,?,?)', (workspace, uid, 'owner' if index == 0 else 'member', stamp))
        with conn.raw.cursor().copy('COPY documents(id,user_id,title,created_at,workspace_id) FROM STDIN') as copy:
            for index, doc in enumerate(documents):
                copy.write_row((doc, accounts[0], f'Fictional document {index:06d}', stamp, workspace))
        with conn.raw.cursor().copy('COPY versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at,index_status) FROM STDIN') as copy:
            for doc in documents:
                for number in (1, 2, 3):
                    version = identifier(); versions.append(version)
                    path = root / 'uploads' / (version + '.pdf'); path.write_bytes(data)
                    copy.write_row((version, doc, number, 'fictional.pdf', str(path), 'application/pdf', digest, 1, stamp, 'ready'))
        with conn.raw.cursor().copy('COPY chunks(id,version_id,page,text,boxes,embedding,embedding_space) FROM STDIN') as copy:
            for version in versions:
                for chunk in range(5):
                    # Matching fictional vectors exercise the full status scan,
                    # rather than stopping at the first missing embedding.
                    copy.write_row((identifier(), version, 0, f'Synthetic reference {chunk}. ' * 10, '[]', '[1.0,0.0]', space))
        conn.execute('COMMIT')
        conn.execute('ANALYZE')
    finally:
        conn.close()
    return workspace, documents, versions, digest


def request(opener, base, path, *, workspace=None, data=None):
    headers = {'X-Workspace-ID': workspace} if workspace else {}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
    with opener.open(req, timeout=120) as response:
        return response.read()


def measure(count, concurrency, rounds):
    with isolated_database() as url, tempfile.TemporaryDirectory(prefix='raypage-capacity-') as temporary:
        root = Path(temporary)
        workspace, documents, versions, digest = seed(root, url, count, max(concurrency))
        with socket.socket() as available:
            available.bind(('127.0.0.1', 0)); port = available.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        env = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL', 'TMPDIR', 'SYSTEMROOT') if key in os.environ}
        env.update(DATA_DIR=str(root), DATABASE_URL=url, RAYPAGE_UPDATE_CHECKS='false', PYTHONNOUSERSITE='1',
                   SMTP_HOST='', SMTP_USERNAME='', SMTP_PASSWORD='', APP_ORIGIN=base, COOKIE_SECURE='false',
                   AI_PROVIDER='openai', AI_BASE_URL=EMBEDDING_URL, AI_API_KEY='', AI_CHAT_MODEL='fixture-chat',
                   AI_EMBEDDING_MODEL=EMBEDDING_MODEL, INBOX_CONFIG_FILE='')
        with (root / 'server.log').open('w') as log:
            server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'backend.main:create_app', '--factory',
                                       '--host', '127.0.0.1', '--port', str(port), '--no-access-log'], cwd=ROOT, env=env, stdout=log, stderr=log)
            try:
                for attempt in range(120):
                    try:
                        if json.loads(request(urllib.request.build_opener(), base, '/api/health'))['ok']: break
                    except OSError:
                        if server.poll() is not None: raise RuntimeError('Synthetic server failed to start; no live archive touched') from None
                        time.sleep(.5)
                else: raise RuntimeError('Synthetic server startup timed out')
                clients = []
                for user in range(max(concurrency)):
                    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                    request(client, base, '/api/auth/login', data={'email': f'bench{user}@example.test', 'password': PASSWORD})
                    clients.append(client)
                samples = []
                for users in concurrency:
                    barrier = threading.Barrier(users)
                    def workload(user):
                        timings = {key: [] for key in ('list', 'file', 'trash', 'restore')}; failures = []
                        client = clients[user]; doc = documents[user]; version = versions[user * 3 + 2]
                        barrier.wait()
                        for _ in range(rounds):
                            operations = [('list', '/api/documents', None), ('file', f'/api/versions/{version}/file', None),
                                          ('trash', f'/api/documents/{doc}/trash', {}), ('restore', f'/api/documents/{doc}/restore', {})]
                            for operation, path, body in operations:
                                start = time.perf_counter()
                                try:
                                    result = request(client, base, path, workspace=workspace, data=body)
                                    if operation == 'list':
                                        rows = json.loads(result)
                                        assert count - users <= len(rows) <= count
                                        assert all(row['latest_version']['index_status'] == 'ready' for row in rows)
                                    if operation == 'file': assert hashlib.sha256(result).hexdigest() == digest
                                    timings[operation].append(time.perf_counter() - start)
                                except Exception as exc:
                                    failures.append({'operation': operation, 'error_type': type(exc).__name__})
                        return timings, failures
                    with ThreadPoolExecutor(max_workers=users) as pool:
                        values = list(pool.map(workload, range(users)))
                    summary = {'documents': count, 'versions': count * 3, 'chunks': count * 15, 'users': users, 'rounds_per_user': rounds,
                               'failures': [failure for _, failures in values for failure in failures], 'latency_seconds': {}}
                    for operation in ('list', 'file', 'trash', 'restore'):
                        timings = sorted(t for value, _ in values for t in value[operation])
                        summary['latency_seconds'][operation] = {'requests': len(timings), 'p50': round(timings[len(timings)//2], 4),
                            'p95': round(timings[math.ceil(len(timings)*.95)-1], 4), 'max': round(max(timings), 4)} if timings else None
                    actual = json.loads(request(clients[0], base, '/api/documents', workspace=workspace))
                    summary['final_document_count_ok'] = len(actual) == count
                    samples.append(summary)
                    print(json.dumps(summary), flush=True)
                return samples
            finally:
                server.terminate()
                try: server.wait(timeout=30)
                except subprocess.TimeoutExpired: server.kill(); server.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--documents', type=int, nargs='+', default=[250, 1000, 5000])
    parser.add_argument('--users', type=int, nargs='+', default=[1, 5, 10])
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if min(args.documents) < max(args.users) or min(args.users) < 1 or args.rounds < 1:
        parser.error('Positive sizes, rounds and users are required; documents must cover every user')
    if args.output.exists(): parser.error('Choose a new report filename')
    report = {'kind': 'synthetic HTTP metadata/file workload', 'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'platform': platform.system(), 'architecture': platform.machine(), 'cpu_count': os.cpu_count(),
              'python': platform.python_version(), 'application': 'one native Uvicorn process', 'database': 'disposable PostgreSQL schema',
              'scope_exclusions': ['OCR throughput', 'AI calls', 'browser rendering', 'large file storage pressure'], 'samples': []}
    for count in args.documents:
        report['samples'].extend(measure(count, args.users, args.rounds))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as output: json.dump(report, output, indent=2)
    if any(s['failures'] or not s['final_document_count_ok'] for s in report['samples']): raise SystemExit(1)


if __name__ == '__main__':
    main()
