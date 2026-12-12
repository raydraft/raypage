"""Keep the host-side files of an installation in step with the installed release.

The release image carries them in /app/host, so they are verified together with it and always match its version.
Commands and their scripts are replaced. Configuration templates are only replaced while they are unchanged and
unused; everything the operator adapted or the installation runs with is kept and reported.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.scheduled_backup import BackupError

REFERENCE = Path('.raypage/release')
PART = re.compile(r'[A-Za-z0-9._-]+')
PRIVATE = {'.env', '.token', '.inboxes.json'}
READ = ("import json, pathlib; root = pathlib.Path('/app/host'); print(json.dumps({path.relative_to(root).as_posix(): "
        "path.read_text() for path in sorted(root.rglob('*')) if path.is_file()}))")


def released(docker, container):
    """Host files of the running release, or {} for images published before they were included."""
    try:
        value = json.loads(docker.call('exec', container, 'python', '-c', READ))
    except (BackupError, ValueError):
        return {}
    if not isinstance(value, dict) or not all(isinstance(text, str) for text in value.values()):
        return {}
    result = {}
    for name, text in value.items():
        parts = PurePosixPath(name).parts
        if (parts and (len(parts) == 1 or (len(parts) == 2 and parts[0] == 'scripts')) and name not in PRIVATE
                and all(PART.fullmatch(part) and part not in ('.', '..') for part in parts)):
            result[name] = text
    return result


def command_file(name):
    return name == 'raypage' or name.startswith('scripts/')


def write(project, name, text):
    target = project / name
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.raypage-host-', dir=target.parent)
    try:
        with os.fdopen(descriptor, 'w') as handle:
            os.fchmod(handle.fileno(), 0o755 if name == 'raypage' else 0o644)
            if os.geteuid() == 0:
                owner = project.stat()
                os.fchown(handle.fileno(), owner.st_uid, owner.st_gid)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read(path):
    try:
        return None if path.is_symlink() else path.read_text()
    except (OSError, ValueError):
        return None


def sync(installation, *, apply=True, out=print):
    """Returns the names that were (or with apply=False would be) replaced, or None without released host files."""
    project = installation.project
    files = released(installation.docker, installation.compose.container()['Id'])
    if not files:
        return None
    in_use = {'compose.yaml'} | {name for name in files
                                 if any(installation.path(item) == project / name
                                        for item in installation.settings['compose_files'])}
    replaced, kept = [], []
    for name, text in files.items():
        target = project / name
        if target.is_symlink() or target.is_dir():
            kept.append((name, 'it is not a regular file'))
            continue
        current, previous = read(target), read(project / REFERENCE / name)
        if current == text:
            continue
        if command_file(name) or current is None or (current == previous and name not in in_use):
            replaced.append(name)
            if apply:
                write(project, name, text)
        elif previous != text:  # Reported once per released change, not on every update.
            kept.append((name, 'this installation runs with it' if name in in_use else 'it was changed on this host'))
    if apply:
        for name, text in files.items():
            if read(project / REFERENCE / name) != text:
                write(project, str(REFERENCE / name), text)
        if replaced:
            out('Host files now match this release: ' + ', '.join(replaced))
        for name, reason in kept:
            out(f'{name} differs from this release and was kept, because {reason}. '
                f'Compare it with the released file: diff {name} {REFERENCE / name} (see docs/UPDATES.md#host-files)')
    return replaced
