import asyncio
import socket
import ssl
from asyncio import sleep
from dataclasses import dataclass
from ipaddress import ip_address
from time import monotonic
from urllib.parse import urljoin

import aiohttp
from yarl import URL

from site_urls import normalize_site_url, require_public_address

ATTEMPT_TIMEOUT_SECONDS = 5
RETRY_DELAY_SECONDS = 2
SLOW_THRESHOLD_MS = 2000
MAX_CONCURRENT_CHECKS = 3
MAX_REDIRECTS = 5
MAX_RESPONSE_HEADER_BYTES = 16 * 1024
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class PublicResolver(aiohttp.ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        # Return the validated addresses to the connector for the actual connection.
        addresses = await super().resolve(f"{host}.", port, family)
        if not addresses:
            raise socket.gaierror(socket.EAI_NONAME, "Host has no addresses")
        for address in addresses:
            require_public_address(ip_address(address["host"]))
        return addresses


async def send_once(request, send):
    try:
        return await send(request)
    except aiohttp.ClientConnectorError:
        raise
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError) as error:
        # Disable aiohttp's transparent retry for an interrupted GET.
        raise aiohttp.ClientConnectionError() from error


def probe_session():
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            resolver=PublicResolver(),
            ssl=ssl.create_default_context(),
            use_dns_cache=False,
            force_close=True,
            limit=MAX_CONCURRENT_CHECKS,
        ),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
        auto_decompress=False,
        max_field_size=MAX_RESPONSE_HEADER_BYTES,
        middlewares=(send_once,),
    )


@dataclass(frozen=True)
class Attempt:
    http_status: int | None
    latency_ms: int
    error_category: str | None


@dataclass(frozen=True)
class Check:
    status: str
    attempt: Attempt
    retry_outcome: str


async def attempt_check(session: aiohttp.ClientSession, url: str) -> Attempt:
    started = monotonic()
    http_status = None
    error_category = "http_status"
    try:
        async with asyncio.timeout(ATTEMPT_TIMEOUT_SECONDS):
            for redirect_count in range(MAX_REDIRECTS + 1):
                target = URL(normalize_site_url(url), encoded=True)
                async with session.get(target, allow_redirects=False) as response:
                    http_status = response.status
                    location = response.headers.get("Location")
                if 200 <= http_status < 300:
                    error_category = None
                    break
                if (
                    http_status not in REDIRECT_STATUSES
                    or not location
                    or redirect_count == MAX_REDIRECTS
                ):
                    break
                url = urljoin(str(target), location)
    except aiohttp.ClientConnectorDNSError:
        error_category = "dns"
    except (aiohttp.ClientConnectorCertificateError, ssl.SSLCertVerificationError):
        error_category = "certificate"
    except TimeoutError:
        error_category = "timeout"
    except (aiohttp.ClientError, OSError, ValueError):
        error_category = "connection"
    return Attempt(http_status, int((monotonic() - started) * 1000), error_category)


async def check_site(session: aiohttp.ClientSession, url: str) -> Check:
    attempt = await attempt_check(session, url)
    retry_outcome = "skipped"
    if attempt.error_category is not None:
        await sleep(RETRY_DELAY_SECONDS)
        attempt = await attempt_check(session, url)
        retry_outcome = "succeeded" if attempt.error_category is None else "failed"

    if attempt.error_category is not None:
        status = "DOWN"
    else:
        status = "SLOW" if attempt.latency_ms >= SLOW_THRESHOLD_MS else "UP"
    return Check(status, attempt, retry_outcome)


async def check_sites(urls: list[str]) -> list[Check]:
    if not urls:
        return []
    limit = asyncio.Semaphore(MAX_CONCURRENT_CHECKS)
    async with probe_session() as session:

        async def check_within_limit(url):
            async with limit:
                return await check_site(session, url)

        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(check_within_limit(url)) for url in urls]
    return [task.result() for task in tasks]
