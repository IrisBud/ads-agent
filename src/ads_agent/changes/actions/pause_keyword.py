"""Pause a keyword. Pausing can be undone in one click; removing can't, so we only pause.

The model's proposals must be backed by the numbers (``analysis/evidence.py``): enough leads were
due, none came, and every way of counting them works. The owner's own changes skip that, for example
to move a keyword to a new ad group.
"""

from __future__ import annotations

from typing import Any

from ads_agent.analysis.evidence import not_counted, without_a_lead
from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.report.wording import many
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot


class PauseKeyword(Action):
    name = "pause_keyword"
    kind = "keywords"
    required = ("ad_group_id", "criterion_id")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        kw = ctx.snapshot.keyword(change.ad_group_id, change.criterion_id)
        if kw is None:
            return "keyword is not in the snapshot"
        if kw.status != "ENABLED":
            return f"keyword is already {kw.status}"
        if any(word.lower() in kw.text.lower() for word in ctx.rules.protected_keywords):
            return "keyword is on the owner's protected list"
        if change.source == "owner":
            return None  # the owner's call, e.g. moving it to a new ad group
        case = without_a_lead(kw, ctx.snapshot, ctx.rules)
        if case is None:
            return "it brought a lead in the weeks that count"
        if silent := not_counted(ctx.snapshot):
            return f"{silent}, so nobody knows whether this keyword brought a lead"
        if not case.enough:
            clicks = many(case.numbers.clicks, "click")
            if case.whole_campaign:
                return f"after {clicks}, its whole campaign has no lead, so it isn't this keyword"
            return f"it is too early to judge it: after {clicks}, no lead can be plain luck"
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return {
            "adGroupCriterionOperation": {
                "update": {
                    "resourceName": self.touched_resource(change, customer_id),
                    "status": "PAUSED",
                },
                "updateMask": "status",
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT ad_group_criterion.status FROM ad_group_criterion "
            f"WHERE ad_group.id = {int(change.ad_group_id or 0)} "
            f"AND ad_group_criterion.criterion_id = {int(change.criterion_id or 0)}"
        )
        return bool(rows) and pick(rows[0], "adGroupCriterion.status") == "PAUSED"

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        kw = snapshot.keyword(change.ad_group_id, change.criterion_id)
        label = (
            f"'{kw.text}' [{kw.match_type}] in '{kw.ad_group_name}'" if kw else change.criterion_id
        )
        return f"Pause keyword {label}"

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "adGroupCriteria", change.ad_group_id, change.criterion_id)
