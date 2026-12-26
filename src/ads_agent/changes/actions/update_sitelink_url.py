"""Point a sitelink at a new URL, only after a passing live check of that exact URL.

This is the "eligibility token" rule: without a fresh page check the change can't
run, so a sitelink can never be pointed at a page that isn't live yet.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot


class UpdateSitelinkUrl(Action):
    name = "update_sitelink_url"
    kind = "extras"
    required = ("asset_id", "url")
    needs_page_check = True

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        link = ctx.snapshot.sitelink(change.asset_id)
        if link is None:
            return "sitelink is not in the snapshot"
        url = change.url or ""
        if not url.startswith("https://"):
            return "new URL must start with https://"
        if url in link.final_urls:
            return "sitelink already uses this URL"
        check = ctx.page_checks.get(url)
        if check is None or not check.is_fresh_pass_for(url, ctx.now):
            problems = ", ".join(check.problems) if check else "not checked"
            if check and check.redirected_to:
                problems = f"redirects to {check.redirected_to}"
            return f"the new page has no passing check from the last hour ({problems})"
        change.page_check_id = check.id
        return None

    def operation(self, change: Change, customer_id: str) -> dict[str, Any]:
        return {
            "assetOperation": {
                "update": {
                    "resourceName": self.touched_resource(change, customer_id),
                    "finalUrls": [change.url],
                },
                "updateMask": "finalUrls",
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            f"SELECT asset.final_urls FROM asset WHERE asset.id = {int(change.asset_id or 0)}"
        )
        return bool(rows) and pick(rows[0], "asset.finalUrls", []) == [change.url]

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        link = snapshot.sitelink(change.asset_id)
        if link is None:
            return f"Point sitelink {change.asset_id} at {change.url}"
        return (
            f"Point sitelink '{link.link_text}' from {', '.join(link.final_urls)} to {change.url}"
        )

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "assets", change.asset_id)
