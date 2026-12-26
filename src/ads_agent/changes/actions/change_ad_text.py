"""Give lines of an ad another text. Owner-only: what the ads say is the owner's word.

The ad stays the same ad and keeps its history; only Google's review starts again. Google takes
the text of an ad only as a whole, so the ad is read right before the change and every other line
goes back as it is, with its fixed place.

With an ``end_date`` Ads Agent remembers the way back, because Google has no end date for a line:
from the day after, each report asks to put the old line back (``changes/put_back.py``).

While a test runs in the campaign, its copy of the ad gets the same text in one step. Google
shows most ads in both halves anyway; a copy with an id of its own is found by its ad group.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.ad_text import DESCRIPTION_MAX, HEADLINE_MAX, line_problem
from ads_agent.changes.actions.asset_dates import dates_problem
from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change, NewLine
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.memory.history import History
from ads_agent.snapshot import gaql
from ads_agent.snapshot.models import AdLine, AdUrl, Snapshot


class ChangeAdText(Action):
    name = "change_ad_text"
    kind = "ad"
    model_may_propose = False
    required = ("ad_id",)

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        if change.source != "owner":
            return "the text of an ad is changed by the owner only, never by the model"
        ad = ctx.snapshot.ad(change.ad_id)
        if ad is None:
            return "ad is not in the snapshot"
        if not change.lines:
            return "it doesn't say which line to change"
        if change.start_date:
            return "a start date isn't possible: the text changes right after your yes"
        copies = copies_in_test(ad, change.lines, ctx.snapshot, ctx.history)
        for one in (ad, *copies):
            if problem := text_problem(one, change.lines):
                return problem
        change.twin_ad_ids = [one.ad_id for one in copies]
        return dates_problem(change, ctx.today, need_end=False)

    def live_check(self, change: Change, ads: GoogleAdsClient) -> str | None:
        live = _read(change, ads)
        change.ad_texts = {}
        for ad_id in ad_ids(change):
            if ad_id not in live:
                return "the ad is no longer in the account"
            if problem := text_problem(live[ad_id], change.lines):
                return problem
            change.ad_texts[ad_id] = _as_sent(rewritten(live[ad_id], change.lines))
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return self.operations(change, customer_id)[0]

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        return [
            {
                "adOperation": {
                    "update": {
                        "resourceName": resource(customer_id, "ads", ad_id),
                        "responsiveSearchAd": texts,
                    },
                    "updateMask": "responsiveSearchAd.headlines,responsiveSearchAd.descriptions",
                }
            }
            for ad_id, texts in change.ad_texts.items()
        ]

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        live = _read(change, ads)
        return len(live) == len(ad_ids(change)) and all(
            line.new in ad.texts and line.old not in ad.texts
            for ad in live.values()
            for line in change.lines
        )

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        ad = snapshot.ad(change.ad_id)
        where = f"'{ad.ad_group}'" if ad and ad.ad_group else change.ad_id
        new = ", ".join(f"'{line.old}' to '{line.new}'" for line in change.lines)
        until = f" until {change.end_date}" if change.end_date else ""
        both = " and of its copy in the test" if change.twin_ad_ids else ""
        return f"Change the text of the ad in {where}{both}: {new}{until}"

    def reach(self, change: Change, snapshot: Snapshot) -> set[str]:
        rows = [a for a in snapshot.ad_urls if a.ad_id in ad_ids(change) and a.campaign_id]
        shown = [a for a in rows if a.status == "ENABLED"]
        return {a.campaign_id for a in shown or rows}

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "ads", change.ad_id)


def ad_ids(change: Change) -> list[str]:
    return [ad_id for ad_id in (change.ad_id, *change.twin_ad_ids) if ad_id]


def copies_in_test(
    ad: AdUrl, lines: list[NewLine], snapshot: Snapshot, history: History | None
) -> list[AdUrl]:
    """The ads with the same lines in the other half of a running test, if it has its own."""
    other = history.other_half(ad.campaign_id) if history else None
    here = {one.ad_id for one in snapshot.ad_urls if one.campaign_id == ad.campaign_id}
    return [
        one
        for one in snapshot.ad_urls
        if other == one.campaign_id
        and one.ad_group == ad.ad_group
        and one.ad_id not in here
        and one.status == "ENABLED"
        and all(line.old in one.texts for line in lines)
    ]


def text_problem(ad: AdUrl, lines: list[NewLine]) -> str | None:
    """Why the ad can't get this text, or None."""
    if not ad.headlines:
        return "only the text of a responsive search ad can be changed"
    for line in lines:
        if line.new in ad.texts:
            return f"the ad already has the line '{line.new}'"
        if line.old not in ad.texts:
            return f"the ad has no line '{line.old}' (any more)"
        if problem := line_problem(line.new, limit_for(ad, line.old)):
            return problem
    new = rewritten(ad, lines)
    for group in (new.headlines, new.descriptions):
        texts = [line.text.lower() for line in group]
        if twice := next((t.text for t in group if texts.count(t.text.lower()) > 1), None):
            return f"the ad would have the line '{twice}' twice"
    return None


def limit_for(ad: AdUrl, line: str) -> int:
    """How many characters fit where this line is."""
    return HEADLINE_MAX if line in [h.text for h in ad.headlines] else DESCRIPTION_MAX


def rewritten(ad: AdUrl, lines: list[NewLine]) -> AdUrl:
    """The ad with its new text. Every line keeps its place."""
    new = {line.old: line.new for line in lines}

    def swap(group: list[AdLine]) -> list[AdLine]:
        return [line.model_copy(update={"text": new.get(line.text, line.text)}) for line in group]

    return ad.model_copy(
        update={"headlines": swap(ad.headlines), "descriptions": swap(ad.descriptions)}
    )


def _read(change: Change, ads: GoogleAdsClient) -> dict[str, AdUrl]:
    """The ads as they are right now."""
    rows = ads.search(gaql.ads_by_id(ad_ids(change)))
    return {ad.ad_id: ad for ad in gaql.parse_ad_urls(rows)}


def _as_sent(ad: AdUrl) -> dict[str, Any]:
    def group(lines: list[AdLine]) -> list[dict[str, str]]:
        return [{"text": x.text} | ({"pinnedField": x.pin} if x.pin else {}) for x in lines]

    return {"headlines": group(ad.headlines), "descriptions": group(ad.descriptions)}
