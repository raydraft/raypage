import json
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

import pytest
from fastapi.testclient import TestClient
from backend import __version__

from scripts.release_manifest import release_files, dockerignore_text
from scripts.check_release import check_runtimes, check_versions


@pytest.fixture
def versioned_source(tmp_path):
    root = Path(__file__).resolve().parents[1]
    for name in ("backend/__init__.py", "pyproject.toml", "uv.lock", "frontend/package.json",
                 "frontend/package-lock.json", "Dockerfile", "CHANGELOG.md"):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, target)
    return tmp_path


def test_version_alignment_accepts_existing_version_and_unreleased_changes(versioned_source):
    changelog = versioned_source / "CHANGELOG.md"
    changelog.write_text("# Changelog\n\n## Unreleased\n\n- Pending changes.\n\n" + changelog.read_text())
    assert check_versions(versioned_source) == __version__
    assert check_versions(versioned_source, f"v{__version__}") == __version__


@pytest.mark.parametrize("name,old,new", [
    ("backend/__init__.py", f'__version__ = "{__version__}"', '__version__ = "0.0.9"'),
    ("pyproject.toml", f'version = "{__version__}"', 'version = "0.0.9"'),
    ("uv.lock", f'name = "raypage"\nversion = "{__version__}"', 'name = "raypage"\nversion = "0.0.9"'),
    ("frontend/package.json", f'  "version": "{__version__}"', '  "version": "0.0.9"'),
    ("frontend/package-lock.json", f'  "version": "{__version__}"', '  "version": "0.0.9"'),
    ("frontend/package-lock.json", f'      "version": "{__version__}"', '      "version": "0.0.9"'),
    ("Dockerfile", f'org.opencontainers.image.version="{__version__}"', 'org.opencontainers.image.version="0.0.9"'),
    ("CHANGELOG.md", f"## {__version__}\n", "## 0.0.9\n"),
])
def test_version_alignment_rejects_each_partial_bump(versioned_source, name, old, new):
    path = versioned_source / name
    original = path.read_text()
    assert old in original
    path.write_text(original.replace(old, new, 1))
    with pytest.raises(ValueError, match="Version mismatch"):
        check_versions(versioned_source)


def test_version_alignment_requires_the_project_entries_in_both_lockfiles(versioned_source):
    path = versioned_source / "frontend/package-lock.json"
    original = path.read_text()
    lock = json.loads(original)
    del lock["packages"][""]["version"]
    path.write_text(json.dumps(lock))
    with pytest.raises(ValueError, match="frontend/package-lock.json"):
        check_versions(versioned_source)
    path.write_text(original)
    path = versioned_source / "uv.lock"
    path.write_text(path.read_text().replace('name = "raypage"', 'name = "unrelated-package"'))
    with pytest.raises(ValueError, match="uv.lock"):
        check_versions(versioned_source)


@pytest.mark.parametrize("tag", ["0.0.9", "v0.0.9", "latest", ""])
def test_version_alignment_rejects_mismatched_release_tags(versioned_source, tag):
    with pytest.raises(ValueError, match=f"Release tag mismatch: expected v{__version__}"):
        check_versions(versioned_source, tag)


def test_version_alignment_requires_v_prefix_only_for_the_tag(versioned_source):
    with pytest.raises(ValueError, match="Release tag mismatch"):
        check_versions(versioned_source, __version__)
    assert check_versions(versioned_source, f"v{__version__}") == __version__


def test_version_alignment_cli_checks_metadata_without_application_dependencies(versioned_source):
    root = Path(__file__).resolve().parents[1]
    (versioned_source / "scripts").mkdir()
    for name in ("check_release.py", "release_info.py", "release_manifest.py", "__init__.py"):
        shutil.copyfile(root / "scripts" / name, versioned_source / "scripts" / name)
    # -S disables site-packages; no OCR assets, Git checkout or database are needed by the CLI.
    command = [sys.executable, "-S", str(versioned_source / "scripts/check_release.py"), "--versions-only"]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert f"Version alignment OK: {__version__}" in result.stdout
    result = subprocess.run([*command, "--tag", "v0.0.9"], capture_output=True, text=True)
    assert result.returncode == 1
    assert "Release tag mismatch" in result.stderr


@pytest.mark.parametrize("name,old,new", [
    (".python-version", "3.14.10", "3.14.2"),
    ("frontend/.nvmrc", "26.14.0", "24.11.0"),
    (".github/workflows/ci.yml", 'python-version: "3.14.10"', 'python-version: "3.14"'),
    ("Dockerfile", "uv:0.13.13", "uv:0.12.3"),
    ("Dockerfile", f'org.opencontainers.image.version="{__version__}"', 'org.opencontainers.image.version="0.0.9"'),
    ("start.sh", "--package=npm@12.2.3", "--package=npm@11.6.1"),
    ("start.sh", "--python 3.14.10", "--python 3.14.100"),
    ("CONTRIBUTING.md", "3.14.10", "3.14.2"),
])
def test_release_rejects_runtime_or_image_version_drift(tmp_path, name, old, new):
    root = Path(__file__).resolve().parents[1]
    for relative in ("pyproject.toml", "frontend/package.json", ".python-version", "frontend/.nvmrc",
                     "frontend/.npmrc", "Dockerfile", ".github/workflows/ci.yml",
                     ".github/workflows/dependencies.yml", "start.sh", "README.md", "CONTRIBUTING.md"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, target)
    py = tomllib.loads((tmp_path / "pyproject.toml").read_text())
    js = json.loads((tmp_path / "frontend/package.json").read_text())
    check_runtimes(tmp_path, py, js)
    target = tmp_path / name
    assert old in target.read_text()
    target.write_text(target.read_text().replace(old, new))
    with pytest.raises(ValueError):
        check_runtimes(tmp_path, py, js)


def test_license_is_public_and_source_download_is_removed(app):
    with TestClient(app, base_url="http://localhost") as client:
        license_response = client.get("/api/license")
        assert license_response.status_code == 200
        assert "GNU AFFERO GENERAL PUBLIC LICENSE" in license_response.text
        response = client.get("/api/source")
        assert response.status_code == 404
        assert "content-disposition" not in response.headers


@pytest.mark.parametrize("name", ["../secret", "/secret", ".token", ".env.local", "data/file.pdf", "private.sqlite3", ".Token", ".ENV", "Data/file.pdf", "private.DB", "nested/.token.example", ".inboxes.json", ".INBOXES.json", "nested/.inboxes.example.json"])
def test_manifest_rejects_private_or_escaping_paths(tmp_path, name):
    (tmp_path / "release-files.txt").write_text(name + "\n")
    with pytest.raises(ValueError):
        release_files(tmp_path)


def test_manifest_never_follows_symlinks_and_ignores_unlisted_secrets(tmp_path):
    secret = tmp_path / ".token"
    secret.write_text("private-test-sentinel")
    (tmp_path / "safe.txt").write_text("public")
    (tmp_path / "release-files.txt").write_text("safe.txt\n")
    assert release_files(tmp_path) == ["safe.txt"]
    assert dockerignore_text(tmp_path).splitlines() == [
        "# Generated from release-files.txt. See docs/RELEASING.md.", "**", "!safe.txt",
    ]
    (tmp_path / "safe.txt").unlink()
    (tmp_path / "safe.txt").symlink_to(secret)
    with pytest.raises(ValueError, match="Symlink"):
        release_files(tmp_path)
    (tmp_path / "release-files.txt").write_text("linked/file.py\n")
    (tmp_path / "linked").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        release_files(tmp_path)
