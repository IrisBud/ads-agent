"""Keywords without a lead: which ones should have brought some by now?

What counts as enough to judge is in ``analysis/evidence.py``, and the policy check asks there
again. Keywords that can't be judged yet are named too, with the reason: whoever only sees the money
would switch them off.
"""

from __future__ import annotations

import math

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.evidence import ENOUGH, not_counted, without_a_lead
from ads_agent.analysis.findings import Finding, finding_id


def run(inputs: CheckInputs) -> list[Finding]:
    snap, rules = inputs.snapshot, inputs.rules
    silent = not_counted(snap)
    findings = []
    for kw in snap.keywords:
        if (
            kw.status != "ENABLED"
            or kw.campaign_id in rules.protected_campaign_ids
            or inputs.is_protected_text(kw.text)
        ):
            continue
        case = without_a_lead(kw, snap, rules)
        if case is None:
            continue
        clicks = case.numbers.clicks
        if not case.enough and clicks < rules.min_clicks_to_judge_keyword:
            continue  # too new for a word
        due = math.floor(case.due * 10) / 10  # 2.96 is not 3 yet
        if silent:
            verdict = f"Can't be judged: {silent}"
        elif case.enough:
            verdict = f"{due:g} were due by now"
        elif case.whole_campaign:
            verdict = "Can't be judged: its whole campaign brought none, so look there first"
        else:
            verdict = f"Too early to judge: {due:g} were due by now, and it takes {ENOUGH:g}"
        may_pause = case.enough and not silent
        findings.append(
            Finding(
                id=finding_id("keyword", kw.ad_group_id, kw.criterion_id),
                check="keywords",
                severity="warning" if may_pause else "info",
                title=(
                    f"Keyword '{kw.text}' ({kw.match_type}): {clicks} clicks and no conversion in "
                    f"{case.days} days. {verdict}"
                ),
                facts={
                    "keyword": kw.text,
                    "match_type": kw.match_type,
                    "campaign_id": kw.campaign_id,
                    "ad_group_id": kw.ad_group_id,
                    "ad_group_name": kw.ad_group_name,
                    "criterion_id": kw.criterion_id,
                    "days": case.days,
                    "clicks": clicks,
                    "cost": case.numbers.cost,
                    "impressions": case.numbers.impressions,
                    "conversions_due": due,
                },
                allowed_actions=["pause_keyword"] if may_pause else [],
            )
        )
    return findings
