"""Application configuration. All secrets come from environment variables (or a local .env file)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")

    app_name: str = "Azizly Sales Platform"
    environment: str = "development"  # development | production
    # PostgreSQL in production, e.g. postgresql+psycopg://user:pass@host:5432/azizly
    database_url: str = f"sqlite:///{(BASE_DIR / 'azizly_dev.db').as_posix()}"
    secret_key: str = "dev-only-change-me"
    access_token_minutes: int = 60 * 12
    cors_origins: str = "http://localhost:5173"

    storage_dir: str = str(BASE_DIR / "storage")
    max_upload_mb: int = 50

    # Background processing. When both are empty, tasks run in-process (eager) - fine for development.
    redis_url: str = ""
    # Optional explicit Celery broker (defaults to REDIS_URL), e.g. "sqla+sqlite:///broker.db" for testing a real
    # worker without Redis.
    celery_broker_url: str = ""

    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url

    # Seed data (first tenant)
    seed_tenant_name: str = "Azizly"
    seed_tenant_slug: str = "azizly"
    seed_admin_email: str = "admin@azizly.local"
    seed_admin_password: str = ""
    seed_employee_password: str = ""

    # Email provider: "simulation" writes .eml files to storage/outbox and never claims delivery.
    # "smtp" sends via SMTP (works with Azure Communication Services SMTP, Office 365, SES, etc.)
    email_mode: str = "simulation"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    email_from_address: str = "noreply@azizly.local"
    email_from_name: str = "Azizly Team"
    public_app_url: str = "http://localhost:5173"

    # WhatsApp Business Cloud API: "simulation" or "production"
    whatsapp_mode: str = "simulation"
    whatsapp_api_version: str = "v21.0"
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""

    # Margo webhook shared secret (sent in X-Margo-Secret header)
    margo_webhook_secret: str = ""

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
