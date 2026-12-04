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


def test_timed_jobs_run_without_celery(client, monkeypatch):
    """Campaign batches, notification retries and follow-up rules run on their own without a Celery worker."""
    from datetime import datetime, timedelta, timezone

    from app import worker
    from app.services import email_jobs
    calls = []
    for name in ("process_all_campaign_queues", "retry_due_notifications", "run_follow_up_rules", "sync_lead_sheets"):
        monkeypatch.setattr(worker, name, lambda n=name: calls.append(n))
    monkeypatch.setattr(email_jobs, "_last_run", {})
    t0 = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
    assert email_jobs.run_periodic(t0) == ["campaign_queues", "notification_retries", "follow_up_rules", "lead_sheets"]
    assert email_jobs.run_periodic(t0 + timedelta(seconds=30)) == []
    assert email_jobs.run_periodic(t0 + timedelta(minutes=1)) == ["notification_retries"]
    assert email_jobs.run_periodic(t0 + timedelta(minutes=5)) == ["campaign_queues", "notification_retries",
                                                                  "lead_sheets"]
    assert email_jobs.run_periodic(t0 + timedelta(minutes=60)) == ["campaign_queues", "notification_retries",
                                                                   "follow_up_rules", "lead_sheets"]
    assert calls.count("run_follow_up_rules") == 2
    monkeypatch.setattr(get_settings(), "redis_url", "redis://broker:6379/0")  # Celery beat present: skip
    assert email_jobs.run_periodic(t0 + timedelta(hours=5)) == []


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
