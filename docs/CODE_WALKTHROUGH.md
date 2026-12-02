# Blip code walkthrough

Blip stores checks in Postgres, serves the private dashboard through FastAPI, and asks Gemini for a possible explanation when the owner selects a failed check.

## Files in the repository

| File | What it does |
| --- | --- |
| [`.env.example`](../.env.example) | Shows the environment variable names and local database connection examples. Copy it to `.env` and supply your own values. |
| [`.github/workflows/check-sites.yml`](../.github/workflows/check-sites.yml) | Adds the manual **Check sites** workflow. It uses repository secrets to call the deployed endpoint and sends a stable ID for each workflow run. |
| [`.gitignore`](../.gitignore) | Keeps developer-local files, environment values, and generated files out of Git. |
| [`.python-version`](../.python-version) | Records Python 3.12 for local tooling. |
| [`README.md`](../README.md) | Introduces the app, explains the dashboard, and shows how to run it locally. |
| [`docs/OPERATIONS.md`](OPERATIONS.md) | Covers local checks, Gemini setup, tests, deployment, scheduling, and smoke tests. |
| [`docs/DEMO.md`](DEMO.md) | Walks through adding a site, inspecting the results, and explaining an outage. |
| [`main.py`](../main.py) | Starts FastAPI, reads environment variables, and defines the dashboard, site management, explanation, and cron routes. It checks the owner password, form token, and scheduler bearer token at the corresponding entry points. |
| [`site_urls.py`](../site_urls.py) | Normalizes HTTP(S) URLs, rejects embedded credentials and local targets, and checks that hostnames resolve to public IP addresses. |
| [`checks.py`](../checks.py) | Probes public destinations with verified TLS and timeouts, including after redirects. It retries once and converts the final attempt into UP, SLOW, or DOWN. |
| [`sites.py`](../sites.py) | Creates the Postgres tables, enforces the five-site limit, saves a run and its samples together, and reads the recent results that the dashboard needs. |
| [`dashboard.py`](../dashboard.py) | Turns stored rows into a display status, an IST timestamp, 24-hour uptime, chart points, and the facts for a DOWN result. |
| [`explanations.py`](../explanations.py) | Builds the prompt from the recorded symptoms, sends one time-limited server-side Gemini request, and returns text when Gemini supplies a usable response. |
| [`templates/dashboard.html`](../templates/dashboard.html) | Renders the dashboard and its forms with Jinja. Loads Chart.js for the saved sites' response-time charts and renders Gemini output as escaped text. |
| [`requirements.txt`](../requirements.txt) | Lists the Python packages needed to run the app. |
| [`requirements-dev.txt`](../requirements-dev.txt) | Includes the runtime requirements and adds pytest, the FastAPI test client transport, and TLS fixture tools. |
| [`tests/conftest.py`](../tests/conftest.py) | Gives each database test a temporary schema in a separate test database. |
| [`tests/test_sites.py`](../tests/test_sites.py) | Checks owner auth, form token validation, URL rules, persistence, and the five-site limit. |
| [`tests/test_checks.py`](../tests/test_checks.py) | Checks cron auth, duplicate and retried deliveries, probe outcomes, TLS, dashboard summaries, charts, and scheduler configuration. |
| [`tests/test_explanations.py`](../tests/test_explanations.py) | Mocks Gemini and checks access, the data sent, escaped rendering, superseded results, and fallback. |
| [`vercel.json`](../vercel.json) | Registers the `blip-checks` Vercel schedule for `POST /api/cron` every 15 minutes in IST. |
| [`docs/CODE_WALKTHROUGH.md`](CODE_WALKTHROUGH.md) | Lists the submitted files and traces the check and explanation flows. |

## From a scheduled check to the dashboard

1. `vercel.json` directs Vercel Schedules to send a bearer-authenticated `POST /api/cron`. The GitHub workflow can deliver the same kind of request manually.
2. `main.py` validates the bearer token and takes the run ID from the request header or the Vercel event ID. `sites.py` claims the ID in `check_runs` and reads the saved URLs. Reusing an already committed ID skips the run.
3. `checks.py` probes the saved URLs with bounded concurrency. A failed attempt waits two seconds and retries once. `sites.py` commits the run and each surviving site's observation in `site_checks`, including the HTTP status when present, error category, latency, and retry outcome.
4. When the owner opens the dashboard, `sites.py` reads the last 24 hours of checks and the most recent earlier sample per site. `dashboard.py` uses those rows to compute uptime and render the latest result even when it is stale. The template shows that result and passes the chart points to Chart.js.

## From Explain to Gemini

1. On a DOWN row, the Explain form posts its site and run ID to `main.py`. The route checks owner auth and the form token, then matches the request to the current DOWN result read from Postgres. If a newer run has appeared, Blip asks the owner to review the current status.
2. `explanations.py` sends the recorded symptoms to Gemini 3.5 Flash-Lite in one HTTPS request. The API key authenticates that server-side call. The POST response uses the same dashboard snapshot to keep the explanation beside the result it describes.
3. `templates/dashboard.html` displays the response as a possible explanation. If Gemini is unavailable, the template shows an availability message beside the recorded details. Loading the dashboard again reads the check history from Postgres.

## Design choices

- One FastAPI function serves the Jinja dashboard and receives scheduler deliveries. Server-rendered forms keep sign-in and site management independent of the chart JavaScript.
- Postgres stores sites, runs, and samples across deploys. Saving the run ID with the samples lets Vercel or GitHub safely redeliver a run.
- The checker validates public destinations and TLS, then records the final attempt after one retry. The dashboard uses those observations for status and uptime. Gemini runs only on demand so scheduled monitoring stays independent of its service and quota.

Blip checks from one deployment region, so latency and failures reflect that region’s view.

## AI tools and next improvements

Codex helped implement the explanation flow, write the mocked Gemini tests, and verify the setup and walkthrough. Gemini supplies the dashboard's on-demand failure explanations.

Next, I'd add consecutive-failure alerts and let the owner inspect earlier failures and their recorded details. That would make recurring problems easier to spot and investigate.
