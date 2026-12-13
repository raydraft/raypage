"""Raypage host command for one Docker Compose installation. Requires Python 3.11+ and the local Docker CLI."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import signal
import subprocess
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import scheduled_backup, update
from scripts.release_info import ReleaseError, fetch_release, version_tuple
from scripts.scheduled_backup import (BackupError, CANCEL_SIGNALS, Docker, protect_restart, probe_backup_access,
                                      snapshot_context, write_json)

STATE = Path('.raypage/deployment.json')
COMMAND = './raypage'
LOOPBACK = ('127.', '::1', 'localhost')


class Installation:
    def __init__(self, project, docker, settings, compose=None):
        self.project, self.docker, self.settings = project, docker, settings
        self.compose = compose or update.Compose(
            project, self.path(settings['env_file']), [self.path(name) for name in settings['compose_files']],
            docker, name=settings['project_name'])

    def path(self, value):
        path = Path(value)
        return path if path.is_absolute() else self.project / path

    @property
    def update_backups(self):
        return self.path(self.settings['update_backups'])

    @property
    def scheduled(self):
        value = self.settings.get('scheduled_backups')
        return {**value, 'destination': self.path(value['destination'])} if value else None

    def save(self):
        save_settings(self.project, self.settings)


def portable(project, path):
    path = Path(path).resolve()
    return path.relative_to(project).as_posix() if path.is_relative_to(project) else str(path)


def save_settings(project, settings):
    directory = project / STATE.parent
    if directory.is_symlink() or (project / STATE).is_symlink():
        raise BackupError('The installation record must not be a symlink.')
    directory.mkdir(mode=0o755, exist_ok=True)
    write_json(project / STATE, settings)
    # Paths only, no secrets. Stay readable for the installation's owner after a sudo run.
    os.chmod(project / STATE, 0o644)
    if os.geteuid() == 0:
        owner = project.stat()
        for path in (directory, project / STATE):
            os.chown(path, owner.st_uid, owner.st_gid)


def load_settings(project):
    path = project / STATE
    if path.is_symlink():
        raise BackupError('The installation record must not be a symlink.')
    try:
        value = json.loads(path.read_text())
        if (value['format'] != 1 or not all(isinstance(value[key], str) and value[key]
                                            for key in ('project_name', 'env_file', 'update_backups'))
                or not value['compose_files'] or not all(isinstance(name, str) for name in value['compose_files'])):
            raise ValueError()
        scheduled = value.get('scheduled_backups')
        if scheduled is not None and (not isinstance(scheduled['destination'], str) or type(scheduled['keep']) is not int):
            raise ValueError()
        return value
    except FileNotFoundError:
        raise BackupError(f'This installation is not registered yet. Run: {COMMAND} adopt') from None
    except (ValueError, KeyError, TypeError):
        raise BackupError(f'Invalid installation record {path}; inspect it or run: {COMMAND} adopt') from None


def adopt(project, docker, name=None):
    """Record how the running installation was started. Changes nothing in Docker."""
    docker.require_local()
    ids = docker.call('ps', '--all', '-q', '--filter', 'label=com.docker.compose.service=raypage',
                      '--filter', 'label=com.docker.compose.oneoff=False').split()
    found = {}
    for identifier in ids:
        labels = docker.inspect(identifier)['Config'].get('Labels') or {}
        directory = labels.get('com.docker.compose.project.working_dir')
        if directory and Path(directory).resolve() == project and name in (None, labels.get('com.docker.compose.project')):
            found[labels['com.docker.compose.project']] = labels
    if not found:
        raise BackupError(f'No Raypage Compose container started from {project} was found. Start the installation first, '
                          'or pass --project-dir with its directory.')
    if len(found) > 1:
        raise BackupError('Several Raypage installations use this directory: ' + ', '.join(sorted(found))
                          + '. Choose one with --project NAME.')
    project_name, labels = next(iter(found.items()))
    files = [item for item in labels.get('com.docker.compose.project.config_files', '').split(',') if item]
    env_files = [item for item in labels.get('com.docker.compose.project.environment_file', '').split(',') if item]
    if not files or len(env_files) > 1:
        raise BackupError('The Compose files or env file of the running installation could not be determined.')
    env_file = Path(env_files[0]) if env_files else project / '.env'
    for path in [*map(Path, files), env_file]:
        if not path.is_file():
            raise BackupError(f'The running installation refers to a missing file: {path}')
    try:
        previous = load_settings(project)
    except BackupError:
        previous = {}
    settings = {'format': 1, 'project_name': project_name,
                'compose_files': [portable(project, path) for path in files],
                'env_file': portable(project, env_file),
                'update_backups': previous.get('update_backups', '.work/update-backups')}
    if previous.get('scheduled_backups') and previous.get('project_name') == project_name:
        settings['scheduled_backups'] = previous['scheduled_backups']
    save_settings(project, settings)
    return settings


def installed_version(info):
    return (info['Config'].get('Labels') or {}).get('org.opencontainers.image.version') or 'unknown'


def is_healthy(info):
    return bool(info['State'].get('Running')) and info['State'].get('Health', {}).get('Status') == 'healthy'


def container_environment(info):
    return dict(item.split('=', 1) for item in info['Config'].get('Env', []) if '=' in item)


def release_status(info, fetch=fetch_release):
    """Returns (state, release). Network failures are unknown, never 'current'."""
    if container_environment(info).get('RAYPAGE_UPDATE_CHECKS', 'true').strip().lower() == 'false':
        return 'disabled', None
    try:
        release = fetch()
        if release is None:
            return 'unpublished', None
        if version_tuple(release['version']) > version_tuple(installed_version(info)):
            return 'available', release
        return 'current', release
    except ReleaseError:
        return 'unknown', None


def status(installation, fetch=fetch_release, out=print):
    info = installation.compose.container()
    state = info['State']
    health = 'healthy' if is_healthy(info) else ('running, not healthy' if state.get('Running') else 'stopped')
    out(f'Raypage {installed_version(info)}: {health}')
    out(f'Installation: {installation.project} (Compose project {installation.settings["project_name"]})')
    out('Compose files: ' + ', '.join(installation.settings['compose_files']))
    kind, release = release_status(info, fetch)
    out('Update: ' + {
        'disabled': 'checks are disabled for this installation (RAYPAGE_UPDATE_CHECKS=false)',
        'unpublished': 'the newest release is not ready for download yet',
        'unknown': 'could not be checked; the installation is unchanged',
        'current': 'this is the newest published version',
        'available': f'version {release["version"]} is available. Run: {COMMAND} update' if release else '',
    }[kind])
    scheduled = installation.scheduled
    if scheduled:
        try:
            result = scheduled_backup.status(scheduled['destination'])
            last = result.get('last_success') or 'never'
            problem = result.get('error') or ('overdue' if result['overdue'] else None)
            out(f'Scheduled backup: last success {last}, {len(result["backups"])} retained in {scheduled["destination"]}'
                + (f' (attention: {problem})' if problem else ''))
        except (BackupError, OSError):
            out(f'Scheduled backup: status in {scheduled["destination"]} cannot be read by this account')
    else:
        out(f'Scheduled backup: not set up. Run: {COMMAND} backup enable')
    try:
        records = scheduled_backup.update_records(installation.update_backups)
        if records:
            _, record, phase = records[0]
            out(f'Last update record: {phase} ({record})')
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        out('Update records could not be checked. Run ./raypage doctor.')
    return is_healthy(info)


def image_user(docker, info):
    """Numeric ids of the user the application runs as; the image may name it symbolically."""
    try:
        uid, gid = docker.call('run', '--rm', '--network', 'none', '--user', info['Config'].get('User') or '0',
                               '--entrypoint', 'python', info['Image'], '-c',
                               'import os; print(os.getuid(), os.getgid())').split()
        return int(uid), int(gid)
    except ValueError:
        raise BackupError('The image user could not be determined.') from None


def prepare_directory(docker, info, destination):
    """Create a private backup directory. Existing directories are never re-owned."""
    if destination.exists():
        return
    destination.mkdir(parents=True, mode=0o700)
    if os.geteuid() == 0:
        os.chown(destination, *image_user(docker, info))


def health_status(docker, container):
    try:
        value = json.loads(docker.call('exec', container, 'python', '-c', 'import urllib.request; print(urllib.request.urlopen('
                                       '"http://127.0.0.1:8000/api/health", timeout=5).read().decode())'))
        return value if isinstance(value, dict) else None
    except (BackupError, ValueError):
        return None


def confirm(question, assume_yes):
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        raise BackupError('Confirmation needs an interactive terminal; pass --yes to proceed without a prompt.')
    try:
        return input(question + ' [y/N] ').strip().lower() in ('y', 'yes', 'j', 'ja')
    except EOFError:
        return False


def run_update(installation, *, version=None, assume_yes=False, timeout=3600, start_timeout=900,
               fetch=fetch_release, install=update.install, out=print):
    compose, docker = installation.compose, installation.docker
    release = fetch(version)
    if release is None:
        raise ReleaseError('The release has no ready image metadata yet; nothing was changed. Try again later.')
    info = compose.container()
    current = installed_version(info)
    try:
        newer = version_tuple(release['version']) > version_tuple(current)
    except ReleaseError:
        raise BackupError('The existing container has no valid version label; use the manual deployment procedure.') from None
    if not newer and version is None:
        if maintenance_running(installation, info):
            raise BackupError('A backup or update is using this installation.')
        out(f'Raypage {current} is the newest published version; nothing to do.')
        refresh_host_files(installation, out)
        return {'phase': 'current', 'version': current}
    destination = installation.update_backups
    if newer:
        docker.require_local()
        config, _ = update.image_configuration(compose, release['image'])
        update.validate_running_configuration(info, config)
        update.backup_preflight(docker, info, destination.resolve())
        out(f'Raypage {current} -> {release["version"]}')
        out(f'Changes: {release["url"]}')
        out(f'A verified backup is written to {destination} first. Raypage is unavailable during backup and restart.')
        if not confirm('Install this version now?', assume_yes):
            out('Nothing was changed.')
            return {'phase': 'declined', 'version': current}
        prepare_directory(docker, info, destination)
    result = install(release, compose, destination, timeout=timeout, start_timeout=start_timeout)
    if result['phase'] == 'current':
        out(result['message'])
    else:
        out(f'Raypage {result["to_version"]} is running and verified.')
        out(f'Backup: {result["backup"]}')
        if result.get('cleanup_warning'):
            out('Attention: ' + result['cleanup_warning'])
    if result.get('operator_setup_required'):
        out(f'Shortcut for the operator assignment above: {COMMAND} operator grant YOUR_EMAIL')
    refresh_host_files(installation, out)
    return result


def refresh_host_files(installation, out):
    """After the application is verified: the commands and templates of the installed release."""
    from scripts import host_files
    try:
        host_files.sync(installation, out=out)
    except (OSError, BackupError):
        out(f'Attention: the host files could not be brought up to this release. Run: sudo {COMMAND} update')


def maintenance_running(installation, info):
    identity = scheduled_backup.installation_identity(info)[-1]
    if scheduled_backup.reserved(installation.docker, identity):
        return True
    scheduled_backup.check_recovery(installation.update_backups)
    return False


def offline_command(installation, command, *, interactive=False, run=subprocess.run):
    """Keep the original container and reserve maintenance independently of snapshot rules."""
    compose, docker = installation.compose, installation.docker
    docker.require_local()
    info = compose.container()
    identity = scheduled_backup.installation_identity(info)[-1]
    scheduled_backup.require_available(docker, identity)
    scheduled_backup.check_recovery(installation.update_backups)
    config = compose.config()
    update.validate_running_configuration(info, config)
    with scheduled_backup.offline_reservation(docker, info, identity):
        fresh = compose.container()
        if fresh['Id'] != info['Id'] or fresh['State']['StartedAt'] != info['State']['StartedAt']:
            raise BackupError('The running deployment changed during maintenance preparation.')
        if compose.config() != config:
            raise BackupError('Compose configuration changed during maintenance preparation.')
        was_running = bool(fresh['State'].get('Running'))
        stopped = False
        try:
            if was_running:
                docker.call('stop', '-t', '30', info['Id'])
                stopped = True
            arguments = ['docker', *compose.args, 'run', '--rm', '--no-deps', '--pull', 'never',
                         *([] if interactive else ['-T']), 'raypage', 'python', *command]
            return run(arguments, cwd=installation.project).returncode
        finally:
            if was_running:
                with protect_restart():
                    if not stopped:
                        try:
                            docker.call('stop', '-t', '30', info['Id'])
                        except BackupError:
                            pass
                    docker.call('start', info['Id'])
                    docker.healthy(info['Id'], timeout=300, previous_started_at=fresh['State']['StartedAt'])


def schedule_names(project_name):
    suffix = '' if project_name == 'raypage' else '-' + project_name
    return 'raypage-backup' + suffix, 'org.raypage.backup' + suffix.replace('-', '.', 1)


def backup_arguments(container, destination, keep):
    return [sys.executable, str(Path(scheduled_backup.__file__).resolve()), 'run', '--container', container,
            '--destination', str(destination), '--keep', str(keep), '--interval-hours', '24']


def search_path():
    docker = shutil.which('docker')
    return ':'.join(dict.fromkeys([*([str(Path(docker).parent)] if docker else []), '/usr/local/bin', '/usr/bin', '/bin']))


def systemd_units(arguments, hour, minute, path):
    def quote(value):
        value = value.replace('%', '%%').replace('$', '$$')
        return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"' if re.search(r'[\s"\'\\;]', value) else value
    service = ('[Unit]\nDescription=Raypage verified offline backup\nRequires=docker.service\nAfter=docker.service\n\n'
               '[Service]\nType=oneshot\nUser=root\nUMask=0077\n'
               f'Environment=PATH={path}\nExecStart={" ".join(map(quote, arguments))}\n'
               'TimeoutStartSec=infinity\nTimeoutStopSec=600\nKillMode=mixed\n')
    timer = (f'[Unit]\nDescription=Back up Raypage daily at {hour:02d}:{minute:02d}\n\n'
             f'[Timer]\nOnCalendar=*-*-* {hour:02d}:{minute:02d}:00\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n')
    return service, timer


def launchd_job(label, arguments, hour, minute, path, logs):
    return {'Label': label, 'ProgramArguments': arguments, 'EnvironmentVariables': {'PATH': path},
            'StartCalendarInterval': {'Hour': hour, 'Minute': minute}, 'ExitTimeOut': 600,
            'StandardOutPath': str(logs / 'backup-scheduler.log'),
            'StandardErrorPath': str(logs / 'backup-scheduler-error.log')}


def host(*arguments):
    try:
        subprocess.run(arguments, check=True, capture_output=True, timeout=60)
    except (subprocess.SubprocessError, OSError):
        raise BackupError(f'{arguments[0]} {arguments[1]} failed; inspect the host scheduler locally.') from None


def enable_backups(installation, *, destination=None, keep=None, time='03:00', out=print,
                   system=sys.platform, units=Path('/etc/systemd/system'), agents=None, host=host):
    match = re.fullmatch(r'([01]\d|2[0-3]):([0-5]\d)', time)
    previous = installation.settings.get('scheduled_backups') or {}
    keep = keep or previous.get('keep', 7)
    if not match or keep < 1:
        raise BackupError('Use a time such as 03:00 and keep at least one backup.')
    hour, minute = int(match[1]), int(match[2])
    destination = (Path(destination).resolve() if destination
                   else installation.path(previous.get('destination', '.work/scheduled-backups')))
    systemd = system.startswith('linux') and shutil.which('systemctl') and Path('/run/systemd/system').is_dir()
    if systemd and os.geteuid() != 0:
        raise BackupError(f'Installing the systemd timer needs root. Run: sudo {COMMAND} backup enable')
    info = installation.compose.container()
    context = snapshot_context(info, destination.resolve(), installation.docker)
    scheduled_backup.check_catalogue(scheduled_backup.read_state(destination), context[-1])
    scheduled_backup.require_available(installation.docker, context[-1])
    scheduled_backup.check_recovery(installation.update_backups)
    prepare_directory(installation.docker, info, destination)
    probe_backup_access(installation.docker, info, destination)
    installation.settings['scheduled_backups'] = {'destination': portable(installation.project, destination), 'keep': keep}
    installation.save()
    arguments = backup_arguments(info['Name'].lstrip('/'), destination, keep)
    unit, label = schedule_names(installation.settings['project_name'])
    if systemd:
        service, timer = systemd_units(arguments, hour, minute, search_path())
        (units / f'{unit}.service').write_text(service)
        (units / f'{unit}.timer').write_text(timer)
        host('systemctl', 'daemon-reload')
        host('systemctl', 'enable', '--now', f'{unit}.timer')
        out(f'Daily backup at {time} (host time) is active: {unit}.timer')
        out(f'Logs: journalctl -u {unit}.service')
    elif system == 'darwin':
        agents = agents or Path.home() / 'Library/LaunchAgents'
        logs = installation.project / '.work'
        logs.mkdir(exist_ok=True)
        agents.mkdir(parents=True, exist_ok=True)
        path = agents / f'{label}.plist'
        try:
            host('launchctl', 'bootout', f'gui/{os.getuid()}/{label}')
        except BackupError:
            pass  # Not loaded yet.
        path.write_bytes(plistlib.dumps(launchd_job(label, arguments, hour, minute, search_path(), logs)))
        host('launchctl', 'bootstrap', f'gui/{os.getuid()}', str(path))
        out(f'Daily backup at {time} is active while you are logged in and Docker Desktop is running: {label}')
    else:
        out('No supported scheduler was found. Add this line to the crontab of an account that may use Docker:')
        out(f'{minute} {hour} * * * ' + ' '.join(f"'{item}'" if ' ' in item else item for item in arguments))
    out(f'Backups are written to {destination}; the newest {keep} are kept. Run one now with: {COMMAND} backup run')


def disable_backups(installation, *, out=print, system=sys.platform, agents=None, host=host):
    unit, label = schedule_names(installation.settings['project_name'])
    if system == 'darwin':
        host('launchctl', 'bootout', f'gui/{os.getuid()}/{label}')
        ((agents or Path.home() / 'Library/LaunchAgents') / f'{label}.plist').unlink(missing_ok=True)
    elif system.startswith('linux') and shutil.which('systemctl'):
        if os.geteuid() != 0:
            raise BackupError(f'Changing the systemd timer needs root. Run: sudo {COMMAND} backup disable')
        host('systemctl', 'disable', '--now', f'{unit}.timer')
    else:
        raise BackupError('No scheduler managed by this command was found; remove your own schedule manually.')
    out('Future scheduled backups are disabled. Existing backups are kept.')


def configured_backups(installation):
    scheduled = installation.scheduled
    if not scheduled:
        raise BackupError(f'Scheduled backups are not set up. Run: {COMMAND} backup enable')
    return scheduled


def doctor(installation, *, out=print):
    """Read-only checks apart from a short write probe in existing backup directories."""
    compose, docker = installation.compose, installation.docker
    failed = False

    def report(level, message):
        nonlocal failed
        failed = failed or level == 'FAIL'
        out(f'[{level:>4}] {message}')

    def check(message, action):
        try:
            note = action()
            report('ok', message + (f': {note}' if note else ''))
            return True
        except (BackupError, ReleaseError) as exc:
            report('FAIL', f'{message}: {exc}')
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            report('FAIL', f'{message}: could not be checked')
        return False

    if not check('Docker is local and Compose is available',
                 lambda: (docker.require_local(), docker.call('compose', 'version', '--short'))[1]):
        return False
    info = {}

    def running():
        info.update(compose.container())
        if not is_healthy(info):
            raise BackupError('the container is not running and healthy; see: ' + COMMAND + ' logs')
        return 'version ' + installed_version(info)
    healthy = check('Raypage is running and healthy', running)
    check('No unfinished update', lambda: scheduled_backup.check_recovery(installation.update_backups))
    if not info:
        return False

    def image_setting():
        update.image_configuration(compose, 'raypage-doctor-probe:latest')
    check('Compose configuration supports released images', image_setting)
    check('Maintenance slot is free', lambda: scheduled_backup.require_available(
        docker, scheduled_backup.installation_identity(info)[-1]))
    if not healthy:
        return False
    check('Running container matches the Compose configuration',
          lambda: update.validate_running_configuration(info, compose.config()))

    from scripts import raypage_tunnel
    if any(installation.path(f) == installation.project / raypage_tunnel.SITE
           for f in installation.settings['compose_files']):
        def tunnel():
            config = compose.config()
            connector = config['services'].get('cloudflared', {})
            endpoint = connector.get('networks', {}).get('tunnel_proxy') or {}
            proxy = endpoint.get('ipv4_address')
            if not proxy:
                raise BackupError('Missing private connector address. Check the Cloudflare tunnel configuration.')
            if container_environment(info).get('TRUSTED_PROXIES') != proxy + '/32':
                raise BackupError('TRUSTED_PROXIES must match the private connector address.')
            if not raypage_tunnel.ready(installation):
                raise BackupError('Connector is not ready. Check tunnel status and outbound connectivity.')
        check('Cloudflare tunnel configuration and readiness', tunnel)

    from scripts import host_files
    try:
        outdated = host_files.sync(installation, apply=False)
    except (OSError, BackupError):
        outdated = None
    if outdated:
        report('warn', f'Host files are older than the installed release ({", ".join(outdated)}). Run: {COMMAND} update')
    elif outdated is not None:
        report('ok', 'Host files match the installed release')

    environment = container_environment(info)
    origin = environment.get('APP_ORIGIN', '')
    bindings = [binding.get('HostIp', '') for values in (info['HostConfig'].get('PortBindings') or {}).values()
                for binding in values or []]
    exposed = any(not address.startswith(LOOPBACK) for address in bindings)
    if any(c in origin for c in ('@', '?', '#', '\n', '\r')):
        report('FAIL', 'Check APP_ORIGIN. It must contain only a scheme, hostname and optional port.')
    elif '0.0.0.0' in origin:
        report('FAIL', 'APP_ORIGIN must be the address typed into the browser, not 0.0.0.0')
    elif exposed and not origin:
        report('warn', 'Raypage listens beyond this host but APP_ORIGIN is not set; browsers on other devices are refused')
    else:
        report('ok', 'Browser address: ' + (origin or 'http://localhost on this host only'))

    health = health_status(docker, info['Id'])
    if health is None:
        report('warn', 'AI service configuration could not be checked')
    elif health.get('configured'):
        report('ok', f'AI service is configured ({health.get("provider")}); test it with: {COMMAND} doctor --provider')
    else:
        report('warn', f'The AI service is not configured; chat and suggestions will not work. Add a token with: {COMMAND} token')

    operator = update.operator_setup_required(compose, info['Id'])
    if operator:
        report('warn', f'No active operator is configured. Run: {COMMAND} operator grant YOUR_EMAIL')
    elif operator is None:
        report('warn', 'Operator setup could not be checked')
    else:
        report('ok', 'Operator setup needs no action')

    directories = [('Update backups', installation.update_backups)]
    if installation.scheduled:
        directories.append(('Scheduled backups', installation.scheduled['destination']))
    for label, directory in directories:
        def snapshot():
            context = snapshot_context(info, directory.resolve(), docker)
            if directory == (installation.scheduled or {}).get('destination'):
                scheduled_backup.check_catalogue(scheduled_backup.read_state(directory), context[-1])
            return context[2]
        if not check(f'{label} database network', snapshot):
            continue
        if not directory.exists():
            parent = next((p for p in directory.parents if p.exists()), None)
            if not parent or not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
                report('FAIL', f'{label}: check parent directory permissions for {directory}')
                continue
            report('ok', f'{label}: {directory} will be created when first needed')
            continue
        if check(f'{label}: {directory} is usable by the image user and this account',
                 lambda: probe_backup_access(docker, info, directory)):
            free = shutil.disk_usage(directory).free
            try:
                newest = max((path.stat().st_size for path in directory.glob('*.zip')), default=0)
            except OSError:
                newest = 0
            level = 'warn' if free < max(2 * newest, 1 << 30) else 'ok'
            report(level, f'{label}: {free / (1 << 30):.1f} GiB free'
                   + (f', newest backup {newest / (1 << 30):.2f} GiB' if newest else ''))
    if installation.scheduled:
        def schedule():
            result = scheduled_backup.status(installation.scheduled['destination'])
            if result.get('error') or result['overdue'] or not result['latest_available']:
                raise BackupError('the last backup failed, is missing or overdue. Check ./raypage backup status')
            return 'last success ' + result['last_success']
        check('Scheduled backup is current', schedule)
    else:
        report('warn', f'No scheduled backup is set up. Run: {COMMAND} backup enable')
    return not failed


def cancellable(message):
    def interrupted(signum, frame):
        for sig in CANCEL_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        raise BackupError(message)
    for sig in CANCEL_SIGNALS:
        signal.signal(sig, interrupted)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='raypage', description='Manage this Raypage installation.',
                                     epilog='Use ./raypage repair --help to restore damaged host commands independently.')
    parser.add_argument('--project-dir', type=Path, default=Path(__file__).resolve().parents[1],
                        help='Installation directory (default: where this command is installed)')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    item = commands.add_parser('setup', help='Configure and start a new installation in this directory')
    item.add_argument('--access', choices=['local', 'lan', 'proxy'], help='Who may reach Raypage (default: ask)')
    item.add_argument('--port', type=int, help='Port on this host (default 8000)')
    item.add_argument('--origin', help='Browser address for lan or proxy access, such as http://192.168.1.100:8000')
    item.add_argument('--build', action='store_true', help='Build from this source instead of using the published image')
    item = commands.add_parser('adopt', help='Register the running installation so later commands need no options')
    item.add_argument('--project', help='Compose project name, when several installations share this directory')
    commands.add_parser('status', help='Show version, health, update and backup state')
    item = commands.add_parser('doctor', help='Check the installation for common problems')
    item.add_argument('--provider', action='store_true',
                      help='Also test the configured AI services with fictional text; may incur inference charges')
    item = commands.add_parser('update', help='Install the newest release after a verified backup')
    item.add_argument('--version', help='Install this version instead of the newest one')
    item.add_argument('--yes', action='store_true', help='Do not ask for confirmation')
    item.add_argument('--timeout', type=int, default=3600, help='Seconds allowed for the backup')
    item.add_argument('--start-timeout', type=int, default=900, help='Seconds allowed for startup and migrations')
    item = commands.add_parser('backup', help='Scheduled verified backups')
    item.add_argument('action', choices=['enable', 'disable', 'run', 'status'])
    item.add_argument('--destination', type=Path, help='Backup directory (enable; default .work/scheduled-backups)')
    item.add_argument('--keep', type=int, help='Number of scheduled backups to keep (enable; default 7)')
    item.add_argument('--time', default='03:00', help='Daily start time in host time (enable)')
    item = commands.add_parser('operator', help='Grant or revoke operator access; briefly stops Raypage')
    item.add_argument('action', choices=['grant', 'revoke'])
    item.add_argument('email')
    item = commands.add_parser('accounts', help='List or change accounts; briefly stops Raypage')
    item.add_argument('action', choices=['list', 'disable', 'enable', 'reset-mfa'])
    item.add_argument('email', nargs='?')
    item = commands.add_parser('reset-password', help='Set a new password for an account; briefly stops Raypage')
    item.add_argument('email')
    commands.add_parser('token', help='Set or replace the AI service token; briefly restarts Raypage')
    item = commands.add_parser('tunnel', help='Manage the optional Cloudflare connector')
    item.add_argument('action', choices=['setup', 'status', 'enable', 'disable', 'remove'])
    item.add_argument('provider', nargs='?', choices=['cloudflare'])
    item = commands.add_parser('inbox', help='Add, list or remove incoming folders and their network logins')
    item.add_argument('action', choices=['add', 'list', 'password', 'remove'])
    item.add_argument('name', nargs='?', help='Folder name, such as accounting (add asks when omitted)')
    item.add_argument('--owner', help='Email of the Raypage account that may assign the folder (add; asked when omitted)')
    item.add_argument('--label', help='Name shown in Raypage (add; default: the folder name)')
    item.add_argument('--user', help='Network login for the share (add; default: scan-NAME)')
    item.add_argument('--root', type=Path, help='Parent folder for all incoming folders (first add; default ./inboxes)')
    item.add_argument('--share', choices=['smb', 'none'],
                      help='Network share with its own login for the folder (add; default smb)')
    item.add_argument('--yes', action='store_true', help='Do not ask for confirmation (remove)')
    item = commands.add_parser('logs', help='Show application logs')
    item.add_argument('--follow', '-f', action='store_true')
    item.add_argument('--tail', type=int, default=100)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # Keep our lines in order with Docker's output.
    if sys.version_info < (3, 11):
        parser.exit(1, 'Python 3.11 or later is required.\n')
    project = args.project_dir.resolve()
    docker = Docker()
    try:
        if not shutil.which('docker'):
            raise BackupError('Docker is not installed on this host. Install Docker with the Compose plugin first.')
        try:
            docker.call('info', '--format', '{{.ServerVersion}}')
        except BackupError:
            raise BackupError('Docker is not running, or this account may not use it. Start Docker'
                              + (' (or run this command with sudo)' if sys.platform.startswith('linux') and os.geteuid() != 0 else '')
                              + ' and try again.') from None
        if args.command == 'adopt':
            settings = adopt(project, docker, args.project)
            print(f'Registered Compose project {settings["project_name"]} in {project}.')
            print('Compose files: ' + ', '.join(settings['compose_files']))
            print(f'Env file: {settings["env_file"]}')
            print(f'Next: {COMMAND} doctor')
            return 0
        if args.command == 'setup':
            from scripts.raypage_setup import setup
            address = setup(project, docker, access=args.access, port=args.port, origin=args.origin, build=args.build)
            installation = Installation(project, docker, load_settings(project))
            if sys.stdin.isatty() and confirm('Set up a daily verified backup now?', False):
                try:
                    enable_backups(installation)
                except BackupError as exc:
                    print(exc)
            print(f'Raypage is running. Open {address} and create the first account now:')
            print('the first account becomes the operator, so do this before giving anyone else access.')
            backup = 'backup status' if installation.scheduled else 'backup enable'
            print(f'Later: {COMMAND} status, {COMMAND} update, {COMMAND} token, {COMMAND} {backup}')
            return 0
        installation = Installation(project, docker, load_settings(project))
        compose = installation.compose
        if args.command == 'tunnel':
            from scripts import raypage_tunnel
            raypage_tunnel.run(installation, args.action, args.provider)
            return 0
        if args.command == 'status':
            return 0 if status(installation) else 1
        if args.command == 'doctor':
            healthy = doctor(installation)
            if healthy and args.provider:
                healthy = subprocess.run(['docker', 'exec', compose.container()['Id'], 'python',
                                          'scripts/check_provider.py']).returncode == 0
            return 0 if healthy else 1
        if args.command == 'update':
            if args.timeout < 1 or args.start_timeout < 1:
                parser.error('Timeouts must be positive.')
            cancellable('Update interrupted.')
            run_update(installation, version=args.version, assume_yes=args.yes,
                       timeout=args.timeout, start_timeout=args.start_timeout)
            return 0
        if args.command == 'backup':
            if args.action == 'enable':
                enable_backups(installation, destination=args.destination, keep=args.keep, time=args.time)
                return 0
            if args.action == 'disable':
                disable_backups(installation)
                return 0
            scheduled = configured_backups(installation)
            if args.action == 'run':
                cancellable('Backup interrupted; previous backups are retained.')
                result = scheduled_backup.backup(compose.container()['Name'].lstrip('/'), scheduled['destination'],
                                                 keep=scheduled['keep'])
                print(f'Verified backup: {scheduled["destination"] / result["backups"][-1]["name"]}')
                return 0
            result = scheduled_backup.status(scheduled['destination'])
            print(json.dumps(result, indent=2))
            return 1 if result['overdue'] or not result['latest_available'] or result.get('phase') != 'complete' else 0
        if args.command == 'token':
            from scripts.raypage_setup import set_token
            return 0 if set_token(installation) else 1
        if args.command == 'inbox':
            from scripts import raypage_inbox
            if args.action == 'list':
                raypage_inbox.listing(installation)
                return 0
            if args.action == 'add':
                raypage_inbox.add(installation, args.name, owner=args.owner, label=args.label, user=args.user,
                                  root=args.root, share=args.share)
                return 0
            if not args.name:
                parser.error('A folder name is required.')
            if args.action == 'password':
                raypage_inbox.set_password(installation, args.name)
            elif confirm(f'Stop importing from {args.name} and remove its network share? Files are kept.', args.yes):
                raypage_inbox.remove(installation, args.name)
            else:
                print('Nothing was changed.')
            return 0
        if args.command == 'logs':
            return subprocess.run(['docker', *compose.args, 'logs', '--tail', str(args.tail),
                                   *(['--follow'] if args.follow else []), 'raypage'], cwd=project).returncode
        if args.command == 'operator':
            return offline_command(installation, ['scripts/manage_accounts.py', args.action + '-operator', '--email', args.email])
        if args.command == 'accounts':
            if args.action != 'list' and not args.email:
                parser.error('An email address is required for account changes.')
            script = ['scripts/manage_accounts.py', args.action, *(['--email', args.email] if args.email else [])]
            return offline_command(installation, script, interactive=args.action == 'reset-mfa')
        return offline_command(installation, ['scripts/reset_password.py', '--email', args.email], interactive=True)
    except KeyboardInterrupt:
        parser.exit(130, '\nInterrupted.' + (f' Run {COMMAND} setup again to continue.' if args.command == 'setup' else '') + '\n')
    except BrokenPipeError:
        # The reader of our output, such as `head`, has finished.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except EOFError:
        parser.exit(1, '\nInput ended before all questions were answered.\n')
    except (BackupError, ReleaseError) as exc:
        parser.exit(1, str(exc) + '\n')
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        parser.exit(1, f'The command failed; check Docker and the installation with: {COMMAND} doctor\n')


if __name__ == '__main__':
    sys.exit(main())
