import json
from pathlib import Path
import plistlib
import shutil
import sys
import types

import pytest

from scripts import raypage, scheduled_backup, update
from scripts.release_info import ReleaseError
from test_update import Compose, Docker as UpdateDocker, RELEASE


@pytest.fixture(autouse=True)
def database_backend(monkeypatch):
    # The host command has no Python database dependency.
    monkeypatch.delenv('RAYPAGE_IMAGE', raising=False)
    yield


class Docker(UpdateDocker):
    """Emulates the short helper containers used for the backup directory probe."""
    def __init__(self, writable=True, **kwargs):
        super().__init__(**kwargs)
        self.writable, self.reserved = writable, False

    def call(self, *args, **kwargs):
        if args[0] == 'ps':
            self.calls.append(args)
            return 'helper' if self.reserved else ''
        if args[0] == 'run':
            self.calls.append(args)
            if '--mount' not in args:
                return '10001 10001'
            assert args[args.index('--network') + 1] == 'none' and 'sha256:old-image' in args
            directory = Path(args[args.index('--mount') + 1].split('src=')[1].split(',dst=')[0]) / args[-1]
            if 'rmtree' in args[-2]:
                shutil.rmtree(directory)
            elif not self.writable:
                raise scheduled_backup.BackupError('Fictional permission failure')
            else:
                directory.mkdir()
                (directory / 'probe').write_text('ok')
            return ''
        return super().call(*args, **kwargs)


class StoppableCompose(Compose):
    def call(self, *args, **kwargs):
        self.calls.append(args)


def installation(tmp_path, docker=None, compose=Compose, **settings):
    docker = docker or Docker()
    values = {'format': 1, 'project_name': 'fixture', 'compose_files': ['compose.yaml'], 'env_file': '.env',
              'update_backups': 'backups', **settings}
    return raypage.Installation(tmp_path, docker, values, compose=compose(tmp_path, docker))


def labelled(docker, project, directory, files, env_file=None):
    docker.info['Config']['Labels'].update({
        'com.docker.compose.project': project, 'com.docker.compose.project.working_dir': str(directory),
        'com.docker.compose.project.config_files': ','.join(map(str, files))})
    if env_file:
        docker.info['Config']['Labels']['com.docker.compose.project.environment_file'] = str(env_file)


def test_adopt_records_the_running_installation_without_changing_docker(tmp_path):
    override = tmp_path.parent / (tmp_path.name + '-override.yaml')
    for path in (tmp_path / 'compose.yaml', override, tmp_path / '.env'):
        path.write_text('')
    docker = Docker()
    docker.call = lambda *args, **kwargs: 'one' if args[0] == 'ps' else pytest.fail('adopt must only read')
    labelled(docker, 'archive', tmp_path, [tmp_path / 'compose.yaml', override], tmp_path / '.env')
    settings = raypage.adopt(tmp_path.resolve(), docker)
    assert settings == raypage.load_settings(tmp_path)
    assert (tmp_path / '.raypage/deployment.json').stat().st_mode & 0o777 == 0o644
    assert settings['project_name'] == 'archive' and settings['env_file'] == '.env'
    assert settings['compose_files'] == ['compose.yaml', str(override.resolve())]
    assert settings['update_backups'] == '.work/update-backups'
    # Re-adopting keeps choices made later.
    settings['scheduled_backups'] = {'destination': '/var/backups/raypage', 'keep': 3}
    raypage.save_settings(tmp_path, settings)
    assert raypage.adopt(tmp_path.resolve(), docker)['scheduled_backups']['keep'] == 3
    args = raypage.Installation(tmp_path, docker, settings).compose.args
    assert args[args.index('--project-name') + 1] == 'archive' and str(override.resolve()) in args


def test_adopt_refuses_other_directories_and_ambiguous_projects(tmp_path):
    (tmp_path / 'compose.yaml').write_text('')
    (tmp_path / '.env').write_text('')
    docker = Docker()
    docker.call = lambda *args, **kwargs: 'one'
    labelled(docker, 'archive', tmp_path / 'elsewhere', [tmp_path / 'compose.yaml'])
    with pytest.raises(scheduled_backup.BackupError, match='No Raypage Compose container'):
        raypage.adopt(tmp_path.resolve(), docker)
    labelled(docker, 'archive', tmp_path, [tmp_path / 'compose.yaml'])
    other = json.loads(json.dumps(docker.info))
    other['Config']['Labels']['com.docker.compose.project'] = 'preview'
    docker.call = lambda *args, **kwargs: 'one two'
    docker.inspect = lambda identifier: docker.info if identifier == 'one' else other
    with pytest.raises(scheduled_backup.BackupError, match='archive, preview'):
        raypage.adopt(tmp_path.resolve(), docker)
    assert raypage.adopt(tmp_path.resolve(), docker, 'preview')['project_name'] == 'preview'
    with pytest.raises(scheduled_backup.BackupError, match='not registered'):
        raypage.load_settings(tmp_path / 'elsewhere')


def test_update_installs_the_newest_release_into_the_registered_backup_directory(tmp_path, monkeypatch):
    target = installation(tmp_path)
    lines = []
    monkeypatch.setattr(sys, 'stdin', types.SimpleNamespace(isatty=lambda: False))
    with pytest.raises(scheduled_backup.BackupError, match='--yes'):
        raypage.run_update(target, fetch=lambda version: {**RELEASE, 'url': 'https://example.test/release'}, out=lines.append)
    assert not target.compose.calls and not (tmp_path / 'backups').exists()
    result = raypage.run_update(target, assume_yes=True, out=lines.append,
                                fetch=lambda version: {**RELEASE, 'url': 'https://example.test/release'})
    assert result['phase'] == 'complete' and Path(result['backup']).parent == tmp_path / 'backups'
    assert scheduled_backup.verify_backup(Path(result['backup'])) == 4
    assert not list((tmp_path / 'backups').glob('.raypage-probe-*'))
    assert any('0.1.1 -> 0.2.0' in line for line in lines) and any('running and verified' in line for line in lines)


def test_update_changes_nothing_when_current_declined_or_unpublished(tmp_path, monkeypatch):
    target = installation(tmp_path)
    install = lambda *args, **kwargs: pytest.fail('nothing may be installed')
    lines = []
    current = {**RELEASE, 'version': '0.1.1', 'url': 'https://example.test/release'}
    assert raypage.run_update(target, fetch=lambda version: current, install=install, out=lines.append)['phase'] == 'current'
    monkeypatch.setattr(sys, 'stdin', types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr('builtins.input', lambda prompt: 'n')
    newer = {**RELEASE, 'url': 'https://example.test/release'}
    assert raypage.run_update(target, fetch=lambda version: newer, install=install, out=lines.append)['phase'] == 'declined'
    with pytest.raises(ReleaseError, match='no ready image metadata'):
        raypage.run_update(target, fetch=lambda version: None, install=install, out=lines.append)
    assert not target.compose.calls and not (tmp_path / 'backups').exists()


def test_update_stops_before_the_outage_when_the_backup_directory_is_unusable(tmp_path):
    target = installation(tmp_path, Docker(writable=False))
    with pytest.raises(scheduled_backup.BackupError, match='cannot write'):
        raypage.run_update(target, assume_yes=True, out=lambda line: None,
                           fetch=lambda version: {**RELEASE, 'url': 'https://example.test/release'},
                           install=lambda *args, **kwargs: pytest.fail('nothing may be installed'))
    assert ('stop', '-t', '30', target.docker.info['Id']) not in target.docker.calls


def test_backup_probe_reports_files_this_account_cannot_read(tmp_path, monkeypatch):
    docker = Docker()
    monkeypatch.setattr(Path, 'read_text', lambda self, *args, **kwargs: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(scheduled_backup.BackupError, match='cannot read backups'):
        raypage.probe_backup_access(docker, docker.info, tmp_path)
    assert not list(tmp_path.iterdir())  # The helper removed its own probe directory.


def test_offline_command_restores_the_previous_state(tmp_path):
    target = installation(tmp_path, compose=StoppableCompose)
    seen = []
    def run(arguments, cwd):
        seen.append(arguments)
        assert target.compose.calls == [('stop', '-t', '30', 'raypage')]
        return types.SimpleNamespace(returncode=3)
    assert raypage.offline_command(target, ['scripts/manage_accounts.py', 'list'], run=run) == 3
    assert seen[0][:2] == ['docker', 'compose']
    assert seen[0][-8:] == ['--no-deps', '--pull', 'never', '-T', 'raypage', 'python', 'scripts/manage_accounts.py', 'list']
    assert target.compose.calls[-1][:2] == ('up', '-d') and '--no-build' in target.compose.calls[-1]
    assert target.docker.calls[-1] == ('healthy', target.docker.info['Id'])

    failing = installation(tmp_path, Docker(), compose=StoppableCompose)
    with pytest.raises(OSError):
        raypage.offline_command(failing, ['x'], interactive=True, run=lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert failing.compose.calls[-1][0] == 'up'

    stopped = installation(tmp_path, Docker(), compose=StoppableCompose)
    stopped.docker.info['State']['Running'] = False
    raypage.offline_command(stopped, ['x'], run=lambda *a, **k: types.SimpleNamespace(returncode=0))
    assert [call[0] for call in stopped.compose.calls] == ['stop']

    busy = installation(tmp_path, Docker(), compose=StoppableCompose)
    busy.docker.reserved = True
    with pytest.raises(scheduled_backup.BackupError, match='backup or update'):
        raypage.offline_command(busy, ['x'], run=lambda *a, **k: pytest.fail('must not run'))
    assert not busy.compose.calls


def test_status_never_reports_a_failed_release_check_as_current(tmp_path):
    target = installation(tmp_path)
    lines = []
    def offline(version=None):
        raise ReleaseError('offline')
    assert raypage.status(target, fetch=offline, out=lines.append)
    assert 'Update: could not be checked' in '\n'.join(lines) and 'newest published' not in '\n'.join(lines)
    lines.clear()
    raypage.status(target, fetch=lambda version=None: RELEASE, out=lines.append)
    assert any('version 0.2.0 is available' in line for line in lines)
    target.docker.info['Config']['Env'].append('RAYPAGE_UPDATE_CHECKS=false')
    target.docker.info['State']['Health']['Status'] = 'unhealthy'
    lines.clear()
    assert not raypage.status(target, fetch=lambda version=None: pytest.fail('checks are disabled'), out=lines.append)
    assert 'not healthy' in lines[0]


def test_backup_schedule_uses_real_paths_for_each_platform(tmp_path):
    arguments = raypage.backup_arguments('fixture-raypage-1', Path('/srv/my archive/backups 100%'), 5)
    service, timer = raypage.systemd_units(arguments, 4, 30, '/usr/bin:/bin')
    assert 'ExecStart=' + sys.executable in service and '"/srv/my archive/backups 100%%"' in service
    assert '--container fixture-raypage-1' in service and '--keep 5' in service
    assert 'OnCalendar=*-*-* 04:30:00' in timer
    assert raypage.schedule_names('raypage') == ('raypage-backup', 'org.raypage.backup')
    assert raypage.schedule_names('team-a') == ('raypage-backup-team-a', 'org.raypage.backup.team-a')

    target = installation(tmp_path)
    calls, lines = [], []
    def host(*args):
        calls.append(args)
        if args[1] == 'bootout':
            raise scheduled_backup.BackupError('not loaded')
    with pytest.raises(scheduled_backup.BackupError, match='03:00'):
        raypage.enable_backups(target, time='25:00', system='darwin', agents=tmp_path / 'agents', host=host)
    raypage.enable_backups(target, keep=3, time='02:15', out=lines.append, system='darwin',
                           agents=tmp_path / 'agents', host=host)
    job = plistlib.loads((tmp_path / 'agents/org.raypage.backup.fixture.plist').read_bytes())
    destination = tmp_path / '.work/scheduled-backups'
    assert job['ProgramArguments'] == raypage.backup_arguments('fixture-raypage-1', destination, 3)
    assert job['StartCalendarInterval'] == {'Hour': 2, 'Minute': 15}
    assert [call[1] for call in calls] == ['bootout', 'bootstrap']
    assert raypage.load_settings(tmp_path)['scheduled_backups'] == {'destination': '.work/scheduled-backups', 'keep': 3}
    assert destination.is_dir() and not list(destination.iterdir())

    lines.clear()
    raypage.enable_backups(target, out=lines.append, system='freebsd15', host=lambda *args: pytest.fail('no scheduler'))
    assert any(line.startswith('0 3 * * * ') and 'scheduled_backup.py' in line for line in lines)
    assert raypage.load_settings(tmp_path)['scheduled_backups']['keep'] == 3


def test_doctor_explains_configuration_problems(tmp_path):
    target = installation(tmp_path)
    labelled(target.docker, 'fixture', tmp_path, [tmp_path / 'compose.yaml'])
    target.docker.info['Mounts'][0]['Name'] = 'fixture_archive'
    lines = []
    original = target.docker.call
    target.docker.call = lambda *args, **kwargs: '5.5.1' if args[:2] == ('compose', 'version') else original(*args, **kwargs)
    assert raypage.doctor(target, out=lines.append), lines
    assert any('No scheduled backup' in line for line in lines)

    target.docker.info['HostConfig']['PortBindings'] = {'8000/tcp': [{'HostIp': '0.0.0.0', 'HostPort': '8002'}]}
    target.compose.base['services']['raypage']['ports'] = [{'target': 8000, 'published': '8002', 'host_ip': '0.0.0.0', 'protocol': 'tcp'}]
    target.operator_missing = target.docker.operator_missing = True
    lines.clear()
    assert raypage.doctor(target, out=lines.append), lines
    text = '\n'.join(lines)
    assert 'APP_ORIGIN is not set' in text and './raypage operator grant' in text

    target.docker.info['Config']['Env'].append('APP_ORIGIN=http://0.0.0.0:8002')
    target.compose.base['services']['raypage']['environment']['APP_ORIGIN'] = 'http://0.0.0.0:8002'
    target.docker.info['Mounts'][0]['Name'] = 'another_archive'
    lines.clear()
    assert not raypage.doctor(target, out=lines.append)
    text = '\n'.join(lines)
    assert 'not 0.0.0.0' in text and 'Compose mounts differ' in text


def test_running_configuration_accepts_docker_desktop_host_paths(monkeypatch):
    docker = Docker()
    docker.info['Mounts'].append({'Destination': '/inbox', 'Type': 'bind', 'Source': '/host_mnt/Users/example/inbox', 'RW': False})
    config = {'name': 'fixture', 'services': {'raypage': {'volumes': [
        {'type': 'volume', 'source': 'archive', 'target': '/app/data'},
        {'type': 'bind', 'source': '/Users/example/inbox', 'target': '/inbox', 'read_only': True}],
        'networks': {'default': None}}}, 'volumes': {'archive': {'name': 'fixture_archive'}},
        'networks': {'default': {'name': 'fixture_default'}}}
    monkeypatch.setattr(sys, 'platform', 'darwin')
    update.validate_running_configuration(docker.info, config)
    monkeypatch.setattr(sys, 'platform', 'linux')
    with pytest.raises(scheduled_backup.BackupError, match='mounts differ'):
        update.validate_running_configuration(docker.info, config)
