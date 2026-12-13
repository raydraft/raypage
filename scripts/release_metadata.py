"""Create the last publication artifact, after the release image has been pushed."""
import argparse
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import __version__
from backend.storage.schema import SCHEMA_VERSION
from scripts.repair import command_hashes
from scripts.release_info import REGISTRY, validate_manifest, version_tuple


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--digest')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    version = args.tag.removeprefix('v')
    version_tuple(version)
    if args.tag != 'v' + __version__ or not re.fullmatch('[0-9a-f]{40}', args.revision):
        parser.error('Release tag, source version and revision must match.')
    if not args.output:
        return  # Pre-publication version validation.
    value = validate_manifest({'format': 1, 'version': version, 'revision': args.revision,
                               'image': REGISTRY + '@' + (args.digest or ''), 'minimum_version': '0.1.1',
                               'schema_version': SCHEMA_VERSION}, version)
    value['host_sha256'] = command_hashes(Path(__file__).resolve().parents[1])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as handle:
        json.dump(value, handle, indent=2)
        handle.write('\n')


if __name__ == '__main__':
    main()
