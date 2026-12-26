"""Campaigns that spend (nearly) their whole budget while bringing conversions.

Budgets are money, so this check only reports. The model never proposes a budget;
the owner changes it with ``ads-agent edit``.
"""

from __future__ import annotations

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id

LIMITED_SHARE = 0.95


def run(inputs: CheckInputs) -> list[Finding]:
    snap = inputs.snapshot
    days = snap.current.days
    findings = []
    for c in snap.campaigns:
        if c.status != "ENABLED" or not c.daily_budget:
            continue
        possible = c.daily_budget * days
        share = c.current.cost / possible if possible else 0
        if share >= LIMITED_SHARE and c.current.conversions > 0:
            findings.append(
                Finding(
                    id=finding_id("budget", c.id),
                    check="budgets",
                    severity="info",
                    title=f"'{c.name}' used {share:.0%} of its budget and is converting",
                    facts={
                        "campaign_id": c.id,
                        "campaign_name": c.name,
                        "daily_budget": c.daily_budget,
                        "spend": c.current.cost,
                        "days": days,
                        "conversions": c.current.conversions,
                        "cost_per_conversion": c.current.cost_per_conversion,
                    },
                )
            )
    return findings
