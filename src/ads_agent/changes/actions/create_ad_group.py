"""Create an ad group with its keywords and one responsive search ad, in one step.

Owner only. Everything goes in one atomic mutate with a temporary id (-1) for the
new ad group, so it either all exists or none of it does. Keywords are EXACT or
PHRASE. No bid is set: the campaign's bid strategy decides. To move keywords here,
create this first, then pause the originals (pause_keyword from the owner).
Undo: pause the ad group.
"""

from __future__ import annotations

from typing import Any

from ads_agent.analysis.checks.search_terms import blocks
from ads_agent.changes.actions.ad_text import ad_problem, keyword_problem, responsive_search_ad
from ads_agent.changes.actions.base import Action, PolicyContext, page_check_problem, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot

MAX_KEYWORDS = 20


class CreateAdGroup(Action):
    name = "create_ad_group"
    kind = "switch"
    model_may_propose = False
    required = ("campaign_id", "name", "url")
    needs_page_check = True

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        campaign = ctx.snapshot.campaign(change.campaign_id)
        if campaign is None:
            return "campaign is not in the snapshot"
        if campaign.channel != "SEARCH":
            return "ad groups are only created in Search campaigns"
        name = (change.name or "").strip()
        if not name or len(name) > 255:
            return "the ad group needs a name of up to 255 characters"
        taken = {
            k.ad_group_name.lower() for k in ctx.snapshot.keywords if k.campaign_id == campaign.id
        }
        if name.lower() in taken:
            return f"the campaign already has an ad group called '{name}'"
        if not 1 <= len(change.keywords) <= MAX_KEYWORDS:
            return f"give 1-{MAX_KEYWORDS} keywords"
        seen: set[tuple[str, str]] = set()
        for k in change.keywords:
            problem = keyword_problem(k.text.strip().lower(), k.match_type)
            if problem:
                return problem
            key = (k.text.strip().lower(), k.match_type)
            if key in seen:
                return f"keyword '{k.text}' [{k.match_type}] is listed twice"
            seen.add(key)
            for neg in ctx.snapshot.negatives:
                campaign_wide = neg.campaign_id == campaign.id and neg.ad_group_id is None
                if campaign_wide and blocks(neg, key[0]):
                    return f"negative '{neg.text}' [{neg.match_type}] blocks '{k.text}'"
        return ad_problem(change) or page_check_problem(change, ctx)

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return self.operations(change, customer_id)[0]

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        group = resource(customer_id, "adGroups", "-1")
        ops: list[dict[str, Any]] = [
            {
                "adGroupOperation": {
                    "create": {
                        "resourceName": group,
                        "campaign": resource(customer_id, "campaigns", change.campaign_id),
                        "name": (change.name or "").strip(),
                        "status": "ENABLED",
                        "type": "SEARCH_STANDARD",
                    }
                }
            }
        ]
        ops += [
            {
                "adGroupCriterionOperation": {
                    "create": {
                        "adGroup": group,
                        "status": "ENABLED",
                        "keyword": {"text": k.text.strip().lower(), "matchType": k.match_type},
                    }
                }
            }
            for k in change.keywords
        ]
        ops.append(
            {
                "adGroupAdOperation": {
                    "create": {
                        "adGroup": group,
                        "status": "ENABLED",
                        "ad": responsive_search_ad(change),
                    }
                }
            }
        )
        return ops

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT ad_group.name FROM ad_group "
            f"WHERE campaign.id = {int(change.campaign_id or 0)} "
            "AND ad_group.status != 'REMOVED'"
        )
        name = (change.name or "").strip().lower()
        return any(str(pick(r, "adGroup.name", "")).lower() == name for r in rows)

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        words = ", ".join(f"'{k.text}' [{k.match_type}]" for k in change.keywords)
        return (
            f"New ad group '{change.name}' with {words} and a responsive search ad to {change.url}"
        )
