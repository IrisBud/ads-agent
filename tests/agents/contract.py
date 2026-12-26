"""What every company's agent must do, as one set of tests.

The rest of the program only knows the interface in ``agents/base.py``, so a new company starts
here: subclass ``AgentContract``, name the folder's ``PROVIDER`` and let a stand-in for the
company's library play a ``Scene``. ``test_claude.py`` and ``test_gemini.py`` show how. No test
here needs the internet or a key.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

import pytest

from ads_agent.agents.base import ReviewAgent, ReviewOutcome, ReviewTask
from ads_agent.agents.provider import Provider
from ads_agent.agents.tools import ReviewTools
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.errors import (
    AdsAgentError,
    AuthError,
    ModelOutputError,
    ModelUnavailableError,
)
from ads_agent.llm.prompts import RESPONSE_SCHEMA
from tests.factories import finding, make_ctx, make_snapshot

ANSWER = {"summary": "Quiet week.", "observations": ["o"], "proposals": []}

Ends = Literal["done", "declined", "cut off", "still looking"]
Fails = Literal["wrong key", "unknown model", "too many requests", "busy", "no internet", "other"]


@dataclass(frozen=True)
class Scene:
    """What the stand-in model does when it is asked."""

    looks_up: tuple[tuple[str, dict[str, Any]], ...] = ()  # the tools it calls first
    says: str = json.dumps(ANSWER)
    ends: Ends = "done"
    fails: Fails | None = None


def review_task(max_calls: int = 10) -> ReviewTask:
    ctx = make_ctx(make_snapshot(), findings=[finding("f-1", ["pause_keyword"])])
    return ReviewTask(
        system="Review this account.",
        user="Facts (JSON):\n{}",
        tools=ReviewTools(ctx, max_calls=max_calls),
        schema=RESPONSE_SCHEMA,
    )


class AgentContract:
    provider: ClassVar[Provider]

    def agent(self, scene: Scene) -> ReviewAgent:
        """An agent of this company whose model plays the scene."""
        raise NotImplementedError

    def review(self, scene: Scene) -> ReviewOutcome:
        return self.agent(scene).review(review_task())

    # ------------------------------------------------------------- the review

    def test_the_answer_and_what_it_took(self) -> None:
        outcome = self.review(Scene())
        assert outcome.answer == ANSWER
        usage = outcome.usage
        assert usage.provider == self.agent(Scene()).provider == self.provider.name
        assert usage.model == self.agent(Scene()).model == self.provider.settings().model
        assert usage.input_tokens > 0 and usage.output_tokens > 0
        assert (usage.turns, usage.tool_calls) == (1, [])

    def test_what_it_looks_up_is_real(self) -> None:
        task = review_task()
        scene = Scene(looks_up=(("get_campaign", {"campaign_id": "1"}),))
        usage = self.agent(scene).review(task).usage
        assert usage.tool_calls == task.tools.calls == ["get_campaign"]
        assert usage.turns == 2

    def test_a_question_without_tools(self) -> None:
        """One request, one answer: what the exam asks, and a review with no tool calls allowed."""
        outcome = self.agent(Scene()).review(review_task(max_calls=0))
        assert outcome.answer == ANSWER
        assert (outcome.usage.turns, outcome.usage.tool_calls) == (1, [])

    @pytest.mark.parametrize(
        ("scene", "message"),
        [
            pytest.param(Scene(ends="declined"), "declined", id="declined"),
            pytest.param(Scene(ends="cut off"), "cut off", id="cut off"),
            pytest.param(Scene(ends="still looking"), "still looking things up", id="no end"),
            pytest.param(Scene(says="not json"), "not valid JSON", id="not json"),
            pytest.param(Scene(says="[1, 2]"), "not a JSON object", id="a list"),
        ],
    )
    def test_an_answer_that_cant_be_used(self, scene: Scene, message: str) -> None:
        with pytest.raises(ModelOutputError, match=message) as error:
            self.review(scene)
        assert self.provider.title in str(error.value)

    @pytest.mark.parametrize(
        ("fails", "kind", "message"),
        [
            ("wrong key", AuthError, "rejected the API key"),
            ("too many requests", ModelUnavailableError, "allows only a few questions a minute"),
            ("busy", ModelUnavailableError, "Too many people are using"),
            ("no internet", ModelUnavailableError, NO_CONNECTION),
            ("other", ModelUnavailableError, "API error"),
        ],
    )
    def test_a_review_that_fails(self, fails: Fails, kind: type[Exception], message: str) -> None:
        with pytest.raises(kind, match=re.escape(message)):
            self.review(Scene(fails=fails))

    def test_a_wrong_key_names_the_way_to_fix_it(self) -> None:
        with pytest.raises(AuthError) as error:
            self.review(Scene(fails="wrong key"))
        assert error.value.command == "setup --only model"

    # ---------------------------------------------------- the check of the key

    def test_a_key_that_works(self) -> None:
        assert self.agent(Scene()).check_access()  # the model's name, for the owner to see

    def test_a_key_that_doesnt_work(self) -> None:
        with pytest.raises(AuthError, match="doesn't accept this key"):
            self.agent(Scene(fails="wrong key")).check_access()
        with pytest.raises(
            AuthError, match=f"can't use the model {self.provider.settings().model}"
        ):
            self.agent(Scene(fails="unknown model")).check_access()

    def test_no_internet_is_not_blamed_on_the_key(self) -> None:
        with pytest.raises(AdsAgentError, match=re.escape(NO_CONNECTION)) as error:
            self.agent(Scene(fails="no internet")).check_access()
        assert not isinstance(error.value, AuthError)
