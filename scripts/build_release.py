"""Create the source release and checksum; no credentials or user data included."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import __version__
from backend.source_release import source_zip


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".work/release"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    data = source_zip(root)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / f"raypage-{__version__}-source.zip"
    path.write_bytes(data)
    path.with_suffix(".zip.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  {path.name}\n")
    print(f"Created {path} ({len(data):,} bytes)")


if __name__ == "__main__":
    main()
