"""Gemini, from Google. The agent is in ``agent.py``; this file only describes the company.

Nothing here loads Google's library: the owner may have chosen another company.
"""

from __future__ import annotations

from ads_agent.agents.base import ReviewAgent
from ads_agent.agents.provider import ModelSettings, Provider


class GeminiSettings(ModelSettings):
    model: str = "gemini-3.8-flash"


def _build(settings: GeminiSettings, key: str | None) -> ReviewAgent:
    from ads_agent.agents.gemini.agent import GeminiReviewAgent

    return GeminiReviewAgent(settings, key)


PROVIDER = Provider(
    name="gemini",
    title="Gemini",
    company="Google",
    library="google.adk",
    settings=GeminiSettings,
    secret="gemini_api_key",
    env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    key_help=(
        "Gemini needs a key: a long line of letters that works like a password.\n"
        "  1. Open https://aistudio.google.com/apikey and sign in with your Google account.\n"
        "  2. Click Create API key and copy the key.\n"
        "  3. Paste it below. Nothing shows while you paste; that's normal.\n"
        "There is a free level. On it, Google may use what it gets to improve its products."
    ),
    small="gemini-3.5-flash-lite",
    build=_build,
)
