"""Add a campaign-level negative keyword (EXACT or PHRASE).

It must not stop the campaign's own keywords: a PHRASE negative "car wrap" also blocks
the keyword "car wrap denver", so keywords are compared by Google's matching rule
(``blocks``), not only by identical text.

While a test runs in the campaign, the word goes to both halves in one step, so they stay
comparable.
"""

from __future__ import annotations

from typing import Any

from ads_agent.analysis.checks.search_terms import blocks
from ads_agent.changes.actions.base import Action, PolicyContext
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import NegativeKeyword, Snapshot

MAX_CHARS = 80
MAX_WORDS = 10


class AddNegativeKeyword(Action):
    name = "add_negative_keyword"
    kind = "blocked"
    required = ("campaign_id", "keyword_text", "match_type")

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        snap = ctx.snapshot
        text = (change.keyword_text or "").strip().lower()
        if change.match_type not in ("EXACT", "PHRASE"):
            return "negatives must be EXACT or PHRASE (BROAD negatives block too much)"
        if not text or len(text) > MAX_CHARS or len(text.split()) > MAX_WORDS:
            return f"negative text must be 1–{MAX_WORDS} words and at most {MAX_CHARS} characters"
        if snap.campaign(change.campaign_id) is None:
            return f"campaign {change.campaign_id} is not in the snapshot"
        listed = {
            n.campaign_id
            for n in snap.negatives
            if n.ad_group_id is None and n.text.lower() == text
        }
        if change.campaign_id in listed:
            return "this negative already exists"
        twin = ctx.history.other_half(change.campaign_id) if ctx.history else None
        change.twin_campaign_id = twin if twin not in listed else None
        negative = NegativeKeyword(
            campaign_id=change.campaign_id or "", text=text, match_type=change.match_type
        )
        for word in ctx.rules.protected_keywords:
            if word.lower() in text or blocks(negative, word):
                return f"it would block '{word}', which is on the owner's protected list"
        targets = _campaigns(change)
        for keyword in snap.keywords:
            if keyword.campaign_id not in targets or keyword.status != "ENABLED":
                continue
            if blocks(negative, keyword.text):
                return f"it would block '{keyword.text}', one of the campaign's own keywords"
        for term in snap.search_terms:
            if term.campaign_id not in targets or term.current.conversions <= 0:
                continue
            contains = change.match_type == "PHRASE" and text in term.term.lower()
            if contains or blocks(negative, term.term):
                return f"it would block '{term.term}', a search that converted"
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return self.operations(change, customer_id)[0]

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        return [
            {
                "campaignCriterionOperation": {
                    "create": {
                        "campaign": f"customers/{customer_id}/campaigns/{campaign_id}",
                        "negative": True,
                        "keyword": {"text": change.keyword_text, "matchType": change.match_type},
                    }
                }
            }
            for campaign_id in _campaigns(change)
        ]

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        return all(self._is_listed(change, campaign_id, ads) for campaign_id in _campaigns(change))

    def _is_listed(self, change: Change, campaign_id: str, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT campaign_criterion.keyword.text, campaign_criterion.keyword.match_type "
            "FROM campaign_criterion WHERE campaign_criterion.negative = TRUE "
            "AND campaign_criterion.type = 'KEYWORD' "
            f"AND campaign.id = {int(campaign_id)}"
        )
        wanted = (change.keyword_text or "").strip().lower(), change.match_type
        return any(
            (
                str(pick(r, "campaignCriterion.keyword.text", "")).lower(),
                pick(r, "campaignCriterion.keyword.matchType"),
            )
            == wanted
            for r in rows
        )

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        campaign = snapshot.campaign(change.campaign_id)
        where = f"'{campaign.name}'" if campaign else change.campaign_id
        both = " and to the other half of its test" if change.twin_campaign_id else ""
        return f"Add negative [{change.match_type}] '{change.keyword_text}' to {where}{both}"


def _campaigns(change: Change) -> list[str]:
    return [c for c in (change.campaign_id, change.twin_campaign_id) if c]
