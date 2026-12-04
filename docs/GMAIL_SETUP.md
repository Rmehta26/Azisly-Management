# Gmail setup: sending and Email Status Tracking

The CRM sends student emails through the company Gmail account with the Gmail API (OAuth 2.0). It then detects replies and bounces in that mailbox. Opens and clicks are tracked with a tracking image and tracked links that point back to the CRM.

You need a Google Cloud project, created once by a Google Workspace admin of azisly.ai.

## 1. Google Cloud project and APIs

1. Go to https://console.cloud.google.com/ and create a project, for example **Azisly CRM**.
2. Under **APIs & Services → Library**, enable all of these:
   - **Gmail API**
   - **Cloud Pub/Sub API**
   - **Google Sheets API** and **Google Drive API**, for the salespeople's Google Sheets (see the end of this guide)

These APIs are free. No billing account or prepayment is needed.

## 2. OAuth consent screen

1. Go to **APIs & Services → OAuth consent screen**.
2. Set **User type** to **Internal**. This needs Google Workspace. Only azisly.ai accounts can connect, and Google review isn't needed.
3. Enter the app name (Azisly CRM), a support email and a developer contact.
4. Add these scopes:
   - `gmail.send`
   - `gmail.readonly`
   - `pubsub`
   - `openid`
   - `email`
   - `drive.file`: lets the CRM see only the Google Sheets it creates itself, not the rest of Drive
   - `gmail.compose`: lets the CRM create the Gmail draft (message + course brochure) that Mergo sends

## 3. OAuth client

1. Go to **APIs & Services → Credentials → Create credentials → OAuth client ID**, then choose **Web application**.
2. Under **Authorised redirect URIs**, add `http://localhost:8000/api/gmail/oauth/callback`.
   - Once the CRM has a public address, also add `https://<your-crm-address>/api/gmail/oauth/callback`.
3. Copy the **Client ID** and **Client secret**.

## 4. Pub/Sub, so replies show up within about a minute

1. Go to **Pub/Sub → Topics → Create topic**, for example `gmail-crm`. Its full name is `projects/<project-id>/topics/gmail-crm`.
2. Open the topic, then **Permissions → Add principal**:
   - Principal: `gmail-api-push@system.gserviceaccount.com`
   - Role: **Pub/Sub Publisher**

   Without this step, Gmail can't post to the topic.
3. Create a subscription on the topic.
   - **While the CRM runs on a computer (localhost):** choose **Pull**, for example `gmail-crm-pull`. Then, under the subscription's **Permissions**, give the Gmail account you'll connect (the company mailbox) the role **Pub/Sub Subscriber**.
   - **Once the CRM has a public HTTPS address:** you can use **Push** instead, with the endpoint `https://<your-crm-address>/api/gmail/push?token=<GMAIL_PUSH_TOKEN>`.

Even without Pub/Sub, the CRM reads the mailbox history every `GMAIL_SYNC_MINUTES` (default 15), so nothing is missed. Pub/Sub only makes it faster.

## 5. Settings in `backend/.env`

```
EMAIL_MODE=gmail
GMAIL_CLIENT_ID=<client id>.apps.googleusercontent.com
GMAIL_CLIENT_SECRET=<client secret>
GMAIL_REDIRECT_URI=http://localhost:8000/api/gmail/oauth/callback
GMAIL_PUBSUB_TOPIC=projects/<project-id>/topics/gmail-crm
GMAIL_PUBSUB_SUBSCRIPTION=projects/<project-id>/subscriptions/gmail-crm-pull
GMAIL_SYNC_MINUTES=15
TOKEN_ENCRYPTION_KEY=<generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
TRACKING_BASE_URL=http://localhost:8000
DAILY_REPORT_HOUR=9
```

Keep `ALLOW_REAL_SENDING=false` and `TEST_ALLOWED_RECIPIENTS` exactly as they are. The test-mode lock also applies to Gmail: only allow-listed inboxes get real email, and every other message stays in the Test Outbox.

Restart the CRM, then go to **Settings → Integrations → Gmail → Connect Gmail**. Sign in as the company mailbox and allow access. The page confirms "Gmail connected".

## 6. Opens and clicks need a public address

The tracking image and tracked links point to `TRACKING_BASE_URL`.

- Gmail loads images through Google's servers, so **opens are never detected while the CRM is only on localhost**.
- Tracked links only work on the same computer.

For real use, put the CRM on a public HTTPS address (a server, or a tunnel such as Cloudflare Tunnel) and set `TRACKING_BASE_URL` to that address.

## What each status means

| Status | Meaning |
|---|---|
| SENT | Gmail accepted the message. **This is not proof of delivery.** |
| DELIVERY UNKNOWN | Shown for every sent email until a bounce arrives. Delivery can't be verified. |
| OPENED | The tracking image was loaded. This is an **estimate**: image proxies, privacy features and blocked images all affect it. |
| CLICKED | A tracked link was followed. |
| REPLIED | A reply from the student arrived in the connected mailbox. |
| BOUNCED | A delivery-failure notice arrived. The address is marked invalid until someone verifies it. |
| FAILED | Gmail refused the message, or it couldn't be sent. |

Opening an email never marks a lead as "Interested". That remains a salesperson's decision.

## Security

- **Encrypted token:** the refresh token is encrypted (Fernet, `TOKEN_ENCRYPTION_KEY`) and is never shown in the app or in API responses.
- **Who can do what:**
  - Only admins can connect or disconnect Gmail.
  - Employees can email and see the activity only of students whose lead they own.
- **Records kept:**
  - Every email records the employee who sent it.
  - Connecting and disconnecting are audit-logged.
- **Consent:**
  - Students who unsubscribed or opted out, and addresses on the suppression list, are never emailed.
  - Every email carries an unsubscribe link and a List-Unsubscribe header.

## Google Sheets for salespeople

After Gmail is connected with the `drive.file` permission, open **Settings → Integrations → Google Sheets for salespeople** and click **Switch on**. If Gmail was connected before this feature existed, click **Reconnect Gmail** once and allow the new permission.

How it works:

- **One sheet per salesperson.** The CRM creates a Google Sheet in the company account for each salesperson with leads. It shares the sheet with their company email as an editor. In test mode, Google doesn't send the "shared with you" email; the link is shown on their dashboard instead.
- **Editable columns.** The orange columns are the ones the salesperson edits:
  - Lead Status, Interest Level, Contacted Via and Follow-up Via are dropdowns with the same choices as the CRM.
  - Last Contacted and Next Follow-up are date cells; double-click one to open the calendar.
  - Notes is free text.
  - Other columns show a warning if someone edits them, because the CRM rewrites them.
- **Syncing.** Every 2 minutes, or when someone clicks **Sync now**:
  1. The CRM reads the sheet and saves the salesperson's changes for their own leads only.
  2. It rewrites the sheet from the CRM: new leads appear and reassigned leads disappear.
  3. The **CRM check** column says "Saved" or explains why a row wasn't saved.
- **Dashboards.** The admin and employee dashboards read the CRM, so they show the changes after the next sync.
- **Without Google.** The Excel download has the same dropdowns and date checks. Upload it from the dashboard or the Leads page.

## One-click Mergo (course outreach)

Needs Gmail connected with `drive.file` and `gmail.compose` (click **Reconnect Gmail** once if it was connected earlier).

1. In **Courses**, upload the course brochure (PDF, Word, PowerPoint or image, up to 20 MB).
2. In **Course Outreach**, pick the course and the batch, choose **Send with Mergo**, check the sample mail and launch.
3. The CRM then, in the connected Google account:
   - creates a Google Sheet with every recipient (one tab per day of up to `mergo_batch_size` rows, Gmail's daily limit);
   - creates a Gmail draft with the subject and message (placeholders turned into Mergo tags such as `{{First Name}}`) and the brochure attached;
   - links the sheet to the outreach, so Mergo's **Merge status** (opens, clicks, replies) is read back by itself.
4. Click **Open the Mergo Google Sheet**, then **Extensions → Mergo → Start mail merge**, pick the draft and click **Send**. Mergo has no API, so this last click stays in Google.

Test mode (`ALLOW_REAL_SENDING=false`): the sheet holds only the allowed test inboxes, so Mergo can't reach real students.
