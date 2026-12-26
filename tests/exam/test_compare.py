"""The verdict: by hand where the truth is known, and against plain counting."""

from __future__ import annotations

import itertools
import random

import pytest

from ads_agent.exam.compare import LUCK, Comparison, Sheets, chance
from ads_agent.exam.marks import Mark


def by_plain_counting(first: list[list[int]], second: list[list[int]]) -> float:
    """Deal the reviews in every way there is, one after the other."""
    everything = sum(map(sum, first)) + sum(map(sum, second))
    gap = abs(2 * sum(map(sum, second)) - everything)
    deals = [
        list(itertools.combinations(one + other, len(other)))
        for one, other in zip(first, second, strict=True)
    ]
    gaps = [abs(2 * sum(map(sum, deal)) - everything) for deal in itertools.product(*deals)]
    return sum(g >= gap for g in gaps) / len(gaps)


class TestChance:
    def test_two_reviews_each_of_one_shop(self) -> None:
        """Six ways to deal four reviews. Two of them, 3+4 and 1+2, are as far apart as this."""
        assert chance([[1, 2]], [[3, 4]]) == pytest.approx(2 / 6)

    def test_one_review_each_never_proves_anything(self) -> None:
        assert chance([[0]] * 4, [[25]] * 4) == pytest.approx(2 / 16)

    def test_the_same_marks_are_no_difference(self) -> None:
        assert chance([[5, 5], [7, 7]], [[5, 5], [7, 7]]) == 1

    def test_it_agrees_with_plain_counting(self) -> None:
        dice = random.Random(3)
        for _ in range(30):
            shops, rounds = dice.randint(1, 3), dice.randint(1, 3)
            sides = [
                [[dice.randint(0, 6) for _ in range(rounds)] for _ in range(shops)] for _ in "ab"
            ]
            assert chance(*sides) == pytest.approx(by_plain_counting(*sides))

    def test_two_equal_sides_rarely_get_a_verdict(self) -> None:
        """300 exams in which nothing is different: about 1 in 100 may cry wolf, not 1 in 20."""
        dice = random.Random(8)
        alarms = 0
        for _ in range(300):
            sides = [
                [[sum(dice.random() < 0.8 for _ in range(20)) for _ in "12"] for _ in "abcd"]
                for _ in "ab"
            ]
            alarms += chance(*sides) <= LUCK
        assert alarms <= 9


def sheets(*rounds: str) -> Sheets:
    """'rmh' is a review: right, left undone, harm. Two shops get the same marks."""
    names = {"r": "right", "m": "missed", "h": "harm"}
    marked = [
        [Mark(f"decision {n}", names[letter]) for n, letter in enumerate(one)]  # type: ignore[arg-type]
        for one in rounds
    ]
    return {"a": marked, "b": marked}


class TestComparison:
    def test_better_worse_and_no_difference(self) -> None:
        good, bad = sheets("rrrrrr", "rrrrrm", "rrrrrr"), sheets("rmmmhr", "rmmmhm", "rmhmmr")
        assert Comparison(bad, good).verdict == "better"
        assert Comparison(good, bad).verdict == "worse"
        assert Comparison(good, good).verdict == "unclear"
        assert Comparison(sheets("rrm", "rrr"), sheets("rrr", "rrr")).verdict == "unclear"

    def test_what_is_counted(self) -> None:
        found = Comparison(sheets("rmm", "rmr"), sheets("rrh", "rrm"))
        assert (found.total(found.first), found.total(found.first, "right")) == (12, 6)
        assert found.total(found.second, "harm") == 2
        first = [(d.decision, d.first, d.second, d.of) for d in found.moved()]
        assert first[:2] == [("decision 1", 0, 2, 2)] * 2  # the widest gap first, in both shops
        assert first[2:] == [("decision 2", 1, 0, 2)] * 2
        assert found.nobody() == []

    def test_what_nobody_gets_right(self) -> None:
        found = Comparison(sheets("rm", "rm"), sheets("rh", "rm"))
        assert [d.decision for d in found.nobody()] == ["decision 1", "decision 1"]
