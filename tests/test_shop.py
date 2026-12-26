"""The hint next to a costly search: a customer, or rather not?"""

from __future__ import annotations

import pytest

from ads_agent.shop import RARELY_CUSTOMERS, SERVICES, looks_like

WRAPS_AND_TINT = ["color_wraps", "tint"]


@pytest.mark.parametrize(
    ("search", "offered", "reason"),
    [
        ("diy vinyl wrap kit", [], "Wants to do it themselves"),
        ("How to wrap a car yourself", [], "Wants to do it themselves"),
        ("car wrap jobs near me", WRAPS_AND_TINT, "Looks for work or training"),
        ("free car wrap template", [], "Looks for something free"),
        (
            "powder coating wheels",
            WRAPS_AND_TINT,
            "You don't offer this: Wheels and powder coating",
        ),
        ("ppf cost", WRAPS_AND_TINT, "You don't offer this: Paint protection film (PPF)"),
    ],
)
def test_rather_not_a_customer(search: str, offered: list[str], reason: str) -> None:
    assert looks_like(search, offered) == reason


@pytest.mark.parametrize(
    ("search", "offered"),
    [
        ("car wrap near me", WRAPS_AND_TINT),
        ("free car wrap quote", WRAPS_AND_TINT),  # wants a price, so wants a wrap
        ("tesla tint and ppf", WRAPS_AND_TINT),  # one of the two is offered
        ("powder coating wheels", []),  # the owner hasn't said yet what they sell
        ("best shop in town", WRAPS_AND_TINT),
        ("kitchen wrap", WRAPS_AND_TINT),  # 'kit' only counts as a whole word
        ("", WRAPS_AND_TINT),
    ],
)
def test_no_hint_without_a_reason(search: str, offered: list[str]) -> None:
    assert looks_like(search, offered) is None


def test_all_words_are_written_the_way_they_are_compared() -> None:
    phrases = [w for s in SERVICES.values() for w in s.words]
    phrases += [w for words in RARELY_CUSTOMERS.values() for w in words]
    assert all(p == p.lower().strip() for p in phrases)
