"""Incoming folders of a Docker Compose installation, used by `raypage inbox`.

One parent folder is mounted read-only. Each incoming folder is a subfolder with its own entry in the registry
inside that parent, and optionally its own Samba share and login, so one scanner login cannot read another folder.
"""
from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import subprocess
import sys
import tempfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import update
from scripts.scheduled_backup import BackupError, protect_restart, write_json

TARGET = '/inboxes'
REGISTRY = '.inboxes.json'
OVERLAY = 'compose.inboxes.yaml'
VARIABLE = 'INBOX_ROOT_HOST_PATH'
SMB_CONF = Path('/etc/samba/smb.conf')
NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,23}')
ACCOUNT = re.compile(r'[a-z_][a-z0-9_-]{0,30}')
BLOCK = re.compile(r'^# BEGIN raypage inbox (\S+) \(user (\S+)\)\n.*?^# END raypage inbox \1\n', re.M | re.S)
SHARES = ('smb', 'none')
SAMBA_TOOLS = ('smbpasswd', 'pdbedit', 'testparm', 'useradd')


def tool(*arguments, input=None):
    try:
        return subprocess.run(arguments, input=input, check=True, capture_output=True, text=True, timeout=60).stdout
    except (subprocess.SubprocessError, OSError):
        raise BackupError(f'{arguments[0]} failed; nothing further was changed.') from None


def mounted_root(installation):
    """Host directory mounted as the parent of all incoming folders, or None before the first folder."""
    service = installation.compose.config()['services']['raypage']
    for mount in service.get('volumes', []):
        if mount.get('type') == 'bind' and mount.get('target') == TARGET:
            if service.get('environment', {}).get('INBOX_CONFIG_FILE') != f'{TARGET}/{REGISTRY}':
                raise BackupError(f'{TARGET} is mounted, but INBOX_CONFIG_FILE does not point to {TARGET}/{REGISTRY}.')
            return Path(mount['source'])
    return None


def earlier_entries(installation):
    """Folders configured by hand before this command was used; they keep their own mounts and stay assigned."""
    service = installation.compose.config()['services']['raypage']
    target = service.get('environment', {}).get('INBOX_CONFIG_FILE') or ''
    if not target:
        return {}
    for mount in service.get('volumes', []):
        inside = mount.get('target', '').rstrip('/')
        if mount.get('type') != 'bind' or not (target == inside or target.startswith(inside + '/')):
            continue
        try:
            value = json.loads(Path(mount['source'] + target[len(inside):]).read_text())
            if isinstance(value, dict):
                return value
        except (OSError, ValueError):
            pass
        break
    raise BackupError('The existing incoming-folder configuration (INBOX_CONFIG_FILE) could not be read on this host; '
                      'nothing was changed.')


def read_registry(root):
    path = root / REGISTRY
    if path.is_symlink():
        raise BackupError(f'{path} must not be a symlink.')
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except PermissionError:
        from scripts.raypage import COMMAND
        raise BackupError(f'The list of incoming folders is private to root. Run: sudo {COMMAND} inbox list') from None
    except (OSError, ValueError):
        raise BackupError(f'{path} cannot be read; fix or restore it before changing incoming folders.') from None


def write_registry(installation, root, entries):
    """Atomic within the mounted directory, so the running application never reads a partial file."""
    path = root / REGISTRY
    if path.is_symlink():
        raise BackupError(f'{path} must not be a symlink.')
    write_json(path, entries)
    if os.geteuid() == 0:
        # Labels, container paths and owner emails: readable for the application only.
        from scripts.raypage import image_user
        os.chown(path, 0, image_user(installation.docker, installation.compose.container())[1])
        os.chmod(path, 0o640)
    else:
        os.chmod(path, 0o644)


def enable(installation, root, *, out=print):
    """Mount the parent folder once. This is the only step that restarts Raypage."""
    from scripts.raypage import COMMAND, maintenance_running
    compose, docker, project = installation.compose, installation.docker, installation.project
    docker.require_local()
    if not (project / OVERLAY).is_file():
        raise BackupError(f'{OVERLAY} is missing in {project}. Copy the current host files of your release '
                          f'({OVERLAY}, raypage, scripts/) into the installation first; see docs/UPDATES.md.')
    if (not root.is_absolute() or root != Path(os.path.abspath(root)) or str(root) != str(root).strip()
            or any(character in str(root) for character in '\'",%$\n')):
        raise BackupError('Choose an absolute folder path without quotes, commas, percent or dollar signs.')
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise BackupError(f'{root} must be a real directory.')
    if maintenance_running(installation, compose.container()):
        raise BackupError('A backup or update is using this installation; try again when it has finished.')
    entries = earlier_entries(installation)
    root.mkdir(parents=True, mode=0o755, exist_ok=True)
    os.chmod(root, 0o755)
    if not (root / REGISTRY).exists():
        write_registry(installation, root, entries)

    settings, arguments = dict(installation.settings), list(compose.args)
    environment = compose.env_file.read_bytes()
    out('Mounting the parent folder for incoming folders. Raypage restarts once; further folders need no restart.')

    def start():
        with protect_restart():
            compose.call('up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--force-recreate', 'raypage', timeout=180)
            docker.healthy(compose.container()['Id'], timeout=300)
    try:
        update.write_environment(compose.env_file, environment + (b'' if environment.endswith(b'\n') else b'\n')
                                 + f"# Added by raypage inbox\n{VARIABLE}='{root}'\n".encode())
        if OVERLAY not in installation.settings['compose_files']:
            installation.settings['compose_files'] = [*installation.settings['compose_files'], OVERLAY]
            compose.args += ['-f', str(project / OVERLAY)]
        if mounted_root(installation) != root:
            raise BackupError(f'{OVERLAY} did not take effect; check the Compose files of this installation.')
        installation.save()
        start()
    except BaseException:
        update.write_environment(compose.env_file, environment)
        installation.settings.clear()
        installation.settings.update(settings)
        compose.args[:] = arguments
        installation.save()
        try:
            start()
        except BackupError:
            raise BackupError(f'Raypage did not start with the incoming-folder mount, and not without it either. '
                              f'The previous configuration is restored; inspect it with: {COMMAND} logs') from None
        raise


def shares(text):
    return {match[1]: match[2] for match in BLOCK.finditer(text)}


def share_block(name, user, path):
    return (f'# BEGIN raypage inbox {name} (user {user})\n[{name}]\n   comment = Raypage incoming folder\n'
            f'   path = {path}\n   valid users = {user}\n   read only = no\n   guest ok = no\n'
            '   create mask = 0640\n   force create mode = 0640\n   directory mask = 2750\n'
            f'# END raypage inbox {name}\n')


def without_share(text, name):
    return BLOCK.sub(lambda match: '' if match[1] == name else match[0], text)


def install_samba_configuration(text, *, conf, run, out):
    """Validated by Samba before it replaces the active file; the first original is kept beside it."""
    backup = conf.with_name(conf.name + '.before-raypage')
    if not backup.exists():
        shutil.copy2(conf, backup)
    original = conf.stat()
    descriptor, temporary = tempfile.mkstemp(prefix='.raypage-smb-', dir=conf.parent)
    try:
        with os.fdopen(descriptor, 'w') as handle:
            os.fchmod(handle.fileno(), original.st_mode & 0o777)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            run('testparm', '-s', temporary)
        except BackupError:
            raise BackupError(f'Samba rejected the new configuration; {conf} is unchanged.') from None
        os.replace(temporary, conf)
    finally:
        Path(temporary).unlink(missing_ok=True)
    try:
        run('smbcontrol', 'smbd', 'reload-config')
    except BackupError:
        out('Attention: Samba could not be told to reload. Run: sudo systemctl reload smbd')


def require_samba(conf, system, action):
    from scripts.raypage import COMMAND
    if not system.startswith('linux'):
        raise BackupError('Network shares are managed on Linux hosts only. Pass --share none and share the folder yourself.')
    missing = [name for name in SAMBA_TOOLS if not shutil.which(name)]
    if missing or not conf.is_file():
        raise BackupError('Samba is not installed on this host (for example: sudo apt install samba). '
                          'Install it, or pass --share none to register the folder without a network share.')
    if os.geteuid() != 0:
        raise BackupError(f'Changing network shares and their logins needs root. Run: sudo {COMMAND} inbox {action}')


def read_password(secret, user):
    secret = secret or (getpass.getpass if sys.stdin.isatty() else None)
    if not secret:
        raise BackupError('Entering the share password needs an interactive terminal; it is never accepted as an argument.')
    for _ in range(3):
        value = secret(f'New password for the network login {user} (input hidden): ')
        if len(value) < 8 or '\n' in value or '\r' in value:
            print('Use at least 8 characters.')
        elif secret('Repeat the password: ') != value:
            print('The two entries differ; please try again.')
        else:
            return value
    raise BackupError('No password was set; nothing was changed.')


def samba_login_exists(user, run):
    try:
        run('pdbedit', '-L', '-u', user)
        return True
    except BackupError:
        return False


def closed_directory(root):
    return next((directory for directory in (root, *root.parents)
                 if directory.exists() and not directory.stat().st_mode & 0o001), None)


def address():
    from scripts.raypage_setup import detect_address
    return detect_address() or socket.gethostname()


def valid_owner(value):
    return '@' in value and not any(character.isspace() for character in value)


def add(installation, name=None, *, owner=None, label=None, user=None, root=None, share=None, ask=None, secret=None,
        out=print, run=tool, conf=SMB_CONF, system=sys.platform):
    """Options win; whatever is missing is asked for in a terminal."""
    from scripts.raypage import COMMAND, image_user
    from scripts.raypage_setup import Answers
    answers = Answers({'name': name, 'owner': owner and owner.strip(), 'label': label and label.strip(), 'share': share},
                      ask, secret)
    name = answers.get('name', 'Folder name, such as accounting', None, lambda value: bool(NAME.fullmatch(value)), 'a NAME',
                       'Choose a folder name of up to 24 lowercase letters, digits and hyphens, such as accounting.')
    owner = answers.get('owner', 'Email of the Raypage account that owns the target workspace', None, valid_owner,
                        '--owner', 'Type the email address that account signs in with.').lower()
    label = answers.get('label', 'Name shown in Raypage', name, lambda value: 0 < len(value) <= 100, '--label',
                        'Use at most 100 characters.')
    if answers.ask and 'share' not in answers.options:
        out('How do scanners and computers reach the folder?')
        out('  smb   a network share with its own login and password for this folder')
        out('  none  no network share; you provide access to the folder yourself')
    share = answers.get('share', 'Network share (smb or none)', 'smb', lambda value: value in SHARES, '--share',
                        'Type smb or none.') == 'smb'
    user = user or f'scan-{name}'
    if not ACCOUNT.fullmatch(user):
        raise BackupError('The login given with --user must be a lowercase Linux account name.')
    if share:
        require_samba(conf, system, f'add {name} --owner {owner}')
        text = conf.read_text()
        existing = shares(text)
        taken = {section.strip().casefold() for section in re.findall(r'^\s*\[([^\]\n]+)\]', text, re.M)}
        if name not in existing and name in taken:
            raise BackupError(f'A network share named {name} already exists on this host; choose another folder name.')
        if user in (existing.get(other) for other in existing if other != name):
            raise BackupError(f'The login {user} already belongs to another incoming folder; each folder needs its own.')

    current = mounted_root(installation)
    if current and root and Path(root).resolve() != current:
        raise BackupError(f'Incoming folders of this installation live in {current}; --root cannot move them.')
    if not current:
        current = Path(root).resolve() if root else installation.project / 'inboxes'
    elif not current.is_dir():
        raise BackupError(f'The parent folder {current} is missing on this host.')
    entries = read_registry(current) if (current / REGISTRY).exists() else earlier_entries(installation)
    if name in entries:
        raise BackupError(f'An incoming folder {name} is already registered. See: {COMMAND} inbox list')
    if len(entries) >= 50:
        raise BackupError('Raypage supports at most 50 incoming folders.')
    if share:
        blocked = closed_directory(current)
        if blocked:
            raise BackupError(f'{blocked} cannot be entered by other accounts, so a network login could not reach '
                              'its folder. Choose another parent with --root, for example --root /srv/raypage-inboxes.')
        password = None if samba_login_exists(user, run) else read_password(answers.secret, user)

    if mounted_root(installation) is None:
        enable(installation, current, out=out)
    folder = current / name
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise BackupError(f'{folder} must be a real directory.')
    if share:
        try:
            account = pwd.getpwnam(user)
            out(f'Using the existing local account {user}.')
        except KeyError:
            shell = next((path for path in ('/usr/sbin/nologin', '/sbin/nologin') if Path(path).exists()), '/bin/false')
            run('useradd', '--system', '--no-create-home', '--home-dir', '/nonexistent', '--shell', shell, '--user-group', user)
            account = pwd.getpwnam(user)
        folder.mkdir(mode=0o750, exist_ok=True)
        # Only this login writes; the application reads through its group. Other accounts have no access.
        os.chown(folder, account.pw_uid, image_user(installation.docker, installation.compose.container())[1])
        os.chmod(folder, 0o2750)
        if password is None:
            out(f'The network login {user} already exists and keeps its password.')
        else:
            run('smbpasswd', '-s', '-a', user, input=f'{password}\n{password}\n')
        install_samba_configuration(without_share(text, name).rstrip('\n') + '\n\n' + share_block(name, user, folder),
                                    conf=conf, run=run, out=out)
    else:
        folder.mkdir(mode=0o755, exist_ok=True)
        if os.geteuid() == 0 and not any(folder.iterdir()):
            owner_of = installation.project.stat()
            os.chown(folder, owner_of.st_uid, owner_of.st_gid)
    entries[name] = {'label': label, 'path': f'{TARGET}/{name}', 'owner_email': owner}
    write_registry(installation, current, entries)

    out(f'Incoming folder {name} is ready: {folder}')
    if share:
        host = address()
        out(f'Network share: \\\\{host}\\{name}   (macOS and most scanners: smb://{host}/{name})')
        out(f'Login: {user}, with the password you chose. Change it with: sudo {COMMAND} inbox password {name}')
    else:
        out('No network share was created. The Raypage container must be able to read files placed there.')
    out(f'Next: sign in to Raypage as {owner}, open the target workspace, then workspace management, and assign '
        f'the incoming folder "{label}". It appears there within a minute.')


def managed(installation):
    from scripts.raypage import COMMAND
    root = mounted_root(installation)
    if not root:
        raise BackupError(f'No incoming folders are managed by this command yet. Add one with: {COMMAND} inbox add NAME')
    return root, read_registry(root)


def listing(installation, *, out=print, conf=SMB_CONF):
    root, entries = managed(installation)
    try:
        logins = shares(conf.read_text())
    except OSError:
        logins = {}
    out(f'Parent folder: {root}')
    for name, entry in entries.items():
        path = str(entry.get('path', ''))
        location = root / name if path == f'{TARGET}/{name}' else f'{path} in the container (configured by hand)'
        login = f'network login {logins[name]}' if name in logins else 'no network share from this command'
        out(f'{name}: "{entry.get("label", name)}" for {entry.get("owner_email")}, {location}, {login}')
    if not entries:
        out('No incoming folders are registered.')


def set_password(installation, name, *, secret=None, out=print, run=tool, conf=SMB_CONF, system=sys.platform):
    require_samba(conf, system, f'password {name}')
    user = shares(conf.read_text()).get(name)
    if not user:
        raise BackupError(f'{name} has no network share created by this command.')
    password = read_password(secret, user)
    run('smbpasswd', '-s', '-a', user, input=f'{password}\n{password}\n')
    out(f'The password of the network login {user} was changed. Update it on the scanner or computer that uses it.')


def remove(installation, name, *, out=print, run=tool, conf=SMB_CONF, system=sys.platform):
    """Stops imports and network access. Files, the folder and documents already in Raypage stay."""
    root, entries = managed(installation)
    try:
        text = conf.read_text()
    except OSError:
        text = ''
    user = shares(text).get(name)
    if name not in entries and not user:
        raise BackupError(f'There is no incoming folder {name}.')
    if user:
        require_samba(conf, system, f'remove {name}')
    if name in entries:
        if entries[name].get('path') != f'{TARGET}/{name}':
            raise BackupError(f'{name} was configured by hand and has its own mount; remove it from {root / REGISTRY} '
                              'and your Compose file yourself.')
        del entries[name]
        write_registry(installation, root, entries)
    if user:
        install_samba_configuration(without_share(text, name), conf=conf, run=run, out=out)
        try:
            run('smbpasswd', '-x', user)
        except BackupError:
            out(f'Attention: the network login {user} could not be deleted. Run: sudo smbpasswd -x {user}')
    out(f'Incoming folder {name} is no longer imported' + (' or shared.' if user else '.'))
    out(f'Kept: the files in {root / name}, the documents already in Raypage'
        + (f' and the local account {user} (remove it with: sudo userdel {user}).' if user else '.'))
