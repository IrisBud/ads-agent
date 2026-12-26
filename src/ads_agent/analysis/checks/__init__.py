"""The code checks. Each module has one ``run(inputs) -> list[Finding]`` function.

To add a check: write a module here with a ``run`` function and add it to CHECKS.
Checks are pure functions of the inputs, so each one is easy to test on its own.
"""

from __future__ import annotations

from collections.abc import Callable

from ads_agent.analysis.checks import (
    account_changes,
    budgets,
    business_profile,
    conversions,
    final_urls,
    keywords,
    quality_scores,
    repo_pages,
    search_console,
    search_partners,
    search_terms,
)
from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding

CHECKS: dict[str, Callable[[CheckInputs], list[Finding]]] = {
    "search_terms": search_terms.run,
    "keywords": keywords.run,
    "final_urls": final_urls.run,
    "budgets": budgets.run,
    "account_changes": account_changes.run,
    "search_console": search_console.run,
    "repo_pages": repo_pages.run,
    "search_partners": search_partners.run,
    "conversions": conversions.run,
    "quality_scores": quality_scores.run,
    "business_profile": business_profile.run,
}


def run_all(inputs: CheckInputs) -> list[Finding]:
    severity_order = {"critical": 0, "warning": 1, "info": 2}
    found = [finding for check in CHECKS.values() for finding in check(inputs)]
    return sorted(found, key=lambda f: severity_order[f.severity])


__all__ = ["CHECKS", "CheckInputs", "run_all"]
