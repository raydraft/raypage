"""Workspace totals survive chat deletion and enforce limits at provider admission."""
from contextlib import closing
from types import SimpleNamespace
import threading

import httpx
import pytest

from backend import inference, token_budget
from backend.db import connect
from backend.storage.schema import SCHEMA_VERSION
from conftest import PASSWORD


@pytest.fixture
def metered(monkeypatch, fake_rag):
    monkeypatch.setenv('AI_PROVIDER', 'openai')
    monkeypatch.setenv('AI_BASE_URL', 'http://localhost:9/v1')
    monkeypatch.setenv('AI_CHAT_MODEL', 'fictional-chat')
    monkeypatch.setenv('AI_EMBEDDING_MODEL', 'fictional-embedding')
    state = SimpleNamespace(usage={'prompt_tokens': 60, 'completion_tokens': 20, 'total_tokens': 80},
                            calls=0, hook=None, error=None, status=200, parse_error=False)
    def post(url, **kwargs):
        state.calls += 1
        if state.hook:
            state.hook()
        if state.error:
            raise state.error
        return httpx.Response(state.status, json={'usage': state.usage}, request=httpx.Request('POST', url))
    monkeypatch.setattr(inference.httpx, 'post', post)
    def answer(*args):
        response = inference.post('/chat/completions', {'messages': [], 'max_tokens': 100})
        if state.parse_error:
            raise inference.InferenceError('Die KI-Antwort hatte kein gültiges Quellenformat. Bitte erneut versuchen.')
        return {'answer': 'Fictional answer', 'citations': [], 'warnings': [], 'chat_usage': inference.chat_token_usage(response)}
    fake_rag.answer_question = answer
    fake_rag.InferenceError = inference.InferenceError
    return state


def workspace(client):
    return client.get('/api/workspaces').json()[0]['id']


def budget(client, wid, value):
    return client.put(f'/api/admin/workspaces/{wid}/token-budget', json={'monthly_limit': value})


def status(client, wid):
    return client.get(f'/api/admin/workspaces/{wid}/token-budget')


def ask(client, wid, **body):
    return client.post('/api/chat', headers={'X-Workspace-ID': wid}, json={'question': 'Question?', **body})


def join(owner, guest, wid, role='viewer'):
    invite = owner.post(f'/api/workspaces/{wid}/invites', json={'email': 'b@example.org', 'role': role}).json()
    assert guest.post('/api/invites/accept', json={'token': invite['token']}).status_code == 200


def test_unlimited_default_counts_saved_and_temporary_chats_even_after_deletion(client, metered):
    wid = workspace(client)
    before = status(client, wid).json()
    assert before['monthly_limit'] is None and before['total_tokens'] == 0 and not before['blocked']
    assert ask(client, wid).status_code == 200
    assert ask(client, wid, save_chat=False).status_code == 200
    assert client.request('DELETE', '/api/conversations', headers={'X-Workspace-ID': wid}, json={'confirmed': True}).status_code == 200
    result = status(client, wid).json()
    assert result['total_tokens'] == 160 and result['history'][0]['total_tokens'] == 160
    assert client.get('/api/conversations', headers={'X-Workspace-ID': wid}).json() == []


def test_threshold_finish_current_answer_block_next_and_raise_or_remove_limit(client, metered):
    wid = workspace(client)
    assert budget(client, wid, 100).status_code == 200
    assert ask(client, wid).status_code == 200
    assert status(client, wid).json()['status'] == 'warning'
    assert ask(client, wid).status_code == 200  # Exact cost arrives only after completion.
    assert status(client, wid).json()['status'] == 'exhausted'
    assert ask(client, wid).status_code == 429 and metered.calls == 2
    assert budget(client, wid, 1000).status_code == 200
    assert ask(client, wid).status_code == 200
    assert budget(client, wid, 0).json()['blocked']
    assert budget(client, wid, None).json()['monthly_limit'] is None
    assert ask(client, wid).status_code == 200


@pytest.mark.parametrize('role', ['member', 'viewer'])
def test_members_read_totals_but_only_operators_manage_budgets(client, second_client, metered, role):
    wid = workspace(client)
    join(client, second_client, wid, role)
    assert budget(client, wid, 100).status_code == 200
    assert ask(second_client, wid).status_code == 200
    result = second_client.get(f'/api/workspaces/{wid}/token-budget').json()
    assert result['status'] == 'warning'
    assert result['total_tokens'] == 80 and result['monthly_limit'] == 100
    assert 'history' not in result
    assert budget(second_client, wid, None).status_code == 403
    assert second_client.get('/api/admin/workspaces').status_code == 403
    assert status(second_client, wid).status_code == 403
    other = workspace(second_client)
    # Even owners cannot change their own workspace budget without operator rights.
    assert budget(second_client, other, 100).status_code == 403
    assert second_client.put(f'/api/workspaces/{other}/token-budget', json={'monthly_limit': 100}).status_code == 404
    assert second_client.get(f'/api/workspaces/{other}/token-budget').status_code == 200
    # Operators can administer budgets without becoming workspace members.
    assert status(client, other).status_code == 200
    assert budget(client, other, 100).status_code == 200
    entries = client.get('/api/admin/workspaces').json()
    assert {wid, other} <= {w['id'] for w in entries}
    assert next(w for w in entries if w['id'] == other)['owner_emails'] == ['b@example.org']
    assert all(set(w) == {'id', 'name', 'owner_emails', 'period', 'monthly_limit', 'total_tokens', 'unreported_requests'} for w in entries)
    summary = next(w for w in entries if w['id'] == wid)
    assert summary['period'] == token_budget.month()[0]
    assert summary['total_tokens'] == 80 and summary['monthly_limit'] == 100
    assert next(w for w in entries if w['id'] == other)['total_tokens'] == 0
    assert client.get(f'/api/workspaces/{other}/token-budget').status_code == 404
    assert client.get('/api/documents', headers={'X-Workspace-ID': other}).status_code == 404
    assert client.get('/api/conversations', headers={'X-Workspace-ID': other}).status_code == 404
    assert status(client, wid).json()['total_tokens'] == 80
    events = client.get(f'/api/workspaces/{wid}/events?action=workspace.budget_changed').json()['items']
    assert len(events) == 1 and events[0]['changed_fields'] == ['monthly_token_limit']
    assert budget(client, wid, 100).json()['changed'] is False
    assert len(client.get(f'/api/workspaces/{wid}/events?action=workspace.budget_changed').json()['items']) == 1


@pytest.mark.parametrize('operation', ['read', 'write'])
def test_operator_revocation_rechecked_for_budget_responses_and_writes(app, client, monkeypatch, operation):
    wid = workspace(client)
    def revoke():
        with closing(connect(app.state.settings.database_url)) as conn:
            conn.execute('UPDATE account_controls SET is_operator=FALSE')
    if operation == 'write':
        original = token_budget.flush_pending
        def flush(*args):
            original(*args)
            revoke()
        monkeypatch.setattr(token_budget, 'flush_pending', flush)
        assert budget(client, wid, 100).status_code == 403
    else:
        original = token_budget.status
        def read(*args, **kwargs):
            result = original(*args, **kwargs)
            revoke()
            return result
        monkeypatch.setattr(token_budget, 'status', read)
        assert status(client, wid).status_code == 403
    with closing(connect(app.state.settings.database_url)) as conn:
        assert not conn.execute('SELECT 1 FROM workspace_token_budgets WHERE workspace_id=?', (wid,)).fetchone()


def test_member_removal_rechecked_before_budget_response(app, client, second_client, monkeypatch):
    wid = workspace(client)
    join(client, second_client, wid)
    original = token_budget.status
    def read(*args, **kwargs):
        result = original(*args, **kwargs)
        with closing(connect(app.state.settings.database_url)) as conn:
            conn.execute("DELETE FROM workspace_members WHERE workspace_id=? AND user_id=(SELECT id FROM users WHERE email='b@example.org')", (wid,))
        return result
    monkeypatch.setattr(token_budget, 'status', read)
    assert second_client.get(f'/api/workspaces/{wid}/token-budget').status_code == 404


@pytest.mark.parametrize('value', [-1, True, 1.5, '100', 10**12 + 1])
def test_invalid_limits_are_rejected(client, value):
    assert budget(client, workspace(client), value).status_code == 422


def test_unknown_usage_is_visible_and_blocks_limited_workspaces(client, metered):
    wid = workspace(client)
    metered.usage = None
    budget(client, wid, 100)
    assert ask(client, wid).status_code == 200
    result = status(client, wid).json()
    assert result['status'] == 'unmetered' and result['unreported_requests'] == 1 and result['total_tokens'] == 0
    assert ask(client, wid).status_code == 429
    budget(client, wid, None)
    assert ask(client, wid).status_code == 200
    assert status(client, wid).json()['unreported_requests'] == 2


def test_response_parse_failure_still_counts_and_transport_timeout_is_unknown(client, metered):
    wid = workspace(client)
    metered.parse_error = True
    assert ask(client, wid).status_code == 502
    assert status(client, wid).json()['total_tokens'] == 80
    metered.parse_error = False
    metered.status = 429
    assert ask(client, wid).status_code == 502
    assert status(client, wid).json()['unreported_requests'] == 0
    metered.error = httpx.ReadTimeout('fictional timeout')
    assert ask(client, wid).status_code == 502
    assert status(client, wid).json()['unreported_requests'] == 1
    assert budget(client, wid, 1000).json()['blocked']


def test_provider_preflight_failure_does_not_create_unknown_usage(client, metered, monkeypatch):
    monkeypatch.setenv('AI_CHAT_MODEL', '')
    wid = workspace(client)
    assert ask(client, wid).status_code == 502
    assert status(client, wid).json()['unreported_requests'] == 0
    assert metered.calls == 0


def test_limited_members_can_chat_in_parallel_and_inflight_answers_finish_over_budget(client, second_client, metered):
    from concurrent.futures import ThreadPoolExecutor
    wid = workspace(client)
    join(client, second_client, wid)
    budget(client, wid, 100)
    assert ask(client, wid).status_code == 200  # 20 tokens remain.
    barrier = threading.Barrier(2)
    # Neither provider response can finish until both members' calls started.
    metered.hook = lambda: barrier.wait(5)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(ask, client, wid)
        second = pool.submit(ask, second_client, wid)
        assert first.result(timeout=10).status_code == 200
        assert second.result(timeout=10).status_code == 200
    current = status(client, wid).json()
    assert current['total_tokens'] == 240 and current['blocked']
    assert 'busy' not in current
    assert ask(client, wid).status_code == 429
    assert ask(second_client, wid).status_code == 429
    assert metered.calls == 3


def test_new_month_keeps_history_and_assigns_inflight_usage_to_start_month(client, metered, monkeypatch):
    wid = workspace(client)
    periods = ['2026-12', '2027-01-01T00:00:00+01:00']
    monkeypatch.setattr(token_budget, 'month', lambda: tuple(periods))
    budget(client, wid, 70)
    def change_month():
        periods[:] = ['2027-01', '2027-02-01T00:00:00+01:00']
    metered.hook = change_month
    assert ask(client, wid).status_code == 200
    result = status(client, wid).json()
    assert result['total_tokens'] == 0 and not result['blocked'] and result['monthly_limit'] == 70
    assert result['history'][0]['period'] == '2026-12' and result['history'][0]['total_tokens'] == 80
    metered.hook = None
    assert ask(client, wid).status_code == 200
    assert status(client, wid).json()['blocked']


def test_revoked_account_usage_is_counted_even_when_response_is_denied(app, client, second_client, metered):
    from test_administration import account, state
    wid = workspace(second_client)
    uid = account(client)['id']
    metered.hook = lambda: state(client, uid)
    assert ask(second_client, wid).status_code == 401
    with closing(connect(app.state.settings.database_url)) as conn:
        assert token_budget.status(conn, wid, details=True, history=True)['total_tokens'] == 80


def test_interrupted_calls_are_unknown_and_finalization_is_idempotent(app, client):
    wid = workspace(client)
    meter = token_budget.Meter(app.state.settings, wid, app.state.database_lease.check, lambda: None)
    first = meter.begin()
    meter.finish(first, {'total_tokens': 80})
    meter.finish(first, {'total_tokens': 80})
    meter.begin()
    with closing(connect(app.state.settings.database_url)) as conn:
        token_budget.recover_interrupted(conn)
        token_budget.recover_interrupted(conn)
    current = status(client, wid).json()
    assert current['total_tokens'] == 80 and current['unreported_requests'] == 1


def test_budget_audit_failure_rolls_back(app, client, monkeypatch):
    wid = workspace(client)
    def fail(*args, **kwargs):
        raise RuntimeError('fictional audit failure')
    monkeypatch.setattr(token_budget, 'record', fail)
    with pytest.raises(RuntimeError, match='fictional audit failure'):
        budget(client, wid, 50)
    assert status(client, wid).json()['monthly_limit'] is None


@pytest.mark.parametrize('error', [httpx.ConnectError('offline'), httpx.ConnectTimeout('offline'), httpx.PoolTimeout('busy'),
                                 httpx.UnsupportedProtocol('unsupported'), httpx.LocalProtocolError('invalid headers')])
def test_connection_failures_do_not_block_budget(client, metered, error):
    wid = workspace(client)
    budget(client, wid, 100)
    metered.error = error
    assert ask(client, wid).status_code == 502
    current = status(client, wid).json()
    assert current['total_tokens'] == 0 and not current['blocked']
    assert current['unreported_requests'] == 0
    metered.error = None
    assert ask(client, wid).status_code == 200


@pytest.mark.parametrize('code', [301, 307, 402])
def test_redirects_and_payment_rejections_do_not_consume_tokens(client, metered, code):
    wid = workspace(client)
    budget(client, wid, 100)
    metered.status = code
    assert ask(client, wid).status_code == 502
    current = status(client, wid).json()
    assert not current['blocked'] and not current['total_tokens']


@pytest.mark.parametrize('code', [408, 499, 500, 503])
def test_ambiguous_provider_errors_are_not_zero_usage(client, metered, code):
    wid = workspace(client)
    budget(client, wid, 100)
    metered.status = code
    assert ask(client, wid).status_code == 502
    assert status(client, wid).json()['status'] == 'unmetered'


@pytest.mark.parametrize('refresh', ['detail', 'list'])
def test_finalization_failure_retries_exact_usage_on_status_without_restart(app, client, metered, monkeypatch, refresh):
    import psycopg
    wid = workspace(client)
    budget(client, wid, 100)
    original = token_budget.Meter._persist
    def unavailable(*args):
        raise psycopg.OperationalError('fictional database outage')
    monkeypatch.setattr(token_budget.Meter, '_persist', unavailable)
    assert ask(client, wid).status_code == 503
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM workspace_token_calls WHERE workspace_id=?', (wid,)).fetchone()[0] == 1
    monkeypatch.setattr(token_budget.Meter, '_persist', original)
    current = (status(client, wid).json() if refresh == 'detail' else
               next(row for row in client.get('/api/admin/workspaces').json() if row['id'] == wid))
    assert current['total_tokens'] == 80 and not current['unreported_requests']
    assert status(client, wid).json()['total_tokens'] == 80
    assert ask(client, wid).status_code == 200


def test_uncertain_commit_retry_does_not_double_count(client, metered, monkeypatch):
    import psycopg
    wid = workspace(client)
    original = token_budget.Meter._persist
    calls = []
    def committed(*args):
        original(*args)
        calls.append(True)
        if len(calls) == 1:
            raise psycopg.OperationalError('fictional lost commit acknowledgment')
    monkeypatch.setattr(token_budget.Meter, '_persist', committed)
    assert ask(client, wid).status_code == 200
    assert len(calls) == 2 and status(client, wid).json()['total_tokens'] == 80


def test_lost_admission_acknowledgment_leaves_no_unknown_usage(app, client, metered, monkeypatch):
    import psycopg
    wid = workspace(client)
    budget(client, wid, 100)
    original = token_budget.Meter._begin
    def committed(*args):
        original(*args)
        raise psycopg.OperationalError('fictional lost admission acknowledgment')
    monkeypatch.setattr(token_budget.Meter, '_begin', committed)
    assert ask(client, wid).status_code == 500
    assert metered.calls == 0
    with closing(connect(app.state.settings.database_url)) as conn:
        token_budget.recover_interrupted(conn)
    current = status(client, wid).json()
    assert not current['blocked'] and not current['unreported_requests'] and current['total_tokens'] == 0
    monkeypatch.setattr(token_budget.Meter, '_begin', original)
    assert ask(client, wid).status_code == 200


def test_healthy_finalization_is_not_repeated_by_other_status_requests(app, client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    wid = workspace(client)
    meter = token_budget.Meter(app.state.settings, wid, app.state.database_lease.check, lambda: None)
    key = meter.begin()
    original = token_budget.Meter._persist
    entered, release = threading.Event(), threading.Event()
    calls = []
    def slow(*args):
        calls.append(True)
        entered.set()
        assert release.wait(5)
        original(*args)
    monkeypatch.setattr(token_budget.Meter, '_persist', slow)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(meter.finish, key, {'total_tokens': 80})
        try:
            assert entered.wait(3)
            assert not status(client, wid).json()['blocked']
            assert len(calls) == 1
        finally:
            release.set()
        future.result(timeout=5)
    assert status(client, wid).json()['total_tokens'] == 80 and len(calls) == 1


def test_connection_open_failure_is_retryable_and_later_recovers(client, metered, monkeypatch):
    wid = workspace(client)
    budget(client, wid, 100)
    original = token_budget.connect
    attempts = []
    def unavailable(*args, **kwargs):
        attempts.append(True)
        raise RuntimeError('PostgreSQL connection failed; check DATABASE_URL and server availability')
    metered.hook = lambda: monkeypatch.setattr(token_budget, 'connect', unavailable)
    assert ask(client, wid).status_code == 503
    assert len(attempts) == 3
    monkeypatch.setattr(token_budget, 'connect', original)
    current = status(client, wid).json()
    assert current['total_tokens'] == 80 and not current['unreported_requests']


def test_enabling_limit_after_unreported_usage_and_raising_does_not_clear_it(client, metered):
    wid = workspace(client)
    metered.usage = None
    assert ask(client, wid).status_code == 200
    assert budget(client, wid, 100).json()['status'] == 'unmetered'
    assert budget(client, wid, 1000).json()['status'] == 'unmetered'
    assert budget(client, wid, None).json()['blocked'] is False


def test_limit_enabled_during_unlimited_call_still_allows_parallel_admission(client, metered):
    wid = workspace(client)
    def during_call():
        assert not budget(client, wid, 50).json()['blocked']
        metered.hook = None
        assert ask(client, wid).status_code == 200
    metered.hook = during_call
    assert ask(client, wid).status_code == 200
    assert status(client, wid).json()['total_tokens'] == 160
    assert status(client, wid).json()['blocked']


def test_recovery_charges_interrupted_call_to_its_original_month(app, client, monkeypatch):
    wid = workspace(client)
    monkeypatch.setattr(token_budget, 'month', lambda: ('2026-11', '2026-12-01T00:00:00+01:00'))
    token_budget.Meter(app.state.settings, wid, app.state.database_lease.check, lambda: None).begin()
    monkeypatch.setattr(token_budget, 'month', lambda: ('2026-12', '2027-01-01T00:00:00+01:00'))
    budget(client, wid, 100)
    with closing(connect(app.state.settings.database_url)) as conn:
        token_budget.recover_interrupted(conn)
    current = status(client, wid).json()
    assert not current['blocked'] and not current['unreported_requests']
    assert current['history'][0]['period'] == '2026-11' and current['history'][0]['unreported_requests'] == 1


def test_schema_seven_upgrade_preserves_members_and_accepts_budget_audit(app, client):
    from backend.storage.postgres import initialize
    wid = workspace(client)
    with closing(connect(app.state.settings.database_url)) as conn:
        before = conn.execute('SELECT COUNT(*) FROM workspace_members').fetchone()[0]
        conn.execute('DROP TABLE workspace_defaults,workspace_token_calls,workspace_token_months,workspace_token_budgets')
        from backend.storage.schema import EVENT_ACTION_CHECK
        old_check = EVENT_ACTION_CHECK.replace(",\'workspace.budget_changed\'", '')
        conn.execute('ALTER TABLE admin_events DROP CONSTRAINT admin_events_action_check')
        conn.execute('ALTER TABLE admin_events ADD CONSTRAINT admin_events_action_check ' + old_check)
        conn.execute('UPDATE raypage_schema SET version=7')
        initialize(conn)
        initialize(conn)
        assert conn.execute('SELECT version FROM raypage_schema').fetchone()[0] == SCHEMA_VERSION
        assert conn.execute('SELECT COUNT(*) FROM workspace_members').fetchone()[0] == before
    assert status(client, wid).json()['monthly_limit'] is None
    assert budget(client, wid, 100).status_code == 200
    assert len(client.get(f'/api/workspaces/{wid}/events?action=workspace.budget_changed').json()['items']) == 1


def test_backup_restores_budget_totals_and_recovers_pending_calls(app, tmp_path, metered):
    from fastapi.testclient import TestClient
    from scripts.backup import create_backup, restore_backup
    from scripts.test_database import isolated_database
    settings = app.state.settings
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        wid = workspace(client)
        budget(client, wid, 100)
        assert ask(client, wid).status_code == 200
        token_budget.Meter(settings, wid, app.state.database_lease.check, lambda: None).begin()
    archive = tmp_path / 'budget.zip'
    create_backup(settings.data_dir, archive, settings.database_url)
    with isolated_database() as url:
        restore_backup(archive, tmp_path / 'restored', url)
        with closing(connect(url)) as conn:
            token_budget.recover_interrupted(conn)
            current = token_budget.status(conn, wid, details=True, history=True)
            assert current['monthly_limit'] == 100 and current['total_tokens'] == 80
            assert current['unreported_requests'] == 1 and current['status'] == 'unmetered'


def test_embeddings_and_title_calls_outside_chat_scope_are_not_metered(app, client, metered):
    wid = workspace(client)
    budget(client, wid, 0)
    # Title suggestions call the chat provider outside the user-chat scope.
    inference.post('/chat/completions', {'messages': []})
    with token_budget.chat_scope(app.state.settings, wid, app.state.database_lease.check, lambda: None):
        inference.post('/embeddings', {'input': ['fictional text']})
    current = status(client, wid).json()
    assert current['total_tokens'] == 0 and not current['history']


def test_concurrent_flush_and_finish_count_once(app, client, monkeypatch):
    import psycopg
    wid = workspace(client)
    meter = token_budget.Meter(app.state.settings, wid, app.state.database_lease.check, lambda: None)
    ticket = meter.begin()
    original = token_budget.Meter._persist
    def fail(*args):
        raise psycopg.OperationalError('fictional temporary failure')
    monkeypatch.setattr(token_budget.Meter, '_persist', fail)
    with pytest.raises(token_budget.BudgetError):
        meter.finish(ticket, {'total_tokens': 80})
    barrier = threading.Barrier(2)
    def simultaneous(*args):
        barrier.wait(5)
        original(*args)
    monkeypatch.setattr(token_budget.Meter, '_persist', simultaneous)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(token_budget.flush_pending, app.state.settings, app.state.database_lease.check, wid)
        b = pool.submit(meter.finish, ticket, {'total_tokens': 80})
        a.result(timeout=10)
        b.result(timeout=10)
    current = status(client, wid).json()
    assert current['total_tokens'] == 80 and not current['unreported_requests']


@pytest.mark.parametrize('instant, expected', [
    ('2026-12-31T23:30:00+00:00', ('2027-01', '2027-02-01T00:00:00+01:00')),
    ('2026-12-15T12:00:00+00:00', ('2026-12', '2027-01-01T00:00:00+01:00')),
    ('2026-03-15T12:00:00+00:00', ('2026-03', '2026-04-01T00:00:00+02:00')),
])
def test_budget_month_uses_berlin_boundaries(monkeypatch, instant, expected):
    from datetime import datetime
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz):
            return datetime.fromisoformat(instant).astimezone(tz)
    monkeypatch.setattr(token_budget, 'datetime', FixedClock)
    assert token_budget.month() == expected


@pytest.mark.parametrize('role', ['viewer', 'member', 'owner'])
def test_workspace_provisioning_requires_operator(app, client, second_client, role):
    wid = workspace(second_client)
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('UPDATE workspace_members SET role=? WHERE workspace_id=?', (role, wid))
    assert second_client.post('/api/workspaces', json={'name': 'Bypass'}).status_code == 403
    assert second_client.post('/api/admin/workspaces', json={'name': 'Bypass', 'owner_email': 'b@example.org', 'personal': True}).status_code == 403


def test_invited_reader_never_bootstraps_personal_workspace(app, client):
    from fastapi.testclient import TestClient
    wid = workspace(client)
    invitation = client.post(f'/api/workspaces/{wid}/invites', json={'email': 'new-reader@example.org', 'role': 'viewer'}).json()
    with TestClient(app, base_url='http://localhost') as guest:
        accepted = guest.post('/api/invites/accept', json={'token': invitation['token'], 'password': PASSWORD})
        assert accepted.status_code == 200
        uid = accepted.json()['user']['id']
        items = guest.get('/api/workspaces').json()
        assert len(items) == 1 and items[0]['id'] == wid and items[0]['role'] == 'viewer'
        assert client.delete(f'/api/workspaces/{wid}/members/{uid}').status_code == 200
        guest.post('/api/auth/logout')
        assert guest.post('/api/auth/login', json={'email': 'new-reader@example.org', 'password': PASSWORD}).status_code == 200
        assert guest.get('/api/workspaces').json() == []
        assert guest.post('/api/workspaces', json={'name': 'Bypass'}).status_code == 403


def test_workspace_creation_budget_and_owner_access(client, second_client):
    original = workspace(second_client)
    created = client.post('/api/admin/workspaces', json={
        'name': 'Personal archive', 'owner_email': ' B@EXAMPLE.ORG ', 'personal': True, 'monthly_limit': 250,
    })
    assert created.status_code == 200, created.text
    wid = created.json()['id']
    assert created.json()['monthly_limit'] == 250
    items = second_client.get('/api/workspaces').json()
    assert next(item for item in items if item['id'] == wid)['role'] == 'owner'
    assert client.get('/api/documents', headers={'X-Workspace-ID': wid}).status_code == 404
    assert client.get(f'/api/workspaces/{wid}/members').status_code == 404
    assert status(client, original).json()['monthly_limit'] is None
    unlimited = client.post('/api/admin/workspaces', json={
        'name': 'Personal unlimited', 'owner_email': 'b@example.org', 'personal': True,
    }).json()
    assert unlimited['monthly_limit'] is None
    assert status(client, wid).json()['monthly_limit'] == 250
    events = client.get('/api/admin/events').json()['items']
    assert any(e['action'] == 'workspace.created' and e['workspace_id'] == wid for e in events)


def test_provisioning_rejects_missing_or_disabled_owner(app, client, second_client):
    for body, code in [({'name': 'Test', 'owner_email': 'missing@example.org'}, 404),
                       ({'name': ' ', 'owner_email': 'b@example.org'}, 422),
                       ({'name': 'Test', 'owner_email': 'invalid'}, 422),
                       ({'name': 'Test', 'owner_email': 'b@example.org', 'personal': 'true'}, 422)]:
        assert client.post('/api/admin/workspaces', json=body).status_code == code
    with closing(connect(app.state.settings.database_url)) as conn:
        uid = conn.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()[0]
        conn.execute("INSERT INTO account_controls(user_id,disabled_at) VALUES(?,'2026-12-01')", (uid,))
        before = conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0]
    assert client.post('/api/admin/workspaces', json={'name': 'Test', 'owner_email': 'b@example.org'}).status_code == 404
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0] == before


def test_schema_eight_upgrade_preserves_budgets(app, client):
    from backend.storage.postgres import initialize
    wid = workspace(client)
    budget(client, wid, 321)
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('DROP TABLE workspace_defaults')
        conn.execute('UPDATE raypage_schema SET version=8')
        initialize(conn)
        assert token_budget.status(conn, wid, details=True)['monthly_limit'] == 321


@pytest.mark.parametrize('path,method,body', [
    ('/api/workspaces', 'post', {'name': 'Revoked'}),
    ('/api/admin/workspaces', 'post', {'name': 'Revoked', 'owner_email': 'a@example.org', 'personal': True}),
])
def test_provisioning_authority_rechecked_at_write(app, client, monkeypatch, path, method, body):
    from backend.storage.postgres import Connection
    original = Connection.begin_write
    with closing(connect(app.state.settings.database_url)) as conn:
        count = conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0]
    def begin(conn):
        if getattr(conn, 'request_grant', None) and conn.request_grant.operator_required:
            with closing(connect(app.state.settings.database_url)) as other:
                other.execute('UPDATE account_controls SET is_operator=FALSE')
        return original(conn)
    monkeypatch.setattr(Connection, 'begin_write', begin)
    assert getattr(client, method)(path, json=body).status_code == 403
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0] == count


def test_personal_workspace_creation_rolls_back_if_budget_write_fails(app, client, monkeypatch):
    with closing(connect(app.state.settings.database_url)) as conn:
        count = conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0]
    def fail(*args):
        raise RuntimeError('Synthetic budget persistence failure')
    monkeypatch.setattr(token_budget, 'set_limit', fail)
    with pytest.raises(RuntimeError, match='Synthetic budget persistence failure'):
        client.post('/api/admin/workspaces', json={'name': 'Rollback', 'owner_email': 'a@example.org', 'personal': True})
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0] == count
        assert not conn.execute("SELECT 1 FROM admin_events WHERE action='workspace.created'").fetchone()


@pytest.mark.parametrize('personal', [False, True])
@pytest.mark.parametrize('limit', [None, 0, 12345])
def test_workspace_creation_accepts_explicit_budget(client, personal, limit):
    result = client.post('/api/admin/workspaces', json={
        'name': 'Explicit budget', 'owner_email': 'a@example.org', 'personal': personal, 'monthly_limit': limit,
    })
    assert result.status_code == 200, result.text
    created = result.json()
    assert created['monthly_limit'] == limit
    current = status(client, created['id']).json()
    assert current['monthly_limit'] == limit and current['blocked'] == (limit == 0)


@pytest.mark.parametrize('limit', [-1, True, 1.5, '100', 10**12 + 1])
def test_workspace_creation_rejects_invalid_explicit_budget(app, client, limit):
    with closing(connect(app.state.settings.database_url)) as conn:
        before = conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0]
    result = client.post('/api/admin/workspaces', json={
        'name': 'Invalid budget', 'owner_email': 'a@example.org', 'monthly_limit': limit,
    })
    assert result.status_code == 422
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0] == before


@pytest.mark.parametrize('personal', [False, True])
def test_omitted_creation_budget_ignores_retired_defaults(app, client, personal):
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('INSERT INTO workspace_defaults(singleton,personal_monthly_limit) VALUES(1,500)')
    created = client.post('/api/admin/workspaces', json={
        'name': 'No default', 'owner_email': 'a@example.org', 'personal': personal,
    })
    assert created.status_code == 200
    assert created.json()['monthly_limit'] is None
    assert client.get('/api/admin/workspace-defaults').status_code == 404
    assert client.put('/api/admin/workspace-defaults', json={'monthly_limit': 100}).status_code == 404
