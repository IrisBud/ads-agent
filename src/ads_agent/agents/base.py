"""What every company's agent gets and gives back.

The shared code builds a ``ReviewTask``: the fixed system prompt, the run's facts as
JSON, the read-only tools and the answer schema. An agent runs its company's own tool
loop over it and returns a ``ReviewOutcome``: the answer as a dict and what the run
cost. From there the shared code takes over again (policy check, plan, report).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from ads_agent.agents.tools import ReviewTools

Say = Callable[[str], None]


def silent(_: str) -> None:
    """For when nobody is looking."""


@dataclass
class ReviewTask:
    system: str
    user: str
    tools: ReviewTools
    schema: dict[str, Any]
    say: Say = silent
    """Tells the owner what the agent waits for, without the last full stop. "" when it goes on."""


@dataclass
class AgentUsage:
    """What one review cost and how it ran, for the run's trace."""

    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    turns: int = 0
    tool_calls: list[str] = field(default_factory=list)
    seconds: float = 0.0
    stop_reason: str | None = None
    request_id: str | None = None


@dataclass
class ReviewOutcome:
    answer: dict[str, Any]
    usage: AgentUsage


class ReviewAgent(Protocol):
    provider: str
    model: str

    def check_access(self) -> str:
        """Prove the key works without spending tokens; return the model's display name."""
        ...

    def review(self, task: ReviewTask) -> ReviewOutcome:
        """Run the tool loop and return the answer, parsed but not yet policy-checked."""
        ...
