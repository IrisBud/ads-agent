"""Group the changes, compare the days before and after, and say when to look again.

How it compares, in short:

- Changes that decide who sees the ads or what a click costs ("big") are compared by leads and
  money, new ad texts and photos ("soft") by how many people click. The rest is only listed.
- The days between two big changes belong to both: "after" for the first, "before" for the
  second. Big changes with fewer than four full days between them become one record, because
  nobody can tell their effects apart.
- A test splits the visitors in halves that run at the same time, so there the two halves are
  compared with each other.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from ads_agent.memory.edits import BIG, COPY, SOFT, Edit
from ads_agent.memory.endings import Ending
from ads_agent.memory.verdict import JudgedBy, judge
from ads_agent.snapshot.models import CampaignRef, Day, Metrics, Snapshot

MIN_DAYS = 4  # full days on each side; fewer say nothing
LOOK_AGAIN = (7, 14, 28)  # after this many full days
WATCH_DAYS = 14  # one big change at a time, for this long
EVENING, MORNING = 18, 6  # a change this late leaves its day "before", one this early "after"
FAR = "2030"  # Google writes "never ends" as a date far away

Size = Literal["big", "soft", "small", "test"]


class Side(BaseModel):
    start: dt.date
    end: dt.date
    total: Metrics

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


class Look(BaseModel):
    """What the numbers say about one record."""

    outcome: Literal["helped", "worse", "same", "early", "unknown"]
    because: Literal["leads", "price", "clicks", "new", "start", "off", ""] = ""
    before: Side | None = Field(None, description="In a test: the original half")
    after: Side | None = Field(None, description="In a test: the new half")
    starts: dt.date = Field(description="First full day after the change")
    final: bool = Field(False, description="No more days will be added")
    again: dt.date | None = Field(None, description="When the next look is worth it")


class Record(BaseModel):
    """What was changed in one campaign on one day (or days close together), and its look."""

    id: str
    size: Size
    campaign_id: str | None = Field(None, description="None: in no campaign in particular")
    campaign: str = ""
    first: dt.date
    last: dt.date
    edits: list[Edit]
    changed_again: dt.date | None = Field(None, description="When the same thing changed next")
    reasons: list[str] = Field(default_factory=list, description="Why, as far as it is known")
    look: Look | None = None
    trial_id: str | None = Field(None, description="In a test: the campaign with the new half")
    ends: dt.date | None = Field(None, description="In a test: its last day")
    uneven: list[Edit] = Field(default_factory=list, description="Changed in one half only")

    def quiet_until(self) -> dt.date | None:
        """From this day on another big change no longer disturbs the comparison."""
        if self.size != "big" or self.look is None or self.look.final:
            return None
        waiting = self.look.outcome in ("early", "same") or self.look.because == "new"
        return self.look.starts + dt.timedelta(days=WATCH_DAYS) if waiting else None


class History(BaseModel):
    since: dt.date = Field(description="Every change from this day on is known")
    today: dt.date
    previous: dt.date | None = Field(None, description="Day of the report before this one")
    records: list[Record] = Field(default_factory=list, description="Newest first")
    endings: list[Ending] = Field(default_factory=list, description="Lines that show until a day")

    def watched(self, campaign_id: str | None) -> Record | None:
        """The big change that still needs quiet days in this campaign, if any.

        A second change on the same day is still the same round, so it doesn't count.
        """
        test = self.test(campaign_id)
        family = test.campaign_id if test else campaign_id
        for record in self.records:
            until = record.quiet_until()
            if record.campaign_id == family and until and record.last < self.today < until:
                return record
        return None

    def test(self, campaign_id: str | None) -> Record | None:
        """The test running in this campaign, asked for either half."""
        for record in self.records:
            running = record.size == "test" and record.look and not record.look.final
            if running and campaign_id in (record.campaign_id, record.trial_id):
                return record
        return None

    def busy_until(self, campaign_id: str | None) -> dt.date | None:
        """A big change in this campaign before that day would spoil a comparison."""
        test, earlier = self.test(campaign_id), self.watched(campaign_id)
        ends = [test.ends if test else None, earlier.quiet_until() if earlier else None]
        return max((day for day in ends if day), default=None)

    def other_half(self, campaign_id: str | None) -> str | None:
        test = self.test(campaign_id)
        if test is None:
            return None
        return test.trial_id if campaign_id == test.campaign_id else test.campaign_id


def look_back(
    snapshot: Snapshot,
    edits: list[Edit],
    *,
    since: dt.date,
    today: dt.date | None = None,
    settled: dict[str, Look] | None = None,
) -> History:
    """``edits``: every known change, oldest first. ``settled``: looks that stay as they are."""
    today = today or snapshot.current.end + dt.timedelta(days=1)
    return _Looker(snapshot, since, today, settled or {}).run(edits)


@dataclass(eq=False)
class _Round:
    """Changes too close together to tell apart."""

    edits: list[Edit]
    size: Size = "big"
    also: list[Edit] = field(default_factory=list)  # soft changes next to a big one

    @property
    def last_before(self) -> dt.date:
        at = self.edits[0].at
        return at.date() if at.hour >= EVENING else at.date() - dt.timedelta(days=1)

    @property
    def first_after(self) -> dt.date:
        at = self.edits[-1].at
        return at.date() if at.hour < MORNING else _next_day(at.date())

    def days_until(self, other: _Round) -> int:
        """Full days between this round and a later one."""
        return (other.last_before - self.first_after).days + 1


class _Looker:
    def __init__(
        self, snapshot: Snapshot, since: dt.date, today: dt.date, settled: dict[str, Look]
    ) -> None:
        self.until = snapshot.current.end  # the last day with all its numbers
        self.since, self.today = since, today
        self.settled = settled
        self.numbers = _Numbers(snapshot.days)
        self.names = {c.id: c.name for c in snapshot.campaigns}
        self.names |= {c.id: c.name for c in snapshot.every_campaign}
        self.tests = [c for c in snapshot.every_campaign if c.base_id]
        self.bases = {c.id: c.base_id for c in self.tests}
        self.twins = _twin_groups(snapshot)

    def run(self, edits: list[Edit]) -> History:
        families: dict[str | None, list[Edit]] = {}
        for edit in _without_setup(edits):
            if edit.campaign_id in self.bases and edit.kind == "switch" and not edit.ref:
                continue  # the start or end of a test: it has its own record
            family = self.bases.get(edit.campaign_id or "", edit.campaign_id)
            families.setdefault(family, []).append(edit)
        records = [r for family, own in families.items() for r in self._family(family, own)]
        records += [r for trial in self.tests if (r := self._test(trial, edits))]
        records.sort(key=lambda r: (r.last, r.first, r.id), reverse=True)
        return History(since=self.since, today=self.today, records=records)

    # -------------------------------------------------------- one campaign

    def _family(self, campaign_id: str | None, edits: list[Edit]) -> Iterable[Record]:
        """The records of one campaign, together with the other half of a test in it."""
        in_a_campaign = [e for e in edits if campaign_id is not None]
        big = _rounds([e for e in in_a_campaign if e.kind in BIG], "big")
        everything = list(big)
        for soft in _rounds([e for e in in_a_campaign if e.kind in SOFT], "soft"):
            near = min(big, key=lambda one: _apart(one, soft), default=None)
            if near and _apart(near, soft) < MIN_DAYS:
                near.also += soft.edits
            else:
                everything.append(soft)
        everything.sort(key=lambda one: one.edits[0].at)
        for one in everything:
            record = self._record(campaign_id, one, big if one.size == "big" else everything)
            record.changed_again = _changed_again(one.edits, edits)
            yield record
        small = [e for e in edits if campaign_id is None or e.kind not in BIG | SOFT]
        for day in sorted({e.at.date() for e in small}):
            yield self._describe(campaign_id, "small", [e for e in small if e.at.date() == day])

    def _record(self, campaign_id: str | None, one: _Round, around: list[_Round]) -> Record:
        record = self._describe(campaign_id, one.size, one.edits, one.also)
        place = around.index(one)
        before = around[place - 1] if place else None
        after = around[place + 1] if place + 1 < len(around) else None
        known = self.settled.get(record.id)
        record.look = known or self._look(record, one, before, after)
        return record

    def _describe(
        self,
        campaign_id: str | None,
        size: Size,
        edits: list[Edit],
        also: list[Edit] | None = None,
    ) -> Record:
        first, last = edits[0].at.date(), edits[-1].at.date()
        return Record(
            id=f"{campaign_id or 'account'}-{first}-{size}",
            size=size,
            campaign_id=campaign_id,
            campaign=self.names.get(campaign_id or "", ""),
            first=first,
            last=last,
            edits=_once([*edits, *(also or [])], campaign_id),
        )

    def _look(
        self, record: Record, one: _Round, before: _Round | None, after: _Round | None
    ) -> Look:
        starts = one.first_after
        if record.first < self.since:  # from before a time Ads Agent doesn't know
            return Look(outcome="unknown", because="start", starts=starts, final=True)
        by: JudgedBy = "money" if record.size == "big" else "clicks"
        scope = self._scope(record.campaign_id, one)
        begin = max(
            before.first_after if before else self.since,
            one.last_before - dt.timedelta(days=LOOK_AGAIN[-1] - 1),
            self.numbers.first_day(scope) or starts,
        )
        end = min(
            after.last_before if after else self.until,
            starts + dt.timedelta(days=LOOK_AGAIN[-1] - 1),
            self.until,
        )
        old, new = self._side(scope, begin, one.last_before), self._side(scope, starts, end)
        look = Look(outcome="early", before=old, after=new, starts=starts)
        days = new.days if new else 0
        if old is None or old.days < MIN_DAYS or not old.total.clicks:
            is_new = any(e.kind == "switch" and e.op in ("added", "on") for e in _wide(one.edits))
            look.outcome, look.because = "unknown", "new" if is_new else "start"
        elif new and days >= MIN_DAYS and not new.total.clicks:
            look.outcome, look.because = "unknown", "off"
        elif new and days >= MIN_DAYS:
            self._judge(look, (scope, old), (scope, new), by)
        closed = after is not None or days >= LOOK_AGAIN[-1] or look.because in ("start", "off")
        look.final = closed or (days >= WATCH_DAYS and look.outcome != "same")
        look.again = None if look.final else self._again(starts)
        return look

    def _judge(
        self, look: Look, one: tuple[_Scope, Side], other: tuple[_Scope, Side], by: JudgedBy
    ) -> None:
        old, new = (self.numbers.between(scope, s.start, s.end) for scope, s in (one, other))
        verdict = judge(old, new, by)
        look.outcome, look.because = verdict.outcome, verdict.because

    def _scope(self, campaign_id: str | None, one: _Round) -> _Scope:
        """An ad in one ad group is judged by that ad group, anything wider by the campaign."""
        groups = {e.ad_group_id or "" for e in one.edits}
        if one.size == "soft" and "" not in groups:
            both = {twin for group in groups for twin in self.twins.get(group, {group})}
            if self.numbers.first_day(frozenset(both)):
                return frozenset(both)
        halves = {trial for trial, base in self.bases.items() if base == campaign_id}
        return frozenset({campaign_id or ""} | halves)

    def _side(self, scope: _Scope, start: dt.date, end: dt.date) -> Side | None:
        if end < start:
            return None
        total = sum(self.numbers.between(scope, start, end), Metrics())
        return Side(start=start, end=end, total=total)

    def _again(self, starts: dt.date) -> dt.date | None:
        looks = (starts + dt.timedelta(days=days) for days in LOOK_AGAIN)
        return next((day for day in looks if day > self.today), None)

    # -------------------------------------------------------------- a test

    def _test(self, trial: CampaignRef, edits: list[Edit]) -> Record | None:
        base, new = frozenset({trial.base_id or ""}), frozenset({trial.id})
        starts = _first_full_day(trial.starts) or self.numbers.first_day(new)
        ends = _date(trial.ends[:10]) if trial.ends < FAR else None
        over = ends is not None and ends <= self.until
        ran = self.numbers.first_day(base) and self.numbers.first_day(new)
        if starts is None or (over and not ran):
            return None  # it never ran, or so long ago that Ads Agent has no numbers for it
        until = ends if ends and over else self.until
        one, other = self._side(base, starts, until), self._side(new, starts, until)
        look = Look(outcome="early", before=one, after=other, starts=starts, final=over)
        if not over:
            look.again = _next_day(ends) if ends else self._again(starts)
        if one and other and one.days >= MIN_DAYS and one.total.clicks and other.total.clicks:
            self._judge(look, (base, one), (new, other), "money")
        begins = dt.datetime.combine(starts, dt.time())
        start = Edit(id=trial.id, at=begins, by="", kind="switch", op="added", thing=trial.name)
        record = self._describe(trial.base_id, "test", [start])
        record.id = f"{trial.id}-test"
        record.look, record.trial_id, record.ends = look, trial.id, ends
        record.uneven = [] if over else _uneven(edits, trial, begins)
        return record


_Scope = frozenset[str]  # the campaigns, or the ad groups, whose numbers count


class _Numbers:
    """The daily numbers, with a zero for every day without a showing."""

    def __init__(self, days: list[Day]) -> None:
        self._days: dict[tuple[str, dt.date], Metrics] = {}
        self._first: dict[str, dt.date] = {}
        for day in days:
            key = day.ad_group_id or day.campaign_id
            self._days[key, day.date] = day.numbers
            self._first[key] = min(day.date, self._first.get(key, day.date))

    def first_day(self, scope: _Scope) -> dt.date | None:
        return min((self._first[i] for i in scope if i in self._first), default=None)

    def between(self, scope: _Scope, start: dt.date, end: dt.date) -> list[Metrics]:
        dates = (start + dt.timedelta(days=n) for n in range((end - start).days + 1))
        nothing = Metrics()
        return [sum((self._days.get((i, d), nothing) for i in scope), nothing) for d in dates]


# ------------------------------------------------------------------ helpers


def _rounds(edits: list[Edit], size: Size) -> list[_Round]:
    rounds: list[_Round] = []
    for edit in edits:
        if rounds and rounds[-1].days_until(_Round([edit])) < MIN_DAYS:
            rounds[-1].edits.append(edit)
        else:
            rounds.append(_Round([edit], size))
    return rounds


def _apart(one: _Round, other: _Round) -> int:
    """Full days between two rounds, whichever comes first; below 1 when they overlap."""
    return max(one.days_until(other), other.days_until(one))


def _wide(edits: list[Edit]) -> list[Edit]:
    """Changes to the campaign itself, not to something in it."""
    return [e for e in edits if not e.ref]


def _changed_again(edits: list[Edit], later: list[Edit]) -> dt.date | None:
    keys = {e.key() for e in edits}
    after = (e.at.date() for e in later if e.at > edits[-1].at and e.key() in keys)
    return min(after, default=None)


def _once(edits: list[Edit], campaign_id: str | None) -> list[Edit]:
    """What was changed in both halves of a test is listed once."""
    own = {e.key() for e in edits if e.campaign_id == campaign_id}
    kept = [e for e in edits if e.campaign_id == campaign_id or e.key() not in own]
    return sorted(kept, key=lambda e: e.at)


def _without_setup(edits: list[Edit]) -> list[Edit]:
    """A new campaign or ad group comes with many entries on its first day: keep only one."""
    created = {
        (e.ref or e.campaign_id, e.at.date())
        for e in edits
        if e.kind == "switch" and e.op == "added"
    }

    def is_setup(e: Edit) -> bool:
        new_campaign = (e.campaign_id, e.at.date()) in created
        new_group = (e.ad_group_id, e.at.date()) in created
        itself = e.kind == "switch" and e.op == "added" and not (e.ref and new_campaign)
        return (new_campaign or new_group) and not itself

    return [e for e in edits if not is_setup(e)]


def _uneven(edits: list[Edit], trial: CampaignRef, starts: dt.datetime) -> list[Edit]:
    """What was changed in only one half since Google made the copy for the test.

    The halves share one budget, so a new budget is the same for both.
    """
    copied = max(
        (e.at for e in edits if e.campaign_id == trial.id and e.by == COPY), default=starts
    )

    def newest(campaign_id: str | None) -> dict[tuple[str, str], Edit]:
        return {
            e.key(): e
            for e in edits
            if e.at > copied and e.kind != "budget" and (e.both or e.campaign_id == campaign_id)
        }

    one, other = newest(trial.base_id), newest(trial.id)
    found = []
    for key in one.keys() | other.keys():
        a, b = one.get(key), other.get(key)
        if a is None or b is None or (a.op, a.new) != (b.op, b.new):
            found.append(a or b)
    return sorted((e for e in found if e), key=lambda e: e.at)


def _twin_groups(snapshot: Snapshot) -> dict[str, set[str]]:
    """Both halves of a test show the same ads, each in its own copy of the ad group."""
    by_ad: dict[str, set[str]] = {}
    for ad in snapshot.ad_urls:
        by_ad.setdefault(ad.ad_id, set()).add(ad.ad_group_id)
    twins: dict[str, set[str]] = {}
    for groups in by_ad.values():
        for group in groups:
            twins.setdefault(group, set()).update(groups)
    return twins


def _date(text: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return None


def _first_full_day(text: str) -> dt.date | None:
    """'2026-12-08 00:00:00' -> Dec 8, '2026-12-08 14:30:00' -> Dec 9."""
    day = _date(text[:10])
    return day if day is None or text.endswith("00:00:00") else _next_day(day)


def _next_day(day: dt.date) -> dt.date:
    return day + dt.timedelta(days=1)
