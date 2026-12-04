# Azisly.ai CRM: hands-on test checklist

Test mode is on (`ALLOW_REAL_SENDING=false`), so no real student is contacted. Only these inboxes receive real email:

- **Test lead:** mehtarashmi26@gmail.com (student "Rashmi Mehta (TEST)")
- **Team inboxes:** rashmi@, yatin@, eshna@ and shrijan@azisly.ai

Every other email is kept in **Settings → Test Outbox** instead of being sent.

Open http://localhost:8000. Tick each box as you go. If something doesn't match "Expect", take a screenshot.

## 1. Log in and look around (admin)

- [ ] Log in as admin. **Expect:** the Dashboard shows totals for students, leads and courses, with charts.
- [ ] Open each page in the menu: Course Outreach, Students, Import, Courses, Leads, Assign, Team, Campaigns, Follow-ups, Reports, Settings. **Expect:** every page opens with no red error box.

## 2. Students and courses

- [ ] Students → search `TEST`. **Expect:** "Rashmi Mehta (TEST)" with mehtarashmi26@gmail.com.
- [ ] Open her profile. **Expect:** her course leads (BDM, AI Corporate Analyst, CATF), status history and emails.
- [ ] Course Outreach → pick a course and a passing batch. **Expect:** matching students are listed. Nothing is sent to them.

## 3. Assigning leads (one salesperson per student)

- [ ] Assign → pick CATF, filter to the test student, and preview assigning to Rashmi. **Expect:** the preview shows the lead going to Rashmi. A student is never split between two salespeople.
- [ ] Confirm. **Expect:** rashmi@azisly.ai receives "New Leads Assigned to You" with the Excel attached and the Google Sheet link.

## 4. Salesperson's Excel

- [ ] Open the attached Excel. **Expect:**
  - the orange columns have dropdowns: Lead Status, Interest Level, Contacted Via, Follow-up Via;
  - date cells reject anything that isn't a date (type e.g. `20-12-2026 15:30`);
  - a "How to update" tab.
- [ ] Change a status, add a note, set Next Follow-up and save. Then go to Dashboard → **Upload updated Excel** → Check changes → Apply. **Expect:** the changes are listed before saving, then shown on the lead and in Follow-ups.

## 5. Salesperson's Google Sheet

- [ ] Open Rashmi's sheet from Settings → Integrations → "Google Sheets for salespeople" → Open, or from the link in the email.
- [ ] Change a lead's Lead Status from the dropdown, double-click **Next Follow-up** and pick a date in the calendar, and type a Note.
- [ ] Wait up to 2 minutes, or click **Sync now** on the dashboard or in Integrations. **Expect:**
  - the CRM check column says "Saved …";
  - the lead's status, follow-up and note show on the admin dashboard, Leads and the student profile.
- [ ] Type a Last Contacted date in the future and sync. **Expect:** "Not saved: Last Contacted can't be in the future", and the CRM keeps the old value.

## 6. Email tracking (test lead only)

- [ ] On the test student's profile, send an email that contains a link. **Expect:**
  - mehtarashmi26@gmail.com receives it (check Spam too);
  - the status is SENT.
- [ ] Reply to it from mehtarashmi26@gmail.com. **Expect:** within about 5 minutes the status becomes RESPONDED. Opens and clicks are only estimates while the CRM runs on localhost.
- [ ] Dashboard → Email tracking. **Expect:** the email appears, and the course, student, status and employee filters work.

## 7. Campaigns and follow-ups

- [ ] Create a small email campaign for one course and send it. **Expect:**
  - only allow-listed inboxes receive it;
  - every other student's copy appears in Settings → Test Outbox.
- [ ] Follow-ups. **Expect:** follow-ups from steps 4 and 5 are listed with their channel (Call, WhatsApp, Email, Meeting).

## 8. Reports

- [ ] Reports. **Expect:** figures per course, per employee and per status.
- [ ] Settings → Integrations → Gmail → **Preview daily report**. **Expect:** a summary of today's email activity. It is sent by itself at 9 AM India time to admins and managers.

## Not testable on this computer yet

- **Open tracking and real-time Pub/Sub replies:** these need the CRM on a public web address. Replies are still caught by the 5-minute mailbox check.
- **WhatsApp:** runs in simulation until WhatsApp Business API details are added.
