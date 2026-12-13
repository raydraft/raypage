"""Optional Cloudflare connector for a registered Compose installation."""
import getpass
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

from scripts import update
from scripts.scheduled_backup import BackupError, protect_restart, write_json

TEMPLATE = 'compose.cloudflared.yaml'
SITE = '.raypage/cloudflared.json'
TOKEN = '.raypage/cloudflared.token'
FILES = (TEMPLATE, SITE)
PRIVATE = tuple(map(ipaddress.ip_network, ('192.168.0.0/16', '172.16.0.0/12', '10.0.0.0/8')))


def free_subnet(docker, lan):
    networks = docker.call('network', 'ls', '-q').split()
    used = [ipaddress.ip_network(lan)] if lan else []
    for network in json.loads(docker.call('network', 'inspect', *networks)):
        for item in network['IPAM'].get('Config') or []:
            if item.get('Subnet'):
                used.append(ipaddress.ip_network(item['Subnet'], strict=False))
    if shutil.which('ip'):
        routes = subprocess.run(['ip', '-j', '-4', 'route'], capture_output=True, text=True)
        if routes.returncode:
            raise BackupError('Cannot read host routes.')
        used.extend(ipaddress.ip_network(r['dst'], strict=False) for r in json.loads(routes.stdout)
                    if r.get('dst') and r['dst'] != 'default')
    for pool in ('10.245.0.0/16', '10.246.0.0/16', '172.30.0.0/16'):
        for subnet in ipaddress.ip_network(pool).subnets(new_prefix=28):
            if not any(subnet.overlaps(other) for other in used):
                return subnet
    raise BackupError('No free private network for the tunnel.')


def site_config(docker, origin, local, cidr, uid, gid):
    if not re.fullmatch(r'https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', origin):
        raise BackupError('Use a public HTTPS hostname without port or path.')
    if local or cidr:
        try:
            network = ipaddress.IPv4Network(cidr)
            url = urlsplit(local)
            address = ipaddress.IPv4Address(url.hostname or '')
            if (not any(network.subnet_of(n) for n in PRIVATE) or address not in network
                    or url.port in (0, 80) or local != f'http://{address}' + (f':{url.port}' if url.port else '')):
                raise ValueError()
        except ValueError:
            raise BackupError('Use a private HTTP IPv4 address and its LAN subnet in CIDR notation.') from None
    # Reserve both networks together so Docker cannot allocate the proxy pool to egress.
    subnet, egress = free_subnet(docker, cidr).subnets()
    proxy = str(subnet[2])
    return {
        'services': {
            'raypage': {'networks': {'tunnel_proxy': {'ipv4_address': str(subnet[3])}},
                        'environment': {'APP_ORIGIN': origin, 'COOKIE_SECURE': 'true',
                                        'APP_LOCAL_ORIGIN': local, 'APP_LOCAL_NETWORK': cidr,
                                        'TRUSTED_PROXIES': proxy + '/32'}},
            'cloudflared': {'user': f'{uid}:{gid}', 'networks': {'tunnel_proxy': {'ipv4_address': proxy}}},
        },
        'networks': {'tunnel_proxy': {'ipam': {'config': [{'subnet': str(subnet)}]}},
                     'tunnel_egress': {'ipam': {'config': [{'subnet': str(egress)}]}}},
    }


def setup(inst):
    from scripts.raypage import confirm
    project = inst.project
    if not (project / TEMPLATE).is_file():
        raise BackupError(f'Install {TEMPLATE} from the matching release first.')
    if any((project / f).exists() for f in (SITE, TOKEN)):
        raise BackupError('Tunnel already configured. Use tunnel enable or tunnel remove.')
    if not sys.stdin.isatty():
        raise BackupError('Tunnel setup requires an interactive terminal.')
    app = inst.compose.config()['services']['raypage']
    print('Cloudflare terminates HTTPS and can read requests and documents. The hostname may be public.')
    print('Create a dedicated Cloudflare tunnel in the dashboard. Add its route only after setup.')
    origin = input('Public HTTPS address (https://archive.example.org): ').strip().lower().rstrip('/')
    local = cidr = ''
    if confirm('Keep direct, unencrypted HTTP access on a trusted LAN?', False):
        env = app['environment']
        default = env.get('APP_LOCAL_ORIGIN') or env.get('APP_ORIGIN') or ''
        default = default if default.startswith('http://') else ''
        local = (input(f'Local HTTP address [{default}]: ').strip() or default).rstrip('/')
        cidr = input('Private LAN subnet (e.g. 192.168.1.0/24): ').strip()
        try:
            url = urlsplit(local)
            port = url.port or 80
        except ValueError:
            raise BackupError('Invalid local HTTP address.') from None
        if not any(str(p['target']) == '8000' and p.get('host_ip', '') in ('', '0.0.0.0', url.hostname)
                   and str(p.get('published')) == str(port) for p in app.get('ports', [])):
            raise BackupError('The local address must match the existing published LAN port.')
    elif app.get('ports'):
        print('The original host binding remains published. Restrict it by firewall even without LAN login.')
    rootless = 'rootless' in inst.docker.call('info', '--format', '{{json .SecurityOptions}}')
    uid, gid = (65532, 65532) if os.geteuid() == 0 else (os.geteuid(), os.getegid())
    if rootless:
        uid, gid = 0, 0
    site = site_config(inst.docker, origin, local, cidr, uid, gid)
    token = getpass.getpass('Dedicated Cloudflare tunnel token (hidden): ').strip()
    if not re.fullmatch(r'[A-Za-z0-9_+/=-]{32,8192}', token):
        raise BackupError('Enter only the tunnel token.')
    if not confirm('Restart Raypage and connect the tunnel now?', False):
        return
    path = project / TOKEN
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(token)
            if os.geteuid() == 0 and not rootless:
                os.fchown(stream.fileno(), uid, gid)
        write_json(project / SITE, site)
        os.chmod(project / SITE, 0o644)
        switch(inst, True)
    except BaseException:
        if SITE not in inst.settings['compose_files']:
            path.unlink(missing_ok=True)
            (project / SITE).unlink(missing_ok=True)
            remove_networks(inst)
        raise
    print(f'Add the route for {origin} to http://raypage:8000. Preserve the public Host header.')


def ready(inst):
    # The metrics port is private to the Compose networks.
    code = ('import urllib.request; '
            'urllib.request.urlopen("http://cloudflared:2000/ready",timeout=2).close()')
    try:
        inst.compose.call('exec', '-T', 'raypage', 'python', '-c', code, timeout=6)
        return True
    except BackupError:
        return False


def start_app(compose):
    compose.call('up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--force-recreate', 'raypage', timeout=180)
    compose.docker.healthy(compose.container()['Id'], timeout=300)


def remove_networks(inst):
    # Only remove empty networks managed by this project and this overlay.
    for name in ('tunnel_proxy', 'tunnel_egress'):
        try:
            ids = inst.docker.call('network', 'ls', '-q', '--filter',
                                   'label=com.docker.compose.project=' + inst.settings['project_name'],
                                   '--filter', 'label=com.docker.compose.network=' + name)
            for identifier in ids.split():
                inst.docker.call('network', 'rm', identifier)
        except BackupError:
            print(f'Could not remove {name}. Check for attached containers.')


def switch(inst, enable):
    from scripts.raypage import maintenance_running
    previous = inst.settings['compose_files']
    base = [f for f in previous if inst.path(f) not in {inst.project / name for name in FILES}]
    files = [*base, *FILES] if enable else base
    before = inst.compose
    info = before.container()
    if maintenance_running(inst, info):
        raise BackupError('A backup or update is in progress.')
    target = update.Compose(inst.project, before.env_file, [inst.path(f) for f in files],
                            inst.docker, name=inst.settings['project_name'])
    config = target.config()
    if enable:
        if 'cloudflared' in before.config()['services']:
            raise BackupError('The project already defines a cloudflared service.')
        if set(config['services']['cloudflared']['networks']) != {'tunnel_proxy', 'tunnel_egress'}:
            raise BackupError('Unexpected connector networks.')
        if not info.get('State', {}).get('Running'):
            raise BackupError('Start Raypage before enabling the tunnel.')
        if not (inst.project / TOKEN).is_file():
            raise BackupError('Missing tunnel token. Run tunnel setup cloudflare.')
        # Do not publish the initial operator registration form.
        code = ('from backend.config import load_settings; from backend.db import connect; '
                'c=connect(load_settings().database_url); print(int(bool(c.execute("SELECT 1 FROM users LIMIT 1").fetchone())))')
        if inst.docker.call('exec', info['Id'], 'python', '-c', code) != '1':
            raise BackupError('Create the initial account locally before enabling the tunnel.')
        target.call('pull', 'cloudflared', timeout=300)
    with protect_restart():
        try:
            if not enable:
                before.call('rm', '-s', '-f', 'cloudflared')
            start_app(target)
            if enable:
                target.call('up', '-d', '--no-deps', 'cloudflared', timeout=120)
            inst.compose = target
            if enable:
                for _ in range(15):
                    if ready(inst):
                        break
                    time.sleep(2)
                else:
                    raise BackupError('Connector is not ready. Check the token and outbound connectivity.')
            inst.settings['compose_files'] = files
            inst.save()
        except BaseException:
            inst.settings['compose_files'] = previous
            inst.compose = before
            try:
                if enable:
                    target.call('rm', '-s', '-f', 'cloudflared')
            finally:
                inst.save()
                start_app(before)
                if not enable:
                    before.call('up', '-d', '--no-deps', 'cloudflared')
            raise
    print('Tunnel enabled.' if enable else 'Tunnel disabled. Original network settings restored.')


def run(inst, action, provider):
    from scripts.raypage import confirm
    inst.docker.require_local()
    if (inst.project / '.raypage').is_symlink() or any((inst.project / f).is_symlink() for f in (*FILES, TOKEN)):
        raise BackupError('Tunnel files and their directory must not be symlinks.')
    active = any(inst.path(f) == inst.project / SITE for f in inst.settings['compose_files'])
    configured = (inst.project / SITE).is_file()
    if action == 'setup':
        if provider != 'cloudflare':
            raise BackupError('Use ./raypage tunnel setup cloudflare')
        setup(inst)
    elif action == 'status':
        print('Cloudflare tunnel: ' + ('ready' if ready(inst) else 'not ready') if active else
              'Cloudflare tunnel: disabled' if configured else 'Tunnel not configured.')
    elif action == 'remove':
        if confirm('Remove the local connector and its token? Delete the route and tunnel separately at Cloudflare.', False):
            if active:
                switch(inst, False)
            if configured:
                remove_networks(inst)
            for name in (TOKEN, SITE):
                (inst.project / name).unlink(missing_ok=True)
            print('Local tunnel configuration removed.')
    elif active == (action == 'enable'):
        print('Already enabled.' if active else 'Already disabled.')
    elif not configured:
        raise BackupError('Run ./raypage tunnel setup cloudflare first.')
    else:
        switch(inst, action == 'enable')
