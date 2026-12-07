"""Import a stopped SQLite archive into an empty PostgreSQL database."""
import argparse
import os
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.storage.transfer import import_sqlite


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("DATA_DIR", "data")))
    parser.add_argument("--finish", action="store_true", help="Verify an already copied target and finish archive binding after interruption")
    parser.add_argument("--strip-nul", action="store_true", help="Remove NUL from supported legacy text fields in a temporary copy")
    args = parser.parse_args()
    try:
        counts = import_sqlite(args.data_dir, (os.environ.get("DATABASE_URL") or "").strip(), finish=args.finish, strip_nul=args.strip_nul)
    except (ValueError, RuntimeError) as exc:
        parser.exit(1, f"Migration refused: {exc}\n")
    except Exception:
        parser.exit(1, "Migration failed. Check database availability and compatibility; source data was not modified.\n")
    print(f"Migration verified: {sum(counts.values())} rows across {len(counts)} tables. No documents were reprocessed.")


if __name__ == "__main__":
    main()
