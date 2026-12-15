"""Import the CSV datasets into PostgreSQL (DATABASE_URL from .env).

    alembic upgrade head                      # create the tables first
    python scripts/import_csv_to_db.py        # import data/csv (refuses if data exists)
    python scripts/import_csv_to_db.py --reset          # replace everything
    python scripts/import_csv_to_db.py --csv-dir /path  # another dataset
    python scripts/import_csv_to_db.py --tables users   # only some (empty) tables
"""

import argparse
import asyncio
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.db.importer import import_csv, table_counts  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv-dir", default=str(settings.csv_data_path))
    parser.add_argument("--reset", action="store_true", help="delete existing rows first")
    parser.add_argument("--tables", nargs="+", metavar="NAME", help="import only these tables (e.g. users)")
    args = parser.parse_args()

    safe_url = re.sub(r"//([^:/]+):[^@]+@", r"//\1:***@", settings.database_url)
    print(f"Importing {args.csv_dir} into {safe_url}")
    start = time.perf_counter()
    try:
        imported = await import_csv(settings.database_url, Path(args.csv_dir), reset=args.reset, tables=args.tables)
    except RuntimeError as exc:
        print(f"Stopped: {exc}")
        return 1
    counts = await table_counts(settings.database_url)
    for name, n in imported.items():
        status = "ok" if counts[name] == n else f"MISMATCH (table has {counts[name]})"
        print(f"  {name:<15} {n:>7,} rows  {status}")
    print(f"Done in {time.perf_counter() - start:.1f}s")
    return 0 if all(counts[k] == v for k, v in imported.items()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
