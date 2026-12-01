import os
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

import site_urls
from main import create_app

OWNER_PASSWORD = "blip-test-password"
SITE_URL = "https://example.com/"
SITE_HOST = "example.com."
PUBLIC_ADDRESS = "93.184.216.34"


@pytest.fixture
def test_database(monkeypatch):
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url or database_url == os.environ.get("DATABASE_URL"):
        pytest.fail("Set TEST_DATABASE_URL to a separate Postgres test database.")

    schema = f"blip_test_{uuid4().hex}"
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        monkeypatch.setenv(
            "DATABASE_URL",
            make_conninfo(database_url, options=f"-c search_path={schema}"),
        )
        monkeypatch.setenv("OWNER_PASSWORD", OWNER_PASSWORD)
        yield
        connection.execute(
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
        )


@pytest.fixture(autouse=True)
def controlled_dns(monkeypatch):
    def resolve(hostname, _port, *, type):
        addresses = {
            SITE_HOST: [PUBLIC_ADDRESS],
            "private.example.com.": ["10.0.0.1"],
            "mixed.example.com.": [PUBLIC_ADDRESS, "::1"],
        }
        if hostname not in addresses:
            raise socket.gaierror(socket.EAI_NONAME, "Host does not exist")
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                type,
                0,
                "",
                (address, 0),
            )
            for address in addresses[hostname]
        ]

    monkeypatch.setattr(site_urls, "getaddrinfo", resolve)


@pytest.fixture
def client(test_database):
    with owner_client() as client:
        yield client


def owner_client():
    client = TestClient(create_app())
    client.auth = ("owner", OWNER_PASSWORD)
    return client


def form_token(client):
    response = client.get("/")
    assert response.status_code == 200
    return re.search(r'name="csrf_token" value="([a-f0-9]+)"', response.text)[1]


def add_site(client, url, token):
    return client.post(
        "/sites", data={"url": url, "csrf_token": token}, follow_redirects=False
    )


def remove_path(response):
    return re.search(r'action="(/sites/\d+/remove)"', response.text)[1]


def test_dashboard_and_management_require_owner(test_database):
    with TestClient(create_app()) as client:
        for method, path in (
            ("GET", "/"),
            ("POST", "/sites"),
            ("POST", "/sites/1/remove"),
        ):
            for auth in (None, ("owner", "wrong"), ("other", OWNER_PASSWORD)):
                response = client.request(method, path, auth=auth)
                assert response.status_code == 401
                assert response.headers["www-authenticate"] == 'Basic realm="Blip"'
                assert response.headers["cache-control"] == "no-store"


def test_owner_can_add_and_remove_through_dashboard(client):
    token = form_token(client)
    assert "No sites saved yet." in client.get("/").text

    response = add_site(client, SITE_URL, token)
    assert response.status_code == 303
    dashboard = client.get(response.headers["location"])
    assert SITE_URL in dashboard.text
    assert "1 of 5" in dashboard.text

    response = client.post(
        remove_path(dashboard), data={"csrf_token": token}, follow_redirects=False
    )
    assert response.status_code == 303
    assert "No sites saved yet." in client.get(response.headers["location"]).text


def test_addition_and_removal_persist_across_app_instances(test_database):
    with owner_client() as first:
        assert add_site(first, SITE_URL, form_token(first)).status_code == 303
    with owner_client() as second:
        dashboard = second.get("/")
        assert SITE_URL in dashboard.text
        assert (
            second.post(
                remove_path(dashboard),
                data={"csrf_token": form_token(second)},
                follow_redirects=False,
            ).status_code
            == 303
        )
    with owner_client() as third:
        assert "No sites saved yet." in third.get("/").text


def test_management_rejects_missing_or_invalid_form_tokens(client):
    assert add_site(client, SITE_URL, "").status_code == 403
    assert add_site(client, SITE_URL, form_token(client)).status_code == 303
    path = remove_path(client.get("/"))
    assert client.post(path, data={"csrf_token": "wrong"}).status_code == 403
    assert "1 of 5" in client.get("/").text


@pytest.mark.parametrize(
    "url",
    [
        "",
        "example.com",
        "ftp://example.com",
        "https://example.com:bad",
        "https://example.com:",
        "https://[2606:4700:4700::1111]extra/",
        "https://example.com/%ZZ",
        "https://user:secret@example.com/",
        "http://localhost",
        "http://127.0.0.1",
        "http://2130706433/",
        "http://169.254.169.254/",
        "http://224.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:192.168.0.1]/",
        "http://[fe80::1%25en0]/",
        "https://private.example.com/",
        "https://mixed.example.com/",
        "https://unresolvable.example.com/",
    ],
)
def test_invalid_urls_are_rejected(client, url):
    response = add_site(client, url, form_token(client))
    assert response.status_code == 422
    assert 'role="alert"' in response.text
    assert "No sites saved yet." in response.text
    assert "user:secret@" not in response.text


@pytest.mark.parametrize(
    "url", ["http://93.184.216.34:8080/health", "https://[2606:4700:4700::1111]/"]
)
def test_public_ip_literals_are_accepted(client, url):
    assert add_site(client, url, form_token(client)).status_code == 303
    assert url in client.get("/").text


def test_duplicate_and_equivalent_urls_are_rejected(client):
    token = form_token(client)
    assert add_site(client, SITE_URL, token).status_code == 303
    for url in (SITE_URL, "HTTPS://Example.COM.:443#heading"):
        response = add_site(client, url, token)
        assert response.status_code == 409
        assert "This site is already saved." in response.text
        assert "1 of 5" in response.text


def test_five_site_limit_and_slot_reuse(client):
    token = form_token(client)
    for index in range(5):
        assert add_site(client, f"{SITE_URL}{index}", token).status_code == 303
    response = add_site(client, f"{SITE_URL}extra", token)
    assert response.status_code == 409
    assert "Remove a site before adding more than 5." in response.text
    assert "5 of 5" in response.text

    client.post(remove_path(response), data={"csrf_token": token})
    assert add_site(client, f"{SITE_URL}extra", token).status_code == 303


def test_concurrent_adds_cannot_exceed_five_sites(client):
    token = form_token(client)
    for index in range(4):
        assert add_site(client, f"{SITE_URL}{index}", token).status_code == 303
    with (
        owner_client() as second,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        one = pool.submit(add_site, client, f"{SITE_URL}first", token)
        two = pool.submit(add_site, second, f"{SITE_URL}second", token)
        assert sorted([one.result().status_code, two.result().status_code]) == [
            303,
            409,
        ]
    assert "5 of 5" in client.get("/").text
