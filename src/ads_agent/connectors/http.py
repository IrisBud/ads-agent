"""Shared HTTP client and error handling for the REST connectors.

One pooled ``httpx.Client`` is reused for every call (faster than a new connection
per request, and safe to share between threads). There are no automatic retries:
a failed call stops the step and says why, so nothing is half-done or repeated.
"""

from __future__ import annotations

from typing import Any

import httpx

from ads_agent import __version__
from ads_agent.errors import ApiDisabledError, ApiError, AuthError

USER_AGENT = f"ads-agent/{__version__}"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
NO_CONNECTION = "Can't reach the internet right now. Check your connection and try again."
DISABLED = ("SERVICE_DISABLED", "accessNotConfigured")  # new and old Google error formats


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT,
        headers={"User-Agent": USER_AGENT},
        transport=transport,
        follow_redirects=False,
    )


def raise_for_error(service: str, response: httpx.Response) -> None:
    """Turn an error response into ApiError/AuthError with the API's own message."""
    if response.is_success:
        return
    message, details, reason = _read_error(response)
    if reason in DISABLED:
        raise ApiDisabledError(service, response.status_code, message, details)
    if response.status_code in (401, 403) and "PERMISSION" not in message.upper():
        raise AuthError(
            f"{service} rejected the sign-in ({response.status_code}): {message}", reason=reason
        )
    raise ApiError(service, response.status_code, message, details, reason)


def _read_error(response: httpx.Response) -> tuple[str, Any, str | None]:
    """The API's own message, its details, and Google's short reason code when there is one."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:300] or response.reason_phrase, None, None
    error = body.get("error", body) if isinstance(body, dict) else body
    if isinstance(error, dict):
        message = error.get("message") or error.get("error_description") or str(error)
        details = error.get("details")
        specifics = [
            e["message"]
            for d in details or []
            if isinstance(d, dict)
            for e in d.get("errors", [])
            if isinstance(e, dict) and e.get("message")
        ]
        if specifics:  # Google Ads puts the useful text here, e.g. which field is missing
            message = f"{message} ({'; '.join(specifics)})"
        return str(message), details, _reason(error)
    return str(error), None, None


def _reason(error: dict[str, Any]) -> str | None:
    """Google's code for the problem, from whichever of its three formats this answer uses.

    ``details[].errors[].errorCode`` (Google Ads), ``details[].reason`` (``ErrorInfo``) or
    ``errors[].reason`` (older APIs).
    """
    items = [i for i in [*(error.get("details") or []), *(error.get("errors") or [])] if i]
    for item in items:
        for ads_error in item.get("errors", []) if isinstance(item, dict) else []:
            codes = ads_error.get("errorCode") if isinstance(ads_error, dict) else None
            if isinstance(codes, dict) and codes:
                return str(next(iter(codes.values())))
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("reason"), str):
            return str(item["reason"])
    return None
