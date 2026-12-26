"""Gemini: what every agent must do, and what is special about Google's library.

These tests build the real ADK ``LlmAgent`` (no network) and run it with a stand-in runner,
or run the real runner with a stand-in model.
"""

from __future__ import annotations

import json
import socket
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("google.adk")

import httpx2
from google.adk.agents.invocation_context import LlmCallsLimitExceededError
from google.genai import errors

from ads_agent.agents.gemini import PROVIDER, GeminiSettings, patient
from ads_agent.agents.gemini import agent as gemini_agent
from ads_agent.agents.gemini.agent import ANSWER_TOOL, GeminiReviewAgent
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.errors import (
    AdsAgentError,
    AuthError,
    ModelOutputError,
    ModelUnavailableError,
)
from tests.agents.contract import ANSWER, AgentContract, Scene, review_task
from tests.fakes import FakeGeminiRunner, gemini_event

FINISH_REASONS = {"declined": "SAFETY", "cut off": "MAX_TOKENS"}
FAILURES = {
    "wrong key": 401,
    "unknown model": 404,
    "too many requests": 429,
    "busy": 503,
    "other": 400,
}


def failure(fails: str) -> Exception:
    if fails == "no internet":
        return httpx2.ConnectError("no route")
    code = FAILURES[fails]
    kind = errors.ServerError if code >= 500 else errors.ClientError
    return kind(code, {"error": {"message": "no", "status": "SOME_STATUS"}})


class ScenePlayer(FakeGeminiRunner):
    """ADK's runner with a model that plays a scene."""

    def __init__(self, llm_agent: Any, scene: Scene) -> None:
        super().__init__(
            llm_agent,
            ANSWER,
            tool_calls=list(scene.looks_up),
            finish_reason=FINISH_REASONS.get(scene.ends, "STOP"),
            text=scene.says,
        )
        self.scene = scene

    async def run_async(self, **kwargs: Any) -> Any:
        if self.scene.fails:  # ADK tells of it in an event, and then raises it
            error = failure(self.scene.fails)
            yield gemini_event(error_code=getattr(error, "status", type(error).__name__))
            raise error
        async for event in super().run_async(**kwargs):
            yield event
        if self.scene.ends == "still looking":
            raise LlmCallsLimitExceededError("limit")


class Models:
    """The part of Google's client that the check of the key uses."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene

    def get(self, model: str) -> Any:
        if self.scene.fails:
            raise failure(self.scene.fails)
        return SimpleNamespace(display_name="Gemini Test", name=model)


def agent(scene: Scene, runners: list[ScenePlayer] | None = None) -> GeminiReviewAgent:
    def factory(llm_agent: Any) -> ScenePlayer:
        runner = ScenePlayer(llm_agent, scene)
        if runners is not None:
            runners.append(runner)
        return runner

    client = SimpleNamespace(models=Models(scene))
    return GeminiReviewAgent(GeminiSettings(), "g-test", runner_factory=factory, client=client)


class TestContract(AgentContract):
    provider = PROVIDER

    def agent(self, scene: Scene) -> GeminiReviewAgent:
        return agent(scene)


class TestRequest:
    def test_builds_a_real_adk_agent(self) -> None:
        llm_agent = agent(Scene()).build_agent(review_task())
        assert llm_agent.name == "ads_reviewer"
        assert llm_agent.static_instruction == "Review this account."
        assert [fn.__name__ for fn in llm_agent.tools] == [
            "get_finding",
            "get_campaign",
            "get_search_terms",
            "check_page",
        ]
        assert llm_agent.output_schema.__name__ == "ReviewAnswer"
        assert llm_agent.model.model == "gemini-3.8-flash"  # a Gemini model with our key
        assert llm_agent.generate_content_config.max_output_tokens == 16000

    def test_adk_reads_our_tool_schemas(self) -> None:
        from google.adk.tools import FunctionTool

        declaration = FunctionTool(review_task().tools.get_search_terms)._get_declaration()
        schema = declaration.parameters_json_schema
        assert schema["required"] == ["campaign_id"]
        assert schema["properties"]["limit"]["type"] == "integer"

    def test_what_the_runner_is_told(self) -> None:
        runners: list[ScenePlayer] = []
        scene = Scene(looks_up=(("get_campaign", {"campaign_id": "1"}),))
        usage = agent(scene, runners).review(review_task()).usage
        assert (usage.input_tokens, usage.output_tokens) == (1800, 500)  # thinking counts too
        (runner,) = runners
        assert runner.tool_results[0]["campaign"]["id"] == "1"  # ADK tools return dicts
        assert runner.runs[0]["run_config"].max_llm_calls == 12
        assert runner.closed

    def test_fenced_json_is_accepted(self) -> None:
        text = "```json\n" + json.dumps(ANSWER) + "\n```"
        assert agent(Scene(says=text)).review(review_task()).answer == ANSWER


class TestErrors:
    def test_the_model_has_a_name_to_show(self) -> None:
        assert agent(Scene()).check_access() == "Gemini Test"

    def test_an_empty_answer(self) -> None:
        with pytest.raises(ModelOutputError, match="no answer"):
            agent(Scene(says="")).review(review_task())

    def test_the_runner_is_closed_even_then(self) -> None:
        runners: list[ScenePlayer] = []
        with pytest.raises(AuthError):
            agent(Scene(fails="wrong key"), runners).review(review_task())
        assert runners[0].closed

    def test_a_brand_new_key_can_need_a_minute(self) -> None:
        with pytest.raises(AuthError, match="A brand-new key can need a minute"):
            agent(Scene(fails="wrong key")).check_access()

    def test_no_internet_is_one_sentence(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The real libraries, every call to a dead address on this computer."""
        for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, "http://127.0.0.1:9")
        real = GeminiReviewAgent(GeminiSettings(), "not-a-key")
        with pytest.raises(AdsAgentError, match=NO_CONNECTION):
            real.check_access()
        with pytest.raises(ModelUnavailableError, match=NO_CONNECTION):
            real.review(review_task())
        assert not caplog.records  # no stack trace in the owner's window


def limit(quota: str, **more: str) -> dict[str, Any]:
    """How Google says that a limit is reached."""
    kind = "type.googleapis.com/google.rpc."
    return {
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "You exceeded your current quota.",
            "details": [
                {"@type": f"{kind}QuotaFailure", "violations": [{"quotaId": quota}]},
                {"@type": f"{kind}RetryInfo", **more},
            ],
        }
    }


def spoken(*parts: dict[str, Any]) -> dict[str, Any]:
    """An answer of the Gemini API."""
    said = {"content": {"role": "model", "parts": list(parts)}, "finishReason": "STOP"}
    return {
        "candidates": [said],
        "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 200},
    }


GOOD = (200, spoken({"text": json.dumps(ANSWER)}))
BUSY = (503, {"error": {"code": 503, "message": "Overloaded."}})
LOOKS_UP = (200, spoken({"functionCall": {"name": "get_campaign", "args": {"campaign_id": "1"}}}))


class TestRealLibraries:
    """ADK and Google's client as they are, with a stand-in for the Gemini API behind them."""

    @pytest.fixture(autouse=True)
    def naps(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        naps: list[float] = []

        async def nap(seconds: float) -> None:
            naps.append(seconds)

        monkeypatch.setattr(patient, "sleep", nap)
        return naps

    def ask(self, *answers: Any) -> tuple[GeminiReviewAgent, list[dict[str, Any]]]:
        """``answers``: one for each request; the last one also for all that follow."""
        from google.genai import types

        asked: list[dict[str, Any]] = []

        def google(request: httpx2.Request) -> httpx2.Response:
            asked.append(json.loads(request.content))
            if "additional" in json.dumps(asked[-1]["generationConfig"]):
                # The real one refuses a form that forbids more fields (seen on 2026-12-24).
                unknown = {"code": 400, "message": 'Unknown name "additional_properties"'}
                return httpx2.Response(400, json={"error": unknown})
            status, body = answers[min(len(asked), len(answers)) - 1]
            return httpx2.Response(status, json=body)

        web = httpx2.AsyncClient(transport=httpx2.MockTransport(google))
        real = GeminiReviewAgent(GeminiSettings(), "g-test")
        build = real.build_agent

        def with_stand_in(task: Any) -> Any:
            llm_agent = build(task)
            llm_agent.model.client_kwargs["http_options"] = types.HttpOptions(
                httpx_async_client=web
            )
            return llm_agent

        real.build_agent = with_stand_in  # type: ignore[method-assign]
        return real, asked

    def test_a_question_without_tools_is_one_request(self) -> None:
        real, asked = self.ask(GOOD)
        assert real.review(review_task(max_calls=0)).answer == ANSWER
        (request,) = asked
        assert "tools" not in request
        assert request["generationConfig"]["responseMimeType"] == "application/json"
        assert set(request["generationConfig"]["responseSchema"]["properties"]) == set(ANSWER)

    def test_a_busy_google_is_asked_again(self, naps: list[float]) -> None:
        real, asked = self.ask(BUSY, BUSY, GOOD)
        heard: list[str] = []
        task = replace(review_task(max_calls=0), say=heard.append)
        assert real.review(task).answer == ANSWER
        assert naps == [30, 60]
        assert asked[0] == asked[1] == asked[2]
        why = "Too many people are using Gemini right now. Asking again in"
        assert heard == [f"{why} 30 seconds", "", f"{why} 60 seconds", ""]

    def test_what_it_found_out_before_is_not_lost(self, naps: list[float]) -> None:
        real, asked = self.ask(LOOKS_UP, BUSY, BUSY, GOOD)
        usage = real.review(task := review_task()).usage
        assert (usage.turns, task.tools.calls, len(asked)) == (2, ["get_campaign"], 4)
        assert asked[1] == asked[3] and "functionResponse" in json.dumps(asked[3])

    def test_google_says_itself_how_long(self, naps: list[float]) -> None:
        told = (429, limit("RequestsPerMinute", retryDelay="17.5s"))
        self.ask(told, told, GOOD)[0].review(review_task())
        assert naps == [18.5, 60]  # the second time its word wasn't enough

    @pytest.mark.parametrize(
        ("status", "body", "message", "tries"),
        [
            (429, limit("RequestsPerDayPerModel-FreeTier"), "free questions for today", 1),
            (429, limit("RequestsPerDayPerModel"), "Gemini's questions for today", 1),
            (
                429,
                limit("RequestsPerMinute", retryDelay="3600s"),
                "only a few questions a minute",
                1,
            ),
            (
                429,
                {"error": {"code": 429, "message": "Exhausted."}},
                "only a few questions a minute",
                5,
            ),
            (*BUSY, "Too many people are using Gemini", 5),
            (500, {"error": {"code": 500, "message": "Oops."}}, "Gemini has a problem", 5),
            (400, {"error": {"code": 400, "message": "Bad schema."}}, "400: Bad schema", 1),
        ],
    )
    def test_when_google_does_not_answer(
        self, status: int, body: dict[str, Any], message: str, tries: int, naps: list[float]
    ) -> None:
        real, asked = self.ask((status, body))
        with pytest.raises(ModelUnavailableError, match=message):
            real.review(review_task())
        assert len(asked) == tries  # each one can use up a free question
        assert naps == [30, 60, 120, 240][: tries - 1]

    def test_a_whole_review_has_ten_minutes_for_it(self, naps: list[float]) -> None:
        real, _ = self.ask(*[BUSY] * 4, LOOKS_UP, *[BUSY] * 4, GOOD)
        with pytest.raises(ModelUnavailableError, match="Too many people are using Gemini"):
            real.review(review_task())
        assert naps == [30, 60, 120, 240, 30, 60] and sum(naps) <= 600

    def test_whoever_listens_can_stop_it(self, naps: list[float]) -> None:
        """The owner started something else on the page."""

        def say(why: str) -> None:
            raise AdsAgentError("stopped")

        real, asked = self.ask(BUSY)
        with pytest.raises(AdsAgentError, match="stopped"):
            real.review(replace(review_task(), say=say))
        assert (len(asked), naps) == (1, [])

    @pytest.mark.parametrize("key", ["g-test", None])
    def test_a_question_that_is_never_answered(
        self, key: str | None, monkeypatch: pytest.MonkeyPatch, naps: list[float]
    ) -> None:
        """Google's library would wait forever (seen on 2026-12-25)."""
        monkeypatch.setattr(gemini_agent, "TIME_LIMIT", 0.3)
        monkeypatch.setattr(patient, "TRIES", 2)
        monkeypatch.setenv("GEMINI_API_KEY", "g-from-the-environment")
        with socket.create_server(("127.0.0.1", 0)) as silent:  # it takes calls and says nothing
            port = silent.getsockname()[1]
            monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{port}")
            with pytest.raises(ModelUnavailableError, match="didn't answer within 5 minutes"):
                GeminiReviewAgent(GeminiSettings(), key).review(review_task())
        assert naps == [30]

    def test_silent_minutes_count_as_waiting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Twice five minutes without a word, and it is enough."""
        clock = iter(range(0, 10_000, 300))
        monkeypatch.setattr(patient, "monotonic", lambda: next(clock))
        real, asked = self.ask(BUSY)
        with pytest.raises(ModelUnavailableError):
            real.review(review_task())
        assert len(asked) == 2

    def test_a_key_that_google_does_not_know(self) -> None:
        details = [{"reason": "API_KEY_INVALID"}]
        body = {"error": {"code": 400, "message": "API key not valid.", "details": details}}
        real, _ = self.ask((400, body))
        with pytest.raises(AuthError, match="rejected the API key"):
            real.review(review_task())


class TestRealAdkRunner:
    """The real ``InMemoryRunner`` and ADK event loop, with a stand-in model (no network)."""

    @pytest.mark.parametrize("via_answer_tool", [False, True])
    def test_end_to_end(self, via_answer_tool: bool) -> None:
        from google.adk.models.base_llm import BaseLlm
        from google.adk.models.llm_request import LlmRequest
        from google.adk.models.llm_response import LlmResponse
        from google.genai import types

        seen: list[LlmRequest] = []

        class StandIn(BaseLlm):
            model: str = "stand-in"

            async def generate_content_async(
                self, llm_request: LlmRequest, stream: bool = False
            ) -> Any:
                seen.append(llm_request)
                answered = any(
                    p.function_response for c in llm_request.contents for p in c.parts or []
                )
                if not answered:
                    call = types.FunctionCall(name="get_campaign", args={"campaign_id": "1"})
                    part = types.Part(function_call=call)
                elif via_answer_tool:
                    call = types.FunctionCall(name=ANSWER_TOOL, args=ANSWER)
                    part = types.Part(function_call=call)
                else:
                    part = types.Part(text=json.dumps(ANSWER))
                yield LlmResponse(
                    content=types.Content(role="model", parts=[part]),
                    usage_metadata=types.GenerateContentResponseUsageMetadata(
                        prompt_token_count=100, candidates_token_count=20
                    ),
                    finish_reason=types.FinishReason.STOP,
                )

        real = GeminiReviewAgent(GeminiSettings(), None)
        build = real.build_agent

        def with_stand_in(task: Any) -> Any:
            llm_agent = build(task)
            llm_agent.model = StandIn()
            return llm_agent

        real.build_agent = with_stand_in  # type: ignore[method-assign]
        outcome = real.review(review_task())
        assert outcome.answer == ANSWER
        assert outcome.usage.tool_calls == ["get_campaign"]
        declared = [
            d.name for t in seen[0].config.tools or [] for d in t.function_declarations or []
        ]
        assert {"get_finding", "get_campaign", "get_search_terms", "check_page"} <= set(declared)
        assert "Review this account." in str(seen[0].config.system_instruction)
