"""Business Profile, website folder, search partners, conversion actions and Quality Score."""

from __future__ import annotations

import datetime as dt
import subprocess
from pathlib import Path

import pytest

from ads_agent.analysis.checks import CHECKS, CheckInputs
from ads_agent.analysis.findings import Findings
from ads_agent.analysis.summary import summarize
from ads_agent.changes.actions import ACTIONS
from ads_agent.config import ConfigStore, GoogleToken, Paths, Rules, Secrets
from ads_agent.connectors.business_profile import BusinessProfileClient
from ads_agent.connectors.website_folder import WebsiteFolder
from ads_agent.context import AppContext
from ads_agent.errors import NotConfiguredError
from ads_agent.report.markdown import render
from ads_agent.snapshot.models import (
    BusinessProfile,
    Campaign,
    ConversionAction,
    Period,
    ProfileSearch,
    Snapshot,
)
from tests.factories import (
    CUSTOMER_ID,
    GOOD_URL,
    change,
    kw,
    m,
    make_ctx,
    make_plan,
    make_snapshot,
    page_check,
)
from tests.fakes import FakeAds, FakeTokens, FakeWorld, http_client

CURRENT = Period(start=dt.date(2026, 11, 1), end=dt.date(2026, 11, 28))
PREVIOUS = Period(start=dt.date(2026, 10, 4), end=dt.date(2026, 10, 31))


def partner_campaign(
    *, partners: bool = True, partner_conv: float = 0, cost: float = 90.0
) -> Campaign:
    return Campaign(
        id="1",
        name="Wraps - Search",
        status="ENABLED",
        channel="SEARCH",
        bidding_strategy="MAXIMIZE_CLICKS",
        search_partners=partners,
        current=m(1000, 300, 1200.0, 10),
        by_network={
            "SEARCH": m(900, 280, 1200.0 - cost, 10 - partner_conv),
            "SEARCH_PARTNERS": m(100, 20, cost, partner_conv),
        },
    )


def profile(
    website: str | None = GOOD_URL, searches: list[ProfileSearch] | None = None
) -> BusinessProfile:
    return BusinessProfile(
        location="locations/555",
        title="Example Wraps Co",
        website=website,
        period=CURRENT,
        previous=PREVIOUS,
        current_actions={"CALL_CLICKS": 12, "WEBSITE_CLICKS": 30},
        previous_actions={"CALL_CLICKS": 10, "WEBSITE_CLICKS": 40},
        searches_month="2026-11",
        searches=searches or [],
    )


def run_check(name: str, snapshot: Snapshot, checks: list | None = None) -> list:
    return CHECKS[name](CheckInputs(snapshot=snapshot, rules=Rules(), page_checks=checks or []))


# ------------------------------------------------------------------ checks


class TestSearchPartners:
    def test_flags_costly_partners_without_conversions(self) -> None:
        [found] = run_check("search_partners", make_snapshot(campaigns=[partner_campaign()]))
        assert found.severity == "warning"
        assert found.allowed_actions == ["set_search_partners"]
        assert found.facts["partners"]["cost"] == 90.0
        assert found.facts["share_of_cost"] == 0.07

    @pytest.mark.parametrize(
        "campaign",
        [
            partner_campaign(partners=False),
            partner_campaign(partner_conv=1),
            partner_campaign(cost=1.0),
        ],
    )
    def test_quiet_when_off_converting_or_cheap(self, campaign: Campaign) -> None:
        assert run_check("search_partners", make_snapshot(campaigns=[campaign])) == []


class TestConversions:
    def test_no_primary_action_is_critical(self) -> None:
        actions = [ConversionAction(id="1", name="Page view", primary=False, conversions=50)]
        [found] = run_check("conversions", make_snapshot(conversion_actions=actions))
        assert found.severity == "critical"

    def test_silent_primary_action_is_info(self) -> None:
        actions = [
            ConversionAction(id="1", name="Quote form", primary=True, conversions=4),
            ConversionAction(id="2", name="Calls", primary=True, conversions=0),
        ]
        [found] = run_check("conversions", make_snapshot(conversion_actions=actions))
        assert found.severity == "info"
        assert found.title == "Nothing recorded this period by 'Calls'"

    def test_unknown_when_not_read(self) -> None:
        assert run_check("conversions", make_snapshot(conversion_actions=None)) == []


class TestQualityScores:
    def test_low_scores_with_clicks(self) -> None:
        low = kw("201", "wrap", clicks=10).model_copy(update={"quality_score": 2})
        no_clicks = kw("202", "foil", clicks=0).model_copy(update={"quality_score": 1})
        good = kw("203", "ppf", clicks=10).model_copy(update={"quality_score": 8})
        [found] = run_check("quality_scores", make_snapshot(keywords=[low, no_clicks, good]))
        assert "1 keywords" in found.title


class TestBusinessProfileCheck:
    def test_missing_website(self) -> None:
        [found] = run_check("business_profile", make_snapshot(business_profile=profile(None)))
        assert found.severity == "warning"

    def test_broken_website_is_critical(self) -> None:
        bad = page_check(GOOD_URL, ok=False)
        [found] = run_check("business_profile", make_snapshot(business_profile=profile()), [bad])
        assert found.severity == "critical"

    def test_searches_without_a_keyword(self) -> None:
        searches = [
            ProfileSearch(keyword="car wrap denver", value=120),  # covered by a keyword
            ProfileSearch(keyword="paint protection film", value=40),
            ProfileSearch(keyword="tint shop", under=15),  # too small to act on
        ]
        snap = make_snapshot(
            business_profile=profile(searches=searches),
            keywords=[kw("102", "car wrap denver", clicks=5)],
        )
        [found] = run_check("business_profile", snap, [page_check(GOOD_URL)])
        assert "1 searches" in found.title

    def test_no_profile_no_findings(self) -> None:
        assert run_check("business_profile", make_snapshot()) == []


# ------------------------------------------------------------- change type


class TestSetSearchPartners:
    def ctx(self, partners: bool = True):  # type: ignore[no-untyped-def]
        return make_ctx(make_snapshot(campaigns=[partner_campaign(partners=partners)]))

    def test_operation_json(self) -> None:
        item = change("set_search_partners", campaign_id="1", enabled=False)
        assert ACTIONS["set_search_partners"].check(item, self.ctx()) is None
        assert ACTIONS["set_search_partners"].operation(item, CUSTOMER_ID) == {
            "campaignOperation": {
                "update": {
                    "resourceName": f"customers/{CUSTOMER_ID}/campaigns/1",
                    "networkSettings": {"targetSearchNetwork": False},
                },
                "updateMask": "networkSettings.targetSearchNetwork",
            }
        }

    def test_rules(self) -> None:
        action = ACTIONS["set_search_partners"]
        off = change("set_search_partners", campaign_id="1", enabled=False)
        on_by_model = change("set_search_partners", campaign_id="1", enabled=True, source="model")
        assert "already off" in (action.check(off, self.ctx(partners=False)) or "")
        assert "owner's call" in (action.check(on_by_model, self.ctx(partners=False)) or "")
        missing = change("set_search_partners", campaign_id="9", enabled=False)
        assert "not in the snapshot" in (action.check(missing, self.ctx()) or "")

    def test_is_done_and_describe(self) -> None:
        action = ACTIONS["set_search_partners"]
        item = change("set_search_partners", campaign_id="1", enabled=False)
        off = [{"campaign": {"networkSettings": {"targetSearchNetwork": False}}}]
        assert action.is_done(item, FakeAds(off))
        assert not action.is_done(item, FakeAds([]))
        snap = make_snapshot(campaigns=[partner_campaign()])
        assert action.describe(item, snap) == "Turn search partners off in 'Wraps - Search'"


# ---------------------------------------------------------- connectors


class TestWebsiteFolder:
    def test_walk_skips_build_folders(self, tmp_path: Path) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "index.html").write_text("x")
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "node_modules" / "y.js").write_text("y")
        folder = WebsiteFolder(tmp_path)
        assert folder.list_files() == ["a/index.html"]
        assert folder.name == tmp_path.name

    def test_git_lists_tracked_files_only(self, tmp_path: Path) -> None:
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / "index.html").write_text("x")
        (tmp_path / "scratch.txt").write_text("not tracked")
        subprocess.run(["git", "-C", str(tmp_path), "add", "index.html"], check=True)
        assert WebsiteFolder(tmp_path).list_files() == ["index.html"]

    def test_missing_folder(self, tmp_path: Path) -> None:
        with pytest.raises(NotConfiguredError):
            WebsiteFolder(tmp_path / "nope").list_files()


class TestBusinessProfileClient:
    def test_reads_and_only_gets(self) -> None:
        world = FakeWorld()
        client = BusinessProfileClient(FakeTokens(), world.client())
        [location] = client.list_locations()
        assert location["title"] == "Example Wraps Co"
        assert client.get_location("locations/555")["websiteUri"] == GOOD_URL
        daily = client.daily_metrics("locations/555", dt.date(2026, 11, 1), dt.date(2026, 11, 3))
        assert sum(daily["CALL_CLICKS"].values()) == 3
        keywords = client.search_keywords("locations/555", dt.date(2026, 11, 1))
        assert keywords[2] == {"keyword": "wrap shop", "value": None, "under": 15}
        assert {r.method for r in world.requests} == {"GET"}
        assert all(r.headers["Authorization"] == "Bearer test-access-token" for r in world.requests)

    def test_pages_through_locations(self) -> None:
        def handler(request):  # type: ignore[no-untyped-def]
            import httpx

            if request.url.path == "/v1/accounts":
                return httpx.Response(200, json={"accounts": [{"name": "accounts/1"}]})
            if "pageToken" in request.url.params:
                return httpx.Response(200, json={"locations": [{"name": "locations/2"}]})
            return httpx.Response(
                200, json={"locations": [{"name": "locations/1"}], "nextPageToken": "p2"}
            )

        client = BusinessProfileClient(FakeTokens(), http_client(handler))
        assert [loc["name"] for loc in client.list_locations()] == ["locations/1", "locations/2"]


# -------------------------------------------------- secrets and sign-ins


class TestGoogleRoles:
    def test_old_single_token_becomes_both_roles(self) -> None:
        token = {"refresh_token": "r", "access_token": "a", "expires_at": 1, "scopes": []}
        secrets = Secrets.model_validate({"google_token": token})
        assert secrets.google_token("ads") == secrets.google_token("data")
        assert "google_token" not in secrets.model_dump()

    def test_refresh_keeps_shared_sign_in_in_step(self, isolated_env: Path) -> None:
        app = AppContext(Paths(isolated_env), http=http_client(lambda r: None))  # type: ignore[arg-type,return-value]
        shared = GoogleToken(refresh_token="same")
        other = GoogleToken(refresh_token="other")
        app.secrets.google_tokens = {"ads": shared, "data": shared}
        app._save_google_token("ads", GoogleToken(refresh_token="same", access_token="new"))
        assert app.secrets.google_tokens["data"].access_token == "new"
        app.secrets.google_tokens = {"ads": shared, "data": other}
        app._save_google_token("ads", GoogleToken(refresh_token="same", access_token="newer"))
        assert app.secrets.google_tokens["data"].refresh_token == "other"
        assert (
            ConfigStore(Paths(isolated_env)).load_secrets().google_tokens["ads"].access_token
            == "newer"
        )

    def test_missing_role_says_which(self, isolated_env: Path) -> None:
        app = AppContext(Paths(isolated_env), http=http_client(lambda r: None))  # type: ignore[arg-type,return-value]
        with pytest.raises(NotConfiguredError, match="Search Console / Business Profile"):
            app.google_credentials("data")


# ------------------------------------------------------------- report


class TestProfileReport:
    def test_summary_and_report_show_profile_and_networks(self) -> None:
        snap = make_snapshot(campaigns=[partner_campaign()], business_profile=profile())
        summary = summarize(snap)
        assert summary.business_profile is not None
        calls = summary.business_profile.actions["Calls"]
        assert calls[:2] == (12, 10) and calls[2] == 20.0
        text = render(snap, summary, Findings(run_id=snap.run_id, items=[]), make_plan([]))
        assert "## Business Profile (Maps)" in text
        assert "| Wraps - Search | SEARCH_PARTNERS | 20 |" in text


# ------------------------------------------------------------- redirects


class TestRedirects:
    def test_page_check_records_a_redirect(self) -> None:
        import httpx

        from ads_agent.site.page_check import check_url

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/old/":
                return httpx.Response(301, headers={"Location": "https://example.com/new/"})
            return httpx.Response(200, text="<html>new</html>")

        check = check_url("https://example.com/old/", http_client(handler))
        assert check.ok and check.redirected_to == "https://example.com/new/"
        assert not check.is_fresh_pass_for("https://example.com/old/")  # can't be a new target
        direct = check_url("https://example.com/new/", http_client(handler))
        assert direct.redirected_to is None and direct.is_fresh_pass_for(direct.url)

    def test_redirecting_sitelink_is_a_finding(self) -> None:
        from ads_agent.snapshot.models import Sitelink

        old = "https://example.com/old/"
        link = Sitelink(asset_id="9", link_text="Old page", final_urls=[old], campaign_id="1")
        moved = page_check(old).model_copy(update={"redirected_to": "https://example.com/new/"})
        found = run_check("final_urls", make_snapshot(sitelinks=[link], ad_urls=[]), [moved])
        assert [f.title for f in found] == [
            "Sitelink 'Old page' redirects to https://example.com/new/"
        ]
        assert found[0].allowed_actions == ["update_sitelink_url"]

    def test_live_pages_are_not_missing_from_code(self) -> None:
        built = "https://example.com/services/built-from-data/"
        from ads_agent.snapshot.models import AdUrl

        snap = make_snapshot(
            ad_urls=[AdUrl(ad_id="1", ad_group_id="11", final_urls=[built])], sitelinks=[]
        )
        assert run_check("repo_pages", snap) != []
        assert run_check("repo_pages", snap, [page_check(built)]) == []


def test_words_treat_plurals_as_the_same() -> None:
    from ads_agent.analysis.checks.search_console import words

    assert words("Car Wraps near me") == words("car wrap near me") == {"car", "wrap", "near"}
    assert words("glass") == {"glass"}


# ------------------------------------------------- keyword final URL


class TestSetKeywordFinalUrl:
    URL = "https://example.com/services/tesla/"

    def item(self) -> object:
        return change("set_keyword_final_url", ad_group_id="11", criterion_id="104", url=self.URL)

    def test_needs_a_fresh_direct_page_check(self) -> None:
        action = ACTIONS["set_keyword_final_url"]
        assert "not checked" in (action.check(self.item(), make_ctx()) or "")  # type: ignore[arg-type]
        moved = page_check(self.URL).model_copy(update={"redirected_to": "https://example.com/x/"})
        assert "redirects to" in (action.check(self.item(), make_ctx(page_checks=[moved])) or "")  # type: ignore[arg-type]
        good = make_ctx(page_checks=[page_check(self.URL)])
        assert action.check(self.item(), good) is None  # type: ignore[arg-type]

    def test_operation_and_read_back(self) -> None:
        action = ACTIONS["set_keyword_final_url"]
        assert action.operation(self.item(), CUSTOMER_ID) == {  # type: ignore[arg-type]
            "adGroupCriterionOperation": {
                "update": {
                    "resourceName": f"customers/{CUSTOMER_ID}/adGroupCriteria/11~104",
                    "finalUrls": [self.URL],
                },
                "updateMask": "finalUrls",
            }
        }
        done = [{"adGroupCriterion": {"finalUrls": [self.URL]}}]
        assert action.is_done(self.item(), FakeAds(done))  # type: ignore[arg-type]
        assert not action.is_done(self.item(), FakeAds([]))  # type: ignore[arg-type]
        assert "Send keyword 'cybertruck wrap' [BROAD]" in action.describe(
            self.item(), make_snapshot()
        )  # type: ignore[arg-type]

    def test_quality_score_finding_allows_it(self) -> None:
        low = kw("201", "tesla wrap", clicks=10).model_copy(update={"quality_score": 2})
        [found] = run_check("quality_scores", make_snapshot(keywords=[low]))
        assert found.allowed_actions == ["set_keyword_final_url"]
        assert found.facts["keywords"][0]["criterion_id"] == "201"


class TestNegativeBlocking:
    @pytest.mark.parametrize(
        ("text", "match", "search", "blocked"),
        [
            ("legal", "BROAD", "what is legal tint in colorado", True),
            ("legal tint", "BROAD", "tint that is legal", True),
            ("how to", "PHRASE", "how to wrap a car", True),
            ("how to", "PHRASE", "to how wrap", False),
            ("car wrap", "EXACT", "car wrap", True),
            ("car wrap", "EXACT", "car wrap denver", False),
        ],
    )
    def test_blocks(self, text: str, match: str, search: str, blocked: bool) -> None:
        from ads_agent.analysis.checks.search_terms import blocks
        from ads_agent.snapshot.models import NegativeKeyword

        neg = NegativeKeyword(campaign_id="1", text=text, match_type=match)
        assert blocks(neg, search) is blocked

    def test_already_blocked_terms_are_not_candidates(self) -> None:
        from ads_agent.snapshot.models import NegativeKeyword

        negs = [NegativeKeyword(campaign_id="1", text="diy", match_type="BROAD")]
        found = run_check("search_terms", make_snapshot(negatives=negs))
        assert "diy wrap kit" not in [f.facts["search_term"] for f in found]
