"""Claude: what every agent must do, and what is special about Anthropic's library."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

anthropic = pytest.importorskip("anthropic")

import httpx2  # noqa: E402

from ads_agent.agents.claude import PROVIDER, ClaudeSettings  # noqa: E402
from ads_agent.agents.claude import agent as claude  # noqa: E402
from ads_agent.agents.claude.agent import FALLBACK_BETA, ClaudeReviewAgent  # noqa: E402
from ads_agent.errors import (  # noqa: E402
    AuthError,
    ModelUnavailableError,
    NotConfiguredError,
)
from ads_agent.llm.prompts import RESPONSE_SCHEMA  # noqa: E402
from tests.agents.contract import AgentContract, Scene, review_task  # noqa: E402
from tests.fakes import FakeAnthropic  # noqa: E402

STOP_REASONS = {
    "done": "end_turn",
    "declined": "refusal",
    "cut off": "max_tokens",
    "still looking": "tool_use",
}
FAILURES = {
    "wrong key": (anthropic.AuthenticationError, 401),
    "unknown model": (anthropic.NotFoundError, 404),
    "too many requests": (anthropic.RateLimitError, 429),
    "busy": (anthropic.InternalServerError, 529),
    "other": (anthropic.BadRequestError, 400),
}


def failure(fails: str) -> Exception:
    request = httpx2.Request("POST", "https://api.test")
    if fails == "no internet":
        return anthropic.APIConnectionError(request=request)
    kind, status = FAILURES[fails]
    return kind("no", response=httpx2.Response(status, request=request), body=None)


def agent(fake: FakeAnthropic, **settings: Any) -> ClaudeReviewAgent:
    return ClaudeReviewAgent(ClaudeSettings(**settings), None, client=fake)


class TestContract(AgentContract):
    provider = PROVIDER

    def agent(self, scene: Scene) -> ClaudeReviewAgent:
        fake = FakeAnthropic(
            text=scene.says,
            stop_reason=STOP_REASONS[scene.ends],
            tool_calls=list(scene.looks_up),
        )
        if scene.fails:

            def fail(*args: Any, **kwargs: Any) -> None:
                raise failure(str(scene.fails))

            fake.beta.messages.tool_runner = fake.beta.messages.create = fail
            fake.models.retrieve = fail
        return agent(fake)


class TestRequest:
    def test_shape(self) -> None:
        fake = FakeAnthropic()
        usage = agent(fake, effort="medium").review(review_task()).usage
        assert (usage.input_tokens, usage.output_tokens) == (1200, 300)
        assert (usage.request_id, usage.stop_reason) == ("req_test", "end_turn")
        request = fake.requests[0]
        assert request["model"] == "claude-opus-5-5"
        assert request["system"] == "Review this account."
        assert request["output_config"] == {
            "effort": "medium",
            "format": {"type": "json_schema", "schema": RESPONSE_SCHEMA},
        }
        assert request["betas"] == [FALLBACK_BETA] and request["fallbacks"] == "default"
        assert request["messages"] == [{"role": "user", "content": "Facts (JSON):\n{}"}]
        assert request["max_iterations"] == 12
        assert "thinking" not in request  # adaptive is the default on this model

    def test_a_question_without_tools_is_a_plain_request(self) -> None:
        fake = FakeAnthropic()
        agent(fake).review(review_task(max_calls=0))
        (request,) = fake.requests
        assert not {"tools", "max_iterations", "cache_control"} & set(request)
        assert request["output_config"]["format"]["schema"] == RESPONSE_SCHEMA

    def test_a_busy_claude_is_asked_again(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Anthropic's library does that by itself, for each request. Here it is the real one."""
        asked: list[httpx2.Request] = []

        def busy(request: httpx2.Request) -> httpx2.Response:
            asked.append(request)
            return httpx2.Response(529, json={"error": {"type": "overloaded_error"}})

        web = httpx2.Client(transport=httpx2.MockTransport(busy))
        real = anthropic.Anthropic
        monkeypatch.setattr(claude.anthropic, "Anthropic", lambda **kw: real(**kw, http_client=web))
        monkeypatch.setattr("time.sleep", lambda seconds: None)
        with pytest.raises(ModelUnavailableError, match="Too many people are using Claude"):
            ClaudeReviewAgent(ClaudeSettings(), "sk-ant-test").review(review_task())
        assert len(asked) == 5

    def test_a_tool_answers_in_json(self) -> None:
        fake = FakeAnthropic(tool_calls=[("get_campaign", {"campaign_id": "1"})])
        usage = agent(fake).review(review_task()).usage
        assert usage.input_tokens == 2400  # both turns
        result = json.loads(fake.tool_results[0])  # a Claude tool result is text: JSON
        assert result["campaign"]["id"] == "1"

    def test_the_tool_schema_comes_from_the_shared_method(self) -> None:
        fake = FakeAnthropic()
        agent(fake).review(review_task())
        tool = next(t for t in fake.requests[0]["tools"] if t.name == "get_search_terms")
        schema = tool.to_dict()["input_schema"]
        assert schema["required"] == ["campaign_id"]
        assert schema["properties"]["limit"]["type"] == "integer"


class TestErrors:
    def test_the_model_has_a_name_to_show(self) -> None:
        assert agent(FakeAnthropic()).check_access() == "Claude Test"

    def test_no_credits_says_where_to_add_them(self) -> None:
        response = httpx2.Response(400, request=httpx2.Request("POST", "https://api.test"))
        fake = FakeAnthropic()

        def fail(**kwargs: Any) -> None:
            raise anthropic.BadRequestError(
                "Your credit balance is too low to access the Anthropic API.",
                response=response,
                body=None,
            )

        fake.beta.messages.tool_runner = fail
        with pytest.raises(ModelUnavailableError, match=r"platform\.claude\.com/spending/billing"):
            agent(fake).review(review_task())

    @pytest.mark.parametrize(
        ("status", "text", "message"),
        [
            (401, "invalid x-api-key", "Copy it again"),
            (404, "model: claude-opus-5-5", "can't use the model claude-opus-5-5"),
            (400, "This API key is not scoped to a workspace, so ...", "Scope is a workspace"),
            (403, "Your request is not allowed", "Claude answered 403: Your request"),
        ],
    )
    def test_a_key_that_does_not_work_is_explained(
        self, status: int, text: str, message: str
    ) -> None:
        """The real library, answered by a stand-in for the API."""
        request = httpx2.Request("GET", "https://api.test")
        client = anthropic.Anthropic(
            api_key="sk-ant-test",
            max_retries=0,
            http_client=httpx2.Client(
                transport=httpx2.MockTransport(
                    lambda _: httpx2.Response(
                        status, request=request, json={"error": {"message": text}}
                    )
                )
            ),
        )
        with pytest.raises(AuthError, match=message):
            ClaudeReviewAgent(ClaudeSettings(), None, client=client).check_access()

    def test_no_credential_says_how_to_sign_in(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "none"))
        for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
            monkeypatch.delenv(name, raising=False)
        with pytest.raises(NotConfiguredError, match="isn't connected") as error:
            ClaudeReviewAgent(ClaudeSettings(), None)
        assert error.value.command == "setup --only model"

    def test_a_client_without_any_credential_is_refused_up_front(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        empty = SimpleNamespace(api_key=None, auth_token=None, credentials=None)
        monkeypatch.setattr(claude.anthropic, "Anthropic", lambda **kw: empty)
        with pytest.raises(NotConfiguredError, match="isn't connected"):
            ClaudeReviewAgent(ClaudeSettings(), None)
        with_key = SimpleNamespace(api_key="sk-ant-test", auth_token=None, credentials=None)
        monkeypatch.setattr(claude.anthropic, "Anthropic", lambda **kw: with_key)
        assert ClaudeReviewAgent(ClaudeSettings(), "sk-ant-test").model == "claude-opus-5-5"
