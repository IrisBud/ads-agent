"""What every change type provides. One module per change type, one class per module."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, ClassVar

from ads_agent.analysis.findings import Findings
from ads_agent.changes.models import Change
from ads_agent.config import Rules
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.memory.edits import Kind
from ads_agent.memory.history import History
from ads_agent.memory.store import account_time
from ads_agent.site.page_check import PageCheck
from ads_agent.snapshot.models import Snapshot


@dataclass
class PolicyContext:
    snapshot: Snapshot
    rules: Rules
    findings: Findings
    page_checks: dict[str, PageCheck] = field(default_factory=dict)
    history: History | None = None  # earlier changes, and which ones are still being compared
    monthly_budget: float | None = None  # the most the owner wants to spend in a month
    now: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))

    @property
    def today(self) -> dt.date:
        """Where the ads are: in the evening in Denver it is already tomorrow in UTC."""
        return account_time(self.snapshot.account.time_zone, self.now).date()


class Action:
    """A narrow, typed change. There is deliberately no action that removes anything."""

    name: ClassVar[str]
    kind: ClassVar[Kind]  # decides if it can disturb an earlier change that is being compared
    model_may_propose: ClassVar[bool] = True
    needs_page_check: ClassVar[bool] = False  # the change's url needs a fresh live check
    required: ClassVar[tuple[str, ...]] = ()

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        """Return why the change must not be sent, or None when it may be.

        It also fills in what the change touches besides its own target (the other half of a
        running test) and what the owner should confirm twice.
        """
        raise NotImplementedError

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        """The Google Ads API MutateOperation (REST JSON) for this change."""
        raise NotImplementedError

    def operations(self, change: Change, customer_id: str) -> list[dict[str, Any]]:
        """Every operation for this change, sent in one atomic mutate."""
        return [self.operation(change, customer_id)]

    def live_check(self, change: Change, ads: GoogleAdsClient) -> str | None:
        """A last check against the live account, right before the dry run.

        For rules a snapshot can't settle (an earlier change in the same run may have
        changed the answer). Return why the change must not be sent, or None.
        """
        return None

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        """Read the live account: is this change already in effect?"""
        raise NotImplementedError

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        raise NotImplementedError

    def reach(self, change: Change, snapshot: Snapshot) -> set[str]:
        """The campaigns it changes something in; complete only after ``check``."""
        own = change.campaign_id or snapshot.campaign_of(change.ad_group_id)
        return {campaign for campaign in (own, change.twin_campaign_id) if campaign}

    def touched_resource(self, change: Change, customer_id: str) -> str | None:
        """Resource name used to spot recent changes to the same thing."""
        return None


def resource(customer_id: str, collection: str, *ids: str | None) -> str:
    return f"customers/{customer_id}/{collection}/" + "~".join(str(i) for i in ids)


def page_check_problem(change: Change, ctx: PolicyContext) -> str | None:
    """The change's url must be https and have a passing, direct check from the last hour."""
    url = change.url or ""
    if not url.startswith("https://"):
        return "the URL must start with https://"
    check = ctx.page_checks.get(url)
    if check is None or not check.is_fresh_pass_for(url, ctx.now):
        problems = ", ".join(check.problems) if check else "not checked"
        if check and check.redirected_to:
            problems = f"redirects to {check.redirected_to}"
        return f"the page has no passing check from the last hour ({problems})"
    change.page_check_id = check.id
    return None
