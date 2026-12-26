"""ChatGPT, from OpenAI: the place is ready, but nobody has written the agent yet.

Without ``build`` the setup doesn't offer it. README.md in this folder says what is missing and
what is known about OpenAI's side.
"""

from __future__ import annotations

from ads_agent.agents.provider import ModelSettings, Provider


class ChatGPTSettings(ModelSettings):
    model: str = "gpt-6.2-sol"


PROVIDER = Provider(
    name="chatgpt",
    title="ChatGPT",
    company="OpenAI",
    library="agents",  # what the package openai-agents is called in an import
    settings=ChatGPTSettings,
    secret="openai_api_key",
    env=("OPENAI_API_KEY",),
)
