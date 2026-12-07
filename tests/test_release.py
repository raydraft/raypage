import io
import json
from pathlib import Path
import shutil
import tomllib
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend.source_release import release_files, source_zip
from scripts.check_release import check_runtimes


@pytest.mark.parametrize("name,old,new", [
    (".python-version", "3.14.10", "3.14.2"),
    ("frontend/.nvmrc", "26.14.0", "24.11.0"),
    (".github/workflows/ci.yml", 'python-version: "3.14.10"', 'python-version: "3.14"'),
    ("Dockerfile", "uv:0.13.13", "uv:0.12.3"),
    ("Dockerfile", 'org.opencontainers.image.version="0.1.0"', 'org.opencontainers.image.version="0.0.9"'),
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


def test_source_offer_is_public_and_contains_build_inputs_not_archive(app):
    with TestClient(app, base_url="http://localhost") as client:
        license_response = client.get("/api/license")
        assert license_response.status_code == 200
        assert "GNU AFFERO GENERAL PUBLIC LICENSE" in license_response.text
        response = client.get("/api/source")
        assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = {n.split("/", 1)[1] for n in archive.namelist()}
            assert {"Dockerfile", "uv.lock", "frontend/src/main.tsx", "LICENSE", "release-files.txt"} <= names
            assert not any(n.startswith(("data/", ".work/")) or (n.startswith(".token") and n != ".token.example") or n == ".env" for n in names)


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
    assert source_zip(tmp_path) == source_zip(tmp_path)
    with zipfile.ZipFile(io.BytesIO(source_zip(tmp_path))) as archive:
        assert all(b"private-test-sentinel" not in archive.read(n) for n in archive.namelist())
    (tmp_path / "safe.txt").unlink()
    (tmp_path / "safe.txt").symlink_to(secret)
    with pytest.raises(ValueError, match="Symlink"):
        source_zip(tmp_path)
    (tmp_path / "release-files.txt").write_text("linked/file.py\n")
    (tmp_path / "linked").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        release_files(tmp_path)
