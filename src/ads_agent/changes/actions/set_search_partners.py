"""Turn a campaign's Google search partners on or off (a network setting, not money).

The model may only propose turning partners off, and only for a search_partners finding.
Turning them on is the owner's call. Either way it is one click to undo in Google Ads.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot


class SetSearchPartners(Action):
    name = "set_search_partners"
    kind = "networks"
    required = ("campaign_id", "enabled")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        campaign = ctx.snapshot.campaign(change.campaign_id)
        if campaign is None:
            return f"campaign {change.campaign_id} is not in the snapshot"
        if campaign.channel not in ("SEARCH", ""):
            return f"search partners only apply to Search campaigns, not {campaign.channel}"
        if campaign.search_partners is change.enabled:
            return f"search partners are already {'on' if change.enabled else 'off'}"
        if change.enabled and change.source != "owner":
            return "turning search partners on is the owner's call"
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return {
            "campaignOperation": {
                "update": {
                    "resourceName": self.touched_resource(change, customer_id),
                    "networkSettings": {"targetSearchNetwork": bool(change.enabled)},
                },
                "updateMask": "networkSettings.targetSearchNetwork",
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT campaign.network_settings.target_search_network FROM campaign "
            f"WHERE campaign.id = {int(change.campaign_id or 0)}"
        )
        value = pick(rows[0], "campaign.networkSettings.targetSearchNetwork") if rows else None
        return value is not None and bool(value) is bool(change.enabled)

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        campaign = snapshot.campaign(change.campaign_id)
        name = campaign.name if campaign else change.campaign_id
        return f"Turn search partners {'on' if change.enabled else 'off'} in '{name}'"

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "campaigns", change.campaign_id)
