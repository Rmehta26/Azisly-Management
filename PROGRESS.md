# Development Progress

Legend: ✅ done & covered by automated tests · 🟩 done, not covered by automated tests · 🟨 partial · ⬜ pending

Last updated: 2026-11-30

## Mandatory acceptance tests (spec §24): `backend/tests/test_acceptance.py`

| # | Test | Status |
|---|---|---|
| 1 | Student import: categorization, batch extraction, duplicates, manual correction, DB insertion, re-import detection | ✅ |
| 2 | Course selection: B.Tech + 2023 → AI Corporate Analyst leads; multi-course students; fields kept separate | ✅ |
| 3 | Assign 100 leads to Rashmi + 100 to Yatin; exactly one active owner each | ✅ |
| 4 | Notifications for Rashmi/Yatin/Eshna/Shrijan: recipient, course, count, Excel with only their leads, status, idempotency, resend, combined mode | ✅ (simulation mode) |
| 5 | Rashmi sees only her leads; can't access Yatin's leads, student DB or reassignment | ✅ |
| 6 | Automatic assignment rejects already-assigned leads; DB constraint; reasoned reassignment preserves history | ✅ |
| 6b | Two concurrent assignment operations never double-assign | ✅ |
| 7 | Campaign recipient selection, consent suppression, queue, daily limit (2/day → 2,2,0 over days) | ✅ |
| 8 | CRM status updates, notes, calls, follow-ups, history, analytics reflect changes | ✅ |
| 9 | Mergo report import → eligible follow-ups, responded excluded, unsubscribe suppressed; real Mergo sheet ("Merge status") import, idempotent re-import | ✅ |
| 14 | **Course Outreach end to end**: B.Tech batch → BDM, select all minus 2, equal split to 4 employees (owned leads kept), notifications per employee, Mergo file (columns, owner, Gmail-sized parts), WhatsApp only with consent, Mergo sheet import → statuses, follow-ups for opened / clicked / responded (Mergo export + WhatsApp) | ✅ |
| 10 | WhatsApp flow in labelled simulation mode, opt-in enforced, inbound replies, STOP opt-out | ✅ |

| 12 | Login lockout after 5 failed attempts; admin password reset unlocks; audit entry | ✅ |
| 13 | DPDP erasure: personal data removed everywhere, suppression kept as hash, admin-only, name confirmation, irreversible | ✅ |

Test runs (2026-11-30): **84 passed on SQLite** and **84 passed on PostgreSQL** (real server via
`scripts/run_pg_tests.py`). Real Celery worker end to end (`scripts/worker_smoke.py`): **PASS**.

## Modules

| Module | Status | Notes |
|---|---|---|
| Auth (JWT, bcrypt), RBAC (admin/manager/employee), audit log | ✅ | |
| Multi-tenant data model (tenant_id everywhere, Azisly.ai seeded) | ✅ | tenant self-signup/billing not built (out of scope) |
| Student database: search, filters, export, bulk update, duplicates | ✅ | |
| Import: Excel/CSV/PDF tables, mapping, normalization, validation, preview, correction, batched commit, original file kept | ✅ | |
| Import: OCR for scanned PDFs | 🟨 | Code path implemented; needs the Tesseract binary (included in Docker image). Not tested. |
| AI (LLM) column mapping | ⬜ | Heuristic + fuzzy mapping works; an optional LLM provider hook is pending. |
| Course management (3 seeded courses, add/edit/activate/archive) | ✅ | Descriptions/prices left blank by design |
| Segmentation engine (AND/OR, nested), saved segments | ✅ | |
| Employee management, logins, history | ✅ | |
| Lead assignment engine (manual, round-robin, equal, custom, bulk; preview; atomic confirm) | ✅ | |
| Assignment notifications + Excel + retry + resend + download | ✅ | Real SMTP delivery not tested (no credentials) |
| Employee dashboard | ✅ | |
| CRM: profiles, course-wise leads, statuses, notes, communication history | ✅ | |
| Follow-ups: manual + rule-based (opened/no response, clicked/no conversion) | ✅ | |
| Email campaigns: composer, personalization, schedule, daily limit, unsubscribe link/header | ✅ | |
| Mergo (mergo.app) via Google Sheets | ✅ | Export: Mergo-ready file (`Email Address` + merge-tag columns, no reserved headers), split by `mergo_batch_size`. Import: Mergo campaign sheet; `Merge status` values per Mergo help centre article 59. Mergo has no API/webhooks (webhook removed). Not yet tried with a real Mergo account |
| Course Outreach (one-screen workflow) | ✅ | Course → filters → select all / untick → assign → Mergo email + WhatsApp → launch; sample mail per course; test email; history with Mergo file downloads. Previewed on the real data (B.Tech 2022 → BDM: 153 students); not launched on real data |
| Follow-up actions: Mergo export, WhatsApp; trigger: responded | ✅ | |
| WhatsApp Cloud API: templates, webhook (verify + signature), statuses, replies | 🟨 | Simulation tested; production call follows Meta's documented format but hasn't been run with real credentials |
| Job posting: CRUD, JD upload & text extraction, eligibility, shortlisting, applications | ✅ | |
| Analytics: overview, course, employee, assignment, campaign | ✅ | |
| React frontend (all 15 modules) | ✅ (manual) | Builds cleanly (Vite). Every page opened with no console errors. Click-tested in the browser: admin & employee login, dashboard, import upload → auto-mapping → row correction → commit, assignment preview → confirm, notification history, employee view (own leads only), lead status update, email campaign create → preview (with blank-placeholder warnings) → launch to selected → completed (simulated), job create → eligible students → shortlist → status, Mergo report upload → status updates + unsubscribe suppression |
| Excel sheet selection on import | ✅ | `sheet_name` on upload ("final" matches "Final Sheet"); empty `Unnamed:` columns dropped |
| Database migrations (Alembic) | ✅ | Applied automatically on startup; legacy DBs stamped as baseline; `alembic check` in CI. Applied to the real DB (backup taken first): 0001 → 0002, 61,555 students intact |
| PostgreSQL | ✅ | Full suite passes; 70,000-row import: stage 17 s, commit 24 s |
| Background worker (Celery) | ✅ | Import, assignment notifications and campaign queue all ran in a separate worker process. Celery beat schedule not run live |
| Login protection | ✅ | Per-account lockout (5 failures → 15 min) + per-IP throttle (in-memory, per API process) |
| DPDP right to erasure | ✅ | Admin action with reason + name confirmation. Original uploaded files are not altered; the response says so |
| Approved WhatsApp template registry | ✅ | Settings; campaigns limited to registered templates with the right parameter count |
| Employee → leads link, filters in page links | ✅ (manual) | |
| Docker / Compose | 🟩 | Written; not built locally (no Docker on dev machine). Built in CI. |
| Azure deployment script | 🟩 | Written; not executed |
| API documentation | ✅ | `docs/API.md` generated from OpenAPI + `/docs` |

## Real data loaded (2026-11-30)
"New Data Collection Sheet .xlsx" → sheet **Final Sheet**: 62,387 rows → **61,555 students imported**, 832
duplicates skipped (same valid email or phone), 0 failures. Verified in the DB: 0 repeated emails, 0 repeated valid
phone numbers. One junk placeholder phone value on 3,138 rows is flagged invalid and kept on each record. It is not
used for duplicate matching, which would otherwise have wrongly dropped 3,660 different students.
- Qualifications: B.Tech 37,655 · MBA 2,058 · BBA 751 · BCA 130 · Others 1,156 · Unknown 19,805
- Passing batch Unknown for ~43,000 rows: 33,373 blank, plus ~10,500 that state only a year of study, an admission
  year or a 1-year session (e.g. "2nd Year (AY 2025-26)"). The original text is kept in `passing_year_raw`.
- Sheets "Combined" and "Deeptis new sheet" were not imported.
- The synthetic demo data was moved to `backend/azisly_dev.demo-backup.db`. Test-only work runs on the separate demo
  instance (`azisly-demo`, port 8001, `backend/azisly_demo.db`).

## Known gaps / next steps
Needs something from you (can't be finished without it):
1. **Real email delivery**: SMTP credentials (e.g. Azure Communication Services or Office 365) and verified employee
   addresses. Everything works in simulation; real sending is untested.
2. **WhatsApp production**: Meta Business account, phone number ID, access token, app secret, and approved templates.
3. **Mergo**: one real round trip with your Mergo account (send a small batch, download the sheet, import it) to confirm the exact `Merge status` spelling Mergo writes.
3b. **WhatsApp consent**: none of the imported students has a recorded WhatsApp opt-in, so WhatsApp currently reaches nobody.
3c. **Batch data**: ~43,000 students have no usable passing batch (19,595 of them B.Tech), so batch filters miss them.
4. **Course details**: descriptions, prices, eligibility and application links. Campaign previews warn while
   `{{course_link}}` is empty.

Can still be built:
5. OCR for scanned PDFs: verify inside the Docker image (Tesseract isn't installed on this PC).
6. Optional LLM-assisted column mapping (heuristic + fuzzy mapping already handles the real sheet).
7. Docker image build and Azure deployment: run in CI / Azure (no Docker on this PC).

Real data: no course leads or assignments created yet (by request: build first, use later).
