"""Conversion tracking: is there a goal to optimize for, and is it recording?

A primary conversion action with nothing recorded in the whole period may be broken
tracking or just a quiet month. When it is the only one for forms, or the only one for calls,
nobody can tell which keywords bring leads until that is clear (``analysis/evidence.py``).
"""

from __future__ import annotations

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.evidence import not_counted
from ads_agent.analysis.findings import Finding, finding_id
from ads_agent.report.wording import quoted


def run(inputs: CheckInputs) -> list[Finding]:
    actions = inputs.snapshot.conversion_actions
    if actions is None:
        return []  # not read in this run
    primary = [a for a in actions if a.primary]
    if not primary:
        return [
            Finding(
                id=finding_id("conversions", "no-primary"),
                check="conversions",
                severity="critical",
                title="No primary conversion action: bidding has no goal to aim at",
                facts={"enabled_actions": [a.name for a in actions]},
            )
        ]
    silent = [a for a in primary if a.conversions == 0]
    if not silent:
        return []
    title = f"Nothing recorded this period by {quoted(a.name for a in silent)}"
    if blind := bool(not_counted(inputs.snapshot)):
        title += ". Until it is clear why, no keyword can be judged by its conversions"
    return [
        Finding(
            id=finding_id("conversions", *sorted(a.id for a in silent)),
            check="conversions",
            severity="warning" if blind else "info",
            title=title,
            facts={
                "silent": [
                    {"name": a.name, "category": a.category, "type": a.type} for a in silent
                ],
                "recording": [
                    {"name": a.name, "conversions": a.conversions}
                    for a in primary
                    if a.conversions > 0
                ],
            },
        )
    ]
