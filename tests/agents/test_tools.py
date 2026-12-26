"""The read-only tools: one set for every company's agent."""

from __future__ import annotations

from typing import Any

from ads_agent.agents.tools import ReviewTools
from ads_agent.site.page_check import PageCheck
from tests.factories import GOOD_URL, finding, make_ctx, make_snapshot, page_check


def tools(max_calls: int = 10, checker: Any = None) -> ReviewTools:
    ctx = make_ctx(make_snapshot(), findings=[finding("f-1", ["pause_keyword"])])
    return ReviewTools(ctx, checker, max_calls=max_calls)


def test_the_same_four_for_every_company() -> None:
    names = [fn.__name__ for fn in tools().functions()]
    assert names == ["get_finding", "get_campaign", "get_search_terms", "check_page"]
    for fn in tools().functions():
        assert fn.__doc__ and "Args:" in fn.__doc__  # the libraries read the docstring


def test_get_finding() -> None:
    t = tools()
    assert t.get_finding("f-1")["allowed_actions"] == ["pause_keyword"]
    assert "No finding" in t.get_finding("nope")["error"]


def test_get_campaign_and_search_terms() -> None:
    t = tools()
    campaign = t.get_campaign("1")
    assert campaign["campaign"]["id"] == "1"
    costs = [k["current"]["cost"] for k in campaign["keywords"]]
    assert costs == sorted(costs, reverse=True)
    assert "free [EXACT]" in campaign["negatives"]
    assert "No campaign" in t.get_campaign("999")["error"]
    terms = t.get_search_terms("1", limit=500)
    assert len(terms["search_terms"]) <= 50
    assert all(term["campaign_id"] == "1" for term in terms["search_terms"])


def test_check_page_only_on_the_business_site() -> None:
    asked: list[list[str]] = []

    def checker(urls: list[str]) -> list[PageCheck]:
        asked.append(urls)
        return [page_check(u) for u in urls]

    t = tools(checker=checker)
    assert t.check_page(GOOD_URL)["ok"] is True
    assert GOOD_URL in t.ctx.page_checks  # the policy check can use it afterwards
    assert "own website" in t.check_page("https://evil.example.org/")["error"]
    assert "own website" in t.check_page("http://example.com/")["error"]
    assert asked == [[GOOD_URL]]


def test_call_limit() -> None:
    t = tools(max_calls=2)
    t.get_finding("f-1")
    t.get_campaign("1")
    assert "limit reached" in t.get_search_terms("1")["error"]
    assert t.calls == ["get_finding", "get_campaign"]
