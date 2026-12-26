"""Claude, from Anthropic. The agent is in ``agent.py``; this file only describes the company.

Nothing here loads Anthropic's library: the owner may have chosen another company.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from ads_agent.agents.base import ReviewAgent
from ads_agent.agents.provider import ModelSettings, Provider, SignIn


class ClaudeSettings(ModelSettings):
    model: str = "claude-opus-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"


def has_console_sign_in() -> bool:
    """Whether `ant auth login` left a sign-in profile here. Checks the file exists; never
    reads it. The SDK finds and uses that sign-in by itself when no API key is set."""
    root = os.environ.get("ANTHROPIC_CONFIG_DIR") or str(Path.home() / ".config" / "anthropic")
    profile = os.environ.get("ANTHROPIC_PROFILE") or "default"
    return (Path(root) / "configs" / f"{profile}.json").exists()


def _build(settings: ClaudeSettings, key: str | None) -> ReviewAgent:
    from ads_agent.agents.claude.agent import ClaudeReviewAgent

    return ClaudeReviewAgent(settings, key)


PROVIDER = Provider(
    name="claude",
    title="Claude",
    company="Anthropic",
    library="anthropic",
    settings=ClaudeSettings,
    secret="anthropic_api_key",
    env=("ANTHROPIC_API_KEY",),
    key_help=(
        "Claude needs a key: a long line of letters that works like a password.\n"
        "  1. Open https://platform.claude.com/keys/api-keys and sign in, or make an account.\n"
        "  2. Click Create key. If it first offers other ways to connect, click Somewhere else.\n"
        "     Expires: Never. Linked account: you. Scope: a workspace, not Organization.\n"
        "  3. Copy the key and paste it below. Nothing shows while you paste; that's normal.\n"
        "You pay Anthropic in advance, from $5: https://platform.claude.com/spending/billing\n"
        "(Already using Anthropic's ant command? Run ant auth login, then this step again.)"
    ),
    sign_in=SignIn("Console sign-in", has_console_sign_in),
    build=_build,
)
