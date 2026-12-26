from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from ads_agent.connectors.business_profile import BusinessProfileClient
from ads_agent.connectors.website_folder import WebsiteFolder
from ads_agent.errors import ApiError
from ads_agent.snapshot import gaql
from ads_agent.snapshot.collector import collect, periods
from ads_agent.snapshot.models import Metrics, Period
from tests.factories import m, make_snapshot
from tests.fakes import FakeTokens, FakeWorld

TODAY = dt.date(2026, 12, 2)


class FakeSearchConsole:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.asked: list[tuple[str, dt.date, dt.date]] = []

    def top_queries(self, site_url: str, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
        self.asked.append((site_url, start, end))
        if self.fail:
            raise ApiError("Search Console API", 503, "backend error")
        return [{"keys": ["car wrap"], "clicks": 3, "impressions": 90, "position": 2.345}, {}]


class FakeGitHub:
    def get_repo(self, repo: str) -> dict[str, Any]:
        return {"default_branch": "main"}

    def list_files(self, repo: str, ref: str) -> list[str]:
        assert ref == "main"
        return ["index.html"]


class WorldAds:
    """GoogleAdsClient stand-in that answers from FakeWorld's rows."""

    def __init__(self) -> None:
        self.world = FakeWorld(today=TODAY)
        self.queries: list[str] = []

    def search(self, query: str) -> list[dict[str, Any]]:
        self.queries.append(query)
        return self.world.rows_for(" ".join(query.split()))


class TestParsers:
    def test_pick_and_num(self) -> None:
        row = {"a": {"b": "12"}}
        assert gaql.pick(row, "a.b") == "12"
        assert gaql.pick(row, "a.c", "x") == "x"
        assert gaql.num(row, "a.b") == 12.0
        assert gaql.num({"a": {"b": "junk"}}, "a.b") == 0.0

    def test_metrics_convert_micros_and_strings(self) -> None:
        row = {
            "metrics": {
                "impressions": "10",
                "clicks": "3",
                "costMicros": "12345678",
                "conversions": 1.5,
            }
        }
        assert gaql.metrics(row) == Metrics(impressions=10, clicks=3, cost=12.35, conversions=1.5)
        assert gaql.metrics({}) == Metrics()

    def test_campaigns_join_both_periods(self) -> None:
        rows = [
            {
                "campaign": {"id": "1", "name": "A", "status": "ENABLED"},
                "campaignBudget": {"id": "9", "amountMicros": "25000000"},
            }
        ]
        cur = [{"campaign": {"id": "1"}, "metrics": {"clicks": "5"}}]
        campaigns = gaql.parse_campaigns(rows, cur, [])
        assert campaigns[0].budget_id == "9"
        assert campaigns[0].daily_budget == 25.0
        assert campaigns[0].current.clicks == 5
        assert campaigns[0].previous == Metrics()

    def test_account_defaults(self) -> None:
        account = gaql.parse_account([])
        assert account.name == "(no name)" and account.currency == "USD"

    def test_queries_use_the_period(self) -> None:
        period = Period(start=dt.date(2026, 11, 1), end=dt.date(2026, 11, 28))
        assert "BETWEEN '2026-11-01' AND '2026-11-28'" in gaql.keywords(period)
        changes = gaql.change_events(dt.date(2026, 11, 1), dt.date(2026, 12, 1))
        assert "LIMIT 10000" in changes
        assert "user_email" not in changes  # who it was is personal data

    def test_change_events_keep_what_changed(self) -> None:
        event = {
            "resourceName": "customers/1/changeEvents/1700~2~3",
            "changeDateTime": "2026-11-20 10:00:00.123",
            "changeResourceType": "CAMPAIGN_BUDGET",
            "changeResourceName": "customers/1/campaignBudgets/91",
            "clientType": "GOOGLE_ADS_WEB_CLIENT",
            "resourceChangeOperation": "UPDATE",
            "campaign": "customers/1/campaigns/22",
            "changedFields": "amountMicros,name",
            "oldResource": {"campaignBudget": {"amountMicros": "20000000"}},
            "newResource": {"campaignBudget": {"amountMicros": "25000000"}},
        }
        full, bare = gaql.parse_change_events([{"changeEvent": event}, {"changeEvent": {}}])
        assert (full.id, full.campaign_id, full.ad_group_id) == ("1700~2~3", "22", None)
        assert full.fields == ["amountMicros", "name"]
        assert (full.old, full.new) == (
            {"amountMicros": "20000000"},
            {"amountMicros": "25000000"},
        )
        assert (bare.id, bare.fields, bare.new) == ("", [], {})

    def test_a_test_names_the_campaign_it_is_about(self) -> None:
        rows = [
            {
                "campaign": {
                    "id": "8",
                    "name": "Wraps [test]",
                    "experimentType": "EXPERIMENT",
                    "baseCampaign": "customers/1/campaigns/1",
                    "startDateTime": "2026-10-05 00:00:00",
                    "endDateTime": "2026-11-02 23:59:59",
                }
            },
            {"campaign": {"id": "1", "name": "Wraps", "baseCampaign": "customers/1/campaigns/1"}},
        ]
        trial, base = gaql.parse_every_campaign(rows)
        assert (trial.base_id, trial.starts[:10], trial.ends[:10]) == (
            "1",
            "2026-10-05",
            "2026-11-02",
        )
        assert base.base_id is None

    def test_days(self) -> None:
        row = {
            "campaign": {"id": "1"},
            "adGroup": {"id": "11"},
            "segments": {"date": "2026-12-01"},
            "metrics": {"clicks": "3"},
        }
        group, campaign = gaql.parse_days([row, {k: v for k, v in row.items() if k != "adGroup"}])
        assert (group.ad_group_id, group.date, group.numbers.clicks) == (
            "11",
            dt.date(2026, 12, 1),
            3,
        )
        assert campaign.ad_group_id is None


class TestCollector:
    def test_periods_end_yesterday_and_do_not_overlap(self) -> None:
        current, previous = periods(28, TODAY)
        assert current.end == dt.date(2026, 12, 1)
        assert current.days == 28 == previous.days
        assert previous.end == current.start - dt.timedelta(days=1)

    def test_collect_everything(self) -> None:
        ads = WorldAds()
        gsc = FakeSearchConsole()
        snap = collect(
            "run-1",
            ads,
            search_console=gsc,
            site_url="sc-domain:example.com",
            github=FakeGitHub(),
            repo="example/site",
            today=TODAY,
        )
        assert snap.account.name == "Example Wraps Co"
        assert len(ads.queries) == 19
        assert [(n.text, n.ad_group_id) for n in snap.negatives] == [("free", None), ("ppf", "11")]
        assert snap.campaigns[0].search_partners is True
        assert snap.campaigns[0].by_network["SEARCH_PARTNERS"].cost == 250.0
        assert snap.keywords[0].quality_score == 3
        assert snap.conversion_actions is not None
        assert {a.name: a.conversions for a in snap.conversion_actions} == {
            "Quote form": 10,
            "Calls from ads": 0,
        }
        clicks = {k.text: (k.current.clicks, k.previous) for k in snap.keywords}
        assert clicks == {
            "vinyl wrap": (90, m(300, 30, 80.0)),
            "car wrap denver": (150, m(1400, 140, 560.0, 7)),
        }
        assert {s.asset_id: s.campaign_id for s in snap.sitelinks} == {"502": "1", "501": None}
        assert snap.ad_urls[0].final_urls == ["https://example.com/"]
        assert snap.repo_files == ["index.html"]
        assert snap.search_queries is not None and snap.search_queries[0].position == 2.3
        # Search Console data lags, so its period is shifted back 3 days.
        assert gsc.asked[0][2] == dt.date(2026, 11, 28)
        assert snap.warnings == []

    def test_optional_sources_fail_softly(self) -> None:
        snap = collect(
            "run-1",
            WorldAds(),
            search_console=FakeSearchConsole(fail=True),
            site_url="sc-domain:example.com",
            today=TODAY,
        )
        assert snap.search_queries is None
        assert snap.repo_files is None
        assert snap.warnings and snap.warnings[0].startswith("Search Console skipped")

    def test_collect_profile_and_website_folder(self, tmp_path: Path) -> None:
        (tmp_path / "quote").mkdir()
        (tmp_path / "index.html").write_text("<h1>Home</h1>")
        (tmp_path / "quote" / "index.html").write_text("<form></form>")
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "node_modules" / "x.js").write_text("")
        world = FakeWorld()
        profile = BusinessProfileClient(FakeTokens(), world.client())
        snap = collect(
            "run-1",
            WorldAds(),
            business_profile=profile,
            location="locations/555",
            website_folder=WebsiteFolder(tmp_path),
            github=FakeGitHub(),
            repo="example/site",
            today=TODAY,
        )
        assert snap.repo_files == ["index.html", "quote/index.html"]  # folder wins over GitHub
        bp = snap.business_profile
        assert bp is not None and bp.website == "https://example.com/quote/"
        # Shifted back 3 days for reporting lag, 28 days each.
        assert bp.period.end == dt.date(2026, 11, 28) and bp.period.days == 28
        assert bp.current_actions["CALL_CLICKS"] == 28
        assert bp.searches_month == "2026-11"
        assert [s.impressions for s in bp.searches] == [120, 40, 0]
        assert "https://example.com/quote/" in snap.checked_urls()
        assert snap.warnings == []

    def test_profile_outage_is_a_warning(self) -> None:
        world = FakeWorld(business_profile_fails=True)
        snap = collect(
            "run-1",
            WorldAds(),
            business_profile=BusinessProfileClient(FakeTokens(), world.client()),
            location="locations/555",
            today=TODAY,
        )
        assert snap.business_profile is None
        assert snap.warnings[0].startswith("Business Profile skipped")

    def test_optional_ads_queries_fail_softly(self) -> None:
        class NoNetworks(WorldAds):
            def search(self, query: str) -> list[dict[str, Any]]:
                if "conversion_action" in query:
                    raise ApiError("Google Ads API", 403, "not allowed")
                return super().search(query)

        snap = collect("run-1", NoNetworks(), today=TODAY)
        assert snap.conversion_actions is None
        assert snap.keywords[0].previous is not None
        assert any("Google Ads (conversion" in w for w in snap.warnings)


class TestSnapshotModel:
    def test_lookups_and_totals(self) -> None:
        snap = make_snapshot()
        assert snap.campaign("2") is not None and snap.campaign("9") is None
        assert snap.keyword("11", "101") is not None
        assert snap.sitelink("501") is not None
        assert "https://example.com/" in snap.final_urls()
        totals = snap.totals("current")
        assert totals.clicks == 340 and totals.cost == 1760.0
        assert totals.cost_per_conversion == round(1760 / 12, 2)

    def test_snapshot_round_trips_as_json(self) -> None:
        snap = make_snapshot()
        assert type(snap).model_validate_json(snap.model_dump_json()) == snap

    def test_what_could_not_be_read_is_not_taken_for_zero(self) -> None:
        """Else a form would look broken, and a keyword would look new."""

        class HalfOfIt(WorldAds):
            def search(self, query: str) -> list[dict[str, Any]]:
                before = (
                    "FROM keyword_view" in query and "ad_group_criterion.keyword.text" not in query
                )
                if before or "segments.conversion_action" in query:
                    raise ApiError("Google Ads API", 500, "try again later")
                return super().search(query)

        snap = collect("run-1", HalfOfIt(), today=TODAY)
        assert snap.conversion_actions is None
        assert [k.previous for k in snap.keywords] == [None, None]
        assert len(snap.warnings) == 2
