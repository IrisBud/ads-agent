"""Bring old lines back into the ads once the last day of a new line is over.

They join the plan as the owner's own changes, because the owner set the day. Each one still
waits for a yes, like every change.
"""

from __future__ import annotations

import datetime as dt

from ads_agent.changes.actions.change_ad_text import ad_ids, copies_in_test
from ads_agent.changes.models import Change, NewLine, next_id
from ads_agent.changes.policy import FINAL_STATUSES
from ads_agent.memory.endings import Ending, find
from ads_agent.memory.history import History
from ads_agent.report.wording import day, quoted
from ads_agent.snapshot.models import Snapshot

PREFIX = "back"


def with_put_back(plan: list[Change], snapshot: Snapshot, history: History | None) -> list[Change]:
    """The plan's changes with the ones that bring a line back.

    Open ones from before are made anew: the line may have got another last day since, or none.
    """
    kept = [c for c in plan if not c.id.startswith(f"{PREFIX}-") or c.status in FINAL_STATUSES]
    return kept + put_back(snapshot, history, kept)


def put_back(snapshot: Snapshot, history: History | None, plan: list[Change]) -> list[Change]:
    """One change for each ad that still has an ended line and isn't in the plan yet."""
    over: dict[str, list[Ending]] = {}
    for ending in history.endings if history else []:
        if history and ending.last_day < history.today:
            over.setdefault(ending.ad_id, []).append(ending)
    found: list[Change] = []
    covered: set[str] = set()  # the copy in a test gets its line together with the original
    for ad in snapshot.ads():
        ended = [e for e in over.get(ad.ad_id, []) if e.line in ad.texts]
        if not ended or ad.ad_id in covered:
            continue
        lines = [NewLine(old=e.line, new=e.after) for e in ended]
        change = Change(
            id=next_id(PREFIX, [*plan, *found]),
            action="change_ad_text",
            source="owner",
            reason=f"{quoted(e.line for e in ended)} was only for the time until "
            f"{day(max(e.last_day for e in ended))}.",
            ad_id=ad.ad_id,
            lines=lines,
        )
        covered |= {copy.ad_id for copy in copies_in_test(ad, lines, snapshot, history)}
        if change.key() not in {known.key() for known in plan}:
            found.append(change)
    return found


def replaced(change: Change) -> list[tuple[str, str]]:
    """The ads and the lines this change takes out of them."""
    return [(ad_id, line.old) for ad_id in ad_ids(change) for line in change.lines]


def endings_of(change: Change, history: History | None) -> list[Ending]:
    """What to remember once this change is made.

    A line that replaces one with a last day of its own leads back to the same old line.
    """
    if not change.lines or not change.end_date:
        return []
    last_day = dt.date.fromisoformat(change.end_date)
    known = history.endings if history else []
    found = []
    for ad_id in ad_ids(change):
        for line in change.lines:
            earlier = find(known, ad_id, line.old)
            after = earlier.after if earlier else line.old
            found.append(Ending(ad_id=ad_id, line=line.new, after=after, last_day=last_day))
    return found
