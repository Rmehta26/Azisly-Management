# Azisly.ai Platform – REST API Reference

Generated from the live OpenAPI schema (`python backend/scripts/gen_api_docs.py`).
Interactive documentation: `/docs` (Swagger UI) and `/redoc`. Raw schema: `/openapi.json`.

Authentication: `POST /api/auth/login` returns a bearer token; send `Authorization: Bearer <token>`.
Roles: **admin** (everything), **manager** (students, leads, assignment, campaigns, analytics), **employee** (only their own assigned leads, follow-ups and notifications).

## Analytics

| Method | Path | Summary |
|---|---|---|
| GET | `/api/analytics/assignments` | Assignments |
| GET | `/api/analytics/campaigns` | Campaigns |
| GET | `/api/analytics/dashboard` | Admin/Manager: whole tenant. Sales employee: only their own leads. |
| GET | `/api/analytics/employees` | Employees |
| GET | `/api/analytics/me` | My Performance |

## Assignments

| Method | Path | Summary |
|---|---|---|
| GET | `/api/assignments/batches` | Batches |
| GET | `/api/assignments/batches/{batch_id}` | Get Batch |
| POST | `/api/assignments/confirm` | Confirm |
| GET | `/api/assignments/integrity` | Should always report 0 leads with multiple active owners. |
| GET | `/api/assignments/notifications` | Notifications |
| GET | `/api/assignments/notifications/{nid}/excel` | Download Excel |
| POST | `/api/assignments/notifications/{nid}/resend` | Resend |
| POST | `/api/assignments/preview` | Preview |
| POST | `/api/assignments/reassign` | Authorized manual reassignment. Admin/Manager only, reason mandatory, history preserved. |

## Auth

| Method | Path | Summary |
|---|---|---|
| POST | `/api/auth/change-password` | Change Password |
| POST | `/api/auth/login` | Login |
| GET | `/api/auth/me` | Me |

## Campaigns & Segments

| Method | Path | Summary |
|---|---|---|
| GET | `/api/campaigns` | List Campaigns |
| POST | `/api/campaigns` | Create Campaign |
| GET | `/api/campaigns/placeholders` | Placeholders |
| POST | `/api/campaigns/process-queue` | Run the sending queue immediately (normally run every 5 minutes by Celery beat). |
| GET | `/api/campaigns/quota/today` | Quota |
| GET | `/api/campaigns/{cid}` | Get Campaign |
| PUT | `/api/campaigns/{cid}` | Update Campaign |
| POST | `/api/campaigns/{cid}/cancel` | Cancel |
| POST | `/api/campaigns/{cid}/launch` | Launch |
| POST | `/api/campaigns/{cid}/pause` | Pause |
| POST | `/api/campaigns/{cid}/preview` | Preview Campaign |
| GET | `/api/campaigns/{cid}/recipients` | Recipients |
| POST | `/api/campaigns/{cid}/resume` | Resume |
| GET | `/api/segments` | List Segments |
| POST | `/api/segments` | Create Segment |
| DELETE | `/api/segments/{sid}` | Delete Segment |
| PUT | `/api/segments/{sid}` | Update Segment |

## Course Outreach

| Method | Path | Summary |
|---|---|---|
| GET | `/api/campaigns/{cid}/mergo-export` | Mergo-ready recipient file. Upload to Google Drive, open as a Google Sheet, then send with Mergo. |
| GET | `/api/outreach` | List Outreach |
| POST | `/api/outreach/launch` | Launch |
| POST | `/api/outreach/preview` | Preview |
| POST | `/api/outreach/test-email` | Render the sample mail for a real matching student; optionally email it to yourself. |
| GET | `/api/outreach/{oid}` | Get Outreach |

## Courses

| Method | Path | Summary |
|---|---|---|
| GET | `/api/courses` | List Courses |
| POST | `/api/courses` | Create Course |
| DELETE | `/api/courses/{course_id}` | Courses with leads are archived (history must be preserved); unused courses are removed. |
| GET | `/api/courses/{course_id}` | Get Course |
| PATCH | `/api/courses/{course_id}` | Update Course |

## Employees

| Method | Path | Summary |
|---|---|---|
| GET | `/api/employees` | List Employees |
| POST | `/api/employees` | Create Employee |
| GET | `/api/employees/me` | My Profile |
| GET | `/api/employees/{emp_id}` | Get Employee |
| PATCH | `/api/employees/{emp_id}` | Update Employee |
| GET | `/api/employees/{emp_id}/assignment-history` | Assignment History |
| POST | `/api/employees/{emp_id}/login` | Create or reset the employee's dashboard login. |

## Follow-Ups

| Method | Path | Summary |
|---|---|---|
| GET | `/api/follow-ups` | List Follow Ups |
| POST | `/api/follow-ups` | Create Follow Up |
| GET | `/api/follow-ups/rules` | List Rules |
| POST | `/api/follow-ups/rules` | Create Rule |
| PUT | `/api/follow-ups/rules/{rid}` | Update Rule |
| GET | `/api/follow-ups/rules/{rid}/eligible` | Preview which leads currently qualify for this follow-up rule. |
| POST | `/api/follow-ups/rules/{rid}/mergo-export` | Mergo-ready file of the students who currently qualify. Records the follow-up so they aren't exported twice |
| POST | `/api/follow-ups/rules/{rid}/run` | Run |
| PATCH | `/api/follow-ups/{fid}` | Update Follow Up |

## Health

| Method | Path | Summary |
|---|---|---|
| GET | `/api/health` | Health |

## Imports

| Method | Path | Summary |
|---|---|---|
| GET | `/api/imports` | List Jobs |
| POST | `/api/imports` | Upload |
| GET | `/api/imports/{job_id}` | Get Job |
| POST | `/api/imports/{job_id}/commit` | Commit |
| GET | `/api/imports/{job_id}/errors` | Errors |
| POST | `/api/imports/{job_id}/mapping` | Remap |
| GET | `/api/imports/{job_id}/original` | Original |
| GET | `/api/imports/{job_id}/rows` | Rows |
| PATCH | `/api/imports/{job_id}/rows/{row_id}` | Fix Row |

## Integrations & Settings

| Method | Path | Summary |
|---|---|---|
| GET | `/api/audit-logs` | Audit Logs |
| GET | `/api/integrations` | Integrations |
| POST | `/api/mergo/import` | Import a Mergo campaign sheet (downloaded from Google Sheets) or a generic engagement report. |
| GET | `/api/public/unsubscribe` | Unsubscribe |
| GET | `/api/settings` | Get App Settings |
| PATCH | `/api/settings` | Patch Settings |
| GET | `/api/suppression` | Suppression |
| POST | `/api/suppression` | Add Suppression |
| GET | `/api/webhooks/whatsapp` | Whatsapp Verify |
| POST | `/api/webhooks/whatsapp` | Whatsapp Webhook |

## Jobs

| Method | Path | Summary |
|---|---|---|
| GET | `/api/jobs` | List Jobs |
| POST | `/api/jobs` | Create Job |
| GET | `/api/jobs/{jid}` | Get Job |
| PUT | `/api/jobs/{jid}` | Update Job |
| GET | `/api/jobs/{jid}/applications` | Applications |
| POST | `/api/jobs/{jid}/applications` | Shortlist |
| PATCH | `/api/jobs/{jid}/applications/{aid}` | Update Application |
| GET | `/api/jobs/{jid}/eligible-students` | Students matching the job's qualification and passing-batch criteria. |
| GET | `/api/jobs/{jid}/jd` | Download Jd |
| POST | `/api/jobs/{jid}/jd` | Upload Jd |

## Leads

| Method | Path | Summary |
|---|---|---|
| GET | `/api/leads` | Employees automatically see only their own leads. |
| POST | `/api/leads/excel-update` | Upload an edited leads Excel. apply=false -> preview of changes only; apply=true -> save them. |
| GET | `/api/leads/export` | Export leads to Excel. Employees can export only their own leads, and only if permitted. |
| POST | `/api/leads/from-students` | Create course-specific leads for selected students (or every student matching a filter). |
| GET | `/api/leads/ids` | Lead Ids |
| GET | `/api/leads/statuses` | Statuses |
| GET | `/api/leads/{lead_id}` | Get Lead |
| PATCH | `/api/leads/{lead_id}` | Status/interest updates. Ownership can NOT be changed here (see /api/assignments/reassign). |
| POST | `/api/leads/{lead_id}/activities` | Record a note, call or conversation. |
| POST | `/api/leads/{lead_id}/send` | Send an individual email / WhatsApp template to a lead the user is authorized for (consent enforced). |

## Students

| Method | Path | Summary |
|---|---|---|
| GET | `/api/students` | List Students |
| POST | `/api/students` | Create Student |
| POST | `/api/students/bulk-update` | Bulk Update |
| GET | `/api/students/duplicates` | Groups of students sharing the same mobile number (emails are unique per tenant by constraint). |
| GET | `/api/students/export` | Export Students |
| POST | `/api/students/export` | Export Students Advanced |
| GET | `/api/students/facets` | Facets |
| POST | `/api/students/search` | Advanced AND/OR filter search (see services/segmentation.py for the filter format). |
| POST | `/api/students/search/ids` | Search Ids |
| GET | `/api/students/{student_id}` | Get Student |
| PATCH | `/api/students/{student_id}` | Update Student |
| POST | `/api/students/{student_id}/erase` | DPDP right to erasure. Irreversible: removes the student's personal data everywhere, keeps anonymous stats. |

## Test Outbox

| Method | Path | Summary |
|---|---|---|
| GET | `/api/outbox` | List Outbox |
| GET | `/api/outbox/{mid}` | Get Message |
| GET | `/api/outbox/{mid}/attachments/{index}` | Get Attachment |
