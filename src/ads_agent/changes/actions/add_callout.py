"""Add a callout ("Spring Tint From $149") to a campaign, with an optional end date.

Owner only: callouts are ad text. Added at campaign level on purpose: a callout on
an ad group would replace every campaign callout for that ad group. One atomic
mutate creates the asset (temporary id -1) and links it. Undo: remove the callout
from the campaign in Google Ads.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.asset_dates import date_fields, dates_problem
from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot

CALLOUT_MAX = 25


class AddCallout(Action):
    name = "add_callout"
    kind = "extras"
    model_may_propose = False
    required = ("campaign_id", "text")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        if ctx.snapshot.campaign(change.campaign_id) is None:
            return "campaign is not in the snapshot"
        text = (change.text or "").strip()
        if not text or len(text) > CALLOUT_MAX:
            return f"a callout must be 1-{CALLOUT_MAX} characters"
        return dates_problem(change, ctx.today, need_end=False)

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return self.operations(change, customer_id)[0]

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        asset = resource(customer_id, "assets", "-1")
        return [
            {
                "assetOperation": {
                    "create": {
                        "resourceName": asset,
                        "calloutAsset": {
                            "calloutText": (change.text or "").strip(),
                            **date_fields(change),
                        },
                    }
                }
            },
            {
                "campaignAssetOperation": {
                    "create": {
                        "asset": asset,
                        "campaign": resource(customer_id, "campaigns", change.campaign_id),
                        "fieldType": "CALLOUT",
                    }
                }
            },
        ]

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT campaign.id, asset.callout_asset.callout_text FROM campaign_asset "
            f"WHERE campaign.id = {int(change.campaign_id or 0)} "
            "AND campaign_asset.field_type = 'CALLOUT' AND campaign_asset.status != 'REMOVED'"
        )
        text = (change.text or "").strip().lower()
        return any(str(pick(r, "asset.calloutAsset.calloutText", "")).lower() == text for r in rows)

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        campaign = snapshot.campaign(change.campaign_id)
        where = f"'{campaign.name}'" if campaign else change.campaign_id
        until = f" until {change.end_date}" if change.end_date else ""
        return f"Callout '{change.text}' on {where}{until}"
