"""Rehearse releases in disposable Compose projects. See docs/RELEASING.md."""
import argparse
from contextlib import contextmanager, ExitStack
import errno
import hashlib
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PROBE = (HERE / 'probe.py').read_text()
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from scripts import raypage_tunnel, repair, scheduled_backup
from scripts.release_info import REGISTRY, SOURCE, validate_manifest, version_tuple
from backend.storage.schema import SCHEMA_VERSION

# Pinned fixtures for local runs and the one-file recovery test. CI supplies the last ready release.
BASE = REGISTRY + '@sha256:235672475b0a6527bb6132ba38f5eaa2f509d05d636602e6f319c9d1a02748a2'
BROKEN = REGISTRY + '@sha256:330a2c6990356db8b7fba0927394f7ccb577b09c7fb1e46317392217588ff145'
MINIMUM = REGISTRY + '@sha256:ae054e938b60ea37aeef99d1c624955190d5d36d7c1259df090709fbbce06210'
PROFILES = ('standard', 'lan', 'inbox', 'tunnel', 'combined', 'external', 'regression', 'minimum')
PUBLIC = 'https://archive.example.org'
PASSWORD = 'fictional-owner-password'
REPLACEMENT = 'fictional-replacement-password'
PG = 'postgres:19.0-trixie'


def run(*args, cwd=None, data=None, timeout=300):
    return subprocess.run(args, cwd=cwd, input=data, text=True, stdout=subprocess.PIPE,
                          check=True, timeout=timeout).stdout.strip()


def docker(*args, **kwargs):
    return run('docker', *args, **kwargs)


def metadata(image):
    labels = json.loads(docker('image', 'inspect', image, '--format', '{{json .Config.Labels}}'))
    return dict(image=image, version=labels['org.opencontainers.image.version'],
                revision=labels['org.opencontainers.image.revision'], schema_version=SCHEMA_VERSION,
                minimum_version='0.1.1', url='https://example.test/upgrade')


def successor(base, stack):
    major, minor, patch = version_tuple(metadata(base)['version'])
    version = f'{major}.{minor}.{patch+1}'
    tag = 'raypage-ci-' + uuid.uuid4().hex + ':test'
    # Change only the disposable image, never the source tree or a published tag.
    docker('build', '--builder', docker('context', 'show'), '-q', '-t', tag, '-', data=f"""FROM {base}
USER root
RUN echo '__version__ = "{version}"' >> /app/backend/__init__.py
LABEL org.opencontainers.image.version="{version}"
USER raypage
""")
    stack.callback(docker, 'image', 'rm', tag)
    return tag


def copy_from(image, source, destination):
    container = docker('create', '--network', 'none', image)
    try:
        docker('cp', f'{container}:{source}', str(destination))
    finally:
        docker('rm', '-v', container)


def reset_password(root):
    # Exercise the actual hidden terminal prompts without a password on the command line.
    pid, master = pty.fork()
    if pid == 0:
        try:
            os.chdir(root)
            os.execl('/bin/sh', 'sh', 'raypage', 'reset-password', 'owner@example.test')
        finally:
            os._exit(127)
    deadline = time.monotonic() + 120
    prompts = [b'characters): ', b'Repeat new password: ']
    buffer = b''
    try:
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError('Password reset timed out')
            if select.select([master], [], [], 0.2)[0]:
                try:
                    buffer += os.read(master, 4096)
                except OSError as exc:
                    if exc.errno != errno.EIO:  # Linux closes the terminal on child exit.
                        raise
                if prompts and prompts[0] in buffer:
                    prompts.pop(0)
                    buffer = b''
                    os.write(master, (REPLACEMENT + '\n').encode())
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                pid = None
                if status or prompts:
                    raise RuntimeError('Password reset failed')
                return
    finally:
        os.close(master)
        if pid:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)


class Project:
    def __init__(self, path, image, profile):
        self.root = path
        self.name = 'rp-upgrade-' + uuid.uuid4().hex[:12]
        self.files = ['compose.yaml']
        self.tunnel = profile in ('combined', 'tunnel', 'regression')
        self.lan = profile in ('combined', 'lan')
        self.external = profile == 'external'
        self.inbox = profile in ('combined', 'inbox')
        self.origin = 'http://localhost:8000'
        self.image = image
        path.mkdir()
        if image == MINIMUM:
            copy_from(image, '/app/scripts', path / 'scripts')
            shutil.copy(ROOT / 'compose.yaml', path)
        else:
            copy_from(image, '/app/host/.', path)
        (path / '.token').touch()
        (path / '.raypage').mkdir(exist_ok=True)
        for directory in ['.work/update-backups', 'scheduled']:
            dest = path / directory
            dest.mkdir(parents=True)
            # Private temporary parent. Both Docker UID 10001 and the host need access.
            if os.geteuid() == 0:
                os.chown(dest, 10001, 10001)
                dest.chmod(0o700)
            else:
                dest.chmod(0o777)
        env = [f'COMPOSE_PROJECT_NAME={self.name}', 'POSTGRES_PASSWORD=fixture', f'RAYPAGE_IMAGE={image}', 'RAYPAGE_UPDATE_CHECKS=false']
        overlay = {'services': {'raypage': {'healthcheck': {'interval': '2s'}}}}
        if self.external:
            self.files.append('compose.external-db.yaml')
            env.append('DATABASE_URL=postgresql://raypage:fixture@external-db:5432/raypage')
        if self.inbox:
            self.files.append('compose.inboxes.yaml')
            env.append(f'INBOX_ROOT_HOST_PATH={path}/inboxes')
            (path / 'inboxes/scanner').mkdir(parents=True)
            (path / 'inboxes/.inboxes.json').write_text(json.dumps({'scanner': {
                'label': 'Scanner', 'path': '/inboxes/scanner', 'owner_email': 'owner@example.test'}}))
        lan = ''
        self.local = ''
        if self.lan:
            subnet = raypage_tunnel.free_subnet(scheduled_backup.Docker(), '')
            lan = str(subnet)
            self.local = f'http://{subnet[3]}:8000'
            self.origin = PUBLIC
            overlay['networks'] = {'default': {'ipam': {'config': [{'subnet': lan}]}}}
            overlay['services']['raypage']['networks'] = {'default': {'ipv4_address': str(subnet[3])}}
            env += [f'APP_ORIGIN={PUBLIC}', 'COOKIE_SECURE=true',
                    f'APP_LOCAL_ORIGIN={self.local}', f'APP_LOCAL_NETWORK={lan}']
        if self.tunnel:
            self.origin = PUBLIC
            self.files += list(raypage_tunnel.FILES)
            config = raypage_tunnel.site_config(scheduled_backup.Docker(), PUBLIC, self.local, lan, 10001, 10001)
            (path / raypage_tunnel.SITE).write_text(json.dumps(config))
            (path / raypage_tunnel.TOKEN).write_text('fictional')
            # No Cloudflare connection. Reach the app from the real private connector network.
            overlay['services']['cloudflared'] = {
                'image': image, 'command': [],
                'entrypoint': ['sh', '-c', 'cd /tmp && touch ready && exec python -m http.server 2000'],
                'tmpfs': ['/tmp:size=1m,mode=1777'], 'healthcheck': {'disable': True}}
            overlay.setdefault('networks', {})['tunnel_egress'] = {'internal': True}
        (path / '.env').write_text('\n'.join(env) + '\n')
        (path / 'test.json').write_text(json.dumps(overlay))
        (path / 'private.yaml').write_text('services:\n  raypage:\n    ports: !reset []\n')
        self.files += ['test.json', 'private.yaml']
        self.preserved = {f: (path / f).read_bytes() for f in self.files}
        if self.tunnel:
            self.preserved[raypage_tunnel.TOKEN] = b'fictional'
        if self.inbox:
            self.preserved['inboxes/.inboxes.json'] = (path / 'inboxes/.inboxes.json').read_bytes()

    def compose(self, *args, **kwargs):
        files = [arg for file in self.files for arg in ('-f', file)]
        return docker('compose', '-p', self.name, *files, *args, cwd=self.root, **kwargs)

    def cli(self, *args):
        return run('sh', 'raypage', *args, cwd=self.root)

    def start(self):
        if self.external:
            self.compose('create', '--no-build', 'raypage')
            docker('run', '-d', '--name', self.name + '-db', '--network', self.name + '_default',
                   '--network-alias', 'external-db', '-e', 'POSTGRES_USER=raypage',
                   '-e', 'POSTGRES_PASSWORD=fixture', '--health-cmd', 'pg_isready -U raypage',
                   '--health-interval', '2s', PG)
            scheduled_backup.Docker().healthy(self.name + '-db')
        self.compose('up', '-d', '--no-build', '--wait', '--wait-timeout', '120')
        if self.image != MINIMUM:
            self.cli('adopt', '--project', self.name)

    def probe(self, expected='', password=PASSWORD):
        def check(origin, *command):
            return docker(*command, 'python', '-', 'check' if expected else 'seed',
                          origin, password, expected, *(['--inbox'] if self.inbox else []),
                          data=PROBE)
        if self.tunnel:
            result = check(self.origin, 'exec', '-i', self.compose('ps', '-q', 'cloudflared'))
        else:
            result = check(self.origin, 'exec', '-i', self.compose('ps', '-q', 'raypage'))
        if self.lan and expected:
            check(self.local, 'run', '--rm', '-i', '--network', self.name + '_default', self.image)
        return result

    def upgrade(self, target):
        image = target['image']
        run(sys.executable, '-I', HERE / 'driver.py', json.dumps(target), *self.files, cwd=self.root, timeout=1800)
        if self.image == MINIMUM:
            copy_from(image, '/app/host/.', self.root / 'new-host')
            shutil.copytree(self.root / 'new-host/scripts', self.root / 'scripts', dirs_exist_ok=True)
            shutil.copy(self.root / 'new-host/raypage', self.root)
            self.cli('adopt', '--project', self.name)
            run(sys.executable, '-I', HERE / 'driver.py', 'refresh', cwd=self.root)
        self.image = image
        for file, data in self.preserved.items():
            assert (self.root / file).read_bytes() == data, file
        diagnosis = self.cli('doctor')
        assert 'Host files match' in diagnosis, diagnosis
        if self.tunnel:
            assert self.cli('tunnel', 'status').endswith(': ready')
        records = list((self.root / '.work/update-backups').glob(f'*to-{target["version"]}-*.json'))
        assert len(records) == 1
        journal = json.loads(records[0].read_text())
        assert journal['phase'] == 'complete' and journal['backup_verified']
        backup = Path(journal['backup'])
        assert hashlib.sha256(backup.read_bytes()).hexdigest() == journal['backup_sha256']
        return backup

    def scheduled(self):
        run(sys.executable, 'scripts/scheduled_backup.py', 'run', '--container', self.compose('ps', '-q', 'raypage'),
            '--destination', self.root / 'scheduled', cwd=self.root)
        status = json.loads((self.root / 'scheduled/status.json').read_text())
        assert not status.get('error') and status['last_success']
        assert status['backups'][-1]['image'] == docker('image', 'inspect', self.image, '--format', '{{.Id}}')
        return self.root / 'scheduled' / status['backups'][-1]['name']

    def close(self):
        if self.external:
            subprocess.run(['docker', 'rm', '-fv', self.name + '-db'], check=False)
        self.compose('down', '-v', '--timeout', '3')
        for record in (self.root / '.work/update-backups').glob('before-update*.json'):
            journal = json.loads(record.read_text())
            tag = journal['old_image_tag']
            if tag.startswith('raypage-before-update:') and docker('image', 'ls', '-q', tag):
                docker('image', 'rm', tag)


@contextmanager
def project(image, profile):
    with tempfile.TemporaryDirectory(prefix='rp-upgrade-') as tmp:
        site = Project(Path(tmp).resolve() / 'install', image, profile)
        try:
            yield site
        except BaseException:
            try:
                print(site.compose('logs', '--tail', '30'), file=sys.stderr)
            except Exception:
                pass
            raise
        finally:
            site.close()


def restore(image, backup, expected, password):
    with project(image, 'standard') as restored:
        restored.compose('up', '-d', '--wait', 'postgres')
        restored.compose('run', '--rm', '-T', '--no-deps', '-v', f'{backup}:/snapshot.zip:ro',
                         'raypage', 'python', 'scripts/backup.py', 'restore', '--input', '/snapshot.zip',
                         '--data-dir', '/app/data')
        restored.start()
        restored.probe(expected, password)


def check_previous_updater(image, manifest):
    """Feed the complete new manifest to the previous release, replacing only its HTTP transport."""
    code = """
import json, sys
from scripts import release_info
manifest = json.load(sys.stdin)
def response(url, **kwargs):
    if url.endswith('/releases/latest'):
        return {'tag_name': 'v' + manifest['version'], 'assets': [{'name': release_info.ASSET}]}
    return manifest
release_info.read_json = response
release = release_info.fetch_release()
assert release['image'] == manifest['image'] and release['version'] == manifest['version']
"""
    docker('run', '--rm', '--network', 'none', '-i', image, 'python', '-c', code, data=json.dumps(manifest))


def rehearse_repair(site, candidate, *, legacy=False):
    """Use the actual Docker image and installation. The local candidate has no release signature yet."""
    before = site.compose('ps', '-q', 'raypage')
    original = {name: (site.root / name).read_bytes() for name in
                (*site.files, '.env', '.token', '.raypage/deployment.json', *site.preserved)}
    (site.root / 'scripts/update.py').unlink()
    (site.root / 'scripts/raypage.py').write_text('invalid syntax!')
    if legacy:
        (site.root / 'raypage').unlink()
    else:
        assert 'Restore Raypage' in site.cli('repair', '--help')
    release = dict(candidate, host_sha256=repair.command_hashes(ROOT))
    real_call = repair.call

    def local_call(*args, **kwargs):
        if args == ('docker', 'pull', candidate['image']):
            return ''
        return real_call(*args, **kwargs)

    with patch.object(repair, 'signed_release', return_value=release), patch.object(repair, 'call', local_call):
        assert repair.repair(site.root, check=False, yes=True) == 0
        assert repair.repair(site.root, check=True, yes=False) == 0
    assert before == site.compose('ps', '-q', 'raypage')
    assert all((site.root / name).read_bytes() == data for name, data in original.items())
    diagnosis = site.cli('doctor')
    assert 'Host files match' in diagnosis or legacy
    print('Verified repair with unchanged deployment and configuration', flush=True)


def exercise(profile, baseline, candidate, following):
    print(f'Starting {profile}', flush=True)
    source = {'minimum': MINIMUM, 'regression': BROKEN}.get(profile, baseline)
    if profile == 'regression':
        with project(BROKEN, profile) as old:
            old.start()
            expected = old.probe()
            rehearse_repair(old, candidate, legacy=True)
            assert 'owner@example.test' in old.cli('accounts', 'list')
            old.probe(expected)
            print('Verified command bootstrap on 0.2.13 with the tunnel enabled', flush=True)
    with project(source, profile) as site:
        site.start()
        expected = site.probe()
        if profile == 'regression':
            before = site.compose('ps', '-q', 'raypage')
            run(sys.executable, '-I', HERE / 'driver.py', json.dumps(candidate), 'reproduce', cwd=site.root)
            assert site.compose('ps', '-q', 'raypage') == before
            assert not list((site.root / '.work/update-backups').glob('before-update*'))
            copy_from(BASE, '/app/host/scripts/scheduled_backup.py', site.root / 'scripts/scheduled_backup.py')
            assert 'owner@example.test' in site.cli('accounts', 'list')
            print('Reproduced 0.2.13 rejection and verified one-file recovery', flush=True)
        backup = site.upgrade(candidate)
        if profile == 'combined':
            rehearse_repair(site, candidate)
        site.probe(expected)
        restore(candidate['image'], backup, expected, PASSWORD)
        assert 'owner@example.test' in site.cli('accounts', 'list')
        reset_password(site.root)
        site.probe(expected, REPLACEMENT)
        scheduled = site.scheduled()
        restore(candidate['image'], scheduled, expected, REPLACEMENT)
        site.upgrade(following)
        site.probe(expected, REPLACEMENT)
        site.scheduled()
        print(f'Passed {profile}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', default=BASE)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('image')
    parser.add_argument('profiles', choices=PROFILES, nargs='+')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Assertions must be enabled')
    # Never inherit application secrets or a production Compose project.
    for key in list(os.environ):
        if key not in {'PATH', 'HOME', 'USER', 'TMPDIR', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_CONFIG', 'LANG'}:
            del os.environ[key]
    scheduled_backup.Docker().require_local()
    if not re.fullmatch(re.escape(REGISTRY) + r'@sha256:[0-9a-f]{64}', args.baseline):
        parser.error('Expected an official release digest')
    images = {args.baseline, PG}
    if 'regression' in args.profiles:
        images.update((BASE, BROKEN))
    if 'minimum' in args.profiles:
        images.add(MINIMUM)
    for image in sorted(images):
        if not docker('image', 'ls', '-q', image):
            docker('pull', image, timeout=600)
    with ExitStack() as stack:
        candidate = args.image
        previous = version_tuple(metadata(args.baseline)['version'])
        version = version_tuple(metadata(candidate)['version'])
        if version == previous and not args.manifest and '@' not in candidate:
            candidate = successor(candidate, stack)
        assert version_tuple(metadata(candidate)['version']) > previous, 'Candidate must be newer than the baseline'
        release = metadata(candidate)
        if args.manifest:
            manifest = json.loads(args.manifest.read_text())
            release = validate_manifest(manifest, release['version'])
            assert manifest['host_sha256'] == repair.command_hashes(ROOT)
            check_previous_updater(args.baseline, manifest)
            assert release['image'] == candidate
            release['url'] = f"{SOURCE}/releases/tag/v{release['version']}"
        following = metadata(successor(candidate, stack))
        for profile in args.profiles:
            exercise(profile, args.baseline, release, following)


if __name__ == '__main__':
    main()
