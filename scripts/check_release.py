"""Check the reviewed source manifest, versions, notices and tracked-file hygiene."""
from __future__ import annotations

import hashlib
import argparse
import ast
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.release_info import VERSION
from scripts.release_manifest import dockerignore_text, release_files


def check_versions(root: Path, tag: str | None = None):
    """Check source metadata without requiring a version bump or installed dependencies."""
    py = tomllib.loads((root / "pyproject.toml").read_text())
    version = py["project"]["version"]
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError("Invalid project version in pyproject.toml")

    def aligned(name, value):
        if value != version:
            raise ValueError(f"Version mismatch in {name}: expected {version}, found {value!r}")

    backend = ast.parse((root / "backend/__init__.py").read_text())
    declarations = [ast.literal_eval(node.value) for node in backend.body
                    if isinstance(node, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)]
    aligned("backend/__init__.py", declarations[0] if len(declarations) == 1 else None)
    aligned("frontend/package.json", json.loads((root / "frontend/package.json").read_text()).get("version"))
    npm_lock = json.loads((root / "frontend/package-lock.json").read_text())
    aligned("frontend/package-lock.json (version)", npm_lock.get("version"))
    aligned("frontend/package-lock.json (packages[''])", npm_lock.get("packages", {}).get("", {}).get("version"))
    uv_lock = tomllib.loads((root / "uv.lock").read_text())
    project = [package for package in uv_lock.get("package", [])
               if package.get("name") == py["project"]["name"] and package.get("source") == {"virtual": "."}]
    aligned("uv.lock (project package)", project[0].get("version") if len(project) == 1 else None)
    docker = "\n".join(line for line in (root / "Dockerfile").read_text().splitlines()
                       if not line.lstrip().startswith("#"))
    labels = re.findall(r'org\.opencontainers\.image\.version="([^"]+)"', docker)
    aligned("Dockerfile (image version label)", labels[0] if len(labels) == 1 else None)
    releases = re.findall(r"^## (\d+\.\d+\.\d+)\s*$", (root / "CHANGELOG.md").read_text(), re.MULTILINE)
    aligned("CHANGELOG.md (first versioned entry)", releases[0] if releases else None)
    if tag is not None and tag != f"v{version}":
        raise ValueError(f"Release tag mismatch: expected v{version}, found {tag!r}")
    return version


def check_runtimes(root: Path, py: dict, js: dict):
    """Reject drift between the declared tools, Docker, CI and local startup."""
    runtime = py["tool"]["raypage"]["runtime"]
    python, node, npm, uv, debian = (runtime[k] for k in ("python", "node", "npm", "uv", "debian"))

    def contains(name: str, expected: str):
        if expected not in (root / name).read_text():
            raise ValueError(f"Runtime pin mismatch in {name}: expected {expected}")

    if (root / ".python-version").read_text().strip() != python:
        raise ValueError("Runtime pin mismatch in .python-version")
    if (root / "frontend/.nvmrc").read_text().strip() != node:
        raise ValueError("Runtime pin mismatch in frontend/.nvmrc")
    major, minor, _ = map(int, python.split("."))
    if py["project"]["requires-python"] != f">={python},<{major}.{minor + 1}":
        raise ValueError("Python requirement differs from the supported runtime")
    if js.get("packageManager") != f"npm@{npm}":
        raise ValueError("npm packageManager differs from the supported runtime")
    for name, value in (("node", node), ("npm", npm)):
        if js["engines"].get(name) != f">={value} <{int(value.split('.')[0]) + 1}":
            raise ValueError(f"Frontend {name} engine differs from the supported runtime")
    contains("frontend/.npmrc", "engine-strict=true")
    docker = (root / "Dockerfile").read_text()
    images = re.findall(r"^FROM (\S+)", docker, re.MULTILINE)
    if images != [f"node:{node}-{debian}-slim", f"python:{python}-slim-{debian}", "python-build",
                  f"python:{python}-slim-{debian}", f"python:{python}-slim-{debian}"]:
        raise ValueError("Docker base images differ from the supported runtimes")
    contains("Dockerfile", f"COPY --from=ghcr.io/astral-sh/uv:{uv} ")
    contains("Dockerfile", f"npm install --global npm@{npm} ")
    contains("Dockerfile", f'org.opencontainers.image.version="{py["project"]["version"]}"')
    for name in (".github/workflows/ci.yml", ".github/workflows/dependencies.yml"):
        for expected in (f'version: "{uv}"', f'python-version: "{python}"',
                         f'node-version: "{node}"', f"npm install --global npm@{npm} "):
            contains(name, expected)
    for expected in (f"uv=={uv} ", f"--python {python}\n", f"--package=node@{node} ", f"--package=npm@{npm} "):
        contains("start.sh", expected)
    for value in (python, node, npm, uv, debian):
        contains("README.md", value)
    for value in (python, node, npm, uv):
        contains("CONTRIBUTING.md", value)


def check(root: Path, build_context: bool = False, tag: str | None = None):
    version = check_versions(root, tag)
    names = release_files(root)
    if (root / ".dockerignore").read_text() != dockerignore_text(root):
        raise ValueError("Build context rules differ from release-files.txt; regenerate .dockerignore as documented")
    if build_context:
        present = {p.relative_to(root).as_posix() for p in root.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts}
        if present != set(names):
            raise ValueError("Docker build context contains missing or unreviewed files")
    required = {"LICENSE", "README.md", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md",
                "Dockerfile", ".dockerignore", ".gitignore", "compose.yaml", "uv.lock", "release-files.txt",
                "frontend/package-lock.json", "assets/ocr/NOTICE.txt", "assets/ocr/LICENSE",
                "THIRD_PARTY_NOTICES.md", ".github/workflows/ci.yml"}
    if not required <= set(names):
        raise ValueError("Release manifest is missing required project files")
    py = tomllib.loads((root / "pyproject.toml").read_text())
    js = json.loads((root / "frontend/package.json").read_text())
    check_runtimes(root, py, js)
    if py["project"]["license"] != "AGPL-3.0-only" or js["license"] != "AGPL-3.0-only":
        raise ValueError("License metadata mismatch")
    model = (root / "assets/ocr/latin_PP-OCRv5_rec_mobile.onnx").read_bytes()
    if hashlib.sha256(model).hexdigest() != "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a":
        raise ValueError("Bundled OCR model checksum changed; review its provenance")
    # Report only filenames, never the secret-shaped value itself.
    secrets = re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|"
                         r"sk-[A-Za-z0-9_-]{30,}|AKIA[A-Z0-9]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)")
    for name in names:
        path = root / name
        if path.suffix in {".onnx", ".pdf", ".png"}:
            continue
        text = path.read_text()
        if secrets.search(text):
            raise ValueError(f"Potential credential in {name}; inspect privately")
        if name.endswith(".md"):
            for link in re.findall(r"\]\(([^\s)]+)(?:\s+[^)]*)?\)", text):
                if ":" in link or link.startswith("#"):
                    continue
                if not (path.parent / link.split("#")[0]).exists():
                    raise ValueError(f"Broken local link in {name}: {link}")
    # When run from a Git checkout, prevent private/unreviewed tracked files.
    if (root / ".git").exists():
        tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
        extra = set(filter(None, tracked)) - set(names)
        if extra:
            raise ValueError("Tracked files outside release manifest: " + ", ".join(sorted(extra)))
    print(f"Release {version}: {len(names)} reviewed files; versions, paths, links and OCR checksum OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-context", action="store_true")
    parser.add_argument("--versions-only", action="store_true", help="Check only version alignment, without build assets or dependencies")
    parser.add_argument("--tag", help="Also require this exact release tag, including its v prefix")
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        if args.versions_only:
            version = check_versions(root, args.tag)
            print(f"Version alignment OK: {version}" + (f"; release tag {args.tag}" if args.tag is not None else ""))
        else:
            check(root, build_context=args.build_context, tag=args.tag)
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
