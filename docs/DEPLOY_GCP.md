# Deploying the CRM to Google Cloud (Mumbai)

This puts the CRM online at an `https://` address the whole team can use, with data kept in India.

| Part | Google Cloud service | What it does |
|---|---|---|
| App (backend and web pages) | **Cloud Run** | Runs the `Dockerfile` image and scales up and down by itself |
| Database | **Cloud SQL for PostgreSQL 16** | Daily backups and point-in-time restore |
| Uploaded files and the test outbox | **Cloud Storage** bucket, mounted at `/mnt/files` | |
| Passwords and keys | **Secret Manager** | |
| Scheduled jobs | **Cloud Scheduler** | Calls `/api/internal/cron/email` every minute and `/api/internal/cron/mergo` every 10 minutes |
| Faster Gmail replies | **Pub/Sub** push | Optional |

Everything runs in the **asia-south1 (Mumbai)** region.

**You don't need Docker on this PC.** Google Cloud Build builds the image from the repository.

## Cost

These are approximate. Check https://cloud.google.com/pricing before you start.

- **Free trial:** new accounts get **$300 of credit for 90 days**. A card is needed to sign up, but it isn't charged unless you choose to upgrade.
- **Small team:** about **$15–25 a month**.
  - Cloud SQL `db-f1-micro` with 10 GB is about $10–15.
  - Cloud Run is roughly $0–10.
  - Storage, secrets, scheduler and Pub/Sub cost under $2.
- **Customers needing high availability:** about **$80–160 a month**. This means a dedicated-core Cloud SQL instance with a standby copy (`--availability-type=REGIONAL`).
- **The Gmail API is free.** Google Workspace still allows about **2,000 sent emails per mailbox per day**.

## 0. One-time setup on this PC

1. Install the Google Cloud CLI:

   ```powershell
   winget install Google.CloudSDK
   ```

2. Open a new PowerShell window and sign in:

   ```powershell
   gcloud auth login
   ```

3. Set these values. Use the project you made for Gmail, or a new one:

   ```powershell
   $PROJECT = "your-project-id"
   $REGION  = "asia-south1"
   $SERVICE = "azisly-crm"
   gcloud config set project $PROJECT
   gcloud config set run/region $REGION
   $PROJECT_NUMBER = gcloud projects describe $PROJECT --format="value(projectNumber)"
   $URL = "https://$SERVICE-$PROJECT_NUMBER.$REGION.run.app"   # the CRM's address after deployment
   $URL
   ```

4. Turn on the services:

   ```powershell
   gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com cloudscheduler.googleapis.com storage.googleapis.com gmail.googleapis.com pubsub.googleapis.com
   ```

You'll use this helper to make random keys. It uses the project's Python:

```powershell
function New-Key { & D:\Azisly\backend\.venv\Scripts\python -c "import secrets; print(secrets.token_urlsafe(48))" }
```

## 1. Database (Cloud SQL, Mumbai)

1. Create the database server. This takes about 10 minutes:

   ```powershell
   gcloud sql instances create azisly-db --database-version=POSTGRES_16 --region=$REGION --edition=ENTERPRISE --tier=db-f1-micro --storage-size=10GB --storage-auto-increase --backup-start-time=20:30 --enable-point-in-time-recovery
   ```

   `20:30` UTC is 2:00 AM in India.

2. Create the database and a user with a random password:

   ```powershell
   gcloud sql databases create azisly --instance=azisly-db
   $DB_PASS = New-Key
   gcloud sql users create azisly --instance=azisly-db --password=$DB_PASS
   ```

Keep this PowerShell window open: `$DB_PASS` is used in steps 3 and 4.

## 2. File storage and the app's own service account

1. Create the bucket for files:

   ```powershell
   $BUCKET = "$PROJECT-crm-files"
   gcloud storage buckets create gs://$BUCKET --location=$REGION --uniform-bucket-level-access --public-access-prevention
   ```

2. Create the service account the app runs as, and give it only the access it needs:

   ```powershell
   gcloud iam service-accounts create azisly-crm --display-name="Azisly CRM"
   $SA = "azisly-crm@$PROJECT.iam.gserviceaccount.com"
   gcloud projects add-iam-policy-binding $PROJECT --member="serviceAccount:$SA" --role=roles/cloudsql.client
   gcloud projects add-iam-policy-binding $PROJECT --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor
   gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:$SA" --role=roles/storage.objectAdmin
   ```

## 3. Secrets (Secret Manager)

1. Add the helper that stores a secret without printing it. It writes the value without a trailing newline, then deletes the temporary file:

   ```powershell
   function Set-CrmSecret($Name, $Value) {
     $f = New-TemporaryFile
     [IO.File]::WriteAllText($f, $Value)
     gcloud secrets describe $Name *> $null
     if ($?) { gcloud secrets versions add $Name --data-file=$f } else { gcloud secrets create $Name --data-file=$f --replication-policy=user-managed --locations=$REGION }
     Remove-Item $f
   }
   ```

2. Store the database address and the app's keys:

   ```powershell
   $CONN = "${PROJECT}:${REGION}:azisly-db"
   Set-CrmSecret crm-database-url "postgresql+psycopg://azisly:$DB_PASS@/azisly?host=/cloudsql/$CONN"
   Set-CrmSecret crm-secret-key (New-Key)
   Set-CrmSecret crm-cron-token (New-Key)
   Set-CrmSecret crm-push-token (New-Key)
   Set-CrmSecret crm-token-key (& D:\Azisly\backend\.venv\Scripts\python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
   ```

3. **Type these two yourself.** Read each value without showing it on screen:

   ```powershell
   Set-CrmSecret crm-smtp-password (Read-Host "Gmail app password" -MaskInput)
   Set-CrmSecret crm-gmail-client-secret (Read-Host "Gmail OAuth client secret" -MaskInput)
   ```

   `-MaskInput` needs PowerShell 7. In Windows PowerShell 5.1, type the value straight into the command instead.

## 4. Copy your current data into Cloud SQL

**Do this before the first deployment.** On its first start the app would otherwise create an empty company, and the copy refuses to run into a database that already has data.

1. Download the **Cloud SQL Auth Proxy** for Windows (64-bit) from https://cloud.google.com/sql/docs/postgres/sql-proxy#install. Save it as `D:\Azisly\cloud-sql-proxy.exe`.

2. Start the proxy. In a separate window:

   ```powershell
   gcloud auth application-default login
   D:\Azisly\cloud-sql-proxy.exe "${PROJECT}:${REGION}:azisly-db" --port 5433
   ```

3. Back in the first window, stop the local CRM first, then run the copy:

   ```powershell
   cd D:\Azisly\backend
   $env:TARGET_DATABASE_URL = "postgresql+psycopg://azisly:$DB_PASS@127.0.0.1:5433/azisly"
   .\.venv\Scripts\python scripts\copy_sqlite_to_postgres.py
   Remove-Item Env:TARGET_DATABASE_URL
   ```

   The script:
   - creates the tables;
   - copies every row, keeping all ids, so leads, assignments and emails stay linked;
   - checks that the row counts match.

   It was tested locally with the full current database: 124,848 rows.

4. Upload the stored files: imports, job descriptions and the test outbox.

   ```powershell
   gcloud storage cp --recursive D:\Azisly\backend\storage\* gs://$BUCKET/
   ```

5. Close the proxy window.

## 5. Non-secret settings

1. Copy the example settings file:

   ```powershell
   Copy-Item D:\Azisly\deploy\gcp\env.example.yaml D:\Azisly\deploy\gcp\env.local.yaml
   ```

2. Edit `deploy/gcp/env.local.yaml`. This file is git-ignored.
   - Replace `https://CRM-ADDRESS` with the value of `$URL`.
   - Set `SEED_ADMIN_EMAIL` to your admin login email. Otherwise an extra admin user is created.
   - Set `TEST_ALLOWED_RECIPIENTS` to your test inboxes.
   - Set the SMTP sender details and `GMAIL_CLIENT_ID`.
   - Keep `ALLOW_REAL_SENDING: "false"`. The test-mode lock works exactly as it does on this PC.

## 6. Deploy

From `D:\Azisly`:

```powershell
cd D:\Azisly
gcloud run deploy $SERVICE --source . --region $REGION `
  --service-account $SA --allow-unauthenticated `
  --execution-environment gen2 --cpu 1 --memory 1Gi --min-instances 0 --max-instances 3 --timeout 900 `
  --add-cloudsql-instances "${PROJECT}:${REGION}:azisly-db" `
  --add-volume name=files,type=cloud-storage,bucket=$BUCKET --add-volume-mount volume=files,mount-path=/mnt/files `
  --env-vars-file deploy/gcp/env.local.yaml `
  --set-secrets "DATABASE_URL=crm-database-url:latest,SECRET_KEY=crm-secret-key:latest,TOKEN_ENCRYPTION_KEY=crm-token-key:latest,CRON_TOKEN=crm-cron-token:latest,GMAIL_PUSH_TOKEN=crm-push-token:latest,SMTP_PASSWORD=crm-smtp-password:latest,GMAIL_CLIENT_SECRET=crm-gmail-client-secret:latest"
```

- The first build takes about 5–10 minutes.
- Later code updates use the same command.
- The app refuses to start if a production setting is unsafe, for example a missing key or a non-https address. The reason is shown in the Cloud Run logs.
- To check it's running, open `$URL/api/health`. It should show `"test_mode": true`.

## 7. Scheduled jobs (Cloud Scheduler)

Cloud Run only gives the app CPU while it's answering a request. That's why the Mergo sync, Gmail checks and 9 AM report are triggered from outside (`RUN_BACKGROUND_JOBS=false`).

```powershell
$CRON = gcloud secrets versions access latest --secret=crm-cron-token
gcloud scheduler jobs create http crm-email --location=$REGION --schedule="* * * * *" --time-zone="Asia/Kolkata" --http-method=POST --uri="$URL/api/internal/cron/email" --headers="X-Cron-Token=$CRON"
gcloud scheduler jobs create http crm-mergo --location=$REGION --schedule="*/10 * * * *" --time-zone="Asia/Kolkata" --http-method=POST --uri="$URL/api/internal/cron/mergo" --headers="X-Cron-Token=$CRON"
Remove-Variable CRON
```

Cloud Scheduler includes 3 free jobs per billing account.

## 8. Gmail on the cloud address

1. Go to **Google Cloud → APIs & Services → Credentials → your OAuth client**. Add this redirect URI: `https://<CRM address>/api/gmail/oauth/callback`.

2. **Pub/Sub push (optional, for faster replies):** create a push subscription on the `gmail-crm` topic:

   ```powershell
   $PUSH = gcloud secrets versions access latest --secret=crm-push-token
   gcloud pubsub subscriptions create gmail-crm-push --topic=gmail-crm --push-endpoint="$URL/api/gmail/push?token=$PUSH"
   Remove-Variable PUSH
   ```

   Then set `GMAIL_PUBSUB_TOPIC: projects/<project>/topics/gmail-crm` in `env.local.yaml` and deploy again.

3. Sign in to the CRM at `$URL` and go to **Settings → Integrations → Gmail → Connect Gmail**.

4. Change `EMAIL_MODE: gmail` in `env.local.yaml` and deploy again.

Opens and clicks are now tracked, because students' mail apps can reach `TRACKING_BASE_URL`.

## Custom domain (for example crm.azisly.ai)

Start with the `run.app` address, then pick one of these:

- **Cloud Run domain mapping:** free, but not offered in every region. Check that asia-south1 is listed in the Cloud Run docs.
- **An external HTTPS load balancer:** about $18 a month. Use it when customers need their own domains, or Cloud Armor protection.

After switching, update `PUBLIC_APP_URL`, `CORS_ORIGINS`, `TRACKING_BASE_URL` and `GMAIL_REDIRECT_URI`, plus the OAuth redirect URI, the scheduler URIs and the push endpoint. Then deploy again.

## Backups and restore

- **Automatic:** Cloud SQL takes a daily backup and keeps point-in-time recovery logs (7 days by default).
- **Restore to a new instance:**

  ```powershell
  gcloud sql instances clone azisly-db azisly-db-restore --point-in-time "2026-12-01T10:00:00Z"
  ```

- **Files:** consider turning on object versioning for the bucket:

  ```powershell
  gcloud storage buckets update gs://$BUCKET --versioning
  ```

## Selling the CRM to other companies

- **Shared (multi-tenant).** Every table is already separated by company (`tenant_id`), so one deployment can serve several companies. This is cheapest to run.
- **Dedicated, per customer.** Repeat this guide in a separate Google Cloud project for each larger customer. Each gets its own database, keys and region. Enterprise buyers often ask for this in security reviews.
- **Gmail for customers:**
  - Today the OAuth consent screen is *Internal*, which allows azisly.ai accounts only.
  - To let other companies' mailboxes connect, the app must become *External* and pass Google's OAuth verification.
  - Because it reads mail (`gmail.readonly`, a restricted scope), it also needs a yearly third-party security assessment (CASA), which takes time and money.
  - Alternative: each dedicated customer creates their own *Internal* OAuth client in their own Google Workspace. No verification is needed.
- **More than about 2,000 emails a day:** add a bulk sending service such as Amazon SES (about $0.10 per 1,000 emails), or use several sending mailboxes.
- **Data protection (India DPDP Act):**
  - Data stays in Mumbai.
  - Consent and unsubscribe are recorded.
  - Secrets are encrypted.
  - Actions are audit-logged.
  - Add a privacy policy and a data processing agreement for customers.
