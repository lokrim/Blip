# Run and maintain Blip

Start with the [local setup](../README.md#run-locally) to open the dashboard on your machine.

## Run a check locally

Keep Uvicorn running. In a second shell at the repo root, export the same `.env` values and trigger a check. Reuse a run ID when retrying delivery of the same run.

```sh
set -a
source .env
set +a
curl --fail-with-body --request POST \
  --header "Authorization: Bearer $CRON_SECRET" \
  --header "X-Blip-Run-Id: local-$(date +%s)" \
  http://127.0.0.1:8000/api/cron
```

Refresh the dashboard after the request succeeds to see the new results.

## Enable Gemini explanations

Create a key in Google AI Studio for a project on the Free tier. Keep billing disabled and complete free-tier verification if AI Studio asks for it. Set `GEMINI_API_KEY` in `.env` for local use or in Vercel Production for deployment. Restart the local app or redeploy to apply the change. [API keys](https://aistudio.google.com/docs/api-key) · [Free-tier verification](https://aistudio.google.com/docs/verification) · [Gemini 3.5 Flash-Lite pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite)

## Tests

Create a separate PostgreSQL database such as `blip_test`. Set `TEST_DATABASE_URL` in `.env` to its direct connection string. Use a role that can create temporary schemas. In the virtual environment from [Run locally](../README.md#run-locally), install the test dependencies and run the suite.

```sh
python -m pip install -r requirements-dev.txt
set -a
source .env
set +a
python -m pytest -q
```

## Vercel Hobby deployment

1. Create a Neon Free project. Copy its pooled Postgres connection string, including the SSL parameters. [Connect from any application](https://neon.com/docs/connect/connect-from-any-app)
2. Import the repository into a Vercel Hobby project. Vercel detects FastAPI and serves `main.py` as one Python function. [Deploy a FastAPI app](https://vercel.com/docs/frameworks/backend/fastapi)
3. Set `DATABASE_URL`, `OWNER_PASSWORD`, and `CRON_SECRET` in Vercel Production. Add `GEMINI_API_KEY` there to enable explanations, then deploy. Use the same Neon database when redeploying so the saved sites and their checks persist.
4. Under **Settings → Functions → Function Regions**, choose the region closest to your Neon database and redeploy. For Neon in Singapore, use `sin1`. [Vercel function regions](https://vercel.com/docs/functions/configuring-functions/region)

## Schedule checks

Vercel runs `blip-checks` from [`vercel.json`](../vercel.json). It sends `POST /api/cron` at minutes 7, 22, 37, and 52 of each hour in India Standard Time (IST), with up to 15 minutes of timing variation on Hobby. Each run checks all saved sites. [Vercel Schedules limits](https://vercel.com/docs/schedules/limits)

### Set up Vercel Schedules

1. In the Vercel project, open **Settings → Environment Variables** and confirm `CRON_SECRET` is available in **Production**. Vercel sends the secret from the current deployment as the bearer token. [Vercel path authentication](https://vercel.com/docs/schedules/handle-runs#which-cron-secret-value-vercel-sends)
2. Push the commit containing `vercel.json` to the production branch, then wait for its deployment to become **Ready** and **Current**. That deployment registers `blip-checks` automatically. [Vercel schedule configuration](https://vercel.com/docs/schedules/configuration)
3. In **Observability → Schedules**, select **Production** and open **blip-checks**. If disabled, choose **⋯ → Enable** next to **Run Schedule**. Click **Run Schedule** to test the connection and confirm the dashboard shows a new check timestamp. Look in **Execution History** for a successful automatic run after the next scheduled window. [Managing Vercel Schedules](https://vercel.com/docs/schedules/manage)

To pause automatic checks, choose **⋯ → Disable** for `blip-checks`. Use **Enable** to resume. **Run Schedule** and the GitHub workflow can still trigger a check while the schedule is paused. [Managing Vercel Schedules](https://vercel.com/docs/schedules/manage#enable-and-disable-a-schedule)

### Run a check manually in GitHub

In GitHub's repository secrets, keep `BLIP_APP_URL` set to the production HTTPS origin and `CRON_SECRET` set to the same value as in Vercel. Open **Actions → Check sites → Run workflow** to collect a new sample. Re-running an existing workflow run reuses its run ID. [GitHub Actions variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables#default-environment-variables)

## Manual test run

Add these public test endpoints for a short smoke test, then remove them.

| URL | Expected result |
| --- | --- |
| `https://httpbingo.org/status/204` | UP if it responds in under 2 seconds |
| `https://httpbingo.org/delay/3` | SLOW if it responds after 3 seconds within the 5-second timeout |
| `https://httpbingo.org/status/503` | DOWN with HTTP 503 after one retry |
| `https://expired.badssl.com/` | DOWN with `TLS certificate validation failed` |

[HTTPBingo endpoints](https://httpbingo.org/) · [BadSSL test cases](https://badssl.com/)

1. [Run a check from GitHub](#run-a-check-manually-in-github). Refresh Blip after the run finishes. Check the status and timestamp for each row, then open **Response time** on the healthy and slow rows to see their latency points.
2. Leave the dashboard closed and wait for an automatic run in Vercel **Schedules → blip-checks → Execution History**. Open Blip after it finishes and confirm the timestamps advanced.
3. To check **Stale** immediately, point the local app's `DATABASE_URL` at a disposable Postgres database. Add the HTTPBingo 204 URL and trigger a [local check](#run-a-check-locally). Run this SQL in that database, then reload the local dashboard. The last status and timestamp should still appear alongside **Stale**.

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

6. To check how Blip behaves without Gemini, save the HTTP 503 sample in a local run. Stop Uvicorn, run `unset GEMINI_API_KEY`, then restart Uvicorn from that shell without sourcing `.env` again. Click **Explain** on the DOWN row and confirm the recorded failure stays visible alongside the Gemini availability message.
