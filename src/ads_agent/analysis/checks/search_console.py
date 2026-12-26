"""Searches that already show the site on Google but have no matching keyword.

These are keyword ideas backed by real search data. The model may propose adding one
(add_keyword, EXACT or PHRASE) to the ad group that fits it best.
"""

from __future__ import annotations

import re

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id

MIN_IMPRESSIONS = 50
MAX_IDEAS = 15


def words(text: str, shortest: int = 3) -> set[str]:
    """Words of 3+ letters, singular: Google matches plurals as close variants."""
    return {_singular(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= shortest}


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def run(inputs: CheckInputs) -> list[Finding]:
    queries = inputs.snapshot.search_queries
    if not queries:
        return []
    keyword_words = [words(k.text) for k in inputs.snapshot.keywords if k.status == "ENABLED"]
    gaps = [
        q
        for q in queries
        if q.impressions >= MIN_IMPRESSIONS
        and words(q.query)
        and not any(kw and kw <= words(q.query) for kw in keyword_words)
    ]
    gaps.sort(key=lambda q: q.impressions, reverse=True)
    if not gaps:
        return []
    ideas = [
        {"query": q.query, "impressions": q.impressions, "clicks": q.clicks, "position": q.position}
        for q in gaps[:MAX_IDEAS]
    ]
    return [
        Finding(
            id=finding_id("search_console", *(i["query"] for i in ideas)),
            check="search_console",
            severity="info",
            title=f"{len(gaps)} searches show the site on Google but match no keyword",
            facts={
                "period": str(inputs.snapshot.search_console_period),
                "queries": ideas,
                "ad_groups": _ad_groups(inputs),
            },
            allowed_actions=["add_keyword"],
        )
    ]


def _ad_groups(inputs: CheckInputs) -> list[dict[str, str]]:
    """Ad groups of enabled campaigns, for choosing where a new keyword goes."""
    live = {c.id for c in inputs.snapshot.campaigns if c.status == "ENABLED"}
    groups = {
        k.ad_group_id: k.ad_group_name for k in inputs.snapshot.keywords if k.campaign_id in live
    }
    return [{"ad_group_id": i, "name": n} for i, n in sorted(groups.items(), key=lambda g: g[1])]
