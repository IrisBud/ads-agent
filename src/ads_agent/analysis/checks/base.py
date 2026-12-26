"""What every check receives."""

from __future__ import annotations

from dataclasses import dataclass, field

from ads_agent.config import Rules
from ads_agent.site.page_check import PageCheck
from ads_agent.snapshot.models import Snapshot


@dataclass(frozen=True)
class CheckInputs:
    snapshot: Snapshot
    rules: Rules
    page_checks: list[PageCheck] = field(default_factory=list)

    def is_protected_text(self, text: str) -> bool:
        lowered = text.lower()
        return any(word.lower() in lowered for word in self.rules.protected_keywords)
