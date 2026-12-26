"""``ads-agent keywords``: what people search, by service, and what has no keyword yet."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ads_agent import cli, pipeline
from ads_agent.analysis.keyword_list import OTHER, OWN_NAME, KeywordList, make_list, read_planner
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError
from ads_agent.report.keywords import next_steps, now, tables
from ads_agent.snapshot.models import (
    NegativeKeyword,
    Period,
    ProfileSearch,
    Searches,
    SearchQuery,
    SearchTerm,
)
from tests.factories import kw, m
from tests.fakes import FakeWorld

PERIOD = Period(start=dt.date(2026, 9, 25), end=dt.date(2026, 12, 23))
WRAPS, PPF = "Color change wraps", "Paint protection film (PPF)"


def shown(query: str, impressions: int, position: float = 9) -> SearchQuery:
    return SearchQuery(query=query, clicks=0, impressions=impressions, position=position)


def typed(term: str, clicks: int = 1, conversions: float = 0) -> SearchTerm:
    numbers = m(clicks * 10, clicks, clicks * 2.0, conversions)
    return SearchTerm(term=term, status="NONE", campaign_id="1", ad_group_id="11", current=numbers)


def negative(text: str, campaign_id: str = "1", ad_group_id: str | None = None) -> NegativeKeyword:
    return NegativeKeyword(
        campaign_id=campaign_id, ad_group_id=ad_group_id, text=text, match_type="PHRASE"
    )


def listed(offered: list[str] | None = None, town: str = "", **found: Any) -> KeywordList:
    planner = found.pop("planner", None)
    return make_list(Searches(period=PERIOD, **found), offered or [], town, planner)


def one(found: KeywordList) -> Any:
    assert len(found.ideas) == 1
    return found.ideas[0]


class TestWithoutAnyAds:
    def test_first_list_comes_from_what_people_searched(self) -> None:
        found = listed(
            website=[
                shown("ppf near me", 300),
                shown("tesla ppf near me", 200),
                shown("paint protection film denver", 150),
                shown("car wrap near me", 120),
                shown("matte black car wrap", 40),
            ]
        )
        assert found.services() == [PPF, WRAPS]  # the biggest gap first
        assert found.start_with(PPF) == ["ppf near me", "paint protection film denver"]
        assert found.start_with(WRAPS) == ["car wrap"]
        assert all(now(idea) == "No keyword" for idea in found.ideas)

    def test_same_words_in_another_order_are_one_search(self) -> None:
        idea = one(
            listed(
                website=[shown("car wrap denver", 12, 8), shown("car wraps in denver", 30, 4)],
                maps=[ProfileSearch(keyword="Denver car wrap", value=20)],
            )
        )
        assert (idea.search, idea.website, idea.place, idea.maps) == (
            "car wraps in denver",
            42,
            4,
            20,
        )

    def test_a_handful_of_showings_proves_nothing(self) -> None:
        assert listed(website=[shown("car wrap denver", 9)]).ideas == []
        assert listed(maps=[ProfileSearch(keyword="car wrap", value=0)]).ideas == []

    def test_the_shops_own_name_stands_apart(self) -> None:
        found = listed(names=["Example Wraps"], website=[shown("examplewraps denver", 80)])
        assert one(found).service == OWN_NAME
        assert tables(found, "USD", short=True) == []
        assert len(tables(found, "USD", short=False)) == 1

    def test_pieces_of_a_search_are_no_keywords(self) -> None:
        found = listed(website=[shown("denver co ppf near downtown", 90)])
        for phrase in found.start_with(PPF):
            assert not phrase.startswith("co") and not phrase.endswith("near")
        assert listed(website=[shown("roof rack service", 90)]).start_with(OTHER) == []


class TestWithAds:
    def test_a_lead_beats_any_number_of_showings(self) -> None:
        found = listed(
            ads=[typed("wrap my truck", 5, conversions=1)], website=[shown("car wrap", 900)]
        )
        assert [idea.search for idea in found.ideas] == ["wrap my truck", "car wrap"]
        assert (found.ideas[0].leads, found.ideas[0].cost) == (1, 10)

    @pytest.mark.parametrize(
        ("match_type", "text", "expected"),
        [
            ("PHRASE", "car wrap", "Keyword 'car wrap'"),
            ("EXACT", "car wraps denver", "Keyword 'car wraps denver'"),
            ("EXACT", "car wrap", "No keyword"),  # exact doesn't reach the longer search
            ("PHRASE", "tesla car wrap", "No keyword"),
        ],
    )
    def test_whether_a_keyword_reaches_it(self, match_type: str, text: str, expected: str) -> None:
        found = listed(
            website=[shown("car wrap denver", 50)],
            keywords=[kw("1", text, match_type=match_type)],
        )
        assert now(one(found)) == expected

    def test_a_paused_keyword_reaches_nobody(self) -> None:
        keywords = [kw("1", "car wrap", match_type="PHRASE", status="PAUSED")]
        assert one(listed(website=[shown("car wrap denver", 50)], keywords=keywords)).is_new

    def test_ads_that_already_showed_count_as_reached(self) -> None:
        idea = one(listed(ads=[typed("vinyl car wrap")], website=[shown("vinyl car wrap", 50)]))
        assert now(idea) == "Your ads already show"

    def test_blocked_only_when_no_campaign_would_show(self) -> None:
        search = [shown("fleet wraps denver", 60)]
        one_group = negative("fleet", ad_group_id="11")  # sends it to the ad group next door
        wraps, fleet = kw("1", "car wrap"), kw("2", "fleet wraps", ad_group_id="12")
        idea = one(listed(website=search, keywords=[wraps, fleet], negatives=[one_group]))
        assert now(idea) == "Keyword 'fleet wraps'"

        two = [wraps, kw("3", "ppf", campaign_id="2")]
        half = one(listed(website=search, keywords=two, negatives=[negative("fleet")]))
        assert half.is_new
        both = [negative("fleet"), negative("fleet", campaign_id="2")]
        assert (
            now(one(listed(website=search, keywords=two, negatives=both))) == "Blocked by 'fleet'"
        )

    def test_who_never_buys_is_marked_unless_they_did(self) -> None:
        assert now(one(listed(website=[shown("diy car wrap", 50)]))) == "Wants to do it themselves"
        assert one(listed(ads=[typed("diy car wrap", 3, conversions=1)])).not_a_customer == ""
        not_offered = one(listed(["ppf", "tint", "ceramic"], website=[shown("car wrap", 50)]))
        assert now(not_offered) == f"You don't offer this: {WRAPS}"


class TestWithoutNumbers:
    def test_words_to_look_up_are_not_in_the_list(self) -> None:
        found = listed(["tint", "ppf"], "Denver", website=[shown(f"ppf {n}", 50) for n in "abc"])
        assert found.to_look_up == ["tint", "tint near me", "tint cost", "tint denver"]
        assert {idea.service for idea in found.ideas} == {PPF}
        assert "tint near me" in " ".join(next_steps(found))

    def test_keyword_planner_fills_the_gap(self) -> None:
        idea = one(listed(planner={"window tint denver": 320}))
        assert (idea.service, idea.planner, idea.is_new) == ("Window tint", 320, True)


class TestPlannerFile:
    ROWS = (
        "Keyword\tCurrency\tAvg. monthly searches\tCompetition\n"
        "car wrap\tUSD\t2,900\tHigh\nppf denver\tUSD\t1K – 10K\tLow\nodd one\tUSD\t\tLow\n"
    )

    @pytest.mark.parametrize("encoding", ["utf-16", "utf-8"])
    def test_as_google_saves_it(self, tmp_path: Path, encoding: str) -> None:
        file = tmp_path / "Keyword Stats.csv"
        file.write_text(f"Keyword Stats\nNovember 2026\n{self.ROWS}", encoding=encoding)
        assert read_planner(file) == {"car wrap": 2900, "ppf denver": 1000}

    def test_as_a_spreadsheet_saves_it(self, tmp_path: Path) -> None:
        file = tmp_path / "list.csv"
        file.write_text('Keyword,Avg. monthly searches\ncar wrap,"1,300"\n', encoding="utf-8")
        assert read_planner(file) == {"car wrap": 1300}

    def test_another_file(self, tmp_path: Path) -> None:
        file = tmp_path / "customers.csv"
        file.write_text("Name,Car\n", encoding="utf-8")
        with pytest.raises(AdsAgentError, match="isn't a list from Keyword Planner"):
            read_planner(file)
        with pytest.raises(AdsAgentError, match="I can't open"):
            read_planner(tmp_path / "missing.csv")


class TestCommand:
    def invoke(self, app: AppContext, monkeypatch: pytest.MonkeyPatch, *args: str) -> Any:
        monkeypatch.setattr(cli, "context", lambda: app)
        return CliRunner().invoke(cli.app, ["keywords", *args], env={"COLUMNS": "200"})

    def test_reads_everything_and_changes_nothing(
        self, connected_app: AppContext, world: FakeWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = self.invoke(connected_app, monkeypatch)
        assert result.exit_code == 0, result.output
        assert "paint protection film" in result.output
        assert world.mutations == []
        [file] = connected_app.paths.keywords.iterdir()
        text = file.read_text(encoding="utf-8")
        assert "| paint protection film |  |  |  | 120 |  | No keyword |" in text  # three months
        assert "diy wrap kit" not in text  # cost money, but no number speaks for it

    def test_works_before_the_first_ad(
        self, connected_app: AppContext, world: FakeWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connected_app.settings.google_ads = None
        result = self.invoke(connected_app, monkeypatch)
        assert result.exit_code == 0, result.output
        assert "car wrap denver" in result.output
        assert not any("googleads" in str(r.url) for r in world.requests)

    def test_one_source_that_fails_doesnt_stop_the_rest(
        self, connected_app: AppContext, world: FakeWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world.search_console_fails = True
        result = self.invoke(connected_app, monkeypatch)
        assert result.exit_code == 0
        assert "Not read: Search Console" in result.output

    def test_nothing_connected(self, connected_app: AppContext) -> None:
        settings = connected_app.settings
        settings.google_ads = settings.search_console = settings.business_profile = None
        with pytest.raises(AdsAgentError, match="No Google account"):
            pipeline.find_keywords(connected_app)
