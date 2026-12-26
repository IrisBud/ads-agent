"""The rule behind "it helped": on made-up shops where the truth is known."""

from __future__ import annotations

import math
import random

import pytest

from ads_agent.memory.verdict import Verdict, _position, judge
from ads_agent.snapshot.models import Metrics
from tests.factories import m


def days(count: int, clicks: int, price: float, leads: float = 0, shown: int = 0) -> list[Metrics]:
    """``count`` days alike; ``leads`` is the total over all of them, on the first days."""
    return [
        m(shown or clicks * 20, clicks, clicks * price, 1 if number < leads else 0)
        for number in range(count)
    ]


class TestLeads:
    def test_many_more_for_the_same_money(self) -> None:
        assert judge(days(14, 10, 2, 2), days(14, 10, 2, 12), "money") == Verdict(
            outcome="helped", because="leads"
        )

    def test_far_fewer_for_the_same_money(self) -> None:
        assert judge(days(14, 10, 2, 12), days(14, 10, 2, 2), "money").outcome == "worse"

    def test_fewer_than_five_leads_say_nothing(self) -> None:
        assert judge(days(14, 10, 2, 0), days(14, 10, 2, 4), "money").outcome == "same"

    def test_twice_the_money_for_twice_the_leads_is_growth(self) -> None:
        before, after = days(28, 10, 2, 10), days(28, 20, 2, 26)
        assert judge(before, after, "money") == Verdict(outcome="helped", because="leads")

    def test_saving_money_is_no_success_when_the_leads_go_too(self) -> None:
        """Half as many leads for a fifth of the money: cheaper each, but fewer customers."""
        before, after = days(28, 50, 2, 20), days(28, 10, 2, 10)
        assert judge(before, after, "money").outcome == "same"

    def test_luck_for_small_numbers_is_exact(self) -> None:
        """Three leads after none, with equal money: 1 in 8 by luck alone, half counted."""
        assert _position(0, 3, 1.0) == pytest.approx(1 - 1 / 16)
        assert _position(0, 0, 1.0) == _position(2, 2, math.inf) == 0.5


class TestClickPrice:
    def test_the_same_clicks_for_more_money(self) -> None:
        assert judge(days(7, 5, 5.3), days(7, 5, 8.5), "money") == Verdict(
            outcome="worse", because="price"
        )

    def test_dearer_but_many_more(self) -> None:
        """The extra clicks cost 1.6 times the old price: that can be worth it."""
        assert judge(days(7, 5, 5.0), days(7, 10, 6.5), "money").outcome == "same"

    def test_cheaper_and_nearly_as_many(self) -> None:
        assert judge(days(7, 10, 3.0), days(7, 9, 2.0), "money") == Verdict(
            outcome="helped", because="price"
        )

    def test_cheaper_but_half_the_clicks_are_gone(self) -> None:
        assert judge(days(7, 10, 3.0), days(7, 5, 2.0), "money").outcome == "same"

    def test_the_leads_can_overrule_the_price(self) -> None:
        """Four leads after none are no proof, but enough not to call it a failure."""
        assert judge(days(7, 5, 5.3, 0), days(7, 5, 8.5, 4), "money").outcome == "same"

    def test_too_few_clicks(self) -> None:
        assert judge(days(4, 2, 3.0), days(4, 2, 9.0), "money").outcome == "same"

    def test_a_price_that_always_jumps_proves_nothing(self) -> None:
        wild = [m(200, 5, cost) for cost in (5.0, 60.0, 8.0, 40.0, 6.0, 50.0, 7.0)]
        wilder = [m(200, 5, cost) for cost in (90.0, 5.0, 80.0, 6.0, 70.0, 9.0, 20.0)]
        assert judge(wild, wilder, "money").outcome == "same"


class TestAdText:
    def test_more_people_click(self) -> None:
        before, after = days(14, 10, 2, shown=200), days(14, 16, 2, shown=200)
        assert judge(before, after, "clicks") == Verdict(outcome="helped", because="clicks")
        assert judge(after, before, "clicks") == Verdict(outcome="worse", because="clicks")

    def test_a_little_more_can_be_chance(self) -> None:
        before, after = days(14, 10, 2, shown=200), days(14, 11, 2, shown=200)
        assert judge(before, after, "clicks").outcome == "same"

    def test_a_dearer_click_is_not_the_texts_fault(self) -> None:
        assert judge(days(7, 5, 5.3), days(7, 5, 8.5), "clicks").outcome == "same"


def test_days_without_a_single_click() -> None:
    nothing = days(7, 0, 0)
    assert judge(nothing, nothing, "money").outcome == "same"
    assert judge(nothing, days(7, 10, 2, shown=200), "clicks").outcome == "same"


class TestOnMadeUpShops:
    """What the README promises. ``shop`` draws clicks, prices and leads day by day."""

    TRIALS = 400

    @staticmethod
    def shop(
        rng: random.Random, count: int, clicks: float, price: float, rate: float
    ) -> list[Metrics]:
        week = (1.15, 1.1, 1.1, 1.1, 1.15, 0.75, 0.65)
        found = []
        for number in range(count):
            wanted = clicks * week[number % 7] * rng.gammavariate(16, 1 / 16)
            came = sum(rng.random() < wanted / 100 for _ in range(100))
            level = price * math.exp(rng.gauss(0, 0.1))
            cost = sum(level * rng.lognormvariate(-0.11, 0.47) for _ in range(came))
            leads = sum(rng.random() < rate for _ in range(came))
            found.append(m(came * 20, came, round(cost, 2), leads))
        return found

    def share(self, outcome: str, after: tuple[float, float, float]) -> float:
        rng = random.Random(7)
        found = 0
        for _ in range(self.TRIALS):
            before = self.shop(rng, 14, 8, 3.0, 0.06)
            found += judge(before, self.shop(rng, 14, *after), "money").outcome == outcome
        return found / self.TRIALS

    def test_nothing_changed_is_rarely_called_a_change(self) -> None:
        assert self.share("same", (8, 3.0, 0.06)) >= 0.92

    def test_a_much_dearer_click_is_mostly_found(self) -> None:
        assert self.share("worse", (8, 4.8, 0.06)) >= 0.75

    def test_three_times_the_leads_are_mostly_found(self) -> None:
        assert self.share("helped", (8, 3.0, 0.18)) >= 0.8
