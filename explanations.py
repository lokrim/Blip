import aiohttp

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3.1-flash-lite:generateContent"
)
EXPLANATION_TIMEOUT_SECONDS = 8


async def explain_failure(
    api_key: str,
    *,
    http_status: int | None,
    error_category: str,
    latency_ms: int,
    retry_outcome: str,
) -> str | None:
    if not api_key:
        return None

    prompt = (
        "Give a possible explanation for this failed website check in two short "
        "sentences of plain text. Use only the recorded symptoms below. State "
        "uncertainty and avoid claiming a confirmed root cause.\n"
        f"Error category: {error_category}\n"
        f"Final attempt latency: {latency_ms} ms\n"
        f"Retry outcome: {retry_outcome}"
    )
    if http_status is not None:
        prompt += f"\nRecorded HTTP status: {http_status}"

    timeout = aiohttp.ClientTimeout(total=EXPLANATION_TIMEOUT_SECONDS)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(
                GEMINI_URL,
                headers={"x-goog-api-key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "maxOutputTokens": 256,
                        "thinkingConfig": {"thinkingLevel": "MINIMAL"},
                    },
                },
                allow_redirects=False,
            ) as response,
        ):
            if response.status != 200:
                return None
            candidate = (await response.json())["candidates"][0]
            if candidate["finishReason"] != "STOP":
                return None
            text = "".join(
                part.get("text", "")
                for part in candidate["content"]["parts"]
                if isinstance(part, dict) and not part.get("thought")
            ).strip()
            return text or None
    except (
        aiohttp.ClientError,
        TimeoutError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ):
        return None
