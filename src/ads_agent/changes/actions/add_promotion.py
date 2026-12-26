"""Add a promotion asset (for example "20% off ceramic coating") to a campaign.

Owner only: the discount is the owner's offer, never the model's. One atomic mutate
creates the asset (temporary id -1) and links it to the campaign. It needs an end
date, so it stops showing when the offer ends, and its page needs a passing live
check. Undo: remove the promotion from the campaign in Google Ads.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.asset_dates import date_fields, dates_problem
from ads_agent.changes.actions.base import Action, PolicyContext, page_check_problem, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot

TARGET_MAX = 20


class AddPromotion(Action):
    name = "add_promotion"
    kind = "extras"
    model_may_propose = False
    required = ("campaign_id", "text", "percent_off", "end_date", "url")
    needs_page_check = True

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        if ctx.snapshot.campaign(change.campaign_id) is None:
            return "campaign is not in the snapshot"
        text = (change.text or "").strip()
        if not text or len(text) > TARGET_MAX:
            return f"what the promotion is for must be 1-{TARGET_MAX} characters"
        if not 1 <= (change.percent_off or 0) <= 90:
            return "percent off must be 1-90"
        return dates_problem(change, ctx.today, need_end=True) or page_check_problem(change, ctx)

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return self.operations(change, customer_id)[0]

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        asset = resource(customer_id, "assets", "-1")
        promotion = {
            "promotionTarget": (change.text or "").strip(),
            "percentOff": str((change.percent_off or 0) * 10_000),  # 1,000,000 = 100%
            "languageCode": "en",
            **date_fields(change),
        }
        return [
            {
                "assetOperation": {
                    "create": {
                        "resourceName": asset,
                        "finalUrls": [change.url],
                        "promotionAsset": promotion,
                    }
                }
            },
            {
                "campaignAssetOperation": {
                    "create": {
                        "asset": asset,
                        "campaign": resource(customer_id, "campaigns", change.campaign_id),
                        "fieldType": "PROMOTION",
                    }
                }
            },
        ]

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT campaign.id, asset.promotion_asset.promotion_target, "
            "asset.promotion_asset.end_date FROM campaign_asset "
            f"WHERE campaign.id = {int(change.campaign_id or 0)} "
            "AND campaign_asset.field_type = 'PROMOTION' AND campaign_asset.status != 'REMOVED'"
        )
        target = (change.text or "").strip().lower()
        return any(
            str(pick(r, "asset.promotionAsset.promotionTarget", "")).lower() == target
            and pick(r, "asset.promotionAsset.endDate") == change.end_date
            for r in rows
        )

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        campaign = snapshot.campaign(change.campaign_id)
        where = f"'{campaign.name}'" if campaign else change.campaign_id
        return (
            f"Promotion '{change.percent_off}% off {change.text}' on {where} "
            f"until {change.end_date}, linking to {change.url}"
        )
