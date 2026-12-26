"""Which of the two sides did better, and is that more than luck?

An AI doesn't answer the same twice, so a few more right decisions prove nothing yet. The test is
the simplest honest one: if both sides were equally good, it would not matter which review belongs
to which side. So deal the reviews of each shop to the two sides in every possible way, and count
how often the gap gets at least as wide as the real one. No assumption about how the marks spread,
and no random numbers: the same answers always give the same verdict.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from ads_agent.exam.marks import Mark, Result

# A gap that luck brings more often than this is no verdict. Strict, because people look again after
# more rounds: with 0.05, five looks at two equal sides give a wrong verdict in 1 of 10 exams, with
# 0.02 in 1 of 25 (simulated).
LUCK = 0.02

Sheets = dict[str, list[list[Mark]]]
"""For each shop the marks of every round, in the same order."""


@dataclass(frozen=True)
class Moved:
    """One decision, and how often each side got it right."""

    decision: str
    why: str
    first: int
    second: int
    of: int

    @property
    def by(self) -> int:
        return self.second - self.first


class Comparison:
    def __init__(self, first: Sheets, second: Sheets) -> None:
        self.first, self.second = first, second
        self.decisions = [
            Moved(
                decision=one[0].decision,
                why=next((mark.why for mark in (*one, *other) if mark.why), ""),
                first=_count(one, "right"),
                second=_count(other, "right"),
                of=len(one),
            )
            for shop in first
            for one, other in zip(
                zip(*first[shop], strict=True), zip(*second[shop], strict=True), strict=True
            )
        ]
        self.chance = chance(
            [[_count(sheet, "right") for sheet in first[shop]] for shop in first],
            [[_count(sheet, "right") for sheet in second[shop]] for shop in first],
        )

    @property
    def verdict(self) -> Literal["better", "worse", "unclear"]:
        """Of the second side, held against the first."""
        gap = self.total(self.second, "right") - self.total(self.first, "right")
        if self.chance > LUCK or not gap:
            return "unclear"
        return "better" if gap > 0 else "worse"

    def total(self, side: Sheets, result: Result | None = None) -> int:
        marks = [mark for rounds in side.values() for sheet in rounds for mark in sheet]
        return len(marks) if result is None else _count(marks, result)

    def moved(self) -> list[Moved]:
        """Where the two sides differ, the widest gap first."""
        return sorted((d for d in self.decisions if d.by), key=lambda d: -abs(d.by))

    def nobody(self) -> list[Moved]:
        """What neither side ever got right."""
        return [d for d in self.decisions if not d.first and not d.second]


def chance(first: Sequence[Sequence[int]], second: Sequence[Sequence[int]]) -> float:
    """How likely luck alone makes the gap at least this wide, in either direction.

    ``first`` and ``second`` hold, for each shop, the right decisions of every review.
    """
    deals = Counter({0: 1})  # right decisions of the second side -> ways to deal them
    for one, other in zip(first, second, strict=True):
        hands = Counter({(0, 0): 1})  # (reviews dealt, their right decisions) -> ways
        for right in (*one, *other):
            for (dealt, total), ways in list(hands.items()):
                hands[dealt + 1, total + right] += ways
        full = {total: ways for (dealt, total), ways in hands.items() if dealt == len(other)}
        deals = _add(deals, full)
    all_right = sum(map(sum, first)) + sum(map(sum, second))
    gap = abs(2 * sum(map(sum, second)) - all_right)
    as_wide = sum(ways for total, ways in deals.items() if abs(2 * total - all_right) >= gap)
    return as_wide / sum(deals.values())


def _add(deals: Counter[int], shop: dict[int, int]) -> Counter[int]:
    both: Counter[int] = Counter()
    for total, ways in deals.items():
        for more, times in shop.items():
            both[total + more] += ways * times
    return both


def _count(marks: Sequence[Mark], result: Result) -> int:
    return sum(mark.result == result for mark in marks)
