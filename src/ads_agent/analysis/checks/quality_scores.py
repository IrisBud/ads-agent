"""Keywords with spend and a low Quality Score (1-10, from Google).

A low score means Google rates the ad or the landing page as a weak match for the
keyword, so each click costs more. The fix is ad text or the landing page. Code can
do the second: send the keyword to a page made for it (set_keyword_final_url), and
only to a page that passes a live check.
"""

from __future__ import annotations

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id

LOW_SCORE = 4


def run(inputs: CheckInputs) -> list[Finding]:
    low = [
        k
        for k in inputs.snapshot.keywords
        if k.status == "ENABLED"
        and k.quality_score is not None
        and k.quality_score < LOW_SCORE
        and k.current.clicks > 0
    ]
    if not low:
        return []
    low.sort(key=lambda k: k.current.cost, reverse=True)
    return [
        Finding(
            id=finding_id("quality_scores", *(k.criterion_id for k in low)),
            check="quality_scores",
            severity="info",
            title=f"{len(low)} keywords with clicks have a Quality Score under {LOW_SCORE}",
            facts={
                "keywords": [
                    {
                        "ad_group_id": k.ad_group_id,
                        "criterion_id": k.criterion_id,
                        "final_urls": k.final_urls,
                        "keyword": k.text,
                        "match_type": k.match_type,
                        "ad_group": k.ad_group_name,
                        "quality_score": k.quality_score,
                        "clicks": k.current.clicks,
                        "cost": k.current.cost,
                    }
                    for k in low[:20]
                ]
            },
            allowed_actions=["set_keyword_final_url"],
        )
    ]
