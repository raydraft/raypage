import json
import os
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
        if args[0] == 'create' and '--mount' not in args:
            self.calls.append(args)
            return 'slot'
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
                           fetch=lambda version: {**RELEASE, 'url': 'https://example.test/release'})
    assert not any(call[0] == 'pull' for call in target.docker.calls)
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
        assert target.docker.calls[-1] == ('stop', '-t', '30', target.docker.info['Id'])
        return types.SimpleNamespace(returncode=3)
    assert raypage.offline_command(target, ['scripts/manage_accounts.py', 'list'], run=run) == 3
    assert seen[0][:2] == ['docker', 'compose']
    assert seen[0][-8:] == ['--no-deps', '--pull', 'never', '-T', 'raypage', 'python', 'scripts/manage_accounts.py', 'list']
    assert target.docker.calls[-3:] == [('start', target.docker.info['Id']), ('healthy', target.docker.info['Id']),
                                       ('rm', '--force', 'slot')]

    failing = installation(tmp_path, Docker(), compose=StoppableCompose)
    with pytest.raises(OSError):
        raypage.offline_command(failing, ['x'], interactive=True, run=lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert failing.docker.calls[-3][0] == 'start'

    stopped = installation(tmp_path, Docker(), compose=StoppableCompose)
    stopped.docker.info['State']['Running'] = False
    raypage.offline_command(stopped, ['x'], run=lambda *a, **k: types.SimpleNamespace(returncode=0))
    assert not any(call[0] in ('stop', 'start') for call in stopped.docker.calls)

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


class SetupDocker:
    """A Compose project that exists once `up` has been run."""
    def __init__(self, project, token_readable=True):
        self.project, self.token_readable, self.started, self.calls = project, token_readable, False, []

    def require_local(self):
        pass

    def values(self):
        result = {}
        for line in (self.project / '.env').read_text().splitlines():
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                result[key] = value
        return result

    def call(self, *args, **kwargs):
        self.calls.append(args)
        if args[0] == 'compose' and 'config' in args:
            values = self.values()
            return json.dumps({'name': 'fresh', 'services': {
                'raypage': {'image': values.get('RAYPAGE_IMAGE', ''), 'environment': {'APP_ORIGIN': values.get('APP_ORIGIN', '')},
                            'ports': [{'published': values.get('PORT', '8000'),
                                       'host_ip': values.get('RAYPAGE_BIND_ADDRESS', '127.0.0.1')}]},
                'postgres': {'environment': {'POSTGRES_PASSWORD': values.get('POSTGRES_PASSWORD', '')}}},
                'volumes': {'postgres': {'name': 'fresh_postgres'}}})
        if args[0] == 'volume':
            return 'fresh_postgres' if getattr(self, 'old_volume', False) else ''
        if args[0] == 'compose' and 'ps' in args or args[0] == 'ps':
            return 'one' if self.started else ''
        if args[0] == 'exec' and not self.token_readable:
            raise scheduled_backup.BackupError('unreadable')
        if args[0] == 'restart':
            self.token_readable = True
        return '5.5.1'

    def inspect(self, identifier):
        return {'Id': 'one', 'Image': 'sha256:image', 'Config': {'User': 'raypage', 'Labels': {
            'com.docker.compose.project': 'fresh', 'com.docker.compose.project.working_dir': str(self.project),
            'com.docker.compose.project.config_files': str(self.project / 'compose.yaml'),
            'com.docker.compose.project.environment_file': str(self.project / '.env')}}}

    def healthy(self, container, **kwargs):
        pass


def fresh_directory(tmp_path, monkeypatch):
    from scripts import raypage_setup
    (tmp_path / 'compose.yaml').write_text('')
    (tmp_path / '.env.example').write_text('# Example\nPOSTGRES_PASSWORD=\nAI_PROVIDER=hetzner\n')
    monkeypatch.setattr(raypage_setup, 'port_free', lambda port: port != 8000)
    monkeypatch.setattr(raypage_setup, 'detect_address', lambda: '192.168.1.50')
    monkeypatch.setattr(sys, 'stdin', types.SimpleNamespace(isatty=lambda: False))
    docker = SetupDocker(tmp_path.resolve())
    def run(arguments, cwd):
        docker.started = True
        docker.up = arguments
        return types.SimpleNamespace(returncode=0)
    return raypage_setup, docker, run


def test_setup_asks_once_and_starts_the_published_image(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    replies = iter(['lan', '8000', '8002', ''])
    address = module.setup(tmp_path.resolve(), docker, ask=lambda prompt: next(replies), secret=lambda prompt: ' fictional-token ',
                           fetch=lambda: {'version': '0.2.0', 'image': RELEASE['image']}, run=run, out=lambda line: None)
    assert address == 'http://192.168.1.50:8002'
    values = docker.values()
    assert len(values.pop('POSTGRES_PASSWORD')) == 64
    assert values == {'AI_PROVIDER': 'hetzner', 'RAYPAGE_BIND_ADDRESS': '0.0.0.0', 'PORT': '8002',
                      'APP_ORIGIN': 'http://192.168.1.50:8002', 'RAYPAGE_IMAGE': RELEASE['image']}
    assert (tmp_path / '.token').read_text().splitlines()[-1] == 'fictional-token'
    assert all((tmp_path / name).stat().st_mode & 0o777 == 0o600 for name in ('.env', '.token'))
    assert docker.up[-4:] == ['up', '-d', '--no-build', '--wait']
    assert raypage.load_settings(tmp_path)['project_name'] == 'fresh'
    with pytest.raises(scheduled_backup.BackupError, match='already installed'):
        module.setup(tmp_path.resolve(), docker, run=run, out=lambda line: None)


def test_setup_keeps_existing_configuration_and_only_adds_missing_values(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    (tmp_path / '.token').write_text('existing\n')
    (tmp_path / '.env').write_text('POSTGRES_PASSWORD=chosen\nPORT=8005\nAPP_ORIGIN=https://archive.example.org\nSECRET="a\nb"')
    address = module.setup(tmp_path.resolve(), docker, build=True, run=run, out=lambda line: None,
                           fetch=lambda: pytest.fail('a source build needs no release'))
    assert address == 'https://archive.example.org' and docker.up[-3:] == ['-d', '--build', '--wait']
    assert (tmp_path / '.env').read_text() == 'POSTGRES_PASSWORD=chosen\nPORT=8005\nAPP_ORIGIN=https://archive.example.org\nSECRET="a\nb"'
    assert (tmp_path / '.token').read_text() == 'existing\n'


def test_setup_stops_before_starting_when_answers_are_missing_or_unusable(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    never = lambda *args, **kwargs: pytest.fail('nothing may be started')
    with pytest.raises(scheduled_backup.BackupError, match='--port'):  # Port 8000 is taken in this fixture.
        module.setup(tmp_path.resolve(), docker, run=never, out=lambda line: None)
    with pytest.raises(scheduled_backup.BackupError, match='--origin'):
        module.setup(tmp_path.resolve(), docker, access='proxy', port=8002, origin='http://archive.example.org',
                     run=never, out=lambda line: None)
    with pytest.raises(scheduled_backup.BackupError, match='could not be downloaded'):
        module.setup(tmp_path.resolve(), docker, access='local', port=8002, fetch=lambda: None, run=never, out=lambda line: None)
    assert 'RAYPAGE_IMAGE' not in docker.values() and not docker.started
    with pytest.raises(scheduled_backup.BackupError, match='No valid token'):
        module.setup(tmp_path.resolve(), docker, access='local', port=8003, secret=lambda prompt: 'two words',
                     ask=lambda prompt: '', run=never, out=lambda line: None)
    assert module.valid_origin('http://192.168.1.50:8002') and not module.valid_origin('http://0.0.0.0:8002')
    assert not module.valid_origin('https://archive.example.org/path')


def test_setup_makes_a_new_token_readable_for_the_container(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    docker.token_readable = False
    monkeypatch.setattr(os, 'geteuid', lambda: 1000)
    lines = []
    module.setup(tmp_path.resolve(), docker, access='local', port=8002, secret=lambda prompt: 'fictional-token',
                 fetch=lambda: {'version': '0.2.0', 'image': RELEASE['image']}, run=run, out=lines.append)
    assert (tmp_path / '.token').stat().st_mode & 0o777 == 0o644 and any('readable by other local accounts' in line for line in lines)
    assert ('restart', 'one') in [call[:2] for call in docker.calls]


def test_setup_token_is_optional_and_only_requested_when_the_provider_needs_one(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    release = lambda: {'version': '0.2.0', 'image': RELEASE['image']}
    lines = []
    # Without a terminal nothing is asked; an empty file lets Compose start.
    module.setup(tmp_path.resolve(), docker, access='local', port=8002, fetch=release, run=run, out=lines.append)
    assert (tmp_path / '.token').read_text().count('\n') == 1 and any('./raypage token' in line for line in lines)

    for name, provider, expected in (('skipped', 'hetzner', True), ('local', 'ollama', False)):
        directory = tmp_path / name
        directory.mkdir()
        module, docker, run = fresh_directory(directory, monkeypatch)
        (directory / '.env').write_text(f'AI_PROVIDER={provider}\nPOSTGRES_PASSWORD=chosen\n')
        original = docker.call
        docker.call = lambda *args, _call=original, _provider=provider, **kwargs: (
            json.dumps({**json.loads(_call(*args, **kwargs)), 'services': {**json.loads(_call(*args, **kwargs))['services'],
                        'raypage': {**json.loads(_call(*args, **kwargs))['services']['raypage'],
                                    'environment': {'AI_PROVIDER': _provider, 'APP_ORIGIN': ''}}}})
            if args[0] == 'compose' and 'config' in args else _call(*args, **kwargs))
        asked, lines = [], []
        module.setup(directory.resolve(), docker, access='local', port=8002, fetch=release, run=run, out=lines.append,
                     ask=lambda prompt: '', secret=lambda prompt: asked.append(prompt) or '')
        assert bool(asked) is expected and any('No API token is set yet' in line for line in lines) is expected
        assert (directory / '.token').stat().st_mode & 0o777 == 0o600


def test_token_command_replaces_the_token_and_recreates_the_app(tmp_path, monkeypatch):
    from scripts import raypage_setup
    target = installation(tmp_path, compose=StoppableCompose)
    token = tmp_path / '.token'
    token.write_text('old\n')
    token.chmod(0o640)
    target.compose.base['secrets'] = {'inference_token': {'file': str(token)}}
    original = target.docker.call
    target.docker.call = lambda *args, **kwargs: (json.dumps({'configured': True}) if args[0] == 'exec' and 'api/health' in args[-1]
                                                  else original(*args, **kwargs))
    monkeypatch.setattr(sys, 'stdin', types.SimpleNamespace(isatty=lambda: False))
    with pytest.raises(scheduled_backup.BackupError, match='interactive terminal'):
        raypage_setup.set_token(target)
    with pytest.raises(scheduled_backup.BackupError, match='nothing was changed'):
        raypage_setup.set_token(target, secret=lambda prompt: '  ')
    assert token.read_text() == 'old\n' and not target.compose.calls
    assert raypage_setup.set_token(target, secret=lambda prompt: 'fictional-new-token', out=lambda line: None)
    assert token.read_text().splitlines()[-1] == 'fictional-new-token' and token.stat().st_mode & 0o777 == 0o640
    assert '--force-recreate' in target.compose.calls[-1] and ('healthy', target.docker.info['Id']) in target.docker.calls
    target.docker.reserved = True
    with pytest.raises(scheduled_backup.BackupError, match='backup or update'):
        raypage_setup.set_token(target, secret=lambda prompt: pytest.fail('must not ask'))


def test_setup_continues_after_an_interrupted_or_failed_start(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    release = lambda: {'version': '0.2.0', 'image': RELEASE['image']}
    def failing(arguments, cwd):
        docker.started = True  # Containers were created, but the start did not complete.
        return types.SimpleNamespace(returncode=1)
    with pytest.raises(scheduled_backup.BackupError, match='continues where it stopped'):
        module.setup(tmp_path.resolve(), docker, access='lan', port=8002, fetch=release, run=failing, out=lambda line: None)
    before = (tmp_path / '.env').read_text()
    lines = []
    # The own container now holds the port; nothing is asked or generated again.
    monkeypatch.setattr(module, 'port_free', lambda port: False)
    address = module.setup(tmp_path.resolve(), docker, run=run, out=lines.append,
                           ask=lambda prompt: pytest.fail('answers are kept'), secret=lambda prompt: '',
                           fetch=lambda: pytest.fail('the image is already chosen'))
    assert address == 'http://192.168.1.50:8002' and (tmp_path / '.env').read_text() == before
    assert any('Continuing the setup' in line for line in lines) and raypage.load_settings(tmp_path)


def test_setup_refuses_a_new_database_password_for_an_existing_database(tmp_path, monkeypatch):
    module, docker, run = fresh_directory(tmp_path, monkeypatch)
    docker.old_volume = True
    with pytest.raises(scheduled_backup.BackupError, match='earlier installation'):
        module.setup(tmp_path.resolve(), docker, access='local', port=8002, run=lambda *a, **k: pytest.fail('must not start'),
                     fetch=lambda: {'version': '0.2.0', 'image': RELEASE['image']}, out=lambda line: None)
    assert 'POSTGRES_PASSWORD' not in docker.values() or not docker.values()['POSTGRES_PASSWORD']


class InboxCompose(StoppableCompose):
    """Applies the incoming-folder overlay once the command has added it."""
    def config(self, image=None):
        result = super().config(image)
        if any(str(item).endswith('compose.inboxes.yaml') for item in self.args):
            root = self.env_file.read_text().split("INBOX_ROOT_HOST_PATH='")[-1].split("'")[0]
            service = result['services']['raypage']
            service['environment']['INBOX_CONFIG_FILE'] = '/inboxes/.inboxes.json'
            service['volumes'].append({'type': 'bind', 'source': root, 'target': '/inboxes', 'read_only': True})
        return result


def inbox_installation(tmp_path):
    (tmp_path / 'compose.inboxes.yaml').write_text('services: {}\n')
    return installation(tmp_path, compose=InboxCompose)


def test_inbox_add_mounts_the_parent_once_and_keeps_folders_configured_by_hand(tmp_path):
    from scripts import raypage_inbox
    target = inbox_installation(tmp_path)
    earlier = {'scanner': {'label': 'Scanner', 'path': '/inbox', 'owner_email': 'owner@example.org'}}
    (tmp_path / '.inboxes.json').write_text(json.dumps(earlier))
    service = target.compose.base['services']['raypage']
    service['environment']['INBOX_CONFIG_FILE'] = '/app/inboxes.json'
    service['volumes'].append({'type': 'bind', 'source': str(tmp_path / '.inboxes.json'), 'target': '/app/inboxes.json'})
    lines = []
    for name in ('Accounting', 'a/b'):
        with pytest.raises(scheduled_backup.BackupError, match='folder name'):
            raypage_inbox.add(target, name, owner='owner@example.org', share='none')
    for options, missing in (({'owner': 'not an address'}, '--owner'), ({}, '--owner'), ({'owner': 'o@example.org', 'share': 'ftp'}, '--share')):
        with pytest.raises(scheduled_backup.BackupError, match=missing):
            raypage_inbox.add(target, 'accounting', **{'share': 'none', **options})
    assert not target.compose.calls and not (tmp_path / 'inboxes').exists()

    raypage_inbox.add(target, 'accounting', owner=' Owner@Example.org ', label='Buchhaltung', share='none', out=lines.append)
    raypage_inbox.add(target, 'personnel', owner='owner@example.org', share='none', out=lines.append)
    registry = json.loads((tmp_path / 'inboxes/.inboxes.json').read_text())
    assert registry == {**earlier,
                        'accounting': {'label': 'Buchhaltung', 'path': '/inboxes/accounting', 'owner_email': 'owner@example.org'},
                        'personnel': {'label': 'personnel', 'path': '/inboxes/personnel', 'owner_email': 'owner@example.org'}}
    assert (tmp_path / 'inboxes/accounting').is_dir() and (tmp_path / 'inboxes/personnel').is_dir()
    assert [call[0] for call in target.compose.calls] == ['up']  # One restart; the second folder needs none.
    assert raypage.load_settings(tmp_path)['compose_files'] == ['compose.yaml', 'compose.inboxes.yaml']
    assert target.compose.env_file.read_text().endswith(f"INBOX_ROOT_HOST_PATH='{tmp_path / 'inboxes'}'\n")
    with pytest.raises(scheduled_backup.BackupError, match='already registered'):
        raypage_inbox.add(target, 'accounting', owner='owner@example.org', share='none')
    with pytest.raises(scheduled_backup.BackupError, match='configured by hand'):
        raypage_inbox.remove(target, 'scanner')
    # Without options every value is asked for; an unusable answer is asked again.
    replies = iter(['Bad Name', 'archive', 'nobody', 'Owner@Example.org', '', 'none'])
    raypage_inbox.add(target, ask=lambda prompt: next(replies), out=lines.append)
    assert json.loads((tmp_path / 'inboxes/.inboxes.json').read_text())['archive'] == {
        'label': 'archive', 'path': '/inboxes/archive', 'owner_email': 'owner@example.org'}
    assert next(replies, None) is None and any('smb   a network share' in line for line in lines)
    raypage_inbox.listing(target, out=lines.append, conf=tmp_path / 'missing.conf')
    (tmp_path / 'inboxes/.inboxes.json').chmod(0o000)
    if os.geteuid() != 0:
        with pytest.raises(scheduled_backup.BackupError, match='sudo ./raypage inbox list'):
            raypage_inbox.listing(target, out=lines.append)
    (tmp_path / 'inboxes/.inboxes.json').chmod(0o644)
    assert any(line.startswith('scanner:') and 'configured by hand' in line for line in lines)


def test_inbox_start_failure_restores_the_previous_configuration(tmp_path):
    from scripts import raypage_inbox
    target = inbox_installation(tmp_path)
    target.save()
    original, record = target.compose.env_file.read_text(), (tmp_path / raypage.STATE).read_text()
    healthy = target.docker.healthy
    attempts = []

    def unhealthy(*args, **kwargs):
        attempts.append(args)
        if len(attempts) == 1:
            raise scheduled_backup.BackupError('Fictional start failure')
        return healthy(*args, **kwargs)
    target.docker.healthy = unhealthy
    with pytest.raises(scheduled_backup.BackupError, match='Fictional start failure'):
        raypage_inbox.add(target, 'accounting', owner='owner@example.org', share='none', out=lambda line: None)
    assert target.compose.env_file.read_text() == original and (tmp_path / raypage.STATE).read_text() == record
    assert len(attempts) == 2 and not any('compose.inboxes.yaml' in str(item) for item in target.compose.args)
    assert not (tmp_path / 'inboxes/accounting').exists()


def test_inbox_share_gives_each_folder_its_own_login_and_remove_keeps_files(tmp_path, monkeypatch):
    from scripts import raypage_inbox
    target = inbox_installation(tmp_path)
    conf = tmp_path / 'smb.conf'
    conf.write_text('[global]\n   workgroup = FICTIONAL\n[Existing]\n   path = /srv/existing\n')
    accounts, owners, commands, lines = {}, {}, [], []
    logins = set()

    def run(*arguments, input=None):
        commands.append((arguments, input))
        if arguments[0] == 'pdbedit' and arguments[-1] not in logins:
            raise scheduled_backup.BackupError('Fictional missing login')
        if arguments[0] == 'useradd':
            accounts[arguments[-1]] = types.SimpleNamespace(pw_uid=4000 + len(accounts))
        if arguments[0] == 'smbpasswd':
            (logins.discard if arguments[1] == '-x' else logins.add)(arguments[-1])
        if arguments[0] == 'testparm':
            assert '[global]' in Path(arguments[-1]).read_text()
        return ''
    secrets = iter(['short', 'fictional-password', 'different', 'fictional-password', 'fictional-password'])
    options = dict(run=run, conf=conf, system='linux', out=lines.append)
    with pytest.raises(scheduled_backup.BackupError, match='needs root'):
        monkeypatch.setattr(raypage_inbox.shutil, 'which', lambda name: '/usr/bin/' + name)
        raypage_inbox.add(target, 'accounting', owner='owner@example.org', **options)
    monkeypatch.setattr(os, 'geteuid', lambda: 0)
    monkeypatch.setattr(os, 'chown', lambda path, uid, gid: owners.__setitem__(Path(path).name, (uid, gid)))
    monkeypatch.setattr(raypage_inbox.pwd, 'getpwnam', lambda name: accounts[name])
    with pytest.raises(scheduled_backup.BackupError, match='already exists'):
        raypage_inbox.add(target, 'existing', owner='owner@example.org', **options)
    monkeypatch.setattr(raypage_inbox, 'closed_directory', lambda root: root)
    with pytest.raises(scheduled_backup.BackupError, match='--root'):
        raypage_inbox.add(target, 'accounting', owner='owner@example.org', **options)
    assert not commands[1:] and not target.compose.calls and conf.read_text().count('[') == 2
    monkeypatch.setattr(raypage_inbox, 'closed_directory', lambda root: None)

    raypage_inbox.add(target, 'accounting', owner='owner@example.org', secret=lambda prompt: next(secrets), **options)
    folder = tmp_path / 'inboxes/accounting'
    text = conf.read_text()
    assert f'[accounting]\n   comment = Raypage incoming folder\n   path = {folder}\n   valid users = scan-accounting\n' in text
    assert text.startswith('[global]') and '[Existing]' in text and 'fictional-password' not in text
    assert (tmp_path / 'smb.conf.before-raypage').read_text().count('[') == 2
    assert owners['accounting'] == (4000, 10001) and folder.stat().st_mode & 0o7777 == 0o2750
    assert (('smbpasswd', '-s', '-a', 'scan-accounting'), 'fictional-password\nfictional-password\n') in commands
    assert not any('fictional-password' in item for arguments, _ in commands for item in arguments)
    assert any('smb://' in line and line.endswith('/accounting)') for line in lines)
    with pytest.raises(scheduled_backup.BackupError, match='its own'):
        raypage_inbox.add(target, 'personnel', owner='owner@example.org', user='scan-accounting', **options)

    raypage_inbox.set_password(target, 'accounting', secret=lambda prompt: 'another-fictional', **options)
    assert commands[-1][1] == 'another-fictional\nanother-fictional\n'
    (folder / 'scan.pdf').write_text('fictional')
    raypage_inbox.remove(target, 'accounting', **options)
    assert conf.read_text() == (tmp_path / 'smb.conf.before-raypage').read_text().rstrip('\n') + '\n\n'
    assert json.loads((tmp_path / 'inboxes/.inboxes.json').read_text()) == {} and (folder / 'scan.pdf').is_file()
    assert commands[-1][0] == ('smbpasswd', '-x', 'scan-accounting') and not logins


def with_host_files(target, files):
    original = target.docker.call
    target.docker.call = lambda *args, **kwargs: (json.dumps(files) if args[0] == 'exec' and '/app/host' in args[-1]
                                                  else original(*args, **kwargs))


def test_host_files_follow_the_release_and_keep_what_the_operator_adapted(tmp_path):
    from scripts import host_files
    target = installation(tmp_path)
    assert host_files.sync(target) is None  # Images published before host files were included.
    (tmp_path / 'scripts').mkdir()
    (tmp_path / 'scripts/raypage.py').write_text('old command\n')
    (tmp_path / 'compose.yaml').write_text('adapted\n')
    (tmp_path / '.env').write_text('PRIVATE=1\n')
    files = {'raypage': '#!/bin/sh\n', 'scripts/raypage.py': 'new command\n', 'compose.yaml': 'released\n',
             'compose.inboxes.yaml': 'overlay 1\n', '.env.example': 'example 1\n',
             '.env': 'overwritten\n', '../outside': 'x', 'backend/main.py': 'x', '/etc/passwd': 'x'}
    with_host_files(target, files)
    lines = []
    assert host_files.sync(target, apply=False) == ['raypage', 'scripts/raypage.py', 'compose.inboxes.yaml', '.env.example']
    assert (tmp_path / 'scripts/raypage.py').read_text() == 'old command\n' and not (tmp_path / '.raypage').exists()
    host_files.sync(target, out=lines.append)
    assert (tmp_path / 'scripts/raypage.py').read_text() == 'new command\n'
    assert (tmp_path / 'raypage').stat().st_mode & 0o777 == 0o755
    assert (tmp_path / 'compose.yaml').read_text() == 'adapted\n' and (tmp_path / '.env').read_text() == 'PRIVATE=1\n'
    assert (tmp_path / '.raypage/release/compose.yaml').read_text() == 'released\n'
    assert not (tmp_path.parent / 'outside').exists() and not (tmp_path / 'backend').exists()
    assert sum('compose.yaml differs' in line and 'runs with it' in line for line in lines) == 1

    # The next release: unchanged templates follow it, adapted or used ones stay, and nothing is reported twice.
    (tmp_path / '.env.example').write_text('my notes\n')
    target.settings['compose_files'].append('compose.inboxes.yaml')
    files.update({'compose.inboxes.yaml': 'overlay 2\n', '.env.example': 'example 2\n', 'compose.external-db.yaml': 'new\n'})
    lines.clear()
    assert host_files.sync(target, out=lines.append) == ['compose.external-db.yaml']
    assert (tmp_path / 'compose.inboxes.yaml').read_text() == 'overlay 1\n' and (tmp_path / '.env.example').read_text() == 'my notes\n'
    assert len(lines) == 3 and not any(line.startswith('compose.yaml') for line in lines)
    target.settings['compose_files'].remove('compose.inboxes.yaml')
    files['compose.inboxes.yaml'] = 'overlay 3\n'
    assert host_files.sync(target, out=lines.append) == [] and (tmp_path / 'compose.inboxes.yaml').read_text() == 'overlay 1\n'
    (tmp_path / 'compose.inboxes.yaml').write_text('overlay 3\n')
    files['compose.inboxes.yaml'] = 'overlay 4\n'
    assert host_files.sync(target, out=lines.append) == ['compose.inboxes.yaml']


def test_update_and_doctor_bring_host_files_to_the_installed_release(tmp_path):
    target = installation(tmp_path)
    labelled(target.docker, 'fixture', tmp_path, [tmp_path / 'compose.yaml'])
    target.docker.info['Mounts'][0]['Name'] = 'fixture_archive'
    with_host_files(target, {'scripts/raypage.py': 'new command\n'})
    original = target.docker.call
    target.docker.call = lambda *args, **kwargs: '5.5.1' if args[:2] == ('compose', 'version') else original(*args, **kwargs)
    lines = []
    assert raypage.doctor(target, out=lines.append), lines
    assert any('Host files are older' in line and './raypage update' in line for line in lines)
    current = {**RELEASE, 'version': '0.1.1', 'url': 'https://example.test/release'}
    raypage.run_update(target, fetch=lambda version: current, install=lambda *a, **k: pytest.fail('nothing to install'),
                       out=lines.append)
    assert (tmp_path / 'scripts/raypage.py').read_text() == 'new command\n'
    assert 'Host files now match this release: scripts/raypage.py' in lines
    lines.clear()
    assert raypage.doctor(target, out=lines.append) and any('Host files match' in line for line in lines)


def test_image_carries_every_script_the_host_command_imports():
    root = Path(raypage.__file__).resolve().parents[1]
    listed = set(__import__('re').findall(r'scripts/(\w+)\.py', (root / 'Dockerfile').read_text().split('./host/\n')[1]))
    assert {'raypage', 'host_files', 'raypage_inbox'} <= listed
    for name in listed:
        imports = set(__import__('re').findall(r'from scripts(?:\.(\w+))? import ([\w, ]+)', (root / f'scripts/{name}.py').read_text()))
        needed = {module or item.strip() for module, items in imports for item in (items.split(',') if not module else [''])}
        assert needed - {''} <= listed, name


def diagnosis(target):
    original = target.docker.call
    target.docker.call = lambda *a, **kw: '5.5' if a[:2] == ('compose', 'version') else original(*a, **kw)
    lines = []
    try:
        ok = raypage.doctor(target, out=lines.append)
    finally:
        target.docker.call = original
    return ok, '\n'.join(lines)


@pytest.mark.parametrize('issue, expected', [
    ('busy', 'maintenance helper'), ('recovery', 'Unfinished update'), ('invalid', 'recovery records'),
    ('environment', 'DATABASE_URL'), ('image', 'RAYPAGE_IMAGE'), ('network', 'unique database network'),
    ('directory', 'comma'),
])
def test_doctor_and_update_agree_before_confirmation(tmp_path, issue, expected):
    target = installation(tmp_path)
    info = target.docker.info
    if issue == 'busy':
        target.docker.reserved = True
    elif issue in ('recovery', 'invalid'):
        target.update_backups.mkdir()
        (target.update_backups / 'before-update-old.json').write_text(
            '{"started_at":"2026-01-01T10:00:00+00:00","phase":"recovery_required"}' if issue == 'recovery' else 'private-value')
    elif issue == 'environment':
        target.compose.base['services']['raypage']['environment']['DATABASE_URL'] = 'private-value'
    elif issue == 'image':
        info['Config']['Image'] = 'private-value'
    elif issue == 'network':
        info['NetworkSettings']['Networks']['aux'] = {}
        target.compose.base['networks']['aux'] = {'name': 'aux'}
        target.compose.base['services']['raypage']['networks']['aux'] = {}
    else:
        target.settings['update_backups'] = 'back,ups'
    ok, output = diagnosis(target)
    assert not ok and expected in output
    with pytest.raises(scheduled_backup.BackupError, match=expected) as exc:
        raypage.run_update(target, fetch=lambda _: RELEASE, out=lambda _: pytest.fail('must fail before prompting'))
    assert 'private-value' not in output + str(exc.value) and 'fictional:password' not in output + str(exc.value)
    assert not any(c[0] in ('create', 'pull', 'stop', 'start', 'rm') for c in target.docker.calls)
    if issue not in ('network', 'directory'):
        with pytest.raises(scheduled_backup.BackupError, match=expected):
            raypage.offline_command(target, ['x'], run=lambda *a, **kw: pytest.fail('must not run'))


def test_offline_uses_legacy_slot_even_when_backups_cannot_select_a_network(tmp_path):
    target = installation(tmp_path, update_backups='back,ups')
    info = target.docker.info
    old = scheduled_backup.reservation_name(scheduled_backup.snapshot_context(info, tmp_path)[-1])
    info['NetworkSettings']['Networks']['aux'] = {}
    target.compose.base['networks']['aux'] = {'name': 'aux'}
    target.compose.base['services']['raypage']['networks']['aux'] = {}
    with pytest.raises(scheduled_backup.BackupError, match='network'):
        scheduled_backup.snapshot_context(info, tmp_path, target.docker)
    assert not raypage.maintenance_running(target, info)
    def run(*a, **kw):
        assert target.docker.calls[-2][:5] == ('create', '--name', old, '--network', 'none')
        assert target.docker.calls[-1][0] == 'stop'
        return types.SimpleNamespace(returncode=0)
    assert raypage.offline_command(target, ['scripts/manage_accounts.py', 'list'], run=run) == 0
    assert target.docker.calls[-1] == ('rm', '--force', 'slot')


def test_offline_fails_before_stop_if_another_runner_wins(tmp_path):
    target = installation(tmp_path)
    original = target.docker.call
    def race(*args, **kwargs):
        if args[0] == 'create':
            raise scheduled_backup.BackupError('reservation lost')
        return original(*args, **kwargs)
    target.docker.call = race
    with pytest.raises(scheduled_backup.BackupError, match='reservation lost'):
        raypage.offline_command(target, ['x'])
    assert not any(call[0] in ('stop', 'rm') for call in target.docker.calls)


def test_doctor_reports_lock_and_recovery_even_when_app_is_stopped(tmp_path):
    target = installation(tmp_path)
    target.docker.reserved = True
    target.docker.info['State']['Running'] = False
    target.update_backups.mkdir()
    (target.update_backups / 'before-update-old.json').write_text('{"started_at":"2026-01-01T10:00:00+00:00","phase":"installing"}')
    ok, output = diagnosis(target)
    assert not ok and 'Unfinished update' in output and 'maintenance helper' in output


def test_optional_empty_settings_only_are_safe_on_legacy_containers(tmp_path):
    target = installation(tmp_path)
    env = target.compose.base['services']['raypage']['environment']
    env.update(APP_LOCAL_ORIGIN='', APP_LOCAL_NETWORK='')
    assert diagnosis(target)[0]
    env['APP_LOCAL_ORIGIN'] = 'http://private-value'
    ok, output = diagnosis(target)
    assert not ok and 'APP_LOCAL_ORIGIN' in output and 'private-value' not in output


def test_doctor_checks_active_tunnel_without_printing_secrets(tmp_path, monkeypatch):
    from scripts import raypage_tunnel
    target = installation(tmp_path)
    target.settings['compose_files'].append(raypage_tunnel.SITE)
    target.compose.base['services']['cloudflared'] = {
        'networks': {'tunnel_proxy': {'ipv4_address': '10.245.0.2'}}}
    target.docker.info['Config']['Env'].append('APP_ORIGIN=https://private-value@example.test')
    ok, output = diagnosis(target)
    assert not ok and 'TRUSTED_PROXIES' in output and 'private-value' not in output
    target.docker.info['Config']['Env'][-1] = 'TRUSTED_PROXIES=10.245.0.2/32'
    monkeypatch.setattr(raypage_tunnel, 'ready', lambda inst: False)
    ok, output = diagnosis(target)
    assert not ok and 'Connector is not ready' in output
    monkeypatch.setattr(raypage_tunnel, 'ready', lambda inst: True)
    assert diagnosis(target)[0]
