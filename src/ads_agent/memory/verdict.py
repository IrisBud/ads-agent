"""Did a change help? Daily numbers from before and after go in, a verdict comes out.

A small shop gets a few clicks a day and a few leads a week, so most differences between
two weeks are luck. The rule therefore asks two things in this order:

1. Leads. Is the number of leads for the money, or a day, so different that luck alone
   would do it in at most 1 of 40 cases? With fewer than five leads in all it can't say.
2. If the leads can't settle it: the price of a click (or, for new ad texts, how many people
   click). These settle sooner, because there are many more clicks than leads.

``tests/test_verdict.py`` checks the rule on made-up shops where the truth is known: with
nothing changed it raises a false alarm in about 1 of 20 comparisons.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel

from ads_agent.snapshot.models import Metrics

Outcome = Literal["helped", "worse", "same"]
Because = Literal["leads", "price", "clicks", ""]
JudgedBy = Literal["money", "clicks"]

SURE = 0.975  # luck alone goes further than this in 1 of 40 cases
LEANS = 0.7  # not proof, but enough to doubt what the click price says
MIN_LEADS = 5
MIN_CLICKS = 10  # on each side
PRICE_UP, PRICE_DOWN = 1.25, 0.8
RATE_UP, RATE_DOWN = 1.2, 0.8
KEEPS_CLICKS = 0.75  # cheaper clicks only count as good while this many of them are left
EXTRA_CLICK_PRICE = 2.5  # extra clicks that cost this many times the old price aren't worth it
ERRORS_PRICE, ERRORS_RATE = 2.0, 2.5  # standard errors away from "no difference"
CLICK_PRICES_VARY = 0.5  # one click's price varies by about this much around the average


class Verdict(BaseModel):
    outcome: Outcome
    because: Because = ""


def judge(before: list[Metrics], after: list[Metrics], by: JudgedBy) -> Verdict:
    """Compare two stretches of full days; each list has one entry per day."""
    old, new = _sum(before), _sum(after)
    days = len(after) / len(before)
    for_the_money = _position(old.conversions, new.conversions, _ratio(new.cost, old.cost))
    a_day = _position(old.conversions, new.conversions, days)
    if old.conversions + new.conversions >= MIN_LEADS:
        per_day_up = new.conversions >= old.conversions * days
        per_dollar_kept = new.conversions * old.cost >= 0.8 * old.conversions * new.cost
        if (for_the_money >= SURE and per_day_up) or (a_day >= SURE and per_dollar_kept):
            return Verdict(outcome="helped", because="leads")
        if for_the_money <= 1 - SURE:
            return Verdict(outcome="worse", because="leads")
    if by == "clicks":
        change, errors = _moved(before, after, "clicks", "impressions")
        if errors >= ERRORS_RATE and change >= RATE_UP:
            return Verdict(outcome="helped", because="clicks")
        if errors <= -ERRORS_RATE and change <= RATE_DOWN:
            return Verdict(outcome="worse", because="clicks")
    elif min(old.clicks, new.clicks) >= MIN_CLICKS:
        change, errors = _moved(before, after, "cost", "clicks")
        if (
            errors >= ERRORS_PRICE
            and change >= PRICE_UP
            and for_the_money <= LEANS
            and not _worth_the_extra(old, new, days)
        ):
            return Verdict(outcome="worse", because="price")
        kept = new.clicks >= KEEPS_CLICKS * old.clicks * days
        if errors <= -ERRORS_PRICE and change <= PRICE_DOWN and kept and for_the_money >= 1 - LEANS:
            return Verdict(outcome="helped", because="price")
    return Verdict(outcome="same")


def _worth_the_extra(old: Metrics, new: Metrics, days: float) -> bool:
    """Dearer clicks can be fine when enough more of them come in for the extra money."""
    money, clicks = new.cost - old.cost * days, new.clicks - old.clicks * days
    return clicks > 0 and money / clicks < EXTRA_CLICK_PRICE * old.cost / old.clicks


def _position(old: float, new: float, share: float) -> float:
    """Where ``new`` lies among what luck alone would give, from 0 (far too few) to 1.

    ``share`` is how much more money or time the second stretch had. If nothing changed, each
    lead falls into it with the chance share / (1 + share): an exact test for small numbers.
    """
    total, count = round(old + new), round(new)
    if not total or not 0 < share < math.inf:
        return 0.5
    chance = share / (1 + share)

    def exactly(k: int) -> float:
        ways = math.lgamma(total + 1) - math.lgamma(k + 1) - math.lgamma(total - k + 1)
        return math.exp(ways + k * math.log(chance) + (total - k) * math.log(1 - chance))

    return sum(exactly(k) for k in range(count)) + exactly(count) / 2


def _moved(
    before: list[Metrics], after: list[Metrics], top: str, bottom: str
) -> tuple[float, float]:
    """How top/bottom moved: new over old, and how many standard errors that is from 1."""
    old, new = _rate(before, top, bottom), _rate(after, top, bottom)
    if old is None or new is None:
        return 1.0, 0.0
    change = new[0] / old[0]
    return change, math.log(change) / math.sqrt(old[1] + new[1])


def _rate(days: list[Metrics], top: str, bottom: str) -> tuple[float, float] | None:
    """The rate over all days, and how unsure it is (as a relative variance).

    That comes from how much it jumps from day to day, but it is never surer than the number
    of clicks allows: five quiet days could look alike by chance.
    """
    pairs = [(getattr(day, top), getattr(day, bottom)) for day in days]
    up, down = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
    if not up or not down:
        return None
    rate = up / down
    jumps = sum((a - rate * b) ** 2 for a, b in pairs) * len(days) / max(1, len(days) - 1)
    clicks = sum(day.clicks for day in days)
    one_click = CLICK_PRICES_VARY**2 if top == "cost" else 1.0
    return rate, max(jumps / up**2, one_click / clicks)


def _sum(days: list[Metrics]) -> Metrics:
    total = Metrics()
    for day in days:
        total = total + day
    return total


def _ratio(new: float, old: float) -> float:
    return new / old if old else math.inf
