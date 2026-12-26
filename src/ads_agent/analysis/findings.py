"""A finding is one fact the code found worth a look, with the numbers behind it.

Findings say which actions are allowed for them. The model can only propose a
change that answers a finding and uses one of its allowed actions.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from pydantic import BaseModel, Field

Severity = Literal["info", "warning", "critical"]


class Finding(BaseModel):
    id: str
    check: str = Field(description="Name of the check that produced it")
    severity: Severity
    title: str
    facts: dict[str, Any] = Field(description="Exact numbers and ids, straight from the snapshot")
    allowed_actions: list[str] = Field(default_factory=list)


class Findings(BaseModel):
    run_id: str
    items: list[Finding] = Field(default_factory=list)

    def get(self, finding_id: str | None) -> Finding | None:
        return next((f for f in self.items if f.id == finding_id), None)


def finding_id(check: str, *parts: object) -> str:
    """Stable id: the same problem gets the same id in every run."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:10]
    return f"{check}-{digest}"
