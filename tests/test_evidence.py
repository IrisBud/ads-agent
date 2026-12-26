"""When does "no lead" speak against a keyword? And when does nobody know?"""

from __future__ import annotations

from typing import Any

import pytest

from ads_agent.analysis.checks import CHECKS
from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.evidence import ENOUGH, NoLead, not_counted, without_a_lead
from ads_agent.analysis.findings import Finding
from ads_agent.changes.policy import review
from ads_agent.config import Rules
from ads_agent.snapshot.models import ConversionAction, Metrics, Snapshot
from tests.factories import CUSTOMER_ID, change, finding, kw, m, make_ctx, make_snapshot

NOW = m(1000, 100, 400.0, 4)  # 25 clicks for one lead
BEFORE = m(800, 80, 300.0, 2)  # 40 clicks for one lead


def shop(
    clicks: int = 75,
    cost: float = 300.0,
    *,
    leads: float = 0,
    before: Metrics | None = None,
    now: Metrics = NOW,
    earlier: Metrics = BEFORE,
    **others: Any,
) -> Snapshot:
    """One campaign with one keyword; ``before``: what the keyword had in the period before."""
    first = make_snapshot().campaigns[0]
    campaign = first.model_copy(update={"current": now, "previous": earlier})
    keyword = kw("101", "vinyl wrap", clicks=clicks, cost=cost, conversions=leads)
    keyword.previous = before
    return make_snapshot(campaigns=[campaign], keywords=[keyword], **others)


def judged(snapshot: Snapshot, rules: Rules | None = None) -> NoLead:
    case = without_a_lead(snapshot.keywords[0], snapshot, rules or Rules())
    assert case
    return case


def counter(name: str, category: str, leads: float, *, primary: bool = True) -> ConversionAction:
    return ConversionAction(
        id=name, name=name, category=category, type="WEBPAGE", primary=primary, conversions=leads
    )


FORM = counter("Quote form", "SUBMIT_LEAD_FORM", 4)
SILENT_FORM = counter("Quote form", "SUBMIT_LEAD_FORM", 0)
CALLS = counter("Calls from ads", "PHONE_CALL_LEAD", 2)
SILENT_CALLS = counter("Calls from ads", "PHONE_CALL_LEAD", 0)
WATCHING = counter("Calls from the website", "PHONE_CALL_LEAD", 0, primary=False)


class TestHowManyWereDue:
    def test_as_many_as_these_clicks_bring_in_its_campaign(self) -> None:
        case = judged(shop(75))
        assert (case.due, case.enough, case.days) == (3.0, True, 28)
        assert not judged(shop(74)).enough

    def test_none_when_three_were_due_is_rarely_luck(self) -> None:
        """Each lead of the campaign had the same chance to come from this keyword."""
        for leads in range(3, 400):
            chance = ENOUGH / leads
            assert (1 - chance) ** leads < 0.05  # that not one of them did

    def test_the_weeks_before_count_too_at_their_own_rate(self) -> None:
        case = judged(shop(50, 200.0, before=m(400, 40, 150.0)))
        assert case.due == 50 * 4 / 100 + 40 * 2 / 80
        assert (case.enough, case.days) == (True, 56)
        assert (case.numbers.clicks, case.numbers.cost) == (90, 350.0)

    def test_weeks_in_which_nothing_came_ask_for_nothing(self) -> None:
        """The campaign had no lead then: a broken form, or a page that was down."""
        case = judged(shop(50, before=m(400, 80, 150.0), earlier=m(800, 80, 300.0)))
        assert (case.due, case.enough) == (2.0, False)

    def test_a_dry_spell_does_not_clear_a_keyword(self) -> None:
        case = judged(shop(5, now=m(100, 20, 80.0), before=m(900, 120, 500.0), earlier=NOW))
        assert case.enough and not case.whole_campaign

    def test_a_lead_in_either_period_clears_it(self) -> None:
        for snapshot in (shop(leads=1), shop(before=m(100, 10, 40.0, 1))):
            assert without_a_lead(snapshot.keywords[0], snapshot, Rules()) is None

    def test_a_campaign_without_any_lead_says_nothing_about_its_keywords(self) -> None:
        nothing = m(9000, 900, 4000.0)
        case = judged(shop(700, 3000.0, now=nothing, before=nothing, earlier=nothing))
        assert (case.due, case.enough, case.whole_campaign) == (0, False, True)

    def test_a_few_clicks_are_never_enough(self) -> None:
        """Leads come in clumps: 8 from 20 clicks is a good week, not the usual."""
        good_week = m(100, 20, 80.0, 8)
        assert not judged(shop(19, now=good_week)).enough
        assert judged(shop(19, now=good_week), Rules(min_clicks_to_judge_keyword=10)).enough

    def test_what_a_lead_may_cost_counts_as_well(self) -> None:
        rules = Rules(target_cpa=100)
        assert judged(shop(5, 300.0), rules).enough
        too_early = judged(shop(5, 299.0), rules)
        assert (too_early.due, too_early.enough) == (2.99, False)
        assert not judged(shop(5, 300.0)).enough


class TestWhoIsSilent:
    @pytest.mark.parametrize(
        ("counters", "says"),
        [
            (None, ""),
            ([FORM, CALLS], ""),
            ([SILENT_FORM, CALLS], "'Quote form' counted nothing in these weeks"),
            ([FORM, SILENT_CALLS], "'Calls from ads' counted nothing in these weeks"),
            (
                [SILENT_FORM, SILENT_CALLS],
                "'Quote form' and 'Calls from ads' counted nothing in these weeks",
            ),
            ([FORM], ""),
            ([], "Google Ads doesn't count any leads yet"),
            ([WATCHING], "Google Ads doesn't count any leads yet"),
        ],
    )
    def test_forms_and_calls_each_on_their_own(
        self, counters: list[ConversionAction] | None, says: str
    ) -> None:
        assert not_counted(shop(conversion_actions=counters)) == says

    def test_one_of_two_forms_is_enough(self) -> None:
        """An old form that nobody uses any more isn't a broken one."""
        old = counter("Old form", "SUBMIT_LEAD_FORM", 0)
        assert not_counted(shop(conversion_actions=[FORM, old])) == ""

    def test_what_google_counts_by_itself_is_no_lead(self) -> None:
        """'Directions' of the Business Profile is a main goal and often 0 for months."""
        directions = counter("Local actions - Directions", "GET_DIRECTIONS", 0)
        assert not_counted(shop(conversion_actions=[FORM, directions])) == ""

    def test_a_goal_that_only_watches_may_be_silent(self) -> None:
        assert not_counted(shop(conversion_actions=[FORM, WATCHING])) == ""

    def test_the_report_names_it(self) -> None:
        snapshot = shop(conversion_actions=[SILENT_FORM, CALLS])
        (found,) = CHECKS["conversions"](CheckInputs(snapshot=snapshot, rules=Rules()))
        assert found.severity == "warning"
        assert found.title == (
            "Nothing recorded this period by 'Quote form'. Until it is clear why, no keyword can "
            "be judged by its conversions"
        )


class TestWhatIsSaidAndAllowed:
    """The check tells the AI and the page, the safety rule decides. Both must say the same."""

    CASES = (
        ({"clicks": 84, "cost": 372.0}, "3.3 were due by now", None),
        (
            {"clicks": 40},
            "Too early to judge: 1.6 were due by now, and it takes 3",
            "it is too early to judge it: after 40 clicks, no lead can be plain luck",
        ),
        (
            {"clicks": 84, "conversion_actions": [SILENT_FORM, CALLS]},
            "Can't be judged: 'Quote form' counted nothing in these weeks",
            "'Quote form' counted nothing in these weeks, so nobody knows whether this keyword "
            "brought a lead",
        ),
        (
            {"clicks": 84, "now": m(1000, 100, 400.0)},
            "Can't be judged: its whole campaign brought none, so look there first",
            "after 84 clicks, its whole campaign has no lead, so it isn't this keyword",
        ),
    )

    @pytest.mark.parametrize(("numbers", "said", "stopped"), CASES)
    def test_both_say_the_same(
        self, numbers: dict[str, Any], said: str, stopped: str | None
    ) -> None:
        snapshot = shop(**numbers)
        (found,) = self.check(snapshot)
        had = f"{numbers['clicks']} clicks and no conversion in 28 days"
        assert found.title == f"Keyword 'vinyl wrap' (BROAD): {had}. {said}"
        assert found.allowed_actions == ([] if stopped else ["pause_keyword"])
        assert found.severity == ("info" if stopped else "warning")
        assert self.proposed(snapshot, found) == stopped

    def test_a_number_is_never_rounded_up_to_enough(self) -> None:
        (found,) = self.check(shop(74))
        assert "2.9 were due by now, and it takes 3" in found.title
        assert found.facts["conversions_due"] == 2.9

    def test_a_new_keyword_is_not_worth_a_word(self) -> None:
        assert self.check(shop(19)) == []

    def test_the_rule_holds_even_if_a_finding_allows_it(self) -> None:
        """A plan file can be edited by hand."""
        snapshot, allows = shop(40), finding("f-1", ["pause_keyword"])
        assert "too early" in str(self.proposed(snapshot, allows))

    def test_the_owner_decides_alone(self) -> None:
        own = change("pause_keyword", ad_group_id="11", criterion_id="101")
        assert review(own, make_ctx(shop(1)), CUSTOMER_ID) is None

    @staticmethod
    def check(snapshot: Snapshot) -> list[Finding]:
        return CHECKS["keywords"](CheckInputs(snapshot=snapshot, rules=Rules()))

    @staticmethod
    def proposed(snapshot: Snapshot, answers: Finding) -> str | None:
        item = change(
            "pause_keyword",
            source="model",
            finding_id=answers.id,
            ad_group_id="11",
            criterion_id="101",
        )
        return review(item, make_ctx(snapshot, findings=[answers]), CUSTOMER_ID)
