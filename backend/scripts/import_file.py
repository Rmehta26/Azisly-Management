"""Import a student file through the running server's API (same path as the Data Import page).
Duplicates (within the file or already in the database) are skipped - never imported.

Usage: python scripts/import_file.py <path.xlsx|csv> [--sheet "Final Sheet"] [--source "label"] [--commit]
Without --commit it stops after the preview so the numbers can be reviewed first."""
import argparse
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--sheet")
ap.add_argument("--source")
ap.add_argument("--commit", action="store_true")
ap.add_argument("--base", default="http://localhost:8000/api")
a = ap.parse_args()

env = dict(l.split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l and not l.startswith("#"))
c = httpx.Client(timeout=600)
r = c.post(f"{a.base}/auth/login", json={"email": env["SEED_ADMIN_EMAIL"], "password": env["SEED_ADMIN_PASSWORD"]})
r.raise_for_status()
h = {"Authorization": f"Bearer {r.json()['access_token']}"}

data = {k: v for k, v in {"sheet_name": a.sheet, "data_source": a.source}.items() if v}
with open(a.file, "rb") as f:
    r = c.post(f"{a.base}/imports", headers=h, files={"file": (Path(a.file).name, f)}, data=data)
if r.status_code != 200:
    sys.exit(f"Upload failed: {r.status_code} {r.text}")
job = r.json()


def wait(status):
    while True:
        j = c.get(f"{a.base}/imports/{job['id']}", headers=h).json()
        if j["status"] in (status, "failed"):
            return j
        time.sleep(2)


t0 = time.time()
j = wait("previewed")
if j["status"] == "failed":
    sys.exit(f"Import failed: {j['error']}")
s = j["stats"]
print(f"Import job #{j['id']}  sheet={j['sheet_name']!r}  ({time.time() - t0:.0f}s)")
print("Column mapping:", {k: v for k, v in j["column_mapping"].items() if v})
for k in ("total_records", "new_records", "duplicates", "duplicates_in_file", "duplicates_existing", "invalid_emails",
          "invalid_numbers", "missing_qualifications", "missing_batches", "requires_review", "to_create", "to_skip"):
    print(f"  {k:24s} {s.get(k)}")
print("  qualifications          ", s.get("qualification_breakdown"))
print("  batches (top)           ", dict(sorted(s.get("batch_breakdown", {}).items(), key=lambda x: -x[1])[:10]))
if not a.commit:
    print("\nPreview only. Re-run with --commit, or confirm in the Data Import page.")
    sys.exit(0)
c.post(f"{a.base}/imports/{job['id']}/commit", headers=h).raise_for_status()
j = wait("committed")
print("\nCommitted:", {k: v for k, v in j["stats"].items() if k.startswith("committed_")}, f"({time.time() - t0:.0f}s total)")
