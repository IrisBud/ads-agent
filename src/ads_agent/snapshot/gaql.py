"""GAQL queries and the parsers that turn their REST rows into snapshot models.

REST rows use camelCase field names, and 64-bit numbers arrive as strings, so every
row goes through ``pick``/``num`` instead of being trusted as-is. Each query sits
next to its parser so a field added to one is easy to add to the other.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from ads_agent.snapshot.models import (
    NO_NAME,
    Account,
    AdLine,
    AdUrl,
    Campaign,
    CampaignRef,
    ChangeEvent,
    ConversionAction,
    Day,
    Keyword,
    Metrics,
    NegativeKeyword,
    Period,
    SearchTerm,
    Sitelink,
)

Row = dict[str, Any]

METRICS = "metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions"
LIVE_CAMPAIGNS = "campaign.status != 'REMOVED'"


def during(period: Period) -> str:
    return f"segments.date BETWEEN '{period.start}' AND '{period.end}'"


def pick(row: Row, path: str, default: Any = None) -> Any:
    value: Any = row
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value


def num(row: Row, path: str) -> float:
    value = pick(row, path, 0)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def metrics(row: Row) -> Metrics:
    return Metrics(
        impressions=int(num(row, "metrics.impressions")),
        clicks=int(num(row, "metrics.clicks")),
        cost=round(num(row, "metrics.costMicros") / 1_000_000, 2),
        conversions=round(num(row, "metrics.conversions"), 2),
    )


def micros(row: Row, path: str) -> float | None:
    value = pick(row, path)
    return None if value is None else round(float(value) / 1_000_000, 2)


# --------------------------------------------------------------- account

ACCOUNT = """
SELECT customer.id, customer.descriptive_name, customer.currency_code, customer.time_zone
FROM customer LIMIT 1
"""


def parse_account(rows: list[Row]) -> Account:
    row = rows[0] if rows else {}
    return Account(
        customer_id=str(pick(row, "customer.id", "")),
        name=pick(row, "customer.descriptiveName") or NO_NAME,
        currency=pick(row, "customer.currencyCode", "USD"),
        time_zone=pick(row, "customer.timeZone", ""),
    )


# Used during setup only: which accounts can this sign-in open, and which one is in use?

ACCOUNT_CARD = """
SELECT customer.id, customer.descriptive_name, customer.currency_code, customer.manager
FROM customer LIMIT 1
"""

ACCOUNT_SPEND = "SELECT metrics.cost_micros FROM customer WHERE segments.date DURING LAST_30_DAYS"

MANAGED_ACCOUNTS = """
SELECT customer_client.id, customer_client.descriptive_name, customer_client.currency_code
FROM customer_client
WHERE customer_client.manager = FALSE AND customer_client.status = 'ENABLED'
LIMIT 50
"""


# ------------------------------------------------------------- campaigns

CAMPAIGNS = f"""
SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type,
       campaign.bidding_strategy_type, campaign.bidding_strategy,
       campaign.target_spend.cpc_bid_ceiling_micros,
       campaign_budget.id, campaign_budget.amount_micros,
       campaign.network_settings.target_search_network,
       campaign.network_settings.target_content_network
FROM campaign WHERE {LIVE_CAMPAIGNS}
"""


def campaign_metrics(period: Period) -> str:
    return (
        f"SELECT campaign.id, {METRICS} FROM campaign WHERE {LIVE_CAMPAIGNS} AND {during(period)}"
    )


def campaign_networks(period: Period) -> str:
    return (
        f"SELECT campaign.id, segments.ad_network_type, {METRICS} FROM campaign "
        f"WHERE {LIVE_CAMPAIGNS} AND {during(period)}"
    )


def parse_campaigns(
    rows: list[Row], current: list[Row], previous: list[Row], networks: list[Row] | None = None
) -> list[Campaign]:
    cur = {str(pick(r, "campaign.id")): metrics(r) for r in current}
    prev = {str(pick(r, "campaign.id")): metrics(r) for r in previous}
    by_network: dict[str, dict[str, Metrics]] = {}
    for r in networks or []:
        split = by_network.setdefault(str(pick(r, "campaign.id")), {})
        network = str(pick(r, "segments.adNetworkType", "UNKNOWN"))
        split[network] = split.get(network, Metrics()) + metrics(r)
    campaigns = []
    for row in rows:
        cid = str(pick(row, "campaign.id"))
        budget_id = pick(row, "campaignBudget.id")
        campaigns.append(
            Campaign(
                id=cid,
                name=pick(row, "campaign.name", ""),
                status=pick(row, "campaign.status", ""),
                channel=pick(row, "campaign.advertisingChannelType", ""),
                bidding_strategy=pick(row, "campaign.biddingStrategyType", ""),
                shared_bidding=bool(pick(row, "campaign.biddingStrategy")),
                click_limit=micros(row, "campaign.targetSpend.cpcBidCeilingMicros"),
                budget_id=None if budget_id is None else str(budget_id),
                daily_budget=micros(row, "campaignBudget.amountMicros"),
                search_partners=pick(row, "campaign.networkSettings.targetSearchNetwork"),
                display_network=pick(row, "campaign.networkSettings.targetContentNetwork"),
                current=cur.get(cid, Metrics()),
                previous=prev.get(cid, Metrics()),
                by_network=by_network.get(cid, {}),
            )
        )
    return campaigns


# -------------------------------------------------------------- keywords


def keywords(period: Period) -> str:
    return f"""
SELECT campaign.id, ad_group.id, ad_group.name, ad_group_criterion.criterion_id,
       ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type,
       ad_group_criterion.status, ad_group_criterion.quality_info.quality_score,
       ad_group_criterion.final_urls, {METRICS}
FROM keyword_view
WHERE ad_group_criterion.status != 'REMOVED' AND ad_group_criterion.negative = FALSE
  AND {LIVE_CAMPAIGNS} AND {during(period)}
"""


def keyword_metrics(period: Period) -> str:
    return f"""
SELECT ad_group.id, ad_group_criterion.criterion_id, campaign.status, {METRICS}
FROM keyword_view
WHERE ad_group_criterion.status != 'REMOVED' AND ad_group_criterion.negative = FALSE
  AND {LIVE_CAMPAIGNS} AND {during(period)}
"""


def parse_keywords(rows: list[Row], before: list[Row] | None = None) -> list[Keyword]:
    """``before``: the numbers of the period before; None when they couldn't be read."""
    earlier = {_keyword_ids(r): metrics(r) for r in before or []}
    return [
        Keyword(
            campaign_id=str(pick(r, "campaign.id")),
            ad_group_id=str(pick(r, "adGroup.id")),
            ad_group_name=pick(r, "adGroup.name", ""),
            criterion_id=str(pick(r, "adGroupCriterion.criterionId")),
            text=pick(r, "adGroupCriterion.keyword.text", ""),
            match_type=pick(r, "adGroupCriterion.keyword.matchType", ""),
            status=pick(r, "adGroupCriterion.status", ""),
            quality_score=_int_or_none(pick(r, "adGroupCriterion.qualityInfo.qualityScore")),
            final_urls=list(pick(r, "adGroupCriterion.finalUrls", []) or []),
            current=metrics(r),
            previous=None if before is None else earlier.get(_keyword_ids(r), Metrics()),
        )
        for r in rows
    ]


def _keyword_ids(row: Row) -> tuple[str, str]:
    return str(pick(row, "adGroup.id")), str(pick(row, "adGroupCriterion.criterionId"))


def _int_or_none(value: Any) -> int | None:
    return None if value is None else int(value)


# ---------------------------------------------------------- search terms


def search_terms(period: Period) -> str:
    return f"""
SELECT search_term_view.search_term, search_term_view.status, campaign.id, ad_group.id, {METRICS}
FROM search_term_view
WHERE {during(period)} AND metrics.impressions > 0
"""


def parse_search_terms(rows: list[Row]) -> list[SearchTerm]:
    return [
        SearchTerm(
            term=pick(r, "searchTermView.searchTerm", ""),
            status=pick(r, "searchTermView.status", ""),
            campaign_id=str(pick(r, "campaign.id")),
            ad_group_id=str(pick(r, "adGroup.id")),
            current=metrics(r),
        )
        for r in rows
    ]


# ------------------------------------------------------------- negatives

NEGATIVES = f"""
SELECT campaign.id, campaign_criterion.keyword.text, campaign_criterion.keyword.match_type
FROM campaign_criterion
WHERE campaign_criterion.negative = TRUE AND campaign_criterion.type = 'KEYWORD'
  AND {LIVE_CAMPAIGNS}
"""


AD_GROUP_NEGATIVES = f"""
SELECT campaign.id, ad_group.id, ad_group_criterion.keyword.text,
       ad_group_criterion.keyword.match_type
FROM ad_group_criterion
WHERE ad_group_criterion.negative = TRUE AND ad_group_criterion.type = 'KEYWORD'
  AND ad_group_criterion.status != 'REMOVED' AND {LIVE_CAMPAIGNS}
"""


def parse_negatives(
    rows: list[Row], ad_group_rows: list[Row] | None = None
) -> list[NegativeKeyword]:
    """Campaign negatives first, then ad-group negatives (those carry ``ad_group_id``)."""
    return [
        NegativeKeyword(
            campaign_id=str(pick(r, "campaign.id")),
            text=pick(r, "campaignCriterion.keyword.text", ""),
            match_type=pick(r, "campaignCriterion.keyword.matchType", ""),
        )
        for r in rows
    ] + [
        NegativeKeyword(
            campaign_id=str(pick(r, "campaign.id")),
            ad_group_id=str(pick(r, "adGroup.id")),
            text=pick(r, "adGroupCriterion.keyword.text", ""),
            match_type=pick(r, "adGroupCriterion.keyword.matchType", ""),
        )
        for r in ad_group_rows or []
    ]


# -------------------------------------------------------------- sitelinks

CAMPAIGN_SITELINKS = f"""
SELECT campaign.id, campaign.status, asset.id, asset.final_urls, asset.sitelink_asset.link_text
FROM campaign_asset
WHERE campaign_asset.field_type = 'SITELINK' AND campaign_asset.status = 'ENABLED'
  AND {LIVE_CAMPAIGNS}
"""

ACCOUNT_SITELINKS = """
SELECT asset.id, asset.final_urls, asset.sitelink_asset.link_text
FROM customer_asset
WHERE customer_asset.field_type = 'SITELINK' AND customer_asset.status = 'ENABLED'
"""


def parse_sitelinks(campaign_rows: list[Row], account_rows: list[Row]) -> list[Sitelink]:
    def build(row: Row, campaign_id: str | None) -> Sitelink:
        return Sitelink(
            asset_id=str(pick(row, "asset.id")),
            link_text=pick(row, "asset.sitelinkAsset.linkText", ""),
            final_urls=list(pick(row, "asset.finalUrls", [])),
            campaign_id=campaign_id,
        )

    return [build(r, str(pick(r, "campaign.id"))) for r in campaign_rows] + [
        build(r, None) for r in account_rows
    ]


# ------------------------------------------------- ads: address and lines

AD_URLS = f"""
SELECT campaign.id, ad_group.id, ad_group.name, ad_group.status, ad_group_ad.ad.id,
       ad_group_ad.ad.final_urls, ad_group_ad.status,
       ad_group_ad.ad.responsive_search_ad.headlines,
       ad_group_ad.ad.responsive_search_ad.descriptions
FROM ad_group_ad
WHERE ad_group_ad.status != 'REMOVED' AND {LIVE_CAMPAIGNS}
"""


def ads_by_id(ad_ids: list[str]) -> str:
    return f"{AD_URLS} AND ad_group_ad.ad.id IN ({', '.join(str(int(i)) for i in ad_ids)})"


def parse_ad_urls(rows: list[Row]) -> list[AdUrl]:
    return [
        AdUrl(
            ad_id=str(pick(r, "adGroupAd.ad.id")),
            ad_group_id=str(pick(r, "adGroup.id")),
            ad_group=pick(r, "adGroup.name", ""),
            campaign_id=str(pick(r, "campaign.id", "")),
            final_urls=list(pick(r, "adGroupAd.ad.finalUrls", [])),
            status=str(pick(r, "adGroupAd.status", "ENABLED")),
            group_status=str(pick(r, "adGroup.status", "ENABLED")),
            headlines=_ad_lines(r, "headlines"),
            descriptions=_ad_lines(r, "descriptions"),
        )
        for r in rows
    ]


def _ad_lines(row: Row, which: str) -> list[AdLine]:
    lines = pick(row, f"adGroupAd.ad.responsiveSearchAd.{which}") or []
    return [AdLine(text=line.get("text", ""), pin=line.get("pinnedField")) for line in lines]


# --------------------------------------------------------- change history


def change_events(since: dt.date, until: dt.date) -> str:
    # change_event only covers the last 30 days and requires a LIMIT (10,000 is the most).
    # Who made a change (user_email) is personal data and isn't needed, so it isn't read.
    return f"""
SELECT change_event.resource_name, change_event.change_date_time,
       change_event.change_resource_type, change_event.change_resource_name,
       change_event.client_type, change_event.resource_change_operation,
       change_event.campaign, change_event.ad_group, change_event.changed_fields,
       change_event.old_resource, change_event.new_resource
FROM change_event
WHERE change_event.change_date_time >= '{since}' AND change_event.change_date_time <= '{until}'
ORDER BY change_event.change_date_time DESC
LIMIT 10000
"""


def parse_change_events(rows: list[Row]) -> list[ChangeEvent]:
    return [
        ChangeEvent(
            id=_last(pick(r, "changeEvent.resourceName")) or "",
            changed_at=pick(r, "changeEvent.changeDateTime", ""),
            resource_type=pick(r, "changeEvent.changeResourceType", ""),
            resource_name=pick(r, "changeEvent.changeResourceName", ""),
            client_type=pick(r, "changeEvent.clientType", ""),
            operation=pick(r, "changeEvent.resourceChangeOperation", ""),
            campaign_id=_last(pick(r, "changeEvent.campaign")),
            ad_group_id=_last(pick(r, "changeEvent.adGroup")),
            fields=[f for f in pick(r, "changeEvent.changedFields", "").split(",") if f],
            old=_only(pick(r, "changeEvent.oldResource")),
            new=_only(pick(r, "changeEvent.newResource")),
        )
        for r in rows
    ]


def _last(resource_name: str | None) -> str | None:
    """'customers/1/campaigns/22' -> '22'."""
    return resource_name.rsplit("/", 1)[-1] if resource_name else None


def _only(resource: dict[str, Any] | None) -> dict[str, Any]:
    """{'campaign': {...}} -> {...}: the event's resource type already says which it is."""
    return next(iter((resource or {}).values()), None) or {}


# -------------------------------------------------- numbers for every day

EVERY_CAMPAIGN = """
SELECT campaign.id, campaign.name, campaign.experiment_type, campaign.base_campaign,
       campaign.start_date_time, campaign.end_date_time
FROM campaign
"""


def parse_every_campaign(rows: list[Row]) -> list[CampaignRef]:
    return [
        CampaignRef(
            id=str(pick(r, "campaign.id")),
            name=pick(r, "campaign.name", ""),
            base_id=_last(pick(r, "campaign.baseCampaign"))
            if pick(r, "campaign.experimentType") == "EXPERIMENT"
            else None,
            starts=pick(r, "campaign.startDateTime", ""),
            ends=pick(r, "campaign.endDateTime", ""),
        )
        for r in rows
    ]


def campaign_days(period: Period) -> str:
    return (
        f"SELECT campaign.id, segments.date, {METRICS} FROM campaign "
        f"WHERE {during(period)} AND metrics.impressions > 0"
    )


def ad_group_days(period: Period) -> str:
    return (
        f"SELECT campaign.id, ad_group.id, segments.date, {METRICS} FROM ad_group "
        f"WHERE {during(period)} AND metrics.impressions > 0"
    )


def parse_days(rows: list[Row]) -> list[Day]:
    return [
        Day(
            date=pick(r, "segments.date"),
            campaign_id=str(pick(r, "campaign.id")),
            ad_group_id=pick(r, "adGroup.id"),
            numbers=metrics(r),
        )
        for r in rows
    ]


# ----------------------------------------------------- conversion actions

CONVERSION_ACTIONS = """
SELECT conversion_action.id, conversion_action.name, conversion_action.category,
       conversion_action.type, conversion_action.primary_for_goal
FROM conversion_action WHERE conversion_action.status = 'ENABLED'
"""


def conversion_counts(period: Period) -> str:
    return (
        "SELECT segments.conversion_action, metrics.all_conversions FROM campaign "
        f"WHERE {during(period)}"
    )


def parse_conversion_actions(rows: list[Row], counts: list[Row]) -> list[ConversionAction]:
    totals: dict[str, float] = {}
    for r in counts:
        action_id = str(pick(r, "segments.conversionAction", "")).rsplit("/", 1)[-1]
        totals[action_id] = totals.get(action_id, 0.0) + num(r, "metrics.allConversions")
    actions = []
    for r in rows:
        action_id = str(pick(r, "conversionAction.id"))
        actions.append(
            ConversionAction(
                id=action_id,
                name=pick(r, "conversionAction.name", ""),
                category=pick(r, "conversionAction.category", ""),
                type=pick(r, "conversionAction.type", ""),
                primary=bool(pick(r, "conversionAction.primaryForGoal", False)),
                conversions=round(totals.get(action_id, 0.0), 2),
            )
        )
    return actions
