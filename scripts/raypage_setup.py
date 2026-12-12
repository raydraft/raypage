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

    def get(self, key, question, default, check, option, help):
        if key in self.options or not self.ask:
            value = str(self.options.get(key, default or ''))
            if not value:
                raise BackupError(f'Run this command in a terminal or pass {option}.')
            if not check(value):
                raise BackupError(f'{value} cannot be used for {option}. {help}')
            return value
        while True:
            value = self.ask(f'{question}{f" [{default}]" if default else ""}: ').strip() or (default or '')
            if check(value):
                return value
            print(help)


def network_settings(answers, out):
    if answers.ask and 'access' not in answers.options:
        out('Who should reach Raypage?')
        out('  local  only this computer')
        out('  lan    other devices on your trusted network')
        out('  proxy  through your own HTTPS reverse proxy on this host')
    access = answers.get('access', 'Access (local, lan or proxy)', 'local', lambda value: value in ACCESS, '--access',
                         'Type local, lan or proxy.')
    port = int(answers.get('port', 'Port on this host', '8000',
                           lambda value: value.isdigit() and 0 < int(value) < 65536 and port_free(int(value)), '--port',
                           'Choose a port number between 1 and 65535 that no other program on this host uses.'))
    if access == 'local':
        return {'PORT': str(port)} if port != 8000 else {}
    if access == 'lan':
        address = detect_address()
        origin = answers.get('origin', 'Address other devices type into the browser',
                             f'http://{address}:{port}' if address else None, lambda value: valid_origin(value), '--origin',
                             'Type the full address starting with http:// or https://, without a path, and not 0.0.0.0.')
        return {'RAYPAGE_BIND_ADDRESS': '0.0.0.0', 'PORT': str(port), 'APP_ORIGIN': origin.rstrip('/')}
    origin = answers.get('origin', 'Public HTTPS address, for example https://archive.example.org', None,
                         lambda value: valid_origin(value, ('https',)), '--origin',
                         'Type the full address starting with https://, without a path.')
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


def read_token(secret, hint='input hidden'):
    for _ in range(3):
        value = secret(f'API token ({hint}): ').strip()
        if not any(character.isspace() for character in value):
            return value
        print('A token is a single line without spaces; please try again.')
    raise BackupError('No valid token was entered; the token was not changed.')


def write_token(path, value):
    text = '# Written by raypage. Never commit this file.\n' + (value + '\n' if value else '')
    if path.exists():
        update.write_environment(path, text)  # Atomic; keeps owner and permissions.
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        handle.write(text)


def make_token_readable(docker, info, token, out):
    """Only for a token file this command created: private to the image user as root, otherwise world-readable."""
    from scripts.raypage import image_user
    if os.geteuid() == 0:
        os.chown(token, *image_user(docker, info))
    else:
        os.chmod(token, 0o644)
        out(f'Note: {token.name} is now readable by other local accounts so the container can read it. '
            'Run this command with sudo on a shared host to keep it private.')
    docker.call('restart', info['Id'], timeout=120)
    docker.healthy(info['Id'], timeout=300)
    return token_readable(docker, info['Id'])


def set_token(installation, *, secret=None, out=print):
    """Replace the provider token of a registered installation and recreate the app container."""
    from scripts.raypage import health_status, maintenance_running
    from scripts.scheduled_backup import protect_restart
    compose, docker = installation.compose, installation.docker
    docker.require_local()
    secret = secret or (getpass.getpass if sys.stdin.isatty() else None)
    if not secret:
        raise BackupError('Entering a token needs an interactive terminal; it is never accepted as an argument.')
    source = compose.config().get('secrets', {}).get('inference_token', {}).get('file')
    if not source:
        raise BackupError('This installation mounts no token file; set the key in its env file instead.')
    token = Path(source)
    if token.is_symlink():
        raise BackupError('The token file must not be a symlink.')
    info = compose.container()
    if maintenance_running(installation, info):
        raise BackupError('A backup or update is using this installation; try again when it has finished.')
    value = read_token(secret)
    if not value:
        raise BackupError('No token entered; nothing was changed.')
    created = not token.exists()
    write_token(token, value)
    out('Restarting Raypage with the new token.')
    with protect_restart():
        compose.call('up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--force-recreate', 'raypage', timeout=180)
        info = compose.container()
        docker.healthy(info['Id'], timeout=300)
    if not token_readable(docker, info['Id']) and not (created and make_token_readable(docker, info, token, out)):
        raise BackupError(f'Raypage is running, but the container cannot read {token}. Make it readable for the image '
                          'user (see docs/OPERATIONS.md#configuration), then run: ./raypage token')
    configured = (health_status(docker, info['Id']) or {}).get('configured')
    out('The AI service is configured. Test it with: ./raypage doctor --provider' if configured
        else 'The token is installed, but the AI service is still not fully configured; check endpoint and models in the env file.')
    return bool(configured)


def setup(project, docker, *, access=None, port=None, origin=None, build=False, ask=None, secret=None,
          fetch=fetch_release, run=subprocess.run, out=print):
    """Returns the browser address of the started installation."""
    docker.require_local()
    try:
        docker.call('compose', 'version', '--short')
    except BackupError:
        raise BackupError('Docker Compose is missing. Install the Docker Compose plugin and run setup again.') from None
    compose_file, example, env_file, token = (project / name for name in ('compose.yaml', '.env.example', '.env', '.token'))
    if not compose_file.is_file() or not example.is_file():
        raise BackupError(f'{project} does not contain the Raypage host files (compose.yaml, .env.example).')
    resuming = bool(project_containers(project, docker))
    if resuming and (project / '.raypage/deployment.json').exists():
        raise BackupError('Raypage is already installed in this directory. See: ./raypage status')
    if resuming:
        # An earlier run was interrupted or its first start failed: keep its answers and finish the start.
        out('Continuing the setup that was started earlier in this directory.')
    answers = Answers({'access': access, 'port': port, 'origin': origin}, ask, secret)

    created_token = not token.exists()
    if created_token:
        write_token(token, '')  # Compose needs the file; the key is asked for once the provider is known.
    # A file with comments only, such as a copy of the example or the rest of an interrupted setup, holds no key yet.
    empty_token = not any(line.strip() and not line.startswith('#') for line in token.read_text().splitlines())
    if not empty_token:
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
    settings = service.get('environment', {})
    needs_key = ((settings.get('AI_PROVIDER') or 'hetzner') == 'hetzner' or bool(settings.get('AI_API_KEY_FILE'))) \
        and not settings.get('AI_API_KEY')
    token_missing = empty_token and needs_key
    if token_missing and answers.secret:
        out('The AI service needs an API token (default: Hetzner Inference API). Without it, chat and suggestions stay off.')
        value = read_token(answers.secret, 'input hidden; press Enter to skip and add it later with ./raypage token')
        if value:
            write_token(token, value)
            token_missing, created_token = False, True
    database = config['services'].get('postgres')
    if database and not database.get('environment', {}).get('POSTGRES_PASSWORD'):
        volume = config.get('volumes', {}).get('postgres', {}).get('name')
        if volume and docker.call('volume', 'ls', '-q', '--filter', f'name=^{volume}$'):
            # A new password would not open the database that already exists.
            raise BackupError(f'A database from an earlier installation exists (Docker volume {volume}), but .env has no '
                              'POSTGRES_PASSWORD. Put the earlier .env back and run setup again. Only if that data is '
                              'no longer needed, remove it deliberately with: docker compose down -v')
        password = secrets.token_hex(32)
        if text.count('\nPOSTGRES_PASSWORD=\n') == 1 or text.startswith('POSTGRES_PASSWORD=\n'):
            text = text.replace('POSTGRES_PASSWORD=\n', f'POSTGRES_PASSWORD={password}\n', 1)
        else:
            additions['POSTGRES_PASSWORD'] = password
    ports = service.get('ports') or [{}]
    untouched = (not service.get('environment', {}).get('APP_ORIGIN') and str(ports[0].get('published')) == '8000'
                 and ports[0].get('host_ip') == '127.0.0.1')
    if not resuming and (fresh or untouched):
        additions.update(network_settings(answers, out))
    else:
        published = ports[0].get('published', 8000)
        if not resuming and not port_free(int(published)):
            raise BackupError(f'Port {published} from .env is already in use on this host. Change PORT in .env and run setup again.')
        out('Keeping the network settings from .env: ' + (settings.get('APP_ORIGIN') or f'http://localhost:{published}'))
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
                          'After fixing the cause, run ./raypage setup again; it continues where it stopped.')
    info = compose.container()
    if not token_readable(docker, info['Id']) and not (created_token and make_token_readable(docker, info, token, out)):
        out('Attention: the container cannot read .token. Make it readable for the image user '
            '(see docs/OPERATIONS.md#configuration), then run: docker compose up -d --force-recreate')
    if token_missing:
        out('No API token is set yet. Add it at any time with: ./raypage token')

    from scripts.raypage import adopt
    adopt(project, docker, config['name'])
    environment = service.get('environment', {})
    published = (service.get('ports') or [{}])[0].get('published', 8000)
    return environment.get('APP_ORIGIN') or f'http://localhost:{published}'
