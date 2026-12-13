"""Install an explicit stable release, always taking a verified pre-update backup."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import shlex
import sys
import tempfile
import uuid

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.release_info import SOURCE, ReleaseError, fetch_release, version_tuple
from scripts.scheduled_backup import (BackupError, CANCEL_SIGNALS, Docker, create_snapshot_helper,
                                      file_hash, now, protect_restart, remove_pending, reservation_name,
                                      snapshot_context, verify_backup, write_json, check_recovery, require_available,
                                      probe_backup_access)


def write_environment(path, text, *, probe=False):
    if path.is_symlink():
        raise BackupError('The env file must not be a symlink.')
    original = path.stat()
    fd, temporary = tempfile.mkstemp(prefix='.raypage-env-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            current = os.fstat(handle.fileno())
            if (current.st_uid, current.st_gid) != (original.st_uid, original.st_gid):
                os.fchown(handle.fileno(), original.st_uid, original.st_gid)
            os.fchmod(handle.fileno(), original.st_mode & 0o777)
            handle.write(text if isinstance(text, bytes) else text.encode())
            handle.flush()
            os.fsync(handle.fileno())
        if probe:
            return  # Check directory access and ownership preservation without replacing the env file.
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        Path(temporary).unlink(missing_ok=True)


def environment_with_image(original, image):
    # Compose's final assignment wins. Appending preserves quoted multiline
    # secrets byte-for-byte; never search/replace apparent keys inside them.
    suffix = '# Raypage updater: selected image\nRAYPAGE_IMAGE=' + image + '\n'
    if isinstance(original, bytes):
        return original + (b'' if original.endswith(b'\n') else b'\n') + suffix.encode()
    return original + ('' if original.endswith('\n') else '\n') + suffix


class Compose:
    def __init__(self, project, env_file, files, docker, name=None):
        self.project, self.env_file, self.docker = project, env_file, docker
        self.args = ['compose', '--project-directory', str(project), '--env-file', str(env_file)]
        if name:
            # A registered installation keeps its project name even when the directory is renamed.
            self.args += ['--project-name', name]
        for path in files:
            self.args += ['-f', str(path)]

    def call(self, *args, image=None, timeout=60):
        env = dict(os.environ)
        if image is not None:
            env['RAYPAGE_IMAGE'] = image
        return self.docker.call(*self.args, *args, env=env, cwd=self.project, timeout=timeout)

    def config(self, image=None):
        def unescape(value):
            # Compose emits dollar escapes so its output can be loaded again.
            # Runtime container values have already had that escaping removed.
            if isinstance(value, str):
                return value.replace('$$', '$')
            if isinstance(value, list):
                return [unescape(item) for item in value]
            if isinstance(value, dict):
                return {key: unescape(item) for key, item in value.items()}
            return value
        return unescape(json.loads(self.call('config', '--format', 'json', image=image)))

    def container(self):
        ids = self.call('ps', '--all', '-q', 'raypage').splitlines()
        if len(ids) != 1:
            raise BackupError('Expected exactly one existing Raypage Compose container.')
        return self.docker.inspect(ids[0])


def same_configuration(before, after):
    before, after = json.loads(json.dumps(before)), json.loads(json.dumps(after))
    for value in (before, after):
        value['services']['raypage'].pop('image', None)
    if before != after:
        raise BackupError('Compose configuration changed beyond the image; apply configuration changes separately.')


def validate_running_configuration(info, config):
    service = config['services']['raypage']
    if info['Config']['Labels'].get('com.docker.compose.project') != config['name']:
        raise BackupError('Compose project does not match the running container.')
    if service.get('image') and info['Config'].get('Image') and service['image'] != info['Config']['Image']:
        raise BackupError('Compose image differs from the running app. Check RAYPAGE_IMAGE.')
    if service.get('command') or service.get('entrypoint'):
        raise BackupError('Custom application commands require manual maintenance.')
    environment = dict(item.split('=', 1) for item in info['Config']['Env'] if '=' in item)
    for key, value in service.get('environment', {}).items():
        expected = str(value if value is not None else '')
        if key not in environment and (key == 'RAYPAGE_UPDATE_CHECKS' or
                                       (key in ('APP_LOCAL_ORIGIN', 'APP_LOCAL_NETWORK') and not expected)):
            continue  # Optional settings absent from older releases.
        if environment.get(key) != expected:
            name = key if key.isidentifier() and key.isupper() else 'a setting'
            reason = 'missing in container' if key not in environment else 'different value'
            raise BackupError(f'Compose environment differs from the running app ({name}, {reason}). '
                              'Apply the intended configuration first, then run ./raypage doctor.')
    expected_mounts = {}
    for mount in service.get('volumes', []):
        source = mount['source']
        if mount['type'] == 'volume':
            source = config['volumes'][source]['name']
        expected_mounts[mount['target']] = (mount['type'], source, not mount.get('read_only', False))
    for secret in service.get('secrets', []):
        source = config.get('secrets', {}).get(secret['source'], {}).get('file')
        target = secret.get('target', secret['source'])
        if not target.startswith('/'):
            target = '/run/secrets/' + target
        if not source:
            raise BackupError('External secrets require manual maintenance.')
        expected_mounts[target] = ('bind', source, False)
    # Docker Desktop for macOS reports shared host directories below /host_mnt.
    desktop = '/host_mnt' if sys.platform == 'darwin' else None
    actual_mounts = {m['Destination']: (m['Type'], m.get('Name') or (
                         m['Source'].removeprefix(desktop) if desktop and m['Source'].startswith(desktop + '/') else m['Source']),
                         m['RW']) for m in info['Mounts'] if m['Type'] != 'tmpfs'}
    if expected_mounts != actual_mounts:
        raise BackupError('Compose mounts differ from the running app; refusing to change archive or secret locations.')
    ports = {(str(p['target']), p.get('protocol', 'tcp'), p.get('host_ip', ''), str(p['published']))
             for p in service.get('ports', [])}
    actual_ports = {(port.split('/')[0], port.split('/')[1], binding['HostIp'], binding['HostPort'])
                    for port, bindings in (info['HostConfig'].get('PortBindings') or {}).items() for binding in bindings or []}
    if ports != actual_ports:
        raise BackupError('Compose ports differ from the running app.')
    networks = {config['networks'][name]['name'] for name in service.get('networks', {})}
    if networks != set(info['NetworkSettings']['Networks']):
        raise BackupError('Compose networks differ from the running app.')


def operator_setup_required(compose, container):
    """Only a boolean leaves the container; never pick an account or grant rights."""
    code = ('import json; from backend.config import load_settings; from backend.db import connect; '
            'c=connect(load_settings().database_url); '
            'users=c.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None; '
            'table=c.execute("SELECT to_regclass(\'account_controls\')").fetchone()[0]; '
            'configured=table is not None and c.execute("SELECT 1 FROM account_controls WHERE is_operator AND disabled_at IS NULL LIMIT 1").fetchone() is not None; '
            'print(json.dumps({"operator_setup_required":users and not configured})); c.close()')
    try:
        value = json.loads(compose.docker.call('exec', container, 'python', '-c', code))['operator_setup_required']
        if type(value) is not bool:
            raise ValueError()
        return value
    except (BackupError, ValueError, KeyError, TypeError):
        return None


def operator_setup_notice(compose, container):
    value = operator_setup_required(compose, container)
    if value is None:
        print('Operator setup could not be checked. See docs/OPERATIONS.md#account-administration.', flush=True)
    if value:
        prefix = ['docker', *compose.args]
        print('No active operator is configured. Account administration and update notices remain hidden until an operator is assigned. Once the app is healthy and any update or recovery has finished, replace YOUR_EMAIL and run:', flush=True)
        for command in (['stop', 'raypage'], ['run', '--rm', '--no-deps', '-T', '--pull', 'never', 'raypage', 'python', 'scripts/manage_accounts.py', 'grant-operator', '--email', 'YOUR_EMAIL'], ['up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'raypage']):
            print(shlex.join(prefix + command), flush=True)
        print('Restart the app even if assignment fails, then sign in again. Follow docs/OPERATIONS.md#account-administration.', flush=True)
    return value


def image_configuration(compose, image):
    if os.environ.get('RAYPAGE_IMAGE'):
        raise BackupError('Unset the shell RAYPAGE_IMAGE override; the updater persists the image in the selected env file.')
    if compose.env_file.is_symlink() or not compose.env_file.is_file():
        raise BackupError('Select an existing, regular private Compose env file.')
    if not os.access(compose.env_file.parent, os.W_OK | os.X_OK):
        raise BackupError('The env file directory must allow atomic replacement. Check permissions.')
    original_config = compose.config()
    target_config = compose.config(image=image)
    if target_config['services']['raypage'].get('image') != image:
        raise BackupError('Compose must use image: ${RAYPAGE_IMAGE:-}; follow the update setup instructions.')
    same_configuration(original_config, target_config)
    return original_config, target_config


def backup_preflight(docker, info, destination):
    if not info['State'].get('Running') or info['State'].get('Health', {}).get('Status') != 'healthy':
        raise BackupError('The existing application must be healthy before updating.')
    context = snapshot_context(info, destination, docker)
    require_available(docker, context[-1])
    check_recovery(destination)
    return context


def install(release, compose, destination, *, timeout=3600, start_timeout=900):
    docker = compose.docker
    docker.require_local()
    original_config, target_config = image_configuration(compose, release['image'])
    original_env = compose.env_file.read_bytes()
    updated_env = environment_with_image(original_env, release['image'])
    info = compose.container()
    current = info['Config'].get('Labels', {}).get('org.opencontainers.image.version', '')
    try:
        installed_version = version_tuple(current)
    except ReleaseError:
        raise BackupError('The existing container has no valid version label; use the manual deployment procedure.') from None
    healthy = info['State'].get('Running') and info['State'].get('Health', {}).get('Status') == 'healthy'
    if version_tuple(release['version']) == installed_version:
        if not healthy:
            raise BackupError('The selected version is present but is not running and healthy. Inspect the previous update recovery record before retrying.')
        setup = operator_setup_notice(compose, info['Id'])
        return {'phase': 'current', 'version': current, 'operator_setup_required': setup,
                'message': 'This version is already installed; no update was performed.'}
    if version_tuple(release['version']) < version_tuple(current):
        raise BackupError('Downgrades require a matching backup restore; in-place downgrades are refused.')
    if version_tuple(current) < version_tuple(release['minimum_version']):
        raise BackupError('This installation requires an intermediate/manual upgrade; see the release notes.')
    destination = destination.resolve()
    validate_running_configuration(info, original_config)
    context = backup_preflight(docker, info, destination)
    identity = context[-1]
    operator_setup = operator_setup_notice(compose, info['Id'])
    try:
        write_environment(compose.env_file, original_env, probe=True)
    except OSError:
        raise BackupError('Cannot atomically replace the env file while preserving its ownership and permissions; fix host directory/file permissions before updating.') from None
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    probe_backup_access(docker, info, destination)
    docker.call('pull', release['image'], timeout=600)
    target = docker.inspect(release['image'])
    labels = target['Config'].get('Labels') or {}
    if (labels.get('org.opencontainers.image.version') != release['version']
            or labels.get('org.opencontainers.image.revision') != release['revision']
            or labels.get('org.opencontainers.image.source') != SOURCE):
        raise BackupError('Downloaded image does not match the selected release metadata.')
    if (target['Config'].get('User') != info['Config'].get('User')
            or not target['Config'].get('Healthcheck')):
        raise BackupError('The new image needs a manual deployment review (user or health check changed).')
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:12]
    pending = '.raypage-pending-' + uuid.uuid4().hex[:12]
    backup_path = destination / f'before-update-{current}-to-{release["version"]}-{run}.zip'
    journal_path = backup_path.with_suffix('.json')
    old_image_tag = 'raypage-before-update:' + run.lower()
    journal = {'format': 1, 'phase': 'preparing', 'started_at': now(), 'from_version': current,
               'operator_setup_required': operator_setup,
               'to_version': release['version'], 'old_image': info['Image'], 'old_image_tag': old_image_tag,
               'target_image': release['image'], 'backup': str(backup_path), 'backup_verified': False,
               'container': info['Name'], 'container_id': info['Id'], 'helper': reservation_name(identity),
               'env_file': str(compose.env_file), 'pending': pending, 'recovery_url': SOURCE + '/blob/main/docs/UPDATES.md'}
    helper = None
    stopped = False
    cutover = False
    env_written = False
    success = False
    failure = None
    try:
        # Held until verification of the new application, including recreation.
        helper = create_snapshot_helper(docker, info, destination, pending, context)
        check_recovery(destination)
        write_json(journal_path, journal)
        fresh = compose.container()
        if (fresh['Id'] != info['Id'] or not fresh['State'].get('Running')
                or fresh['State'].get('StartedAt') != info['State']['StartedAt']
                or fresh['State'].get('Health', {}).get('Status') != 'healthy'):
            raise BackupError('The running deployment changed during update preparation.')
        same_configuration(original_config, compose.config())
        if compose.env_file.read_bytes() != original_env:
            raise BackupError('The env file changed during update preparation.')
        docker.call('tag', info['Image'], old_image_tag)
        journal['phase'] = 'backing_up'
        write_json(journal_path, journal)
        stopped = True
        docker.call('stop', '-t', '30', info['Id'])
        docker.call('start', '--attach', helper, timeout=timeout)
        if docker.inspect(helper)['State']['ExitCode'] != 0:
            raise BackupError('Pre-update backup failed; the update was not started.')
        partial = destination / pending / 'snapshot.zip'
        schema = verify_backup(partial)
        checksum = file_hash(partial)
        os.link(partial, backup_path)
        journal.update(phase='backup_verified', backup_verified=True, backup_sha256=checksum, old_schema=schema)
        write_json(journal_path, journal)
        print(f'Verified pre-update backup: {backup_path}', flush=True)
        print(f'Update/recovery record: {journal_path}', flush=True)
        if schema > release['schema_version']:
            raise BackupError('The installed database schema is newer than the target release; downgrade refused.')
        if compose.env_file.read_bytes() != original_env:
            raise BackupError('The env file changed during backup; the update was not started.')
        same_configuration(target_config, compose.config(image=release['image']))
        # Cancellation is deferred across the mutation boundary. Never reopen
        # the old app after a potentially applied database migration.
        with protect_restart():
            env_written = True
            write_environment(compose.env_file, updated_env)
            persisted = compose.config()
            if persisted['services']['raypage'].get('image') != release['image']:
                raise BackupError('The selected env file did not persist the new image.')
            same_configuration(target_config, persisted)
            journal['phase'] = 'installing'
            write_json(journal_path, journal)
            cutover = True
            compose.call('up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--force-recreate', 'raypage',
                         image=release['image'], timeout=180)
            installed = compose.container()
            if installed['Image'] != target['Id']:
                raise BackupError('Compose did not start the selected image.')
            docker.healthy(installed['Id'], timeout=start_timeout)
            check = ('import json,urllib.request; from backend.config import load_settings; from backend.db import connect; '
                     'c=connect(load_settings().database_url); '
                     'h=json.load(urllib.request.urlopen("http://127.0.0.1:8000/api/health",timeout=5)); '
                     'print(json.dumps({"version":h["version"],"schema":c.execute("SELECT version FROM raypage_schema WHERE singleton=1").fetchone()[0]})); c.close()')
            actual = json.loads(docker.call('exec', installed['Id'], 'python', '-c', check))
            if actual != {'version': release['version'], 'schema': release['schema_version']}:
                raise BackupError('The running version or database schema does not match the release.')
            success = True
            journal.update(phase='complete', finished_at=now(), new_container_id=installed['Id'])
            write_json(journal_path, journal)
    except BaseException as exc:
        failure = exc
    finally:
        with protect_restart():
            if failure and cutover and not success:
                try:
                    compose.call('stop', '-t', '30', 'raypage', image=release['image'])
                except BaseException:
                    pass
                journal['phase'] = 'recovery_required'
            helper_removed = helper is None
            if helper:
                try:
                    docker.call('rm', '--force', helper)
                    helper_removed = True
                except BaseException:
                    message = 'Update helper cleanup failed; inspect the recovery record before continuing.'
                    if failure:
                        journal['cleanup_warning'] = message
                    else:
                        failure = BackupError(message)
            if failure and stopped and not success:
                if cutover:
                    # Preserve the backup; a failed health check is not proof
                    # that the database still has the old schema.
                    journal['phase'] = 'recovery_required'
                elif helper_removed:
                    try:
                        if env_written and compose.env_file.read_bytes() == updated_env:
                            write_environment(compose.env_file, original_env)
                        # Re-complete an interrupted stop, then require a new generation.
                        try:
                            docker.call('stop', '-t', '30', info['Id'])
                        except BackupError:
                            pass
                        docker.call('start', info['Id'])
                        docker.healthy(info['Id'], previous_started_at=info['State']['StartedAt'])
                        journal['phase'] = 'aborted_old_version_running'
                    except BaseException:
                        journal['phase'] = 'recovery_required'
                        failure = BackupError('Could not verify recovery of the previous version; inspect the update record.')
                else:
                    journal['phase'] = 'recovery_required'
            if helper_removed:
                try:
                    remove_pending(destination, pending)
                    journal['pending'] = None
                except BaseException:
                    message = 'Temporary backup cleanup failed.' + (' The verified backup is retained.' if journal['backup_verified'] else ' No verified backup was completed.')
                    if failure:
                        journal['cleanup_warning'] = ' '.join(filter(None, [journal.get('cleanup_warning'), message]))
                    else:
                        failure = BackupError(message)
            if failure and success:
                message = str(failure) if isinstance(failure, BackupError) else 'Version verified, but a post-update host operation failed. Do not restore solely for this warning.'
                journal.update(phase='complete', error=None,
                               cleanup_warning=' '.join(filter(None, [journal.get('cleanup_warning'), message])))
                failure = None
            elif failure:
                journal.update(error=str(failure) if isinstance(failure, (BackupError, ReleaseError))
                               else 'Update interrupted or host operation failed.', finished_at=now())
                if journal['phase'] not in ('recovery_required', 'aborted_old_version_running'):
                    journal['phase'] = 'failed'
            elif success:
                journal['error'] = None
            try:
                write_json(journal_path, journal)
            except OSError:
                message = ('Version installed and verified, but final status could not be saved. Keep the printed backup path; do not roll back solely for this warning.'
                           if success else 'Final recovery status could not be saved; the on-disk record may be stale.')
                journal['cleanup_warning'] = ' '.join(filter(None, [journal.get('cleanup_warning'), message]))
    if failure:
        raise BackupError(f'{journal["error"]} Recovery phase: {journal["phase"]}. {journal.get("cleanup_warning", "")} Recovery record: {journal_path}; backup: {backup_path if journal["backup_verified"] else "not completed"}') from None
    return journal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--project-dir', type=Path, default=Path.cwd())
    parser.add_argument('--env-file', type=Path, default=Path('.env'))
    parser.add_argument('--compose-file', action='append', type=Path, default=[])
    parser.add_argument('--backup-dir', type=Path, default=Path('.work/update-backups'))
    parser.add_argument('--timeout', type=int, default=3600)
    parser.add_argument('--start-timeout', type=int, default=900, help='Seconds allowed for new-version startup and migrations')
    args = parser.parse_args()
    if sys.version_info < (3, 11) or args.timeout < 1 or args.start_timeout < 1:
        parser.error('Python 3.11+ and a positive timeout are required.')
    def interrupted(signum, frame):
        for sig in CANCEL_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        raise BackupError('Update interrupted.')
    for sig in CANCEL_SIGNALS:
        signal.signal(sig, interrupted)
    try:
        project = args.project_dir.resolve()
        resolve = lambda path: path if path.is_absolute() else project / path
        release = fetch_release(args.version)
        if release is None:
            raise ReleaseError('This release has no ready image metadata yet; nothing was changed.')
        compose = Compose(project, resolve(args.env_file), [resolve(p) for p in args.compose_file], Docker())
        print(json.dumps(install(release, compose, resolve(args.backup_dir), timeout=args.timeout, start_timeout=args.start_timeout), indent=2))
    except (BackupError, ReleaseError) as exc:
        parser.exit(1, str(exc) + '\n')
    except (OSError, ValueError, KeyError, TypeError):
        parser.exit(1, 'Update failed; inspect the private update record and host configuration.\n')


if __name__ == '__main__':
    main()
