"""The policy check: code decides whether a change may be sent. The model never does.

It runs when a plan is made and again right before anything is applied, so a plan
edited by hand, or an account that changed since, can't slip past it.

The model is stopped by every rule. The owner is stopped where Google would refuse or where it
is surely a mistake; for a bad moment or a lot more money they are told first (``caution``) or
asked twice (``ask_again``), and then it is their decision.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from ads_agent.analysis.checks.search_terms import blocks
from ads_agent.changes.actions import ACTIONS, PolicyContext
from ads_agent.changes.models import Change
from ads_agent.memory.edits import BIG, SOFT, Kind
from ads_agent.memory.history import History
from ads_agent.shop import looks_like
from ads_agent.snapshot.models import NegativeKeyword, Snapshot

FINAL_STATUSES = ("applied", "skipped")
# When does an AI block a list instead of reading it? In the exam (folder ``exam/``) careful
# answers blocked up to two thirds of a list, careless ones all of it, and only one stopped at three
# quarters. A lower limit would catch that one, too. But where ads show for everything, three
# quarters of a list can really be junk, and that owner needs the help most.
NEARLY_ALL = 0.9
A_LIST = 5  # a shorter one can well be all junk


def review(change: Change, ctx: PolicyContext, customer_id: str) -> str | None:
    """Why this change must not be sent, or None if it may be."""
    change.caution = change.ask_again = None
    action = ACTIONS.get(change.action)
    if action is None:
        return f"unknown action '{change.action}'"

    missing = [f for f in action.required if getattr(change, f) in (None, "")]
    if missing:
        return f"missing {', '.join(missing)}"

    if change.source == "model":
        if not action.model_may_propose:
            return f"'{change.action}' can only come from the owner"
        finding = ctx.findings.get(change.finding_id)
        if finding is None:
            return "it does not answer any finding from this run"
        if change.action not in finding.allowed_actions:
            why = action.check(change, ctx)  # says more, where there is something to say
            return why or f"finding {finding.id} does not allow '{change.action}'"

    reason = action.check(change, ctx)
    if reason:
        return reason

    campaigns = action.reach(change, ctx.snapshot)
    if campaigns & set(ctx.rules.protected_campaign_ids):
        return "campaign is on the owner's protected list"

    own = campaign_of(change, ctx.snapshot)
    change.caution = bad_moment(action.kind, own, ctx.history, campaigns)
    if change.source == "owner":
        return None  # the owner may still do it, but is told first
    touched = action.touched_resource(change, customer_id)
    if not change.caution and touched and _changed_recently(touched, ctx):
        return (
            f"it was changed in the last {ctx.rules.recent_change_days} days; let that settle first"
        )
    return change.caution


def campaign_of(change: Change, snapshot: Snapshot) -> str | None:
    """The campaign a change is in; some changes only name an ad group or an ad."""
    ad = snapshot.ad(change.ad_id)
    group = change.ad_group_id or (ad.ad_group_id if ad else None)
    return change.campaign_id or snapshot.campaign_of(group)


def bad_moment(
    kind: Kind,
    campaign_id: str | None,
    history: History | None,
    campaigns: Iterable[str] = (),
) -> str | None:
    """Why a change of this kind would make it impossible to tell if an earlier one helped.

    ``campaigns``: everywhere the change is made. A test only suffers from a change in one half.
    """
    if history is None or campaign_id is None:
        return None
    reasons = []
    test = history.test(campaign_id)
    one_half = test and not {test.campaign_id, test.trial_id} <= {campaign_id, *campaigns}
    if test and one_half and kind in BIG | SOFT:
        until = f" until {_day(test.ends)}" if test.ends else ""
        reasons.append(
            f"a test is running in this campaign{until}. A change in only one half spoils it, "
            "so make it in both halves or wait"
        )
    earlier = history.watched(campaign_id) if kind in BIG else None
    if earlier:
        reasons.append(
            f"the change of {_day(earlier.last)} in this campaign is still being compared. "
            f"Another one before {_day(earlier.quiet_until())} mixes the two, and nobody can "
            "tell which one worked"
        )
    return ". Also, ".join(reasons) or None


def _day(day: dt.date | None) -> str:
    return f"{day:%b} {day.day}" if day else ""


def review_all(changes: list[Change], ctx: PolicyContext, customer_id: str) -> list[Change]:
    """Drop duplicates, then mark each change proposed or blocked (with the reason).

    Changes already applied (or found already in effect) keep their status.
    """
    seen: set[tuple[object, ...]] = set()
    kept: list[Change] = []
    for change in changes:
        if change.key() in seen:
            continue
        seen.add(change.key())
        if change.status in FINAL_STATUSES:
            kept.append(change)
            continue
        reason = review(change, ctx, customer_id)
        change.status = "blocked" if reason else "proposed"
        change.blocked_reason = reason
        kept.append(change)
    _stop_a_clean_sweep(kept, ctx)
    return kept


def _stop_a_clean_sweep(changes: list[Change], ctx: PolicyContext) -> None:
    """The model wants to block (nearly) every search without a lead: then it didn't choose.

    Some of those people only need more time. One block alone doesn't show the mistake, so this
    looks at all of them together. Searches that our word lists know as well ("diy", "jobs") don't
    count, and may still be blocked.
    """
    found = [f.facts for f in ctx.findings.items if f.check == "search_terms"]
    unclear = {n for n, f in enumerate(found) if not looks_like(f["search_term"], [])}
    proposed = [
        c
        for c in changes
        if (c.action, c.source, c.status) == ("add_negative_keyword", "model", "proposed")
    ]
    hits: dict[str, set[int]] = {}
    for change in proposed:
        word = NegativeKeyword(
            campaign_id=change.campaign_id or "",
            text=change.keyword_text or "",
            match_type=change.match_type or "EXACT",
        )
        hits[change.id] = {
            n
            for n, f in enumerate(found)
            if f["campaign_id"] == word.campaign_id and blocks(word, f["search_term"])
        }
    gone = set().union(*hits.values())
    if len(unclear) < A_LIST or len(gone & unclear) < NEARLY_ALL * len(unclear):
        return
    how_many = "all" if len(gone) == len(found) else f"{len(gone)} of the"
    for change in proposed:
        if hits[change.id] & unclear:
            change.status = "blocked"
            change.blocked_reason = (
                f"the AI wanted to block {how_many} {len(found)} searches without a lead, so it "
                "didn't choose. Some of these people may still become customers"
            )


def _changed_recently(resource_name: str, ctx: PolicyContext) -> bool:
    cutoff = ctx.now - dt.timedelta(days=ctx.rules.recent_change_days)
    for event in ctx.snapshot.changes:
        if event.resource_name != resource_name:
            continue
        try:
            when = dt.datetime.fromisoformat(event.changed_at.replace(" ", "T"))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.UTC)
        if when >= cutoff:
            return True
    return False
