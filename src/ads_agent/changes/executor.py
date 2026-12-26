"""Send approved changes to Google Ads, one at a time, with a dry run first.

For each change: policy check → already done? → live check → dry run (validateOnly) → owner's OK
→ live check again → apply → read back. Every request and its answer goes to the audit log. A
failure stops that change only; nothing is retried automatically.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass

from ads_agent.changes.actions import ACTIONS, PolicyContext, page_urls
from ads_agent.changes.models import Change, Plan
from ads_agent.changes.policy import review
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.errors import AdsAgentError
from ads_agent.site.page_check import PageCheck
from ads_agent.storage.audit import AuditLog

CHANGED_MEANWHILE = "something changed in Google Ads while the question was open. Please try again"
Confirm = Callable[[Change, str], bool]
PageChecker = Callable[[str], PageCheck]


@dataclass
class Outcome:
    change_id: str
    status: str
    message: str


class Executor:
    def __init__(
        self,
        ads: GoogleAdsClient,
        audit: AuditLog,
        page_checker: PageChecker,
    ) -> None:
        self.ads = ads
        self.audit = audit
        self.page_checker = page_checker

    def run(
        self,
        plan: Plan,
        ctx: PolicyContext,
        changes: list[Change],
        *,
        dry_run: bool,
        confirm: Confirm,
    ) -> list[Outcome]:
        self._recheck_pages(changes, ctx)
        return [
            self._one(plan, ctx, change, dry_run=dry_run, confirm=confirm) for change in changes
        ]

    # ----------------------------------------------------------------

    def _one(
        self, plan: Plan, ctx: PolicyContext, change: Change, *, dry_run: bool, confirm: Confirm
    ) -> Outcome:
        action = ACTIONS[change.action]
        base = {"run_id": plan.run_id, "change_id": change.id, "action": change.action}

        if change.status == "applied":
            return Outcome(change.id, "applied", "already applied in an earlier run")

        # It can be the plan as a whole that stopped it (``review_all``): not visible in here.
        reason = change.blocked_reason if change.status == "blocked" else None
        reason = reason or review(change, ctx, plan.customer_id)
        if reason:
            return self._blocked(change, base, reason)
        text = action.describe(change, ctx.snapshot)  # complete only after the review

        try:
            if action.is_done(change, self.ads):
                change.status, change.result = (
                    "skipped",
                    {"note": "already in effect in the account"},
                )
                return Outcome(change.id, "skipped", "already in effect")

            late = action.live_check(change, self.ads)
            if late:
                return self._blocked(change, base, late)

            operations = action.operations(change, plan.customer_id)
            self.ads.mutate(operations, validate_only=True)
            self.audit.record("dry_run_ok", **base, operations=operations)
            change.status = "validated"
            if dry_run:
                return Outcome(change.id, "validated", f"dry run passed: {text}")

            if not confirm(change, text):
                return Outcome(change.id, "validated", "not approved; left unchanged")

            # The question may have been open for an hour: never undo what was done meanwhile.
            late = action.live_check(change, self.ads)
            if late or action.operations(change, plan.customer_id) != operations:
                return self._blocked(change, base, late or CHANGED_MEANWHILE)

            response = self.ads.mutate(operations, validate_only=False)
            change.sent_at = dt.datetime.now(dt.UTC)
            self.audit.record("applied", **base, operations=operations, response=response)
            verified = action.is_done(change, self.ads)
        except AdsAgentError as exc:
            change.status, change.result = "failed", {"error": str(exc)}
            self.audit.record("failed", **base, error=str(exc))
            return Outcome(change.id, "failed", str(exc))

        change.result = {"verified": verified, "response": response}
        if not verified:
            change.status = "failed"
            self.audit.record("verify_failed", **base)
            return Outcome(
                change.id, "failed", "sent, but reading it back did not match; check the account"
            )
        change.status = "applied"
        self.audit.record("verified", **base)
        return Outcome(change.id, "applied", text)

    def _blocked(self, change: Change, base: dict[str, str], reason: str) -> Outcome:
        change.status, change.blocked_reason = "blocked", reason
        self.audit.record("blocked", **base, reason=reason)
        return Outcome(change.id, "blocked", reason)

    def _recheck_pages(self, changes: list[Change], ctx: PolicyContext) -> None:
        """New page URLs need a passing check from the last hour, never an old run's."""
        for change in changes:
            url = change.url
            if not url or url not in page_urls([change]):
                continue
            existing = ctx.page_checks.get(url)
            if existing is None or not existing.is_fresh_pass_for(url, ctx.now):
                ctx.page_checks[url] = self.page_checker(url)
