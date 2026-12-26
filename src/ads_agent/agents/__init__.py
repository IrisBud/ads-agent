"""Agents: where the code splits by the company whose model the owner chose.

Everything before (reading accounts, code checks, facts, read-only tools) and after
(policy check, plan, dry run, approval, apply, read-back) is shared. Only the review
itself, the tool loop with the model, lives in a company's own folder:

    agents/claude/    Anthropic's Python SDK, Messages API tool runner
    agents/gemini/    Google's Agent Development Kit (ADK)
    agents/chatgpt/   the place for OpenAI; nobody has written it yet

What belongs to a company is in its folder, and nowhere else: the folder describes itself
(``PROVIDER`` in its ``__init__.py``), and the list below is all the rest of the program knows. Its
library is an optional extra, loaded only when chosen, so an owner installs just one company's.
``library.py`` fetches it. How to add a company: README.md in this folder.
"""

from __future__ import annotations

from ads_agent.agents.base import AgentUsage, ReviewAgent, ReviewOutcome, ReviewTask
from ads_agent.agents.chatgpt import PROVIDER as CHATGPT
from ads_agent.agents.claude import PROVIDER as CLAUDE
from ads_agent.agents.gemini import PROVIDER as GEMINI
from ads_agent.agents.library import missing
from ads_agent.agents.provider import ModelSettings, Provider
from ads_agent.agents.tools import ReviewTools
from ads_agent.config import Secrets, Settings
from ads_agent.errors import NotConfiguredError

PROVIDERS: tuple[Provider, ...] = (CLAUDE, GEMINI, CHATGPT)
"""Every company's folder, in the order the setup shows them."""

SETUP = "setup --only model"


def offered() -> list[Provider]:
    """The companies an owner can choose now."""
    return [p for p in PROVIDERS if p.ready]


def offered_names() -> str:
    """The same for a sentence: "Claude or Gemini"."""
    *others, last = [p.title for p in offered()]
    return f"{', '.join(others)} or {last}" if others else last


def find(name: str) -> Provider:
    """The company that settings.json names."""
    for provider in PROVIDERS:
        if provider.name == name:
            return provider
    raise NotConfiguredError(
        f'Your settings name the AI model "{name}", and I don\'t know that one.', command=SETUP
    )


def build_agent(settings: Settings, secrets: Secrets) -> ReviewAgent:
    """The agent of the owner's chosen company, with its key from secrets or env."""
    provider = find(settings.agent.provider)
    if provider.build is None:
        raise NotConfiguredError(
            f"{provider.label} doesn't work with Ads Agent yet. Choose {offered_names()}.",
            command=SETUP,
        )
    try:
        return provider.build(provider.settings_in(settings), provider.key_in(secrets))
    except ImportError as exc:
        raise missing(provider) from exc


__all__ = [
    "PROVIDERS",
    "AgentUsage",
    "ModelSettings",
    "Provider",
    "ReviewAgent",
    "ReviewOutcome",
    "ReviewTask",
    "ReviewTools",
    "build_agent",
    "find",
    "offered",
    "offered_names",
]
