"""Connecting Google: what one sign-in can open, and what to do about each problem."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from ads_agent.config import GoogleOAuthClient, GoogleToken, Paths
from ads_agent.connectors.google_auth import SCOPE_GOOGLE_ADS, SCOPE_SEARCH_CONSOLE
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, NotConfiguredError
from ads_agent.setup import google as google_mod
from ads_agent.setup.google import Choice, GoogleSetup, host, key_page
from tests.fakes import FakeWorld, http_client

FAR = 4_000_000_000


def token(name: str, scopes: list[str] | None = None) -> GoogleToken:
    return GoogleToken(
        refresh_token=f"r-{name}", access_token=name, expires_at=FAR, scopes=scopes or []
    )


@pytest.fixture
def app(isolated_env: Path, world: FakeWorld) -> AppContext:
    app = AppContext(Paths(isolated_env), http=world.client())
    app.secrets.google_client = GoogleOAuthClient(client_id="123-x", client_secret="s")
    app.secrets.google_tokens = {"ads": token("a"), "data": token("a")}
    return app


def answering(app: AppContext, handler: Any) -> GoogleSetup:
    app.http = http_client(handler)
    return GoogleSetup(app)


def google_error(status: int, message: str, **error: Any) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": message, **error}})


def refused(code: str) -> httpx.Response:
    """How the Google Ads API says no: the reason is deep in the details."""
    details = [{"errors": [{"errorCode": {"authorizationError": code}}]}]
    return google_error(403, "The caller does not have permission", details=details)


class TestLook:
    def test_ready_with_the_obvious_choice(self, app: AppContext) -> None:
        setup = GoogleSetup(app)
        look = setup.look("ads")
        assert (look.state, look.chosen) == ("ready", "1234567890")
        assert look.choices[0].label == "Example Wraps Co"
        assert look.choices[0].note == "1,400 USD spent in the last 30 days"
        setup.choose(look)
        assert app.settings.google_ads and app.settings.google_ads.customer_id == "1234567890"

    def test_not_signed_in(self, app: AppContext) -> None:
        app.secrets.google_tokens = {}
        assert GoogleSetup(app).look("ads").state == "signed_out"

    def test_box_not_ticked(self, app: AppContext) -> None:
        app.secrets.google_tokens = {"data": token("a", [SCOPE_GOOGLE_ADS])}
        look = GoogleSetup(app).look("search_console")
        assert look.state == "not_allowed" and "tick every box" in look.message

    def test_switched_off_links_to_the_switch(self, app: AppContext) -> None:
        off = google_error(403, "API has not been used", details=[{"reason": "SERVICE_DISABLED"}])
        look = answering(app, lambda r: off).look("search_console")
        assert look.state == "switched_off"
        assert look.link == (
            "https://console.cloud.google.com/flows/enableapi"
            "?apiid=searchconsole.googleapis.com&project=123"
        )

    @pytest.mark.parametrize(
        "details",
        [
            [],
            [
                {
                    "errors": [
                        {
                            "errorCode": {
                                "authorizationError": "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION"
                            }
                        }
                    ]
                }
            ],
        ],
    )
    def test_test_access_explains_explorer(self, app: AppContext, details: list[Any]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("listAccessibleCustomers"):
                return httpx.Response(200, json={"resourceNames": ["customers/1234567890"]})
            return google_error(403, "The caller does not have permission", details=details)

        look = answering(app, handler).look("ads")
        assert look.state == "needs_access" and "Explorer" in look.message
        assert look.link == "https://console.cloud.google.com/google/ads-apis/overview?project=123"

    @pytest.mark.parametrize(
        ("code", "words", "link"),
        [
            ("MISSING_TOS", "accept the terms", "ads-apis/overview?project=123"),
            ("INCOMPLETE_SIGNUP", "isn't finished yet", "https://ads.google.com/"),
        ],
    )
    def test_other_refusals_say_what_is_missing(
        self, app: AppContext, code: str, words: str, link: str
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("listAccessibleCustomers"):
                return httpx.Response(200, json={"resourceNames": ["customers/1234567890"]})
            return refused(code)

        look = answering(app, handler).look("ads")
        assert look.state == "needs_access" and words in look.message
        assert look.link and look.link.endswith(link)

    def test_a_test_account_is_never_offered_as_the_shop(
        self, app: AppContext, world: FakeWorld
    ) -> None:
        """With "Test" access only test accounts open. Taking one would hide the real problem."""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("listAccessibleCustomers"):
                names = ["customers/1234567890", "customers/2222222222"]
                return httpx.Response(200, json={"resourceNames": names})
            if "2222222222" in request.url.path:
                return refused("CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION")
            return world.handle(request)

        look = answering(app, handler).look("ads")
        assert (look.state, look.choices) == ("needs_access", [])

    def test_an_unfinished_account_does_not_hide_a_good_one(
        self, app: AppContext, world: FakeWorld
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("listAccessibleCustomers"):
                names = ["customers/2222222222", "customers/1234567890"]
                return httpx.Response(200, json={"resourceNames": names})
            return (
                refused("INCOMPLETE_SIGNUP")
                if "2222222222" in str(request.url)
                else (world.handle(request))
            )

        look = answering(app, handler).look("ads")
        assert (look.state, look.chosen) == ("ready", "1234567890")

    def test_business_profile_waits_for_google(self, app: AppContext) -> None:
        look = answering(app, lambda r: google_error(429, "Quota exceeded")).look(
            "business_profile"
        )
        assert look.state == "needs_access" and "everything else works" in look.message

    def test_sign_in_ended(self, app: AppContext) -> None:
        app.secrets.google_tokens = {"ads": GoogleToken(refresh_token="old")}
        look = answering(app, lambda r: httpx.Response(400, json={"error": "invalid_grant"})).look(
            "ads"
        )
        assert look.state == "signed_out" and "Google ended this sign-in" in look.message

    def test_no_internet(self, app: AppContext) -> None:
        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        assert answering(app, offline).look("search_console").state == "no_answer"

    def test_nothing_here(self, app: AppContext) -> None:
        look = answering(app, lambda r: httpx.Response(200, json={})).look("search_console")
        assert look.state == "nothing_here" and "no website" in look.message


class TestAdsAccounts:
    def world(self, request: httpx.Request) -> httpx.Response:
        """A closed account, a quiet one, and a manager account with a busy one under it."""
        if request.url.path.endswith("listAccessibleCustomers"):
            ids = ["1000000001", "1000000002", "1000000003"]
            return httpx.Response(200, json={"resourceNames": [f"customers/{i}" for i in ids]})
        cid = request.url.path.split("/")[3]
        query = json.loads(request.content)["query"]
        if cid == "1000000001":
            code = {"authorizationError": "CUSTOMER_NOT_ENABLED"}
            return google_error(403, "PERMISSION", details=[{"errors": [{"errorCode": code}]}])
        if "customer_client" in query:
            assert request.headers["login-customer-id"] == "1000000003"
            client = {"id": "1000000009", "descriptiveName": "Busy", "currencyCode": "USD"}
            return httpx.Response(200, json={"results": [{"customerClient": client}]})
        if "DURING LAST_30_DAYS" in query:
            if cid == "1000000009":
                assert request.headers["login-customer-id"] == "1000000003"
            micros = "900000000" if cid == "1000000009" else "0"
            return httpx.Response(200, json={"results": [{"metrics": {"costMicros": micros}}]})
        card = {"id": cid, "descriptiveName": "Quiet", "manager": cid == "1000000003"}
        return httpx.Response(200, json={"results": [{"customer": card}]})

    def test_managers_are_followed_and_the_busiest_comes_first(self, app: AppContext) -> None:
        setup = answering(app, self.world)
        look = setup.look("ads")
        assert [(c.id, c.label, c.through) for c in look.choices] == [
            ("1000000009", "Busy", "1000000003"),
            ("1000000002", "Quiet", None),
        ]
        setup.choose(look)
        saved = app.settings.google_ads
        assert saved and saved.customer_id == "1000000009"
        assert saved.login_customer_id == "1000000003"

    def test_the_account_in_use_stays_first(self, app: AppContext) -> None:
        setup = answering(app, self.world)
        setup.choose(setup.look("ads"), "1000000002")
        assert setup.look("ads").choices[0].id == "1000000002"

    def test_a_choice_must_be_on_the_list(self, app: AppContext) -> None:
        setup = answering(app, self.world)
        with pytest.raises(AdsAgentError, match="isn't on the list"):
            setup.choose(setup.look("ads"), "9999999999")


class TestWebsiteFit:
    SITES = ("https://other.test/", "https://www.example.com/", "sc-domain:example.com")

    def pick(self, app: AppContext, website: str | None) -> tuple[str | None, list[Choice]]:
        choices = [Choice(id=s, label=s) for s in self.SITES]
        return GoogleSetup(app)._best("search_console", choices, website)

    def test_the_shops_own_website_wins_and_the_whole_domain_first(self, app: AppContext) -> None:
        chosen, ordered = self.pick(app, "https://example.com/quote/")
        assert chosen == "sc-domain:example.com"
        assert [c.id for c in ordered][1] == "https://www.example.com/"

    def test_no_guess_without_a_match(self, app: AppContext) -> None:
        assert self.pick(app, "https://shop.test")[0] is None
        assert self.pick(app, None)[0] is None

    def test_the_website_comes_from_the_ads(self, app: AppContext) -> None:
        setup = GoogleSetup(app)
        assert setup.website() is None
        setup.choose(setup.look("ads"))
        assert setup.website() == "example.com"

    def test_host(self) -> None:
        assert host("https://www.example.com/a?b") == host("sc-domain:example.com") == "example.com"
        assert host("example.com") == "example.com"
        assert host("") is None and host(None) is None and host("http://[bad") is None


class TestSignIn:
    def setup(self, app: AppContext, name: str) -> GoogleSetup:
        def sign_in(client: Any, scopes: list[str], http: Any, **kwargs: Any) -> GoogleToken:
            self.scopes, self.client = scopes, client
            return token(name, scopes)

        return GoogleSetup(app, sign_in)

    def only(self, monkeypatch: pytest.MonkeyPatch, **opens: str) -> None:
        """``ads="a"`` means only login "a" can open Google Ads, and so on."""
        ads, sites = google_mod.list_accessible_customers, google_mod.SearchConsoleClient.list_sites

        def customers(tokens: Any, http: Any, version: str) -> list[str]:
            return ads(tokens, http, version) if tokens.access_token() == opens["ads"] else []

        def list_sites(self: Any) -> Any:
            return sites(self) if self._tokens.access_token() == opens["sites"] else []

        monkeypatch.setattr(google_mod, "list_accessible_customers", customers)
        monkeypatch.setattr(google_mod.SearchConsoleClient, "list_sites", list_sites)

    def test_a_login_that_opens_less_does_not_replace_one_that_works(
        self, app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.only(monkeypatch, ads="b", sites="a")
        self.setup(app, "b").sign_in(["ads", "search_console"])
        assert self.scopes == [SCOPE_GOOGLE_ADS, SCOPE_SEARCH_CONSOLE]
        tokens = app.secrets.google_tokens
        assert (tokens["ads"].access_token, tokens["data"].access_token) == ("b", "a")

    def test_an_explicit_switch_is_always_taken(self, app: AppContext) -> None:
        self.setup(app, "b").sign_in(["ads"])
        tokens = app.secrets.google_tokens
        assert (tokens["ads"].access_token, tokens["data"].access_token) == ("b", "a")

    def test_a_new_key_waits_until_it_has_signed_in(self, app: AppContext) -> None:
        setup = self.setup(app, "b")
        setup.save_key(json.dumps({"installed": {"client_id": "456-y", "client_secret": "s"}}))
        assert setup.has_new_key and app.secrets.google_client.client_id == "123-x"
        assert app.secrets.google_tokens["ads"].access_token == "a"
        setup.sign_in(["ads"])
        assert self.client.client_id == "456-y" and not setup.has_new_key
        assert app.secrets.google_client.client_id == "456-y"
        assert set(app.secrets.google_tokens) == {"ads"}  # the old sign-ins belong to the old key

    def test_a_sign_in_covers_what_is_already_connected(self, app: AppContext) -> None:
        setup = self.setup(app, "b")
        setup.choose(setup.look("search_console"))
        assert setup.wanted(["business_profile"]) == ["search_console", "business_profile"]
        assert setup.wanted(["ads"]) == ["ads"]

    def test_needs_a_key_first(self, app: AppContext) -> None:
        app.secrets.google_client = None
        with pytest.raises(NotConfiguredError, match="First choose the key file"):
            self.setup(app, "b").sign_in(["ads"])

    def test_the_key_page_is_googles(self) -> None:
        assert key_page() == (
            "https://console.cloud.google.com/auth/overview/personal?clientType=desktop&isAgent=true"
        )
