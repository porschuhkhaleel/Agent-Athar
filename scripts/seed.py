"""Seed the demo database. Usage: python scripts/seed.py [--reset]

Without --reset it only seeds an empty database (safe to run every start).
With --reset it restores the clean demo state (same as the dashboard's Reset button).
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402
from backend.seed import ensure_seeded, reset_demo  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="restore the clean demo state")
    args = ap.parse_args()
    if args.reset:
        print(json.dumps(reset_demo(config.db_path())["counts"]))
    else:
        print("Seeded a new demo database." if ensure_seeded(config.db_path()) else "Database already seeded (use --reset to start clean).")
