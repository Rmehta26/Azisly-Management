"""Performance check: stage + commit a synthetic 70,000-row CSV into a throwaway SQLite DB.
Run: python scripts/perf_import.py [rows]"""
import csv
import os
import random
import sys
import tempfile
import time
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="azisly_perf_"))
os.environ["DATABASE_URL"] = os.environ.get("PERF_DATABASE_URL") or f"sqlite:///{(tmp / 'perf.db').as_posix()}"
os.environ["STORAGE_DIR"] = str(tmp / "storage")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal  # noqa: E402
from app.models import ImportJob, Student  # noqa: E402
from app.seed import init_db, seed  # noqa: E402
from app.services.importer import commit_import, stage_import  # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else 70000
rnd = random.Random(1)
quals = ["BTech", "B.Tech", "Bachelor of Technology", "MBA", "BCA", "BBA", "MCA", "B.Sc", ""]
path = tmp / "students.csv"
with path.open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Name", "Email", "Mobile", "Degree", "College", "Batch", "City"])
    for i in range(n):
        w.writerow([f"Student {i}", f"s{i}@example.com", f"9{rnd.randint(100000000, 999999999)}", rnd.choice(quals),
                    f"College {i % 500}", rnd.choice(["2022", "2023", "2024", "Batch 2021-2025", "2026"]), "City"])
init_db()
with SessionLocal() as db:
    t = seed(db)
    job = ImportJob(tenant_id=t.id, original_filename="students.csv", stored_path=str(path), file_type="csv")
    db.add(job)
    db.commit()
    t0 = time.time()
    stage_import(db, job)
    t1 = time.time()
    stats = commit_import(db, job, None)
    t2 = time.time()
    total = db.query(Student).count()
print(f"rows={n} stage={t1 - t0:.1f}s commit={t2 - t1:.1f}s students={total} stats={ {k: v for k, v in stats.items() if k.startswith('committed')} }")
