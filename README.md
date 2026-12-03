# Azisly.ai – Sales, Course Marketing, Student CRM & Lead Distribution Platform

FastAPI + PostgreSQL + Celery/Redis backend and a React (Vite, Tailwind, Recharts) frontend.
See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/API.md](docs/API.md) and [PROGRESS.md](PROGRESS.md).

## 1. Run locally without Docker (low-RAM machines)

Requirements: Python 3.12. Node.js 20 is needed only to run or build the frontend.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env      # then set SECRET_KEY, SEED_ADMIN_PASSWORD, SEED_EMPLOYEE_PASSWORD
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

- Uses SQLite (`backend/azisly_dev.db`) unless `DATABASE_URL` points to PostgreSQL.
- Background jobs run in-process when `REDIS_URL` is empty, so no Redis is needed for development.
- On first start the database is created and seeded: tenant Azisly.ai, the admin user, courses BDM /
  AI Corporate Analyst / CATF (details left blank for Admin to fill in), employees Rashmi, Yatin, Eshna, Shrijan
  with logins (password = `SEED_EMPLOYEE_PASSWORD`), and two default follow-up rules.
- API docs: http://localhost:8000/docs

Frontend (separate terminal):

```powershell
cd frontend
npm install
npm run dev          # http://localhost:5173 (proxies /api to :8000)
```

After `npm run build`, the backend also serves the built frontend at http://localhost:8000.

### Importing large files from the command line

The import uses the same pipeline as the Data Import page. Duplicates (same valid email or phone) are skipped.

```powershell
cd backend
.\.venv\Scripts\python scripts\import_file.py "C:\path\file.xlsx" --sheet "Final Sheet" --source "label"           # preview only
.\.venv\Scripts\python scripts\import_file.py "C:\path\file.xlsx" --sheet "Final Sheet" --source "label" --commit  # import
```

### Demo instance for testing

`scripts/demo_data.py http://localhost:8001` loads synthetic students into a separate demo server, so test campaigns
and assignments never touch real data. Start it with `DATABASE_URL=sqlite:///.../azisly_demo.db` on port 8001;
`.claude/launch.json` has an `azisly-demo` config.

### Database migrations

The schema is versioned with Alembic (`backend/migrations`). On startup the app applies pending migrations
automatically and never drops data. A database created before migrations existed is recognized as the baseline.
After changing `app/models.py`:

```powershell
cd backend
.\.venv\Scripts\python -m alembic revision --autogenerate -m "describe the change"
.\.venv\Scripts\python -m app.migrate        # apply now (also happens on startup)
.\.venv\Scripts\python -m alembic check      # verify models and migrations agree
```

Back up the database before applying migrations to real data. In production, run migrations from a single
instance (one API replica during deploy).

### Background worker (Celery)

With `REDIS_URL` (or `CELERY_BROKER_URL`) set, imports, notification emails, campaign queues and follow-up rules
run in a separate worker:

```powershell
.\.venv\Scripts\celery -A app.worker.celery_app worker --loglevel=info --pool=solo   # --pool=solo is needed on Windows
.\.venv\Scripts\celery -A app.worker.celery_app beat --loglevel=info
```

`python scripts/worker_smoke.py` runs an end-to-end check with a real worker process and a database-backed
broker, so no Redis is needed.

### Tests

```powershell
cd backend
.\.venv\Scripts\python -m pytest -q
```

This runs the 10 mandatory acceptance tests from the specification, plus concurrency, normalization, security and
erasure tests. To run them against a real PostgreSQL server without Docker:

```powershell
.\.venv\Scripts\pip install pgserver           # dev-only: bundles PostgreSQL, no admin rights needed
.\.venv\Scripts\python scripts\run_pg_tests.py --perf
```

Or set `TEST_DATABASE_URL=postgresql+psycopg://…` for an existing server. CI (`.github/workflows/ci.yml`) checks
migrations and runs the tests on both SQLite and PostgreSQL.

## 2. Docker Compose (full stack)

```powershell
copy backend\.env.example .env   # set POSTGRES_PASSWORD, SECRET_KEY, seed passwords
docker compose up --build
```

Services: `db` (PostgreSQL 16), `redis`, `api` (FastAPI + built frontend on :8000), `worker` (Celery),
`beat` (Celery beat: campaign queue every 5 min, notification retries every minute, follow-up rules hourly).

## 3. Azure

`deploy/azure/deploy.ps1` provisions Container Registry (cloud build, so no local Docker), PostgreSQL Flexible
Server, Azure Cache for Redis, Azure Files storage, and Container Apps (api, worker, beat). It needs the Azure CLI
and `az login`. Review the SKUs and cost before running.

## 4. Test mode (default) and going live

`ALLOW_REAL_SENDING=false` (the default) is a hard lock: no email or WhatsApp message reaches a real student or
staff member, whatever else is configured. A banner on every page shows it, and the **Test Outbox** page lists
every message the platform would have sent, with attachments. To test with real inboxes, list them in
`TEST_ALLOWED_RECIPIENTS` and configure SMTP. Only those addresses then receive mail; everyone else stays in the
outbox. Setting `ALLOW_REAL_SENDING=true` is the deliberate go-live switch.

Gmail / Google Workspace sender: `EMAIL_MODE=smtp`, `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`,
`SMTP_USERNAME`/`EMAIL_FROM_ADDRESS` = the sending account, `SMTP_PASSWORD` = a Google **App Password** (Google
Account → Security → 2-Step Verification → App passwords), never the normal account password.

### Live email and WhatsApp

| Integration | Simulation (default) | Production |
|---|---|---|
| Email | `EMAIL_MODE=simulation`: full MIME messages incl. Excel attachments are written to `storage/outbox/*.eml`; status **simulated** | `EMAIL_MODE=smtp` + `SMTP_HOST/PORT/USERNAME/PASSWORD`, `EMAIL_FROM_ADDRESS` (e.g. Azure Communication Services SMTP, Office 365). Status **sent** only when the server accepts the message |
| WhatsApp | `WHATSAPP_MODE=simulation` | `WHATSAPP_MODE=production` + `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`; webhook `https://<host>/api/webhooks/whatsapp` |
| Mergo ([mergo.app](https://www.mergo.app)) | Same in both modes. Mergo has no API, so it works through Google Sheets | 1) Course Outreach (or a Mergo campaign) → download the Mergo file. 2) Upload to Google Drive → open with Google Sheets. 3) Gmail draft from the sample mail using merge tags `{{Full Name}}`, `{{Course Link}}`…; send with Mergo choosing the `Email Address` column. 4) Later, download the sheet (with Mergo's `Merge status` column) → Integrations → Import Mergo results. Files are split by `mergo_batch_size` (default 2,000, Mergo's daily limit) |

Before going live, verify each employee's company email (Employee Management → Edit → "Company email verified").
