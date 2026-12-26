"""The report in plain words, and the made-up shop that shows it."""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

import pytest

from ads_agent import demo
from ads_agent.analysis.checks import CHECKS, CheckInputs, run_all
from ads_agent.analysis.findings import Finding, Findings
from ads_agent.changes.models import Change
from ads_agent.config import Rules, Settings, ShopSettings
from ads_agent.memory.endings import Ending
from ads_agent.memory.history import History
from ads_agent.report import plain
from ads_agent.report.in_words import in_words
from ads_agent.report.plain import Card, PlainReport, build, many, money
from ads_agent.site.page_check import PageCheck
from ads_agent.snapshot.models import (
    NO_NAME,
    AdUrl,
    BusinessProfile,
    Campaign,
    ConversionAction,
    Metrics,
    Period,
    ProfileSearch,
    Snapshot,
)
from tests.factories import (
    BROKEN_URL,
    GOOD_URL,
    change,
    kw,
    m,
    make_plan,
    make_snapshot,
    page_check,
)

JARGON = re.compile(r"\b(conversion|CPA|CTR|CPC|impression|match type|campaign_id)s?\b")


def report(
    snapshot: Snapshot | None = None,
    *,
    settings: Settings | None = None,
    pages: list[PageCheck] | None = None,
    changes: list[Change] | None = None,
    history: History | None = None,
) -> PlainReport:
    """Through the real checks, like the page does it."""
    snapshot, settings = snapshot or make_snapshot(), settings or Settings()
    pages = [page_check(BROKEN_URL, ok=False)] if pages is None else pages
    items = run_all(CheckInputs(snapshot=snapshot, rules=settings.rules, page_checks=pages))
    findings = Findings(run_id=snapshot.run_id, items=items)
    return build(snapshot, findings, make_plan(changes or []), settings, history)


def card(result: PlainReport, words: str) -> Card:
    found = [c for c in result.cards if words in c.title]
    assert len(found) == 1, [c.title for c in result.cards]
    return found[0]


def one_campaign(**fields: Any) -> Snapshot:
    first: Campaign = make_snapshot().campaigns[0]
    return make_snapshot(campaigns=[first.model_copy(update=fields)])


class TestEveryCheckHasWords:
    def test_no_check_is_left_out(self) -> None:
        missing = [name for name in CHECKS if not hasattr(plain._Writer, name)]
        assert not missing, "write a method for it in report/plain.py"

    def test_an_unknown_check_is_still_shown(self) -> None:
        new = Finding(id="x", check="new_check", severity="warning", title="Something", facts={})
        snapshot = make_snapshot()
        findings = Findings(run_id=snapshot.run_id, items=[new])
        cards = build(snapshot, findings, make_plan([]), Settings()).cards
        assert [(c.level, c.title) for c in cards] == [("look", "Something")]


class TestCards:
    def test_order_is_fix_then_look_then_idea(self) -> None:
        levels = [c.level for c in report().cards]
        assert levels == sorted(levels, key=["fix", "look", "idea"].index)
        assert set(levels) == {"fix", "look", "idea"}

    def test_one_broken_link_says_all_in_its_text(self) -> None:
        broken = card(report(), "'Free Quote'")
        assert broken.title == "The link 'Free Quote' leads to a page that doesn't work"
        assert f"{BROKEN_URL}: The page doesn't exist (404)." in broken.why
        assert broken.table is None

    def test_many_broken_links_get_a_table(self) -> None:
        pages = [page_check(u, ok=False) for u in (BROKEN_URL, "https://example.com/")]
        broken = card(report(pages=pages), "links in your ads lead to pages that don't work")
        assert broken.table and broken.table.label == "2 links"
        assert [row[0] for row in broken.table.rows] == ["Free Quote", "An ad"]

    def test_a_detour_is_no_emergency(self) -> None:
        moved = page_check(GOOD_URL)
        moved.redirected_to = "https://example.com/new/"
        snapshot = make_snapshot(ad_urls=[], repo_files=[])
        snapshot.sitelinks[0].final_urls = [GOOD_URL]
        found = card(report(snapshot, pages=[moved]), "detour")
        assert (found.level, found.title) == ("look", "1 link in your ads takes a detour")
        assert found.table and found.table.rows == [
            ["Free Quote", GOOD_URL, "https://example.com/new/"]
        ]

    @pytest.mark.parametrize(
        ("problem", "words"),
        [
            ("returned 404", "The page doesn't exist (404)"),
            ("could not load: timeout", "The page doesn't load"),
            ("no element with id 'contact'", "The part of the page it should jump to is missing"),
            ("robots noindex", "The page tells Google to stay away"),
            ("not https", "The address isn't secure (no https)"),
            ("returned 500", "returned 500"),
        ],
    )
    def test_page_problems_in_words(self, problem: str, words: str) -> None:
        pages = [page_check(BROKEN_URL, ok=False, problems=[problem])]
        assert f"{words}." in card(report(pages=pages), "'Free Quote'").why

    def test_searches_say_who_is_rather_not_a_customer(self) -> None:
        settings = Settings(rules=Rules(min_waste_cost=10))
        found = card(report(settings=settings), "went to")
        assert found.title == "$57 went to 2 searches without a lead"
        assert found.do.startswith("These look like people who rarely become a customer.")
        assert "Leave the other" not in found.do
        assert found.table and [row[3] for row in found.table.rows] == [
            "Wants to do it themselves",
            "Looks for work or training",
        ]

    @pytest.mark.parametrize(
        ("searches", "start", "end"),
        [
            (["diy wrap kit"], "This looks like someone who rarely", "as a negative keyword."),
            (["matte wrap"], "Nothing looks wrong at first sight", "as a customer."),
            (["diy kit", "matte wrap"], "1 search here looks like someone", "than one visit."),
            (["diy kit", "wrap jobs", "red wrap"], "2 searches here look like people", "visit."),
        ],
    )
    def test_search_advice_fits_the_number(self, searches: list[str], start: str, end: str) -> None:
        found = [
            Finding(
                id=text,
                check="search_terms",
                severity="warning",
                title=text,
                facts={"search_term": text, "cost": 20.0, "clicks": 4},
            )
            for text in searches
        ]
        advice = plain._Writer(make_snapshot(), Settings()).search_terms(found)[0].do
        assert advice.startswith(start) and advice.endswith(end)

    def test_counting_problems_come_first(self) -> None:
        """If leads aren't counted, everything below can mislead."""
        silent = [ConversionAction(id="71", name="Calls", primary=True)]
        result = report(make_snapshot(conversion_actions=silent))
        looks = [c.title for c in result.cards if c.level == "look"]
        assert looks[0] == "'Calls' counted nothing in these weeks"
        no_goal = report(make_snapshot(conversion_actions=[])).cards[0]
        assert no_goal.title == "Google Ads doesn't know what a lead is for you"
        assert no_goal.level == "fix" and "'Goals'" in no_goal.do

    def test_maps_listing(self) -> None:
        def profile(website: str | None) -> Snapshot:
            weeks = make_snapshot()
            return make_snapshot(
                business_profile=BusinessProfile(
                    location="locations/1",
                    title="Example",
                    website=website,
                    period=weeks.current,
                    previous=weeks.previous,
                    searches=[ProfileSearch(keyword="ceramic shop", value=90)],
                    searches_month="2026-11",
                )
            )

        assert card(report(profile(None)), "no website button").level == "look"
        broken = report(profile(BROKEN_URL))
        assert card(broken, "website button on Google Maps leads to").level == "fix"
        ideas = card(broken, "on Google Maps with searches")
        assert ideas.table and ideas.table.rows == [["ceramic shop", "90"]]

    def test_pages_missing_from_the_website_code(self) -> None:
        found = card(report(pages=[]), "not found in your website's code")
        assert found.table and [GOOD_URL] not in found.table.rows

    def test_long_tables_are_cut_and_say_so(self) -> None:
        rows = [[f"search {i}"] for i in range(20)]
        table = plain._table(["Search"], rows)
        assert (table.label, len(table.rows), table.more) == ("20 searches", plain.MAX_ROWS, 8)


class TestMonthlyBudget:
    def settings(self, limit: float) -> Settings:
        return Settings(shop=ShopSettings(monthly_budget=limit))

    def test_warns_when_the_daily_budgets_add_up_to_more(self) -> None:
        found = card(report(settings=self.settings(1500)), "a month")
        assert found.title == "Your ads may spend $2,128 a month, more than the $1,500 you want"
        assert "$49 at most" in found.do and found.level == "fix"

    def test_all_right_when_it_fits(self) -> None:
        result = report(settings=self.settings(2100))  # $2,128: close enough to the limit
        assert "Your daily budgets fit your limit of $2,100 a month" in result.fine

    def test_a_shared_budget_counts_once_and_paused_ones_do_not(self) -> None:
        snapshot = make_snapshot()
        snapshot.campaigns[0].status = "PAUSED"
        assert snapshot.most_per_month() == pytest.approx(20 * 30.4)
        assert snapshot.most_per_month({"91": 70}) == pytest.approx(20 * 30.4)
        snapshot = make_snapshot()
        snapshot.campaigns[1] = snapshot.campaigns[0].model_copy(update={"id": "2"})
        assert snapshot.most_per_month() == pytest.approx(50 * 30.4)
        assert snapshot.most_per_month({"91": 70}) == pytest.approx(70 * 30.4)


class TestLinesUntilADay:
    def history(self, *days: int) -> History:
        """Counted from Dec 2, the day of the report."""
        today = dt.date(2026, 12, 2)
        endings = [
            Ending(
                ad_id=str(number),
                line=f"Offer {day}",
                after="Color Change",
                last_day=today + dt.timedelta(days=day),
            )
            for number, day in enumerate(days)
        ]
        return History(since=today, today=today, endings=endings)

    def test_what_still_shows(self) -> None:
        result = report(history=self.history(9, 0, 9))
        assert result.until == [
            "'Offer 0' shows until Dec 2. The first report after that asks you to put "
            "'Color Change' back.",
            "'Offer 9' shows until Dec 11. The first report after that asks you to put "
            "'Color Change' back.",
        ]
        assert not [c for c in result.cards if "still say" in c.title]

    def test_one_that_should_be_gone(self) -> None:
        """The same line in several ads is one line for the owner."""
        found = card(report(history=self.history(-1, -1)), "still say")
        assert (found.level, found.title) == ("fix", "Your ads still say 'Offer -1'")
        assert "until Dec 1." in found.why and found.table is None

    def test_a_paused_ad_is_nothing_to_fix_first(self) -> None:
        snapshot = make_snapshot()
        snapshot.ad_urls = [
            AdUrl(ad_id="0", ad_group_id="11", campaign_id="1", final_urls=[], status="PAUSED")
        ]
        result = report(snapshot, history=self.history(-1))
        assert not [c for c in result.cards if "still say" in c.title]

    def test_several(self) -> None:
        found = card(report(history=self.history(-1, -3, 5)), "out of date")
        assert found.title == "2 lines in your ads are out of date" and found.table
        assert found.table.rows == [
            ["Offer -1", "Dec 1", "Color Change"],
            ["Offer -3", "Nov 29", "Color Change"],
        ]


class TestKeywordsWithoutALead:
    """'wrap shop' and 'cybertruck wrap' of the made-up account have too few clicks to judge."""

    def test_one_that_is_overdue(self) -> None:
        found = card(report(), "should have brought")
        assert found.title == "'vinyl wrap' should have brought leads by now"
        assert found.why == (
            "It had 90 clicks for $260 in 28 days. About 3 leads were due for that, and none was "
            "counted."
        )
        assert found.do.startswith("Look first at the page") and "pause the keyword." in found.do
        assert (found.level, found.table) == ("look", None)

    def test_several(self) -> None:
        found = card(report(settings=Settings(rules=Rules(target_cpa=30))), "should have brought")
        assert found.title == "3 keywords should have brought leads by now"
        assert found.why.startswith("Together they cost $460 in 28 days.")
        assert found.table and found.table.rows == [
            ["vinyl wrap", "90", "$260", "about 9"],
            ["new keyword", "5", "$110", "about 4"],
            ["cybertruck wrap", "30", "$90", "about 3"],
        ]

    def test_too_early_is_said_calmly(self) -> None:
        fine = "'cybertruck wrap' and 'wrap shop' have no lead yet, which can still be plain luck"
        assert fine in report().fine

    def test_too_many_to_name(self) -> None:
        early = [kw(str(n), f"wrap {n}", clicks=30, cost=90.0) for n in range(4)]
        result = report(make_snapshot(keywords=early))
        assert "4 keywords have no lead yet, which can still be plain luck" in result.fine

    def test_first_repair_the_counting(self) -> None:
        """A silent phone counter: maybe people called, and nobody knows."""
        result = report(make_snapshot(conversion_actions=[counter(10), counter(0, calls=True)]))
        assert "don't pause a keyword" in card(result, "counted nothing").do
        assert "Don't pause anything before that." in card(result, "should have brought").do
        assert not any("plain luck" in line for line in result.fine)

    def test_a_campaign_without_any_lead(self) -> None:
        nothing = m(900, 130, 480.0)
        found = card(report(one_campaign(current=nothing, previous=nothing)), "No lead from")
        assert found.title == "No lead from 'Wraps - Search' in 28 days"
        assert found.why.startswith("It had 130 clicks for $480. None of its keywords")

    def test_a_saved_report_from_before_this_rule(self) -> None:
        """It opens, and its old advice to pause them is gone."""
        old = Finding(
            id="old",
            check="keywords",
            severity="warning",
            title="Keyword 'wrap shop' (BROAD) had 25 clicks and no conversions",
            facts={"keyword": "wrap shop", "ad_group_id": "11", "criterion_id": "105", "cost": 70},
            allowed_actions=["pause_keyword"],
        )
        snapshot = make_snapshot()
        findings = Findings(run_id=snapshot.run_id, items=[old])
        result = build(snapshot, findings, make_plan([]), Settings())
        assert result.cards == []
        assert "'wrap shop' has no lead yet, which can still be plain luck" in result.fine


def counter(leads: float, *, calls: bool = False) -> ConversionAction:
    return ConversionAction(
        id="72" if calls else "71",
        name="Calls from ads" if calls else "Quote form",
        category="PHONE_CALL_LEAD" if calls else "SUBMIT_LEAD_FORM",
        primary=True,
        conversions=leads,
    )


class TestTop:
    def test_headline(self) -> None:
        result = report()
        assert result.headline == "12 leads in 28 days, at about $147 each."
        assert "In the 28 days before it was 9 leads for $1,500." in result.story
        assert result.period == "Nov 4 to Dec 1"

    @pytest.mark.parametrize(
        ("now", "headline"),
        [
            (m(), "Your ads had no clicks in the last 28 days."),
            (m(100, 7, 30.0), "7 clicks in 28 days, and no lead counted."),
            (m(100, 7, 30.0, 1), "1 lead in 28 days, at about $30 each."),
        ],
    )
    def test_quiet_months(self, now: Any, headline: str) -> None:
        assert report(one_campaign(current=now)).headline == headline

    def test_no_ads_yet(self) -> None:
        result = report(make_snapshot(campaigns=[], keywords=[], search_terms=[]))
        assert result.headline == "You have no ads yet."
        assert "No costly search without a lead" not in result.fine  # nothing ran, so no praise

    @pytest.mark.parametrize(
        ("limit", "note"),
        [(None, "Before: $167"), (200, "Your limit: $200"), (100, "Above your limit of $100")],
    )
    def test_cost_per_lead_note(self, limit: float | None, note: str) -> None:
        numbers = report(settings=Settings(rules=Rules(target_cpa=limit))).numbers
        assert [n.note for n in numbers if n.label == "Cost per lead"] == [note]

    def test_what_is_missing(self) -> None:
        """A whole connection is the guide's. What else wasn't read is listed."""
        failed = ["Search Console skipped: no answer", "Google Ads (networks) skipped: no answer"]
        result = report(make_snapshot(search_queries=None, repo_files=None, warnings=failed))
        assert result.missing == ["This time without Google Ads (networks): no answer"]
        assert [(h.name, h.state, h.now) for h in result.hints] == [
            ("Search Console", "broken", "no answer"),
            ("Business Profile", "missing", ""),
            ("Website code", "missing", ""),
        ]


class TestProposals:
    @pytest.mark.parametrize(
        ("proposal", "title"),
        [
            (
                change("add_negative_keyword", keyword_text="diy", match_type="PHRASE"),
                "Block searches with 'diy'",
            ),
            (
                change("add_negative_keyword", keyword_text="wrap jobs", match_type="EXACT"),
                "Block the search 'wrap jobs'",
            ),
            (change("add_keyword", keyword_text="tesla wrap"), "Add the keyword 'tesla wrap'"),
            (
                change("pause_keyword", ad_group_id="11", criterion_id="101"),
                "Pause the keyword 'vinyl wrap'",
            ),
            (
                change("set_search_partners", campaign_id="1", enabled=False),
                "Switch off other websites for 'Wraps - Search'",
            ),
            (
                change("set_search_partners", campaign_id="9", enabled=True),
                "Switch on other websites for the campaign",
            ),
            (
                change("update_sitelink_url", asset_id="501", url=GOOD_URL),
                f"Send the link 'Free Quote' to {GOOD_URL}",
            ),
            (
                change("set_keyword_final_url", url=GOOD_URL),
                f"Send a keyword's visitors to {GOOD_URL}",
            ),
        ],
    )
    def test_in_words(self, proposal: Change, title: str) -> None:
        found = report(changes=[proposal]).proposals[0]
        assert found.title == title and found.effect and found.undo and found.stopped is None

    def test_other_changes_use_their_own_description(self) -> None:
        found = report(changes=[change("add_callout", text="Free quotes")]).proposals[0]
        assert "Free quotes" in found.title

    def test_what_to_know_first(self) -> None:
        item = change("add_callout", text="Free quotes", caution="a test is running")
        found = report(changes=[item]).proposals[0]
        assert found.careful == "A test is running." and found.yours and not found.done
        item.status = "applied"
        assert report(changes=[item]).proposals[0].done

    def test_what_waits_for_an_answer_comes_first(self) -> None:
        states = ("applied", "blocked", "proposed", "skipped", "failed")
        items = [change("add_callout", text=s, status=s, blocked_reason=s) for s in states]
        titles = [p.title for p in report(changes=items).proposals]
        assert [t.split("'")[1] for t in titles] == [
            "proposed",
            "failed",
            "applied",
            "skipped",
            "blocked",
        ]

    def test_a_stopped_one_says_why(self) -> None:
        stopped = change("add_keyword", keyword_text="x", status="blocked", blocked_reason="no")
        assert report(changes=[stopped]).proposals[0].stopped == "no"


class TestStoppedProposals:
    def test_many_that_one_rule_stopped_share_a_card(self) -> None:
        fields = {"campaign_id": "1", "match_type": "EXACT", "reason": "it cost money"}
        changes = [change("add_negative_keyword", keyword_text=t, **fields) for t in "abcd"]
        for item in changes[:3]:
            item.status, item.blocked_reason = "blocked", "the AI wanted to block all"
        waiting, stopped = report(changes=changes).proposals
        assert (waiting.stopped, waiting.why) == (None, "it cost money")
        assert stopped.title.startswith(in_words(changes[0], make_snapshot()).title)
        assert stopped.title.endswith(", and 2 more like this")
        assert (stopped.stopped, stopped.why) == ("the AI wanted to block all", "")

    def test_each_with_its_own_reason_keeps_its_card(self) -> None:
        changes = [
            change("pause_keyword", ad_group_id="11", criterion_id=c) for c in ("104", "105")
        ]
        for item in changes:
            item.status, item.blocked_reason = "blocked", f"after {item.criterion_id} clicks"
        assert len(report(changes=changes).proposals) == 2


class TestMadeUpShop:
    @pytest.fixture
    def example(self) -> PlainReport:
        snapshot, findings, plan, past = demo.report()
        return build(snapshot, findings, plan, demo.settings(), past, example=True)

    def test_shows_every_part(self, example: PlainReport) -> None:
        assert example.example and example.id == demo.RUN_ID
        assert {c.level for c in example.cards} == {"fix", "look", "idea"}
        assert example.fine and not example.missing and len(example.numbers) == 4

    def test_the_real_rules_stop_the_bad_proposal(self, example: PlainReport) -> None:
        assert [p.stopped for p in example.proposals] == [
            None,
            None,
            None,
            None,
            "it would block 'car wrap near me', one of the campaign's own keywords",
        ]

    def test_every_card_says_why_and_what_to_do(self, example: PlainReport) -> None:
        assert all(c.why and c.do and c.words is not None for c in example.cards)

    def test_plain_words_only(self, example: PlainReport) -> None:
        """Ads terms may stand in the explanations, where they are explained."""
        texts = [example.headline, example.story, *example.fine, *example.until]
        texts += [t for c in example.cards for t in (c.title, c.why, c.do)]
        texts += [t for p in example.proposals for t in (p.title, p.effect, p.undo)]
        texts += [
            t for c in example.changes for t in (c.title, *c.what, c.by, c.result, c.do, *c.notes)
        ]
        assert [t for t in texts if JARGON.search(t)] == []

    def test_an_offer_that_is_over_and_one_that_runs(self, example: PlainReport) -> None:
        assert card(example, "still say").level == "fix"
        first = example.proposals[0]
        assert first.title == "Put 'See Colors On Your Own Car' back into the ad of 'Car wraps'"
        assert first.yours and "was only for the time until" in first.why
        assert len(example.until) == 1 and "This Month: 10% Off Tint" in example.until[0]

    def test_it_shows_what_helped_and_what_did_not(self, example: PlainReport) -> None:
        assert example.changes_since
        assert [(c.where, c.title, c.by, c.verdict) for c in example.changes] == [
            ("Window tint", "Text of 1 ad changed", "by hand in Google Ads", "Too early to tell"),
            (
                "Car wraps",
                "2 keywords added: 'vinyl wrap' and 'truck wraps'",
                "by Google itself",
                "Not worth it",
            ),
            ("Car wraps", "1 word blocked: 'wrapping paper'", "with Ads Agent", ""),
            (
                "Car wraps",
                "Highest click price from $8 to $6",
                "by hand in Google Ads",
                "It helped",
            ),
            (
                "Car wraps",
                "Daily budget from $35 to $40",
                "by hand in Google Ads",
                "No clear difference",
            ),
        ]

    def test_what_google_changed_by_itself(self, example: PlainReport) -> None:
        table = card(example, "came from Google's suggestions").table
        assert table and table.label == "What Google changed"
        assert [row[1:] for row in table.rows] == [
            ["Car wraps", "2 keywords added: 'vinyl wrap' and 'truck wraps'"]
        ]

    def test_the_days_add_up_to_the_totals(self) -> None:
        snapshot = demo.report()[0]
        for campaign in snapshot.campaigns:
            for period, total in (
                (snapshot.current, campaign.current),
                (snapshot.previous, campaign.previous),
            ):
                days = [
                    d.numbers
                    for d in snapshot.days
                    if d.campaign_id == campaign.id and period.start <= d.date <= period.end
                ]
                added = sum(days, Metrics())
                assert len(days) == period.days
                assert (added.impressions, added.clicks, round(added.cost, 2)) == (
                    total.impressions,
                    total.clicks,
                    total.cost,
                )
                assert added.conversions == total.conversions

    def test_only_made_up_addresses(self) -> None:
        everything = json.dumps(
            [part.model_dump(mode="json") for part in demo.report(dt.date(2027, 3, 1))]
        )
        assert set(re.findall(r"https?://([^/\"]+)", everything)) == {"example.com"}

    @pytest.mark.parametrize("today", [dt.date(2027, 1, 1), dt.date(2028, 2, 29)])
    def test_dates_follow_today(self, today: dt.date) -> None:
        snapshot, _, _, past = demo.report(today)
        current: Period = snapshot.current
        assert current.end < today and current.days == 28
        assert past.today == today and len(past.records) == 5


def test_a_shop_without_a_name_in_google_ads() -> None:
    account = make_snapshot().account.model_copy(update={"name": NO_NAME})
    snapshot = make_snapshot(account=account)
    assert report(snapshot).shop == "Your shop"
    period = snapshot.current
    profile = BusinessProfile(location="1", title="My Wraps", period=period, previous=period)
    assert report(make_snapshot(account=account, business_profile=profile)).shop == "My Wraps"


def test_money_and_many() -> None:
    assert [money(v, "USD") for v in (1394, 92.92, 7.75, 118.04)] == [
        "$1,394",
        "$92.92",
        "$7.75",
        "$118",
    ]
    assert money(1394, "EUR") == "1,394 EUR"
    assert [many(1, "lead"), many(2.5, "lead"), many(3, "search", "searches")] == [
        "1 lead",
        "2.5 leads",
        "3 searches",
    ]
