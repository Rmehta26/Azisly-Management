"""Application configuration. All secrets come from environment variables (or a local .env file)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")

    app_name: str = "Azisly.ai Sales Platform"
    environment: str = "development"  # development | production
    # PostgreSQL in production, e.g. postgresql+psycopg://user:pass@host:5432/azisly
    database_url: str = f"sqlite:///{(BASE_DIR / 'azisly_dev.db').as_posix()}"
    secret_key: str = "dev-only-change-me"
    access_token_minutes: int = 60 * 12
    cors_origins: str = "http://localhost:5173"

    storage_dir: str = str(BASE_DIR / "storage")
    # Mergo Google Sheet auto-sync: minutes between checks (0 = off). Private sheets need a Google service
    # account key file (share the sheet with the service account's email as Viewer).
    mergo_sync_minutes: int = 10
    google_service_account_file: str = ""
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
    seed_tenant_name: str = "Azisly.ai"
    seed_tenant_slug: str = "azisly"
    seed_admin_email: str = "admin@azisly.local"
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
    email_from_address: str = "noreply@azisly.local"
    email_from_name: str = "Azisly.ai Team"
    public_app_url: str = "http://localhost:5173"

    # WhatsApp Business Cloud API: "simulation" or "production"
    whatsapp_mode: str = "simulation"
    whatsapp_api_version: str = "v21.0"
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""

    # TEST MODE LOCK. While false (the default), NOTHING leaves this server: emails and WhatsApp messages are
    # recorded in the test outbox only, even if EMAIL_MODE=smtp / WHATSAPP_MODE=production and credentials are set.
    # Set ALLOW_REAL_SENDING=true deliberately when going live.
    allow_real_sending: bool = False
    # While the lock is on, emails are really delivered ONLY to these addresses (comma separated), e.g. your own
    # test inboxes. Every other recipient (real students, other staff) is never contacted: the message is kept in
    # the Test Outbox only. Requires EMAIL_MODE=smtp + SMTP settings (incl. password).
    test_allowed_recipients: str = ""

    @property
    def test_allowlist(self) -> set[str]:
        return {a.strip().lower() for a in self.test_allowed_recipients.split(",") if a.strip()}

    @property
    def smtp_ready(self) -> bool:
        return bool(self.smtp_host) and (not self.smtp_username or bool(self.smtp_password))

    @property
    def effective_email_mode(self) -> str:
        """smtp / gmail (live) | test_allowlist (real send only to allowed test inboxes) | simulation (nothing
        leaves). With EMAIL_MODE=gmail, real mail goes out through the connected Gmail account (Gmail API)."""
        if self.allow_real_sending:
            return self.email_mode
        if self.test_allowlist and ((self.email_mode == "smtp" and self.smtp_ready) or self.email_mode == "gmail"):
            return "test_allowlist"
        return "simulation"

    # Gmail API (OAuth 2.0) - company mailbox used to send, and to detect replies and bounces.
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_redirect_uri: str = "http://localhost:8000/api/gmail/oauth/callback"
    # Pub/Sub: Gmail publishes mailbox changes to this topic (projects/<project>/topics/<topic>).
    gmail_pubsub_topic: str = ""
    # Pull subscription the CRM polls (works without a public address): projects/<project>/subscriptions/<sub>
    gmail_pubsub_subscription: str = ""
    # Shared secret for the push endpoint (/api/gmail/push?token=...) when the CRM has a public HTTPS address
    gmail_push_token: str = ""
    gmail_sync_minutes: int = 15  # reconcile the mailbox history (missed replies / bounces)
    # Key for encrypting the Gmail refresh token (Fernet). Falls back to one derived from SECRET_KEY.
    token_encryption_key: str = ""
    # Address students' mail apps reach for the open pixel and tracked links. Must be public for real students
    # (opens are never detected on localhost because Gmail loads images through Google's servers).
    tracking_base_url: str = "http://localhost:8000"
    daily_report_hour: int = 9  # India time; daily email activity report to admins / managers

    @property
    def gmail_configured(self) -> bool:
        return bool(self.gmail_client_id and self.gmail_client_secret)

    @property
    def effective_whatsapp_mode(self) -> str:
        return self.whatsapp_mode if self.allow_real_sending else "simulation"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
