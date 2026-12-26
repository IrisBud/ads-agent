"""Shared rules for amounts of money. Only the owner sets them, never the model.

Less money always passes. Much more is asked a second time: 350 is typed quickly instead of 35.
"""

from __future__ import annotations

from ads_agent.config import Rules

MICROS_STEP = 10_000  # whole cents


def to_micros(amount: float) -> int:
    return round(amount * 1_000_000 / MICROS_STEP) * MICROS_STEP


def is_amount(live: float | None, wanted: float | None) -> bool:
    """``live`` as ``gaql.micros`` reads it."""
    return live == round(to_micros(wanted or 0) / 1_000_000, 2)


def much_more(old: float | None, new: float, rules: Rules) -> str | None:
    """'that is 75% more than now', or None for less or a small step up."""
    more = (new - old) / old * 100 if old else 0
    return f"that is {more:.0f}% more than now" if more > rules.max_budget_change_pct else None
