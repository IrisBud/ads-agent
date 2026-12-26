"""Changes that came from Google's suggestions or automation, not typed in by hand.

A suggestion counts whether Google applied it or a person pressed "Apply": either way it is
worth knowing, because Google's suggestions often raise spend."""

from __future__ import annotations

from collections import Counter

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id

AUTOMATED_CLIENTS = {
    "GOOGLE_ADS_RECOMMENDATIONS",
    "GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION",
    "GOOGLE_ADS_AUTOMATED_RULE",
    "INTERNAL_TOOL",
}


def run(inputs: CheckInputs) -> list[Finding]:
    automated = [c for c in inputs.snapshot.changes if c.client_type in AUTOMATED_CLIENTS]
    if not automated:
        return []
    by_client = Counter(c.client_type for c in automated)
    by_type = Counter(c.resource_type for c in automated)
    return [
        Finding(
            id=finding_id("account_changes", automated[0].changed_at, len(automated)),
            check="account_changes",
            severity="warning",
            title=(
                f"{len(automated)} changes in the last 30 days came from Google's suggestions "
                "or automation"
            ),
            facts={
                "by_source": dict(by_client),
                "by_resource_type": dict(by_type),
                "latest": automated[0].changed_at,
            },
        )
    ]
