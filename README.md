# Blip

Blip is a private dashboard for monitoring up to five public HTTP(S) sites.

## Run locally

Use Python 3.12 and a Postgres database. Copy `.env.example` to `.env` and set `DATABASE_URL` to the database connection string. Generate separate ASCII values for `OWNER_PASSWORD` and `CRON_SECRET`, for example with `openssl rand -hex 24`. Blip creates its tables on startup, so the database role needs permission to create tables in its schema.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
set -a
source .env
set +a
python -m uvicorn main:app
```

Open `http://127.0.0.1:8000` and sign in with the username `owner` and your `OWNER_PASSWORD`.

To check the saved sites, send a bearer-authenticated request with a unique ID. Reuse the ID to retry delivery of the same run.

```sh
curl --fail-with-body --request POST \
  --header "Authorization: Bearer $CRON_SECRET" \
  --header "X-Blip-Run-Id: local-$(date +%s)" \
  http://127.0.0.1:8000/api/cron
```

## Tests

Set `TEST_DATABASE_URL` to a direct connection string for a separate Postgres test database and export it as above. The test role needs permission to create schemas. The suite uses temporary schemas and controlled DNS answers.

```sh
python -m pytest -q
```

## Vercel Hobby deployment

1. Create a Neon Free project. Copy its pooled Postgres connection string, including the SSL parameters. [Connect from any application](https://neon.com/docs/connect/connect-from-any-app)
2. Import the repository into a Vercel Hobby project. Vercel detects FastAPI and serves `main.py` as one Python function. [Deploy a FastAPI app](https://vercel.com/docs/frameworks/backend/fastapi)
3. Set `DATABASE_URL`, `OWNER_PASSWORD`, and `CRON_SECRET` for the Vercel Production environment and deploy. Use the same Neon database when redeploying so the saved sites and their checks persist.
4. Under **Settings → Functions → Function Regions**, choose the region closest to your Neon database and redeploy. For Neon in Singapore, use `sin1`. [Vercel function regions](https://vercel.com/docs/functions/configuring-functions/region)

## Schedule checks

Vercel runs `blip-checks` from [`vercel.json`](vercel.json). It sends `POST /api/cron` at minutes 7, 22, 37, and 52 of each hour in India Standard Time (IST), with up to 15 minutes of timing variation on Hobby. Each run checks all saved sites. [Vercel Schedules limits](https://vercel.com/docs/schedules/limits)

### Set up Vercel Schedules

1. In the Vercel project, open **Settings → Environment Variables** and confirm `CRON_SECRET` is available in **Production**. Vercel sends the secret from the current deployment as the bearer token. [Vercel path authentication](https://vercel.com/docs/schedules/handle-runs#which-cron-secret-value-vercel-sends)
2. Push the commit containing `vercel.json` to the production branch, then wait for its deployment to become **Ready** and **Current**. That deployment registers `blip-checks` automatically. [Vercel schedule configuration](https://vercel.com/docs/schedules/configuration)
3. In **Observability → Schedules**, select **Production** and open **blip-checks**. If disabled, choose **⋯ → Enable** next to **Run Schedule**. Click **Run Schedule** to test the connection and confirm the dashboard shows a new check timestamp. Look in **Execution History** for a successful automatic run after the next scheduled window. [Managing Vercel Schedules](https://vercel.com/docs/schedules/manage)

### Run a check manually in GitHub

In GitHub's repository secrets, keep `BLIP_APP_URL` set to the production HTTPS origin and `CRON_SECRET` set to the same value as in Vercel. Open **Actions → Check sites → Run workflow** to collect a new sample. Re-running an existing workflow run reuses its run ID. [GitHub Actions variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables#default-environment-variables)

### How to read the results

Successful checks taking less than 2 seconds are UP. At 2 seconds or longer they are SLOW. A failure is retried once after 2 seconds and becomes DOWN if the retry fails. The dashboard shows timestamps in IST and calculates uptime from completed checks in the last 24 hours. The chart leaves gaps at DOWN results and when 30 minutes or more elapse between observations.

## Manual test run

Add these public test endpoints for a short smoke test, then remove them.

| URL | Expected result |
| --- | --- |
| `https://httpbingo.org/status/204` | UP if it responds in under 2 seconds |
| `https://httpbingo.org/delay/3` | SLOW if it responds after 3 seconds within the 5-second timeout |
| `https://httpbingo.org/status/503` | DOWN with HTTP 503 after one retry |
| `https://expired.badssl.com/` | DOWN with `TLS certificate validation failed` |

[HTTPBingo endpoints](https://httpbingo.org/) · [BadSSL test cases](https://badssl.com/)

1. In **Actions → Check sites**, click **Run workflow**. Refresh Blip after the run finishes. Check the status and timestamp for each row, then open **Response time** on the healthy and slow rows to see their latency points.
2. Leave the dashboard closed and wait for an automatic run in Vercel **Schedules → blip-checks → Execution History**. Open Blip after it finishes and confirm the timestamps advanced.
3. To check **Stale** immediately, point the local app's `DATABASE_URL` at a disposable Postgres database. Add the HTTPBingo 204 URL and trigger a check with the local curl command above. Run this SQL in that database, then reload the local dashboard. The last status and timestamp should still appear alongside **Stale**.

   ```sql
   UPDATE site_checks
   SET checked_at = now() - interval '46 minutes'
   WHERE site_id = (SELECT id FROM sites WHERE url = 'https://httpbingo.org/status/204');
   ```

4. Select **Run Schedule** for `blip-checks` in Vercel. Confirm the run succeeds and the dashboard shows another new timestamp.
5. With the expired BadSSL row still present, query its latest result in the app database using the Neon SQL Editor. Expect `DOWN`, `certificate`, `failed`, and `NULL` for the HTTP status.

   ```sql
   SELECT c.status, c.error_category, c.retry_outcome, c.http_status
   FROM site_checks AS c
   JOIN sites AS s ON s.id = c.site_id
   WHERE s.url = 'https://expired.badssl.com/'
   ORDER BY c.checked_at DESC
   LIMIT 1;
   ```
