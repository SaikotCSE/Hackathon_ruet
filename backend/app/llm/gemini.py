"""One call to one Gemini model with one key. No retries here: see `router.py`.

We use the REST endpoint through httpx rather than the SDK because the router needs exact
control over the key, the deadline and cancellation of each attempt.
"""

import base64
import json
import re
from dataclasses import dataclass, field

import httpx

_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiError(Exception):
    """This attempt failed; another model or key may still work."""


class Overloaded(GeminiError):
    """The model is unavailable or too slow right now."""


class KeyRejected(GeminiError):
    """The key can't be used at all (revoked, or its project needs billing)."""


class QuotaExceeded(GeminiError):
    def __init__(self, retry_after: float, daily: bool, limit: int | None):
        super().__init__(f"quota exceeded ({'daily' if daily else 'per minute'}, limit {limit})")
        self.retry_after = retry_after
        self.daily = daily
        self.limit = limit


class BadAnswer(GeminiError):
    """The model replied, but not with something we can use."""


@dataclass(frozen=True)
class Prompt:
    """Instructions are ours; `content` and `pdfs` are untrusted and sent as data."""

    instructions: str
    content: str
    pdfs: tuple[bytes, ...] = ()
    schema: dict = field(default_factory=dict)
    thinking: str = "LOW"
    max_output_tokens: int = 4096


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int
    output_tokens: int


async def generate(http: httpx.AsyncClient, key: str, model: str, prompt: Prompt, timeout: float) -> Reply:
    try:
        response = await http.post(
            _ENDPOINT.format(model=model),
            headers={"x-goog-api-key": key},
            json=_request_body(prompt),
            timeout=timeout,
        )
    except httpx.HTTPError as error:
        raise Overloaded(type(error).__name__) from error
    if response.status_code != 200:
        raise _error_from(response)
    return _reply_from(response.json())


def _request_body(prompt: Prompt) -> dict:
    parts = [{"text": prompt.content}]
    parts += [
        {"inlineData": {"mimeType": "application/pdf", "data": base64.b64encode(pdf).decode()}} for pdf in prompt.pdfs
    ]
    config = {
        "maxOutputTokens": prompt.max_output_tokens,
        "thinkingConfig": {"thinkingLevel": prompt.thinking},
    }
    if prompt.schema:
        config |= {"responseMimeType": "application/json", "responseJsonSchema": prompt.schema}
    return {
        "systemInstruction": {"parts": [{"text": prompt.instructions}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": config,
    }


def _reply_from(body: dict) -> Reply:
    candidate = (body.get("candidates") or [{}])[0]
    parts = candidate.get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    usage = body.get("usageMetadata", {})
    if not text or candidate.get("finishReason") not in (None, "STOP"):
        raise BadAnswer(f"finish reason {candidate.get('finishReason')}")
    return Reply(
        text=text,
        input_tokens=usage.get("promptTokenCount", 0),
        output_tokens=usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
    )


def _error_from(response: httpx.Response) -> GeminiError:
    try:
        error = response.json()["error"]
    except (json.JSONDecodeError, KeyError, TypeError):
        error = {}
    if response.status_code == 429:
        return _quota_error(error.get("details", []))
    # A mistyped or deleted key gets a 400, like a malformed question. Only the reason tells them apart.
    reasons = {detail.get("reason") for detail in error.get("details", [])}
    if response.status_code in (401, 403) or "API_KEY_INVALID" in reasons:
        return KeyRejected(error.get("status", "rejected"))
    if response.status_code >= 500:
        return Overloaded(error.get("status", str(response.status_code)))
    return BadAnswer(f"{response.status_code} {error.get('message', '')[:200]}")


def _quota_error(details: list[dict]) -> QuotaExceeded:
    """Google says which limit was hit, its size, and when to come back."""
    retry_after, daily, limit = 30.0, False, None
    for detail in details:
        if match := re.fullmatch(r"([\d.]+)s", detail.get("retryDelay", "")):
            retry_after = float(match[1])
        for violation in detail.get("violations", []):
            if "PerDay" in violation.get("quotaId", ""):
                daily = True
            if str(violation.get("quotaValue", "")).isdigit():
                limit = int(violation["quotaValue"])
    return QuotaExceeded(retry_after, daily, limit)
