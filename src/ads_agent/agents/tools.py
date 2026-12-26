"""The read-only tools an agent may call during a review. One set, for every provider.

Each tool is a plain method with typed arguments and a Google-style docstring. That is
all the companies' libraries need: Anthropic's ``beta_tool`` and Google ADK's ``FunctionTool``
build the tool schema from the signature and docstring. Tools return JSON-ready dicts.

Rules the code enforces, whatever the model asks:
- Nothing here writes anything. ``check_page`` only loads a public page.
- ``check_page`` only loads https pages on the business's own hosts (the hosts its ads,
  sitelinks and Business Profile already link to), so a URL inside a search term or a
  page can't send the agent anywhere else.
- At most ``max_calls`` calls per review; after that every tool says to answer now.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from typing import Any

from ads_agent.changes.actions import PolicyContext
from ads_agent.site.page_check import PageCheck

PageChecker = Callable[[list[str]], list[PageCheck]]

MAX_KEYWORDS = 30
MAX_NEGATIVES = 60
MAX_SEARCH_TERMS = 50


class ReviewTools:
    def __init__(
        self, ctx: PolicyContext, check_pages: PageChecker | None = None, max_calls: int = 10
    ) -> None:
        self.ctx = ctx
        self.check_pages = check_pages
        self.max_calls = max_calls
        self.calls: list[str] = []
        self.hosts = {_host(u) for u in ctx.snapshot.checked_urls()} - {""}

    def functions(self) -> list[Callable[..., dict[str, Any]]]:
        """The tools, in the order the agent sees them. None at all when it may make no call."""
        if not self.max_calls:
            return []
        return [self.get_finding, self.get_campaign, self.get_search_terms, self.check_page]

    # ------------------------------------------------------------- tools

    def get_finding(self, finding_id: str) -> dict[str, Any]:
        """Return one finding from this run with every number and id behind it.

        Args:
            finding_id: The id of a finding listed in the facts.
        """
        if limit := self._spend("get_finding"):
            return limit
        finding = self.ctx.findings.get(finding_id)
        if not finding:
            return {"error": f"No finding with id {finding_id!r} in this run."}
        return finding.model_dump(mode="json")

    def get_campaign(self, campaign_id: str) -> dict[str, Any]:
        """Return one campaign: settings, this and last period's numbers, its keywords
        (highest cost first), its negative keywords and its sitelinks.

        Args:
            campaign_id: The campaign's id, as the facts give it.
        """
        if limit := self._spend("get_campaign"):
            return limit
        snap = self.ctx.snapshot
        campaign = snap.campaign(campaign_id)
        if not campaign:
            return {"error": f"No campaign with id {campaign_id!r}."}
        keywords = sorted(
            (k for k in snap.keywords if k.campaign_id == campaign_id),
            key=lambda k: k.current.cost,
            reverse=True,
        )
        negatives = [n for n in snap.negatives if n.campaign_id == campaign_id]
        return {
            "campaign": campaign.model_dump(mode="json"),
            "keywords": [k.model_dump(mode="json") for k in keywords[:MAX_KEYWORDS]],
            "keywords_not_shown": max(0, len(keywords) - MAX_KEYWORDS),
            "negatives": [f"{n.text} [{n.match_type}]" for n in negatives[:MAX_NEGATIVES]],
            "negatives_not_shown": max(0, len(negatives) - MAX_NEGATIVES),
            "sitelinks": [
                s.model_dump(mode="json")
                for s in snap.sitelinks
                if s.campaign_id in (campaign_id, None)
            ],
        }

    def get_search_terms(self, campaign_id: str, limit: int = 25) -> dict[str, Any]:
        """Return the searches that showed a campaign's ads, highest cost first.

        Args:
            campaign_id: The campaign's id, as the facts give it.
            limit: How many searches to return, at most 50.
        """
        if over := self._spend("get_search_terms"):
            return over
        limit = max(1, min(int(limit), MAX_SEARCH_TERMS))
        terms = sorted(
            (t for t in self.ctx.snapshot.search_terms if t.campaign_id == campaign_id),
            key=lambda t: t.current.cost,
            reverse=True,
        )
        return {
            "campaign_id": campaign_id,
            "search_terms": [t.model_dump(mode="json") for t in terms[:limit]],
            "more": max(0, len(terms) - limit),
        }

    def check_page(self, url: str) -> dict[str, Any]:
        """Load one page of the business's own website now and say whether it works.

        Use it before proposing a URL that is not in working_urls.

        Args:
            url: A full https URL on the business's own website.
        """
        if limit := self._spend("check_page"):
            return limit
        if not url.startswith("https://") or _host(url) not in self.hosts:
            return {
                "error": "Only https pages on the business's own website can be checked: "
                + ", ".join(sorted(self.hosts))
            }
        if url in self.ctx.page_checks:
            check = self.ctx.page_checks[url]
        elif self.check_pages:
            check = self.check_pages([url])[0]
            self.ctx.page_checks[url] = check  # the policy check uses it later
        else:
            return {"error": "Page checks are off for this run."}
        return {
            "url": check.url,
            "ok": check.ok,
            "status": check.status,
            "redirected_to": check.redirected_to,
            "problems": check.problems,
        }

    # ----------------------------------------------------------- helpers

    def _spend(self, name: str) -> dict[str, Any] | None:
        if len(self.calls) >= self.max_calls:
            return {"error": "Tool call limit reached for this review. Answer now."}
        self.calls.append(name)
        return None


def _host(url: str) -> str:
    host = urllib.parse.urlsplit(url).hostname or ""
    return host.removeprefix("www.").lower()
