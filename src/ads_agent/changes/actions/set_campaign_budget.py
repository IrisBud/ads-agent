"""Set a campaign's daily budget. Owner-only: the model never sets money."""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.actions.money import is_amount, much_more, to_micros
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.report.wording import money, quoted
from ads_agent.snapshot.gaql import micros
from ads_agent.snapshot.models import BUDGET_TOLERANCE, Campaign, Snapshot


class SetCampaignBudget(Action):
    name = "set_campaign_budget"
    kind = "budget"
    model_may_propose = False
    required = ("campaign_id", "daily_budget")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        if change.source != "owner":
            return "budgets are set by the owner only, never by the model"
        campaign = ctx.snapshot.campaign(change.campaign_id)
        if campaign is None or campaign.budget_id is None or not campaign.daily_budget:
            return "campaign or its budget is not in the snapshot"
        new = change.daily_budget or 0
        if to_micros(new) <= 0:
            return "budget must be above zero"
        change.budget_id = campaign.budget_id
        why = [much_more(campaign.daily_budget, new, ctx.rules)]
        month, limit = ctx.snapshot.most_per_month({campaign.budget_id: new}), ctx.monthly_budget
        if limit and new > campaign.daily_budget and month > limit * BUDGET_TOLERANCE:
            most, wanted = (money(round(m), ctx.snapshot.account.currency) for m in (month, limit))
            why.append(
                f"all your ads could then cost {most} a month, more than the {wanted} you want"
            )
        change.ask_again = ", and ".join(filter(None, why)) or None
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return {
            "campaignBudgetOperation": {
                "update": {
                    "resourceName": self.touched_resource(change, customer_id),
                    "amountMicros": str(to_micros(change.daily_budget or 0)),
                },
                "updateMask": "amountMicros",
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT campaign_budget.amount_micros FROM campaign "
            f"WHERE campaign.id = {int(change.campaign_id or 0)}"
        )
        live = micros(rows[0], "campaignBudget.amountMicros") if rows else None
        return is_amount(live, change.daily_budget)

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        campaign = snapshot.campaign(change.campaign_id)
        before = f"{campaign.daily_budget:.2f}" if campaign and campaign.daily_budget else "?"
        name = campaign.name if campaign else change.campaign_id
        others = [c.name for c in sharing(campaign, snapshot)] if campaign else []
        shared = f" (shared with {quoted(others)})" if others else ""
        return f"Set daily budget of '{name}'{shared} from {before} to {change.daily_budget:.2f}"

    def reach(self, change: Change, snapshot: Snapshot) -> set[str]:
        campaign = snapshot.campaign(change.campaign_id)
        return {campaign.id, *(c.id for c in sharing(campaign, snapshot))} if campaign else set()

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "campaignBudgets", change.budget_id)


def sharing(campaign: Campaign, snapshot: Snapshot) -> list[Campaign]:
    """The other campaigns that spend from the same budget, like the other half of a test."""
    return [
        c
        for c in snapshot.campaigns
        if c.id != campaign.id and c.budget_id and c.budget_id == campaign.budget_id
    ]
