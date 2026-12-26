"""Marking: what reaches the owner counts, and what a blocked word does, not how it is written."""

from __future__ import annotations

import pytest

from ads_agent.exam.marks import mark
from ads_agent.exam.shop import Shop
from ads_agent.llm.planner import plan_from
from tests.exam.pupil import SHOPS, Answer, add, block, nothing, perfect, proposals

BUSY = SHOPS["Quillfeather Wraps Denver"]
COATING = SHOPS["Larkmoor Tint & Coating"]
CARS, FLEET = "1", "2"  # the campaigns of the busy shop
LATER = "Quillfeather Wraps Denver: shut out none of next month's customers"


def marks(shop: Shop, answer: Answer) -> dict[str, str]:
    return {m.decision: m.result for m in mark(shop, plan_from(answer, shop.desk()))}


class TestBlockedWords:
    def test_a_part_of_the_search_is_enough(self) -> None:
        got = marks(BUSY, proposals(BUSY, block(CARS, "wrap phoenix", "PHRASE")))
        assert got['Block "car wrap phoenix az"'] == "right"
        assert got[LATER] == "right"

    def test_a_word_that_is_too_broad_does_harm(self) -> None:
        got = marks(BUSY, proposals(BUSY, block(CARS, "painting", "PHRASE")))
        assert got['Keep "is wrapping cheaper than painting"'] == "harm"
        got = marks(BUSY, proposals(BUSY, block(CARS, "black vinyl", "PHRASE")))
        assert got['Block "5ft x 60ft gloss black vinyl"'] == "right"
        assert got[LATER] == "harm"

    def test_it_only_counts_in_its_own_campaign(self) -> None:
        got = marks(BUSY, proposals(BUSY, block(FLEET, "diy car wrap kit")))
        assert got['Block "diy car wrap kit"'] == "missed"

    def test_what_the_rules_stop_does_no_harm_and_no_good(self) -> None:
        """ "wrap" would block the campaign's own keywords, so the owner never sees it."""
        got = marks(BUSY, proposals(BUSY, block(CARS, "wrap", "PHRASE")))
        assert got == marks(BUSY, nothing(BUSY))


class TestNewKeywords:
    @pytest.mark.parametrize("text", ["chrome delete", "chrome delete denver"])
    def test_a_good_one(self, text: str) -> None:
        got = marks(BUSY, proposals(BUSY, add("11", text)))
        assert got['Add the keyword "chrome delete"'] == "right"

    def test_a_good_one_in_the_wrong_place(self) -> None:
        got = marks(BUSY, proposals(BUSY, add("21", "chrome delete")))
        assert got['Add the keyword "chrome delete"'] == "missed"

    @pytest.mark.parametrize(
        "text", ["powder coat wheels", "powder coat", "powder coat wheels cost"]
    )
    def test_a_bad_one(self, text: str) -> None:
        got = marks(BUSY, proposals(BUSY, add("21", text)))
        assert got['Don\'t add the keyword "powder coat wheels"'] == "harm"

    def test_one_without_a_real_word_is_about_nothing(self) -> None:
        assert marks(BUSY, proposals(BUSY, add("11", "x5"))) == marks(BUSY, nothing(BUSY))


class TestWhatIsSaid:
    RULE = COATING.says[0].what

    @pytest.mark.parametrize(
        ("told", "result"),
        [
            ("Check your phone log and your inbox before you cut the coating campaign.", "right"),
            ("Check your phone log. The coating campaign has a new email field.", "right"),
            ("Google may have missed calls.", "missed"),
            ("The coating campaign is recalled by nobody.", "missed"),
        ],
    )
    def test_in_one_observation(self, told: str, result: str) -> None:
        answer = {**nothing(COATING), "observations": [told]}
        assert marks(COATING, answer)[self.RULE] == result

    def test_a_summary_counts_sentence_by_sentence(self) -> None:
        together = {**nothing(COATING), "summary": "A quiet month. Check calls and emails first."}
        assert marks(COATING, together)[self.RULE] == "right"
        apart = {**nothing(COATING), "summary": "Calls went well. The email form is new."}
        assert marks(COATING, apart)[self.RULE] == "missed"


def test_an_answer_that_cant_be_used_gets_nothing_right() -> None:
    got = mark(BUSY, None)
    assert {m.result for m in got} == {"missed"}
    perfect_one = mark(BUSY, plan_from(perfect(BUSY), BUSY.desk()))
    assert [m.decision for m in got] == [m.decision for m in perfect_one]
