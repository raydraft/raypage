"""First start of a Docker Compose installation, used by `raypage setup`. Existing values are never replaced."""
from __future__ import annotations

import getpass
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from urllib.parse import urlsplit

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import update
from scripts.release_info import ReleaseError, fetch_release
from scripts.scheduled_backup import BackupError

ACCESS = ('local', 'lan', 'proxy')


def detect_address():
    """Address of the interface used for the default route. Sends no packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(('192.0.2.1', 9))
            return probe.getsockname()[0]
    except OSError:
        return None


def port_free(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(('0.0.0.0', port))
        return True
    except OSError:
        return False


def valid_origin(value, schemes=('http', 'https')):
    try:
        parts = urlsplit(value)
        return (parts.scheme in schemes and bool(parts.hostname) and parts.hostname != '0.0.0.0'
                and parts.path in ('', '/') and not parts.query and not parts.fragment and parts.port != 0)
    except ValueError:
        return False


class Answers:
    """Options win; otherwise ask in a terminal; otherwise fail with the option to pass."""
    def __init__(self, options, ask=None, secret=None):
        self.options = {key: value for key, value in options.items() if value is not None}
        interactive = sys.stdin.isatty()
        self.ask = ask or (input if interactive else None)
        self.secret = secret or (getpass.getpass if interactive else None)

    def get(self, key, question, default, check, option):
        if key in self.options or not self.ask:
            value = str(self.options.get(key, default or ''))
            if not value:
                raise BackupError(f'Run setup in a terminal or pass {option}.')
            if not check(value):
                raise BackupError(f'{value} cannot be used here (invalid or already in use); pass another {option}.')
            return value
        while True:
            value = self.ask(f'{question}{f" [{default}]" if default else ""}: ').strip() or (default or '')
            if check(value):
                return value
            print('That value cannot be used; please try again.')


def network_settings(answers, out):
    if answers.ask and 'access' not in answers.options:
        out('Who should reach Raypage?')
        out('  local  only this computer')
        out('  lan    other devices on your trusted network')
        out('  proxy  through your own HTTPS reverse proxy on this host')
    access = answers.get('access', 'Access (local, lan or proxy)', 'local', lambda value: value in ACCESS, '--access')
    port = int(answers.get('port', 'Port on this host', '8000',
                           lambda value: value.isdigit() and 0 < int(value) < 65536 and port_free(int(value)), '--port'))
    if access == 'local':
        return {'PORT': str(port)} if port != 8000 else {}
    if access == 'lan':
        address = detect_address()
        origin = answers.get('origin', 'Address other devices type into the browser',
                             f'http://{address}:{port}' if address else None, lambda value: valid_origin(value), '--origin')
        return {'RAYPAGE_BIND_ADDRESS': '0.0.0.0', 'PORT': str(port), 'APP_ORIGIN': origin.rstrip('/')}
    origin = answers.get('origin', 'Public HTTPS address, for example https://archive.example.org', None,
                         lambda value: valid_origin(value, ('https',)), '--origin')
    return {'PORT': str(port), 'APP_ORIGIN': origin.rstrip('/'), 'COOKIE_SECURE': 'true'}


def project_containers(project, docker):
    found = []
    for identifier in docker.call('ps', '--all', '-q', '--filter', 'label=com.docker.compose.service=raypage').split():
        labels = docker.inspect(identifier)['Config'].get('Labels') or {}
        directory = labels.get('com.docker.compose.project.working_dir')
        if directory and Path(directory).resolve() == project:
            found.append(labels.get('com.docker.compose.project', ''))
    return found


def token_readable(docker, container):
    try:
        docker.call('exec', container, 'python', '-c', "open('/app/.token').read()")
        return True
    except BackupError:
        return False


def setup(project, docker, *, access=None, port=None, origin=None, build=False, ask=None, secret=None,
          fetch=fetch_release, run=subprocess.run, out=print):
    """Returns the browser address of the started installation."""
    docker.require_local()
    docker.call('compose', 'version', '--short')
    compose_file, example, env_file, token = (project / name for name in ('compose.yaml', '.env.example', '.env', '.token'))
    if not compose_file.is_file() or not example.is_file():
        raise BackupError(f'{project} does not contain the Raypage host files (compose.yaml, .env.example).')
    if project_containers(project, docker):
        raise BackupError('Raypage is already installed in this directory. See: ./raypage status'
                          if (project / '.raypage/deployment.json').exists()
                          else 'This directory already has a Raypage installation. Register it with: ./raypage adopt')
    answers = Answers({'access': access, 'port': port, 'origin': origin}, ask, secret)

    created_token = False
    if not token.exists():
        if not answers.secret:
            raise BackupError('Create .token with your API token first (see .token.example), or run setup in a terminal.')
        out('Raypage needs an API token for the AI service (default: Hetzner Inference API).')
        value = answers.secret('API token (input hidden; leave empty for a local model): ').strip()
        if any(character.isspace() for character in value):
            raise BackupError('The token must be a single line without spaces; nothing was started.')
        descriptor = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as handle:
            handle.write('# Written by raypage setup. Never commit this file.\n' + (value + '\n' if value else ''))
        created_token = True
    else:
        out('Keeping the existing .token.')

    fresh = not env_file.exists()
    if fresh:
        descriptor = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as handle:
            handle.write(example.read_text())
    else:
        out('Keeping the existing .env; only missing values are added.')
    compose = update.Compose(project, env_file, [compose_file], docker)
    config = compose.config()
    service = config['services']['raypage']
    text = env_file.read_text()
    additions = {}
    database = config['services'].get('postgres')
    if database and not database.get('environment', {}).get('POSTGRES_PASSWORD'):
        password = secrets.token_hex(32)
        if text.count('\nPOSTGRES_PASSWORD=\n') == 1 or text.startswith('POSTGRES_PASSWORD=\n'):
            text = text.replace('POSTGRES_PASSWORD=\n', f'POSTGRES_PASSWORD={password}\n', 1)
        else:
            additions['POSTGRES_PASSWORD'] = password
    ports = service.get('ports') or [{}]
    untouched = (not service.get('environment', {}).get('APP_ORIGIN') and str(ports[0].get('published')) == '8000'
                 and ports[0].get('host_ip') == '127.0.0.1')
    if fresh or untouched:
        additions.update(network_settings(answers, out))
    elif not port_free(int(ports[0].get('published', 8000))):
        raise BackupError(f'Port {ports[0]["published"]} from .env is already in use on this host.')
    if not build and not service.get('image'):
        try:
            release = fetch()
        except ReleaseError:
            release = None
        if release is None:
            raise BackupError('The newest release could not be downloaded right now. Try again later, or build from '
                              'this source with: ./raypage setup --build')
        additions['RAYPAGE_IMAGE'] = release['image']
        out(f'Using the published Raypage {release["version"]} image.')
    if additions:
        text += ('' if text.endswith('\n') else '\n') + '# Added by raypage setup\n' + ''.join(
            f'{key}={value}\n' for key, value in additions.items())
    if text != env_file.read_text():
        update.write_environment(env_file, text)

    config = compose.config()
    service = config['services']['raypage']
    out('Starting Raypage. The first start downloads the images and can take several minutes.')
    source = build or not service.get('image')
    result = run(['docker', *compose.args, 'up', '-d', '--build' if source else '--no-build', '--wait'], cwd=project)
    if result.returncode != 0:
        raise BackupError('Raypage did not start; nothing was deleted. Inspect it with: docker compose logs --tail=100. '
                          'After fixing the cause, start it with: docker compose up -d --wait, then run: ./raypage adopt')
    info = compose.container()
    if not token_readable(docker, info['Id']):
        fixed = False
        if created_token:
            from scripts.raypage import image_user
            if os.geteuid() == 0:
                os.chown(token, *image_user(docker, info))
            else:
                os.chmod(token, 0o644)
                out('Note: .token is now readable by other local accounts so the container can read it. '
                    'Run setup with sudo on a shared host to keep it private.')
            docker.call('restart', info['Id'], timeout=120)
            docker.healthy(info['Id'], timeout=300)
            fixed = token_readable(docker, info['Id'])
        if not fixed:
            out('Attention: the container cannot read .token. Make it readable for the image user '
                '(see docs/OPERATIONS.md#configuration), then run: docker compose up -d --force-recreate')

    from scripts.raypage import adopt
    adopt(project, docker, config['name'])
    environment = service.get('environment', {})
    published = (service.get('ports') or [{}])[0].get('published', 8000)
    return environment.get('APP_ORIGIN') or f'http://localhost:{published}'
