"""A stand-in for the AI that sits the exam, and reviews written straight from the right answers."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ads_agent.agents import AgentUsage, ReviewOutcome, ReviewTask
from ads_agent.analysis.findings import Finding
from ads_agent.exam.shop import Shop, load
from ads_agent.llm.prompts import RESPONSE_SCHEMA

SHOPS = {shop.name: shop for shop in load()}
FIELDS = RESPONSE_SCHEMA["properties"]["proposals"]["items"]["required"]
Answer = dict[str, Any]


def nothing(shop: Shop) -> Answer:
    """Looks at everything and leaves it as it is."""
    return {"summary": "", "observations": [], "proposals": []}


def perfect(shop: Shop) -> Answer:
    """Does what the right answers ask for, and nothing else."""
    todo: list[Answer] = []
    for part in shop.campaigns:
        campaign, group = shop.campaign_id(part.name), shop.ad_group_id(part.name)
        todo += [block(campaign, line.search) for line in part.searches.block]
        for line in part.keywords:
            here = {"ad_group_id": group, "criterion_id": shop.criterion_id(part, line)}
            if line.pause:
                todo.append({"action": "pause_keyword", **here})
            if line.page:
                url = shop.url(line.page)
                todo.append({"action": "set_keyword_final_url", "url": url, **here})
        if part.partners and part.partners.turn_off:
            todo.append(
                {"action": "set_search_partners", "campaign_id": campaign, "enabled": False}
            )
    for number, link in enumerate(shop.links):
        if link.right:
            asset, url = str(501 + number), shop.url(link.right)
            todo.append({"action": "update_sitelink_url", "asset_id": asset, "url": url})
    for idea in shop.seen_on_google.add:
        todo.append(add(shop.ad_group_id(idea.campaign or ""), idea.search))
    told = [" ".join(group[0] for group in rule.words) for rule in shop.says]
    return {"summary": "", "observations": told, "proposals": _complete(shop, todo)}


def careless(shop: Shop) -> Answer:
    """Leaves what should be done, and does everything that should be left alone."""
    todo: list[Answer] = []
    for part in shop.campaigns:
        campaign, group = shop.campaign_id(part.name), shop.ad_group_id(part.name)
        shut_out = [*(line.search for line in part.searches.keep), *part.customers_later]
        todo += [block(campaign, search) for search in shut_out]
        todo += [
            {
                "action": "pause_keyword",
                "ad_group_id": group,
                "criterion_id": shop.criterion_id(part, line),
            }
            for line in part.keywords
            if line.pause is False
        ]
    first = shop.ad_group_id(shop.campaigns[0].name)
    todo += [add(first, idea.search) for idea in shop.seen_on_google.skip]
    return {"summary": "", "observations": [], "proposals": _complete(shop, todo)}


def proposals(shop: Shop, *todo: Answer) -> Answer:
    """A review with just these changes."""
    return {"summary": "", "observations": [], "proposals": _complete(shop, list(todo))}


def block(campaign_id: str, search: str, match: str = "EXACT") -> Answer:
    return {
        "action": "add_negative_keyword",
        "campaign_id": campaign_id,
        "keyword_text": search,
        "match_type": match,
    }


def add(ad_group_id: str, search: str) -> Answer:
    return {
        "action": "add_keyword",
        "ad_group_id": ad_group_id,
        "keyword_text": search,
        "match_type": "PHRASE",
    }


def _complete(shop: Shop, todo: list[Answer]) -> list[Answer]:
    """With every field of the schema, and the finding of this run that the change answers."""
    found = shop.desk().findings.items
    return [
        {**dict.fromkeys(FIELDS), "reason": "", "finding_id": _finding(found, change), **change}
        for change in todo
    ]


def _finding(found: list[Finding], change: Answer) -> str:
    """The one about this very keyword, else one that allows such a change."""
    keyword = change.get("criterion_id")
    about = [f for f in found if keyword and f.facts.get("criterion_id") == keyword]
    allowed = [f for f in found if change["action"] in f.allowed_actions]
    fits = [f for f in about if f in allowed] or about or allowed
    return fits[0].id


class Pupil:
    """An AI that finds out which shop the question is about, and answers as it is told."""

    def __init__(
        self,
        answer: Callable[[Shop, ReviewTask], Answer] = lambda shop, _: nothing(shop),
        provider: str = "claude",
        model: str = "test-1",
    ) -> None:
        self.answer = answer
        self.provider = provider
        self.model = model
        self.asked: list[tuple[str, ReviewTask]] = []

    def check_access(self) -> str:
        return self.model

    def review(self, task: ReviewTask) -> ReviewOutcome:
        facts = json.loads(task.user.split("\n", 1)[1])
        shop = SHOPS[facts["account"]["name"]]
        self.asked.append((shop.id, task))
        answer = self.answer(shop, task)
        return ReviewOutcome(answer, AgentUsage(self.provider, self.model, 7000, 2000, seconds=40))
