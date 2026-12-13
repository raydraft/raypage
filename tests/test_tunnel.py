"""Offline checks for the optional connector. No external tunnel is opened."""
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from scripts import raypage, raypage_tunnel as tunnel
from scripts.scheduled_backup import BackupError


class Docker:
    def __init__(self):
        self.calls = []
        self.ready = True

    def require_local(self):
        pass

    def call(self, *args, **kwargs):
        self.calls.append(args)
        if args[:2] == ('network', 'ls'):
            return 'used'
        if args[:2] == ('network', 'inspect'):
            return json.dumps([{'IPAM': {'Config': [{'Subnet': '10.245.0.0/16'}]}}])
        if args[0] == 'exec':
            return '1'
        if 'config' in args:
            services = {'raypage': {'environment': {}}}
            if any(arg.endswith(tunnel.SITE) for arg in args):
                services['cloudflared'] = {'networks': {'tunnel_proxy': {}, 'tunnel_egress': {}}}
            return json.dumps({'services': services})
        if args[0] == 'ps':
            return ''
        if 'ps' in args:
            return 'tunneled' if any(arg.endswith(tunnel.SITE) for arg in args) else 'app'
        if 'exec' in args and not self.ready:
            raise BackupError('unreachable')
        return ''

    def inspect(self, value):
        networks = {'example_default': {}}
        if value == 'tunneled':
            networks['example_tunnel_proxy'] = {}
        return {'Id': 'app', 'Name': '/example-raypage-1', 'State': {'Running': True},
                'Config': {'Labels': {'com.docker.compose.service': 'raypage',
                                     'com.docker.compose.project': 'example'},
                           'Healthcheck': {'Test': ['CMD', 'true']}, 'Env': ['DATABASE_URL=fictional']},
                'Mounts': [{'Destination': '/app/data', 'Type': 'volume', 'Name': 'example_archive'}],
                'NetworkSettings': {'Networks': networks}}

    def healthy(self, *args, **kwargs):
        pass


@pytest.fixture
def installation(tmp_path, monkeypatch):
    docker = Docker()
    (tmp_path / 'compose.cloudflared.yaml').write_text(Path('compose.cloudflared.yaml').read_text())
    (tmp_path / '.env').write_text('ORIGINAL=unchanged')
    files = ['compose.yaml', 'compose.inboxes.yaml']
    inst = raypage.Installation(tmp_path, docker, dict(format=1, project_name='example', env_file='.env',
                                                     compose_files=files, update_backups='backups'))
    inst.save()
    monkeypatch.setattr(raypage, 'confirm', lambda *_: True)
    monkeypatch.setattr(tunnel, 'sys', SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True)))
    monkeypatch.setattr(tunnel.os, 'geteuid', lambda: 1000)
    monkeypatch.setattr(tunnel.getpass, 'getpass', lambda *_: 'fictional' * 8)
    monkeypatch.setattr(tunnel.time, 'sleep', lambda *_: None)
    return inst


def test_tunnel_lifecycle_preserves_inboxes_and_secrets(installation, monkeypatch, capsys):
    inst = installation
    monkeypatch.setattr('builtins.input', lambda _: 'https://archive.example.org')
    monkeypatch.setattr(raypage, 'confirm', lambda prompt, _: not prompt.startswith('Keep direct'))
    tunnel.run(inst, 'setup', 'cloudflare')
    token = inst.project / tunnel.TOKEN
    assert token.stat().st_mode & 0o777 == 0o600
    assert token.read_text() not in str(inst.docker.calls)
    assert token.read_text() not in (inst.project / tunnel.SITE).read_text()
    assert token.read_text() not in capsys.readouterr().out
    original = ['compose.yaml', 'compose.inboxes.yaml']
    for action in ['status', 'disable', 'enable', 'remove']:
        tunnel.run(inst, action, None)
        files = raypage.load_settings(inst.project)['compose_files']
        assert files == (original if action in ('disable', 'remove') else original + list(tunnel.FILES))
    assert not token.exists()
    assert not (inst.project / tunnel.SITE).exists()
    assert (inst.project / '.env').read_text() == 'ORIGINAL=unchanged'


def test_unready_connector_rolls_back(installation):
    inst = installation
    (inst.project / tunnel.TOKEN).write_text('fictional')
    (inst.project / tunnel.SITE).write_text('{}')
    inst.docker.ready = False
    with pytest.raises(BackupError, match='not ready'):
        tunnel.switch(inst, True)
    assert raypage.load_settings(inst.project)['compose_files'] == ['compose.yaml', 'compose.inboxes.yaml']
    assert any('rm' in args and 'cloudflared' in args for args in inst.docker.calls)
    assert tunnel.SITE not in str(inst.compose.args)


@pytest.mark.parametrize('origin,local,cidr', [
    ('https://archive.example.org/path', '', ''), ('http://archive.example.org', '', ''),
    ('https://archive.example.org', 'http://192.168.1.1', '0.0.0.0/0'),
    ('https://archive.example.org', 'http://192.168.1.1', '10.0.0.0/8'),
])
def test_bad_addresses(origin, local, cidr):
    with pytest.raises(BackupError):
        tunnel.site_config(Docker(), origin, local, cidr, 1000, 1000)


def test_overlay_preserves_database_isolation(tmp_path):
    data = tunnel.site_config(Docker(), 'https://archive.example.org', 'http://192.168.1.100:8002',
                              '192.168.1.0/24', 1000, 1000)
    env = data['services']['raypage']['environment']
    assert env['TRUSTED_PROXIES'] == '10.246.0.2/32'
    if not shutil.which('docker'):
        pytest.skip('Compose CLI unavailable')
    for file in ('compose.yaml', 'compose.cloudflared.yaml', 'compose.inboxes.yaml'):
        shutil.copy(file, tmp_path)
    (tmp_path / '.env').write_text('INBOX_ROOT_HOST_PATH=/data/scans\nPOSTGRES_PASSWORD=fictional\n')
    (tmp_path / '.raypage').mkdir()
    (tmp_path / tunnel.SITE).write_text(json.dumps(data))
    args = ['docker', 'compose']
    for name in ['compose.yaml', 'compose.inboxes.yaml', *tunnel.FILES]:
        args.extend(['-f', name])
    config = json.loads(subprocess.check_output([*args, 'config', '--format', 'json'], cwd=tmp_path))
    services = config['services']
    assert services['raypage']['networks']['tunnel_proxy']['ipv4_address'] == '10.246.0.3'
    assert services['cloudflared']['networks']['tunnel_proxy']['ipv4_address'] == '10.246.0.2'
    assert set(services['cloudflared']['networks']) == {'tunnel_proxy', 'tunnel_egress'}
    assert set(services['raypage']['networks']) == {'default', 'tunnel_proxy'}
    assert set(services['postgres']['networks']) == {'default'}
    assert config['networks']['tunnel_proxy']['internal']
    assert config['networks']['tunnel_egress']['ipam']['config'][0]['subnet'] == '10.246.0.8/29'
    assert services['raypage']['environment']['APP_LOCAL_NETWORK'] == '192.168.1.0/24'
    assert services['raypage']['environment']['INBOX_CONFIG_FILE'] == '/inboxes/.inboxes.json'


def test_failed_setup_discards_secret_and_site(installation, monkeypatch):
    inst = installation
    monkeypatch.setattr('builtins.input', lambda _: 'https://archive.example.org')
    monkeypatch.setattr(raypage, 'confirm', lambda prompt, _: not prompt.startswith('Keep direct'))
    inst.docker.ready = False
    with pytest.raises(BackupError, match='not ready'):
        tunnel.run(inst, 'setup', 'cloudflare')
    assert not (inst.project / tunnel.TOKEN).exists()
    assert not (inst.project / tunnel.SITE).exists()
    assert (inst.project / '.env').read_text() == 'ORIGINAL=unchanged'
