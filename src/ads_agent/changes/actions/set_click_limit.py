"""Set the most one click may cost in a campaign ("max. CPC bid limit"). Owner-only: it is money.

Google has this limit only for campaigns that go for as many clicks as possible. While a test
runs in the campaign, both halves get it in one step, so they stay comparable. There is no way to
take the limit off here: without one, Google may pay any price for a click.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.actions.money import is_amount, much_more, to_micros
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import micros
from ads_agent.snapshot.models import Campaign, Snapshot

MOST_CLICKS = "TARGET_SPEND"  # the API's name for "Maximize clicks"
FIELD = "targetSpend.cpcBidCeilingMicros"


class SetClickLimit(Action):
    name = "set_click_limit"
    kind = "price"
    model_may_propose = False
    required = ("campaign_id", "click_limit")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        if change.source != "owner":
            return "click prices are set by the owner only, never by the model"
        campaign = ctx.snapshot.campaign(change.campaign_id)
        if campaign is None:
            return "campaign is not in the snapshot"
        if problem := no_limit_here(campaign):
            return problem
        new = change.click_limit or 0
        if to_micros(new) <= 0:
            return "the limit must be above zero"
        if campaign.daily_budget and new > campaign.daily_budget:
            return "one click could then cost more than the budget for a whole day"
        twin = ctx.snapshot.campaign(ctx.history.other_half(campaign.id) if ctx.history else None)
        change.twin_campaign_id = twin.id if twin and not no_limit_here(twin) else None
        change.ask_again = much_more(campaign.click_limit, new, ctx.rules)
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return self.operations(change, customer_id)[0]

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        limit = str(to_micros(change.click_limit or 0))
        return [
            {
                "campaignOperation": {
                    "update": {
                        "resourceName": resource(customer_id, "campaigns", campaign_id),
                        "targetSpend": {"cpcBidCeilingMicros": limit},
                    },
                    "updateMask": FIELD,
                }
            }
            for campaign_id in _campaigns(change)
        ]

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        ids = _campaigns(change)
        rows = ads.search(
            "SELECT campaign.target_spend.cpc_bid_ceiling_micros FROM campaign "
            f"WHERE campaign.id IN ({', '.join(str(int(i)) for i in ids)})"
        )
        live = [micros(row, f"campaign.{FIELD}") for row in rows]
        return len(live) == len(ids) and all(is_amount(one, change.click_limit) for one in live)

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        campaign = snapshot.campaign(change.campaign_id)
        name = campaign.name if campaign else change.campaign_id
        before = f" from {campaign.click_limit:.2f}" if campaign and campaign.click_limit else ""
        both = " and of the other half of its test" if change.twin_campaign_id else ""
        return f"Set the click price limit of '{name}'{both}{before} to {change.click_limit:.2f}"

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "campaigns", change.campaign_id)


def no_limit_here(campaign: Campaign) -> str | None:
    """Why Google has no such limit for this campaign, or None if it has."""
    if campaign.bidding_strategy != MOST_CLICKS:
        return (
            "Google only has this limit for campaigns that go for as many clicks as possible "
            "('Maximize clicks')"
        )
    if campaign.shared_bidding:
        return (
            "this campaign bids together with others, so the limit has to be set for all of them, "
            "in Google Ads under 'Bid strategies'"
        )
    return None


def _campaigns(change: Change) -> list[str]:
    return [c for c in (change.campaign_id, change.twin_campaign_id) if c]
