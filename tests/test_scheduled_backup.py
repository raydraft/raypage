import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import zipfile
import signal
import subprocess
import sys
import time

import pytest

from scripts import scheduled_backup as runner


@pytest.fixture(autouse=True)
def database_backend():
    # This host controller has no Python database dependency.
    yield


def archive(path, corrupt=False):
    rows = b'1,"fictional multiline\nvalue"\n'
    content = {'db/tables/users.csv': rows, 'uploads/example.pdf': b'%PDF fictional',
               'security/mfa.key': b'fictional-key-for-byte-verification'}
    metadata = {'format': 2, 'database': {'schema_version': 4, 'tables': {'users': {'rows': 1}}},
                'sha256': {name: hashlib.sha256(value).hexdigest() for name, value in content.items()}}
    if corrupt:
        content['uploads/example.pdf'] += b'changed'
    with zipfile.ZipFile(path, 'w') as output:
        for name, value in content.items():
            output.writestr(name, value)
        output.writestr('backup.json', json.dumps(metadata))


class Docker:
    def __init__(self, fail=None, corrupt=False):
        self.fail, self.corrupt = fail, corrupt
        self.calls = []
        self.info = {'Id': 'a' * 64, 'Name': '/fixture-raypage-1', 'Image': 'sha256:old-image',
                     'Config': {'Env': ['DATA_DIR=/app/data', 'DATABASE_URL=postgresql://fictional:password@db/test'],
                                'Labels': {'com.docker.compose.service': 'raypage'}, 'Healthcheck': {'Test': ['CMD', 'true']},
                                'User': '10001'},
                     'Mounts': [{'Destination': '/app/data', 'Type': 'volume', 'Name': 'fixture_archive'}],
                     'NetworkSettings': {'Networks': {'fixture_default': {}}},
                     'State': {'Running': True, 'Health': {'Status': 'healthy'}, 'StartedAt': 'old'}, 'HostConfig': {}}

    def require_local(self):
        pass

    def inspect(self, container):
        if container == 'helper':
            return {'State': {'ExitCode': 1 if self.fail == 'helper_exit' else 0}}
        if self.fail == 'inspect':
            raise runner.BackupError('Docker inspect failed')
        return copy.deepcopy(self.info)

    def call(self, *args, **kwargs):
        self.calls.append(args)
        action = 'backup' if args[:2] == ('start', '--attach') else args[0]
        if action == self.fail:
            raise runner.BackupError('Fictional ' + action + ' failure')
        if action == 'run':
            root = Path(args[args.index('--mount') + 1].split('src=')[1].split(',dst=')[0])
            probe = root / args[-1]
            probe.mkdir()
            (probe / 'probe').write_text('ok')
        if action == 'create':
            mount = args[args.index('--mount') + 1]
            self.destination = Path(mount.split('src=')[1].split(',dst=')[0])
            self.filename = Path(args[-1]).relative_to('/backups')
            assert args[args.index('--entrypoint') + 1] == 'python'
            assert 'sha256:old-image' in args
            assert kwargs['env']['DATABASE_URL'].endswith('@db/test')
            assert not any('password' in arg for arg in args)
            return 'helper'
        if action == 'backup':
            (self.destination / self.filename).parent.mkdir(mode=0o700)
            archive(self.destination / self.filename, self.corrupt)
        return ''

    def healthy(self, container, **kwargs):
        self.calls.append(('healthy', container))
        if self.fail == 'health':
            raise runner.BackupError('Fictional unhealthy service')


def test_backup_checks_then_retains_only_its_own_files(tmp_path):
    unknown = tmp_path / 'manual-backup.zip'
    unknown.write_bytes(b'leave alone')
    first = runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), keep=1)
    old = tmp_path / first['backups'][0]['name']
    second = runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), keep=1)
    assert not old.exists()
    assert len(second['backups']) == 1
    assert unknown.read_bytes() == b'leave alone'
    assert runner.verify_backup(tmp_path / second['backups'][0]['name']) == 4
    assert runner.status(tmp_path)['overdue'] is False
    assert 'password' not in (tmp_path / 'status.json').read_text()


@pytest.mark.parametrize('failure', ['stop', 'backup', 'helper_exit', 'health'])
def test_failure_restarts_service_and_preserves_previous_backups(tmp_path, failure):
    old = runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), keep=1)
    docker = Docker(fail=failure)
    with pytest.raises(runner.BackupError):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker, keep=1)
    assert ('start', 'a' * 64) in docker.calls
    assert docker.calls.index(('rm', '--force', 'helper')) < docker.calls.index(('start', 'a' * 64))
    state = runner.read_state(tmp_path)
    assert state['phase'] == 'failed' and state['last_success'] == old['last_success']
    assert (tmp_path / old['backups'][0]['name']).exists()


def test_corrupt_backup_does_not_prune_and_service_is_restarted(tmp_path):
    old = runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), keep=1)
    docker = Docker(corrupt=True)
    with pytest.raises(runner.BackupError, match='integrity'):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker, keep=1)
    assert ('healthy', 'a' * 64) in docker.calls
    assert (tmp_path / old['backups'][0]['name']).exists()


def test_cross_destination_reservation_failure_never_stops_service(tmp_path):
    docker = Docker(fail='create')
    with pytest.raises(runner.BackupError):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    assert not any(call[0] in ('stop', 'start', 'rm') for call in docker.calls)


@pytest.mark.parametrize('owned',[True,False])
def test_interrupted_create_only_removes_its_own_reservation(tmp_path,owned):
    docker=Docker(fail='create')
    docker.info['Config']['Labels']['org.raypage.maintenance-run']='.raypage-pending-123456abcdef' if owned else 'another-run'
    with pytest.raises(runner.BackupError):
        runner.create_snapshot_helper(docker,docker.info,tmp_path,'.raypage-pending-123456abcdef')
    removed=[c for c in docker.calls if c[0]=='rm']
    assert removed==([('rm','--force','a'*64)] if owned else [])


def test_destination_lock_excludes_concurrent_runner(tmp_path):
    with runner.destination_lock(tmp_path):
        with pytest.raises(runner.BackupError, match='Another backup'):
            runner.backup('fixture-raypage-1', tmp_path, docker=Docker())


def test_schedule_skips_recent_success_but_retries_overdue_failed_run(tmp_path):
    runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    docker = Docker()
    assert runner.backup('fixture-raypage-1', tmp_path, docker=docker, if_due=True)['skipped']
    assert not docker.calls
    state = runner.read_state(tmp_path)
    state['phase'] = 'failed'
    state['last_success'] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    runner.write_json(tmp_path / 'status.json', state)
    assert runner.backup('fixture-raypage-1', tmp_path, docker=docker, if_due=True)['phase'] == 'complete'


@pytest.mark.parametrize('modified', ['contents', 'symlink'])
def test_retention_refuses_changed_owned_files(tmp_path, modified):
    state = runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    old = tmp_path / state['backups'][0]['name']
    if modified == 'contents':
        old.write_bytes(b'modified')
    else:
        old.unlink()
        old.symlink_to(tmp_path / 'missing')
    with pytest.raises(runner.BackupError, match='Retention'):
        runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), keep=1)
    assert old.exists() or old.is_symlink()
    assert runner.status(tmp_path)['phase'] == 'failed'


def test_different_instance_cannot_reuse_destination(tmp_path):
    runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    docker = Docker()
    docker.info['Mounts'][0]['Name'] = 'other_archive'
    with pytest.raises(runner.BackupError, match='another instance'):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    assert not docker.calls


def test_daemon_failure_is_visible_without_replacing_last_success(tmp_path):
    previous = runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    with pytest.raises(runner.BackupError):
        runner.backup('fixture-raypage-1', tmp_path, docker=Docker(fail='inspect'))
    state = runner.status(tmp_path)
    assert state['phase'] == 'failed'
    assert state['last_success'] == previous['last_success']


def test_missing_status_is_overdue_and_rejects_path_traversal(tmp_path):
    assert runner.status(tmp_path)['overdue']
    runner.write_json(tmp_path / 'status.json', {'format': 1, 'backups': [{'name': '../outside', 'sha256': 'a' * 64}]})
    with pytest.raises(runner.BackupError, match='Invalid backup status'):
        runner.read_state(tmp_path)


def test_large_postgres_text_field_is_a_valid_snapshot(tmp_path):
    path = tmp_path / 'large.zip'
    value = b'1,"' + b'x' * 200_000 + b'"\n'
    name = 'db/tables/messages.csv'
    metadata = {'format': 2, 'database': {'schema_version': 4, 'tables': {'messages': {'rows': 1}}},
                'sha256': {name: hashlib.sha256(value).hexdigest()}}
    with zipfile.ZipFile(path, 'w') as saved:
        saved.writestr(name, value)
        saved.writestr('backup.json', json.dumps(metadata))
    assert runner.verify_backup(path) == 4


def test_state_write_failure_after_snapshot_still_leaves_app_healthy(tmp_path, monkeypatch):
    original = runner.write_json
    def fail_verification_status(path, state):
        if state.get('phase') == 'verifying':
            raise OSError('fictional full disk')
        original(path, state)
    monkeypatch.setattr(runner, 'write_json', fail_verification_status)
    docker = Docker()
    with pytest.raises(runner.BackupError):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    assert ('healthy', 'a' * 64) in docker.calls
    assert runner.read_state(tmp_path)['phase'] == 'failed'


def test_remote_docker_host_is_rejected(monkeypatch):
    monkeypatch.delenv('DOCKER_CONTEXT', raising=False)
    monkeypatch.setenv('DOCKER_HOST', 'ssh://example.test')
    with pytest.raises(runner.BackupError, match='local Docker'):
        runner.Docker().require_local()


def test_explicit_docker_context_wins_over_docker_host(monkeypatch):
    monkeypatch.setenv('DOCKER_CONTEXT', 'desktop-linux')
    monkeypatch.setenv('DOCKER_HOST', 'ssh://ignored.example.test')
    docker = runner.Docker()
    monkeypatch.setattr(docker, 'call', lambda *args: json.dumps([{'Endpoints': {'docker': {'Host': 'unix:///local/socket'}}}]))
    docker.require_local()


def test_status_reports_missing_latest_backup(tmp_path):
    state = runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    (tmp_path / state['backups'][-1]['name']).unlink()
    assert not runner.status(tmp_path)['latest_available']


def test_skipped_run_updates_monitoring_interval(tmp_path):
    runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    assert runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), if_due=True, interval_hours=48)['skipped']
    assert runner.status(tmp_path)['interval_hours'] == 48


def test_retention_failure_does_not_create_hourly_snapshots(tmp_path):
    state = runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    (tmp_path / state['backups'][0]['name']).write_bytes(b'modified')
    with pytest.raises(runner.BackupError, match='Retention'):
        runner.backup('fixture-raypage-1', tmp_path, docker=Docker(), keep=1)
    docker = Docker()
    for _ in range(3):
        result = runner.backup('fixture-raypage-1', tmp_path, docker=docker, keep=1, if_due=True)
        assert result['skipped'] and result['error']
    assert not docker.calls
    assert len(runner.read_state(tmp_path)['backups']) == 2


def test_corrupt_attempts_remove_their_staging_directories(tmp_path):
    for _ in range(3):
        with pytest.raises(runner.BackupError):
            runner.backup('fixture-raypage-1', tmp_path, docker=Docker(corrupt=True))
        assert not list(tmp_path.glob('.raypage-pending-*'))


def test_recorded_stale_staging_is_removed_after_reservation(tmp_path):
    pending = '.raypage-pending-' + 'b' * 12
    (tmp_path / pending).mkdir()
    (tmp_path / pending / 'snapshot.zip').write_bytes(b'old partial')
    (tmp_path / pending / '.raypage-backup-temporary').mkdir()
    state = {'format': 1, 'backups': [], 'last_success': None, 'pending': pending}
    runner.write_json(tmp_path / 'status.json', state)
    with pytest.raises(runner.BackupError):
        runner.backup('fixture-raypage-1', tmp_path, docker=Docker(fail='create'))
    assert (tmp_path / pending).exists()
    runner.backup('fixture-raypage-1', tmp_path, docker=Docker())
    assert not (tmp_path / pending).exists()


@pytest.mark.parametrize('point', ['rm', 'start', 'healthy'])
@pytest.mark.parametrize('cancel_signal', [signal.SIGTERM, signal.SIGHUP])
def test_first_termination_during_cleanup_cannot_skip_restart(tmp_path, point, cancel_signal):
    class SignalDocker(Docker):
        def call(self, *args, **kwargs):
            if args[0] == point and (point != 'start' or args[1] != '--attach'):
                os.kill(os.getpid(), cancel_signal)
            return super().call(*args, **kwargs)

        def healthy(self, container, **kwargs):
            if point == 'healthy':
                os.kill(os.getpid(), cancel_signal)
            super().healthy(container, **kwargs)

    def interrupted(signum, frame):
        raise runner.BackupError('Test SIGTERM')
    original = signal.signal(cancel_signal, interrupted)
    try:
        docker = SignalDocker()
        assert runner.backup('fixture-raypage-1', tmp_path, docker=docker)['phase'] == 'complete'
        assert ('healthy', 'a' * 64) in docker.calls
        assert signal.getsignal(cancel_signal) is interrupted
    finally:
        signal.signal(cancel_signal, original)


def test_recovery_does_not_accept_old_health_while_shutdown_is_pending(monkeypatch):
    states = iter([
        {'Running': True, 'Health': {'Status': 'healthy'}, 'StartedAt': 'old'},
        {'Running': False, 'Health': {'Status': 'healthy'}, 'StartedAt': 'old'},
        {'Running': True, 'Health': {'Status': 'starting'}, 'StartedAt': 'new'},
        {'Running': True, 'Health': {'Status': 'healthy'}, 'StartedAt': 'new'},
    ])
    docker = runner.Docker()
    calls = []
    monkeypatch.setattr(docker, 'inspect', lambda name: {'State': next(states)})
    monkeypatch.setattr(docker, 'call', lambda *args: calls.append(args))
    monkeypatch.setattr(runner.time, 'sleep', lambda seconds: None)
    docker.healthy('fixture', previous_started_at='old')
    assert calls == [('start', 'fixture')]
    with pytest.raises(StopIteration):
        next(states)


def test_stale_recovery_never_restarts_a_later_stopped_generation(monkeypatch):
    docker=runner.Docker();calls=[]
    clock=iter([0,0,2])
    monkeypatch.setattr(runner.time,'monotonic',lambda:next(clock))
    monkeypatch.setattr(runner.time,'sleep',lambda seconds:None)
    monkeypatch.setattr(docker,'inspect',lambda name:{'State':{'Running':False,'StartedAt':'new'}})
    monkeypatch.setattr(docker,'call',lambda *args:calls.append(args))
    with pytest.raises(runner.BackupError):
        docker.healthy('fixture',timeout=1,previous_started_at='old')
    assert not calls


def test_interrupted_stop_is_completed_before_restart(tmp_path):
    class InterruptedDocker(Docker):
        def call(self, *args, **kwargs):
            result = super().call(*args, **kwargs)
            if args[0] == 'stop' and sum(call[0] == 'stop' for call in self.calls) == 1:
                raise runner.BackupError('Interrupted stop')
            return result
    docker = InterruptedDocker()
    with pytest.raises(runner.BackupError, match='Interrupted stop'):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    actions = [call[0] for call in docker.calls]
    assert actions == ['ps', 'run', 'create', 'stop', 'rm', 'stop', 'start', 'healthy']


def test_terminal_interrupt_does_not_reach_recovery_child(tmp_path):
    # Simulate a CLI (like Go's signal.Notify) that reinstalls SIGINT handling.
    binary = tmp_path / 'docker'
    binary.write_text('#!' + sys.executable + '\n' +
                      'import os,signal,time\nfrom pathlib import Path\n'
                      'signal.signal(signal.SIGINT, lambda *args: os._exit(42))\n'
                      'Path(os.environ["TEST_READY"]).touch()\ntime.sleep(1)\nprint("completed")\n')
    binary.chmod(0o700)
    ready = tmp_path / 'ready'
    code = ('from scripts.scheduled_backup import Docker,protect_restart\n'
            'with protect_restart():\n    assert Docker().call("start", "fixture") == "completed"\n')
    process = subprocess.Popen([sys.executable, '-c', code], start_new_session=True,
                               cwd=Path(__file__).resolve().parents[1],
                               env={**os.environ, 'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
                                    'TEST_READY': str(ready)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        end = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < end and process.poll() is None:
            time.sleep(.01)
        assert ready.exists()
        os.killpg(process.pid, signal.SIGINT)
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stderr.decode()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_failed_stop_is_distinguished_from_an_unhealthy_restart(monkeypatch):
    clock = iter([0, 0, 121])
    monkeypatch.setattr(runner.time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(runner.time, 'sleep', lambda seconds: None)
    docker = runner.Docker()
    monkeypatch.setattr(docker, 'inspect', lambda name: {'State': {
        'Running': True, 'Health': {'Status': 'healthy'}, 'StartedAt': 'old'}})
    with pytest.raises(runner.BackupError, match='original container is still healthy'):
        docker.healthy('fixture', previous_started_at='old')


def test_tunnel_backup_reuses_identity_and_only_joins_database_network(tmp_path):
    docker = Docker()
    docker.info['Config']['Labels']['com.docker.compose.project'] = 'fixture'
    before = runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    docker.info['NetworkSettings']['Networks'] = {'fixture_tunnel_proxy': {}, 'fixture_default': {}}
    after = runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    assert before['instance'] == after['instance']
    helpers = [args for args in docker.calls if args[0] == 'create']
    assert len(helpers) == 2
    for args in helpers:
        assert args[args.index('--network') + 1] == 'fixture_default'
        assert 'fixture_tunnel_proxy' not in args


@pytest.mark.parametrize('networks', [
    [], ['fixture_default', 'other_tunnel_proxy'], ['custom', 'fixture_tunnel_proxy'],
    ['fixture_default', 'fixture_tunnel_proxy', 'extra'],
])
def test_ambiguous_networks_rejected_before_backup(tmp_path, networks):
    docker = Docker()
    docker.info['Config']['Labels']['com.docker.compose.project'] = 'fixture'
    docker.info['NetworkSettings']['Networks'] = {name: {} for name in networks}
    with pytest.raises(runner.BackupError, match='network'):
        runner.backup('fixture-raypage-1', tmp_path, docker=docker)
    assert all(call[0] == 'ps' for call in docker.calls)


def test_tunnel_pair_requires_matching_compose_project(tmp_path):
    docker = Docker()
    docker.info['NetworkSettings']['Networks']['fixture_tunnel_proxy'] = {}
    with pytest.raises(runner.BackupError, match='network'):
        runner.snapshot_context(docker.info, tmp_path)


@pytest.mark.parametrize('ambiguous', [False, True])
def test_database_alias_selects_only_a_unique_shared_network(tmp_path, ambiguous):
    class Peers(Docker):
        def call(self, *args, **kwargs):
            if args[:2] == ('ps', '-q'):
                return 'db'
            return super().call(*args, **kwargs)

        def inspect(self, container):
            if container == 'db':
                return {'Config': {'Labels': {'com.docker.compose.project': 'fixture',
                                              'com.docker.compose.service': 'postgres'}},
                        'NetworkSettings': {'Networks': {'custom': {'Aliases': ['db']},
                                                         'aux': {'Aliases': ['db'] if ambiguous else []},
                                                         'fixture_tunnel_proxy': {'Aliases': ['db']}}}}
            return super().inspect(container)
    docker = Peers()
    docker.info['Config']['Labels']['com.docker.compose.project'] = 'fixture'
    docker.info['NetworkSettings']['Networks'] = {'aux': {}, 'fixture_tunnel_proxy': {}, 'custom': {}}
    if ambiguous:
        with pytest.raises(runner.BackupError, match='unique database network'):
            runner.backup('app', tmp_path, docker=docker)
        assert not docker.calls
    else:
        runner.backup('app', tmp_path, docker=docker)
        args = next(call for call in docker.calls if call[0] == 'create')
        assert args[args.index('--network') + 1] == 'custom'


def test_timer_checks_existing_update_journal_before_stopping(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, '__file__', str(tmp_path / 'scripts/scheduled_backup.py'))
    (tmp_path / '.raypage').mkdir()
    (tmp_path / '.raypage/deployment.json').write_text('{"project_name":"fixture","update_backups":"old"}')
    (tmp_path / 'old').mkdir()
    journal = tmp_path / 'old/before-update-old.json'
    journal.write_text('{"started_at":"2026-01-01T10:00:00+00:00","phase":"backup_verified"}')
    docker = Docker()
    docker.info['Config']['Labels']['com.docker.compose.project'] = 'fixture'
    with pytest.raises(runner.BackupError, match='Unfinished update'):
        runner.backup('app', tmp_path, docker=docker)
    assert not any(call[0] in ('create', 'stop') for call in docker.calls)
    journal.write_text('{"started_at":"2026-01-01T10:00:00+00:00","phase":"aborted_old_version_running"}')
    assert runner.backup('app', tmp_path, docker=docker)['phase'] == 'complete'


def test_timer_records_unwritable_destination_before_stop(tmp_path):
    docker = Docker(fail='run')
    with pytest.raises(runner.BackupError, match='cannot write'):
        runner.backup('app', tmp_path, docker=docker)
    assert not any(call[0] in ('create', 'stop') for call in docker.calls)
    assert runner.status(tmp_path)['phase'] == 'failed'


def test_journal_order_survives_copy_and_failed_retries(tmp_path):
    for hour, phase in [(12, 'failed'), (11, 'recovery_required'), (10, 'complete')]:
        path = tmp_path / f'before-update-{hour}.json'
        path.write_text(json.dumps({'started_at': f'2026-01-01T{hour}:00:00+00:00', 'phase': phase}))
        os.utime(path, (100 - hour, 100 - hour))
    with pytest.raises(runner.BackupError, match='before-update-11.json.*archive'):
        runner.check_recovery(tmp_path)
    (tmp_path / 'before-update-11.json').rename(tmp_path / 'verified-recovery.json')
    runner.check_recovery(tmp_path)


def test_private_recovery_directory_explains_required_account(tmp_path, monkeypatch):
    def denied(path):
        raise PermissionError('private-value')
    monkeypatch.setattr(Path, 'iterdir', denied)
    with pytest.raises(runner.BackupError, match='sudo') as exc:
        runner.check_recovery(tmp_path)
    assert 'private-value' not in str(exc.value)
