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

## Schedule checks

On the public GitHub repository, add `BLIP_APP_URL` (the production HTTPS origin) and `CRON_SECRET` (the same value as in Vercel) under **Settings → Secrets and variables → Actions**. Once the workflow is on the default branch, **Actions → Check sites → Run workflow** triggers an immediate check. The schedule runs at minutes 7, 22, 37, and 52 of each hour. A GitHub re-run reuses the original run ID. Use **Run workflow** to collect a new sample. [GitHub Actions variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables#default-environment-variables)

Successful checks taking less than 2 seconds are UP. At 2 seconds or longer they are SLOW. A failure is retried once after 2 seconds and becomes DOWN if the retry fails. The dashboard calculates uptime from completed checks in the last 24 hours. The chart leaves gaps at DOWN results and when 30 minutes or more elapse between observations.

### Switch to Vercel Schedules

1. Disable **Check sites** in GitHub Actions and let any active run finish.
2. Add this configuration to `vercel.json` and deploy it to Production. Vercel uses the same `CRON_SECRET` and supplies its execution ID with the request. Hobby adds up to 15 minutes of jitter. [Vercel schedule configuration](https://vercel.com/docs/schedules/configuration) · [Vercel path target headers](https://vercel.com/docs/schedules/handle-runs#request-headers)

   ```json
   {
     "schedules": {
       "blip-checks": {
         "schedule": "7,22,37,52 * * * *",
         "path": "/api/cron",
         "requestMethod": "POST"
       }
     }
   }
   ```

3. In the Vercel project's **Schedules** tab, select **Run Schedule** for `blip-checks`. Confirm the dashboard shows a new timestamp.
4. To switch back, disable `blip-checks` in Vercel and wait for any active run to finish. Re-enable **Check sites** in GitHub Actions.
