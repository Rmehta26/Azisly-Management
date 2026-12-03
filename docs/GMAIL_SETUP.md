# Gmail setup: sending and Email Status Tracking

The CRM sends student emails through the company Gmail account with the Gmail API (OAuth 2.0). It then detects replies and bounces in that mailbox. Opens and clicks are tracked with a tracking image and tracked links that point back to the CRM.

You need a Google Cloud project, created once by a Google Workspace admin of azisly.ai.

## 1. Google Cloud project and APIs

1. Go to https://console.cloud.google.com/ and create a project, for example **Azisly CRM**.
2. Under **APIs & Services → Library**, enable both of these:
   - **Gmail API**
   - **Cloud Pub/Sub API**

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
