"""Add a responsive search ad to an existing ad group. Owner only: the owner writes ads.

The ad's page needs a passing live check from the last hour. To replace an ad, add
the new one first, then pause the old one (pause_ad). Undo: pause the new ad.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.ad_text import ad_problem, responsive_search_ad, same_ad
from ads_agent.changes.actions.base import Action, PolicyContext, page_check_problem, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot


class CreateResponsiveSearchAd(Action):
    name = "create_responsive_search_ad"
    kind = "ad"
    model_may_propose = False
    required = ("ad_group_id", "url")
    needs_page_check = True

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        known = {k.ad_group_id for k in ctx.snapshot.keywords}
        known |= {a.ad_group_id for a in ctx.snapshot.ad_urls}
        if change.ad_group_id not in known:
            return "ad group is not in the snapshot"
        return ad_problem(change) or page_check_problem(change, ctx)

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return {
            "adGroupAdOperation": {
                "create": {
                    "adGroup": resource(customer_id, "adGroups", change.ad_group_id),
                    "status": "ENABLED",
                    "ad": responsive_search_ad(change),
                }
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT ad_group_ad.ad.final_urls, ad_group_ad.ad.responsive_search_ad.headlines "
            f"FROM ad_group_ad WHERE ad_group.id = {int(change.ad_group_id or 0)} "
            "AND ad_group_ad.status != 'REMOVED' "
            "AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'"
        )
        return any(same_ad(pick(r, "adGroupAd.ad", {}), change) for r in rows)

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        return (
            f"New responsive search ad in ad group {change.ad_group_id} "
            f"({len(change.headlines)} headlines) to {change.url}"
        )
