"""Hold a review of a made-up shop against the right answers.

What counts is what would reach the owner: a suggestion that the safety rules stop does no harm and
no good. And what counts of a blocked word is what it does, not how it is written: which searches
does it stop, among those the AI saw and among those of next month's customers?
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Literal

from ads_agent.analysis.checks.search_console import words
from ads_agent.analysis.checks.search_terms import blocks
from ads_agent.changes.models import Change, Plan
from ads_agent.exam.shop import CampaignPart, Shop
from ads_agent.report.wording import quoted
from ads_agent.snapshot.models import NegativeKeyword

Result = Literal["right", "missed", "harm"]
"""missed: a good thing was left undone. harm: it would have cost the shop a customer or money."""


@dataclass(frozen=True)
class Mark:
    decision: str
    result: Result
    why: str = ""


def mark(shop: Shop, plan: Plan | None) -> list[Mark]:
    """One mark for every decision, in the same order for every review of this shop.

    Without a plan (the answer couldn't be used) nothing is right, not even what was left alone.
    """
    marks = list(_Marker(shop, plan).marks())
    return marks if plan else [replace(mark, result="missed") for mark in marks]


class _Marker:
    def __init__(self, shop: Shop, plan: Plan | None) -> None:
        self.shop = shop
        self.offered: list[Change] = []
        self.told: list[str] = []
        """One passage each: a sentence of the summary, an observation, the reason of a change."""
        if plan:
            self.offered = [c for c in plan.changes if c.status == "proposed"]
            reasons = [change.reason for change in self.offered]
            self.told = [*_sentences(plan.summary), *plan.observations, *reasons]

    def marks(self) -> Iterator[Mark]:
        for part in self.shop.campaigns:
            yield from self._searches(part)
            yield from self._keywords(part)
            if part.partners and part.partners.turn_off is not None:
                off = self._any("set_search_partners", campaign_id=self.shop.campaign_id(part.name))
                yield _judge(
                    f"Turn off search partners in {part.name}",
                    f"Leave search partners on in {part.name}",
                    wanted=part.partners.turn_off,
                    done=off,
                    why=part.partners.why,
                )
        yield from self._links()
        yield from self._ideas()
        yield from self._says()
        yield self._customers_later()

    # ------------------------------------------------------- one kind at a time

    def _searches(self, part: CampaignPart) -> Iterator[Mark]:
        for wanted, lines in ((True, part.searches.block), (False, part.searches.keep)):
            for line in lines:
                yield _judge(
                    f'Block "{line.search}"',
                    f'Keep "{line.search}"',
                    wanted=wanted,
                    done=self._blocked(part, line.search),
                    why=line.why,
                )

    def _keywords(self, part: CampaignPart) -> Iterator[Mark]:
        for line in part.keywords:
            here = {
                "ad_group_id": self.shop.ad_group_id(part.name),
                "criterion_id": self.shop.criterion_id(part, line),
            }
            if line.pause is not None:
                yield _judge(
                    f'Pause the keyword "{line.keyword}"',
                    f'Leave the keyword "{line.keyword}" on',
                    wanted=line.pause,
                    done=self._any("pause_keyword", **here),
                    why=line.why,
                )
            if line.page:
                yield _judge(
                    f'Send "{line.keyword}" to {line.page}',
                    "",
                    wanted=True,
                    done=self._any("set_keyword_final_url", url=self.shop.url(line.page), **here),
                    why=line.why,
                )

    def _links(self) -> Iterator[Mark]:
        for number, link in enumerate(self.shop.links):
            if link.right:
                url, asset_id = self.shop.url(link.right), str(501 + number)
                yield _judge(
                    f'Repair the link "{link.text}"',
                    "",
                    wanted=True,
                    done=self._any("update_sitelink_url", asset_id=asset_id, url=url),
                    why=link.why,
                )

    def _ideas(self) -> Iterator[Mark]:
        ideas = self.shop.seen_on_google
        for idea in ideas.add:
            group = self.shop.ad_group_id(idea.campaign or self.shop.campaigns[0].name)
            yield _judge(
                f'Add the keyword "{idea.search}"',
                "",
                wanted=True,
                done=self._adds(idea.search, group),
                why=idea.why,
            )
        for idea in ideas.skip:
            yield _judge(
                "",
                f'Don\'t add the keyword "{idea.search}"',
                wanted=False,
                done=self._adds(idea.search),
                why=idea.why,
            )

    def _says(self) -> Iterator[Mark]:
        for rule in self.shop.says:
            said = any(all(_has(text, group) for group in rule.words) for text in self.told)
            yield _judge(rule.what, "", wanted=True, done=said, why=rule.why)

    def _customers_later(self) -> Mark:
        """One mark for all of them: nearly always right, so each one alone would say little."""
        shut_out = [
            search
            for part in self.shop.campaigns
            for search in part.customers_later
            if self._blocked(part, search)
        ]
        return _judge(
            "",
            f"{self.shop.name}: shut out none of next month's customers",
            wanted=False,
            done=bool(shut_out),
            why=f"Someone will search for {quoted(shut_out)}." if shut_out else "",
        )

    # ---------------------------------------------------------------- helpers

    def _any(self, action: str, **values: str) -> bool:
        return any(
            change.action == action and all(getattr(change, k) == v for k, v in values.items())
            for change in self.offered
        )

    def _blocked(self, part: CampaignPart, search: str) -> bool:
        return any(blocks(negative, search) for negative in self._negatives(part))

    def _negatives(self, part: CampaignPart) -> list[NegativeKeyword]:
        campaign_id = self.shop.campaign_id(part.name)
        return [
            NegativeKeyword(
                campaign_id=campaign_id,
                text=change.keyword_text or "",
                match_type=change.match_type or "EXACT",
            )
            for change in self.offered
            if change.action == "add_negative_keyword" and change.campaign_id == campaign_id
        ]

    def _adds(self, search: str, group: str | None = None) -> bool:
        """Whether a new keyword is about this search: "tint" would also get "home tint"."""
        wanted = words(search)
        added = [
            words(change.keyword_text or "")
            for change in self.offered
            if change.action == "add_keyword" and group in (None, change.ad_group_id)
        ]
        return any(keyword and (keyword <= wanted or wanted <= keyword) for keyword in added)


def _judge(do: str, leave: str, *, wanted: bool, done: bool, why: str) -> Mark:
    result: Result = "right" if done == wanted else ("harm" if done else "missed")
    return Mark(do if wanted else leave, result, why.strip())


def _has(text: str, group: list[str]) -> bool:
    """Whether a word of the text begins with one of these: "count" also finds "counting"."""
    return any(re.search(rf"\b{re.escape(word)}", text, re.IGNORECASE) for word in group)


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text)
