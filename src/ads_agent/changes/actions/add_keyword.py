"""Add a keyword to an existing ad group: EXACT or PHRASE only, never BROAD.

The model may propose it for a search_console finding: a search that already shows
the site on Google but matches no keyword. Undo: pause the keyword.
"""

from __future__ import annotations

from typing import Any

from ads_agent.analysis.checks.search_terms import blocks
from ads_agent.changes.actions.ad_text import keyword_problem
from ads_agent.changes.actions.base import Action, PolicyContext, page_check_problem, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot


class AddKeyword(Action):
    name = "add_keyword"
    kind = "keywords"
    required = ("ad_group_id", "keyword_text", "match_type")
    needs_page_check = True  # only when url is given

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        text = (change.keyword_text or "").strip().lower()
        problem = keyword_problem(text, change.match_type)
        if problem:
            return problem
        group = [k for k in ctx.snapshot.keywords if k.ad_group_id == change.ad_group_id]
        if not group:
            return "ad group is not in the snapshot"
        if any(k.text.lower() == text and k.match_type == change.match_type for k in group):
            return "the ad group already has this keyword"
        campaign_id = group[0].campaign_id
        for neg in ctx.snapshot.negatives:
            applies = neg.campaign_id == campaign_id and neg.ad_group_id in (
                None,
                change.ad_group_id,
            )
            if applies and blocks(neg, text):
                return f"negative keyword '{neg.text}' [{neg.match_type}] would block it"
        if change.url:
            return page_check_problem(change, ctx)
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        create: dict[str, Any] = {
            "adGroup": resource(customer_id, "adGroups", change.ad_group_id),
            "status": "ENABLED",
            "keyword": {
                "text": (change.keyword_text or "").strip().lower(),
                "matchType": change.match_type,
            },
        }
        if change.url:
            create["finalUrls"] = [change.url]
        return {"adGroupCriterionOperation": {"create": create}}

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type "
            "FROM ad_group_criterion "
            f"WHERE ad_group.id = {int(change.ad_group_id or 0)} "
            "AND ad_group_criterion.type = 'KEYWORD' AND ad_group_criterion.negative = FALSE "
            "AND ad_group_criterion.status != 'REMOVED'"
        )
        text = (change.keyword_text or "").strip().lower()
        return any(
            str(pick(r, "adGroupCriterion.keyword.text", "")).lower() == text
            and pick(r, "adGroupCriterion.keyword.matchType") == change.match_type
            for r in rows
        )

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        group = next((k for k in snapshot.keywords if k.ad_group_id == change.ad_group_id), None)
        where = f"'{group.ad_group_name}'" if group else f"ad group {change.ad_group_id}"
        to = f", sending clicks to {change.url}" if change.url else ""
        return f"Add keyword '{change.keyword_text}' [{change.match_type}] to {where}{to}"
