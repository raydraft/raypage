"""Host-side Docker backup runner. Requires Python 3.11+ and the local Docker CLI."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
import zlib

NAME = re.compile(r'raypage-\d{8}T\d{6}Z-[0-9a-f]{12}\.zip')
PENDING = re.compile(r'\.raypage-pending-[0-9a-f]{12}')
CANCEL_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
HELPER_CODE = ("from pathlib import Path; import runpy,sys; p=Path(sys.argv[1]); "
               "p.parent.mkdir(mode=0o700); sys.argv=['scripts/backup.py','create','--output',str(p)]; "
               "runpy.run_path('scripts/backup.py',run_name='__main__')")


class BackupError(RuntimeError):
    """Public errors contain no captured Docker output or runtime credentials."""


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def protect_restart():
    # Ignore even the FIRST cancellation arriving during cleanup/restart.
    handlers = {}
    if threading.current_thread() is threading.main_thread():
        for sig in CANCEL_SIGNALS:
            handlers[sig] = signal.signal(sig, signal.SIG_IGN)
    try:
        yield
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def remove_pending(destination, name):
    if not name:
        return
    if not isinstance(name, str) or not PENDING.fullmatch(name):
        raise BackupError('Invalid pending backup directory; inspect it locally.')
    path = destination / name
    if path.is_symlink():
        raise BackupError('Pending backup directory must not be a symlink.')
    if path.exists():
        shutil.rmtree(path)


def file_hash(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def write_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix='.status-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as handle:
            json.dump(value, handle, indent=2)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_state(destination):
    path = destination / 'status.json'
    if path.is_symlink():
        raise BackupError('Status must not be a symlink.')
    if not path.exists():
        return {'format': 1, 'backups': [], 'last_success': None}
    try:
        state = json.loads(path.read_text())
        if state['format'] != 1 or not isinstance(state['backups'], list):
            raise ValueError()
        for item in state['backups']:
            if not NAME.fullmatch(item['name']) or not re.fullmatch('[0-9a-f]{64}', item['sha256']):
                raise ValueError()
        return state
    except (ValueError, KeyError, TypeError):
        raise BackupError('Invalid backup status; inspect it before running again.') from None


@contextmanager
def destination_lock(destination):
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(destination / '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError('Another backup is using this destination.') from None
        yield


class Docker:
    def call(self, *args, timeout=60, env=None, cwd=None):
        try:
            return subprocess.run(['docker', *args], check=True, capture_output=True,
                                  text=True, timeout=timeout, env=env, cwd=cwd, start_new_session=True).stdout.strip()
        except (subprocess.SubprocessError, OSError):
            raise BackupError(f'Docker {args[0]} failed or timed out; inspect Docker locally.') from None

    def require_local(self):
        # DOCKER_CONTEXT takes precedence over DOCKER_HOST in the CLI.
        host = os.environ.get('DOCKER_HOST') if not os.environ.get('DOCKER_CONTEXT') else None
        if not host:
            context = json.loads(self.call('context', 'inspect'))[0]
            host = context['Endpoints']['docker']['Host']
        if not host.startswith('unix://'):
            raise BackupError('Scheduled backups require a local Docker Unix socket.')

    def inspect(self, container):
        return json.loads(self.call('inspect', container))[0]

    def healthy(self, container, timeout=120, previous_started_at=None):
        end = time.monotonic() + timeout
        state = {}
        while time.monotonic() < end:
            state = self.inspect(container)['State']
            if (not state.get('Running') and previous_started_at is not None
                    and state.get('StartedAt') == previous_started_at):
                self.call('start', container)
            if (state.get('Running') and state.get('Health', {}).get('Status') == 'healthy'
                    and (previous_started_at is None or state.get('StartedAt') != previous_started_at)):
                return
            time.sleep(1)
        if (previous_started_at is not None and state.get('Running')
                and state.get('Health', {}).get('Status') == 'healthy'
                and state.get('StartedAt') == previous_started_at):
            raise BackupError('Stop did not complete; the original container is still healthy.')
        raise BackupError('Application did not become healthy after restart.')


def verify_backup(path):
    """Check every byte and PostgreSQL table row count without extracting files."""
    csv.field_size_limit(sys.maxsize)
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            metadata = json.loads(archive.read('backup.json'))
            checksums = metadata['sha256']
            database = metadata['database']
            if (metadata['format'] != 2 or len(names) != len(set(names))
                    or set(names) != set(checksums) | {'backup.json'}
                    or {n for n in names if n.startswith('db/')} != {
                        f'db/tables/{table}.csv' for table in database['tables']}):
                raise ValueError()
            for name, expected in checksums.items():
                rel = PurePosixPath(name)
                if (rel.is_absolute() or '..' in rel.parts or rel.as_posix() != name
                        or '\\' in name or rel.parts[0] not in ('db', 'uploads', 'jobs', 'security')
                        or stat.S_ISLNK(archive.getinfo(name).external_attr >> 16)):
                    raise ValueError()
                with archive.open(name) as handle:
                    if hashlib.file_digest(handle, 'sha256').hexdigest() != expected:
                        raise ValueError()
            for table, spec in database['tables'].items():
                with archive.open(f'db/tables/{table}.csv') as handle:
                    rows = sum(1 for _ in csv.reader(io.TextIOWrapper(handle, encoding='utf-8')))
                if rows != spec['rows']:
                    raise ValueError()
        return database['schema_version']
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, csv.Error, zlib.error):
        raise BackupError('Backup integrity verification failed; previous backups are retained.') from None


def prune(destination, state, keep):
    """Only remove catalogued, unchanged regular files belonging to this runner."""
    for item in list(state['backups'][:-keep]):
        path = destination / item['name']
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise BackupError('Retention refused a changed backup path.')
        if path.exists():
            if file_hash(path) != item['sha256']:
                raise BackupError('Retention refused a modified backup; inspect it locally.')
            path.unlink()
        state['backups'].remove(item)
        write_json(destination / 'status.json', state)


def snapshot_context(info, destination):
    config = info['Config']
    environment = dict(item.split('=', 1) for item in config.get('Env', []) if '=' in item)
    data_dir = environment.get('DATA_DIR', '/app/data')
    if PurePosixPath(data_dir).is_relative_to('/backups'):
        raise BackupError('Archive mount conflicts with the backup output mount.')
    mounts = [m for m in info['Mounts'] if m['Destination'] == data_dir]
    if (config.get('Labels', {}).get('com.docker.compose.service') != 'raypage'
            or not config.get('Healthcheck') or len(mounts) != 1
            or mounts[0]['Type'] not in ('volume', 'bind') or not environment.get('DATABASE_URL')):
        raise BackupError('Expected a Raypage Compose container with a mounted archive and health check.')
    networks = list(info['NetworkSettings']['Networks'])
    project = config['Labels'].get('com.docker.compose.project')
    # The optional tunnel adds an isolated proxy network. Only default reaches PostgreSQL.
    if project and set(networks) == {f'{project}_default', f'{project}_tunnel_proxy'}:
        networks = [f'{project}_default']
    if len(networks) != 1:
        raise BackupError('Expected one application network or the Compose default and tunnel_proxy pair.')
    if ',' in str(destination):
        raise BackupError('Backup destination must not contain a comma (Docker mount syntax).')
    if mounts[0]['Type'] == 'bind' and destination.is_relative_to(Path(mounts[0]['Source']).resolve()):
        raise BackupError('Store backups outside the archive directory.')
    identity = {'container': info['Name'], 'archive': mounts[0].get('Name') or mounts[0]['Source'],
                'database': hashlib.sha256(environment['DATABASE_URL'].encode()).hexdigest()}
    return environment, data_dir, networks[0], identity


def reservation_name(identity):
    return 'raypage-backup-' + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]


def create_snapshot_helper(docker, info, destination, pending):
    environment, data_dir, network, identity = snapshot_context(info, destination)
    args = ['create', '--name', reservation_name(identity), '--network', network,
            '--label', 'org.raypage.maintenance-run=' + pending,
            '--volumes-from', info['Id'], '--read-only', '--tmpfs', '/tmp:size=256m,mode=1777',
            '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true',
            '--mount', f'type=bind,src={destination},dst=/backups',
            '--user', info['Config'].get('User') or '0', '--workdir', '/app', '--entrypoint', 'python']
    for host in info.get('HostConfig', {}).get('ExtraHosts') or []:
        args += ['--add-host', host]
    for key in ('DATA_DIR', 'DATABASE_URL'):
        args += ['--env', key]
    try:
        return docker.call(*args, info['Image'], '-c', HELPER_CODE, '/backups/' + pending + '/snapshot.zip',
                           env={**os.environ, 'DATA_DIR': data_dir, 'DATABASE_URL': environment['DATABASE_URL']})
    except BaseException:
        with protect_restart():
            try:
                candidate = docker.inspect(reservation_name(identity))
                if candidate['Config'].get('Labels', {}).get('org.raypage.maintenance-run') == pending:
                    docker.call('rm', '--force', candidate['Id'])
            except (BackupError, KeyError):
                pass  # Daemon loss may still require the documented manual cleanup.
        raise


def backup(container, destination, *, keep=7, interval_hours=24, if_due=False, timeout=3600, docker=None):
    if keep < 1 or interval_hours < 1 or timeout < 1:
        raise BackupError('Keep, interval and timeout must be positive.')
    destination = destination.resolve()
    if ',' in str(destination):
        raise BackupError('Backup destination must not contain a comma (Docker mount syntax).')
    docker = docker or Docker()
    with destination_lock(destination):
        state = read_state(destination)
        try:
            docker.require_local()
            info = docker.inspect(container)
        except BackupError:
            state.update(last_attempt=now(), phase='failed', error='Docker inspection failed; check the daemon and container.')
            write_json(destination / 'status.json', state)
            raise
        _, _, _, identity = snapshot_context(info, destination)
        if state.get('instance') and state['instance'] != identity:
            raise BackupError('This destination belongs to another instance or database configuration.')
        state['instance'] = identity
        if if_due and state.get('last_success'):
            elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(state['last_success'])).total_seconds()
            if elapsed < interval_hours * 3600:
                state['interval_hours'] = interval_hours
                write_json(destination / 'status.json', state)
                return {'skipped': True, 'last_success': state['last_success'], 'error': state.get('error')}
        if not info['State'].get('Running') or info['State'].get('Health', {}).get('Status') != 'healthy':
            state.update(last_attempt=now(), phase='failed', error='Application is not running and healthy.')
            write_json(destination / 'status.json', state)
            raise BackupError('Application must be running and healthy before a scheduled backup.')
        identifier = info['Id']
        helper_name = reservation_name(identity)
        name = 'raypage-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:12] + '.zip'
        pending = '.raypage-pending-' + uuid.uuid4().hex[:12]
        partial = destination / pending / 'snapshot.zip'
        helper = None
        helper_removed = False
        stop_attempted = False
        stop_completed = False
        error = None
        verified = False
        state.update(last_attempt=now(), phase='preparing', error=None, interval_hours=interval_hours,
                     container_id=identifier, helper=helper_name, image=info['Image'])
        write_json(destination / 'status.json', state)
        try:
            # Docker's unique container name excludes other runners even when
            # they use a different destination. Reserve it BEFORE stopping.
            helper = create_snapshot_helper(docker, info, destination, pending)
            # Only a directory explicitly recorded by this runner is removed.
            # Reserving the stable helper name first excludes an older helper.
            remove_pending(destination, state.get('pending'))
            state['pending'] = pending
            state['phase'] = 'backing_up'
            write_json(destination / 'status.json', state)
            stop_attempted = True
            docker.call('stop', '-t', '30', identifier)
            stop_completed = True
            docker.call('start', '--attach', helper, timeout=timeout)
            if docker.inspect(helper)['State']['ExitCode'] != 0:
                raise BackupError('Backup helper failed; inspect storage permissions and database availability.')
            verified = True  # Full checksum verification follows after restart.
        except BaseException as exc:
            error = exc
        finally:
            # A timed-out attached CLI can leave its container running. Remove
            # our helper before restarting so it cannot retain archive locks.
            with protect_restart():
                if helper:
                    try:
                        docker.call('rm', '--force', helper)
                        helper_removed = True
                    except BaseException:
                        error = BackupError('Backup helper cleanup failed; inspect it before restarting the application.')
                        stop_attempted = False
                if stop_attempted:
                    try:
                        state['phase'] = 'restarting'
                        if not stop_completed:
                            # The daemon may still be shutting down after its
                            # attached CLI was cancelled. Finish that stop.
                            try:
                                docker.call('stop', '-t', '30', identifier)
                            except BackupError:
                                pass  # The generation check below still guards recovery.
                        # State I/O must never prevent the restart attempt.
                        docker.call('start', identifier)
                        docker.healthy(identifier, previous_started_at=info['State']['StartedAt'])
                    except BackupError as exc:
                        error = BackupError(f'Application recovery could not be verified: {exc}')
                    except BaseException:
                        error = BackupError('Application restart failed; start the recorded container and check its health.')
        try:
            if error:
                raise error
            if not verified:
                raise BackupError('Backup did not complete.')
            state['phase'] = 'verifying'
            write_json(destination / 'status.json', state)
            schema = verify_backup(partial)
            path = destination / name
            checksum = file_hash(partial)
            # The random name and exclusive hard link never overwrite a file.
            os.link(partial, path)
            partial.unlink()
            state['backups'].append({'name': name, 'sha256': checksum, 'created_at': now(),
                                     'schema_version': schema, 'image': info['Image']})
            remove_pending(destination, pending)
            state['pending'] = None
            state.update(last_success=now(), phase='retention')
            write_json(destination / 'status.json', state)
            prune(destination, state, keep)
            state.update(phase='complete', finished_at=now(), error=None)
            write_json(destination / 'status.json', state)
            return state
        except BaseException as exc:
            state.update(phase='failed', finished_at=now(), error=str(exc) if isinstance(exc, BackupError)
                         else 'Backup interrupted or storage operation failed; inspect the host.')
            write_json(destination / 'status.json', state)
            raise BackupError(state['error']) from None
        finally:
            if helper_removed:
                with protect_restart():
                    # Preserve the recorded pending name on failure; a later
                    # reservation can retry removal after a host interruption.
                    remove_pending(destination, pending)


def status(destination):
    state = read_state(destination)
    last = state.get('last_success')
    state['overdue'] = not last or (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() > state.get('interval_hours', 24) * 3600 + 3600
    newest = destination / state['backups'][-1]['name'] if state['backups'] else None
    state['latest_available'] = bool(newest and newest.is_file() and not newest.is_symlink())
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['run', 'status'])
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--container')
    parser.add_argument('--keep', type=int, default=7)
    parser.add_argument('--interval-hours', type=int, default=24)
    parser.add_argument('--if-due', action='store_true')
    parser.add_argument('--timeout', type=int, default=3600, help='Backup helper timeout in seconds')
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.exit(1, 'Python 3.11 or later is required.\n')
    def interrupted(signum, frame):
        for sig in CANCEL_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        raise BackupError('Backup interrupted; previous backups are retained.')
    for sig in CANCEL_SIGNALS:
        signal.signal(sig, interrupted)
    try:
        if args.command == 'run':
            if not args.container:
                parser.error('--container is required for run')
            result = backup(args.container, args.destination, keep=args.keep, interval_hours=args.interval_hours,
                            if_due=args.if_due, timeout=args.timeout)
        else:
            result = status(args.destination)
        print(json.dumps(result, indent=2))
        if args.command == 'run' and result.get('error'):
            raise SystemExit(1)
        if args.command == 'status' and (result.get('overdue') or not result.get('latest_available') or result.get('phase') != 'complete'):
            raise SystemExit(1)
    except BackupError as exc:
        parser.exit(1, str(exc) + '\n')
    except (OSError, ValueError, KeyError, TypeError):
        parser.exit(1, 'Backup runner failed; check Docker, destination and status file locally.\n')


if __name__ == '__main__':
    main()
