import hmac
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from dashboard import DISPLAY_TIME_ZONE, dashboard_sites
from explanations import explain_failure
from site_urls import MAX_URL_LENGTH, InvalidSiteURL, public_site_url
from sites import SITE_LIMIT, DuplicateSite, SiteLimitReached, SiteStore

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
basic_auth = HTTPBasic(realm="Blip", auto_error=False)
router = APIRouter()


def require_owner(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(basic_auth)],
) -> None:
    if credentials is not None:
        password_matches = hmac.compare_digest(
            credentials.password.encode(), request.app.state.owner_password
        )
        if credentials.username == "owner" and password_matches:
            return
    raise HTTPException(
        status_code=401,
        detail="Sign in as owner to open Blip.",
        headers={"WWW-Authenticate": 'Basic realm="Blip"'},
    )


def load_dashboard_sites(request: Request) -> list:
    return dashboard_sites(request.app.state.sites, datetime.now(UTC))


def dashboard_response(
    request: Request,
    *,
    error: str = "",
    url: str = "",
    status_code: int = 200,
    sites: list | None = None,
    notice: str = "",
) -> HTMLResponse:
    request.state.chart_nonce = secrets.token_urlsafe(18)
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "sites": load_dashboard_sites(request) if sites is None else sites,
            "display_time_zone": DISPLAY_TIME_ZONE.key,
            "chart_nonce": request.state.chart_nonce,
            "site_limit": SITE_LIMIT,
            "max_url_length": MAX_URL_LENGTH,
            "csrf_token": request.app.state.csrf_token,
            "error": error,
            "url": url,
            "notice": notice,
        },
        status_code=status_code,
    )


def verify_form_token(request: Request, token: str) -> None:
    if not hmac.compare_digest(token.encode(), request.app.state.csrf_token.encode()):
        raise HTTPException(status_code=403, detail="Open the dashboard and try again.")


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    return dashboard_response(request)


@router.post("/sites")
def add_site(
    request: Request,
    url: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    verify_form_token(request, csrf_token)
    try:
        request.app.state.sites.add(public_site_url(url))
    except InvalidSiteURL as error:
        return dashboard_response(request, error=str(error), status_code=422)
    except (DuplicateSite, SiteLimitReached) as error:
        return dashboard_response(request, error=str(error), url=url, status_code=409)
    return RedirectResponse("/", status_code=303)


@router.post("/sites/{site_id:int}/remove")
def remove_site(
    request: Request, site_id: int, csrf_token: Annotated[str, Form()] = ""
) -> RedirectResponse:
    verify_form_token(request, csrf_token)
    if 0 < site_id <= 2**63 - 1:
        request.app.state.sites.remove(site_id)
    return RedirectResponse("/", status_code=303)


@router.post("/sites/{site_id:int}/explain", response_class=HTMLResponse)
async def explain_site(
    request: Request,
    site_id: int,
    run_id: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
) -> HTMLResponse:
    verify_form_token(request, csrf_token)
    sites = await run_in_threadpool(load_dashboard_sites, request)
    site = next((site for site in sites if site["id"] == site_id), None)
    if site is None or not site["failure"] or site["run_id"] != run_id:
        return dashboard_response(
            request,
            sites=sites,
            notice="That failure is no longer the latest result. Review the current status.",
            status_code=409,
        )

    site["explanation"] = await explain_failure(
        request.app.state.gemini_api_key, **site["failure"]
    )
    return dashboard_response(request, sites=sites)


async def cron(request: Request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    secret = request.app.state.cron_secret
    if (
        not secret
        or scheme.lower() != "bearer"
        or not hmac.compare_digest(token.encode(), secret)
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid cron credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    run_id = request.headers.get("x-blip-run-id")
    if (
        run_id is None
        and request.headers.get("ce-type") == "com.vercel.schedule.v1beta"
    ):
        run_id = (
            f"vercel-{request.headers.get('ce-id')}"
            if request.headers.get("ce-id")
            else None
        )
    if run_id is None or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", run_id):
        raise HTTPException(status_code=422, detail="A valid cron run ID is required.")

    recorded = await request.app.state.sites.record_check_run(run_id)
    return {"recorded": recorded or 0, "duplicate": recorded is None}


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        password = os.environ["OWNER_PASSWORD"].encode()
        if not password or not password.isascii():
            raise RuntimeError("OWNER_PASSWORD must be a non-empty ASCII password.")
        app.state.owner_password = password
        app.state.cron_secret = os.environ.get("CRON_SECRET", "").encode()
        app.state.gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        app.state.csrf_token = hmac.digest(
            password, b"Blip dashboard forms", "sha256"
        ).hex()
        app.state.sites = SiteStore(os.environ["DATABASE_URL"])
        await run_in_threadpool(app.state.sites.initialize)
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(router, dependencies=[Depends(require_owner)])
    app.add_api_route("/api/cron", cron, methods=["POST"])

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        if nonce := getattr(request.state, "chart_nonce", None):
            response.headers["Content-Security-Policy"] += (
                f"; script-src 'nonce-{nonce}'"
            )
        return response

    return app


app = create_app()
