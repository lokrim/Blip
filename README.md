# Blip

Blip monitors up to five public HTTP(S) websites from a private dashboard. Each site shows its latest status, uptime over the last 24 hours, and a response-time chart. When a check fails, you can ask Gemini for a plain-language explanation.

## Sign in

Open the [hosted dashboard](https://blip-gray.vercel.app) and use these credentials.

| Field | Value |
| --- | --- |
| Username | `owner` |
| Password | 265cf7aa22588304f6ce8a2c78072fd4e9cf12f7eaaa85e1 |

## Use Blip

1. Paste a public URL into **Site URL** and select **Add site**.
2. Open **Response time** on a saved site to see its recorded latency. Hover over a point to see its time and response in milliseconds.
3. Select **Remove** to stop monitoring a site and delete its check history.

## How to read the results

Blip schedules hosted checks every 15 minutes. It follows redirects, verifies HTTPS certificates, and counts a final HTTP 2xx response as success. If the first attempt fails, Blip waits two seconds and retries once.

| Dashboard label | Meaning |
| --- | --- |
| **Pending** | The first check hasn’t finished yet. |
| **UP** | The request succeeded in under two seconds. |
| **SLOW** | The request succeeded in two seconds or longer. |
| **DOWN** | Both attempts failed. |
| **Stale** | The last check was at least 45 minutes ago. Blip still shows its result. |

The 24-hour uptime percentage is the share of completed checks that were UP or SLOW. The response-time chart leaves gaps for DOWN checks and intervals of 30 minutes or more between observations. The dashboard shows times in IST.

Sites that block automated checks can show as DOWN. For example, a site that returns HTTP 401 or 403 on both attempts may still work for a signed-in visitor.

## Gemini explanations

Select **Explain** on a DOWN row. Blip sends Gemini 3.5 Flash-Lite the error category, final attempt latency, retry outcome, and HTTP status when available. Gemini suggests a possible cause from those details. If Gemini is unavailable, the recorded failure stays visible.

## Run locally

You’ll need Python 3.12 and a PostgreSQL database such as `blip`. Blip creates its tables when it starts. [Neon connection setup](https://neon.com/docs/connect/connect-from-any-app)

From the repo root, copy [`.env.example`](.env.example) to `.env` with `cp .env.example .env`. Set `DATABASE_URL` to your database connection string. Choose an `OWNER_PASSWORD` and generate a separate `CRON_SECRET` with `openssl rand -hex 24`. To enable AI explanations, [configure Gemini](docs/OPERATIONS.md#enable-gemini-explanations).

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
set -a
source .env
set +a
python -m uvicorn main:app
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Use `owner` as the username and the value of `OWNER_PASSWORD` as the password. For example, set `OWNER_PASSWORD='blip-local-demo'` in `.env` before starting Blip to sign in with the password `blip-local-demo`.

Add a site and [run a local check](docs/OPERATIONS.md#run-a-check-locally) to collect the first sample.

## More documentation

- [Operations](docs/OPERATIONS.md) covers local checks, testing, deployment, and scheduling.
- [Code walkthrough](docs/CODE_WALKTHROUGH.md) covers the design choices, AI tools used, and planned improvements.
- [Demo guide](docs/DEMO.md) shows the monitoring and explanation flows with example sites.
