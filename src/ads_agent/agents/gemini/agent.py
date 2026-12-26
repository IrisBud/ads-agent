"""The Gemini agent: Google's Agent Development Kit (ADK 2.x), run in this process.

Why this surface (researched 2026-12-13, details in docs/agents.md):
- ADK (``google-adk``, open source, GA since 2.0) is Google's framework for building
  an agent with your own tools. ``LlmAgent`` takes plain Python functions as tools
  and a pydantic ``output_schema`` for the final answer, and ``InMemoryRunner`` runs
  the loop locally: nothing is hosted elsewhere.
- The Antigravity SDK (``google-antigravity``) runs Antigravity's coding-agent harness
  (a bundled binary with file and shell tools). It is alpha (0.1.x), and this review
  needs four narrow read tools, so it fits a later website-code agent better.
- The Gemini API's managed agents run in Google's cloud: not local.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx2
from google.adk.agents import LlmAgent
from google.adk.agents.invocation_context import LlmCallsLimitExceededError
from google.adk.agents.run_config import RunConfig
from google.adk.runners import InMemoryRunner
from google.genai import Client, errors, types

from ads_agent.agents.base import AgentUsage, ReviewOutcome, ReviewTask
from ads_agent.agents.gemini import GeminiSettings
from ads_agent.agents.gemini.patient import TIME_LIMIT, PatientGemini, in_words
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.errors import AdsAgentError, AuthError, ModelOutputError
from ads_agent.llm.prompts import ReviewAnswer

APP_NAME = "ads_agent"
USER_ID = "owner"
REFUSALS = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}
# On the Gemini API (an AI Studio key), ADK can't send a response schema together with
# tools, so it gives the model this extra tool and turns its call into the final answer.
# On Vertex AI the schema is sent natively. Either way the answer arrives as JSON text.
ANSWER_TOOL = "set_model_response"

RunnerFactory = Callable[[LlmAgent], Any]


class GeminiReviewAgent:
    provider = "gemini"

    def __init__(
        self,
        settings: GeminiSettings,
        api_key: str | None,
        *,
        runner_factory: RunnerFactory | None = None,
        client: Any = None,
    ) -> None:
        self.settings = settings
        self.model = settings.model
        self._api_key = api_key
        self._runner_factory = runner_factory or (
            lambda agent: InMemoryRunner(agent=agent, app_name=APP_NAME)
        )
        self._client = client

    def check_access(self) -> str:
        """Confirm the key works without spending tokens: look up the configured model."""
        client = self._client or (Client(api_key=self._api_key) if self._api_key else Client())
        try:
            model = client.models.get(model=self.model)
        except errors.ClientError as exc:
            if exc.code == 404:
                raise AuthError(f"This key can't use the model {self.model}.") from exc
            raise AuthError(
                f"Gemini doesn't accept this key ({exc.code}). "
                "A brand-new key can need a minute. Otherwise copy it again."
            ) from exc
        except httpx2.TransportError as exc:
            raise AdsAgentError(NO_CONNECTION) from exc
        return str(model.display_name or model.name)

    def build_agent(self, task: ReviewTask) -> LlmAgent:
        way_in: dict[str, Any] = {"http_options": types.HttpOptions(timeout=int(TIME_LIMIT * 1000))}
        if self._api_key:
            way_in["api_key"] = self._api_key
        return LlmAgent(
            name="ads_reviewer",
            description="Reviews a small business's Google Ads account for its owner.",
            model=PatientGemini(model=self.model, client_kwargs=way_in, say=task.say),
            static_instruction=task.system,  # sent as is: no {placeholders}, caches well
            tools=list(task.tools.functions()),
            output_schema=ReviewAnswer,
            generate_content_config=types.GenerateContentConfig(
                max_output_tokens=self.settings.max_output_tokens
            ),
        )

    def review(self, task: ReviewTask) -> ReviewOutcome:
        with _quiet():
            return asyncio.run(self._review(task))

    async def _review(self, task: ReviewTask) -> ReviewOutcome:
        started = time.monotonic()
        usage = AgentUsage(provider="gemini", model=self.model)
        runner = self._runner_factory(self.build_agent(task))
        final_text = ""
        failed: tuple[str, str | None] | None = None
        try:
            session = await runner.session_service.create_session(
                app_name=APP_NAME, user_id=USER_ID
            )
            message = types.Content(role="user", parts=[types.Part(text=task.user)])
            events = runner.run_async(
                user_id=USER_ID,
                session_id=session.id,
                new_message=message,
                run_config=RunConfig(max_llm_calls=task.tools.max_calls + 2),
            )
            async for event in events:
                usage.tool_calls += [
                    c.name or "?"
                    for c in event.get_function_calls()
                    if c.name != ANSWER_TOOL  # ADK's own tool that carries the answer
                ]
                if event.usage_metadata:
                    usage.turns += 1
                    meta = event.usage_metadata
                    usage.input_tokens += meta.prompt_token_count or 0
                    usage.output_tokens += (meta.candidates_token_count or 0) + (
                        meta.thoughts_token_count or 0
                    )
                reason = _reason(event)
                if reason:
                    usage.stop_reason = reason
                if event.error_code and event.error_code not in ("STOP",):
                    # Of an error in the call itself ADK tells here first and raises it after
                    # that, with all of its details. So see whether one comes.
                    failed = (event.error_code, event.error_message)
                if event.is_final_response() and event.content and event.content.parts:
                    final_text = "".join(p.text or "" for p in event.content.parts)
        except LlmCallsLimitExceededError as exc:
            raise ModelOutputError(
                "Gemini was still looking things up when its turns ran out."
            ) from exc
        except (errors.APIError, httpx2.TransportError, TimeoutError) as exc:
            raise in_words(exc) from exc
        finally:
            close = getattr(runner, "close", None)
            if close:
                await close()

        usage.seconds = round(time.monotonic() - started, 2)
        code, details = failed or (usage.stop_reason, None)
        if code in REFUSALS:
            raise ModelOutputError("Gemini declined this request; nothing was proposed.")
        if code == "MAX_TOKENS":
            raise ModelOutputError("Gemini's answer was cut off; raise gemini.max_output_tokens.")
        if failed:
            raise ModelOutputError(f"Gemini stopped with {code}: {details or 'no details'}")
        return ReviewOutcome(answer=_parse(final_text), usage=usage)


def _reason(event: Any) -> str | None:
    reason = getattr(event, "finish_reason", None)
    if reason is None:
        return None
    return str(getattr(reason, "name", reason))


@contextmanager
def _quiet() -> Iterator[None]:
    """ADK logs a failed call with its whole stack trace. The owner gets one sentence instead."""
    loggers = [logging.getLogger(name) for name in ("google_adk", "asyncio")]
    before = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.CRITICAL + 1)
    try:
        yield
    finally:
        for logger, level in zip(loggers, before, strict=True):
            logger.setLevel(level)


def _parse(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):  # a fenced block, if the model adds one
        text = text.strip("`").removeprefix("json").strip()
    if not text:
        raise ModelOutputError("Gemini returned no answer.")
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelOutputError("Gemini's answer was not valid JSON.") from exc
    if not isinstance(answer, dict):
        raise ModelOutputError("Gemini's answer was not a JSON object.")
    return answer
