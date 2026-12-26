"""Ready-made test objects. All data is made up: no real account, person or business."""

from __future__ import annotations

import datetime as dt
from typing import Any

from ads_agent.analysis.findings import Finding, Findings
from ads_agent.changes.actions import PolicyContext
from ads_agent.changes.models import Change, Plan
from ads_agent.config import Rules
from ads_agent.memory.edits import Edit
from ads_agent.memory.history import History, Look, Record
from ads_agent.site.page_check import PageCheck
from ads_agent.snapshot.models import (
    Account,
    AdUrl,
    Campaign,
    ChangeEvent,
    Keyword,
    Metrics,
    NegativeKeyword,
    Period,
    SearchQuery,
    SearchTerm,
    Sitelink,
    Snapshot,
)

CUSTOMER_ID = "1234567890"
NOW = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.UTC)
BROKEN_URL = "https://example.com/#contact"
GOOD_URL = "https://example.com/quote/"


def m(impressions: int = 0, clicks: int = 0, cost: float = 0.0, conversions: float = 0) -> Metrics:
    return Metrics(impressions=impressions, clicks=clicks, cost=cost, conversions=conversions)


def kw(
    criterion_id: str,
    text: str,
    *,
    clicks: int = 0,
    cost: float = 0.0,
    conversions: float = 0,
    match_type: str = "BROAD",
    status: str = "ENABLED",
    campaign_id: str = "1",
    ad_group_id: str = "11",
) -> Keyword:
    return Keyword(
        campaign_id=campaign_id,
        ad_group_id=ad_group_id,
        ad_group_name="Wraps",
        criterion_id=criterion_id,
        text=text,
        match_type=match_type,
        status=status,
        current=m(clicks * 10, clicks, cost, conversions),
    )


def term(
    text: str, *, cost: float, conversions: float = 0, campaign_id: str = "1", status: str = "NONE"
) -> SearchTerm:
    return SearchTerm(
        term=text,
        status=status,
        campaign_id=campaign_id,
        ad_group_id="11" if campaign_id == "1" else "21",
        current=m(100, 10, cost, conversions),
    )


def make_snapshot(**overrides: Any) -> Snapshot:
    data: dict[str, Any] = {
        "run_id": "20261202-120000-abcd",
        "created_at": NOW,
        "account": Account(
            customer_id=CUSTOMER_ID, name="Example Wraps Co", currency="USD", time_zone="UTC"
        ),
        "current": Period(start=dt.date(2026, 11, 4), end=dt.date(2026, 12, 1)),
        "previous": Period(start=dt.date(2026, 10, 7), end=dt.date(2026, 11, 3)),
        "campaigns": [
            Campaign(
                id="1",
                name="Wraps - Search",
                status="ENABLED",
                channel="SEARCH",
                bidding_strategy="MAXIMIZE_CLICKS",
                budget_id="91",
                daily_budget=50.0,
                current=m(1000, 300, 1200.0, 10),
                previous=m(900, 250, 1100.0, 8),
            ),
            Campaign(
                id="2",
                name="PPF",
                status="ENABLED",
                channel="SEARCH",
                bidding_strategy="MAXIMIZE_CONVERSIONS",
                budget_id="92",
                daily_budget=20.0,
                current=m(200, 40, 560.0, 2),
                previous=m(150, 30, 400.0, 1),
            ),
        ],
        "keywords": [
            kw("101", "vinyl wrap", clicks=90, cost=260.0),  # 3 leads were due
            kw(
                "102", "car wrap denver", clicks=150, cost=600.0, conversions=8, match_type="PHRASE"
            ),
            kw("103", "new keyword", clicks=5, cost=110.0),
            kw("104", "cybertruck wrap", clicks=30, cost=90.0),
            kw("105", "wrap shop", clicks=25, cost=70.0),
            kw("106", "paused one", clicks=60, status="PAUSED"),
        ],
        "search_terms": [
            term("diy wrap kit", cost=45.0),
            term("wrap jobs near me", cost=12.0),
            term("cheap", cost=2.0),
            term("ppf cost denver", cost=30.0, conversions=1, campaign_id="2"),
            term("free wrap", cost=9.0, status="EXCLUDED"),
        ],
        "negatives": [NegativeKeyword(campaign_id="1", text="free", match_type="EXACT")],
        "sitelinks": [
            Sitelink(asset_id="501", link_text="Free Quote", final_urls=[BROKEN_URL]),
            Sitelink(
                asset_id="502",
                link_text="Gallery",
                final_urls=["https://example.com/gallery/"],
                campaign_id="1",
            ),
        ],
        "ad_urls": [AdUrl(ad_id="601", ad_group_id="11", final_urls=["https://example.com/"])],
        "changes": [
            ChangeEvent(
                changed_at="2026-11-30 09:00:00",
                resource_type="AD_GROUP_CRITERION",
                resource_name=f"customers/{CUSTOMER_ID}/adGroupCriteria/11~105",
                client_type="GOOGLE_ADS_RECOMMENDATIONS",
                operation="UPDATE",
            ),
            ChangeEvent(
                changed_at="2026-11-01 09:00:00",
                resource_type="AD_GROUP_CRITERION",
                resource_name=f"customers/{CUSTOMER_ID}/adGroupCriteria/11~101",
                client_type="GOOGLE_ADS_WEB_CLIENT",
                operation="UPDATE",
            ),
        ],
        "search_console_period": Period(start=dt.date(2026, 11, 1), end=dt.date(2026, 11, 28)),
        "search_queries": [
            SearchQuery(query="car wrap denver", clicks=20, impressions=300, position=3.1),
            SearchQuery(query="ceramic coating denver", clicks=4, impressions=120, position=8.0),
            SearchQuery(query="paint protection film", clicks=1, impressions=80, position=11.2),
            SearchQuery(query="rare search", clicks=0, impressions=10, position=30.0),
        ],
        "repo": "example/site",
        "repo_files": ["index.html", "quote/index.html", "assets/logo.png"],
    }
    data.update(overrides)
    return Snapshot(**data)


def page_check(
    url: str,
    *,
    ok: bool = True,
    age: dt.timedelta = dt.timedelta(0),
    problems: list[str] | None = None,
) -> PageCheck:
    return PageCheck(
        id=f"pc-{abs(hash(url)) % 10_000:04d}",
        url=url,
        ok=ok,
        status=200 if ok else 404,
        final_url=url,
        problems=problems or ([] if ok else ["returned 404"]),
        checked_at=NOW - age,
    )


def finding(fid: str, allowed: list[str], check: str = "test") -> Finding:
    return Finding(
        id=fid, check=check, severity="warning", title=fid, facts={}, allowed_actions=allowed
    )


def make_ctx(
    snapshot: Snapshot | None = None,
    *,
    rules: Rules | None = None,
    findings: list[Finding] | None = None,
    page_checks: list[PageCheck] | None = None,
    earlier: list[Record] | None = None,
) -> PolicyContext:
    snap = snapshot or make_snapshot()
    return PolicyContext(
        snapshot=snap,
        rules=rules or Rules(),
        findings=Findings(run_id=snap.run_id, items=findings or []),
        page_checks={c.url: c for c in page_checks or []},
        history=History(since=dt.date(2026, 11, 3), today=NOW.date(), records=earlier or []),
        now=NOW,
    )


def earlier_change(campaign_id: str = "1") -> Record:
    """A big change of Nov 28 that still needs quiet days until Dec 13."""
    day = dt.date(2026, 11, 28)
    at = dt.datetime(2026, 11, 28, 10)
    budget = Edit(id="b", at=at, by="", kind="budget", op="changed", campaign_id=campaign_id)
    look = Look(outcome="early", starts=day + dt.timedelta(days=1))
    return Record(
        id="big",
        size="big",
        campaign_id=campaign_id,
        first=day,
        last=day,
        edits=[budget],
        look=look,
    )


def running_test(campaign_id: str = "1", trial_id: str = "2") -> Record:
    """A test of two versions that ends on Dec 20."""
    day = dt.date(2026, 11, 20)
    return Record(
        id="test",
        size="test",
        campaign_id=campaign_id,
        trial_id=trial_id,
        first=day,
        last=day,
        ends=dt.date(2026, 12, 20),
        edits=[],
        look=Look(outcome="same", starts=day),
    )


def change(action: str, **fields: Any) -> Change:
    fields.setdefault("id", "chg-001")
    fields.setdefault("source", "owner")
    return Change(action=action, **fields)


def make_plan(changes: list[Change]) -> Plan:
    return Plan(
        run_id="20261202-120000-abcd", created_at=NOW, customer_id=CUSTOMER_ID, changes=changes
    )
