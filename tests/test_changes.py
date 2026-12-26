"""Change types, the policy check and the executor: the parts that touch an account."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from ads_agent.changes.actions import ACTIONS, MODEL_ACTIONS, PolicyContext
from ads_agent.changes.actions.money import to_micros
from ads_agent.changes.executor import Executor, Outcome
from ads_agent.changes.models import Change
from ads_agent.changes.policy import review, review_all
from ads_agent.config import Rules
from ads_agent.memory.edits import BIG
from ads_agent.memory.history import Record
from ads_agent.site.page_check import PageCheck
from ads_agent.storage.audit import AuditLog
from tests.factories import (
    CUSTOMER_ID,
    GOOD_URL,
    change,
    earlier_change,
    finding,
    make_ctx,
    make_plan,
    make_snapshot,
    page_check,
    running_test,
)
from tests.fakes import FakeAds


def why(
    action: str, rules: Rules | None = None, checks: list[PageCheck] | None = None, **fields: Any
) -> str | None:
    return review(change(action, **fields), make_ctx(rules=rules, page_checks=checks), CUSTOMER_ID)


class TestRegistry:
    def test_model_cannot_set_money(self) -> None:
        assert MODEL_ACTIONS == [
            "add_keyword",
            "add_negative_keyword",
            "pause_keyword",
            "set_keyword_final_url",
            "set_search_partners",
            "update_sitelink_url",
        ]
        assert not any("remove" in name for name in ACTIONS)


class TestAddNegativeKeyword:
    def fields(self, text: str, match: str = "PHRASE", campaign: str = "1") -> dict[str, str]:
        return {"campaign_id": campaign, "keyword_text": text, "match_type": match}

    def test_allowed(self) -> None:
        assert why("add_negative_keyword", **self.fields("diy")) is None

    @pytest.mark.parametrize(
        ("text", "match", "campaign", "expected"),
        [
            ("diy", "BROAD", "1", "EXACT or PHRASE"),
            ("free", "EXACT", "1", "already exists"),
            ("vinyl wrap", "EXACT", "1", "own keywords"),
            ("car wrap", "PHRASE", "1", "it would block 'car wrap denver'"),
            ("Denver", "PHRASE", "1", "it would block 'car wrap denver'"),
            ("ppf cost denver", "EXACT", "2", "a search that converted"),
            ("cost", "PHRASE", "2", "a search that converted"),
            ("diy", "PHRASE", "9", "not in the snapshot"),
            ("a " * 11, "PHRASE", "1", "1–10 words"),
        ],
    )
    def test_blocked(self, text: str, match: str, campaign: str, expected: str) -> None:
        reason = why("add_negative_keyword", **self.fields(text, match, campaign))
        assert reason is not None and expected in reason

    @pytest.mark.parametrize("text", ["example wraps", "Example Wraps jobs", "example"])
    def test_a_protected_word_is_never_blocked(self, text: str) -> None:
        rules = Rules(protected_keywords=["Example Wraps"])
        item = change("add_negative_keyword", **self.fields(text))
        assert review(item, make_ctx(rules=rules), CUSTOMER_ID) == (
            "it would block 'Example Wraps', which is on the owner's protected list"
        )

    def test_a_near_match_that_blocks_nothing_is_fine(self) -> None:
        """Google matches word by word, so these leave 'car wrap denver' alone."""
        for text, match in (("car wrap", "EXACT"), ("wrap car", "PHRASE"), ("dalla", "PHRASE")):
            assert why("add_negative_keyword", **self.fields(text, match)) is None

    def test_operation(self) -> None:
        op = ACTIONS["add_negative_keyword"].operation(
            change("add_negative_keyword", **self.fields("diy")), CUSTOMER_ID
        )
        assert op == {
            "campaignCriterionOperation": {
                "create": {
                    "campaign": f"customers/{CUSTOMER_ID}/campaigns/1",
                    "negative": True,
                    "keyword": {"text": "diy", "matchType": "PHRASE"},
                }
            }
        }

    def test_is_done_reads_the_account(self) -> None:
        row = {"campaignCriterion": {"keyword": {"text": "DIY", "matchType": "PHRASE"}}}
        item = change("add_negative_keyword", **self.fields("diy"))
        assert ACTIONS["add_negative_keyword"].is_done(item, FakeAds([row]))
        assert not ACTIONS["add_negative_keyword"].is_done(item, FakeAds([]))


class TestPauseKeyword:
    def test_allowed_and_operation(self) -> None:
        assert why("pause_keyword", ad_group_id="11", criterion_id="101") is None
        op = ACTIONS["pause_keyword"].operation(
            change("pause_keyword", ad_group_id="11", criterion_id="101"), CUSTOMER_ID
        )
        assert op == {
            "adGroupCriterionOperation": {
                "update": {
                    "resourceName": f"customers/{CUSTOMER_ID}/adGroupCriteria/11~101",
                    "status": "PAUSED",
                },
                "updateMask": "status",
            }
        }

    @pytest.mark.parametrize(
        ("criterion", "rules", "expected"),
        [
            ("102", Rules(), "it brought a lead"),
            ("103", Rules(), "too early to judge it"),
            ("104", Rules(protected_keywords=["Cybertruck"]), "protected list"),
            ("105", Rules(target_cpa=20), "changed in the last 7 days"),
            ("106", Rules(), "already PAUSED"),
            ("999", Rules(), "not in the snapshot"),
        ],
    )
    def test_blocked(self, criterion: str, rules: Rules, expected: str) -> None:
        reason = self.model_why(rules, criterion)
        assert reason is not None and expected in reason

    def test_spend_rule_with_target_cpa(self) -> None:
        assert self.model_why(Rules(target_cpa=36), "103") is None
        assert "too early" in str(self.model_why(Rules(target_cpa=37), "103"))

    def test_owner_skips_the_performance_rules(self) -> None:
        # e.g. moving a converting keyword into a new ad group
        assert why("pause_keyword", ad_group_id="11", criterion_id="102") is None
        assert why("pause_keyword", ad_group_id="11", criterion_id="103") is None
        reason = why(
            "pause_keyword",
            Rules(protected_keywords=["Cybertruck"]),
            ad_group_id="11",
            criterion_id="104",
        )
        assert reason == "keyword is on the owner's protected list"

    @staticmethod
    def model_why(rules: Rules, criterion: str) -> str | None:
        item = change(
            "pause_keyword",
            source="model",
            finding_id="f-1",
            ad_group_id="11",
            criterion_id=criterion,
        )
        ctx = make_ctx(rules=rules, findings=[finding("f-1", ["pause_keyword"])])
        return review(item, ctx, CUSTOMER_ID)


class TestSetCampaignBudget:
    def test_owner_within_limit(self) -> None:
        item = change("set_campaign_budget", campaign_id="1", daily_budget=55.0)
        assert review(item, make_ctx(), CUSTOMER_ID) is None
        assert item.budget_id == "91"
        assert ACTIONS["set_campaign_budget"].operation(item, CUSTOMER_ID) == {
            "campaignBudgetOperation": {
                "update": {
                    "resourceName": f"customers/{CUSTOMER_ID}/campaignBudgets/91",
                    "amountMicros": "55000000",
                },
                "updateMask": "amountMicros",
            }
        }

    @pytest.mark.parametrize(
        ("budget", "again"),
        [
            (10, None),  # less money is always all right
            (60, None),  # 20% more
            (61, "that is 22% more than now"),
            (500, "that is 900% more than now"),
        ],
    )
    def test_a_big_raise_is_asked_twice(self, budget: float, again: str | None) -> None:
        item = change("set_campaign_budget", campaign_id="1", daily_budget=budget)
        assert review(item, make_ctx(), CUSTOMER_ID) is None and item.ask_again == again

    @pytest.mark.parametrize(
        ("budget", "again"),
        [
            (54, None),  # $74 a day is $2,250 a month
            (
                58,
                "all your ads could then cost $2,371 a month, more than the $2,250 you want",
            ),
            (40, None),
        ],
    )
    def test_the_month_counts_too(self, budget: float, again: str | None) -> None:
        ctx = make_ctx()
        ctx.monthly_budget = 2250
        item = change("set_campaign_budget", campaign_id="1", daily_budget=budget)
        assert review(item, ctx, CUSTOMER_ID) is None and item.ask_again == again

    def test_a_smaller_budget_passes_when_the_month_is_still_too_expensive(self) -> None:
        ctx = make_ctx()
        ctx.monthly_budget = 1000
        item = change("set_campaign_budget", campaign_id="1", daily_budget=45)
        assert review(item, ctx, CUSTOMER_ID) is None and item.ask_again is None

    def test_nothing_is_no_budget(self) -> None:
        assert why("set_campaign_budget", campaign_id="1", daily_budget=0) == (
            "budget must be above zero"
        )
        assert why("set_campaign_budget", campaign_id="9", daily_budget=5) == (
            "campaign or its budget is not in the snapshot"
        )

    def test_a_shared_budget_is_named(self) -> None:
        ctx = make_ctx()
        ctx.snapshot.campaigns[1].budget_id = "91"
        item = change("set_campaign_budget", campaign_id="1", daily_budget=55)
        assert ACTIONS["set_campaign_budget"].describe(item, ctx.snapshot) == (
            "Set daily budget of 'Wraps - Search' (shared with 'PPF') from 50.00 to 55.00"
        )

    def test_model_can_never_set_budgets(self) -> None:
        reason = why("set_campaign_budget", source="model", campaign_id="1", daily_budget=51.0)
        assert reason == "'set_campaign_budget' can only come from the owner"

    def test_micros_are_whole_cents(self) -> None:
        assert to_micros(12.344) == 12_340_000
        assert to_micros(0.5) == 500_000


class TestUpdateSitelinkUrl:
    def test_needs_a_fresh_passing_check(self) -> None:
        fields = {"asset_id": "501", "url": GOOD_URL}
        assert "not checked" in (why("update_sitelink_url", **fields) or "")
        stale = [page_check(GOOD_URL, age=dt.timedelta(hours=2))]
        assert "last hour" in (why("update_sitelink_url", checks=stale, **fields) or "")
        failing = [page_check(GOOD_URL, ok=False)]
        assert "returned 404" in (why("update_sitelink_url", checks=failing, **fields) or "")
        item = change("update_sitelink_url", **fields)
        fresh = page_check(GOOD_URL)
        assert review(item, make_ctx(page_checks=[fresh]), CUSTOMER_ID) is None
        assert item.page_check_id == fresh.id

    def test_other_rules(self) -> None:
        assert "https://" in (
            why("update_sitelink_url", asset_id="501", url="http://x.test/") or ""
        )
        same = "https://example.com/#contact"
        assert "already uses" in (why("update_sitelink_url", asset_id="501", url=same) or "")

    def test_operation(self) -> None:
        op = ACTIONS["update_sitelink_url"].operation(
            change("update_sitelink_url", asset_id="501", url=GOOD_URL), CUSTOMER_ID
        )
        assert op["assetOperation"]["update"] == {
            "resourceName": f"customers/{CUSTOMER_ID}/assets/501",
            "finalUrls": [GOOD_URL],
        }
        assert op["assetOperation"]["updateMask"] == "finalUrls"


class TestPolicy:
    def test_missing_fields(self) -> None:
        assert why("pause_keyword", ad_group_id="11") == "missing criterion_id"

    def test_model_changes_must_answer_a_finding(self) -> None:
        item = change("pause_keyword", source="model", ad_group_id="11", criterion_id="101")
        assert (
            review(item, make_ctx(), CUSTOMER_ID) == "it does not answer any finding from this run"
        )
        item.finding_id = "f-1"
        ctx = make_ctx(findings=[finding("f-1", ["add_negative_keyword"])])
        assert review(item, ctx, CUSTOMER_ID) == "finding f-1 does not allow 'pause_keyword'"
        item.criterion_id = "102"  # here the numbers say more than that
        assert review(item, ctx, CUSTOMER_ID) == "it brought a lead in the weeks that count"
        item.criterion_id = "101"
        ctx = make_ctx(findings=[finding("f-1", ["pause_keyword"])])
        assert review(item, ctx, CUSTOMER_ID) is None

    def test_protected_campaign(self) -> None:
        rules = Rules(protected_campaign_ids=["1"])
        reason = why(
            "add_negative_keyword", rules, campaign_id="1", keyword_text="diy", match_type="EXACT"
        )
        assert reason == "campaign is on the owner's protected list"

    def test_review_all_drops_duplicates_and_keeps_final_statuses(self) -> None:
        first = change("pause_keyword", id="chg-001", ad_group_id="11", criterion_id="101")
        duplicate = change("pause_keyword", id="chg-002", ad_group_id="11", criterion_id="101")
        done = change("pause_keyword", id="chg-003", ad_group_id="11", criterion_id="102")
        done.status = "applied"
        bad = change("pause_keyword", id="chg-004", ad_group_id="11", criterion_id="106")
        kept = review_all([first, duplicate, done, bad], make_ctx(), CUSTOMER_ID)
        assert [(c.id, c.status) for c in kept] == [
            ("chg-001", "proposed"),
            ("chg-003", "applied"),
            ("chg-004", "blocked"),
        ]


class TestCleanSweep:
    """An AI that wants to block every search hasn't chosen, and customers are among them."""

    CUSTOMERS = ("matte black wrap", "tesla wrap cost", "wrap shop open now", "red vinyl truck")
    ALL = (*CUSTOMERS, "wrapping paper", "diy wrap kit")

    @staticmethod
    def blocks(*searches: str, **fields: Any) -> list[Change]:
        asked = {"source": "model", "finding_id": "f-0", "campaign_id": "1", "match_type": "EXACT"}
        return [
            change("add_negative_keyword", id=f"chg-{n}", keyword_text=text, **{**asked, **fields})
            for n, text in enumerate(searches)
        ]

    @staticmethod
    def ctx(*searches: str, campaign_id: str = "1") -> PolicyContext:
        found = [finding(f"f-{n}", ["add_negative_keyword"]) for n, _ in enumerate(searches)]
        for item, search in zip(found, searches, strict=True):
            item.check = "search_terms"
            item.facts = {"search_term": search, "campaign_id": campaign_id}
        return make_ctx(make_snapshot(keywords=[], search_terms=[]), findings=found)

    @staticmethod
    def statuses(changes: list[Change], ctx: PolicyContext) -> dict[str | None, str]:
        kept = review_all(changes, ctx, CUSTOMER_ID)
        return {c.keyword_text: c.status for c in kept}

    def test_none_of_it_is_taken(self) -> None:
        changes, ctx = self.blocks(*self.ALL), self.ctx(*self.ALL)
        statuses = self.statuses(changes, ctx)
        assert statuses.pop("diy wrap kit") == "proposed"  # our own word list knows it, too
        assert set(statuses.values()) == {"blocked"}
        assert changes[0].blocked_reason == (
            "the AI wanted to block all 6 searches without a lead, so it didn't choose. "
            "Some of these people may still become customers"
        )
        assert self.statuses(changes, ctx) == {**statuses, "diy wrap kit": "proposed"}  # again

    def test_who_leaves_some_has_chosen(self) -> None:
        chosen = self.blocks("wrapping paper", "red vinyl truck", "diy wrap kit")
        assert set(self.statuses(chosen, self.ctx(*self.ALL)).values()) == {"proposed"}

    def test_one_word_can_stop_them_all(self) -> None:
        many = tuple(f"wrap {n}" for n in range(9))
        word, ctx = self.blocks("wrap", match_type="PHRASE"), self.ctx(*many, "vinyl")
        assert self.statuses(word, ctx) == {"wrap": "blocked"}
        assert "wanted to block 9 of the 10 searches" in str(word[0].blocked_reason)
        assert self.statuses(word, self.ctx(*many, "vinyl", "tint")) == {"wrap": "proposed"}

    def test_a_short_list_can_be_all_junk(self) -> None:
        four = self.CUSTOMERS
        assert set(self.statuses(self.blocks(*four), self.ctx(*four)).values()) == {"proposed"}

    def test_another_campaign_is_another_matter(self) -> None:
        ctx = self.ctx(*self.ALL, campaign_id="2")
        assert set(self.statuses(self.blocks(*self.ALL), ctx).values()) == {"proposed"}

    def test_the_owner_may_block_them_all(self) -> None:
        own = self.blocks(*self.ALL, source="owner")
        assert set(self.statuses(own, self.ctx(*self.ALL)).values()) == {"proposed"}

    def test_naming_one_of_them_does_not_send_it(self, tmp_path: Path) -> None:
        """'apply --change chg-0' looks at this change alone, where nothing seems wrong."""
        changes, ctx, ads = self.blocks(*self.ALL), self.ctx(*self.ALL), FakeAds([])
        review_all(changes, ctx, CUSTOMER_ID)
        assert review(changes[0], ctx, CUSTOMER_ID) is None
        outcome, _, events, _ = execute(ads, tmp_path / "a.jsonl", item=changes[0], ctx=ctx)
        assert outcome.status == "blocked" and "didn't choose" in outcome.message
        assert ads.mutations == [] and events == ["blocked"]


class TestOneChangeAtATime:
    """While an earlier change is being compared, a second one would spoil the comparison."""

    WAIT = (
        "the change of Nov 28 in this campaign is still being compared. Another one before "
        "Dec 13 mixes the two, and nobody can tell which one worked"
    )
    TEST = (
        "a test is running in this campaign until Dec 20. A change in only one half spoils "
        "it, so make it in both halves or wait"
    )

    def ctx(self, *earlier: Record, rules: Rules | None = None) -> PolicyContext:
        actions = ["pause_keyword", "add_negative_keyword", "set_search_partners"]
        found = [finding("f-1", actions)]
        return make_ctx(earlier=list(earlier), findings=found, rules=rules or Rules())

    def test_every_change_type_says_what_kind_it_is(self) -> None:
        assert {name for name, action in ACTIONS.items() if action.kind in BIG} == {
            "add_keyword",
            "create_ad_group",
            "pause_keyword",
            "set_campaign_budget",
            "set_click_limit",
            "set_keyword_final_url",
            "set_search_partners",
        }

    def test_the_model_has_to_wait(self) -> None:
        item = change("pause_keyword", source="model", finding_id="f-1", **PAUSE)
        assert review(item, self.ctx(earlier_change()), CUSTOMER_ID) == self.WAIT
        assert review(item, self.ctx(earlier_change("2")), CUSTOMER_ID) is None

    def test_the_owner_is_told_and_decides(self) -> None:
        item = change("pause_keyword", **PAUSE)
        assert review(item, self.ctx(earlier_change()), CUSTOMER_ID) is None
        assert item.caution == self.WAIT
        assert review(item, self.ctx(), CUSTOMER_ID) is None
        assert item.caution is None  # the wait is over

    def test_new_ads_are_found_by_their_ad_group(self) -> None:
        item = change("pause_ad", ad_group_id="11", ad_id="601")
        review(item, self.ctx(running_test()), CUSTOMER_ID)
        assert item.caution == self.TEST

    def test_blocking_a_word_disturbs_nothing(self) -> None:
        item = change("add_negative_keyword", source="model", finding_id="f-1", **DIY)
        assert review(item, self.ctx(earlier_change()), CUSTOMER_ID) is None
        assert item.caution is None

    def test_both_reasons_are_given(self) -> None:
        item = change("pause_keyword", **PAUSE)
        review(item, self.ctx(earlier_change(), running_test()), CUSTOMER_ID)
        assert item.caution == f"{self.TEST}. Also, {self.WAIT}"

    def test_the_halves_share_one_budget(self) -> None:
        budget, ctx = (
            change("set_campaign_budget", campaign_id="1", daily_budget=55),
            self.ctx(running_test()),
        )
        assert review(budget, ctx, CUSTOMER_ID) is None
        assert budget.caution == self.TEST  # two budgets: only one half gets more
        ctx.snapshot.campaigns[1].budget_id = "91"
        assert review(budget, ctx, CUSTOMER_ID) is None and budget.caution is None

    def test_only_the_model_leaves_a_recent_change_alone(self) -> None:
        """The owner may correct a typo of yesterday."""
        wrap_shop = {"ad_group_id": "11", "criterion_id": "105"}  # changed two days ago
        own = change("pause_keyword", **wrap_shop)
        assert review(own, self.ctx(), CUSTOMER_ID) is None
        proposed = change("pause_keyword", source="model", finding_id="f-1", **wrap_shop)
        assert review(proposed, self.ctx(rules=Rules(target_cpa=20)), CUSTOMER_ID) == (
            "it was changed in the last 7 days; let that settle first"
        )

    def test_a_protected_campaign_is_found_by_its_ad_group(self) -> None:
        rules = Rules(protected_campaign_ids=["1"])
        assert why("pause_keyword", rules=rules, **PAUSE) == (
            "campaign is on the owner's protected list"
        )


class TestBlockedWordInATest:
    """Both halves of a test get the word in one step, so they stay alike."""

    def test_both_halves(self) -> None:
        ctx, item = make_ctx(earlier=[running_test()]), change("add_negative_keyword", **DIY)
        assert review(item, ctx, CUSTOMER_ID) is None and item.caution is None
        action = ACTIONS["add_negative_keyword"]
        created = [
            op["campaignCriterionOperation"]["create"]
            for op in action.operations(item, CUSTOMER_ID)
        ]
        assert [c["campaign"].rsplit("/", 1)[-1] for c in created] == ["1", "2"]
        assert {c["keyword"]["text"] for c in created} == {"diy"}
        assert action.describe(item, ctx.snapshot).endswith(
            "to 'Wraps - Search' and to the other half of its test"
        )

    def test_done_means_done_in_both(self) -> None:
        item = change("add_negative_keyword", **DIY)
        review(item, make_ctx(earlier=[running_test()]), CUSTOMER_ID)
        there = [{"campaignCriterion": {"keyword": {"text": "diy", "matchType": "PHRASE"}}}]

        class OnlyTheFirst(FakeAds):
            def search(self, query: str) -> list[dict[str, Any]]:
                return there if "campaign.id = 1" in query else []

        assert ACTIONS["add_negative_keyword"].is_done(item, FakeAds(there))
        assert not ACTIONS["add_negative_keyword"].is_done(item, OnlyTheFirst())

    def test_not_twice_when_the_other_half_has_it(self) -> None:
        ctx = make_ctx(earlier=[running_test("2", "1")])
        item = change("add_negative_keyword", campaign_id="2", keyword_text="free")
        item.match_type = "PHRASE"
        assert review(item, ctx, CUSTOMER_ID) is None and item.twin_campaign_id is None

    def test_it_must_not_stop_a_search_that_works_in_the_other_half(self) -> None:
        item = change(
            "add_negative_keyword", campaign_id="1", keyword_text="ppf", match_type="PHRASE"
        )
        assert review(item, make_ctx(), CUSTOMER_ID) is None
        reason = review(item, make_ctx(earlier=[running_test()]), CUSTOMER_ID)
        assert reason == "it would block 'ppf cost denver', a search that converted"


# ------------------------------------------------------------------ executor

DIY = {"campaign_id": "1", "keyword_text": "diy", "match_type": "PHRASE"}
PAUSE = {"ad_group_id": "11", "criterion_id": "101"}
ENABLED = [{"adGroupCriterion": {"status": "ENABLED"}}]
PAUSED = [{"adGroupCriterion": {"status": "PAUSED"}}]


def execute(
    ads: FakeAds,
    audit_path: Path,
    *,
    dry_run: bool = False,
    approve: bool = True,
    item: Change | None = None,
    ctx: PolicyContext | None = None,
) -> tuple[Outcome, Change, list[str], list[str]]:
    item = item or change("pause_keyword", **PAUSE)
    plan = make_plan([item])
    audit = AuditLog(audit_path)
    checker_calls: list[str] = []

    def checker(url: str) -> PageCheck:
        checker_calls.append(url)
        return page_check(url)

    executor = Executor(ads, audit, checker)
    [outcome] = executor.run(
        plan, ctx or make_ctx(), [item], dry_run=dry_run, confirm=lambda c, t: approve
    )
    return outcome, item, [e["event"] for e in audit.read()], checker_calls


class TestExecutor:
    def test_dry_run_only_validates(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED)
        outcome, item, events, _ = execute(ads, tmp_path / "a.jsonl", dry_run=True)
        assert outcome.status == item.status == "validated"
        assert [v for _, v in ads.mutations] == [True]
        assert events == ["dry_run_ok"]

    def test_apply_then_read_back(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED, PAUSED)
        outcome, item, events, _ = execute(ads, tmp_path / "a.jsonl")
        assert outcome.status == item.status == "applied"
        assert [v for _, v in ads.mutations] == [True, False]
        assert events == ["dry_run_ok", "applied", "verified"]
        assert item.result is not None and item.result["verified"] is True

    def test_not_approved_changes_nothing(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED)
        outcome, _, _, _ = execute(ads, tmp_path / "a.jsonl", approve=False)
        assert outcome.message == "not approved; left unchanged"
        assert not ads.applied

    def test_already_in_effect_is_skipped(self, tmp_path: Path) -> None:
        ads = FakeAds(PAUSED)
        outcome, item, _, _ = execute(ads, tmp_path / "a.jsonl")
        assert outcome.status == item.status == "skipped"
        assert ads.mutations == []

    def test_read_back_mismatch_fails(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED, ENABLED)
        outcome, item, events, _ = execute(ads, tmp_path / "a.jsonl")
        assert outcome.status == item.status == "failed"
        assert events[-1] == "verify_failed"

    def test_api_error_fails_that_change_only(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED, fail_on="validate")
        outcome, item, events, _ = execute(ads, tmp_path / "a.jsonl")
        assert outcome.status == item.status == "failed"
        assert "INVALID_ARGUMENT" in outcome.message
        assert events == ["failed"]

    def test_blocked_change_is_never_sent(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED)
        item = change("pause_keyword", source="model", **PAUSE)
        outcome, _, events, _ = execute(ads, tmp_path / "a.jsonl", item=item)
        assert outcome.status == "blocked"
        assert ads.mutations == [] and ads.searches == []
        assert events == ["blocked"]

    def test_applied_change_is_not_sent_again(self, tmp_path: Path) -> None:
        ads = FakeAds(ENABLED)
        item = change("pause_keyword", **PAUSE)
        item.status = "applied"
        outcome, _, _, _ = execute(ads, tmp_path / "a.jsonl", item=item)
        assert outcome.status == "applied" and ads.searches == []

    def test_sitelink_pages_are_rechecked_when_stale(self, tmp_path: Path) -> None:
        item = change("update_sitelink_url", asset_id="501", url=GOOD_URL)
        stale = make_ctx(page_checks=[page_check(GOOD_URL, age=dt.timedelta(hours=3))])
        rows = [{"asset": {"finalUrls": ["https://example.com/#contact"]}}]
        _, _, _, calls = execute(
            FakeAds(rows), tmp_path / "a.jsonl", dry_run=True, item=item, ctx=stale
        )
        assert calls == [GOOD_URL]
        fresh = make_ctx(page_checks=[page_check(GOOD_URL)])
        item = change("update_sitelink_url", asset_id="501", url=GOOD_URL)
        _, _, _, calls = execute(
            FakeAds(rows), tmp_path / "b.jsonl", dry_run=True, item=item, ctx=fresh
        )
        assert calls == []
