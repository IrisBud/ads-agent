"""The Business Profile (Maps listing): a working website link, and searches Ads misses.

Profile edits stay with the owner (the tool never writes to the profile), so these
findings report what to change by hand.
"""

from __future__ import annotations

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.checks.search_console import words
from ads_agent.analysis.findings import Finding, finding_id

MIN_IMPRESSIONS = 15
MAX_IDEAS = 15


def run(inputs: CheckInputs) -> list[Finding]:
    profile = inputs.snapshot.business_profile
    if profile is None:
        return []
    findings = []
    checks = {c.url: c for c in inputs.page_checks}
    if not profile.website:
        findings.append(
            Finding(
                id=finding_id("business_profile", "no-website"),
                check="business_profile",
                severity="warning",
                title="The Business Profile has no website link",
                facts={"location": profile.location},
            )
        )
    elif profile.website in checks and not checks[profile.website].ok:
        findings.append(
            Finding(
                id=finding_id("business_profile", "website", profile.website),
                check="business_profile",
                severity="critical",
                title="The Business Profile's website link points at a broken page",
                facts={"url": profile.website, "problems": checks[profile.website].problems},
            )
        )

    keyword_words = [words(k.text) for k in inputs.snapshot.keywords if k.status == "ENABLED"]
    gaps = [
        s
        for s in profile.searches
        if (s.value or 0) >= MIN_IMPRESSIONS  # "under 15" is too small to act on
        and words(s.keyword)
        and not any(kw and kw <= words(s.keyword) for kw in keyword_words)
    ]
    if gaps:
        gaps.sort(key=lambda s: s.impressions, reverse=True)
        findings.append(
            Finding(
                id=finding_id(
                    "business_profile", "searches", *(s.keyword for s in gaps[:MAX_IDEAS])
                ),
                check="business_profile",
                severity="info",
                title=(
                    f"{len(gaps)} searches that showed the Maps listing in "
                    f"{profile.searches_month} match no Ads keyword"
                ),
                facts={
                    "month": profile.searches_month,
                    "searches": [
                        {"search": s.keyword, "impressions": s.value, "under": s.under}
                        for s in gaps[:MAX_IDEAS]
                    ],
                },
            )
        )
    return findings
