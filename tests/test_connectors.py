from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.parse
from typing import Any

import httpx
import pytest

from ads_agent.config import GoogleAdsSettings, GoogleOAuthClient, GoogleToken
from ads_agent.connectors.github import GitHubClient
from ads_agent.connectors.google_ads import (
    GoogleAdsClient,
    clean_customer_id,
    list_accessible_customers,
)
from ads_agent.connectors.google_auth import GoogleCredentials, parse_client_file, sign_in
from ads_agent.connectors.http import raise_for_error
from ads_agent.connectors.search_console import SearchConsoleClient
from ads_agent.errors import ApiDisabledError, ApiError, AuthError, NotConfiguredError
from tests.fakes import FakeTokens, http_client

CLIENT = GoogleOAuthClient(client_id="cid", client_secret="csecret")


class TestGoogleAdsFailureDetails:
    def test_specific_message_is_shown(self) -> None:
        body = {
            "error": {
                "message": "Request contains an invalid argument.",
                "details": [{"errors": [{"message": "The following field must be present: 'x'."}]}],
            }
        }
        with pytest.raises(ApiError, match="must be present: 'x'"):
            raise_for_error("Google Ads API", httpx.Response(400, json=body))


class TestErrors:
    def response(self, status: int, body: object) -> httpx.Response:
        return httpx.Response(status, json=body, request=httpx.Request("GET", "https://x.test"))

    def test_success_passes(self) -> None:
        raise_for_error("svc", self.response(200, {}))

    def test_api_message_is_kept(self) -> None:
        body = {"error": {"message": "Bad query", "details": [{"reason": "x"}]}}
        with pytest.raises(ApiError) as info:
            raise_for_error("svc", self.response(400, body))
        assert info.value.status == 400
        assert "Bad query" in str(info.value)
        assert info.value.details == [{"reason": "x"}]

    def test_401_is_auth_error(self) -> None:
        with pytest.raises(AuthError):
            raise_for_error("svc", self.response(401, {"error": {"message": "expired"}}))

    @pytest.mark.parametrize(
        "error",
        [
            {"message": "PERMISSION off", "details": [{"reason": "SERVICE_DISABLED"}]},
            {"message": "Access Not Configured", "errors": [{"reason": "accessNotConfigured"}]},
        ],
    )
    def test_a_service_that_is_switched_off_says_so(self, error: dict[str, object]) -> None:
        with pytest.raises(ApiDisabledError, match="Search Console API is switched off"):
            raise_for_error("Search Console API", self.response(403, {"error": error}))

    def test_google_ads_error_code_is_kept(self) -> None:
        code = {"authorizationError": "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION"}
        body = {
            "error": {
                "message": "The caller does not have permission",
                "details": [{"errors": [{"errorCode": code, "message": "Test access"}]}],
            }
        }
        with pytest.raises(ApiError) as info:
            raise_for_error("Google Ads API", self.response(403, body))
        assert info.value.reason == "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION"

    def test_permission_denied_is_api_error(self) -> None:
        with pytest.raises(ApiError):
            raise_for_error("svc", self.response(403, {"error": {"message": "PERMISSION_DENIED"}}))


class TestGoogleAds:
    def test_clean_customer_id(self) -> None:
        assert clean_customer_id("123-456-7890") == "1234567890"
        with pytest.raises(ValueError):
            clean_customer_id("12345")

    def test_search_follows_pages(self) -> None:
        bodies: list[dict[str, object]] = []
        headers: list[httpx.Headers] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            bodies.append(body)
            headers.append(request.headers)
            if "pageToken" not in body:
                return httpx.Response(200, json={"results": [{"n": 1}], "nextPageToken": "p2"})
            return httpx.Response(200, json={"results": [{"n": 2}]})

        settings = GoogleAdsSettings(customer_id="1234567890", login_customer_id="111-222-3333")
        ads = GoogleAdsClient(settings, FakeTokens(), http_client(handler))
        rows = ads.search("SELECT  campaign.id\n   FROM campaign")
        assert rows == [{"n": 1}, {"n": 2}]
        assert bodies[0] == {"query": "SELECT campaign.id FROM campaign"}
        assert bodies[1]["pageToken"] == "p2"
        assert headers[0]["authorization"] == "Bearer test-access-token"
        assert headers[0]["login-customer-id"] == "1112223333"

    def test_mutate_body(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={})

        ads = GoogleAdsClient(
            GoogleAdsSettings(customer_id="1234567890"), FakeTokens(), http_client(handler)
        )
        ads.mutate([{"op": 1}], validate_only=True)
        assert seen[0].url.path == "/v26/customers/1234567890/googleAds:mutate"
        assert "login-customer-id" not in seen[0].headers
        assert json.loads(seen[0].content) == {
            "mutateOperations": [{"op": 1}],
            "partialFailure": False,
            "validateOnly": True,
            "responseContentType": "MUTABLE_RESOURCE",
        }

    def test_list_accessible_customers(self) -> None:
        client = http_client(
            lambda r: httpx.Response(200, json={"resourceNames": ["customers/1", "customers/2"]})
        )
        assert list_accessible_customers(FakeTokens(), client, "v26") == ["1", "2"]


class TestSearchConsoleAndGitHub:
    def test_top_queries_request(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"rows": [{"keys": ["a"]}]})

        gsc = SearchConsoleClient(FakeTokens(), http_client(handler))
        rows = gsc.top_queries("sc-domain:example.com", dt.date(2026, 11, 1), dt.date(2026, 11, 28))
        assert rows == [{"keys": ["a"]}]
        assert "/sites/sc-domain%3Aexample.com/searchAnalytics/query" in str(seen[0].url)
        body = json.loads(seen[0].content)
        assert body["startDate"] == "2026-11-01" and body["dimensions"] == ["query"]

    def test_github_lists_blobs_only(self) -> None:
        tree = {
            "tree": [
                {"path": "b.html", "type": "blob"},
                {"path": "dir", "type": "tree"},
                {"path": "a.html", "type": "blob"},
            ]
        }
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=tree)

        gh = GitHubClient("gh-test", http_client(handler))
        assert gh.list_files("example/site", "main") == ["a.html", "b.html"]
        assert seen[0].url.params["recursive"] == "1"
        assert seen[0].headers["authorization"] == "Bearer gh-test"


class TestGoogleAuth:
    def test_parse_client_file(self) -> None:
        data = {"installed": {"client_id": "id", "client_secret": "secret", "x": 1}}
        assert parse_client_file(data) == GoogleOAuthClient(client_id="id", client_secret="secret")
        for wrong in ({"something": "else"}, [], {"type": "service_account", "client_id": "id"}):
            with pytest.raises(NotConfiguredError):
                parse_client_file(wrong)
        with pytest.raises(NotConfiguredError, match="made for a website"):
            parse_client_file({"web": {"client_id": "id", "client_secret": "secret"}})

    def test_the_project_for_links_to_googles_pages(self) -> None:
        named = {"client_id": "123-abc.apps", "client_secret": "s", "project_id": "my-project"}
        assert parse_client_file({"installed": named}).project == "my-project"
        assert GoogleOAuthClient(client_id="123-abc.apps", client_secret="s").project == "123"
        assert GoogleOAuthClient(client_id="cid", client_secret="s").project is None

    def test_fresh_token_is_reused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no refresh expected")

        token = GoogleToken(refresh_token="r", access_token="a", expires_at=4_000_000_000)
        creds = GoogleCredentials(CLIENT, token, http_client(handler))
        assert creds.access_token() == "a"

    def test_expired_token_is_refreshed_and_saved(self) -> None:
        saved: list[GoogleToken] = []

        def handler(request: httpx.Request) -> httpx.Response:
            form = urllib.parse.parse_qs(request.content.decode())
            assert form["grant_type"] == ["refresh_token"]
            return httpx.Response(200, json={"access_token": "new", "expires_in": 3600})

        token = GoogleToken(refresh_token="r", access_token="old", expires_at=0)
        creds = GoogleCredentials(CLIENT, token, http_client(handler), on_refresh=saved.append)
        assert creds.access_token() == "new"
        assert saved[0].access_token == "new" and saved[0].refresh_token == "r"

    def test_revoked_sign_in_says_how_to_fix(self) -> None:
        client = http_client(lambda r: httpx.Response(400, json={"error": "invalid_grant"}))
        creds = GoogleCredentials(CLIENT, GoogleToken(refresh_token="r"), client)
        with pytest.raises(AuthError, match="Google ended this sign-in") as error:
            creds.access_token()
        assert error.value.command == "setup --only google"

    def test_sign_in_loopback_with_pkce(self) -> None:
        exchanged: list[dict[str, list[str]]] = []

        def token_endpoint(request: httpx.Request) -> httpx.Response:
            exchanged.append(urllib.parse.parse_qs(request.content.decode()))
            return httpx.Response(
                200,
                json={
                    "access_token": "a",
                    "refresh_token": "r",
                    "expires_in": 3600,
                    "scope": "s1 s2",
                },
            )

        def browser(url: str) -> None:
            # Play Google's part: redirect back to the loopback address with a code.
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            assert query["code_challenge_method"] == ["S256"]
            assert query["access_type"] == ["offline"]
            back = f"{query['redirect_uri'][0]}?code=the-code&state={query['state'][0]}"
            threading.Thread(target=httpx.get, args=(back,), daemon=True).start()

        token = sign_in(
            CLIENT, ["s1", "s2"], http_client(token_endpoint), show_url=browser, open_browser=False
        )
        assert token.ends_at is None
        assert token.refresh_token == "r"
        assert token.scopes == ["s1", "s2"]
        form = exchanged[0]
        assert form["code"] == ["the-code"]
        assert form["redirect_uri"][0].startswith("http://127.0.0.1:")
        assert len(form["code_verifier"][0]) >= 43

    def answer(self, extra: str, **options: Any) -> tuple[list[httpx.Response], Any]:
        """Play Google's page: send ``extra`` back to the waiting sign-in."""
        seen: list[httpx.Response] = []

        def browser(url: str) -> None:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            back = f"{query['redirect_uri'][0]}?state={query['state'][0]}&{extra}"
            threading.Thread(target=lambda: seen.append(httpx.get(back)), daemon=True).start()

        def token_endpoint(request: httpx.Request) -> httpx.Response:
            body = {"access_token": "a", "refresh_token": "r", "refresh_token_expires_in": 604799}
            return httpx.Response(200, json=body)

        client = http_client(token_endpoint)
        return seen, sign_in(
            CLIENT, ["s1"], client, show_url=browser, open_browser=False, **options
        )

    def test_sign_in_goes_back_to_our_page_and_notices_an_end_date(self) -> None:
        seen, token = self.answer("code=c", back_to="http://127.0.0.1:1/#key=k")
        for _ in range(50):
            if seen:
                break
            time.sleep(0.02)
        assert seen[0].status_code == 302
        assert seen[0].headers["location"] == "http://127.0.0.1:1/#key=k"
        assert token.ends_at is not None and token.ends_at > time.time() + 600_000

    def test_a_cancelled_sign_in_is_said_in_words(self) -> None:
        with pytest.raises(AuthError, match="cancelled on Google's page"):
            self.answer("error=access_denied")

    def test_a_waiting_sign_in_can_be_stopped(self) -> None:
        client = http_client(lambda r: httpx.Response(500))
        with pytest.raises(AuthError, match="No answer came back"):
            sign_in(
                CLIENT,
                ["s1"],
                client,
                show_url=lambda url: None,
                open_browser=False,
                stop=lambda: True,
            )
