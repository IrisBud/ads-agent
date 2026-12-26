"""The plan file (``plan.json``): our own small change schema, not raw API calls.

The owner can read and edit this file. Every field is checked again by code before
anything is sent, so an edited or hand-written plan is never trusted as-is.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

ActionName = Literal[
    "add_callout",
    "add_keyword",
    "add_negative_keyword",
    "add_promotion",
    "change_ad_text",
    "create_ad_group",
    "create_responsive_search_ad",
    "pause_ad",
    "pause_keyword",
    "set_campaign_budget",
    "set_click_limit",
    "set_search_partners",
    "set_keyword_final_url",
    "update_sitelink_url",
]
Status = Literal["proposed", "blocked", "validated", "applied", "failed", "skipped"]
MatchType = Literal["EXACT", "PHRASE", "BROAD"]


class KeywordSpec(BaseModel):
    """A keyword for a new ad group."""

    text: str
    match_type: MatchType


class NewLine(BaseModel):
    """One line of an ad that gets another text."""

    old: str
    new: str


class Change(BaseModel):
    id: str
    action: ActionName
    source: Literal["model", "owner"] = "model"
    finding_id: str | None = None
    reason: str = ""

    # Targets and values: which ones are required depends on the action.
    campaign_id: str | None = None
    ad_group_id: str | None = None
    criterion_id: str | None = None
    asset_id: str | None = None
    keyword_text: str | None = None
    match_type: MatchType | None = None
    daily_budget: float | None = None
    click_limit: float | None = None
    url: str | None = None
    enabled: bool | None = None

    # Ads, ad groups and assets (owner changes only, apart from add_keyword).
    ad_id: str | None = None
    lines: list[NewLine] = Field(default_factory=list)  # new text in an existing ad
    name: str | None = None  # a new ad group's name
    keywords: list[KeywordSpec] = Field(default_factory=list)
    headlines: list[str] = Field(default_factory=list)
    descriptions: list[str] = Field(default_factory=list)
    path1: str | None = None
    path2: str | None = None
    text: str | None = None  # callout text, or what a promotion is for
    percent_off: int | None = None
    start_date: str | None = None  # YYYY-MM-DD
    end_date: str | None = None  # the last day

    # Filled in by the policy check, never by the model.
    budget_id: str | None = None
    page_check_id: str | None = None
    twin_campaign_id: str | None = None  # the other half of a running test gets it too
    twin_ad_ids: list[str] = Field(default_factory=list)  # the test's copies of the ad, too
    ad_texts: dict[str, Any] = Field(default_factory=dict)  # each ad's lines, as they are sent
    caution: str | None = None  # the owner may do it, but should know this first
    ask_again: str | None = None  # a lot more money: why the amount is asked a second time

    status: Status = "proposed"
    blocked_reason: str | None = None
    sent_at: dt.datetime | None = None  # when Google took it
    result: dict[str, Any] | None = None

    def key(self) -> tuple[Any, ...]:
        """Two changes with the same key do the same thing (used to drop duplicates)."""
        return (
            self.action,
            self.campaign_id,
            self.ad_group_id,
            self.criterion_id,
            self.asset_id,
            (self.keyword_text or "").lower(),
            self.match_type,
            self.daily_budget,
            self.click_limit,
            self.url,
            self.enabled,
            self.ad_id,
            tuple((line.old, line.new) for line in self.lines),
            self.name,
            tuple((k.text.lower(), k.match_type) for k in self.keywords),
            tuple(self.headlines),
            tuple(self.descriptions),
            (self.text or "").lower(),
            self.percent_off,
            self.start_date,
            self.end_date,
        )


def next_id(prefix: str, changes: list[Change]) -> str:
    """'own-1', then 'own-2': for a change that joins an existing plan."""
    known = (re.fullmatch(rf"{prefix}-(\d+)", change.id) for change in changes)
    return f"{prefix}-{max((int(one[1]) for one in known if one), default=0) + 1}"


class Plan(BaseModel):
    run_id: str
    created_at: dt.datetime
    customer_id: str
    summary: str = ""
    observations: list[str] = Field(default_factory=list)
    changes: list[Change] = Field(default_factory=list)

    def get(self, change_id: str) -> Change | None:
        return next((c for c in self.changes if c.id == change_id), None)

    def select(self, ids: list[str] | None) -> list[Change]:
        """The requested changes, or every change still waiting when ids is None."""
        if ids is None:
            return [c for c in self.changes if c.status in ("proposed", "validated")]
        missing = [i for i in ids if self.get(i) is None]
        if missing:
            raise KeyError(f"No change with id {', '.join(missing)} in this plan")
        return [c for c in self.changes if c.id in ids]
