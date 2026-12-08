"""Public release metadata shared by the app and the dependency-free host updater."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

REPOSITORY = 'raydraft/raypage'
SOURCE = 'https://github.com/' + REPOSITORY
REGISTRY = 'ghcr.io/' + REPOSITORY
ASSET = 'raypage-release.json'
VERSION = re.compile(r'(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})')


class ReleaseError(RuntimeError):
    pass


def version_tuple(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ReleaseError('Expected a stable version such as 0.2.1.')
    return tuple(map(int, value.split('.')))


class GithubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from urllib.parse import urlsplit
        parsed = urlsplit(newurl)
        if parsed.scheme != 'https' or parsed.hostname not in (
                'github.com', 'api.github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'):
            raise ReleaseError('Unexpected release download redirect.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_json(url, *, limit=1024 * 1024):
    request = urllib.request.Request(url, headers={'User-Agent': 'Raypage-release-check', 'Accept': 'application/json'})
    opener = urllib.request.build_opener(GithubRedirect())
    with opener.open(request, timeout=5) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ReleaseError('Release metadata is too large.')
    return json.loads(data)


def validate_manifest(value, expected_version):
    version_tuple(expected_version)
    try:
        if (value['format'] != 1 or value['version'] != expected_version
                or not re.fullmatch(re.escape(REGISTRY) + r'@sha256:[0-9a-f]{64}', value['image'])
                or not re.fullmatch('[0-9a-f]{40}', value['revision'])
                or type(value['schema_version']) is not int or value['schema_version'] < 1
                or version_tuple(value['minimum_version']) > version_tuple(expected_version)):
            raise ValueError()
        return {key: value[key] for key in ('format', 'version', 'image', 'revision', 'schema_version', 'minimum_version')}
    except (KeyError, TypeError, ValueError):
        raise ReleaseError('Invalid release metadata.') from None


def fetch_release(version=None):
    if version is not None:
        version_tuple(version)
    endpoint = 'latest' if version is None else 'tags/v' + version
    try:
        try:
            release = read_json(f'https://api.github.com/repos/{REPOSITORY}/releases/{endpoint}')
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and version is not None:
                raise ReleaseError('No such stable release exists.') from None
            raise
        tag = release.get('tag_name', '')
        if (release.get('draft') or release.get('prerelease') or not tag.startswith('v')
                or (version is not None and tag != 'v' + version)):
            raise ReleaseError('No matching stable release is available.')
        version_tuple(tag[1:])
        if not any(asset.get('name') == ASSET for asset in release.get('assets', [])):
            # A GitHub release exists before its image publication finishes.
            return None
        manifest = validate_manifest(read_json(f'{SOURCE}/releases/download/{tag}/{ASSET}', limit=65536), tag[1:])
        return {**manifest, 'url': f'{SOURCE}/releases/tag/{tag}',
                'instructions_url': f'{SOURCE}/blob/{tag}/docs/UPDATES.md'}
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise ReleaseError('Release check is temporarily unavailable.') from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ReleaseError('Release check is temporarily unavailable.') from None
