"""Audit any inventory CSV/JSON file from the command line.

Usage: python scripts/ingest_file.py path/to/file.csv [--location BR-2]

Clean rows are imported into the database; every other row is flagged with its reasons
(shown below and in the dashboard's Data Audit panel). Nothing is guessed.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402
from backend.db import db_session  # noqa: E402
from backend.ingest import ingest_path  # noqa: E402
from backend.seed import ensure_seeded  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--location", help="branch code (WH-MAIN/BR-1/BR-2) if the file does not say")
    args = ap.parse_args()
    path = Path(args.file)
    if not path.is_file():
        sys.exit(f"File not found: {path}")
    ensure_seeded(config.db_path())
    with db_session(config.db_path()) as conn:
        res = ingest_path(conn, path, args.location)
        flags = conn.execute("SELECT row_number, reasons FROM flagged_rows WHERE file_name = ? ORDER BY row_number",
                             (path.name,)).fetchall()
    print(json.dumps({k: v for k, v in res.items() if k != "columns_used"}, indent=2, default=str))
    for row_no, reasons in flags:
        print(f"  FLAGGED row {row_no}: {reasons}")
