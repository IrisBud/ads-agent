"""Send one keyword's clicks to a better page, after a passing live check of that page.

A keyword-level final URL overrides the ad's for that keyword only. It fixes the
common Quality Score problem of a specific search (say "tesla wrap") landing on a
general page when the site has a page made for it. Like a sitelink URL, the new
page needs a passing live check from the last hour. Undo: clear the keyword's
final URL in Google Ads.
"""

from __future__ import annotations

from typing import Any

from ads_agent.changes.actions.base import Action, PolicyContext, resource
from ads_agent.changes.models import Change
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import Snapshot


class SetKeywordFinalUrl(Action):
    name = "set_keyword_final_url"
    kind = "page"
    required = ("ad_group_id", "criterion_id", "url")
    needs_page_check = True

    def check(self, change: Change, ctx: PolicyContext) -> str | None:
        kw = ctx.snapshot.keyword(change.ad_group_id, change.criterion_id)
        if kw is None:
            return "keyword is not in the snapshot"
        url = change.url or ""
        if not url.startswith("https://"):
            return "new URL must start with https://"
        if kw.final_urls == [url]:
            return "keyword already uses this URL"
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
            "adGroupCriterionOperation": {
                "update": {
                    "resourceName": self.touched_resource(change, customer_id),
                    "finalUrls": [change.url],
                },
                "updateMask": "finalUrls",
            }
        }

    def is_done(self, change: Change, ads: GoogleAdsClient) -> bool:
        rows = ads.search(
            "SELECT ad_group_criterion.final_urls FROM ad_group_criterion "
            f"WHERE ad_group.id = {int(change.ad_group_id or 0)} "
            f"AND ad_group_criterion.criterion_id = {int(change.criterion_id or 0)}"
        )
        return bool(rows) and pick(rows[0], "adGroupCriterion.finalUrls", []) == [change.url]

    def describe(self, change: Change, snapshot: Snapshot) -> str:
        kw = snapshot.keyword(change.ad_group_id, change.criterion_id)
        name = f"'{kw.text}' [{kw.match_type}]" if kw else change.criterion_id
        return f"Send keyword {name} to {change.url}"

    def touched_resource(self, change: Change, customer_id: str) -> str:
        return resource(customer_id, "adGroupCriteria", change.ad_group_id, change.criterion_id)
