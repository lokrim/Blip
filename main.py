import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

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


def dashboard_response(
    request: Request, *, error: str = "", url: str = "", status_code: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "sites": request.app.state.sites.list(),
            "site_limit": SITE_LIMIT,
            "max_url_length": MAX_URL_LENGTH,
            "csrf_token": request.app.state.csrf_token,
            "error": error,
            "url": url,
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


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        password = os.environ["OWNER_PASSWORD"].encode()
        if not password or not password.isascii():
            raise RuntimeError("OWNER_PASSWORD must be a non-empty ASCII password.")
        app.state.owner_password = password
        app.state.csrf_token = hmac.digest(
            password, b"Blip dashboard forms", "sha256"
        ).hex()
        app.state.sites = SiteStore(os.environ["DATABASE_URL"])
        await run_in_threadpool(app.state.sites.initialize)
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(router, dependencies=[Depends(require_owner)])

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    return app


app = create_app()
