"""Resolve a ready public release before CI builds any synthetic successors."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.release_info import ASSET, REPOSITORY, VERSION, validate_manifest, version_tuple


def baseline(exclude):
    releases = json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPOSITORY}/releases?per_page=30']))
    tags = [r['tag_name'] for r in releases if not r['draft'] and not r['prerelease']
            and r['tag_name'] != exclude and r['tag_name'].startswith('v') and VERSION.fullmatch(r['tag_name'][1:])
            and any(asset['name'] == ASSET for asset in r['assets'])]
    if exclude:
        tags = [tag for tag in tags if version_tuple(tag[1:]) < version_tuple(exclude[1:])]
    if not tags:
        raise RuntimeError('No previous stable release with update metadata found')
    tag = max(tags, key=lambda value: version_tuple(value[1:]))
    manifest = json.loads(subprocess.check_output(['gh', 'release', 'download', tag, '--repo', REPOSITORY,
                                                  '--pattern', ASSET, '--output', '-']))
    return validate_manifest(manifest, tag[1:])['image']


if __name__ == '__main__':
    print(baseline(sys.argv[1]))
