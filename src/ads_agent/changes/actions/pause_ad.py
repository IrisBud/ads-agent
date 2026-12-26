"""Pause an ad. Owner only: which ad to stop is the owner's call.

Code refuses to pause the last enabled ad in an ad group, or one whose replacement
is still under Google's review (that would stop the ad group serving). It checks
the live account right before sending, so an ad created earlier counts once
approved. Undo: enable the ad.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot

APPROVED = ("APPROVED", "APPROVED_LIMITED")


class PauseAd(Action):
    name = "pause_ad"
    kind = "ad"
    model_may_propose = False
    required = ("ad_group_id", "ad_id")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        ad = next(
            (
                a
                for a in ctx.snapshot.ad_urls
                if a.ad_group_id == change.ad_group_id and a.ad_id == change.ad_id
            ),
            None,
        )
        if ad is None:
            return "ad is not in the snapshot"
        if ad.status != "ENABLED":
            return f"ad is already {ad.status}"
        return None

    def live_check(self, change: Change, ads: GoogleAdsClient) -> str | None:
        rows = ads.search(
            "SELECT ad_group_ad.ad.id, ad_group_ad.policy_summary.approval_status "
            f"FROM ad_group_ad WHERE ad_group.id = {int(change.ad_group_id or 0)} "
            "AND ad_group_ad.status = 'ENABLED'"
        )
        others = [r for r in rows if str(pick(r, "adGroupAd.ad.id")) != change.ad_id]
        if not others:
            return "it is the ad group's last enabled ad; add its replacement first"
        if not any(pick(r, "adGroupAd.policySummary.approvalStatus") in APPROVED for r in others):
            return "no other enabled ad in the ad group is approved yet; wait for Google's review"
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return {
            "adGroupAdOperation": {
                "update": {
                    "resourceName": self.touched_resource(change, customer_id),
                    "status": "PAUSED",
                },
                "updateMask": "status",
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT ad_group_ad.status FROM ad_group_ad "
            f"WHERE ad_group.id = {int(change.ad_group_id or 0)} "
            f"AND ad_group_ad.ad.id = {int(change.ad_id or 0)}"
        )
        return bool(rows) and pick(rows[0], "adGroupAd.status") == "PAUSED"

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        return f"Pause ad {change.ad_id} in ad group {change.ad_group_id}"

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "adGroupAds", change.ad_group_id, change.ad_id)
