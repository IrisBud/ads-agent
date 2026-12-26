"""Google sign-in for a desktop tool: loopback redirect with PKCE, then refresh tokens.

One sign-in covers every Google service the owner connects. The OAuth client is the
owner's own Desktop client from their own Google Cloud project (Google's rule for every
business, and an open-source tool may not ship one), so nothing goes through us.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from typing import Any

import httpx

from ads_agent.config import GoogleOAuthClient, GoogleToken
from ads_agent.connectors.http import raise_for_error
from ads_agent.errors import AuthError, NotConfiguredError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"

SCOPE_GOOGLE_ADS = "https://www.googleapis.com/auth/adwords"
SCOPE_SEARCH_CONSOLE = "https://www.googleapis.com/auth/webmasters.readonly"
# Business Profile has no read-only scope; ads-agent only sends GETs with it.
SCOPE_BUSINESS_PROFILE = "https://www.googleapis.com/auth/business.manage"

SIGN_IN_TIMEOUT_SECONDS = 900
NOT_A_KEY = (
    "That isn't the key file from Google. It ends in .json, its name usually starts with "
    "'client_secret', and you get it with 'Download JSON' after making a Desktop app."
)


def parse_client_file(data: Any) -> GoogleOAuthClient:
    """Read the JSON that Google Cloud gives for a Desktop OAuth client."""
    if not isinstance(data, dict):
        raise NotConfiguredError(NOT_A_KEY)
    if "web" in data and "installed" not in data:
        raise NotConfiguredError(
            "This key is made for a website, so Google would refuse the sign-in. Make a new one "
            "and choose 'Desktop app' as the application type."
        )
    if data.get("type") == "service_account":
        raise NotConfiguredError(
            "This is a service account key. Ads Agent needs the key of a 'Desktop app'."
        )
    section = data.get("installed") or data
    try:
        return GoogleOAuthClient(
            client_id=section["client_id"],
            client_secret=section["client_secret"],
            project_id=section.get("project_id"),
        )
    except (KeyError, ValueError) as exc:
        raise NotConfiguredError(NOT_A_KEY) from exc


def read_client_text(text: str) -> GoogleOAuthClient:
    """The same, from the file's text (what the page uploads and the wizard reads)."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise NotConfiguredError(NOT_A_KEY) from exc
    return parse_client_file(data)


def sign_in(
    client: GoogleOAuthClient,
    scopes: list[str],
    http_client: httpx.Client,
    *,
    show_url: Callable[[str], None] = print,
    open_browser: bool = True,
    back_to: str | None = None,
    stop: Callable[[], bool] = lambda: False,
) -> GoogleToken:
    """Open Google's consent page and wait for the redirect to 127.0.0.1.

    ``back_to`` sends the browser on to that address afterwards (our own page), instead of
    showing a line of text. ``stop`` ends the wait early, e.g. when a new sign-in starts.
    """
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    state = secrets.token_urlsafe(16)
    result: dict[str, str | None] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                return
            result["code"] = query.get("code", [None])[0]
            result["error"] = query.get("error", [None])[0]
            if back_to:
                self.send_response(302)
                self.send_header("Location", back_to)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            done = b"Signed in to ads-agent. You can close this tab."
            self.wfile.write(done if result["code"] else b"Sign-in was cancelled.")

        def log_message(self, *args: Any) -> None:  # keep the terminal quiet
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)  # any free port
    redirect_uri = f"http://127.0.0.1:{server.server_port}/"
    url = (
        AUTH_URL
        + "?"
        + urllib.parse.urlencode(
            {
                "client_id": client.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(scopes),
                "access_type": "offline",
                # Always show the account picker: with one account signed in to the browser,
                # Google would otherwise pick it silently (2026-12-19: twice the wrong one).
                "prompt": "select_account consent",
                "code_challenge": challenge.decode(),
                "code_challenge_method": "S256",
                "state": state,
            }
        )
    )
    show_url(url)
    if open_browser:
        webbrowser.open(url)

    server.timeout = 1
    deadline = time.monotonic() + SIGN_IN_TIMEOUT_SECONDS
    try:
        while not result and not stop() and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not result.get("code"):
        raise AuthError(_no_code(result.get("error")), reason=result.get("error") or "no_answer")

    response = http_client.post(
        TOKEN_URL,
        data={
            "code": result["code"],
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        },
    )
    if response.status_code in (400, 401) and "invalid_client" in response.text:
        raise AuthError(
            "Google doesn't accept this key any more. Make a new one and choose its file again.",
            reason="invalid_client",
        )
    raise_for_error("Google sign-in", response)
    body = response.json()
    if "refresh_token" not in body:
        raise AuthError("Google returned no refresh token. Run the sign-in again.")
    return GoogleToken(
        refresh_token=body["refresh_token"],
        access_token=body["access_token"],
        expires_at=time.time() + int(body.get("expires_in", 3600)),
        scopes=body.get("scope", "").split(),
        ends_at=_ends_at(body),
    )


def _no_code(error: str | None) -> str:
    if error == "access_denied":
        return "The sign-in was cancelled on Google's page. Nothing was connected."
    if error:
        return f"Google stopped the sign-in ({error})."
    return "No answer came back from Google. Start the sign-in again."


def _ends_at(body: dict[str, Any]) -> float | None:
    """Google sends this only when the whole sign-in is time-limited (7 days in 'Testing')."""
    seconds = body.get("refresh_token_expires_in")
    return time.time() + int(seconds) if seconds else None


class GoogleCredentials:
    """Hands out a fresh access token, refreshing it shortly before it expires."""

    def __init__(
        self,
        client: GoogleOAuthClient,
        token: GoogleToken,
        http_client: httpx.Client,
        on_refresh: Callable[[GoogleToken], None] | None = None,
    ) -> None:
        self._client = client
        self._token = token
        self._http = http_client
        self._on_refresh = on_refresh
        self._lock = threading.Lock()  # reads run in parallel; refresh only once

    def has_scope(self, scope: str) -> bool:
        return scope in self._token.scopes

    def access_token(self) -> str:
        with self._lock:
            if self._token.access_token and self._token.expires_at - time.time() > 60:
                return self._token.access_token
            return self._refresh()

    def _refresh(self) -> str:
        response = self._http.post(
            TOKEN_URL,
            data={
                "client_id": self._client.client_id,
                "client_secret": self._client.client_secret,
                "refresh_token": self._token.refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if response.status_code == 400 and "invalid_grant" in response.text:
            raise AuthError(
                "Google ended this sign-in. Sign in again. (If that happens every week, your "
                "Google project is still on 'Testing': publish it, and the sign-in stays.)",
                reason="invalid_grant",
                command="setup --only google",
            )
        raise_for_error("Google sign-in", response)
        body = response.json()
        self._token = self._token.model_copy(
            update={
                "access_token": body["access_token"],
                "expires_at": time.time() + int(body.get("expires_in", 3600)),
                "ends_at": _ends_at(body),
            }
        )
        if self._on_refresh:
            self._on_refresh(self._token)
        return self._token.access_token
