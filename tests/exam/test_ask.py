"""Asking: every answer is kept, nothing is asked twice, and a missing answer loses nothing."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ads_agent.agents import ReviewTask
from ads_agent.config import SkillSettings
from ads_agent.errors import ModelOutputError, ModelUnavailableError
from ads_agent.exam.ask import Exam, Side
from ads_agent.exam.shop import Shop
from ads_agent.skills import Shelf, Skill
from tests.exam.pupil import SHOPS, Answer, Pupil, nothing, perfect

TWO = list(SHOPS.values())[:2]


@pytest.fixture
def skill(tmp_path: Path) -> Skill:
    return Shelf(tmp_path / "skills", SkillSettings()).find("wrap-shop-google-ads")


def exam_of(pupil: Pupil, skill: Skill, folder: Path) -> Exam:
    sides = (Side("without it", pupil), Side("with it", pupil, (skill,)))
    return Exam(sides, TWO, 2, folder / "exam")


def finish(exam: Exam) -> None:
    for question in exam.open():
        exam.ask(question)


class TestOrder:
    def test_round_by_round_shop_by_shop_side_by_side(self, skill: Skill, tmp_path: Path) -> None:
        exam = exam_of(pupil := Pupil(), skill, tmp_path)
        finish(exam)
        one, two = (shop.id for shop in TWO)
        assert [shop for shop, _ in pupil.asked] == [one, one, two, two] * 2
        with_it = ["Paint protection film" in task.system for _, task in pupil.asked]
        assert with_it == [False, True] * 4

    def test_it_is_one_question_without_tools(self, skill: Skill, tmp_path: Path) -> None:
        exam = exam_of(pupil := Pupil(), skill, tmp_path)
        exam.ask(exam.questions[0])
        ((_, task),) = pupil.asked
        assert task.tools.functions() == []
        assert "read-only tools" not in task.system


class TestKeeping:
    def test_the_next_exam_goes_on_where_this_one_stopped(
        self, skill: Skill, tmp_path: Path
    ) -> None:
        exam = exam_of(pupil := Pupil(lambda shop, _: perfect(shop)), skill, tmp_path)
        for question in exam.open()[:3]:
            exam.ask(question)
        again = exam_of(pupil, skill, tmp_path)
        assert len(again.open()) == 5
        finish(again)
        assert len(pupil.asked) == 8
        assert {m.result for one in again.marks(again.sides[0]).values() for m in one[0]} == {
            "right"
        }

    def test_another_skill_only_asks_its_own_half(self, skill: Skill, tmp_path: Path) -> None:
        finish(exam_of(Pupil(), skill, tmp_path))
        longer = replace(skill, text=f"{skill.text}\n- Boats are customers too.")
        changed = exam_of(Pupil(), longer, tmp_path)
        assert {question.side.label for question in changed.open()} == {"with it"}
        assert len(changed.open()) == 4

    def test_another_ai_or_another_effort_is_asked_anew(self, skill: Skill, tmp_path: Path) -> None:
        finish(exam_of(Pupil(), skill, tmp_path))
        assert len(exam_of(Pupil(model="test-2"), skill, tmp_path).open()) == 8
        sides = (Side("a", Pupil(), settings={"effort": "low"}), Side("b", Pupil()))
        assert len(Exam(sides, TWO, 2, tmp_path / "exam").open()) == 4  # only side a

    def test_what_is_kept(self, skill: Skill, tmp_path: Path) -> None:
        exam = exam_of(Pupil(), skill, tmp_path)
        exam.ask(question := exam.questions[1])
        kept = question.answer()
        assert (kept.ai, kept.skills) == ("Claude (test-1)", ["wrap-shop-google-ads"])
        assert (kept.input_tokens, kept.output_tokens, kept.seconds) == (7000, 2000, 40)
        assert kept.answer == nothing(TWO[0]) and not kept.problem


class Stubborn(Pupil):
    """Doesn't answer, and says why."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def review(self, task: ReviewTask):  # type: ignore[no-untyped-def]
        raise self.error


class TestTrouble:
    def test_the_ai_can_say_why_it_takes_longer(self, skill: Skill, tmp_path: Path) -> None:
        def slow(shop: Shop, task: ReviewTask) -> Answer:
            task.say("Too much to do. Asking again in 30 seconds")
            return nothing(shop)

        exam = exam_of(Pupil(slow), skill, tmp_path)
        heard: list[str] = []
        assert exam.ask(exam.questions[0], heard.append).answer
        assert heard == ["Too much to do. Asking again in 30 seconds"]

    def test_without_an_answer_nothing_is_lost(self, skill: Skill, tmp_path: Path) -> None:
        exam = exam_of(Stubborn(ModelUnavailableError("Used up for today.")), skill, tmp_path)
        with pytest.raises(ModelUnavailableError):
            exam.ask(exam.questions[0])
        assert len(exam.open()) == 8

    def test_an_answer_that_cant_be_used_is_an_answer_too(
        self, skill: Skill, tmp_path: Path
    ) -> None:
        def odd(shop: Shop, task: ReviewTask) -> Answer:
            return {
                **nothing(shop),
                "proposals": [{"action": "add_negative_keyword", "enabled": 7}],
            }

        for pupil in (Stubborn(ModelOutputError("It stopped halfway.")), Pupil(odd)):
            exam = exam_of(pupil, skill, tmp_path / pupil.__class__.__name__)
            kept = exam.ask(question := exam.questions[0])
            assert kept.problem and question not in exam.open()
            assert question.answer().answer is None
