"""A made-up shop, so an owner can look around before connecting anything.

Every name, number and address here is invented. The snapshot goes through the same checks
and the same safety rules as a real one, so what the page shows is what the tool does. The
proposals stand in for what a model would write; one of them is wrong on purpose, to show
the safety rules stopping it.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from ads_agent.analysis.checks import CheckInputs, run_all
from ads_agent.analysis.findings import Findings
from ads_agent.changes.actions import PolicyContext
from ads_agent.changes.models import Change, Plan
from ads_agent.changes.policy import review_all
from ads_agent.changes.put_back import put_back
from ads_agent.config import Rules, Settings, ShopSettings
from ads_agent.memory.edits import OURS, Edit, read_edits
from ads_agent.memory.endings import Ending
from ads_agent.memory.history import History, look_back
from ads_agent.site.page_check import PageCheck
from ads_agent.snapshot.collector import REPORTING_LAG_DAYS, changes_since, periods
from ads_agent.snapshot.models import (
    Account,
    AdLine,
    AdUrl,
    BusinessProfile,
    Campaign,
    ChangeEvent,
    ConversionAction,
    Day,
    Keyword,
    Metrics,
    NegativeKeyword,
    ProfileSearch,
    SearchQuery,
    SearchTerm,
    Sitelink,
    Snapshot,
)

RUN_ID = "example"
SHOP_NAME = "Example Wrap Shop"
SITE = "https://example.com"
WRAPS, TINT = "1", "2"
BY_HAND = "GOOGLE_ADS_WEB_CLIENT"
OLD_OFFER, OFFER = "Free Rear Tint With A Wrap", "This Month: 10% Off Tint"


def settings() -> Settings:
    return Settings(
        shop=ShopSettings(
            services=["color_wraps", "commercial_wraps", "ppf", "tint", "ceramic"],
            monthly_budget=1500,
        ),
        rules=Rules(target_cpa=120, protected_keywords=["example wrap"]),
    )


def snapshot(today: dt.date | None = None) -> Snapshot:
    today = today or dt.date.today()
    current, previous = periods(28, today)
    lagged, lagged_previous = periods(28, today - dt.timedelta(days=REPORTING_LAG_DAYS))
    last_month = today.replace(day=1) - dt.timedelta(days=1)
    return Snapshot(
        run_id=RUN_ID,
        created_at=dt.datetime.now(dt.UTC),
        account=Account(
            customer_id="0000000000", name=SHOP_NAME, currency="USD", time_zone="America/Chicago"
        ),
        current=current,
        previous=previous,
        campaigns=[
            Campaign(
                id=WRAPS,
                name="Car wraps",
                status="ENABLED",
                channel="SEARCH",
                bidding_strategy="TARGET_SPEND",
                click_limit=6,
                daily_budget=40,
                search_partners=True,
                display_network=False,
                current=_m(5120, 243, 1081.35, 11),
                previous=_m(4760, 228, 1034.10, 9),
                by_network={
                    "SEARCH": _m(3940, 206, 963.15, 11),
                    "SEARCH_PARTNERS": _m(1180, 37, 118.20, 0),
                },
            ),
            Campaign(
                id=TINT,
                name="Window tint",
                status="ENABLED",
                channel="SEARCH",
                bidding_strategy="TARGET_SPEND",
                click_limit=5,
                daily_budget=15,
                search_partners=False,
                display_network=False,
                current=_m(1930, 88, 312.40, 4),
                previous=_m(1810, 81, 296.75, 4),
                by_network={"SEARCH": _m(1930, 88, 312.40, 4)},
            ),
        ],
        keywords=[
            _keyword(WRAPS, "101", "car wrap near me", "PHRASE", _m(2150, 104, 468.30, 7), 7),
            _keyword(WRAPS, "102", "color change wrap", "PHRASE", _m(890, 46, 212.85, 4), 6),
            _keyword(WRAPS, "103", "vinyl wrap", "BROAD", _m(1840, 70, 298.40, 0), 3),
            _keyword(WRAPS, "104", "truck wraps", "PHRASE", _m(240, 23, 101.80, 0), 3),
            _keyword(TINT, "201", "window tint near me", "PHRASE", _m(1930, 88, 312.40, 4), 8),
        ],
        search_terms=[
            _term("diy vinyl wrap kit", _m(212, 9, 38.60, 0)),
            _term("vinyl wrap roll amazon", _m(140, 6, 24.15, 0)),
            _term("powder coating wheels", _m(96, 5, 21.70, 0)),
            _term("car wrap jobs near me", _m(88, 4, 16.90, 0)),
            _term("matte black wrap cost", _m(61, 3, 13.35, 0)),
            _term("car wrap near me", _m(720, 51, 226.40, 6)),
            _term("color change wrap price", _m(130, 11, 52.10, 2)),
        ],
        negatives=[NegativeKeyword(campaign_id=WRAPS, text="wrapping paper", match_type="PHRASE")],
        sitelinks=[
            Sitelink(asset_id="501", link_text="Free Quote", final_urls=[f"{SITE}/free-quote/"]),
            Sitelink(asset_id="502", link_text="Gallery", final_urls=[f"{SITE}/gallery/"]),
        ],
        ad_urls=[
            _ad("601", WRAPS, f"{SITE}/car-wraps/", "Color Change Car Wraps", OLD_OFFER),
            _ad("602", TINT, f"{SITE}/window-tint/", "Ceramic Window Tint", OFFER),
        ],
        changes=_changes(today),
        changes_since=changes_since(today),
        days=_days(previous.start),
        conversion_actions=[
            ConversionAction(
                id="71",
                name="Quote form",
                category="SUBMIT_LEAD_FORM",
                primary=True,
                conversions=15,
            ),
            ConversionAction(
                id="72", name="Calls from ads", category="PHONE_CALL_LEAD", primary=True
            ),
        ],
        business_profile=BusinessProfile(
            location="locations/1",
            title=SHOP_NAME,
            website=f"{SITE}/",
            phone="(555) 555-0142",
            period=lagged,
            previous=lagged_previous,
            current_actions={
                "CALL_CLICKS": 34,
                "WEBSITE_CLICKS": 61,
                "BUSINESS_DIRECTION_REQUESTS": 48,
            },
            previous_actions={
                "CALL_CLICKS": 29,
                "WEBSITE_CLICKS": 66,
                "BUSINESS_DIRECTION_REQUESTS": 41,
            },
            searches_month=last_month.strftime("%Y-%m"),
            searches=[
                ProfileSearch(keyword="car wrap near me", value=310),
                ProfileSearch(keyword="ppf installer", value=74),
            ],
        ),
        search_console_period=lagged,
        search_queries=[
            SearchQuery(query="car wrap near me", clicks=21, impressions=640, position=6.2),
            SearchQuery(query="paint protection film", clicks=3, impressions=210, position=11.4),
            SearchQuery(query="ceramic coating cost", clicks=2, impressions=165, position=13.8),
        ],
    )


def page_checks(snap: Snapshot) -> list[PageCheck]:
    now = dt.datetime.now(dt.UTC)
    broken = f"{SITE}/free-quote/"
    urls = [*snap.checked_urls(), f"{SITE}/quote/"]
    return [
        PageCheck(
            id=f"pc-example-{n}",
            url=url,
            ok=url != broken,
            status=404 if url == broken else 200,
            problems=["returned 404"] if url == broken else [],
            checked_at=now,
        )
        for n, url in enumerate(urls)
    ]


def _changes(today: dt.date) -> list[ChangeEvent]:
    """Four changes of the last weeks, newest first, the way Google tells them."""

    def change(days_ago: int, time: str, kind: str, name: str, by: str, **more: Any) -> ChangeEvent:
        return ChangeEvent(
            id=f"example-{days_ago}-{name}",
            changed_at=f"{today - dt.timedelta(days=days_ago)} {time}",
            resource_type=kind,
            resource_name=f"customers/0000000000/{name}",
            client_type=by,
            **{"operation": "UPDATE", **more},
        )

    limit = "targetSpend.cpcBidCeilingMicros"
    return [
        change(3, "10:30:00", "AD", "ads/602", BY_HAND, fields=["responsiveSearchAd.headlines"]),
        *(
            change(
                9,
                "03:12:44",
                "AD_GROUP_CRITERION",
                f"adGroupCriteria/11~{criterion}",
                "GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION",
                operation="CREATE",
                campaign_id=WRAPS,
                ad_group_id="11",
                new={"criterionId": criterion, "keyword": {"text": text}},
            )
            for criterion, text in (("103", "vinyl wrap"), ("104", "truck wraps"))
        ),
        change(
            16,
            "15:05:00",
            "CAMPAIGN_CRITERION",
            f"campaignCriteria/{WRAPS}~901",
            OURS,
            operation="CREATE",
            campaign_id=WRAPS,
            new={"negative": True, "keyword": {"text": "wrapping paper"}},
        ),
        change(
            23,
            "19:20:00",
            "CAMPAIGN",
            f"campaigns/{WRAPS}",
            BY_HAND,
            campaign_id=WRAPS,
            fields=[limit],
            old={"targetSpend": {"cpcBidCeilingMicros": "8000000"}},
            new={"targetSpend": {"cpcBidCeilingMicros": "6000000"}},
        ),
    ]


def _days(start: dt.date) -> list[Day]:
    """Eight weeks in stretches that add up to the totals above."""
    wraps = [
        (11, _m(1690, 81, 368.50, 4)),
        (17, _m(3070, 147, 665.60, 5)),
        (6, _m(880, 42, 236.00, 2)),
        (13, _m(1980, 100, 311.00, 7)),  # after the lower click price limit
        (9, _m(2260, 101, 534.35, 2)),  # after Google added two broad keywords
    ]
    tint = [(28, _m(1810, 81, 296.75, 4)), (28, _m(1930, 88, 312.40, 4))]
    found = []
    for campaign, stretches in ((WRAPS, wraps), (TINT, tint)):
        date = start
        for length, total in stretches:
            for numbers in _spread(total, length):
                found.append(Day(date=date, campaign_id=campaign, numbers=numbers))
                date += dt.timedelta(days=1)
    return found


def _spread(total: Metrics, days: int) -> list[Metrics]:
    """The total over the days, as evenly as whole clicks and leads allow."""

    def part(amount: float, day: int) -> int:
        return round(amount * (day + 1) / days) - round(amount * day / days)

    return [
        _m(
            part(total.impressions, day),
            part(total.clicks, day),
            part(total.cost * 100, day) / 100,
            part(total.conversions, day),
        )
        for day in range(days)
    ]


def history(snap: Snapshot) -> History:
    """Ads Agent has looked after this shop for eight weeks, longer than Google remembers."""
    budget = Edit(
        id="example-45",
        at=dt.datetime.combine(snap.previous.start + dt.timedelta(days=11), dt.time(10)),
        by=BY_HAND,
        kind="budget",
        op="changed",
        campaign_id=WRAPS,
        old=35,
        new=40,
    )
    found = look_back(snap, [budget, *read_edits(snap)], since=snap.previous.start)
    for record in found.records:
        if any(edit.by == OURS for edit in record.edits):
            record.reasons = ["It sounds like a wrap, but these people want gift paper."]
    found.endings = [
        Ending(ad_id=ad_id, line=line, after=after, last_day=found.today + dt.timedelta(days=days))
        for ad_id, line, after, days in (
            ("601", OLD_OFFER, "See Colors On Your Own Car", -4),
            ("602", OFFER, "Free Quote In A Day", 10),
        )
    ]
    return found


def report(today: dt.date | None = None) -> tuple[Snapshot, Findings, Plan, History]:
    snap, rules = snapshot(today), settings().rules
    past = history(snap)
    checks = page_checks(snap)
    findings = Findings(run_id=RUN_ID, items=run_all(CheckInputs(snap, rules, checks)))
    ctx = PolicyContext(snap, rules, findings, {c.url: c for c in checks}, past)
    proposals = [*put_back(snap, past, []), *_proposals(findings)]
    plan = Plan(
        run_id=RUN_ID,
        created_at=snap.created_at,
        customer_id=snap.account.customer_id,
        summary="",
        changes=review_all(proposals, ctx, snap.account.customer_id),
    )
    return snap, findings, plan, past


def _proposals(findings: Findings) -> list[Change]:
    def answering(check: str, text: str) -> str:
        return next(f.id for f in findings.items if f.check == check and text in f.title)

    return [
        Change(
            id="chg-001",
            action="update_sitelink_url",
            finding_id=answering("final_urls", "Free Quote"),
            reason="People who press 'Free Quote' see an error page. The quote page works.",
            asset_id="501",
            url=f"{SITE}/quote/",
        ),
        Change(
            id="chg-002",
            action="add_negative_keyword",
            finding_id=answering("search_terms", "diy vinyl wrap kit"),
            reason="People who want to do it themselves buy a kit, not a wrap from a shop.",
            campaign_id=WRAPS,
            keyword_text="diy",
            match_type="PHRASE",
        ),
        Change(
            id="chg-003",
            action="set_search_partners",
            finding_id=answering("search_partners", "Car wraps"),
            reason="These websites cost money for four weeks and brought no lead.",
            campaign_id=WRAPS,
            enabled=False,
        ),
        Change(
            id="chg-004",
            action="add_negative_keyword",
            finding_id=answering("search_terms", "car wrap jobs"),
            reason="People who search for jobs don't need a wrap.",
            campaign_id=WRAPS,
            keyword_text="car wrap",
            match_type="PHRASE",
        ),
    ]


def _m(impressions: int, clicks: int, cost: float, conversions: float) -> Metrics:
    return Metrics(impressions=impressions, clicks=clicks, cost=cost, conversions=conversions)


def _ad(ad_id: str, campaign: str, url: str, first: str, offer: str) -> AdUrl:
    return AdUrl(
        ad_id=ad_id,
        ad_group_id=f"{campaign}1",
        ad_group="Car wraps" if campaign == WRAPS else "Window tint",
        campaign_id=campaign,
        final_urls=[url],
        headlines=[AdLine(text=text) for text in (first, "Fitted By Our Own Team", offer)],
        descriptions=[
            AdLine(text="Send us a photo of your car and get a price within a day."),
            AdLine(text="Look at the colors and films in our shop before you decide."),
        ],
    )


def _keyword(
    campaign: str, criterion_id: str, text: str, match_type: str, current: Metrics, score: int
) -> Keyword:
    return Keyword(
        campaign_id=campaign,
        ad_group_id=f"{campaign}1",
        ad_group_name="Car wraps" if campaign == WRAPS else "Window tint",
        criterion_id=criterion_id,
        text=text,
        match_type=match_type,
        status="ENABLED",
        quality_score=score,
        current=current,
    )


def _term(text: str, current: Metrics) -> SearchTerm:
    return SearchTerm(
        term=text, status="NONE", campaign_id=WRAPS, ad_group_id="11", current=current
    )
