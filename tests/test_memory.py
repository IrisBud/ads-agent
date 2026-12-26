"""What changed in the ads: reading it, grouping it, comparing, and remembering it."""

from __future__ import annotations

import datetime as dt
import stat
from pathlib import Path
from typing import Any

import pytest

from ads_agent.errors import AdsAgentError
from ads_agent.memory.edits import API, COPY, OURS, Edit, read_edits
from ads_agent.memory.endings import Ending
from ads_agent.memory.history import History, Record, look_back
from ads_agent.memory.store import MemoryStore, Note, account_time
from ads_agent.snapshot.models import (
    AdLine,
    AdUrl,
    CampaignRef,
    ChangeEvent,
    Day,
    Metrics,
    Period,
    Sitelink,
    Snapshot,
)
from tests.factories import CUSTOMER_ID, kw, m, make_snapshot

HAND = "GOOGLE_ADS_WEB_CLIENT"
SINCE = dt.date(2026, 11, 2)
LAST = dt.date(2026, 12, 1)  # the last full day in made-up snapshots


def date(text: str) -> dt.date:
    """'11-20'."""
    return dt.date.fromisoformat(f"2026-{text}")


def event(kind: str, name: str, at: str = "2026-11-20 10:00:00", **more: Any) -> ChangeEvent:
    fields = {"operation": "UPDATE", "client_type": HAND, "campaign_id": "1", "id": f"{at}{name}"}
    return ChangeEvent(
        changed_at=at,
        resource_type=kind,
        resource_name=f"customers/{CUSTOMER_ID}/{name}",
        **{**fields, **more},
    )


def edit(at: str, kind: Any = "price", **more: Any) -> Edit:
    """'11-20 10:00'."""
    when = dt.datetime.fromisoformat(f"2026-{at}")
    values: dict[str, Any] = {"by": HAND, "op": "changed", "campaign_id": "1", **more}
    return Edit(id=f"{at}-{kind}-{values}", at=when, kind=kind, **values)


def daily(start: str, end: str, numbers: Metrics, campaign: str = "1", **more: Any) -> list[Day]:
    first, last = date(start), date(end)
    return [
        Day(date=first + dt.timedelta(days=n), campaign_id=campaign, numbers=numbers, **more)
        for n in range((last - first).days + 1)
    ]


QUIET = m(200, 10, 20.0, 0)  # a day of 10 clicks at $2


def look(
    edits: list[Edit], days: list[Day] | None = None, since: dt.date = SINCE, **more: Any
) -> History:
    """Look back from Dec 2 at a campaign with quiet days since Nov 2."""
    days = daily("11-02", "12-01", QUIET) if days is None else days
    return look_back(make_snapshot(changes=[], days=days, **more), edits, since=since)


def only(history: History, size: str = "big") -> Record:
    found = [r for r in history.records if r.size == size]
    assert len(found) == 1, found
    return found[0]


# ------------------------------------------------------------------- edits


class TestReading:
    """Google's words on the left, ours on the right."""

    @pytest.mark.parametrize(
        ("change", "kind", "op", "more"),
        [
            (
                event(
                    "CAMPAIGN_BUDGET",
                    "campaignBudgets/91",
                    fields=["amountMicros"],
                    old={"amountMicros": "40000000"},
                    new={"amountMicros": "52500000"},
                ),
                "budget",
                "changed",
                {"old": 40.0, "new": 52.5},
            ),
            (
                event(
                    "CAMPAIGN",
                    "campaigns/1",
                    fields=["targetSpend.cpcBidCeilingMicros"],
                    old={"targetSpend": {"cpcBidCeilingMicros": "9000000"}},
                    new={"targetSpend": {}},
                ),
                "price",
                "changed",
                {"old": 9.0, "new": None},
            ),
            (
                event("CAMPAIGN", "campaigns/1", fields=["status"], new={"status": "PAUSED"}),
                "switch",
                "off",
                {"ref": ""},
            ),
            (
                event("CAMPAIGN", "campaigns/1", fields=["name"], new={"name": "New"}),
                "other",
                "changed",
                {"thing": "name"},
            ),
            (
                event("CAMPAIGN", "campaigns/1", fields=["geoTargetTypeSetting.x"]),
                "places",
                "changed",
                {},
            ),
            (
                event("CAMPAIGN", "campaigns/1", fields=["campaignBudget"]),
                "budget",
                "changed",
                {"old": None},
            ),
            (event("CAMPAIGN", "campaigns/1", operation="CREATE"), "switch", "added", {}),
            (
                event(
                    "AD_GROUP",
                    "adGroups/11",
                    fields=["status"],
                    new={"status": "PAUSED"},
                ),
                "switch",
                "off",
                {"thing": "Wraps", "ref": "11"},
            ),
            (
                event(
                    "AD_GROUP",
                    "adGroups/11",
                    fields=["cpcBidMicros"],
                    old={"cpcBidMicros": "1000000"},
                    new={"cpcBidMicros": "2000000"},
                ),
                "price",
                "changed",
                {"thing": "Wraps", "old": 1.0, "new": 2.0},
            ),
            (event("AD_GROUP", "adGroups/11", fields=["name"]), "other", "changed", {}),
            (
                event(
                    "AD_GROUP_CRITERION",
                    "adGroupCriteria/11~900",
                    operation="CREATE",
                    new={"criterionId": "900", "keyword": {"text": "matte wrap"}},
                ),
                "keywords",
                "added",
                {"thing": "matte wrap", "ref": "900"},
            ),
            (
                event(
                    "AD_GROUP_CRITERION",
                    "adGroupCriteria/11~102",
                    fields=["status"],
                    new={"status": "PAUSED"},
                ),
                "keywords",
                "off",
                {"thing": "car wrap denver"},
            ),
            (
                event("AD_GROUP_CRITERION", "adGroupCriteria/11~102", fields=["finalUrls"]),
                "page",
                "changed",
                {"thing": "car wrap denver"},
            ),
            (
                event(
                    "AD_GROUP_CRITERION",
                    "adGroupCriteria/11~102",
                    fields=["cpcBidMicros"],
                    new={"cpcBidMicros": "2000000"},
                ),
                "price",
                "changed",
                {"new": 2.0},
            ),
            (
                event(
                    "AD_GROUP_CRITERION",
                    "adGroupCriteria/11~503001",
                    operation="CREATE",
                    new={"negative": True, "ageRange": {"type": "AGE_RANGE_18_24"}},
                ),
                "people",
                "off",
                {"thing": "age 18 to 24"},
            ),
            (
                event(
                    "AD_GROUP_CRITERION",
                    "adGroupCriteria/11~10",
                    operation="CREATE",
                    new={"gender": {"type": "MALE"}},
                ),
                "people",
                "added",
                {"thing": "men"},
            ),
            (event("AD_GROUP_CRITERION", "adGroupCriteria/11~77"), "people", "changed", {}),
            (
                event(
                    "CAMPAIGN_CRITERION",
                    "campaignCriteria/1~901",
                    operation="CREATE",
                    new={"negative": True, "keyword": {"text": "jobs"}},
                ),
                "blocked",
                "added",
                {"thing": "jobs"},
            ),
            (
                event(
                    "CAMPAIGN_CRITERION",
                    "campaignCriteria/1~305",
                    operation="CREATE",
                    new={"adSchedule": {"dayOfWeek": "MONDAY"}, "bidModifier": 0.35},
                ),
                "hours",
                "added",
                {"new": 0.35},
            ),
            (event("CAMPAIGN_CRITERION", "campaignCriteria/1~30001"), "devices", "changed", {}),
            (
                event("CAMPAIGN_CRITERION", "campaignCriteria/1~1026339", operation="CREATE"),
                "places",
                "added",
                {},
            ),
            (
                event("CAMPAIGN_CRITERION", "campaignCriteria/1~1000", operation="CREATE"),
                "other",
                "added",
                {},
            ),
            (event("AD_GROUP_AD", "adGroupAds/11~601", operation="CREATE"), "ad", "added", {}),
            (
                event("AD_GROUP_AD", "adGroupAds/11~601", new={"status": "PAUSED"}),
                "ad",
                "off",
                {"ref": "601"},
            ),
            (
                event("CAMPAIGN_ASSET", "campaignAssets/1~55~CALLOUT", operation="CREATE"),
                "extras",
                "added",
                {"thing": "CALLOUT", "ref": "55"},
            ),
            (
                event("CUSTOMER_ASSET", "customerAssets/55~BUSINESS_LOGO", operation="REMOVE"),
                "extras",
                "removed",
                {"thing": "BUSINESS_LOGO"},
            ),
            (
                event("ASSET", "assets/501", fields=["finalUrls"], campaign_id=None),
                "extras",
                "changed",
                {"thing": "SITELINK"},
            ),
            (
                event("ASSET", "assets/9", fields=["callAsset.adScheduleTargets"]),
                "extras",
                "changed",
                {"thing": "CALL"},
            ),
            (event("AD_GROUP_BID_MODIFIER", "x/11~30000"), "devices", "changed", {}),
        ],
    )
    def test_one_change(
        self, change: ChangeEvent, kind: str, op: str, more: dict[str, Any]
    ) -> None:
        (found,) = read_edits(make_snapshot(changes=[change]))
        assert (found.kind, found.op) == (kind, op)
        assert {name: getattr(found, name) for name in more} == more

    @pytest.mark.parametrize(
        "change",
        [
            event("ASSET", "assets/77", operation="CREATE"),  # only an upload
            event("ASSET", "assets/77", fields=[]),
            event("CAMPAIGN_BUDGET", "campaignBudgets/91", operation="CREATE"),
            event("CAMPAIGN", "campaigns/1", at="no date", fields=["status"]),
            event("ASSET_SET", "assetSets/1"),
        ],
    )
    def test_no_effect_by_itself(self, change: ChangeEvent) -> None:
        assert read_edits(make_snapshot(changes=[change])) == []

    def test_a_new_way_of_bidding_is_one_change(self) -> None:
        change = event(
            "CAMPAIGN",
            "campaigns/1",
            fields=["maximizeConversions.targetCpaMicros", "targetSpend.cpcBidCeilingMicros"],
            new={"targetSpend": {"cpcBidCeilingMicros": "10000000"}},
        )
        (found,) = read_edits(make_snapshot(changes=[change]))
        assert (found.kind, found.thing) == ("bidding", "targetSpend")

    def test_several_settings_at_once(self) -> None:
        change = event(
            "CAMPAIGN",
            "campaigns/1",
            fields=["networkSettings.targetSearchNetwork", "networkSettings.targetContentNetwork"],
            new={"networkSettings": {"targetSearchNetwork": True}},
        )
        found = read_edits(make_snapshot(changes=[change]))
        assert [(e.thing, e.op) for e in found] == [
            ("targetSearchNetwork", "on"),
            ("targetContentNetwork", "off"),
        ]
        assert len({e.id for e in found}) == 2

    def test_an_ad_is_found_by_its_number_alone(self) -> None:
        """For a new ad text, Google names neither the campaign nor the ad group."""
        change = event("AD", "ads/601", campaign_id=None, fields=["responsiveSearchAd.headlines"])
        ad = AdUrl(ad_id="601", ad_group_id="21", campaign_id="2", final_urls=[])
        (found,) = read_edits(make_snapshot(changes=[change], ad_urls=[ad]))
        assert (found.kind, found.op, found.campaign_id, found.ad_group_id, found.both) == (
            "ad",
            "changed",
            "2",
            "21",
            False,
        )

    def test_the_ad_group_leads_to_the_campaign(self) -> None:
        change = event("AD", "ads/9", campaign_id=None, ad_group_id="31", fields=["finalUrls"])
        words = [kw("7", "tint", campaign_id="3", ad_group_id="31")]
        (found,) = read_edits(make_snapshot(changes=[change], keywords=words))
        assert (found.kind, found.campaign_id) == ("page", "3")

    def test_names_from_older_changes(self) -> None:
        """A removed keyword is gone from the account, but an older change still names it."""
        changes = [
            event("AD_GROUP_CRITERION", "adGroupCriteria/11~900", "2026-11-21", operation="REMOVE"),
            event(
                "AD_GROUP_CRITERION",
                "adGroupCriteria/11~900",
                operation="CREATE",
                new={"criterionId": "900", "keyword": {"text": "matte wrap"}},
            ),
            event("AD_GROUP", "adGroups/44", operation="CREATE", new={"name": "Tesla"}),
        ]
        found = read_edits(make_snapshot(changes=changes))
        assert [(e.thing, e.op) for e in found] == [
            ("matte wrap", "added"),
            ("Tesla", "added"),
            ("matte wrap", "removed"),
        ]


# ----------------------------------------------------------------- history


class TestComparing:
    def test_full_days_on_both_sides(self) -> None:
        record = only(look([edit("11-20 10:00")]))
        assert record.look and record.look.before and record.look.after
        before, after = record.look.before, record.look.after
        assert (before.start, before.end, before.days) == (SINCE, date("11-19"), 18)
        assert (after.start, after.end, after.days) == (date("11-21"), LAST, 11)
        assert (before.total.clicks, after.total.cost) == (180, 220.0)
        assert (record.look.outcome, record.look.final) == ("same", False)
        assert record.look.again == date("12-05")  # 14 full days after

    @pytest.mark.parametrize(
        ("time", "before", "after"),
        [("18:30", "11-20", "11-21"), ("05:59", "11-19", "11-20"), ("06:00", "11-19", "11-21")],
    )
    def test_an_evening_belongs_to_the_day_and_a_night_to_the_next(
        self, time: str, before: str, after: str
    ) -> None:
        found = only(look([edit(f"11-20 {time}")])).look
        assert found and found.before and found.after
        assert (found.before.end, found.after.start) == (date(before), date(after))

    def test_a_worse_price_is_named(self) -> None:
        days = [*daily("11-02", "11-20", QUIET), *daily("11-21", "12-01", m(200, 10, 40.0))]
        found = only(look([edit("11-20 19:00")], days)).look
        assert found and (found.outcome, found.because) == ("worse", "price")

    def test_the_next_change_ends_the_comparison(self) -> None:
        first, second = edit("11-12 10:00", old=5, new=8), edit("11-20 10:00", old=8, new=6)
        history = look([first, second])
        newer, older = history.records
        assert older.look and older.look.after and newer.look and newer.look.before
        assert older.look.after.end == date("11-19") == newer.look.before.end
        assert newer.look.before.start == date("11-13") == older.look.after.start
        assert older.look.final and older.look.again is None and not newer.look.final
        assert older.changed_again == date("11-20") and newer.changed_again is None

    def test_changes_too_close_together_are_one(self) -> None:
        """Three full days between them; with four they are two."""
        close = look([edit("11-12 10:00"), edit("11-16 10:00", "budget")])
        record = only(close)
        assert (record.first, record.last, len(record.edits)) == (date("11-12"), date("11-16"), 2)
        apart = look([edit("11-12 10:00"), edit("11-17 10:00", "budget")])
        assert [r.first for r in apart.records] == [date("11-17"), date("11-12")]

    def test_no_longer_than_four_weeks(self) -> None:
        days = daily("09-01", "12-01", QUIET)
        found = only(look([edit("10-15 10:00")], days, since=dt.date(2026, 8, 1))).look
        assert found and found.before and found.after and found.final
        assert (found.before.days, found.after.days) == (28, 28)

    @pytest.mark.parametrize(
        ("at", "outcome", "again"),
        [
            ("12-01 20:00", "early", "12-09"),
            ("11-28 10:00", "early", "12-06"),
            ("11-27 10:00", "same", "12-05"),
        ],
    )
    def test_too_early(self, at: str, outcome: str, again: str) -> None:
        found = only(look([edit(at)])).look
        assert found and (found.outcome, found.again) == (outcome, date(again))

    def test_a_new_campaign_has_nothing_to_compare_with(self) -> None:
        new = edit("11-20 10:00", "switch", op="added")
        setup = [edit("11-20 10:05", kind) for kind in ("budget", "keywords", "hours", "ad")]
        record = only(look([new, *setup], daily("11-20", "12-01", QUIET)))
        assert record.edits == [new]  # its setup is not a list of changes
        assert record.look and (record.look.outcome, record.look.because) == ("unknown", "new")
        assert record.quiet_until() == date("12-05")  # it still deserves two quiet weeks

    def test_a_new_ad_group_swallows_its_own_setup_only(self) -> None:
        new = edit("11-20 10:00", "switch", op="added", thing="Tesla", ref="44", ad_group_id="44")
        own = edit("11-20 10:05", "keywords", op="added", ad_group_id="44")
        other = edit("11-20 10:06", "keywords", op="off", ad_group_id="11")
        assert only(look([new, own, other])).edits == [new, other]

    @pytest.mark.parametrize(
        ("days", "because"),
        [
            (daily("11-19", "12-01", QUIET), "start"),  # it ran one day before the change
            (daily("11-02", "11-20", QUIET), "off"),  # nothing came after it
        ],
    )
    def test_days_are_missing(self, days: list[Day], because: str) -> None:
        found = only(look([edit("11-20 10:00")], days)).look
        assert found and (found.outcome, found.because, found.final) == ("unknown", because, True)

    def test_from_before_ads_agent_knew_the_account(self) -> None:
        found = only(look([edit("11-20 10:00")], since=date("11-25"))).look
        assert found and (found.outcome, found.because) == ("unknown", "start")

    def test_a_removed_campaign_keeps_its_name(self) -> None:
        gone = CampaignRef(id="9", name="Old tint")
        record = only(look([edit("11-20 10:00", campaign_id="9")], every_campaign=[gone]))
        assert record.campaign == "Old tint"


class TestSmallThings:
    def test_a_new_ad_text_is_judged_by_its_ad_group(self) -> None:
        group = [
            *daily("11-02", "11-19", m(400, 10, 20), ad_group_id="11"),
            *daily("11-20", "12-01", m(400, 30, 60), ad_group_id="11"),
        ]
        text = edit("11-19 20:00", "ad", ad_group_id="11")
        found = only(look([text], [*daily("11-02", "12-01", QUIET), *group]), "soft").look
        assert found and (found.outcome, found.because) == ("helped", "clicks")

    def test_photos_right_after_a_big_change_belong_to_it(self) -> None:
        big, photo = edit("11-20 10:00"), edit("11-23 10:00", "extras", op="added")
        record = only(look([big, photo]))
        assert record.edits == [big, photo]
        assert record.look and record.look.starts == date("11-21")  # its days don't move

    def test_later_photos_stand_alone_and_wait_for_nobody(self) -> None:
        history = look([edit("11-12 10:00"), edit("11-20 10:00", "extras", op="added")])
        assert [r.size for r in history.records] == ["soft", "big"]
        big = only(history)
        assert big.look and big.look.after and big.look.after.end == LAST

    def test_the_rest_is_only_listed(self) -> None:
        edits = [
            edit("11-20 10:00", "blocked", op="added"),
            edit("11-20 11:00", "people"),
            edit("11-21 10:00", "budget", campaign_id=None),  # in no campaign Google names
        ]
        history = look(edits)
        assert [(r.size, r.look, len(r.edits)) for r in history.records] == [
            ("small", None, 1),
            ("small", None, 2),
        ]


class TestWaiting:
    def test_one_big_change_at_a_time(self) -> None:
        history = look([edit("11-20 10:00")])
        record = history.watched("1")
        assert record and record.quiet_until() == date("12-05")
        assert history.watched("2") is None and history.watched(None) is None

    def test_the_same_day_is_still_the_same_round(self) -> None:
        snapshot = make_snapshot(changes=[], days=daily("11-02", "12-01", QUIET))
        today = look_back(snapshot, [edit("12-02 10:00")], since=SINCE)
        assert today.watched("1") is None
        tomorrow = look_back(snapshot, [edit("12-02 10:00")], since=SINCE, today=date("12-03"))
        assert tomorrow.watched("1")

    def test_no_waiting_once_it_is_clear(self) -> None:
        days = [*daily("11-02", "11-20", QUIET), *daily("11-21", "12-01", m(200, 10, 40.0))]
        assert look([edit("11-20 19:00")], days).watched("1") is None

    def test_no_waiting_after_two_weeks(self) -> None:
        assert look([edit("11-17 10:00")]).watched("1") is None


TRIAL = CampaignRef(
    id="8",
    name="Wraps [test]",
    base_id="1",
    starts="2026-11-15 00:00:00",
    ends="2026-12-20 23:59:59",
)


def test_run(edits: list[Edit], trial: CampaignRef = TRIAL, new: Metrics = QUIET) -> History:
    days = [*daily("11-02", "12-01", QUIET), *daily("11-15", "12-01", new, "8")]
    base = CampaignRef(id="1", name="Wraps")
    return look(edits, days, every_campaign=[base, trial])


test_run.__test__ = False  # type: ignore[attr-defined]


class TestHalves:
    def test_busy_until_the_later_of_both(self) -> None:
        assert look([edit("11-20 10:00")]).busy_until("1") == date("12-05")
        assert test_run([edit("11-20 10:00")]).busy_until("8") == date("12-20")
        assert look([]).busy_until("1") is None

    def test_the_halves_are_compared_with_each_other(self) -> None:
        record = only(test_run([], new=m(200, 10, 40.0)), "test")
        assert record.look and record.look.before and record.look.after
        assert (record.trial_id, record.ends) == ("8", date("12-20"))
        assert record.look.before.start == record.look.after.start == date("11-15")
        assert (record.look.outcome, record.look.because) == ("worse", "price")
        assert (record.look.final, record.look.again) == (False, date("12-21"))

    def test_both_halves_know_the_test(self) -> None:
        history = test_run([])
        assert (history.other_half("1"), history.other_half("8")) == ("8", "1")
        assert history.other_half("2") is None and history.test("2") is None

    def test_the_copy_and_the_same_change_twice_are_even(self) -> None:
        edits = [
            edit("11-14 10:00", "switch", op="added", campaign_id="8", by=COPY),
            edit("11-14 10:00", "keywords", op="added", campaign_id="8", by=COPY, ref="101"),
            edit("11-20 10:00", new=8.0),
            edit("11-20 12:00", new=8.0, campaign_id="8"),
            edit("11-21 10:00", "budget", new=40.0),  # one budget for both
            edit("11-22 10:00", "ad", both=True),  # one ad in both
        ]
        history = test_run(edits)
        assert only(history, "test").uneven == []
        big = [r for r in history.records if r.size == "big"]
        assert [len(r.edits) for r in big] == [3]  # price, budget and ad: each listed once

    def test_a_change_in_one_half_is_noticed(self) -> None:
        only_one = edit("11-20 10:00", new=8.0)
        lower = [edit("11-22 10:00", "hours", new=0.5), edit("11-22 10:00", "hours", new=0.8)]
        lower[1].campaign_id = "8"
        uneven = only(test_run([only_one, *lower]), "test").uneven
        assert [e.kind for e in uneven] == ["price", "hours"]

    def test_a_change_counts_for_the_whole_campaign(self) -> None:
        history = test_run([edit("11-20 10:00", campaign_id="8")])
        big = only(history)
        assert big.campaign_id == "1" and big.look and big.look.after
        assert big.look.after.total.clicks == 2 * 11 * 10  # both halves
        assert history.watched("8") == history.watched("1") == big

    def test_ads_in_both_halves_are_judged_together(self) -> None:
        ads = [
            AdUrl(ad_id="601", ad_group_id="81", campaign_id="8", final_urls=[]),
            AdUrl(ad_id="601", ad_group_id="11", campaign_id="1", final_urls=[]),
        ]
        change = event(
            "AD", "ads/601", "2026-11-20 10:00:00", campaign_id=None, fields=["responsiveSearchAd"]
        )
        days = [
            *daily("11-02", "12-01", m(200, 10, 20), ad_group_id="11"),
            *daily("11-02", "12-01", m(200, 10, 20), "8", ad_group_id="81"),
        ]
        snapshot = make_snapshot(changes=[change], ad_urls=ads, days=days, every_campaign=[TRIAL])
        (found,) = read_edits(snapshot)
        assert found.both and (found.campaign_id, found.ad_group_id) == ("1", "11")
        record = only(look_back(snapshot, [found], since=SINCE), "soft")
        assert record.look and record.look.after and record.look.after.total.clicks == 220

    @pytest.mark.parametrize(
        ("starts", "ends", "final", "again"),
        [
            ("2026-11-15 09:30:00", "2026-11-25 23:59:59", True, None),
            ("", "2037-12-30 23:59:59", False, "12-13"),
        ],
    )
    def test_over_or_without_an_end(
        self, starts: str, ends: str, final: bool, again: str | None
    ) -> None:
        trial = TRIAL.model_copy(update={"starts": starts, "ends": ends})
        record = only(test_run([edit("11-20 10:00")], trial), "test")
        assert record.look and record.look.final == final
        assert record.look.again == (date(again) if again else None)
        assert record.first == (date("11-16") if starts else date("11-15"))
        assert bool(record.uneven) != final  # after the end nobody can repair it

    def test_a_test_from_long_ago_is_left_out(self) -> None:
        old = TRIAL.model_copy(update={"starts": "2026-03-01 00:00:00", "ends": "2026-04-01"})
        history = look([], every_campaign=[old])
        assert history.records == []


# ------------------------------------------------------------------- store


def price_change(day: str, old: int, new: int, **more: Any) -> ChangeEvent:
    return event(
        "CAMPAIGN",
        "campaigns/1",
        f"2026-{day} 10:00:00",
        fields=["targetSpend.cpcBidCeilingMicros"],
        old={"targetSpend": {"cpcBidCeilingMicros": str(old * 1_000_000)}},
        new={"targetSpend": {"cpcBidCeilingMicros": str(new * 1_000_000)}},
        **more,
    )


def account(last_day: str, changes: list[ChangeEvent], since: str, **more: Any) -> Snapshot:
    end = date(last_day)
    values: dict[str, Any] = {
        "current": Period(start=end - dt.timedelta(days=27), end=end),
        "changes": changes,
        "changes_since": date(since),
        "days": daily("11-02", last_day, QUIET),
        **more,
    }
    return make_snapshot(**values)


class TestStore:
    def test_remembers_longer_than_google(self, tmp_path: Path) -> None:
        store = MemoryStore(tmp_path / "memory")
        first = store.update(account("12-01", [price_change("11-10", 5, 8)], "11-03"))
        assert (first.since, first.previous) == (date("11-03"), None)
        later = store.update(account("12-20", [price_change("12-15", 8, 6)], "11-22"))
        assert [r.first for r in later.records] == [date("12-15"), date("11-10")]
        assert (later.since, later.previous) == (date("11-03"), date("12-02"))

    def test_the_same_change_is_kept_once(self, tmp_path: Path) -> None:
        store = MemoryStore(tmp_path)
        for _ in range(2):
            history = store.update(account("12-01", [price_change("11-10", 5, 8)], "11-03"))
        assert len(only(history).edits) == 1

    def test_a_final_answer_stays_when_its_days_are_gone(self, tmp_path: Path) -> None:
        store = MemoryStore(tmp_path)
        changes = [price_change("11-20", 8, 6), price_change("11-10", 5, 8)]
        first = store.update(account("12-01", changes, "11-03")).records[1]
        assert first.look and first.look.final and first.look.outcome == "same"
        empty = account("12-20", [], "11-22", days=daily("12-10", "12-20", QUIET))
        assert store.update(empty).records[1].look == first.look

    def test_a_fresh_answer_can_still_change(self, tmp_path: Path) -> None:
        """Google counts some leads a day or two late."""
        store = MemoryStore(tmp_path)
        changes = [price_change("12-01", 8, 6), price_change("11-10", 5, 8)]
        store.update(account("12-01", changes, "11-03"))
        memory = store.load(CUSTOMER_ID)
        assert memory and memory.looks == {}

    def test_a_day_without_numbers_is_not_the_final_word(self, tmp_path: Path) -> None:
        """Google may not have answered one question; the next report can still compare."""
        store = MemoryStore(tmp_path)
        changes = [price_change("11-20", 8, 6), price_change("11-10", 5, 8)]
        first = store.update(account("12-01", changes, "11-03", days=[])).records[1]
        assert first.look and (first.look.outcome, first.look.final) == ("unknown", True)
        again = store.update(account("12-02", changes, "11-04")).records[1]
        assert again.look and again.look.outcome == "same"

    def test_new_is_counted_from_the_last_report(self, tmp_path: Path) -> None:
        """Reading the changes again before applying one is not a report."""
        store = MemoryStore(tmp_path)
        store.update(account("12-01", [], "11-03"))
        store.update(account("12-01", [], "11-06"), today=date("12-05"))
        history = store.update(account("12-08", [], "11-10"))
        assert history.previous == date("12-02")

    def test_after_a_long_break_it_starts_counting_anew(self, tmp_path: Path) -> None:
        """Nobody knows what changed in between, so older days can't be compared any more."""
        store = MemoryStore(tmp_path)
        store.update(account("11-20", [price_change("11-10", 5, 8)], "11-03"))
        history = store.update(account("12-31", [], "12-02"))
        assert history.since == date("12-02")
        record = only(history)
        assert record.look and (record.look.outcome, record.look.because) == ("unknown", "start")

    def test_our_own_changes_keep_their_reason(self, tmp_path: Path) -> None:
        store = MemoryStore(tmp_path)
        store.update(account("12-01", [], "11-03"))
        when = dt.datetime(2026, 12, 2, 10, 1)
        ours = Note(at=when, kind="price", campaign_id="1", reason="Clicks are too dear.")
        store.note(CUSTOMER_ID, [ours, ours.model_copy(update={"kind": "budget"})])
        changes = [
            price_change("12-02", 8, 6, client_type=API, id="ours"),
            price_change("12-04", 6, 5, client_type=API, id="another program"),
        ]
        record = only(store.update(account("12-10", changes, "11-12")))
        assert [e.by for e in record.edits] == [OURS, API]
        assert record.reasons == ["Clicks are too dear."]

    def test_a_reason_can_be_told_for_any_change(self, tmp_path: Path) -> None:
        """It doesn't claim that Ads Agent made the change."""
        store = MemoryStore(tmp_path)
        changes = [price_change("12-02", 8, 6, client_type=API)]
        (edit_made,) = only(store.update(account("12-10", changes, "11-12"))).edits
        told = Note(at=edit_made.at, kind="price", campaign_id="1", reason="Last", ours=False)
        minute = dt.timedelta(minutes=1)
        first = told.model_copy(update={"at": told.at - minute, "reason": "First"})
        store.note(CUSTOMER_ID, [told, first])
        record = only(store.update(account("12-10", changes, "11-12")))
        assert (record.edits[0].by, record.reasons) == (API, ["First", "Last"])

    def test_last_days_of_lines(self, tmp_path: Path) -> None:
        store = MemoryStore(tmp_path)
        store.update(account("12-01", [], "11-03"))
        offer, free = (
            Ending(ad_id="601", line=line, after="Color Change", last_day=date("12-24"))
            for line in ("10% Off", "Free Tint")
        )
        store.note(CUSTOMER_ID, [], [offer, free])
        snapshot = account("12-02", [], "11-04")
        assert store.update(snapshot).endings == [offer, free]  # nobody read the lines
        store.note(CUSTOMER_ID, [], gone=[("601", "10% Off"), ("602", "Free Tint")])
        assert store.update(snapshot).endings == [free]
        lines = [AdLine(text="Written by hand")]
        snapshot.ad_urls = [AdUrl(ad_id="601", ad_group_id="11", final_urls=[], headlines=lines)]
        assert store.update(snapshot).endings == []

    def test_only_the_owner_can_read_the_file(self, tmp_path: Path) -> None:
        store = MemoryStore(tmp_path / "memory")
        store.update(account("12-01", [], "11-03"))
        (file,) = (tmp_path / "memory").iterdir()
        assert file.name == f"{CUSTOMER_ID}.json"
        assert stat.S_IMODE(file.stat().st_mode) == 0o600

    def test_a_broken_file_is_not_overwritten(self, tmp_path: Path) -> None:
        file = tmp_path / f"{CUSTOMER_ID}.json"
        file.write_text("{")
        with pytest.raises(AdsAgentError, match="can't be read"):
            MemoryStore(tmp_path).update(account("12-01", [], "11-03"))
        assert file.read_text() == "{"

    def test_a_note_without_a_memory_is_dropped(self, tmp_path: Path) -> None:
        MemoryStore(tmp_path).note(CUSTOMER_ID, [Note(at=dt.datetime.now(), kind="ad")])
        assert not list(tmp_path.iterdir())


def test_account_time() -> None:
    noon = dt.datetime(2026, 12, 2, 3, 0, tzinfo=dt.UTC)
    assert account_time("America/Chicago", noon) == dt.datetime(2026, 12, 1, 21, 0)
    assert account_time("No/Such zone", noon).tzinfo is None


def test_sitelink_names_need_the_link() -> None:
    link = Sitelink(asset_id="5", link_text="Gallery", final_urls=[])
    change = event("ASSET", "assets/5", fields=["finalUrls"], campaign_id=None)
    assert read_edits(make_snapshot(changes=[change], sitelinks=[link]))[0].thing == "SITELINK"
    assert read_edits(make_snapshot(changes=[change], sitelinks=[]))[0].thing == ""
