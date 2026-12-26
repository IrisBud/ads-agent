"""Does "no lead" say anything about a keyword yet?

Every keyword starts without one. What counts is how many leads should have come by now. When three
or more were due and none came, luck alone explains it in at most 1 of 20 cases (the "rule of
three"). With fewer, none at all can be plain luck, however much it cost.

How many were due:

- As many as this many clicks bring in its campaign. If 100 clicks bring 4 leads there, 75 clicks
  should have brought 3. Each period is held against its own numbers, so weeks in which the campaign
  brought little, or little was counted, ask for little.
- Or, when the owner said what a lead may cost at most: as many as the money should have bought.

And nothing of this holds while a way of counting leads is silent. Then a lead may have come, and
nobody knows.
"""

from __future__ import annotations

from dataclasses import dataclass

from ads_agent.config import Rules
from ads_agent.report.wording import quoted
from ads_agent.snapshot.models import ConversionAction, Keyword, Metrics, Snapshot

ENOUGH = 3.0
CALLS = {"PHONE_CALL_LEAD"}
# Google counts these by itself, many as a main goal. They can be 0 for months, and they aren't
# customers who got in touch.
NOT_LEADS = {
    "ADD_TO_CART",
    "BEGIN_CHECKOUT",
    "ENGAGEMENT",
    "GET_DIRECTIONS",
    "OUTBOUND_CLICK",
    "PAGE_VIEW",
    "STORE_VISIT",
}


@dataclass(frozen=True)
class NoLead:
    """A keyword without a lead: what it had, and how many leads were due for that."""

    numbers: Metrics
    campaign: Metrics
    """Its whole campaign in the same days."""
    days: int
    due: float
    enough: bool
    """Enough were due, so "none" means something."""

    @property
    def whole_campaign(self) -> bool:
        """The other keywords brought none either, so it may well be the page or the offer."""
        return not self.campaign.conversions


def without_a_lead(keyword: Keyword, snapshot: Snapshot, rules: Rules) -> NoLead | None:
    """What speaks against this keyword; None if it brought a lead."""
    campaign = snapshot.campaign(keyword.campaign_id)
    now, before = (campaign.current, campaign.previous) if campaign else (Metrics(), Metrics())
    numbers, whole, days = keyword.current, now, snapshot.current.days
    on_average = _share(keyword.current, now)
    if keyword.previous is not None:  # four weeks are rarely enough in a small shop
        numbers, whole = numbers + keyword.previous, whole + before
        days += snapshot.previous.days
        on_average += _share(keyword.previous, before)
    if numbers.conversions > 0:
        return None
    for_the_money = numbers.cost / rules.target_cpa if rules.target_cpa else 0.0
    return NoLead(
        numbers=numbers,
        campaign=whole,
        days=days,
        due=max(on_average, for_the_money),
        enough=for_the_money >= ENOUGH
        or (on_average >= ENOUGH and numbers.clicks >= rules.min_clicks_to_judge_keyword),
    )


def _share(own: Metrics, campaign: Metrics) -> float:
    """The leads that this part of the clicks brings, if they are like the campaign's others."""
    return own.clicks * campaign.conversions / campaign.clicks if campaign.clicks else 0.0


def not_counted(snapshot: Snapshot) -> str:
    """The way of counting leads that is silent, as half a sentence. Empty when all of them count.

    Forms and calls are looked at each on their own: when the form breaks, the calls still come in.
    Of two forms, one that counts is enough.
    """
    if snapshot.conversion_actions is None:
        return ""  # not read in this run
    ways = [a for a in snapshot.conversion_actions if a.primary]
    if not ways:
        return "Google Ads doesn't count any leads yet"
    calls = [a for a in ways if a.category in CALLS]
    forms = [a for a in ways if a not in calls and a.category not in NOT_LEADS]
    silent = [a.name for kind in (forms, calls) if _silent(kind) for a in kind]
    return f"{quoted(silent)} counted nothing in these weeks" if silent else ""


def _silent(ways: list[ConversionAction]) -> bool:
    return bool(ways) and not any(a.conversions for a in ways)
