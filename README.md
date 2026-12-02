# Blip

Blip is a private dashboard for monitoring up to five public HTTP(S) sites. It shows the latest status, 24-hour uptime, a response-time chart for each site, and an on-demand Gemini explanation for a failed check.

## Run locally

Use Python 3.12 and Postgres. Create an application database and a separate test database, for example `blip` and `blip_test` on a local Postgres server. You can also create both databases in a Neon Free project. Blip creates its application tables at startup, and the tests create temporary schemas, so give each connection role the needed permissions. [Neon connection setup](https://neon.com/docs/connect/connect-from-any-app)

Copy [`.env.example`](.env.example) to `.env` and fill in the values below. Generate `OWNER_PASSWORD` and `CRON_SECRET` separately with `openssl rand -hex 24`.

| Variable | Use |
| --- | --- |
| `DATABASE_URL` | Application Postgres connection string |
| `OWNER_PASSWORD` | ASCII password for the dashboard's `owner` account |
| `CRON_SECRET` | Bearer secret for delivering a check run |
| `TEST_DATABASE_URL` | Direct connection string for the separate test database |
| `GEMINI_API_KEY` | Optional server-side key for failure explanations |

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

Activate the virtual environment and export `.env` as above in the shell where you run the tests. The suite uses temporary Postgres schemas, controlled probe responses, and mocked Gemini requests.

```sh
python -m pytest -q
```

## Vercel Hobby deployment

1. Create a Neon Free project. Copy its pooled Postgres connection string, including the SSL parameters. [Connect from any application](https://neon.com/docs/connect/connect-from-any-app)
2. Import the repository into a Vercel Hobby project. Vercel detects FastAPI and serves `main.py` as one Python function. [Deploy a FastAPI app](https://vercel.com/docs/frameworks/backend/fastapi)
3. Set `DATABASE_URL`, `OWNER_PASSWORD`, and `CRON_SECRET` in Vercel Production. Add `GEMINI_API_KEY` there to enable explanations, then deploy. Use the same Neon database when redeploying so the saved sites and their checks persist.
4. Under **Settings → Functions → Function Regions**, choose the region closest to your Neon database and redeploy. For Neon in Singapore, use `sin1`. [Vercel function regions](https://vercel.com/docs/functions/configuring-functions/region)

## Schedule checks

Vercel runs `blip-checks` from [`vercel.json`](vercel.json). It sends `POST /api/cron` at minutes 7, 22, 37, and 52 of each hour in India Standard Time (IST), with up to 15 minutes of timing variation on Hobby. Each run checks all saved sites. [Vercel Schedules limits](https://vercel.com/docs/schedules/limits)

### Set up Vercel Schedules

1. In the Vercel project, open **Settings → Environment Variables** and confirm `CRON_SECRET` is available in **Production**. Vercel sends the secret from the current deployment as the bearer token. [Vercel path authentication](https://vercel.com/docs/schedules/handle-runs#which-cron-secret-value-vercel-sends)
2. Push the commit containing `vercel.json` to the production branch, then wait for its deployment to become **Ready** and **Current**. That deployment registers `blip-checks` automatically. [Vercel schedule configuration](https://vercel.com/docs/schedules/configuration)
3. In **Observability → Schedules**, select **Production** and open **blip-checks**. If disabled, choose **⋯ → Enable** next to **Run Schedule**. Click **Run Schedule** to test the connection and confirm the dashboard shows a new check timestamp. Look in **Execution History** for a successful automatic run after the next scheduled window. [Managing Vercel Schedules](https://vercel.com/docs/schedules/manage)

To pause automatic checks, choose **⋯ → Disable** for `blip-checks`. Use **Enable** to resume. **Run Schedule** and the GitHub workflow can still trigger a check while the schedule is paused. [Managing Vercel Schedules](https://vercel.com/docs/schedules/manage#enable-and-disable-a-schedule)

### Run a check manually in GitHub

In GitHub's repository secrets, keep `BLIP_APP_URL` set to the production HTTPS origin and `CRON_SECRET` set to the same value as in Vercel. Open **Actions → Check sites → Run workflow** to collect a new sample. Re-running an existing workflow run reuses its run ID. [GitHub Actions variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables#default-environment-variables)

### How to read the results

Successful checks taking less than 2 seconds are UP. At 2 seconds or longer they are SLOW. A failure is retried once after 2 seconds and becomes DOWN if the retry fails. The dashboard shows timestamps in IST and calculates uptime from completed checks in the last 24 hours. The chart leaves gaps at DOWN results and when 30 minutes or more elapse between observations.

## Gemini explanations

Create a key in Google AI Studio for a project on the Free tier. Keep billing disabled and complete free-tier verification if AI Studio asks for it. Set `GEMINI_API_KEY` in `.env` for local use or in Vercel Production for deployment. Restart the local app or redeploy to apply the change. [API keys](https://aistudio.google.com/docs/api-key) · [Free-tier verification](https://aistudio.google.com/docs/verification) · [Gemini 3.1 Flash-Lite pricing](https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite)

When the owner clicks **Explain** on a DOWN row, the server sends Gemini 3.1 Flash-Lite only the recorded HTTP status when available, error category, final attempt latency, and retry outcome. The dashboard labels the response as a possible explanation. If the key is missing, the request times out, or Gemini rejects it or hits its quota, the dashboard shows an availability message alongside the recorded failure details. Each explanation is displayed in the response to the click.

## Demo walkthrough

1. Open the deployed dashboard in a private window. Sign in as `owner` and add `https://httpbingo.org/status/204` and `https://httpbingo.org/status/503`.
2. In GitHub, run **Actions → Check sites → Run workflow**. For a local demo, use the curl command in [Run locally](#run-locally). Refresh Blip after the run finishes.
3. Show the latest status and 24-hour uptime for both rows. Open **Response time** on the healthy row, then show **HTTP 503** and the failed retry on the DOWN row.
4. Click **Explain** on the DOWN row. Compare Gemini's possible explanation with the recorded HTTP 503 and retry outcome. To demonstrate fallback locally, run `unset GEMINI_API_KEY`, restart Uvicorn without reloading the key, and click **Explain** again. The same recorded failure stays visible.
5. Remove the demo sites when finished. See the [code walkthrough](docs/CODE_WALKTHROUGH.md) for the path from the scheduler to the dashboard and from **Explain** to Gemini.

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

## Design choices

- One FastAPI function serves the Jinja dashboard and receives scheduler deliveries. Server-rendered forms keep sign-in and site management independent of the chart JavaScript.
- Postgres stores sites, runs, and samples across deploys. Saving the run ID with the samples lets Vercel or GitHub safely redeliver a run.
- The checker validates public destinations and TLS, then records the final attempt after one retry. The dashboard uses those observations for status and uptime. Gemini runs only on demand so scheduled monitoring stays independent of its service and quota.

## Known limitations

- A site that blocks automated checks with HTTP 401 or 403 on both attempts appears DOWN even when a signed-in visitor can open it.
- Blip checks from one deployment region, so latency and failures reflect that region's view. The 24-hour uptime percentage counts completed checks and gaps show missed observations.
- Gemini reasons from a few recorded symptoms. Its explanation is a hypothesis to compare with server logs or other evidence.

## AI tools and next improvements

Codex helped implement the explanation flow, write the mocked Gemini tests, and verify the setup and walkthrough. Gemini supplies the dashboard's on-demand failure explanations.

Next, I'd add consecutive-failure alerts and let the owner inspect earlier failures and their recorded details. That would make recurring problems easier to spot and investigate.

## Submission checklist

Submit by Thursday, 3 December 2026 at 11:59 PM IST.

- [ ] Include the GitHub repository link in the submission email.
- [ ] Verify that the submitted repository contains this README and the code walkthrough.
- [ ] Record a 2–4 minute demo and upload it to Google Drive. Set access to **Anyone with the link** and the role to **Viewer**. Verify signed-out playback and include the link in the email.
- [ ] Share the demo password only in the submission email.
- [ ] Send the submission before the deadline.
