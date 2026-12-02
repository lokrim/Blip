import asyncio
import json
import re
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import aiohttp
import pytest
import trustme
from aiohttp import web
from conftest import OWNER_PASSWORD
from fastapi.testclient import TestClient

import checks
import main
import sites

CRON_SECRET = "test-cron-token"
SITE_URL = "https://probe.example.com/"
NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


@pytest.fixture
def client(test_database, monkeypatch):
    monkeypatch.setenv("CRON_SECRET", CRON_SECRET)
    with TestClient(main.create_app()) as client:
        yield client


@pytest.fixture
def store(client):
    return client.app.state.sites


def deliver(client, run_id="sample-run"):
    return client.post(
        "/api/cron",
        headers={"Authorization": f"Bearer {CRON_SECRET}", "X-Blip-Run-Id": run_id},
    )


def read_samples(store):
    with store.connect() as connection:
        return connection.execute(
            "SELECT * FROM site_checks ORDER BY site_id"
        ).fetchall()


@pytest.fixture
def retry_delays(monkeypatch):
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(checks, "sleep", sleep)
    return delays


@pytest.fixture
def controlled_responses(monkeypatch):
    def setup(*responses):
        pending = iter(responses)
        requests = []
        clock = 0.0

        class Session:
            @asynccontextmanager
            async def get(self, url, *, allow_redirects):
                nonlocal clock
                assert allow_redirects is False
                requests.append(str(url))
                seconds, response = next(pending)
                clock += seconds
                if isinstance(response, Exception):
                    raise response
                status, headers = response
                yield SimpleNamespace(status=status, headers=headers)

        @asynccontextmanager
        async def session():
            yield Session()

        # Measure fractional seconds without depending on the platform timer.
        monkeypatch.setattr(checks, "monotonic", lambda: clock)
        monkeypatch.setattr(checks, "probe_session", session)
        return requests

    return setup


def test_cron_requires_bearer_before_using_store(client, store, monkeypatch):
    async def unexpected_run(_run_id):
        pytest.fail("An unauthenticated request reached the store")

    monkeypatch.setattr(store, "record_check_run", unexpected_run)
    for authorization in (None, "Bearer wrong", f"Basic {CRON_SECRET}", "Bearer"):
        headers = {"Authorization": authorization} if authorization is not None else {}
        response = client.post("/api/cron", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
    assert (
        client.post(
            "/api/cron", headers={"Authorization": f"Bearer {CRON_SECRET}"}
        ).status_code
        == 422
    )
    assert deliver(client, "bad run id").status_code == 422
    client.app.state.cron_secret = b""
    assert deliver(client).status_code == 401


def test_simultaneous_duplicate_delivery_records_each_site_once(
    client, store, controlled_responses
):
    store.add(SITE_URL)
    store.add("https://other.example.com/")
    requests = controlled_responses((0.5, (200, {})), (0.5, (200, {})))
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: deliver(client), range(2)))

    assert all(response.status_code == 200 for response in responses)
    assert sorted(response.json()["recorded"] for response in responses) == [0, 2]
    assert sorted(response.json()["duplicate"] for response in responses) == [
        False,
        True,
    ]
    assert sorted(requests) == ["https://other.example.com/", SITE_URL]
    assert len(read_samples(store)) == 2
    assert deliver(client).json() == {"recorded": 0, "duplicate": True}


def test_vercel_execution_id_deduplicates_fallback(client, store, controlled_responses):
    store.add(SITE_URL)
    requests = controlled_responses((0.5, (200, {})))
    headers = {
        "Authorization": f"Bearer {CRON_SECRET}",
        "ce-type": "com.vercel.schedule.v1beta",
        "ce-id": "run-123",
    }
    assert client.post("/api/cron", headers=headers).json()["recorded"] == 1
    assert client.post("/api/cron", headers=headers).json()["duplicate"] is True
    assert requests == [SITE_URL]
    assert read_samples(store)[0]["run_id"] == "vercel-run-123"


def test_delivery_can_retry_after_run_transaction_rolls_back(
    client, store, monkeypatch
):
    store.add(SITE_URL)
    outcomes = iter(
        [
            RuntimeError("check interrupted"),
            checks.Check("UP", checks.Attempt(200, 100, None), "skipped"),
        ]
    )

    async def run(_urls):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return [outcome]

    monkeypatch.setattr(sites, "check_sites", run)
    with pytest.raises(RuntimeError, match="check interrupted"):
        deliver(client)
    assert read_samples(store) == []
    assert deliver(client).json() == {"recorded": 1, "duplicate": False}


@pytest.mark.parametrize(
    ("seconds", "status", "milliseconds"), [(1.999, "UP", 1999), (2, "SLOW", 2000)]
)
def test_slow_threshold(
    client, store, controlled_responses, retry_delays, seconds, status, milliseconds
):
    store.add(SITE_URL)
    controlled_responses((seconds, (204, {})))
    assert deliver(client).json()["recorded"] == 1
    sample = read_samples(store)[0]
    assert sample["status"] == status
    assert sample["latency_ms"] == milliseconds
    assert sample["http_status"] == 204
    assert sample["error_category"] is None
    assert sample["retry_outcome"] == "skipped"
    assert retry_delays == []


def test_successful_retry_replaces_failed_attempt(
    client, store, controlled_responses, retry_delays
):
    store.add(SITE_URL)
    requests = controlled_responses((3, (503, {})), (0.125, (204, {})))
    assert deliver(client).json()["recorded"] == 1
    sample = read_samples(store)[0]
    assert sample["status"] == "UP"
    assert sample["http_status"] == 204
    assert sample["latency_ms"] == 125
    assert sample["error_category"] is None
    assert sample["retry_outcome"] == "succeeded"
    assert requests == [SITE_URL, SITE_URL]
    assert retry_delays == [2]


@pytest.mark.parametrize(
    "category", ["dns", "connection", "timeout", "certificate", "http_status"]
)
def test_failed_retry_persists_final_details(
    client, store, controlled_responses, retry_delays, category
):
    store.add(SITE_URL)
    results = {
        "dns": aiohttp.ClientConnectorDNSError(None, socket.gaierror()),
        "connection": aiohttp.ServerDisconnectedError(),
        "timeout": TimeoutError(),
        "certificate": ssl.SSLCertVerificationError(),
        "http_status": (503, {}),
    }
    requests = controlled_responses((0.125, (500, {})), (0.25, results[category]))
    assert deliver(client).json()["recorded"] == 1
    sample = read_samples(store)[0]
    assert sample["status"] == "DOWN"
    assert sample["http_status"] == (503 if category == "http_status" else None)
    assert sample["latency_ms"] == 250
    assert sample["error_category"] == category
    assert sample["retry_outcome"] == "failed"
    assert requests == [SITE_URL, SITE_URL]
    assert retry_delays == [2]


def test_public_redirect_uses_final_status_and_full_attempt_latency(
    client, store, controlled_responses
):
    store.add(SITE_URL)
    requests = controlled_responses(
        (0.25, (302, {"Location": "/health"})), (0.5, (200, {}))
    )
    assert deliver(client).json()["recorded"] == 1
    sample = read_samples(store)[0]
    assert sample["http_status"] == 200
    assert sample["latency_ms"] == 750
    assert requests == [SITE_URL, f"{SITE_URL}health"]


def test_private_redirect_keeps_last_http_status(
    client, store, controlled_responses, retry_delays
):
    store.add(SITE_URL)
    redirect = (302, {"Location": "http://127.0.0.1/health"})
    requests = controlled_responses((0.125, redirect), (0.25, redirect))
    assert deliver(client).json()["recorded"] == 1
    sample = read_samples(store)[0]
    assert sample["status"] == "DOWN"
    assert sample["http_status"] == 302
    assert sample["error_category"] == "connection"
    assert sample["retry_outcome"] == "failed"
    assert requests == [SITE_URL, SITE_URL]


@pytest.mark.parametrize("addresses", [["10.0.0.1"], ["93.184.216.34", "::1"], []])
def test_dns_destinations_rechecked_before_connect(
    monkeypatch, retry_delays, addresses
):
    lookups = []

    async def resolve(self, hostname, port, family):
        lookups.append(hostname)
        return [{"host": address} for address in addresses]

    monkeypatch.setattr(aiohttp.ThreadedResolver, "resolve", resolve)
    (result,) = asyncio.run(checks.check_sites([SITE_URL]))
    assert result.status == "DOWN"
    assert result.attempt.error_category == ("connection" if addresses else "dns")
    assert result.attempt.http_status is None
    assert lookups == ["probe.example.com.", "probe.example.com."]


@pytest.mark.parametrize(
    ("certificate", "headers"),
    [
        pytest.param("valid", {}, id="valid_certificate"),
        pytest.param("expired", {}, id="expired_certificate"),
        pytest.param("mismatched", {}, id="mismatched_hostname"),
        pytest.param(
            "valid", {"X-Test-Header": "a" * 13_419}, id="large_response_header"
        ),
    ],
)
def test_https_probe_against_local_server(
    monkeypatch, tmp_path, retry_delays, certificate, headers
):
    ca = trustme.CA()
    path = tmp_path / "ca.pem"
    ca.cert_pem.write_to_path(path)
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    hostname = (
        "other.example.com" if certificate == "mismatched" else "probe.example.com"
    )
    not_after = NOW - timedelta(days=365) if certificate == "expired" else None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca.issue_cert(hostname, not_after=not_after).configure_cert(context)
    http_hosts = []

    async def handler(request):
        http_hosts.append(request.host)
        return web.Response(status=204, headers=headers)

    async def resolve(self, host, port, family):
        assert host == "probe.example.com."
        return [
            {
                "hostname": host,
                "host": "127.0.0.1",
                "port": port,
                "family": socket.AF_INET,
                "proto": 0,
                "flags": socket.AI_NUMERICHOST,
            }
        ]

    async def probe():
        server = web.Application()
        server.router.add_get("/", handler)
        runner = web.AppRunner(server)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0, ssl_context=context).start()
            ((_, port),) = runner.addresses
            (result,) = await checks.check_sites([f"https://probe.example.com:{port}/"])
            return result
        finally:
            await runner.cleanup()

    # Only the local test server is allowed through the public-address guard here.
    monkeypatch.setattr(aiohttp.ThreadedResolver, "resolve", resolve)
    monkeypatch.setattr(checks, "require_public_address", lambda address: None)
    result = asyncio.run(probe())
    if certificate == "valid":
        assert result.attempt.http_status == 204
        assert result.attempt.error_category is None
        assert result.retry_outcome == "skipped"
        assert len(http_hosts) == 1 and http_hosts[0].startswith("probe.example.com:")
    else:
        assert result.status == "DOWN"
        assert result.attempt.http_status is None
        assert result.attempt.error_category == "certificate"
        assert result.retry_outcome == "failed"
        assert retry_delays == [2]
        assert http_hosts == []


def test_dashboard_uses_recent_completed_checks_and_displays_gaps(
    client, store, monkeypatch
):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz):
            return NOW.astimezone(tz)

    monkeypatch.setattr(main, "datetime", FixedClock)
    for url in (SITE_URL, "https://pending.example.com/", "https://old.example.com/"):
        store.add(url)

    def sample(connection, url, age, status, reason=None):
        run_id = f"{url}-{age}"
        connection.execute("INSERT INTO check_runs VALUES (%s)", (run_id,))
        connection.execute(
            """
            INSERT INTO site_checks (site_id, run_id, checked_at, status, http_status,
                                     latency_ms, error_category, retry_outcome)
            SELECT id, %s, %s, %s, %s, 250, %s, %s FROM sites WHERE url = %s
        """,
            (
                run_id,
                NOW - timedelta(minutes=age),
                status,
                None if reason else 200,
                reason,
                "failed" if reason else "skipped",
                url,
            ),
        )

    with store.connect() as connection:
        sample(connection, SITE_URL, 1441, "DOWN", "timeout")
        sample(connection, SITE_URL, 90, "UP")
        sample(connection, SITE_URL, 60, "SLOW")
        sample(connection, SITE_URL, 45, "DOWN", "certificate")
        sample(connection, "https://old.example.com/", 1500, "UP")

    response = client.get("/", auth=("owner", OWNER_PASSWORD))
    assert response.status_code == 200
    assert 'class="status pending">Pending' in response.text
    assert 'class="status down">DOWN' in response.text
    assert 'class="status up">UP' in response.text
    assert response.text.count('class="stale">Stale') == 2
    assert 'datetime="2026-12-01T16:45:00+05:30"' in response.text
    assert "01 Dec 2026, 16:45:00 IST" in response.text
    assert 'const timeZone = "Asia/Kolkata";' in response.text
    assert "Check time (IST)" in response.text
    assert "TLS certificate validation failed" in response.text
    assert "24h uptime 66.67%" in response.text
    assert response.text.count("24h uptime —") == 2
    assert response.text.count("No checks in the last 24 hours.") == 2
    data = json.loads(re.search(r"data-points='([^']+)'", response.text)[1])
    assert data == [
        {"x": int((NOW - timedelta(minutes=age)).timestamp() * 1000), "y": latency}
        for age, latency in [(90, 250), (75, None), (60, 250), (45, None)]
    ]
    nonce = re.search(r'<script defer nonce="([^"]+)"', response.text)[1]
    assert f"script-src 'nonce-{nonce}'" in response.headers["content-security-policy"]
