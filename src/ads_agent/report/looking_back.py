"""What changed in the ads, and did it help? The memory's records in plain words.

The page, ``report.md``, ``ads-agent changes`` and the facts for the model all use these
sentences, so they can't disagree.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable
from typing import Literal

from pydantic import BaseModel, Field

from ads_agent.memory.edits import API, BIG, OURS, Edit, Kind, Op
from ads_agent.memory.history import LOOK_AGAIN, History, Look, Record, Side
from ads_agent.report.wording import Table, dates, day, joined, many, money, quoted, sentence
from ads_agent.snapshot.models import Campaign

SHOWN_DAYS = 90
NAMES_SHOWN = 3
FIRM_DAYS = LOOK_AGAIN[0]  # before that, a verdict is only "so far"
QUIET = "the budget, click price, hours, places, keywords and pages"

Tone = Literal["good", "bad", "wait", "none"]
Cash = Callable[[float], str]


class LookedAt(BaseModel):
    """One change, or a few close together."""

    id: str
    when: str
    where: str
    title: str
    what: list[str] = Field(description="Everything that changed; the title names the first")
    by: str = ""
    line: str = Field("", description="When, where and by whom, in one line")
    why: list[str] = Field(default_factory=list, description="The reasons noted at the time")
    new: bool = Field(False, description="Made since the report before this one")
    tone: Tone = "none"
    verdict: str = Field("", description="Empty for small changes, which are only listed")
    result: str = ""
    do: str = ""
    notes: list[str] = Field(default_factory=list)
    table: Table | None = None


def looked_at(history: History | None, currency: str) -> list[LookedAt]:
    """Newest first."""
    if history is None:
        return []
    writer = _Writer(history, lambda value: money(value, currency))
    oldest = history.today - dt.timedelta(days=SHOWN_DAYS)
    return [writer.write(record) for record in history.records if record.last >= oldest]


def where_to_wait(history: History | None, campaigns: list[Campaign]) -> str:
    """For the top of the advice, so that no advice contradicts a comparison that still runs."""
    if history is None:
        return ""
    places, tests = [], False
    for campaign in campaigns:
        test, until = history.test(campaign.id), history.busy_until(campaign.id)
        if test and campaign.id == test.trial_id:
            continue  # the original stands for both halves
        tests = tests or test is not None
        if until or test:
            places.append(f"in '{campaign.name}' until {day(until) if until else 'its test ends'}")
    if not places:
        return ""
    both = ", in a test in both halves" if tests else ""
    return (
        f"Wait with other changes {joined(places)}, because something is still being compared "
        f"there. You can block words at any time{both}."
    )


def until_a_day(history: History | None) -> list[str]:
    """The lines in ads that still have to go out one day, soonest first."""
    if history is None:
        return []
    days: dict[dt.date, dict[str, str]] = {}
    for ending in sorted(history.endings, key=lambda e: e.last_day):
        if ending.last_day >= history.today:
            days.setdefault(ending.last_day, {})[ending.line] = ending.after
    return [
        f"{quoted(lines)} {'shows' if len(lines) == 1 else 'show'} until {day(last)}. The first "
        f"report after that asks you to put {quoted(dict.fromkeys(lines.values()))} back."
        for last, lines in days.items()
    ]


def what_changed(edits: list[Edit], cash: Cash) -> list[str]:
    """'Daily budget from $20 to $25', '2 keywords added: 'a' and 'b'' ..."""
    groups: dict[tuple[object, ...], list[Edit]] = {}
    for edit in sorted(edits, key=lambda e: ORDER.index(e.kind)):
        key: tuple[object, ...] = (edit.kind,)
        if edit.kind in ("budget", "price"):
            key = (edit.kind, edit.ref)
        elif edit.kind == "extras":
            key = (edit.kind, _extra(edit), edit.op)
        elif edit.kind == "switch":
            key = (edit.kind, edit.ref, edit.op)
        elif edit.kind not in ("hours", "devices", "people", "bidding"):
            key = (edit.kind, edit.op)
        groups.setdefault(key, []).append(edit)
    return [_phrase(group, cash) for group in groups.values()]


def made_by(edits: Iterable[Edit]) -> str:
    return joined(list(dict.fromkeys(MADE_BY.get(e.by, ELSE_BY) for e in edits)))


# ------------------------------------------------------------------- words

ORDER: tuple[Kind, ...] = (
    "switch",
    "budget",
    "price",
    "bidding",
    "keywords",
    "page",
    "ad",
    "hours",
    "places",
    "networks",
    "devices",
    "extras",
    "blocked",
    "people",
    "other",
)
MADE_BY = {
    OURS: "with Ads Agent",
    API: "by a connected program",
    "GOOGLE_ADS_WEB_CLIENT": "by hand in Google Ads",
    "GOOGLE_ADS_EDITOR": "by hand in Google Ads Editor",
    "GOOGLE_ADS_MOBILE_APP": "by hand in the Google Ads app",
    "GOOGLE_ADS_RECOMMENDATIONS": "by accepting a suggestion from Google",
    "GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION": "by Google itself",
    "GOOGLE_ADS_AUTOMATED_RULE": "by a rule in Google Ads",
    "GOOGLE_ADS_SCRIPTS": "by a script in Google Ads",
    "GOOGLE_ADS_BULK_UPLOAD": "by an upload to Google Ads",
}
ELSE_BY = "by Google or another program"
AIMS = {
    "targetSpend": "as many clicks as possible",
    "maximizeConversions": "as many leads as possible",
    "targetCpa": "leads at a price you set",
    "targetImpressionShare": "a place at the top",
    "manualCpc": "the click prices you set",
}
NETWORKS = {
    "targetSearchNetwork": "Search partners",
    "targetPartnerSearchNetwork": "Search partners",
    "targetContentNetwork": "Other websites (Display Network)",
}
EXTRAS = {
    "AD_IMAGE": "photo",
    "BUSINESS_LOGO": "logo",
    "BUSINESS_NAME": "business name",
    "CALL": "phone number",
    "CALLOUT": "callout",
    "PRICE": "price list",
    "PROMOTION": "offer",
    "SITELINK": "extra link",
    "STRUCTURED_SNIPPET": "list of services",
}
DONE: dict[Op, str] = {
    "added": "added",
    "removed": "removed",
    "on": "switched on",
    "off": "paused",
    "changed": "changed",
}
UNDO: dict[tuple[Kind, Op], str] = {
    ("switch", "added"): "pause it",
    ("switch", "on"): "pause it again",
    ("switch", "off"): "switch it on again",
    ("bidding", "changed"): "go back to the old way of bidding",
    ("keywords", "added"): "pause the added keywords",
    ("keywords", "on"): "pause the keywords again",
    ("keywords", "off"): "switch the paused keywords on again",
    ("keywords", "removed"): "add the removed keywords again",
    ("page", "changed"): "go back to the old page",
    ("ad", "added"): "pause the new ad",
    ("ad", "off"): "switch the old ad on again",
    ("ad", "changed"): "go back to the old text",
    ("networks", "on"): "switch the other websites off again",
    ("networks", "off"): "switch the other websites on again",
    ("extras", "added"): "take off what was added",
}
UNDO_KIND: dict[Kind, str] = {
    "hours": "go back to the old ad hours",
    "places": "go back to the old places",
}


def _phrase(edits: list[Edit], cash: Cash) -> str:
    kind, op, thing = edits[0].kind, edits[0].op, edits[0].thing
    count = len({e.ref or e.thing or e.id for e in edits})
    names = list(dict.fromkeys(e.thing for e in edits if e.thing))
    if kind in ("budget", "price"):
        what = "Daily budget" if kind == "budget" else "Highest click price"
        return (f"{what} for '{thing}'" if thing else what) + _from_to(edits, cash)
    if kind == "switch" and thing:
        return f"New ad group '{thing}'" if op == "added" else f"Ad group '{thing}' {DONE[op]}"
    if kind == "switch":
        return "New campaign" if op == "added" else f"Campaign {DONE[op]}"
    if kind == "keywords":
        return f"{many(count, 'keyword')} {DONE[op]}{_listed(names)}"
    if kind == "blocked":
        done = {"added": "blocked", "removed": "no longer blocked"}.get(op, DONE[op])
        return f"{many(count, 'word')} {done}{_listed(names)}"
    if kind == "ad":
        if op == "added":
            return many(count, "new ad")
        return f"Text of {many(count, 'ad')} changed" if op == "changed" else _done(count, kind, op)
    if kind == "page":
        return f"New page behind {many(count, 'ad or keyword', 'ads or keywords')}"
    if kind == "extras":
        return _done(count, _extra(edits[0]), op)
    if kind == "places":
        return _done(count, "place", op)
    if kind == "networks":
        return f"{NETWORKS.get(thing, 'Another network')} switched {op}"
    if kind == "bidding":
        aim = AIMS.get(edits[-1].thing)
        return f"Google now aims for {aim}" if aim else "The way Google bids changed"
    left_out = [n for n in dict.fromkeys(e.thing for e in edits if e.op == "off") if n]
    if kind == "people" and left_out:
        return f"No more ads for {joined(left_out)}"
    return {
        "hours": "Ad hours changed",
        "devices": "Bids for phones, computers or tablets changed",
        "people": "Age, gender or audience groups changed",
    }.get(kind, "Another setting changed")


def _done(count: int, one: str, op: Op) -> str:
    more = "lists of services" if one == "list of services" else None
    return f"{many(count, one, more)} {DONE[op]}"


def _extra(edit: Edit) -> str:
    return EXTRAS.get(edit.thing, "extra")


def _listed(names: list[str]) -> str:
    left = len(names) - NAMES_SHOWN
    if left > 1:
        return ": " + ", ".join(f"'{n}'" for n in names[:NAMES_SHOWN]) + f" and {left} more"
    return f": {quoted(names)}" if names else ""


def _from_to(edits: list[Edit], cash: Cash) -> str:
    old, new = edits[0].old, edits[-1].new
    if old is None:
        return f" set to {cash(new)}" if new is not None else " changed"
    if new is None:
        return f" taken off (it was {cash(old)})"
    return (
        f" from {cash(old)} to {cash(new)}" if old != new else f" changed and back at {cash(new)}"
    )


# ----------------------------------------------------------------- records


class _Writer:
    def __init__(self, history: History, cash: Cash) -> None:
        self.history = history
        self.cash = cash

    def write(self, record: Record) -> LookedAt:
        what = what_changed(record.edits, self.cash)
        test = record.size == "test"
        if test:
            what = [f"A test: '{record.edits[0].thing}' against the original"]
        previous = self.history.previous
        when = ("Since " if test else "") + dates(record.first, record.last)
        by = "" if test else made_by(record.edits)
        place = f"in '{record.campaign}'" if record.campaign else "in the whole account"
        written = LookedAt(
            id=record.id,
            when=when,
            where=record.campaign or "The whole account",
            title=_title(what),
            what=what,
            by=by,
            line=", ".join(filter(None, [f"{when} {place}", by])),
            why=[sentence(reason) for reason in record.reasons],
            new=bool(previous and not test and record.last >= previous),
        )
        if record.look:
            self._add_look(written, record, record.look)
        return written

    def _add_look(self, written: LookedAt, record: Record, look: Look) -> None:
        firm = look.final or (look.after is not None and look.after.days >= FIRM_DAYS)
        test = record.size == "test"
        written.tone = {"helped": "good", "worse": "bad"}.get(  # type: ignore[assignment]
            look.outcome, "none" if look.final else "wait"
        )
        written.verdict = _verdict(look, firm=firm, test=test)
        written.result = self._result(look, test=test, soft=record.size == "soft")
        written.do = (
            self._advice_for_test(record, look) if test else self._advice(record, look, firm)
        )
        written.notes = self._notes(record, look)
        if look.before and look.after and look.before.total.clicks and look.after.total.clicks:
            written.table = self._table(look.before, look.after, test, record.size == "soft")

    # ----------------------------------------------------------- sentences

    def _result(self, look: Look, *, test: bool, soft: bool) -> str:
        if look.outcome == "early":
            days = look.after.days if look.after else 0
            since = many(days, "full day") if days else "No full day"
            return f"{since} since then. It takes about a week to say anything."
        if look.outcome == "unknown":
            return {
                "new": "Something new has no days before it to compare with.",
                "off": "The ads got no clicks after it, so there is nothing to compare.",
            }.get(look.because, "Ads Agent doesn't know enough days before it to compare.")
        if look.outcome == "same":
            what = "how many people click" if soft else "leads and click price"
            return f"The difference in {what} can be chance."
        assert look.before and look.after
        # "After it", not "now": the days that were compared can be long over.
        first, second = (
            ("In the test half", "In the original") if test else ("After it", "Before it")
        )
        say = {"leads": self._leads, "clicks": _who_clicked}.get(look.because, self._clicks)
        return f"{first}: {say(look.after)}. {second}: {say(look.before)}."

    def _advice(self, record: Record, look: Look, firm: bool) -> str:
        if look.outcome == "worse":
            if record.changed_again:
                again = day(record.changed_again)
                return f"It was changed again on {again}, so there is nothing to undo."
            undo = f"{_undo(record.edits, self.cash)} {_where(record.edits)}"
            if firm or not look.again:
                return sentence(undo)
            return f"Wait until {day(look.again)}. If it costs you too much before that, {undo}."
        if look.outcome == "helped" and firm:
            return "Keep it."
        if look.outcome == "same" and look.final:
            return "Keep what costs less or is less work for you."
        if look.again is None:
            return ""
        quiet = record.quiet_until()
        what = "Leave it like this." if look.outcome == "helped" else "Nothing for now."
        if quiet and quiet > self.history.today:
            what = (
                f"Until {day(quiet)}, leave {QUIET} of this campaign alone. Otherwise nobody "
                "can tell what worked."
            )
        return f"{what} Next look: {day(look.again)}."

    def _advice_for_test(self, record: Record, look: Look) -> str:
        if not look.final:
            until = f"It runs until {day(record.ends)}. " if record.ends else ""
            return f"{until}Decide after that, and change nothing in only one half before."
        return {
            "helped": "Use the test's version for everyone: apply it in Google Ads under "
            "'Experiments'.",
            "worse": "Keep the original.",
        }.get(look.outcome, "Both do the same for you. Keep the one that is less work.")

    def _notes(self, record: Record, look: Look) -> list[str]:
        notes = []
        if record.uneven:
            notes.append(
                "Changed in only one half since it started: "
                f"{joined(what_changed(record.uneven, self.cash))}. Do the same in the other "
                "half, or the test can't be trusted."
            )
        kinds = {e.kind for e in record.edits if e.kind in BIG}
        if look.outcome in ("helped", "worse") and len(kinds) > 1:
            notes.append("Several things changed at once, so nobody can say which one did it.")
        sides = [s for s in (look.before, look.after) if s]
        if record.size != "test" and look.outcome != "unknown" and any(_holidays(s) for s in sides):
            notes.append("Christmas and New Year are in these days, so compare with care.")
        return notes

    def _table(self, old: Side, new: Side, test: bool, soft: bool) -> Table:
        columns = (
            ["", "Original", "Test half"]
            if test
            else ["", f"Before: {dates(old.start, old.end)}", f"After: {dates(new.start, new.end)}"]
        )
        rows = [
            ["Leads", *(f"{s.total.conversions:g} in {many(s.days, 'day')}" for s in (old, new))],
            ["Spent a day", *(self._spent(s) for s in (old, new))],
            ["Clicks a day", *(_a_day(s.total.clicks, s) for s in (old, new))],
            ["Price of a click", *(self._click(s) for s in (old, new))],
        ]
        if soft:
            rows.insert(0, ["Of 100 who see it, click", *(_of_100(s) for s in (old, new))])
        return Table(label="The numbers", columns=columns, rows=rows)

    def _leads(self, side: Side) -> str:
        cost = self.cash(round(side.total.cost))
        return f"{many(side.total.conversions, 'lead')} in {many(side.days, 'day')} for {cost}"

    def _clicks(self, side: Side) -> str:
        clicks = many(round(side.total.clicks / side.days, 1), "click")
        return f"{clicks} a day for {self._spent(side)}, so {self._click(side)} a click"

    def _spent(self, side: Side) -> str:
        return self.cash(round(side.total.cost / side.days, 2))

    def _click(self, side: Side) -> str:
        return self.cash(round(side.total.cost / side.total.clicks, 2))


def _title(what: list[str]) -> str:
    if len(what) == 2:
        return f"{what[0]}, and {what[1][:1].lower()}{what[1][1:]}"
    more = len(what) - 1
    return what[0] + (f", and {more} more changes" if more > 0 else "")


def _verdict(look: Look, *, firm: bool, test: bool) -> str:
    if look.outcome == "early":
        return "Too early to tell"
    if look.outcome == "unknown":
        return "Can't be compared"
    if look.outcome == "same":
        return "No clear difference" + ("" if look.final else " yet")
    better = look.outcome == "helped"
    if test:
        return ("The test half" if better else "The original") + " does better"
    if firm:
        return "It helped" if better else "Not worth it"
    return "Looks good so far" if better else "Doesn't look good so far"


def _undo(edits: list[Edit], cash: Cash) -> str:
    steps: list[str] = []
    for edit in sorted(edits, key=lambda e: ORDER.index(e.kind)):
        if edit.kind in ("budget", "price"):
            what = "daily budget" if edit.kind == "budget" else "highest click price"
            what += f" for '{edit.thing}'" if edit.thing else ""
            if any(what in step for step in steps):
                continue  # only the oldest value counts
            back = f"back to {cash(edit.old)}" if edit.old is not None else "back to what it was"
            steps.append(f"set the {what} {back}")
        else:
            steps.append(
                UNDO.get((edit.kind, edit.op)) or UNDO_KIND.get(edit.kind, "undo the rest")
            )
    return joined(list(dict.fromkeys(steps)))


def _where(edits: list[Edit]) -> str:
    """``ads-agent edit`` sets the budget and the click price limit of a campaign."""
    here = all(e.kind in ("budget", "price") and not e.thing and e.old is not None for e in edits)
    return "with Ads Agent or in Google Ads" if here else "in Google Ads"


def _who_clicked(side: Side) -> str:
    return f"{_of_100(side)} of 100 people who saw the ad clicked on it"


def _of_100(side: Side) -> str:
    shown = side.total.impressions
    return f"{100 * side.total.clicks / shown:.1f}".removesuffix(".0") if shown else "–"


def _a_day(count: float, side: Side) -> str:
    return f"{count / side.days:.1f}".removesuffix(".0")


def _holidays(side: Side) -> bool:
    """People search less, and shops are closed, from Dec 24 to Jan 1."""
    dates_in = (side.start + dt.timedelta(days=n) for n in range(side.days))
    return any((d.month, d.day) >= (12, 24) or (d.month, d.day) == (1, 1) for d in dates_in)
