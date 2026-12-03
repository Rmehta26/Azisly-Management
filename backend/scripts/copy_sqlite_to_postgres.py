"""Copy all CRM data from the local SQLite database into an EMPTY PostgreSQL database (e.g. Cloud SQL).

    python scripts/copy_sqlite_to_postgres.py --target "postgresql+psycopg://USER:PASS@HOST:5432/azisly"

* Creates the tables on the target with the normal migrations, then copies every row (ids are kept, so all
  links between students, leads, employees, emails... stay intact) and resets the id counters.
* Refuses to run if the target already has CRM data. The SQLite file is only read, never changed.
* The password can also come from the environment instead of the command line: TARGET_DATABASE_URL=...
"""
import argparse
import os
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHUNK = 2000


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", default=f"sqlite:///{(ROOT / 'azisly_dev.db').as_posix()}")
    ap.add_argument("--target", default=os.environ.get("TARGET_DATABASE_URL", ""))
    a = ap.parse_args(argv)
    if not a.target.startswith("postgresql"):
        ap.error("--target (or TARGET_DATABASE_URL) must be a postgresql+psycopg://... address")

    os.environ["DATABASE_URL"] = a.target  # the app's engine and migrations now point at the target
    from sqlalchemy import create_engine, func, inspect, select, text

    from app import models  # noqa: F401  (registers every table)
    from app.db import Base, engine as target
    from app.migrate import run_migrations

    source = create_engine(a.source)
    src_tables = set(inspect(source).get_table_names())
    if "tenants" not in src_tables:
        print("Source has no CRM data:", a.source)
        return 1

    print("Creating tables on the target (migrations)...")
    run_migrations()

    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a foreign-key cycle would make the copy order unsafe: stop
        tables = [t for t in Base.metadata.sorted_tables if t.name in src_tables]

    with target.connect() as c:
        filled = [t.name for t in tables if c.scalar(select(func.count()).select_from(t))]
    if filled:
        print("Target already has data in:", ", ".join(filled), "- nothing copied. Use an empty database.")
        return 1

    total = 0
    with source.connect() as s, target.begin() as t:
        for table in tables:
            src_cols = {c["name"] for c in inspect(source).get_columns(table.name)}
            cols = [c for c in table.columns if c.name in src_cols]
            rows, n = [], 0
            for row in s.execute(select(*cols)).mappings():
                rows.append(dict(row))
                if len(rows) >= CHUNK:
                    t.execute(table.insert(), rows)
                    n += len(rows)
                    rows = []
            if rows:
                t.execute(table.insert(), rows)
                n += len(rows)
            total += n
            pk = list(table.primary_key.columns)
            if n and len(pk) == 1 and pk[0].autoincrement in (True, "auto") and pk[0].type.python_type is int:
                t.execute(text(f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), "
                               f"(SELECT MAX({pk[0].name}) FROM {table.name}))"))
            print(f"  {table.name:<28} {n:>8} rows")

    with source.connect() as s, target.connect() as t:
        bad = [tb.name for tb in tables
               if s.scalar(select(func.count()).select_from(tb)) != t.scalar(select(func.count()).select_from(tb))]
    if bad:
        print("Row counts differ for:", ", ".join(bad))
        return 1
    print(f"Done: {total} rows copied into {len(tables)} tables; row counts match.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
