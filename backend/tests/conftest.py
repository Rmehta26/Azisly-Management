import os
import random
import shutil
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="azizly_test_"))
os.environ.update({
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL", f"sqlite:///{(_TMP / 'test.db').as_posix()}"),
    "STORAGE_DIR": str(_TMP / "storage"),
    "SECRET_KEY": "test-secret-key-not-for-production-0123456789",
    "SEED_ADMIN_EMAIL": "admin@azizly.local",
    "SEED_ADMIN_PASSWORD": "Test-Admin-Pass-1",
    "SEED_EMPLOYEE_PASSWORD": "Test-Employee-Pass-1",
    "EMAIL_MODE": "simulation",
    "WHATSAPP_MODE": "simulation",
    "REDIS_URL": "",
    "MARGO_WEBHOOK_SECRET": "margo-test-secret",
})

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

ADMIN = ("admin@azizly.local", "Test-Admin-Pass-1")
EMP_PASS = "Test-Employee-Pass-1"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c
    shutil.rmtree(_TMP, ignore_errors=True)


def login(client, email, password):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin(client):
    return login(client, *ADMIN)


@pytest.fixture(scope="session")
def employees(client, admin):
    emps = client.get("/api/employees", headers=admin).json()
    return {e["full_name"]: e for e in emps}


from .conftest_data import make_sample_excel  # noqa: E402,F401  (re-exported for tests)
