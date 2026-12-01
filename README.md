# Blip

Blip is a private dashboard for saving up to five public HTTP(S) sites.

## Run locally

Use Python 3.12 and a Postgres database. Copy `.env.example` to `.env` and set `DATABASE_URL` to the database connection string. Set `OWNER_PASSWORD` to a generated ASCII password, for example the output of `openssl rand -hex 24`. Blip creates the `sites` table on startup, so the database role needs permission to create tables in its schema.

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

## Tests

Set `TEST_DATABASE_URL` to a direct connection string for a separate Postgres test database and export it as above. The test role needs permission to create schemas. The suite uses temporary schemas and controlled DNS answers.

```sh
python -m pytest -q
```

## Vercel Hobby deployment

1. Create a Neon Free project. Copy its pooled Postgres connection string, including the SSL parameters. [Connect from any application](https://neon.com/docs/connect/connect-from-any-app)
2. Import the repository into a Vercel Hobby project. Vercel detects FastAPI and serves `main.py` as one Python function. [Deploy a FastAPI app](https://vercel.com/docs/frameworks/backend/fastapi)
3. Set `DATABASE_URL` and `OWNER_PASSWORD` for the Vercel Production environment and deploy. Use the same Neon database when redeploying so the saved sites persist.
