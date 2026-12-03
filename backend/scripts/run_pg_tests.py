"""Run the test suite (and optionally the 70k import benchmark) against a real, throwaway PostgreSQL server
started with the `pgserver` package (no Docker/admin needed). Dev-only: pip install pgserver
Usage: python scripts/run_pg_tests.py [--perf]"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    import pgserver

    data_dir = Path(tempfile.mkdtemp(prefix="azisly_pg_"))
    srv = pgserver.get_server(data_dir, cleanup_mode="stop")
    try:
        srv.psql("CREATE DATABASE azisly_test;")
        srv.psql("CREATE DATABASE azisly_perf;")
        base = srv.get_uri()

        from urllib.parse import urlsplit, urlunsplit

        def url(db):
            p = urlsplit(base)
            return urlunsplit(("postgresql+psycopg", p.netloc, f"/{db}", p.query, ""))

        print("Databases:", urlsplit(url("azisly_test")).path, urlsplit(url("azisly_perf")).path, flush=True)
        env = {**os.environ, "TEST_DATABASE_URL": url("azisly_test")}
        rc = subprocess.call([sys.executable, "-m", "pytest", "-q", "-p", "no:warnings", "-x"], cwd=ROOT, env=env,
                             timeout=900)
        if "--perf" in sys.argv:
            env = {**os.environ, "PERF_DATABASE_URL": url("azisly_perf")}
            rc |= subprocess.call([sys.executable, "scripts/perf_import.py", "70000"], cwd=ROOT, env=env, timeout=900)
        return rc
    finally:
        srv.cleanup()
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
