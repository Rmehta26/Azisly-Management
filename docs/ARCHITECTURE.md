# Architecture

```
React (Vite + Tailwind + Recharts)  ──HTTPS/JSON──▶  FastAPI (REST, JWT auth, RBAC)
                                                        │
                    ┌───────────────────────────────────┼─────────────────────────────┐
                    ▼                                   ▼                             ▼
             PostgreSQL (SQLAlchemy 2)          Celery workers (Redis broker)    Storage volume
             tenant_id on every table           imports, notifications,          uploads, original files,
             partial unique indexes             campaign queues, retries,        generated Excel, .eml outbox
                                                follow-up rules (beat)
                                                        │
                         ┌──────────────────────────────┼───────────────────────┐
                         ▼                              ▼                       ▼
                 Email provider (SMTP)         WhatsApp Cloud API         Mergo (report import /
                 or simulation outbox          or simulation              webhook)
```

## Backend layout (`backend/app`)

| Path | Responsibility |
|---|---|
| `models.py` | All 29 tables (normalized). Every business table has `tenant_id`. |
| `security.py` | bcrypt hashing, JWT, `require_admin` / `require_manager`, audit logging |
| `deps.py` | `scope_leads()` – the single place that limits sales employees to their own leads |
| `services/normalize.py` | Qualification normalization (B.Tech/MBA/BCA/BBA/MCA/Others/Unknown), batch extraction, email/phone validation |
| `services/importer.py` | Excel/CSV/PDF parsing, OCR fallback, column mapping, staging rows, duplicate detection, batched commit |
| `services/segmentation.py` | AND/OR filter engine used by student search, segments, campaigns and assignment |
| `services/assignment.py` | Lead assignment engine: preview, 5 methods, atomic confirm, reassignment with history |
| `services/notifications.py` | Per-employee Excel generation and assignment emails with idempotency, retries, resend |
| `services/email_provider.py` | `simulation` (writes .eml, status *simulated*) or `smtp` (status *sent* only on server acceptance) |
| `services/campaigns.py` | Recipient building, consent/suppression, personalization, daily-limit queue |
| `services/mergo.py`, `followups.py`, `whatsapp.py` | Engagement sync, rule-based follow-ups, WhatsApp Cloud API |
| `services/analytics.py` | All dashboard figures computed with SQL aggregates |
| `worker.py` | Celery app and tasks. Without `REDIS_URL` tasks run eagerly in-process (development). |

## Key design decisions

**Academic qualification vs Azisly.ai course interest.** `students.qualification` holds the degree. Course interest is
the existence of a `course_leads` row (student × course). A student can have several course leads, each with its own
status, owner and conversion date.

**One active owner per course lead** is enforced three ways:
1. Only leads with `assigned_employee_id IS NULL` are eligible for automatic assignment.
2. The confirm step claims leads with `UPDATE … WHERE assigned_employee_id IS NULL`; if fewer rows change than
   planned, the entire batch rolls back with HTTP 409.
3. The partial unique index `uq_one_active_assignment_per_lead` on `lead_assignments(lead_id) WHERE is_active`.

Reassignment (Admin/Manager only, reason required) deactivates the old `lead_assignments` row (never deleted),
inserts a new one, and records an entry in `lead_assignment_history`.

**Notifications.** After a confirmed batch, one notification is created per employee: per course, or combined with
one sheet per course, set by `notification_grouping`. Each has a unique `idempotency_key`, its own Excel file
containing only that employee's leads, and links back from every `lead_assignments` row. Sending claims the row
(`pending → sending`) so concurrent workers can't double-send. Temporary SMTP failures retry with backoff, up to 3
attempts. Admins can resend and download the file.

**Simulation vs production.** Email and WhatsApp have explicit modes. In simulation, the status is `simulated` and
the UI labels it "not delivered". The platform never records `sent` unless the provider accepted the message.

**Multi-tenancy.** Each tenant has its own rows in every table, and every query filters on the authenticated
user's `tenant_id`. Users are unique per tenant. Azisly.ai is seeded as the first tenant. Billing is out of scope.

**Scale (70k+ students).** Imports are staged and committed in 1–2k row chunks with savepoints, so a bad row is
logged and doesn't abort the import. Indexes cover tenant + qualification + batch, mobile, college, location,
lead owner and course/status. List endpoints are paginated.
