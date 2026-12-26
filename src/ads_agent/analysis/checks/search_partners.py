"""Campaigns paying for Google's search partner sites without getting conversions there.

Search partners (other sites that show Google search ads) are on by default and are
easy to miss. When they cost money and bring nothing while Google Search converts,
turning them off is a cheap, reversible fix.
"""

from __future__ import annotations

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id

PARTNERS = "SEARCH_PARTNERS"


def run(inputs: CheckInputs) -> list[Finding]:
    rules = inputs.rules
    findings = []
    for c in inputs.snapshot.campaigns:
        partners = c.by_network.get(PARTNERS)
        if (
            c.status != "ENABLED"
            or not c.search_partners
            or partners is None
            or partners.conversions > 0
            or partners.cost < rules.min_cost_to_flag_search_term
            or c.id in rules.protected_campaign_ids
        ):
            continue
        google = c.by_network.get("SEARCH")
        findings.append(
            Finding(
                id=finding_id("search_partners", c.id),
                check="search_partners",
                severity="warning",
                title=(
                    f"'{c.name}': search partners cost {partners.cost:.2f} "
                    f"({partners.clicks} clicks) with no conversion"
                ),
                facts={
                    "campaign_id": c.id,
                    "campaign_name": c.name,
                    "partners": partners.model_dump(),
                    "google_search": google.model_dump() if google else None,
                    "share_of_cost": round(partners.cost / c.current.cost, 2)
                    if c.current.cost
                    else None,
                },
                allowed_actions=["set_search_partners"],
            )
        )
    return findings
