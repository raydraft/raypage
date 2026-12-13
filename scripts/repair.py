"""Restore Raypage host commands. This standalone entry point must never import the installation."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

REPO = 'raydraft/raypage'
SOURCE = 'https://github.com/' + REPO
REGISTRY = 'ghcr.io/' + REPO
PREDICATE = SOURCE + '/repair/v1'
MANIFEST = 'raypage-release.json'
BUNDLE = 'raypage-repair.sigstore.json'
FIRST = '0.2.15'
# Only executable host code. Never derive write paths from a release or Docker.
COMMANDS = tuple('scripts/' + name + '.py' for name in (
    '__init__', 'release_info', 'scheduled_backup', 'update', 'host_files',
    'raypage_setup', 'raypage_inbox', 'raypage_tunnel', 'raypage', 'repair',
)) + ('raypage',)
SIGNALS = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)


class RepairError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise RepairError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def regular(path):
    if not path.is_symlink() and not path.exists():
        return None
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f'Unsafe command file: {path.name}')
    return info


def command_hashes(root):
    require(not (root / 'scripts').is_symlink(), 'Refusing a linked scripts directory.')
    hashes = {}
    for name in COMMANDS:
        path = root / name
        require(regular(path), f'Missing command: {name}')
        hashes[name] = digest(path.read_bytes())
    return hashes


def call(*args, timeout=60):
    try:
        env = None
        if args[0] == 'gh':
            env = {k: v for k, v in os.environ.items() if not k.startswith(('GH_', 'GITHUB_'))}
            env.update(GH_HOST='github.com', GH_PROMPT_DISABLED='1')
        return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout,
                              env=env, start_new_session=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise RepairError(f'{args[0]} {args[1]} failed. Check the installed tools, access and connectivity.') from None


def inspect(container):
    return json.loads(call('docker', 'container', 'inspect', container))[0]


def installation(root):
    require(not (root / '.raypage').is_symlink(), 'Refusing a linked installation directory.')
    record = root / '.raypage/deployment.json'
    require(regular(record), 'Expected a registered installation with .raypage/deployment.json.')
    project = json.loads(record.read_bytes())['project_name']
    require(re.fullmatch(r'[a-z0-9][a-z0-9_-]*', project), 'Invalid Compose project name.')
    host = os.getenv('DOCKER_HOST') if not os.getenv('DOCKER_CONTEXT') else None
    if not host:
        host = json.loads(call('docker', 'context', 'inspect'))[0]['Endpoints']['docker']['Host']
    require(host.startswith('unix://'), 'Repair requires a local Docker Unix socket.')
    ids = call('docker', 'ps', '-aq', '--filter', 'label=com.docker.compose.service=raypage',
               '--filter', 'label=com.docker.compose.oneoff=False',
               '--filter', 'label=com.docker.compose.project=' + project).split()
    require(len(ids) == 1, 'Expected exactly one registered Raypage container, running or stopped.')
    info = inspect(ids[0])
    labels = info['Config']['Labels']
    require(Path(labels['com.docker.compose.project.working_dir']).resolve() == root
            and labels['org.opencontainers.image.source'] == SOURCE, 'Wrong installation or image source.')
    return info


def slot(info):
    # Must stay byte-compatible with scheduled_backup.reservation_name, even on legacy hosts.
    env = dict(item.split('=', 1) for item in info['Config']['Env'] if '=' in item)
    mount, = [m for m in info['Mounts'] if m['Destination'] == env.get('DATA_DIR', '/app/data')]
    identity = {'container': info['Name'], 'archive': mount.get('Name') or mount['Source'],
                'database': digest(env['DATABASE_URL'].encode())}
    return 'raypage-backup-' + digest(json.dumps(identity, sort_keys=True).encode())[:24]


def release_version(info):
    version = info['Config']['Labels']['org.opencontainers.image.version']
    require(re.fullmatch(r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}', version),
            'Expected a stable release version.')
    parts = tuple(map(int, version.split('.')))
    require(parts >= (0, 2, 8), 'This installation predates the Raypage host command.')
    return FIRST if parts < tuple(map(int, FIRST.split('.'))) else version


def download(tag, name, directory):
    url = f'{SOURCE}/releases/download/{tag}/{name}'
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(1024 * 1024 + 1)
    require(0 < len(data) <= 1024 * 1024, 'Invalid release asset size.')
    path = directory / name
    path.write_bytes(data)
    return path


def verify(path, bundle, tag, revision):
    ref = 'refs/tags/' + tag
    try:
        call('gh', 'attestation', 'verify', str(path), '--bundle', str(bundle), '--repo', REPO,
             '--cert-identity', f'{SOURCE}/.github/workflows/publish.yml@{ref}',
             '--cert-oidc-issuer', 'https://token.actions.githubusercontent.com',
             '--source-ref', ref, '--source-digest', revision, '--deny-self-hosted-runners',
             '--predicate-type', PREDICATE)
    except RepairError:
        try:
            help_text = call('gh', 'attestation', 'verify', '--help')
        except RepairError:
            raise RepairError('Install a current GitHub CLI (gh) with attestation verification.') from None
        require(all(flag in help_text for flag in ('--source-ref', '--source-digest', '--deny-self-hosted-runners')),
                'Upgrade GitHub CLI (gh) to verify release provenance.')
        raise RepairError('Signature verification failed. Check connectivity and release provenance.') from None


def signed_release(info, directory):
    version = release_version(info)
    tag = 'v' + version
    path = download(tag, MANIFEST, directory)
    bundle = download(tag, BUNDLE, directory)
    data = path.read_bytes()
    release = json.loads(data)
    require(re.fullmatch('[0-9a-f]{40}', release['revision']), 'Invalid release revision.')
    verify(path, bundle, tag, release['revision'])
    require(data == path.read_bytes() and release['format'] == 1 and release['version'] == version
            and re.fullmatch(re.escape(REGISTRY) + '@sha256:[0-9a-f]{64}', release['image'])
            and isinstance(release['host_sha256'], dict), 'Invalid signed repair metadata.')
    require(set(release['host_sha256']) == set(COMMANDS),
            f'Command list differs. Use the verified bootstrap for {tag} in docs/UPDATES.md.')
    labels = info['Config']['Labels']
    if labels['org.opencontainers.image.version'] == version:
        require(labels['org.opencontainers.image.revision'] == release['revision'],
                'Installed revision does not match the signed release.')
    return release


@contextmanager
def uninterrupted():
    """Defer cancellation while unwinding a transaction or removing our helper."""
    handlers = {sig: signal.signal(sig, signal.SIG_IGN) for sig in SIGNALS}
    try:
        yield
    finally:
        for sig, previous in handlers.items():
            signal.signal(sig, previous)


@contextmanager
def reserved(info, image):
    name = slot(info)
    token = uuid.uuid4().hex
    label = 'org.raypage.repair'
    require(not call('docker', 'ps', '-aq', '--filter', f'name=^/?{name}$'),
            f'Maintenance slot occupied ({name}). Inspect the helper before retrying.')
    helper = None
    try:
        helper = call('docker', 'create', '--pull', 'never', '--network', 'none', '--name', name,
                      '--label', label + '=' + token, image)
        yield helper
    finally:
        # Even if the CLI was interrupted, remove only our own never-started helper by ID.
        with uninterrupted():
            if not helper:
                for _ in range(5):
                    try:
                        candidate = inspect(name)
                    except RepairError:
                        time.sleep(0.2)
                        continue
                    if (candidate['Config'].get('Labels') or {}).get(label) == token:
                        helper = candidate['Id']
                    break
            if helper:
                try:
                    call('docker', 'rm', '-v', helper)
                except RepairError:
                    print(f'Warning: inspect remaining maintenance helper {name} before further operations.',
                          file=sys.stderr)


def extract(helper, target, hashes):
    call('docker', 'cp', helper + ':/app/host/.', str(target))
    require(command_hashes(target) == hashes, 'Host commands do not match the signed hashes.')
    for name in COMMANDS:
        if name.endswith('.py'):
            compile((target / name).read_bytes(), name, 'exec')
    call('sh', '-n', str(target / 'raypage'))


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, data, mode, owner):
    fd, temporary = tempfile.mkstemp(prefix='.repair-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            if os.geteuid() == 0:
                os.fchown(fd, owner.st_uid, owner.st_gid)
            os.fchmod(fd, mode)
            os.fsync(fd)
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def differences(root, hashes):
    scripts = root / 'scripts'
    require(not scripts.is_symlink() and (not scripts.exists() or scripts.is_dir()),
            'Refusing an unsafe scripts directory.')
    changes = {}
    for name in COMMANDS:
        path = root / name
        before = regular(path)
        data = path.read_bytes() if before else None
        needed = 0o500 if name == 'raypage' else 0o400
        if (data is None or digest(data) != hashes[name] or before.st_mode & needed != needed
                or before.st_mode & 0o6022):
            changes[name] = (before, data)
    return changes


def replace(root, source, hashes, changes):
    owner = root.stat()
    backup = Path(tempfile.mkdtemp(prefix='repair-', dir=root / '.raypage'))
    (backup / 'scripts').mkdir()
    if os.geteuid() == 0:
        for directory in (backup, backup / 'scripts'):
            os.chown(directory, owner.st_uid, owner.st_gid)
    for name, (before, data) in changes.items():
        if before:
            atomic(backup / name, data, 0o600, owner)
    record = {name: stat.S_IMODE(before.st_mode) if before else None for name, (before, _) in changes.items()}
    atomic(backup / 'original.json', json.dumps(record).encode(), 0o600, owner)
    sync_dir(backup.parent)
    print(f'Command backup: {backup}', flush=True)
    current = differences(root, hashes)
    require(current.keys() == changes.keys() and all(current[n][1] == changes[n][1] for n in changes),
            'Host commands changed during preparation. Retry.')
    created = not (root / 'scripts').exists()
    attempted = []
    try:
        if created:
            (root / 'scripts').mkdir()
            if os.geteuid() == 0:
                os.chown(root / 'scripts', owner.st_uid, owner.st_gid)
        for name in changes:
            attempted.append(name)
            atomic(root / name, (source / name).read_bytes(), 0o755 if name == 'raypage' else 0o644, owner)
        require(not differences(root, hashes), 'Post-repair verification failed.')
        atomic(backup / 'verified', b'ok\n', 0o600, owner)
    except BaseException:
        with uninterrupted():
            failures = []
            for name in reversed(attempted):
                before, data = changes[name]
                try:
                    if before:
                        atomic(root / name, data, record[name], before)
                    else:
                        (root / name).unlink(missing_ok=True)
                except OSError:
                    failures.append(name)
            if created and not failures and (root / 'scripts').exists():
                (root / 'scripts').rmdir()
        if failures:
            raise RepairError('Rollback incomplete. Keep the command backup and retry repair.') from None
        raise RepairError('Repair interrupted or verification failed. Restored original commands.') from None


def repair(root, *, check, yes):
    info = installation(root)
    with tempfile.TemporaryDirectory() as work:
        release = signed_release(info, Path(work))
        hashes = release['host_sha256']
        changes = differences(root, hashes)
        print(f"Host commands for Raypage {release['version']}: " + (', '.join(changes) or 'verified'))
        if not changes or check:
            return int(bool(changes))
        if not yes and (not sys.stdin.isatty() or input('Back up and replace these commands? [y/N] ').lower() != 'y'):
            raise RepairError('Nothing changed. Use --yes for unattended repair.')
        image = release['image']
        call('docker', 'pull', image, timeout=600)
        if info['Config']['Labels']['org.opencontainers.image.version'] == release['version']:
            require(call('docker', 'image', 'inspect', image, '--format', '{{.Id}}') == info['Image'],
                    'Installed image does not match the signed digest.')
        with reserved(info, image) as helper:
            source = Path(work) / 'host'
            source.mkdir()
            extract(helper, source, hashes)
            require(installation(root)['Id'] == info['Id'], 'Application changed during repair.')
            replace(root, source, hashes, changes)
    print('Host commands verified. Run ./raypage doctor before any maintenance.')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-dir', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--check', action='store_true', help='Verify host commands without replacing files')
    parser.add_argument('--yes', action='store_true', help='Confirm replacement without a prompt')
    args = parser.parse_args()
    def interrupt(*_):
        for sig in SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        raise RepairError('Repair interrupted.')
    for sig in SIGNALS:
        signal.signal(sig, interrupt)
    try:
        return repair(args.project_dir.resolve(), check=args.check, yes=args.yes)
    except RepairError as exc:
        parser.exit(1, str(exc) + '\n')
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, EOFError):
        parser.exit(1, 'Repair failed. Check installation permissions, Docker and the signed release assets.\n')


if __name__ == '__main__':
    sys.exit(main())
