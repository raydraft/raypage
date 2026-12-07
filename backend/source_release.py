"""Build the public source offer from an explicit, reviewed file manifest.

Never walk the working directory: it may also contain credentials and archives.
Only regular files are accepted, including when a parent is a symlink.
"""
from __future__ import annotations

import io
from pathlib import Path, PurePosixPath
import stat
import zipfile

from . import __version__


def release_files(root: Path) -> list[str]:
    root = root.resolve()
    manifest = root / "release-files.txt"
    if manifest.is_symlink():
        raise ValueError("Release manifest must not be a symlink")
    names = [s.strip() for s in manifest.read_text().splitlines() if s.strip() and not s.startswith("#")]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate release manifest entry")
    forbidden = {"data", ".work", ".git", ".venv", "node_modules", "backups", "dist", "test-results"}
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or path.as_posix() != name or "\\" in name:
            raise ValueError(f"Invalid release path: {name}")
        folded = [part.casefold() for part in path.parts]
        if (set(folded) & forbidden
                or (any(part.startswith(".token") for part in folded) and name != ".token.example")
                or (any(part.startswith(".env") for part in folded) and name not in {".env.example", ".env.ollama.example"})
                or (any(part.startswith(".inboxes") for part in folded) and name != ".inboxes.example.json")
                or path.suffix.casefold() in {".db", ".sqlite", ".sqlite3", ".pem", ".key"}):
            raise ValueError(f"Private path in release manifest: {name}")
        candidate = root
        for part in path.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise ValueError(f"Symlink in release manifest: {name}")
        if not candidate.is_file() or not candidate.resolve().is_relative_to(root):
            raise ValueError(f"Missing or non-regular release file: {name}")
    return sorted(names)


def source_zip(root: Path) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in release_files(root):
            info = zipfile.ZipInfo(f"raypage-{__version__}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
            mode = 0o755 if name.endswith(".sh") else 0o644
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, (root / name).read_bytes())
    return output.getvalue()


def dockerignore_text(root: Path) -> str:
    """Exact build inputs; re-opening a directory must not include all its files."""
    names = release_files(root)
    parents = {parent.as_posix() for name in names for parent in PurePosixPath(name).parents
               if parent != PurePosixPath(".")}
    lines = ["# Generated from release-files.txt. See docs/RELEASING.md.", "**"]
    for parent in sorted(parents, key=lambda value: (value.count("/"), value)):
        lines.extend([f"!{parent}/", f"{parent}/**"])
    lines.extend(f"!{name}" for name in names)
    return "\n".join(lines) + "\n"
