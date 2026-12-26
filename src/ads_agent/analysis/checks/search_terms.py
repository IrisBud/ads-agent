"""Search terms that cost money and brought no conversion: candidates for negatives.

Code finds the candidates and their numbers. Whether a term is junk or a buyer's
search is judgment, so the model decides which candidates become negatives.
"""

from __future__ import annotations

import re

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id
from ads_agent.snapshot.models import NegativeKeyword

MAX_CANDIDATES = 40
SKIP_STATUSES = {"EXCLUDED", "ADDED_EXCLUDED"}


def run(inputs: CheckInputs) -> list[Finding]:
    snap, rules = inputs.snapshot, inputs.rules
    negatives = [n for n in snap.negatives if n.ad_group_id is None]
    candidates = [
        t
        for t in snap.search_terms
        if t.current.conversions == 0
        and t.current.cost >= rules.min_cost_to_flag_search_term
        and t.status not in SKIP_STATUSES
        and not any(n.campaign_id == t.campaign_id and blocks(n, t.term) for n in negatives)
        and t.campaign_id not in rules.protected_campaign_ids
        and not inputs.is_protected_text(t.term)
    ]
    candidates.sort(key=lambda t: t.current.cost, reverse=True)
    findings = []
    for term in candidates[:MAX_CANDIDATES]:
        campaign = snap.campaign(term.campaign_id)
        findings.append(
            Finding(
                id=finding_id("search_term", term.campaign_id, term.term.lower()),
                check="search_terms",
                severity="warning",
                title=f"'{term.term}' cost {term.current.cost:.2f} with no conversion",
                facts={
                    "search_term": term.term,
                    "campaign_id": term.campaign_id,
                    "campaign_name": campaign.name if campaign else None,
                    "cost": term.current.cost,
                    "clicks": term.current.clicks,
                    "impressions": term.current.impressions,
                    "conversions": term.current.conversions,
                },
                allowed_actions=["add_negative_keyword"],
            )
        )
    return findings


def blocks(negative: NegativeKeyword, search: str) -> bool:
    """Whether a negative keyword stops this search (its spend may predate the negative)."""
    words = re.findall(r"[a-z0-9']+", search.lower())
    neg = re.findall(r"[a-z0-9']+", negative.text.lower())
    if not neg:
        return False
    if negative.match_type == "EXACT":
        return words == neg
    if negative.match_type == "PHRASE":
        n = len(neg)
        return any(words[i : i + n] == neg for i in range(len(words) - n + 1))
    return set(neg) <= set(words)  # BROAD: every word, any order
