"""End-to-end check of REAL background processing: starts a throwaway API server and a separate Celery worker
process (database-backed broker, so no Redis needed), then runs import -> assignment -> notifications -> campaign
and verifies the worker did the work. Usage: python scripts/worker_smoke.py"""
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tests.conftest_data import make_sample_excel  # noqa: E402

PORT = 8002
tmp = Path(tempfile.mkdtemp(prefix="azizly_worker_"))
pw = secrets.token_urlsafe(12)
env = {**os.environ,
       "DATABASE_URL": f"sqlite:///{(tmp / 'app.db').as_posix()}",
       "CELERY_BROKER_URL": f"sqla+sqlite:///{(tmp / 'broker.db').as_posix()}",
       "STORAGE_DIR": str(tmp / "storage"), "SEED_ADMIN_PASSWORD": pw, "SEED_EMPLOYEE_PASSWORD": pw,
       "EMAIL_MODE": "simulation", "REDIS_URL": ""}
procs = []


def start(args, name):
    log = open(tmp / f"{name}.log", "w")
    p = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    procs.append(p)
    return p


def wait_for(fn, what, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(1)
    raise SystemExit(f"TIMEOUT waiting for {what}. Logs in {tmp}")


ok = True
try:
    start(["-m", "uvicorn", "app.main:app", "--port", str(PORT)], "api")
    base = f"http://127.0.0.1:{PORT}/api"
    c = httpx.Client(timeout=60)

    def health():
        try:
            return c.get(f"{base}/health").json()
        except httpx.HTTPError:
            return None

    print("health:", wait_for(health, "API"))
    start(["-m", "celery", "-A", "app.worker.celery_app", "worker", "--pool=solo", "--loglevel=info"], "worker")
    h = {"Authorization": "Bearer " + c.post(f"{base}/auth/login", json={"email": "admin@azizly.local", "password": pw}).json()["access_token"]}

    xlsx = tmp / "students.xlsx"
    make_sample_excel(xlsx)
    job = c.post(f"{base}/imports", headers=h, files={"file": (xlsx.name, xlsx.open("rb"))}).json()
    print("upload returned immediately with status:", job["status"], "(worker stages it)")
    st = lambda: c.get(f"{base}/imports/{job['id']}", headers=h).json()
    wait_for(lambda: st()["status"] == "previewed", "worker to stage import")
    c.post(f"{base}/imports/{job['id']}/commit", headers=h)
    j = wait_for(lambda: (lambda x: x if x["status"] == "committed" else None)(st()), "worker to commit import")
    print("import committed by worker:", j["stats"]["committed_created"], "students")

    courses = {x["name"]: x["id"] for x in c.get(f"{base}/courses", headers=h).json()}
    emps = {e["full_name"]: e["id"] for e in c.get(f"{base}/employees", headers=h).json()}
    cid = courses["AI Corporate Analyst"]
    filters = {"op": "and", "conditions": [{"field": "qualification", "value": ["B.Tech"]}, {"field": "passing_year", "value": [2023]}]}
    c.post(f"{base}/leads/from-students", headers=h, json={"course_id": cid, "filters": filters})
    b = c.post(f"{base}/assignments/confirm", headers=h, json={"course_id": cid, "employee_ids": [emps["Rashmi"], emps["Yatin"]],
                                                              "method": "equal"}).json()
    print("assignment confirmed:", b["total_leads"], "leads; notifications at response time:", len(b["notifications"]))
    notifs = wait_for(lambda: (lambda n: n if len(n) == 2 and all(x["status"] == "simulated" for x in n) else None)(
        c.get(f"{base}/assignments/batches/{b['id']}", headers=h).json()["notifications"]), "worker to send notifications")
    for n in notifs:
        print(f"  notification -> {n['recipient_email']}: {n['lead_count']} leads, status={n['status']}, file={n['excel_filename']}")

    camp = c.post(f"{base}/campaigns", headers=h, json={"name": "worker test", "channel": "email", "campaign_type": "course",
                                                        "course_id": cid, "filters": {"conditions": [{"field": "qualification", "value": ["MBA"]}]},
                                                        "subject": "Hi {{student_name}}", "body": "Hello"}).json()
    c.post(f"{base}/campaigns/{camp['id']}/launch", headers=h, json={})
    done = wait_for(lambda: (lambda x: x if x["status"] == "completed" else None)(
        c.get(f"{base}/campaigns/{camp['id']}", headers=h).json()), "worker to process campaign queue")
    print("campaign processed by worker:", done["stats"])
    log = (tmp / "worker.log").read_text(errors="ignore")
    for task in ("azizly.stage_import", "azizly.commit_import", "azizly.process_assignment_batch", "azizly.process_campaign_queue"):
        seen = f"Task {task}" in log and "succeeded" in log
        print(f"  worker log shows {task}: {'yes' if f'Task {task}' in log else 'NO'}")
        ok &= f"Task {task}" in log
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
print("RESULT:", "PASS" if ok else "FAIL", f"(logs: {tmp})")
sys.exit(0 if ok else 1)
