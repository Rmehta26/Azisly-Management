"""Load SYNTHETIC demo data into the local dev server (http://localhost:8000) for click-testing.
Never run against production. Delete backend/azisly_dev.db to start clean.
Run: python scripts/demo_data.py"""
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.conftest_data import make_sample_excel  # noqa: E402

env = dict(l.split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l and not l.startswith("#"))
base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000") + "/api"
c = httpx.Client(timeout=120)
tok = c.post(f"{base}/auth/login", json={"email": env["SEED_ADMIN_EMAIL"], "password": env["SEED_ADMIN_PASSWORD"]}).json()["access_token"]
h = {"Authorization": f"Bearer {tok}"}
if c.get(f"{base}/analytics/dashboard", headers=h).json()["overview"]["total_students"]:
    sys.exit("Database already has students - skipping demo load")

path = Path(tempfile.mkdtemp()) / "demo_students.xlsx"
make_sample_excel(path)
job = c.post(f"{base}/imports", headers=h, files={"file": (path.name, path.open("rb"))}, data={"data_source": "DEMO (synthetic)"}).json()
while c.get(f"{base}/imports/{job['id']}", headers=h).json()["status"] != "previewed":
    time.sleep(0.5)
c.post(f"{base}/imports/{job['id']}/commit", headers=h)
while c.get(f"{base}/imports/{job['id']}", headers=h).json()["status"] != "committed":
    time.sleep(0.5)

courses = {x["name"]: x["id"] for x in c.get(f"{base}/courses", headers=h).json()}
emps = {e["full_name"]: e["id"] for e in c.get(f"{base}/employees", headers=h).json()}
filters = {"op": "and", "conditions": [{"field": "qualification", "value": ["B.Tech"]}, {"field": "passing_year", "value": [2023]}]}
print(c.post(f"{base}/leads/from-students", headers=h, json={"course_id": courses["AI Corporate Analyst"], "filters": filters}).json())
r = c.post(f"{base}/assignments/confirm", headers=h, json={
    "course_id": courses["AI Corporate Analyst"], "employee_ids": [emps["Rashmi"], emps["Yatin"]], "method": "custom",
    "custom_counts": {str(emps["Rashmi"]): 40, str(emps["Yatin"]): 40}}).json()
print("assigned batch", r["id"], r["total_leads"])
