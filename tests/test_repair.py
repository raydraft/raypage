"""Repair never needs a live archive, database, network or signing key in unit tests."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from scripts import repair, scheduled_backup

ROOT = Path(__file__).resolve().parents[1]
REVISION = 'c' * 40
IMAGE = repair.REGISTRY + '@sha256:' + 'b' * 64


@pytest.fixture(autouse=True)
def database_backend():
    yield


@pytest.fixture
def info():
    return {'Id': 'original', 'Name': '/fixture-raypage-1', 'Image': 'sha256:example',
            'Config': {'Env': ['DATABASE_URL=postgresql://fixture@db/test'],
                       'Labels': {'org.opencontainers.image.version': '0.2.15',
                                  'org.opencontainers.image.revision': REVISION,
                                  'com.docker.compose.service': 'raypage'}},
            'Mounts': [{'Destination': '/app/data', 'Type': 'volume', 'Name': 'fixture_archive'}]}


@pytest.fixture
def site(tmp_path):
    root = tmp_path / 'site'
    (root / '.raypage').mkdir(parents=True)
    (root / 'scripts').mkdir()
    for name in repair.COMMANDS:
        shutil.copy(ROOT / name, root / name)
    return root


@pytest.fixture
def metadata(tmp_path, monkeypatch):
    value = {'format': 1, 'revision': REVISION, 'image': IMAGE, 'version': '0.2.15',
             'host_sha256': repair.command_hashes(ROOT)}
    def download(tag, name, directory):
        assert tag == 'v0.2.15'
        target = directory / name
        target.write_text(json.dumps(value) if name == repair.MANIFEST else 'fictional bundle')
        return target
    monkeypatch.setattr(repair, 'download', download)
    return value


def test_launcher_ignores_broken_modules_and_pythonpath(site):
    marker = site / 'imported'
    for name in ('scripts/__init__.py', 'scripts/raypage.py', 'scripts/sitecustomize.py'):
        (site / name).write_text(f"open({str(marker)!r},'w').close(); raise RuntimeError()")
    (site / 'scripts/update.py').unlink()
    result = subprocess.run(['sh', str(site / 'raypage'), 'repair', '--help'], cwd=site,
                            env={**os.environ, 'PYTHONPATH': str(site / 'scripts')},
                            text=True, capture_output=True, check=True)
    assert 'Restore Raypage' in result.stdout and not marker.exists()


def test_manifest_matches_exact_released_commands(tmp_path):
    from backend import __version__
    from scripts.release_info import validate_manifest
    path = tmp_path / 'release.json'
    subprocess.run([sys.executable, 'scripts/release_metadata.py', '--tag', 'v' + __version__,
                    '--revision', REVISION, '--digest', IMAGE.split('@')[1], '--output', path], cwd=ROOT, check=True)
    value = json.loads(path.read_text())
    assert validate_manifest(value, __version__)['image'] == IMAGE
    assert value['host_sha256'] == repair.command_hashes(ROOT)
    assert all(n == 'raypage' or n.startswith('scripts/') and n.endswith('.py') for n in repair.COMMANDS)


def test_same_lock_as_existing_backup_tools(info):
    assert repair.slot(info) == scheduled_backup.reservation_name(scheduled_backup.installation_identity(info)[-1])


def test_later_release_uses_its_own_signed_commands(info):
    info['Config']['Labels']['org.opencontainers.image.version'] = '0.2.16'
    assert repair.release_version(info) == '0.2.16'


@pytest.mark.parametrize('version', ['0.2.8', '0.2.13', '0.2.14', '0.2.15'])
def test_exact_signature_policy(tmp_path, monkeypatch, info, metadata, version):
    info['Config']['Labels']['org.opencontainers.image.version'] = version
    if version != '0.2.15':
        info['Config']['Labels']['org.opencontainers.image.revision'] = 'a' * 40
    calls = []
    monkeypatch.setattr(repair, 'call', lambda *args: calls.append(args))
    assert repair.signed_release(info, tmp_path) == metadata
    args, = calls
    assert args[:3] == ('gh', 'attestation', 'verify')
    for flag, value in {'--bundle': str(tmp_path / repair.BUNDLE), '--repo': 'raydraft/raypage',
                        '--source-ref': 'refs/tags/v0.2.15', '--source-digest': REVISION,
                        '--cert-identity': 'https://github.com/raydraft/raypage/.github/workflows/publish.yml@refs/tags/v0.2.15',
                        '--cert-oidc-issuer': 'https://token.actions.githubusercontent.com',
                        '--predicate-type': 'https://github.com/raydraft/raypage/repair/v1'}.items():
        assert args[args.index(flag) + 1] == value
    assert '--deny-self-hosted-runners' in args


@pytest.mark.parametrize('failure', ['signature', 'image', 'version', 'path', 'revision', 'missing'])
def test_untrusted_release_never_reaches_docker(site, monkeypatch, info, metadata, failure):
    (site / 'scripts/update.py').unlink()
    monkeypatch.setattr(repair, 'installation', lambda _: info)
    def verify(*args, **kwargs):
        assert args[0] == 'gh'
        if failure == 'signature':
            raise repair.RepairError('invalid')
    monkeypatch.setattr(repair, 'call', verify)
    if failure == 'image':
        metadata['image'] = 'ghcr.io/other/raypage@sha256:' + 'a' * 64
    if failure == 'path':
        metadata['host_sha256']['../.env'] = 'a' * 64
    if failure == 'missing':
        del metadata['host_sha256']['raypage']
    if failure == 'version':
        metadata['version'] = '0.3.1'
    if failure == 'revision':
        metadata['revision'] = 'a' * 40
    with pytest.raises(repair.RepairError):
        repair.repair(site, check=False, yes=True)
    assert not list((site / '.raypage').iterdir()) and not (site / 'scripts/update.py').exists()


@pytest.mark.parametrize('name', ['scripts', 'scripts/update.py', 'raypage'])
def test_links_cannot_redirect_repair(site, name):
    linked = site / name
    original = linked.rename(site / 'other')
    linked.symlink_to(original)
    with pytest.raises(repair.RepairError):
        repair.differences(site, repair.command_hashes(ROOT))


def test_check_legacy_bootstrap_and_idempotence(site, info, monkeypatch, metadata):
    shutil.rmtree(site / 'scripts')
    (site / 'raypage').unlink()
    private = ['.env', '.token', '.inboxes.json', 'compose.yaml', 'compose.inboxes.yaml',
               '.raypage/cloudflared.token', '.raypage/deployment.json', '.raypage/cloudflared.json']
    for name in private:
        (site / name).write_bytes(b'local')
    info['Config']['Labels']['org.opencontainers.image.version'] = '0.2.13'
    monkeypatch.setattr(repair, 'installation', lambda _: info)
    calls = []
    def cli(*args, **kw):
        calls.append(args[:2])
        if args[:2] == ('docker', 'create'):
            assert args[-1] == IMAGE and 'none' in args
            return 'helper'
        if args[:2] == ('docker', 'cp'):
            for name in repair.COMMANDS:
                target = Path(args[-1]) / name
                target.parent.mkdir(exist_ok=True)
                shutil.copy(ROOT / name, target)
        return ''
    monkeypatch.setattr(repair, 'call', cli)
    assert repair.repair(site, check=True, yes=True) == 1
    assert calls == [('gh', 'attestation')] and not (site / 'scripts').exists()
    assert repair.repair(site, check=False, yes=True) == 0
    assert repair.command_hashes(site) == metadata['host_sha256']
    assert calls[-1] == ('docker', 'rm')
    assert all((site / name).read_bytes() == b'local' for name in private)
    assert repair.repair(site, check=False, yes=True) == 0
    assert len(list((site / '.raypage').glob('repair-*'))) == 1
    assert not (set(calls) & {('docker', c) for c in ('start', 'stop', 'exec', 'run')})


@pytest.mark.parametrize('cause', ['write', 'signal', 'tamper'])
def test_rollback_restores_existing_and_absent_files(site, monkeypatch, cause):
    damaged = site / 'scripts/__init__.py'
    missing = site / 'scripts/update.py'
    damaged.write_bytes(b'old')
    damaged.chmod(0o640)
    missing.unlink()
    hashes = repair.command_hashes(ROOT)
    changes = repair.differences(site, hashes)
    original = repair.atomic
    def interrupt(path, *args):
        original(path, *args)
        if path == missing:
            if cause == 'write':
                raise OSError('disk error')
            if cause == 'signal':
                raise KeyboardInterrupt()
            missing.write_bytes(b'wrong')
    monkeypatch.setattr(repair, 'atomic', interrupt)
    handlers = [signal.getsignal(sig) for sig in repair.SIGNALS]
    with pytest.raises(repair.RepairError, match='Restored'):
        repair.replace(site, ROOT, hashes, changes)
    assert [signal.getsignal(sig) for sig in repair.SIGNALS] == handlers
    assert damaged.read_bytes() == b'old' and damaged.stat().st_mode & 0o777 == 0o640
    assert not missing.exists()
    backup, = (site / '.raypage').glob('repair-*')
    assert (backup / 'scripts/__init__.py').read_bytes() == b'old'
    assert json.loads((backup / 'original.json').read_text())['scripts/update.py'] is None
    assert not (backup / 'verified').exists()


def test_extraction_rejects_modified_file(site, monkeypatch):
    (site / 'scripts/update.py').write_bytes(b'wrong')
    monkeypatch.setattr(repair, 'call', lambda *a: '')
    with pytest.raises(repair.RepairError, match='signed hashes'):
        repair.extract('fixture', site, repair.command_hashes(ROOT))


def test_no_takeover_of_occupied_slot(info, monkeypatch):
    calls = []
    monkeypatch.setattr(repair, 'call', lambda *args: calls.append(args[:2]) or 'other')
    with pytest.raises(repair.RepairError, match='occupied'):
        with repair.reserved(info, IMAGE):
            pytest.fail('must not acquire')
    assert calls == [('docker', 'ps')]


def test_repair_replaces_unsafe_permissions(site):
    (site / 'raypage').chmod(0o644)
    (site / 'scripts/update.py').chmod(0o666)
    hashes = repair.command_hashes(ROOT)
    changes = repair.differences(site, hashes)
    assert set(changes) == {'raypage', 'scripts/update.py'}
    repair.replace(site, ROOT, hashes, changes)
    assert (site / 'raypage').stat().st_mode & 0o777 == 0o755
    assert (site / 'scripts/update.py').stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize('ours', [False, True])
def test_interrupted_create_never_removes_someone_elses_helper(info, monkeypatch, ours):
    calls = []
    def cli(*args):
        calls.append(args)
        if args[1] == 'create':
            raise repair.RepairError('interrupted')
        return ''
    attempts = []
    def delayed(name):
        attempts.append(name)
        if len(attempts) == 1:
            raise repair.RepairError('not visible')
        create = calls[-1]
        token = create[create.index('--label') + 1].split('=')[1]
        labels = {'org.raypage.repair': token} if ours else None
        return {'Id': 'identified', 'Config': {'Labels': labels}}
    monkeypatch.setattr(repair, 'call', cli)
    monkeypatch.setattr(repair, 'inspect', delayed)
    monkeypatch.setattr(repair.time, 'sleep', lambda _: None)
    with pytest.raises(repair.RepairError, match='interrupted'):
        with repair.reserved(info, IMAGE):
            pytest.fail('must not acquire')
    assert len(attempts) == 2
    assert (('docker', 'rm', '-v', 'identified') in calls) is ours


def test_rejects_mismatched_image_before_writing(site, info, monkeypatch, metadata):
    (site / 'scripts/update.py').unlink()
    monkeypatch.setattr(repair, 'installation', lambda _: info)
    monkeypatch.setattr(repair, 'call', lambda *args, **kw: 'sha256:other')
    with pytest.raises(repair.RepairError, match='signed digest'):
        repair.repair(site, check=False, yes=True)
    assert not list((site / '.raypage').iterdir())


def test_verification_does_not_inherit_alternate_github_host_or_credentials(monkeypatch):
    monkeypatch.setenv('GH_HOST', 'alternate.example')
    monkeypatch.setenv('GH_TOKEN', 'fixture')
    monkeypatch.setenv('GITHUB_TOKEN', 'fixture')
    monkeypatch.setenv('GH_CONFIG_DIR', 'other')
    def execute(args, **kw):
        assert kw['env']['GH_HOST'] == 'github.com'
        assert not {'GH_TOKEN', 'GITHUB_TOKEN', 'GH_CONFIG_DIR'}.intersection(kw['env'])
        return subprocess.CompletedProcess(args, 0, stdout='')
    monkeypatch.setattr(subprocess, 'run', execute)
    repair.verify('path', 'bundle', 'v0.2.15', REVISION)
