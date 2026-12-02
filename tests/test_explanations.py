import re
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from conftest import OWNER_PASSWORD
from fastapi.testclient import TestClient

import explanations
import sites
from checks import Attempt, Check
from main import create_app

SITE_URL = "https://example.com/health?tag=site-only"
CRON_SECRET = "test-cron-token"
GEMINI_API_KEY = "test-gemini-key"
HTTP_FAILURE = Check("DOWN", Attempt(503, 275, "http_status"), "failed")
CERT_FAILURE = Check("DOWN", Attempt(None, 140, "certificate"), "failed")


@pytest.fixture
def client(test_database, monkeypatch):
    monkeypatch.setenv("CRON_SECRET", CRON_SECRET)
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_API_KEY)
    with TestClient(create_app()) as client:
        client.auth = ("owner", OWNER_PASSWORD)
        client.app.state.sites.add(SITE_URL)
        yield client


@pytest.fixture
def record_check(monkeypatch):
    def record(client, check, run_id="failure-1"):
        async def check_sites(urls):
            assert urls == [SITE_URL]
            return [check]

        monkeypatch.setattr(sites, "check_sites", check_sites)
        response = client.post(
            "/api/cron",
            auth=None,
            headers={
                "Authorization": f"Bearer {CRON_SECRET}",
                "X-Blip-Run-Id": run_id,
            },
        )
        assert response.json() == {"recorded": 1, "duplicate": False}

    return record


@pytest.fixture
def gemini(monkeypatch):
    def mock(*, status=200, payload=None, timeout=False):
        requests = []

        class Session:
            @asynccontextmanager
            async def post(self, url, *, headers, json, allow_redirects):
                assert allow_redirects is False
                requests.append((url, headers, json))
                if timeout:
                    raise TimeoutError

                async def response_json():
                    return payload

                yield SimpleNamespace(status=status, json=response_json)

        @asynccontextmanager
        async def session(*, timeout):
            assert timeout.total == explanations.EXPLANATION_TIMEOUT_SECONDS
            yield Session()

        monkeypatch.setattr(explanations.aiohttp, "ClientSession", session)
        return requests

    return mock


def explain_form(client):
    page = client.get("/")
    assert page.status_code == 200
    path = re.search(r'action="(/sites/\d+/explain)#site-\d+"', page.text)[1]
    data = {
        name: re.search(rf'name="{name}" value="([^"]+)"', page.text)[1]
        for name in ("csrf_token", "run_id")
    }
    return path, data


def test_explain_requires_owner_and_form_token(client, record_check, gemini):
    requests = gemini()
    record_check(client, HTTP_FAILURE)
    path, data = explain_form(client)

    for auth in (None, ("owner", "wrong"), ("other", OWNER_PASSWORD)):
        assert client.post(path, data=data, auth=auth).status_code == 401
    assert client.post(path, data={**data, "csrf_token": "wrong"}).status_code == 403
    assert client.get(path).status_code == 405
    assert requests == []


@pytest.mark.parametrize("check", [HTTP_FAILURE, CERT_FAILURE])
def test_explain_sends_only_recorded_symptoms_on_demand(
    client, record_check, gemini, check
):
    requests = gemini(
        payload={
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"text": "internal reasoning", "thought": True},
                            {"text": "<script>untrusted()</script>"},
                        ]
                    },
                }
            ]
        }
    )
    assert "/explain" not in client.get("/").text
    record_check(client, check)
    path, data = explain_form(client)
    assert requests == []

    response = client.post(path, data=data)
    assert response.status_code == 200
    assert len(requests) == 1
    url, headers, body = requests[0]
    assert url == explanations.GEMINI_URL
    assert headers == {"x-goog-api-key": GEMINI_API_KEY}
    prompt = body["contents"][0]["parts"][0]["text"]
    assert f"Error category: {check.attempt.error_category}" in prompt
    assert f"Final attempt latency: {check.attempt.latency_ms} ms" in prompt
    assert "Retry outcome: failed" in prompt
    if check.attempt.http_status is not None:
        assert f"Recorded HTTP status: {check.attempt.http_status}" in prompt
    else:
        assert "Recorded HTTP status" not in prompt
    for value in (
        SITE_URL,
        GEMINI_API_KEY,
        OWNER_PASSWORD,
        CRON_SECRET,
        data["run_id"],
    ):
        assert value not in str(body)
    assert GEMINI_API_KEY not in response.text
    assert "Possible explanation from Gemini." in response.text
    assert "&lt;script&gt;untrusted()&lt;/script&gt;" in response.text
    assert "<script>untrusted()" not in response.text
    assert "internal reasoning" not in response.text
    assert "Possible explanation from Gemini." not in client.get("/").text
    assert len(requests) == 1


@pytest.mark.parametrize(
    "new_check",
    [HTTP_FAILURE, Check("UP", Attempt(200, 90, None), "skipped")],
)
def test_explain_rejects_a_superseded_result(client, record_check, gemini, new_check):
    requests = gemini()
    record_check(client, HTTP_FAILURE)
    path, data = explain_form(client)
    record_check(client, new_check, "later-run")

    response = client.post(path, data=data)
    assert response.status_code == 409
    assert "Review the current status." in response.text
    assert requests == []


@pytest.mark.parametrize(
    "provider",
    [{"status": 429}, {"status": 403}, {"timeout": True}, {"payload": {}}],
    ids=["quota", "rejected", "timeout", "empty"],
)
def test_gemini_errors_keep_the_recorded_failure(
    client, record_check, gemini, provider
):
    requests = gemini(**provider)
    record_check(client, HTTP_FAILURE)
    path, data = explain_form(client)

    response = client.post(path, data=data)
    assert response.status_code == 200
    assert "Gemini is unavailable." in response.text
    assert "HTTP 503 · 275 ms · Retry failed" in response.text
    assert "HTTP 503 · 275 ms · Retry failed" in client.get("/").text
    assert len(requests) == 1


def test_missing_gemini_key_keeps_the_recorded_failure(
    test_database, monkeypatch, record_check, gemini
):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("CRON_SECRET", CRON_SECRET)
    requests = gemini()
    with TestClient(create_app()) as client:
        client.auth = ("owner", OWNER_PASSWORD)
        client.app.state.sites.add(SITE_URL)
        record_check(client, CERT_FAILURE)
        path, data = explain_form(client)

        response = client.post(path, data=data)
        assert response.status_code == 200
        assert "Gemini is unavailable." in response.text
        assert (
            "TLS certificate validation failed · 140 ms · Retry failed" in response.text
        )
        assert requests == []
