"""Cloud deployment pieces: scheduled-job endpoint and production settings checks."""
from app.config import Settings, get_settings, production_problems

TOKEN = "cron-token-for-tests-0123456789"


def test_cron_endpoint_requires_token(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "cron_token", "")
    assert client.post("/api/internal/cron/email").status_code == 404  # disabled without CRON_TOKEN

    monkeypatch.setattr(s, "cron_token", TOKEN)
    assert client.post("/api/internal/cron/email").status_code == 403
    assert client.post("/api/internal/cron/email", headers={"X-Cron-Token": "wrong"}).status_code == 403
    assert client.post("/api/internal/cron/other", headers={"X-Cron-Token": TOKEN}).status_code == 422

    r = client.post("/api/internal/cron/email", headers={"X-Cron-Token": TOKEN})
    assert r.status_code == 200, r.text
    assert r.json()["job"] == "email" and "reports" in r.json()
    r = client.post("/api/internal/cron/mergo", headers={"X-Cron-Token": TOKEN})
    assert r.status_code == 200, r.text
    assert r.json()["job"] == "mergo"


def _prod(**kw):
    base = dict(_env_file=None, environment="production", secret_key="x" * 48,
                database_url="postgresql+psycopg://u:p@db:5432/azisly", token_encryption_key="k" * 44,
                run_background_jobs=False, cron_token=TOKEN,
                public_app_url="https://crm.example.org", tracking_base_url="https://crm.example.org")
    base.update(kw)
    return Settings(**base)


def test_production_settings_checks():
    assert production_problems(Settings(_env_file=None)) == []  # development: no checks
    assert production_problems(_prod()) == []
    bad = production_problems(_prod(secret_key="dev-only-change-me", database_url="sqlite:///x.db",
                                    token_encryption_key="", cron_token="",
                                    tracking_base_url="http://localhost:8000"))
    text = "\n".join(bad)
    for word in ("SECRET_KEY", "PostgreSQL", "TOKEN_ENCRYPTION_KEY", "CRON_TOKEN", "TRACKING_BASE_URL"):
        assert word in text
    # background threads on (single always-on server): no cron token needed
    assert production_problems(_prod(run_background_jobs=True, cron_token="")) == []
