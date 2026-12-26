"""Earlier changes in plain words: what changed, who did it, and did it help."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from ads_agent.memory.edits import API, OURS, Edit
from ads_agent.memory.history import History, Look, Record, Side
from ads_agent.report.looking_back import (
    LookedAt,
    looked_at,
    made_by,
    what_changed,
    where_to_wait,
)
from ads_agent.report.wording import a_day, dates, joined, sentence
from tests.factories import earlier_change, m, make_snapshot, running_test
from tests.test_plain_report import JARGON

HAND = "GOOGLE_ADS_WEB_CLIENT"
SINCE, CHANGED, TODAY = dt.date(2026, 11, 2), dt.date(2026, 11, 20), dt.date(2026, 12, 2)


def cash(value: float) -> str:
    return f"${value:g}"


def edit(kind: Any = "price", op: Any = "changed", hour: int = 10, **more: Any) -> Edit:
    at = dt.datetime(2026, 11, 20, hour)
    values: dict[str, Any] = {"by": HAND, "campaign_id": "1", **more}
    return Edit(id=f"{hour}{kind}{op}{values}", at=at, kind=kind, op=op, **values)


def side(start: dt.date, days: int, clicks: int, cost: float, leads: float, shown: int = 0) -> Side:
    end = start + dt.timedelta(days=days - 1)
    return Side(start=start, end=end, total=m(shown or clicks * 10, clicks, cost, leads))


BEFORE = side(SINCE, 18, 180, 360.0, 9)
AFTER = side(CHANGED + dt.timedelta(days=1), 11, 110, 440.0, 2)


def look(outcome: Any, because: Any = "", **more: Any) -> Look:
    values: dict[str, Any] = {"before": BEFORE, "after": AFTER, "again": dt.date(2026, 12, 5)}
    values |= more
    if values.get("final"):
        values["again"] = None
    return Look(outcome=outcome, because=because, starts=AFTER.start, **values)


def record(found: Look | None = None, *edits: Edit, size: Any = "big", **more: Any) -> Record:
    values: dict[str, Any] = {"campaign_id": "1", "campaign": "Wraps", "last": CHANGED, **more}
    own = list(edits) or [edit(old=5.0, new=8.0)]
    return Record(id="r", size=size, first=CHANGED, edits=own, look=found, **values)


def told(one: Record, **more: Any) -> LookedAt:
    history = History(since=SINCE, today=TODAY, records=[one], **more)
    (found,) = looked_at(history, "USD")
    return found


class TestWhatChanged:
    @pytest.mark.parametrize(
        ("edits", "expected"),
        [
            ([edit("budget", old=40.0, new=52.5)], "Daily budget from $40 to $52.5"),
            ([edit("budget", new=40.0)], "Daily budget set to $40"),
            ([edit("budget")], "Daily budget changed"),
            ([edit(old=9.0)], "Highest click price taken off (it was $9)"),
            (
                [edit(old=5.0, new=8.0), edit(hour=11, old=8.0, new=6.0)],
                "Highest click price from $5 to $6",
            ),
            (
                [edit(old=5.0, new=8.0), edit(hour=11, old=8.0, new=5.0)],
                "Highest click price changed and back at $5",
            ),
            (
                [edit(thing="Tesla", ref="44", old=1.0, new=2.0)],
                "Highest click price for 'Tesla' from $1 to $2",
            ),
            ([edit("switch", "added")], "New campaign"),
            ([edit("switch", "off")], "Campaign paused"),
            ([edit("switch", "on")], "Campaign switched on"),
            ([edit("switch", "added", thing="Tesla", ref="44")], "New ad group 'Tesla'"),
            ([edit("switch", "off", thing="Tesla", ref="44")], "Ad group 'Tesla' paused"),
            ([edit("keywords", "added", thing="tint")], "1 keyword added: 'tint'"),
            (
                [edit("keywords", "off", thing=t, ref=t) for t in "abcd"],
                "4 keywords paused: 'a', 'b', 'c' and 'd'",
            ),
            (
                [edit("keywords", "removed", thing=t, ref=t) for t in "abcde"],
                "5 keywords removed: 'a', 'b', 'c' and 2 more",
            ),
            ([edit("blocked", "added", thing="jobs")], "1 word blocked: 'jobs'"),
            ([edit("blocked", "removed", thing="jobs")], "1 word no longer blocked: 'jobs'"),
            ([edit("ad", "added", ref="1"), edit("ad", "added", ref="2")], "2 new ads"),
            ([edit("ad", "off", ref="1")], "1 ad paused"),
            (
                [edit("ad", ref="1"), edit("ad", ref="1", hour=11), edit("ad", ref="2")],
                "Text of 2 ads changed",
            ),
            ([edit("page", ref="1")], "New page behind 1 ad or keyword"),
            ([edit("places", "added", ref="1")], "1 place added"),
            ([edit("hours", "added")], "Ad hours changed"),
            (
                [edit("networks", "off", thing="targetSearchNetwork")],
                "Search partners switched off",
            ),
            ([edit("networks", "on", thing="new one")], "Another network switched on"),
            (
                [edit("bidding", thing="maximizeConversions")],
                "Google now aims for as many leads as possible",
            ),
            ([edit("bidding", thing="new one")], "The way Google bids changed"),
            ([edit("people", "off", thing="age 18 to 24")], "No more ads for age 18 to 24"),
            ([edit("people")], "Age, gender or audience groups changed"),
            ([edit("devices")], "Bids for phones, computers or tablets changed"),
            ([edit("extras", "added", thing="AD_IMAGE", ref="1")], "1 photo added"),
            (
                [edit("extras", "off", thing="STRUCTURED_SNIPPET", ref=r) for r in "12"],
                "2 lists of services paused",
            ),
            ([edit("extras", "added", thing="NEW_KIND")], "1 extra added"),
            ([edit("other", thing="name")], "Another setting changed"),
        ],
    )
    def test_one_phrase(self, edits: list[Edit], expected: str) -> None:
        assert what_changed(edits, cash) == [expected]
        assert not JARGON.search(expected)

    def test_the_most_important_first(self) -> None:
        edits = [edit("people"), edit("extras", "added"), edit("budget", old=1.0, new=2.0)]
        assert [w.split()[0] for w in what_changed(edits, cash)] == ["Daily", "1", "Age,"]

    def test_who_did_it(self) -> None:
        both = [edit(by=OURS), edit(by=HAND), edit(by=HAND)]
        assert made_by(both) == "with Ads Agent and by hand in Google Ads"
        assert made_by([edit(by=API)]) == "by a connected program"
        assert made_by([edit(by="GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION")]) == "by Google itself"
        assert made_by([edit(by="A_NEW_ONE")]) == "by Google or another program"


@pytest.mark.parametrize(
    ("typed", "found"),
    [
        ("Jan 31", "2027-01-31"),
        ("january 31", "2027-01-31"),
        ("31 Jan", "2027-01-31"),
        ("Jan. 31, 2027", "2027-01-31"),
        ("1/31", "2027-01-31"),
        ("1/31/27", "2027-01-31"),
        ("01/31/2027", "2027-01-31"),
        ("2027-01-31", "2027-01-31"),
        ("Dec 24", "2026-12-24"),  # today
        ("Dec 23", "2027-12-23"),  # over for this year
        ("Dec 1 2026", "2026-12-01"),  # with the year it means that one
    ],
)
def test_a_day_as_people_type_it(typed: str, found: str) -> None:
    assert a_day(typed, dt.date(2026, 12, 24)) == dt.date.fromisoformat(found)


@pytest.mark.parametrize("typed", ["", "soon", "31/1", "2/30", "Jan", "2027"])
def test_not_a_day(typed: str) -> None:
    with pytest.raises(ValueError, match="like Dec 24 or 2026-12-24"):
        a_day(typed, dt.date(2026, 12, 24))


def test_wording_helpers() -> None:
    assert dates(CHANGED, CHANGED) == "Nov 20" and dates(SINCE, CHANGED) == "Nov 2 to Nov 20"
    assert joined([]) == "" and joined(["a"]) == "a" and joined(["a", "b"]) == "a and b"
    assert sentence("pause it") == "Pause it." and sentence("") == ""


class TestVerdicts:
    def test_it_helped(self) -> None:
        cheaper = side(AFTER.start, 14, 126, 189.0, 7)
        found = told(record(look("helped", "price", after=cheaper, final=True)))
        assert (found.tone, found.verdict, found.do) == ("good", "It helped", "Keep it.")
        assert found.result == (
            "After it: 9 clicks a day for $13.50, so $1.50 a click. "
            "Before it: 10 clicks a day for $20, so $2 a click."
        )

    def test_not_worth_it_says_how_to_undo(self) -> None:
        found = told(record(look("worse", "leads")))
        assert (found.tone, found.verdict) == ("bad", "Not worth it")
        assert found.result == (
            "After it: 2 leads in 11 days for $440. Before it: 9 leads in 18 days for $360."
        )
        assert found.do == "Set the highest click price back to $5 with Ads Agent or in Google Ads."
        assert found.when == "Nov 20" and found.where == "Wraps"
        assert found.title == "Highest click price from $5 to $8"
        assert found.by == "by hand in Google Ads"
        assert found.line == "Nov 20 in 'Wraps', by hand in Google Ads"

    def test_after_a_few_days_it_is_only_so_far(self) -> None:
        early = side(AFTER.start, 5, 50, 200.0, 0)
        bad = told(record(look("worse", "price", after=early)))
        assert bad.verdict == "Doesn't look good so far"
        assert bad.do == (
            "Wait until Dec 5. If it costs you too much before that, "
            "set the highest click price back to $5 with Ads Agent or in Google Ads."
        )
        good = told(record(look("helped", "price", after=early)))
        assert (good.verdict, good.do) == (
            "Looks good so far",
            "Leave it like this. Next look: Dec 5.",
        )

    def test_nothing_to_undo_when_it_was_changed_again(self) -> None:
        again = record(look("worse", "price", final=True), changed_again=dt.date(2026, 11, 29))
        assert told(again).do == ("It was changed again on Nov 29, so there is nothing to undo.")

    def test_no_clear_difference(self) -> None:
        waiting = told(record(look("same")))
        assert (waiting.tone, waiting.verdict) == ("wait", "No clear difference yet")
        assert waiting.result == "The difference in leads and click price can be chance."
        assert waiting.do == (
            "Until Dec 5, leave the budget, click price, hours, places, keywords and pages of "
            "this campaign alone. Otherwise nobody can tell what worked. Next look: Dec 5."
        )
        done = told(record(look("same", final=True)))
        assert (done.tone, done.verdict) == ("none", "No clear difference")
        assert done.do == "Keep what costs less or is less work for you."

    def test_later_looks_need_no_quiet_days(self) -> None:
        later = record(look("same", again=dt.date(2026, 12, 19)))
        assert later.look
        later.look.starts = dt.date(2026, 11, 10)
        assert told(later).do == "Nothing for now. Next look: Dec 19."

    def test_too_early(self) -> None:
        none = told(record(look("early", after=None)))
        assert none.verdict == "Too early to tell" and none.result.startswith("No full day since")
        one = told(record(look("early", after=side(AFTER.start, 1, 9, 20.0, 0))))
        assert one.result.startswith("1 full day since then.")

    @pytest.mark.parametrize(
        ("because", "says"),
        [("new", "Something new"), ("start", "doesn't know"), ("off", "got no clicks after it")],
    )
    def test_can_not_be_compared(self, because: str, says: str) -> None:
        found = told(record(look("unknown", because, before=None, final=because != "new")))
        assert found.verdict == "Can't be compared" and says in found.result
        assert found.table is None

    def test_ad_texts_are_about_who_clicks(self) -> None:
        old, new = side(SINCE, 18, 180, 360.0, 9, 3600), side(AFTER.start, 11, 200, 400.0, 6, 2200)
        text = record(look("helped", "clicks", before=old, after=new), edit("ad"), size="soft")
        found = told(text)
        assert found.result == (
            "After it: 9.1 of 100 people who saw the ad clicked on it. "
            "Before it: 5 of 100 people who saw the ad clicked on it."
        )
        assert found.table and found.table.rows[0] == ["Of 100 who see it, click", "5", "9.1"]
        chance = told(record(look("same"), edit("ad"), size="soft"))
        assert chance.result == "The difference in how many people click can be chance."

    def test_the_numbers(self) -> None:
        table = told(record(look("worse", "leads"))).table
        assert table and table.columns == [
            "",
            "Before: Nov 2 to Nov 19",
            "After: Nov 21 to Dec 1",
        ]
        assert table.rows == [
            ["Leads", "9 in 18 days", "2 in 11 days"],
            ["Spent a day", "$20", "$40"],
            ["Clicks a day", "10", "10"],
            ["Price of a click", "$2", "$4"],
        ]


class TestUndo:
    @pytest.mark.parametrize(
        ("edits", "expected"),
        [
            ([edit("keywords", "added")], "Pause the added keywords in Google Ads."),
            ([edit("networks", "on")], "Switch the other websites off again in Google Ads."),
            ([edit("hours")], "Go back to the old ad hours in Google Ads."),
            ([edit("devices")], "Undo the rest in Google Ads."),
            ([edit()], "Set the highest click price back to what it was in Google Ads."),
            (
                [edit("budget", old=30.0, new=35.0), edit("budget", hour=11, old=35.0, new=40.0)],
                "Set the daily budget back to $30 with Ads Agent or in Google Ads.",
            ),
            (
                [edit("ad", "added"), edit("ad", "off"), edit(old=5.0, thing="Tesla", ref="4")],
                "Set the highest click price for 'Tesla' back to $5, pause the new ad and "
                "switch the old ad on again in Google Ads.",
            ),
        ],
    )
    def test_every_step_once(self, edits: list[Edit], expected: str) -> None:
        assert told(record(look("worse", "price", final=True), *edits)).do == expected


class TestTests:
    """A test of two versions that run at the same time."""

    def told(self, found: Look, **more: Any) -> LookedAt:
        new_half = edit("switch", "added", thing="Wraps [test]", by="")
        ends = dt.date(2026, 12, 20)
        return told(record(found, new_half, size="test", trial_id="8", ends=ends, **more))

    def test_while_it_runs(self) -> None:
        found = self.told(look("same"))
        assert found.title == "A test: 'Wraps [test]' against the original"
        assert (found.when, found.by) == ("Since Nov 20", "")
        assert found.line == "Since Nov 20 in 'Wraps'"
        assert found.do == (
            "It runs until Dec 20. Decide after that, and change nothing in only one half before."
        )
        assert found.table and found.table.columns == ["", "Original", "Test half"]

    @pytest.mark.parametrize(
        ("outcome", "verdict", "do"),
        [
            ("helped", "The test half does better", "Use the test's version for everyone"),
            ("worse", "The original does better", "Keep the original."),
            ("same", "No clear difference", "Both do the same for you."),
        ],
    )
    def test_after_the_end(self, outcome: str, verdict: str, do: str) -> None:
        found = self.told(look(outcome, "leads" if outcome != "same" else "", final=True))
        assert found.verdict == verdict and found.do.startswith(do)
        if outcome != "same":
            assert found.result.startswith("In the test half: 2 leads")
            assert "In the original: 9 leads" in found.result

    def test_a_change_in_one_half_is_reported(self) -> None:
        (note,) = self.told(look("same"), uneven=[edit(old=5.0, new=8.0)]).notes
        assert note == (
            "Changed in only one half since it started: Highest click price from $5 to $8. "
            "Do the same in the other half, or the test can't be trusted."
        )


class TestWhereToWait:
    def told(self, *records: Record) -> str:
        history = History(since=SINCE, today=TODAY, records=list(records))
        return where_to_wait(history, make_snapshot().campaigns)

    def test_nothing_to_wait_for(self) -> None:
        assert where_to_wait(None, []) == "" and self.told() == ""

    def test_after_a_change(self) -> None:
        assert self.told(earlier_change("2")) == (
            "Wait with other changes in 'PPF' until Dec 13, because something is still being "
            "compared there. You can block words at any time."
        )

    def test_a_test_is_named_once(self) -> None:
        test = running_test("1", "2")
        assert self.told(test) == (
            "Wait with other changes in 'Wraps - Search' until Dec 20, because something is "
            "still being compared there. You can block words at any time, in a test in both "
            "halves."
        )
        test.ends = None
        assert "in 'Wraps - Search' until its test ends, because" in self.told(test)

    def test_two_places(self) -> None:
        both = self.told(earlier_change("1"), earlier_change("2"))
        assert "in 'Wraps - Search' until Dec 13 and in 'PPF' until Dec 13, because" in both


class TestNotes:
    def test_several_changes_at_once(self) -> None:
        two = [edit("budget", old=1.0, new=2.0), edit(old=5.0, new=8.0)]
        found = told(record(look("worse", "price"), *two))
        assert found.notes == [
            "Several things changed at once, so nobody can say which one did it."
        ]
        assert found.title == "Daily budget from $1 to $2, and highest click price from $5 to $8"
        assert told(record(look("same"), *two)).notes == []  # nothing happened, nothing to say

    def test_more_than_two_are_counted(self) -> None:
        three = [edit("budget", old=1.0, new=2.0), edit("hours"), edit("ad", "added")]
        found = told(record(look("same"), *three))
        assert found.title == "Daily budget from $1 to $2, and 2 more changes"
        assert len(found.what) == 3

    @pytest.mark.parametrize(
        ("start", "noted"),
        [(dt.date(2026, 12, 14), True), (dt.date(2026, 12, 13), False), (TODAY, False)],
    )
    def test_the_holidays(self, start: dt.date, noted: bool) -> None:
        after = side(start, 11, 110, 220.0, 5)
        assert bool(told(record(look("same", after=after))).notes) == noted


class TestTheList:
    def test_no_history(self) -> None:
        assert looked_at(None, "USD") == []

    def test_small_changes_are_only_listed(self) -> None:
        blocked = edit("blocked", "added", thing="jobs")
        reasons = ["they look for a job", "Will it help?"]
        found = told(record(None, blocked, size="small", campaign="", reasons=reasons))
        assert (found.where, found.verdict, found.do) == ("The whole account", "", "")
        assert found.line.startswith("Nov 20 in the whole account, by")
        assert found.why == ["They look for a job.", "Will it help?"]

    def test_new_since_the_last_report(self) -> None:
        assert told(record(look("same")), previous=CHANGED).new
        assert not told(record(look("same")), previous=TODAY).new
        assert not told(record(look("same"))).new  # the first report: everything would be new

    def test_nothing_older_than_three_months(self) -> None:
        old = record(look("same"), last=TODAY - dt.timedelta(days=91))
        assert looked_at(History(since=SINCE, today=TODAY, records=[old]), "USD") == []
