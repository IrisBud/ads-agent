"""What only the owner changes: the price of a click, and what the ads say (also until a day)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from ads_agent.changes.actions import ACTIONS, PolicyContext
from ads_agent.changes.actions.ad_text import width
from ads_agent.changes.executor import CHANGED_MEANWHILE, Confirm, Executor, Outcome
from ads_agent.changes.models import Change, NewLine, next_id
from ads_agent.changes.policy import review
from ads_agent.changes.put_back import endings_of, put_back
from ads_agent.memory.endings import Ending, still_there, with_new
from ads_agent.memory.history import Record
from ads_agent.report.in_words import _Writer, in_words
from ads_agent.snapshot.models import AdLine, AdUrl, Snapshot
from ads_agent.storage.audit import AuditLog
from tests.factories import (
    CUSTOMER_ID,
    change,
    make_ctx,
    make_plan,
    make_snapshot,
    page_check,
    running_test,
)
from tests.fakes import FakeAds

FIRST, OLD, NEW = "Car Wraps In Denver", "Free Coffee While You Wait", "Winter: 10% Off Wraps"
PLACE = "Send a photo and get a price."
CAUTION = "a test is running in this campaign"


def ad(ad_id: str = "601", campaign: str = "1", offer: str = OLD, **fields: Any) -> AdUrl:
    data: dict[str, Any] = {
        "ad_id": ad_id,
        "ad_group_id": f"{campaign}1",
        "ad_group": "Wraps",
        "campaign_id": campaign,
        "final_urls": ["https://example.com/"],
        "headlines": [AdLine(text=FIRST, pin="HEADLINE_1"), AdLine(text=offer)],
        "descriptions": [AdLine(text=PLACE), AdLine(text="Fitted by our own team.")],
    }
    return AdUrl(**{**data, **fields})


def row(one: AdUrl) -> dict[str, Any]:
    """The ad the way Google answers, with fields that must not be sent back."""

    def lines(group: list[AdLine]) -> list[dict[str, Any]]:
        pins = [{"pinnedField": x.pin} if x.pin else {} for x in group]
        return [
            {"text": x.text, "assetPerformanceLabel": "GOOD", "policySummaryInfo": {}, **pin}
            for x, pin in zip(group, pins, strict=True)
        ]

    texts = {"headlines": lines(one.headlines), "descriptions": lines(one.descriptions)}
    return {
        "campaign": {"id": one.campaign_id},
        "adGroup": {"id": one.ad_group_id, "name": one.ad_group, "status": one.group_status},
        "adGroupAd": {
            "ad": {"id": one.ad_id, "finalUrls": one.final_urls, "responsiveSearchAd": texts},
            "status": one.status,
        },
    }


def shop(*ads: AdUrl) -> Snapshot:
    """Two campaigns for clicks, with a limit for each click."""
    snapshot = make_snapshot(ad_urls=list(ads or [ad()]))
    for campaign, limit in zip(snapshot.campaigns, (8.0, 6.0), strict=True):
        campaign.bidding_strategy, campaign.click_limit = "TARGET_SPEND", limit
    return snapshot


def ctx(snapshot: Snapshot | None = None, *, test: bool = False, **more: Any) -> PolicyContext:
    earlier: list[Record] = [running_test()] if test else []
    return make_ctx(snapshot or shop(), earlier=earlier, **more)


def new_text(new: str = NEW, old: str = OLD, **fields: Any) -> Change:
    fields.setdefault("ad_id", "601")
    return change("change_ad_text", lines=[NewLine(old=old, new=new)], **fields)


# ------------------------------------------------------- the price of a click


class TestClickLimit:
    def limit(self, amount: float, **fields: Any) -> Change:
        return change("set_click_limit", click_limit=amount, **{"campaign_id": "1", **fields})

    def test_operation(self) -> None:
        item, where = self.limit(6.5), ctx()
        assert review(item, where, CUSTOMER_ID) is None
        assert ACTIONS[item.action].operations(item, CUSTOMER_ID) == [
            {
                "campaignOperation": {
                    "update": {
                        "resourceName": f"customers/{CUSTOMER_ID}/campaigns/1",
                        "targetSpend": {"cpcBidCeilingMicros": "6500000"},
                    },
                    "updateMask": "targetSpend.cpcBidCeilingMicros",
                }
            }
        ]
        assert ACTIONS[item.action].describe(item, where.snapshot) == (
            "Set the click price limit of 'Wraps - Search' from 8.00 to 6.50"
        )

    def test_both_halves_of_a_test_stay_alike(self) -> None:
        item, where = self.limit(7), ctx(test=True)
        assert review(item, where, CUSTOMER_ID) is None and item.caution is None
        action = ACTIONS[item.action]
        sent = [op["campaignOperation"]["update"] for op in action.operations(item, CUSTOMER_ID)]
        assert [s["resourceName"][-1] for s in sent] == ["1", "2"]
        assert {s["targetSpend"]["cpcBidCeilingMicros"] for s in sent} == {"7000000"}
        assert action.reach(item, where.snapshot) == {"1", "2"}
        assert "the other half of its test" in action.describe(item, where.snapshot)

    def test_only_one_half_can_have_a_limit(self) -> None:
        where = ctx(test=True)
        where.snapshot.campaigns[1].bidding_strategy = "MAXIMIZE_CONVERSIONS"
        item = self.limit(7)
        assert review(item, where, CUSTOMER_ID) is None and item.twin_campaign_id is None
        assert CAUTION in (item.caution or "")

    @pytest.mark.parametrize(
        ("fields", "campaign", "reason"),
        [
            ({"click_limit": 0}, {}, "the limit must be above zero"),
            ({"click_limit": 0.004}, {}, "the limit must be above zero"),
            ({"click_limit": 51}, {}, "cost more than the budget for a whole day"),
            ({"campaign_id": "9"}, {}, "campaign is not in the snapshot"),
            ({"source": "model"}, {}, "can only come from the owner"),
            ({}, {"bidding_strategy": "MAXIMIZE_CONVERSIONS"}, "as many clicks as possible"),
            ({}, {"shared_bidding": True}, "bids together with others"),
        ],
    )
    def test_blocked(self, fields: dict[str, Any], campaign: dict[str, Any], reason: str) -> None:
        where = ctx()
        where.snapshot.campaigns[0] = where.snapshot.campaigns[0].model_copy(update=campaign)
        item = self.limit(5).model_copy(update=fields)
        assert reason in (review(item, where, CUSTOMER_ID) or "")

    @pytest.mark.parametrize(
        ("old", "new", "again"),
        [
            (8, 3, None),
            (8, 9.6, None),
            (8, 14, "that is 75% more than now"),
            (None, 14, None),  # any limit is safer than none
        ],
    )
    def test_a_big_raise_is_asked_twice(
        self, old: float | None, new: float, again: str | None
    ) -> None:
        where, item = ctx(), self.limit(new)
        where.snapshot.campaigns[0].click_limit = old
        assert review(item, where, CUSTOMER_ID) is None and item.ask_again == again

    def test_done_means_done_in_both(self) -> None:
        item = self.limit(7)
        review(item, ctx(test=True), CUSTOMER_ID)

        def live(*amounts: float) -> FakeAds:
            limits = [{"targetSpend": {"cpcBidCeilingMicros": f"{a * 1e6:.0f}"}} for a in amounts]
            return FakeAds([{"campaign": limit} for limit in limits])

        action = ACTIONS[item.action]
        assert action.is_done(item, live(7, 7))
        assert not action.is_done(item, live(7, 8)) and not action.is_done(item, live(7))


# --------------------------------------------------------- a line in an ad


class TestAdText:
    def ready(self, item: Change, where: PolicyContext) -> list[dict[str, Any]]:
        """What would be sent, after the rules and the last look at the live ads."""
        assert review(item, where, CUSTOMER_ID) is None
        action = ACTIONS[item.action]
        ids = (item.ad_id, *item.twin_ad_ids)
        live = FakeAds([row(a) for a in where.snapshot.ad_urls if a.ad_id in ids])
        assert action.live_check(item, live) is None
        return action.operations(item, CUSTOMER_ID)

    def test_only_one_line_changes(self) -> None:
        item, where = new_text(), ctx()
        assert self.ready(item, where) == [
            {
                "adOperation": {
                    "update": {
                        "resourceName": f"customers/{CUSTOMER_ID}/ads/601",
                        "responsiveSearchAd": {
                            "headlines": [
                                {"text": FIRST, "pinnedField": "HEADLINE_1"},
                                {"text": NEW},
                            ],
                            "descriptions": [{"text": PLACE}, {"text": "Fitted by our own team."}],
                        },
                    },
                    "updateMask": "responsiveSearchAd.headlines,responsiveSearchAd.descriptions",
                }
            }
        ]
        assert ACTIONS[item.action].describe(item, where.snapshot) == (
            f"Change the text of the ad in 'Wraps': '{OLD}' to '{NEW}'"
        )

    def test_a_line_keeps_its_place(self) -> None:
        (sent,) = self.ready(new_text("Car Wraps In Boulder", FIRST), ctx())
        headlines = sent["adOperation"]["update"]["responsiveSearchAd"]["headlines"]
        assert headlines[0] == {"text": "Car Wraps In Boulder", "pinnedField": "HEADLINE_1"}

    def test_the_live_ad_counts_not_the_report(self) -> None:
        """Another line was changed by hand a minute ago: it must not be put back by accident."""
        item, where = new_text(), ctx()
        assert review(item, where, CUSTOMER_ID) is None
        now = ad(descriptions=[AdLine(text="Written a minute ago.")])
        assert ACTIONS[item.action].live_check(item, FakeAds([row(now)])) is None
        assert item.ad_texts["601"]["descriptions"] == [{"text": "Written a minute ago."}]

    @pytest.mark.parametrize(
        ("live", "reason"),
        [
            ([ad(offer="Something else")], f"the ad has no line '{OLD}' (any more)"),
            ([ad(offer=NEW)], f"the ad already has the line '{NEW}'"),
            ([], "the ad is no longer in the account"),
        ],
    )
    def test_the_last_look_stops_it(self, live: list[AdUrl], reason: str) -> None:
        item = new_text()
        assert review(item, ctx(), CUSTOMER_ID) is None
        assert ACTIONS[item.action].live_check(item, FakeAds([row(a) for a in live])) == reason

    @pytest.mark.parametrize(
        ("item", "reason"),
        [
            (new_text("x" * 31), "31 characters, 1 too many for a headline"),
            (new_text("y" * 91, PLACE), "1 too many for a description"),
            (new_text(" "), "a line can't be empty"),
            (new_text("Call 555-010-0000 Today"), "a phone number"),
            (new_text("10% Off!!"), "the same sign twice in a row"),
            (new_text(FIRST), f"the ad already has the line '{FIRST}'"),
            (new_text(FIRST.upper()), "twice"),
            (new_text(old="Not there"), "the ad has no line 'Not there'"),
            (new_text(ad_id="999"), "ad is not in the snapshot"),
            (new_text(source="model"), "can only come from the owner"),
            (new_text(end_date="2026-12-01"), "the end date is in the past"),
            (new_text(end_date="Jan 1"), "dates must be YYYY-MM-DD"),
            (new_text(start_date="2026-12-24"), "a start date isn't possible"),
            (change("change_ad_text", ad_id="601"), "it doesn't say which line to change"),
        ],
    )
    def test_blocked(self, item: Change, reason: str) -> None:
        assert reason in (review(item, ctx(), CUSTOMER_ID) or "")

    def test_other_kinds_of_ads(self) -> None:
        call_ad = ad(headlines=[], descriptions=[])
        reason = review(new_text(), ctx(shop(call_ad)), CUSTOMER_ID)
        assert reason == "only the text of a responsive search ad can be changed"

    def test_the_last_day_may_be_today(self) -> None:
        """In Chicago the evening is still today, although it is already tomorrow in UTC."""
        where = ctx()
        where.snapshot.account.time_zone = "America/Chicago"
        where.now = dt.datetime(2026, 12, 3, 2, tzinfo=dt.UTC)
        assert review(new_text(end_date="2026-12-02"), where, CUSTOMER_ID) is None

    def test_what_google_fills_in_counts_with_its_example(self) -> None:
        assert width("Car Wraps In {LOCATION(City):Denver}") == len("Car Wraps In Denver")
        assert width("{KeyWord:Car Wraps} Denver") == len("Car Wraps Denver")
        assert width("车身改色") == 8  # Google counts these twice

    def test_done(self) -> None:
        item, action = new_text(), ACTIONS["change_ad_text"]
        assert action.is_done(item, FakeAds([row(ad(offer=NEW))]))
        assert not action.is_done(item, FakeAds([row(ad())]))
        assert not action.is_done(item, FakeAds([]))


class TestAdTextInATest:
    """Most ads are the same ad in both halves; some halves have a copy with its own id."""

    def test_one_ad_for_both_halves(self) -> None:
        where = ctx(shop(ad(), ad(campaign="2")), test=True)
        item = new_text()
        assert review(item, where, CUSTOMER_ID) is None
        assert item.twin_ad_ids == [] and item.caution is None
        assert ACTIONS[item.action].reach(item, where.snapshot) == {"1", "2"}

    def test_a_copy_gets_the_text_in_the_same_step(self) -> None:
        old_one = ad("601", campaign="2", status="PAUSED")  # replaced by the copy in the test
        where = ctx(shop(ad(), old_one, ad("701", campaign="2")), test=True)
        item = new_text()
        sent = TestAdText().ready(item, where)
        names = [op["adOperation"]["update"]["resourceName"] for op in sent]
        assert [name.rsplit("/", 1)[-1] for name in names] == ["601", "701"]
        assert item.caution is None
        assert "and of its copy in the test" in ACTIONS[item.action].describe(item, where.snapshot)

    def test_another_ad_with_the_same_line_is_no_copy(self) -> None:
        both = [ad(campaign=c) for c in "12"] + [ad("602", campaign=c) for c in "12"]
        item = new_text()
        assert review(item, ctx(shop(*both), test=True), CUSTOMER_ID) is None
        assert item.twin_ad_ids == []

    def test_only_one_half_shows_it(self) -> None:
        item = new_text()
        assert review(item, ctx(shop(ad()), test=True), CUSTOMER_ID) is None
        assert CAUTION in (item.caution or "")

    def test_a_protected_campaign_is_found_by_the_ad(self) -> None:
        where = ctx()
        where.rules.protected_campaign_ids = ["1"]
        assert review(new_text(), where, CUSTOMER_ID) == "campaign is on the owner's protected list"


class TestSending:
    """Through the executor, with everything that is asked of Google."""

    def send(
        self, tmp_path: Path, item: Change, where: PolicyContext, ads: FakeAds, confirm: Confirm
    ) -> Outcome:
        executor = Executor(ads, AuditLog(tmp_path / "audit.jsonl"), page_check)  # type: ignore[arg-type]
        [outcome] = executor.run(make_plan([item]), where, [item], dry_run=False, confirm=confirm)
        return outcome

    def test_checked_asked_sent_and_read_back(self, tmp_path: Path) -> None:
        both = [ad(), ad("701", campaign="2")]
        done = [ad(offer=NEW), ad("701", campaign="2", offer=NEW)]
        ads = FakeAds([row(a) for a in both], [row(a) for a in done])
        item = new_text()
        outcome = self.send(tmp_path, item, ctx(shop(*both), test=True), ads, lambda *_: True)
        assert (outcome.status, item.status) == ("applied", "applied")
        (tried, only_checked), (sent, checked_only) = ads.mutations
        assert (only_checked, checked_only) == (True, False)
        assert tried == sent and len(sent) == 2  # both ads in one step, or neither

    @pytest.mark.parametrize(
        ("meanwhile", "reason"),
        [
            (ad(descriptions=[AdLine(text="Written by hand.")]), CHANGED_MEANWHILE),
            (ad(offer="Written by hand"), f"the ad has no line '{OLD}' (any more)"),
        ],
    )
    def test_nothing_newer_is_undone(self, tmp_path: Path, meanwhile: AdUrl, reason: str) -> None:
        """The owner leaves the question open and edits the ad in Google Ads."""
        ads = FakeAds([row(ad())])

        def later(*_: object) -> bool:
            ads.before = [row(meanwhile)]
            return True

        outcome = self.send(tmp_path, new_text(), ctx(), ads, later)
        assert (outcome.status, outcome.message) == ("blocked", reason)
        assert not ads.applied


# ------------------------------------------------------------- until a day

TODAY = dt.date(2026, 12, 2)  # in the factories


def ending(ad_id: str = "601", line: str = NEW, after: str = OLD, days: int = -1) -> Ending:
    return Ending(ad_id=ad_id, line=line, after=after, last_day=TODAY + dt.timedelta(days=days))


class TestUntilADay:
    def ctx(self, snapshot: Snapshot, *endings: Ending, test: bool = False) -> PolicyContext:
        where = ctx(snapshot, test=test)
        assert where.history
        where.history.endings = list(endings)
        return where

    def test_the_old_line_comes_back_after_the_last_day(self) -> None:
        where = self.ctx(shop(ad(offer=NEW)), ending())
        (back,) = put_back(where.snapshot, where.history, [])
        assert (back.id, back.source, back.ad_id) == ("back-1", "owner", "601")
        assert back.lines == [NewLine(old=NEW, new=OLD)]
        assert back.reason == f"'{NEW}' was only for the time until Dec 1."
        assert review(back, where, CUSTOMER_ID) is None

    @pytest.mark.parametrize("days", [0, 5])
    def test_not_before(self, days: int) -> None:
        where = self.ctx(shop(ad(offer=NEW)), ending(days=days))
        assert put_back(where.snapshot, where.history, []) == []

    def test_only_what_is_still_there(self) -> None:
        where = self.ctx(shop(ad(offer="Changed by hand")), ending(), ending("999"))
        assert put_back(where.snapshot, where.history, []) == []
        assert put_back(where.snapshot, None, []) == []

    def test_not_twice_in_one_plan(self) -> None:
        snapshot = shop(ad(offer=NEW), ad("602", offer=NEW))
        where = self.ctx(snapshot, ending(), ending("602"))
        first, second = put_back(where.snapshot, where.history, [])
        assert [first.id, second.id] == ["back-1", "back-2"]
        assert put_back(where.snapshot, where.history, [first, second]) == []
        (again,) = put_back(where.snapshot, where.history, [first])
        assert (again.id, again.ad_id) == ("back-2", "602")

    def test_the_copy_in_a_test_comes_along(self) -> None:
        snapshot = shop(ad(offer=NEW), ad("701", campaign="2", offer=NEW))
        endings = (ending("701"), ending())
        where = self.ctx(snapshot, *endings, test=True)
        where.snapshot.every_campaign = []
        (back,) = put_back(where.snapshot, where.history, [])
        assert review(back, where, CUSTOMER_ID) is None
        assert (back.ad_id, back.twin_ad_ids) == ("601", ["701"])
        over = self.ctx(snapshot, *endings)  # the test is over: two ads of their own
        assert len(put_back(over.snapshot, over.history, [])) == 2

    def test_what_is_remembered(self) -> None:
        item = new_text(end_date="2026-12-24", twin_ad_ids=["701"])
        where = self.ctx(shop())
        assert endings_of(item, where.history) == [
            ending("601", days=22),
            ending("701", days=22),
        ]
        assert endings_of(new_text(), where.history) == []  # for good

    def test_an_offer_after_an_offer_leads_back_to_the_first_line(self) -> None:
        item = new_text("New Year: Free Tint", NEW, end_date="2026-12-24")
        where = self.ctx(shop(ad(offer=NEW)), ending(days=3))
        assert endings_of(item, where.history) == [
            ending(line="New Year: Free Tint", after=OLD, days=22)
        ]

    def test_a_newer_day_replaces_the_old_one(self) -> None:
        known = [ending(days=3), ending("602", days=3)]
        assert with_new(known, [ending(days=9)]) == [known[1], ending(days=9)]

    def test_changed_lines_are_forgotten(self) -> None:
        known = [ending(), ending("602"), ending("999")]
        there = shop(ad(offer=NEW), ad("602", offer="Changed by hand"))
        assert still_there(known, there) == [known[0]]
        without_lines = shop(ad(headlines=[], descriptions=[]))
        assert still_there(known, without_lines) == known  # an older report: nobody knows


def test_numbers_of_joined_changes() -> None:
    plan = [change("add_callout", id=i) for i in ("own-2", "own-7", "chg-012", "own-x")]
    assert (next_id("own", plan), next_id("back", plan)) == ("own-8", "back-1")


# ------------------------------------------------------------ in plain words


class TestInWords:
    def words(self, item: Change, where: PolicyContext) -> tuple[str, str, str]:
        assert review(item, where, CUSTOMER_ID) is None
        found = in_words(item, where.snapshot, where.history)
        return found.title, found.effect, found.undo

    @pytest.mark.parametrize(
        ("old", "new", "title", "effect"),
        [
            (8, 3, "$3 instead of $8", "$4 on average, more than that. So your ads lose"),
            (8, 5, "$5 instead of $8", "$4 on average, so most clicks stay."),
            (8, 9, "$9 instead of $8", "$4 on average, far below the limit."),
            (5, 6, "$6 instead of $5", "win more expensive clicks too. The budget stays"),
            (None, 6, "'Wraps - Search', where there was no limit", "so most clicks stay."),
        ],
    )
    def test_the_price_of_a_click(
        self, old: float | None, new: float, title: str, effect: str
    ) -> None:
        where = ctx()
        where.snapshot.campaigns[0].click_limit = old  # 1,200 dollars for 300 clicks
        item = change("set_click_limit", campaign_id="1", click_limit=new)
        found = self.words(item, where)
        assert found[0].startswith(f"Pay at most ${new}") and title in found[0]
        assert effect in found[1]
        assert found[2].startswith("Set it back to $" if old else "Take the limit off")

    def test_a_campaign_without_clicks_yet(self) -> None:
        where = ctx()
        where.snapshot.campaigns[0].current.clicks = 0
        item = change("set_click_limit", campaign_id="1", click_limit=6)
        assert self.words(item, where)[1] == "Google then never pays more than that for one click."

    def test_a_budget(self) -> None:
        where = ctx()
        item = change("set_campaign_budget", campaign_id="1", daily_budget=35)
        assert self.words(item, where) == (
            "Lower the daily budget of 'Wraps - Search' from $50 to $35",
            "All your ads together can then cost at most $1,672 a month, now $2,128.",
            "Set it back to $50 the same way.",
        )
        where.snapshot.campaigns[1].budget_id = "91"
        assert "The same budget also pays for 'PPF'." in self.words(item, where)[1]
        where.snapshot.campaigns[0].status = "PAUSED"
        assert "paused, so nothing changes" in self.words(item, where)[1]

    def test_a_line_until_a_day(self) -> None:
        title, effect, _ = self.words(new_text(end_date="2026-12-24"), ctx())
        assert title == f"Change '{OLD}' to '{NEW}' in the ad of 'Wraps'"
        assert effect.endswith(
            f"It shows until Dec 24. The first report after that asks you to put '{OLD}' back."
        )

    def test_a_paused_ad_says_so(self) -> None:
        """Two ad groups can have the same name, one in use and one from before."""
        title, _, _ = self.words(new_text(), ctx(shop(ad(group_status="PAUSED"))))
        assert title.endswith("in the ad of 'Wraps' (paused)")

    def test_a_line_that_comes_back(self) -> None:
        where = TestUntilADay().ctx(shop(ad(offer=NEW)), ending())
        (back,) = put_back(where.snapshot, where.history, [])
        title, effect, _ = self.words(back, where)
        assert title == f"Put '{OLD}' back into the ad of 'Wraps'"
        assert effect.startswith(f"'{NEW}' goes out. Google checks the text")

    def test_two_lines_in_a_test(self) -> None:
        lines = [NewLine(old=OLD, new=NEW), NewLine(old=PLACE, new="Get a price today.")]
        item = change("change_ad_text", ad_id="601", lines=lines)
        where = ctx(shop(ad(), ad("701", campaign="2")), test=True)
        title, effect, _ = self.words(item, where)
        assert title == "Change 2 lines in the ad of 'Wraps'"
        assert f"'{OLD}' becomes '{NEW}' and '{PLACE}' becomes 'Get a price today.'" in effect
        assert "The copy of the ad in your running test gets it too." in effect

    def test_only_plans_written_by_hand_have_no_words_of_their_own(self) -> None:
        """Everything the model proposes or ``ads-agent edit`` offers is explained."""
        only_by_hand = {
            "add_callout",
            "add_promotion",
            "create_ad_group",
            "create_responsive_search_ad",
            "pause_ad",
        }
        assert {name for name in ACTIONS if not hasattr(_Writer, name)} == only_by_hand
        found = in_words(change("add_callout", text="Free quotes"), shop())
        assert "Free quotes" in found.title and found.undo and not found.effect
