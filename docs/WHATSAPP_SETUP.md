# WhatsApp setup: test with your own phone first

The CRM sends WhatsApp messages through Meta's **WhatsApp Business Cloud API**. You can use them from a student's lead, from campaigns, from course outreach and in automatic follow-ups.

While test mode is on (`ALLOW_REAL_SENDING=false`), real WhatsApp messages go **only** to the numbers in `TEST_ALLOWED_WHATSAPP`. Every other student's message is never sent. It is only recorded as *simulated* in that student's history, and in the campaign's results.

## 1. Create the WhatsApp app at Meta (free)

1. Go to https://developers.facebook.com and log in with a Facebook account. Click **My Apps → Create app**.
2. Choose the use case **Connect with customers through WhatsApp**. Name the app, for example **Azisly CRM**, and pick or create your business portfolio.
3. Open **WhatsApp → API Setup**. This page shows:
   - a **test phone number** (the "From" number), which Meta gives you free for testing;
   - the **Phone number ID** for that test number;
   - a **temporary access token** (click *Generate access token*). It expires after **24 hours**.
4. Under **To**, click **Manage phone number list** and add your own WhatsApp number. Enter the code WhatsApp sends you. The test number can message up to 5 verified numbers.
5. Optional check: click **Send message** on that page. You should receive Meta's "Hello World" message on WhatsApp.

## 2. Settings in `backend\.env`

Open the file with `notepad D:\Azisly\backend\.env` and set:

```
WHATSAPP_MODE=production
WHATSAPP_PHONE_NUMBER_ID=<Phone number ID from API Setup>
WHATSAPP_ACCESS_TOKEN=<access token from API Setup>
TEST_ALLOWED_WHATSAPP=<your WhatsApp number, e.g. 9876543210>
```

- Keep `ALLOW_REAL_SENDING=false`. Then only the number(s) in `TEST_ALLOWED_WHATSAPP` get real messages. Separate several numbers with commas.
- The temporary token stops working after 24 hours. When that happens, paste a new one from API Setup and restart the CRM. For a token that doesn't expire, create a **System user** in Meta Business Settings, give it the app and WhatsApp permissions, and generate its token.
- Restart the CRM. **Settings → Integrations → WhatsApp** should show mode `test_allowlist` and "Test numbers allowed: 1".

## 3. Templates

WhatsApp only lets a business start a conversation with an **approved template**.

- **For the first test,** use Meta's ready-made template `hello_world`, language `en_US`, with 0 parameters. Add it under **Settings → WhatsApp templates**.
- **For your own messages,** create templates in Meta under **WhatsApp Manager → Message templates**. An example: "Hi {{1}}, the {{2}} batch starts on …". Approval usually takes minutes to a day. Then add each one in Settings with the same name, language and number of parameters.

## 4. Send a test from the CRM

1. Open the test student's profile, "Rashmi Mehta (TEST)". Click **Edit contact**, type your WhatsApp number, tick **Agreed to receive WhatsApp messages**, and click **Save**.
2. On one of her course leads, click **Manage**, choose **WhatsApp**, template `hello_world`, language `en_US`, and send.
3. **Expect:**
   - the message arrives on your phone;
   - the lead's history shows the WhatsApp message;
   - an untouched lead's status becomes Contacted.

Messages to any other student are recorded as *simulated* in their history and never reach anyone's phone.

## 5. Later: delivery and read ticks, replies

Meta reports delivered and read status, and student replies, to the CRM's webhook: `https://<public CRM address>/api/webhooks/whatsapp`. Set it in the app under **WhatsApp → Configuration**, with `WHATSAPP_VERIFY_TOKEN` and `WHATSAPP_APP_SECRET` in `.env`. This needs the CRM on a public address, so it can't work on localhost.

## Costs

- **Testing:** the test number and up to 5 verified recipients are free.
- **Going live:** you need your own business phone number. Meta then charges per message, by category (marketing, utility and so on). Check Meta's current WhatsApp pricing for India before sending to students.
