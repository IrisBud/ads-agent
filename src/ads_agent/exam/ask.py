"""Put the made-up shops in front of an AI, and keep every answer.

One shop is one question. The AI can't look anything up first, so a whole comparison fits into a
free level that allows a few questions a day. An answer is saved the moment it comes in: when the
day's questions are used up, the same exam goes on later with the rest. And who changes a skill
only has the half with the skill asked again.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ads_agent.agents import ReviewAgent, ReviewTask, find
from ads_agent.agents.base import Say, silent
from ads_agent.analysis.summary import summarize
from ads_agent.errors import ModelOutputError
from ads_agent.exam.marks import Mark, mark
from ads_agent.exam.shop import Shop
from ads_agent.llm.planner import make_task, plan_from
from ads_agent.skills import Skill
from ads_agent.storage.files import load_json, write_json


@dataclass(frozen=True)
class Side:
    """One of the two that are compared: an AI, and the skills it reads."""

    label: str
    agent: ReviewAgent
    skills: tuple[Skill, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)  # another effort is another AI

    @property
    def ai(self) -> str:
        return f"{find(self.agent.provider).title} ({self.agent.model})"


class Answer(BaseModel):
    """One answer, as it is kept on the owner's computer."""

    shop: str
    ai: str
    skills: list[str]
    asked_at: dt.datetime
    seconds: float = 0
    input_tokens: int = 0
    output_tokens: int = 0
    answer: dict[str, Any] | None = None
    problem: str = Field("", description="Why the answer can't be used")


@dataclass(frozen=True)
class Question:
    side: Side
    shop: Shop
    path: Path
    """Where its answer is, or will be."""

    def answer(self) -> Answer:
        return load_json(self.path, Answer)


class Exam:
    def __init__(
        self,
        sides: tuple[Side, Side],
        shops: list[Shop],
        rounds: int,
        folder: Path,
    ) -> None:
        self.sides = sides
        self.shops = shops
        self.rounds = rounds
        # Round by round and side by side, so that both sides meet the same day and the same mood.
        self.questions = [
            Question(side, shop, folder / f"{shop.id}-{_digest(side, shop)}-{number}.json")
            for number in range(1, rounds + 1)
            for shop in shops
            for side in sides
        ]

    def open(self) -> list[Question]:
        return [question for question in self.questions if not question.path.exists()]

    def ask(self, question: Question, say: Say = silent) -> Answer:
        """Ask and save. ``say`` hears why it takes longer."""
        side, shop = question.side, question.shop
        answer = Answer(
            shop=shop.name,
            ai=side.ai,
            skills=[skill.name for skill in side.skills],
            asked_at=dt.datetime.now(dt.UTC),
        )
        try:
            outcome = side.agent.review(_task(side, shop, say))
            plan_from(outcome.answer, shop.desk())  # or it can't be used
            answer.answer = outcome.answer
            answer.seconds = outcome.usage.seconds
            answer.input_tokens = outcome.usage.input_tokens
            answer.output_tokens = outcome.usage.output_tokens
        except ModelOutputError as exc:
            answer.problem = str(exc)
        write_json(question.path, answer)
        return answer

    def marks(self, side: Side) -> dict[str, list[list[Mark]]]:
        """The marks of one side: for each shop one list per round."""
        found: dict[str, list[list[Mark]]] = {shop.id: [] for shop in self.shops}
        for question in self.questions:
            if question.side is side:
                found[question.shop.id].append(marks_of(question.shop, question.answer()))
        return found


def marks_of(shop: Shop, answer: Answer) -> list[Mark]:
    """Marked again each time it is shown, so better shops or marks count for old answers too."""
    return mark(shop, plan_from(answer.answer, shop.desk()) if answer.answer else None)


def _task(side: Side, shop: Shop, say: Say = silent) -> ReviewTask:
    desk = shop.desk()
    summary = summarize(desk.snapshot)
    return make_task(summary, desk.findings, desk, max_tool_calls=0, skills=side.skills, say=say)


def _digest(side: Side, shop: Shop) -> str:
    """The same AI with the same words in front of it: then an answer from before still counts."""
    task = _task(side, shop)
    asked = json.dumps([side.ai, side.settings, task.system, task.user], sort_keys=True)
    return hashlib.sha256(asked.encode()).hexdigest()[:12]
