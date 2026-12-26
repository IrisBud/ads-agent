"""The Claude agent: Anthropic's Python SDK, Messages API, tool runner.

Why this surface (researched 2026-12-13, details in docs/agents.md):
- The SDK's tool runner (``client.beta.messages.tool_runner``) runs the tool loop in
  this process, over tools we define. Nothing is hosted elsewhere, which fits "runs
  only on the owner's computer".
- The Claude Agent SDK is Claude Code as a library: built-in file, shell and web tools
  for coding agents. This review needs four narrow read tools and no shell, so it
  would add a binary and powers we'd only switch off. It fits a later website-code
  agent better.
- Managed Agents hosts the loop and a sandbox at Anthropic: not local.

The answer comes back as structured output (``output_config.format``) in the same
request that offers the tools, so the final message is the JSON plan.
"""

from __future__ import annotations

import functools
import json
import time
from collections.abc import Callable
from typing import Any

import anthropic
from anthropic import beta_tool

from ads_agent.agents.base import AgentUsage, ReviewOutcome, ReviewTask
from ads_agent.agents.claude import ClaudeSettings
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.errors import (
    AdsAgentError,
    AuthError,
    ModelOutputError,
    ModelUnavailableError,
    NotConfiguredError,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
SETUP = "setup --only model"
RETRIES = 4  # when Claude is too busy; Anthropic's library makes the pauses, 7 seconds in all
NO_CREDENTIAL = "Claude isn't connected on this computer yet."
WHOLE_ORGANIZATION = (
    "This key was made with the Scope Organization, which doesn't work here. "
    "Make a new one whose Scope is a workspace."
)
NO_CREDITS = (
    "Your Claude account has no credit left, so nothing was suggested. Add some, from $5: "
    "https://platform.claude.com/spending/billing (the Max, Ultra and Team plans include "
    "credit each month; you claim it on claude.ai under Settings, Billing)."
)


class ClaudeReviewAgent:
    provider = "claude"

    def __init__(
        self, settings: ClaudeSettings, api_key: str | None, *, client: Any = None
    ) -> None:
        self.settings = settings
        self.model = settings.model
        if client is not None:
            self._client = client
            return
        try:
            # api_key=None lets the SDK find a credential itself: the ANTHROPIC_API_KEY env
            # var, or the browser sign-in from `ant auth login`.
            self._client = (
                anthropic.Anthropic(api_key=api_key, max_retries=RETRIES)
                if api_key
                else anthropic.Anthropic(max_retries=RETRIES)
            )
        except anthropic.CredentialsError as exc:
            raise NotConfiguredError(NO_CREDENTIAL, command=SETUP) from exc
        client = self._client
        if not (client.api_key or client.auth_token or getattr(client, "credentials", None)):
            # Otherwise the first request fails with a bare "Could not resolve
            # authentication method".
            raise NotConfiguredError(NO_CREDENTIAL, command=SETUP)

    def check_access(self) -> str:
        """Confirm the key works without spending tokens: look up the configured model."""
        try:
            model = self._client.models.retrieve(self.model)
        except anthropic.AuthenticationError as exc:
            raise AuthError("Claude doesn't accept this key. Copy it again, or make one.") from exc
        except anthropic.NotFoundError as exc:
            raise AuthError(f"This key can't use the model {self.model}.") from exc
        except anthropic.APIConnectionError as exc:
            raise AdsAgentError(NO_CONNECTION) from exc
        except anthropic.APIStatusError as exc:
            if "not scoped to a workspace" in exc.message:
                raise AuthError(WHOLE_ORGANIZATION) from exc
            raise AuthError(f"Claude answered {exc.status_code}: {_sentence(exc)}") from exc
        return str(model.display_name)

    def review(self, task: ReviewTask) -> ReviewOutcome:
        started = time.monotonic()
        usage = AgentUsage(provider="claude", model=self.model)
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.settings.max_output_tokens,
            "system": task.system,
            "messages": [{"role": "user", "content": task.user}],
            "output_config": {
                "effort": self.settings.effort,
                "format": {"type": "json_schema", "schema": task.schema},
            },
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }
        tools = [_as_claude_tool(fn) for fn in task.tools.functions()]
        messages = self._client.beta.messages
        final = None
        try:
            if tools:
                answers = messages.tool_runner(
                    **request,
                    tools=tools,
                    cache_control={"type": "ephemeral"},  # the loop resends the same prefix
                    max_iterations=task.tools.max_calls + 2,
                )
            else:
                answers = [messages.create(**request)]
            for message in answers:
                final = message
                usage.turns += 1
                usage.input_tokens += message.usage.input_tokens
                usage.output_tokens += message.usage.output_tokens
                usage.tool_calls += [b.name for b in message.content if b.type == "tool_use"]
        except anthropic.AuthenticationError as exc:
            raise AuthError("Claude rejected the API key.", command=SETUP) from exc
        except anthropic.APIStatusError as exc:
            raise _in_words(exc) from exc
        except anthropic.APIConnectionError as exc:
            raise ModelUnavailableError(NO_CONNECTION) from exc

        usage.seconds = round(time.monotonic() - started, 2)
        if final is None:
            raise ModelOutputError("Claude returned nothing.")
        usage.model = final.model
        usage.stop_reason = final.stop_reason
        usage.request_id = getattr(final, "_request_id", None)
        return ReviewOutcome(answer=_parse(final), usage=usage)


def _in_words(exc: anthropic.APIStatusError) -> ModelUnavailableError:
    """What the owner reads when Anthropic doesn't answer."""
    if exc.status_code == 429:
        return ModelUnavailableError(
            "Claude allows only a few questions a minute. Try again later."
        )
    if exc.status_code == 529:
        return ModelUnavailableError("Too many people are using Claude right now. Try again later.")
    if exc.status_code >= 500:
        return ModelUnavailableError("Claude has a problem right now. Try again later.")
    if "credit balance" in str(exc.message).lower():
        return ModelUnavailableError(NO_CREDITS)
    return ModelUnavailableError(f"Claude API error {exc.status_code}: {_sentence(exc)}")


def _sentence(exc: anthropic.APIStatusError) -> str:
    """What the API said, without the technical wrapping the library puts around it."""
    error = exc.body.get("error") if isinstance(exc.body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return str(message or exc.message)


def _as_claude_tool(fn: Callable[..., dict[str, Any]]) -> Any:
    """Our tools return dicts; a Claude tool result is text, so send the dict as JSON.

    ``functools.wraps`` keeps the name, docstring and signature, so the SDK builds the
    same schema and still validates the arguments against the real types.
    """

    @functools.wraps(fn)
    def call(*args: Any, **kwargs: Any) -> str:
        return json.dumps(fn(*args, **kwargs), ensure_ascii=False)

    return beta_tool(call)


def _parse(final: Any) -> dict[str, Any]:
    if final.stop_reason == "refusal":
        raise ModelOutputError("Claude declined this request; nothing was proposed.")
    if final.stop_reason == "max_tokens":
        raise ModelOutputError("Claude's answer was cut off; raise claude.max_output_tokens.")
    if final.stop_reason == "tool_use":
        raise ModelOutputError("Claude was still looking things up when its turns ran out.")
    text = next((block.text for block in final.content if block.type == "text"), "")
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelOutputError("Claude's answer was not valid JSON.") from exc
    if not isinstance(answer, dict):
        raise ModelOutputError("Claude's answer was not a JSON object.")
    return answer
