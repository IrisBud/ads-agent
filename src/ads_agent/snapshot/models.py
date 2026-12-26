"""The snapshot: every fact a run uses, in one JSON file. Money is in account currency."""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, Field

NO_NAME = "(no name)"
# Google bills at most this many times the daily budget in a calendar month.
DAYS_PER_MONTH = 30.4
BUDGET_TOLERANCE = 1.02  # $50 a day is $1,520 a month: all right for someone who said $1,500


class Period(BaseModel):
    start: dt.date
    end: dt.date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def label(self) -> str:
        return f"{self.start:%b %d}–{self.end:%b %d}"


class Metrics(BaseModel):
    impressions: int = 0
    clicks: int = 0
    cost: float = 0.0
    conversions: float = 0.0

    def __add__(self, other: Metrics) -> Metrics:
        return Metrics(
            impressions=self.impressions + other.impressions,
            clicks=self.clicks + other.clicks,
            cost=round(self.cost + other.cost, 2),
            conversions=round(self.conversions + other.conversions, 2),
        )

    @property
    def cost_per_conversion(self) -> float | None:
        return round(self.cost / self.conversions, 2) if self.conversions else None


class Account(BaseModel):
    customer_id: str
    name: str
    currency: str
    time_zone: str


class Campaign(BaseModel):
    id: str
    name: str
    status: str
    channel: str
    bidding_strategy: str
    shared_bidding: bool = Field(False, description="Bids together with other campaigns")
    click_limit: float | None = Field(None, description="The most one click may cost, if set")
    budget_id: str | None = None
    daily_budget: float | None = None
    search_partners: bool | None = Field(None, description="Shows ads on Google search partners")
    display_network: bool | None = Field(None, description="Shows ads on the Display Network")
    current: Metrics = Field(default_factory=Metrics)
    previous: Metrics = Field(default_factory=Metrics)
    by_network: dict[str, Metrics] = Field(
        default_factory=dict, description="This period by network: SEARCH, SEARCH_PARTNERS, ..."
    )

    @property
    def click_price(self) -> float | None:
        """What a click costs on average in this period."""
        return round(self.current.cost / self.current.clicks, 2) if self.current.clicks else None


class Keyword(BaseModel):
    campaign_id: str
    ad_group_id: str
    ad_group_name: str
    criterion_id: str
    text: str
    match_type: str
    status: str
    quality_score: int | None = None
    final_urls: list[str] = Field(default_factory=list, description="Keyword-level, if set")
    current: Metrics = Field(default_factory=Metrics)
    previous: Metrics | None = Field(None, description="None when it wasn't read")


class SearchTerm(BaseModel):
    term: str
    status: str
    campaign_id: str
    ad_group_id: str
    current: Metrics = Field(default_factory=Metrics)


class NegativeKeyword(BaseModel):
    campaign_id: str
    ad_group_id: str | None = Field(None, description="Set for an ad-group negative")
    text: str
    match_type: str


class Sitelink(BaseModel):
    asset_id: str
    link_text: str
    final_urls: list[str]
    campaign_id: str | None = Field(None, description="None means account-level")


class AdLine(BaseModel):
    text: str
    pin: str | None = Field(None, description="Its fixed place: HEADLINE_1 is always the first")


class AdUrl(BaseModel):
    """An ad: where it leads and, for a responsive search ad, what it says."""

    ad_id: str
    ad_group_id: str
    ad_group: str = ""
    campaign_id: str = ""
    final_urls: list[str]
    status: str = "ENABLED"
    group_status: str = "ENABLED"
    headlines: list[AdLine] = Field(default_factory=list)
    descriptions: list[AdLine] = Field(default_factory=list)

    @property
    def texts(self) -> list[str]:
        return [line.text for line in (*self.headlines, *self.descriptions)]


class ChangeEvent(BaseModel):
    """One change as Google's change history tells it. Google keeps 30 days of them."""

    id: str = ""
    changed_at: str = Field(description="In the account's own time zone")
    resource_type: str
    resource_name: str
    client_type: str
    operation: str
    campaign_id: str | None = None
    ad_group_id: str | None = None
    fields: list[str] = Field(default_factory=list, description="Which settings changed")
    old: dict[str, Any] = Field(default_factory=dict, description="The changed settings before")
    new: dict[str, Any] = Field(default_factory=dict, description="The changed settings after")


class CampaignRef(BaseModel):
    """Every campaign that ever ran, also removed ones, so an old change keeps its name."""

    id: str
    name: str
    base_id: str | None = Field(None, description="Set for a test: the campaign it is tested in")
    starts: str = ""
    ends: str = ""


class Day(BaseModel):
    """One day of a campaign or, when ``ad_group_id`` is set, of an ad group."""

    date: dt.date
    campaign_id: str
    ad_group_id: str | None = None
    numbers: Metrics


class ConversionAction(BaseModel):
    id: str
    name: str
    category: str = ""
    type: str = ""
    primary: bool
    conversions: float = Field(0, description="All conversions in this period")


class ProfileSearch(BaseModel):
    keyword: str
    value: int | None = Field(None, description="Exact monthly impressions, when Google gives it")
    under: int | None = Field(None, description="Upper bound when Google only says 'under N'")

    @property
    def impressions(self) -> int:
        """Exact count, or 0 when Google only says "under N"."""
        return self.value or 0


class BusinessProfile(BaseModel):
    """The Google Business Profile (Maps listing): its settings and what people did."""

    location: str
    title: str
    website: str | None = None
    phone: str | None = None
    period: Period
    previous: Period
    current_actions: dict[str, int] = Field(default_factory=dict)
    previous_actions: dict[str, int] = Field(default_factory=dict)
    searches_month: str | None = None
    searches: list[ProfileSearch] = Field(default_factory=list)


class SearchQuery(BaseModel):
    query: str
    clicks: int
    impressions: int
    position: float


class Searches(BaseModel):
    """What people searched, from every place that tells, and what the ads already cover."""

    period: Period
    currency: str = "USD"
    names: list[str] = Field(default_factory=list, description="What the shop is called")
    ads: list[SearchTerm] = Field(default_factory=list)
    website: list[SearchQuery] = Field(default_factory=list)
    maps: list[ProfileSearch] = Field(default_factory=list)
    keywords: list[Keyword] = Field(default_factory=list)
    negatives: list[NegativeKeyword] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Snapshot(BaseModel):
    run_id: str
    created_at: dt.datetime
    account: Account
    current: Period
    previous: Period
    campaigns: list[Campaign] = Field(default_factory=list)
    keywords: list[Keyword] = Field(default_factory=list)
    search_terms: list[SearchTerm] = Field(default_factory=list)
    negatives: list[NegativeKeyword] = Field(default_factory=list)
    sitelinks: list[Sitelink] = Field(default_factory=list)
    ad_urls: list[AdUrl] = Field(default_factory=list)
    changes: list[ChangeEvent] = Field(default_factory=list)
    changes_since: dt.date | None = Field(None, description="First day the changes cover")
    every_campaign: list[CampaignRef] = Field(default_factory=list)
    days: list[Day] = Field(default_factory=list, description="To compare before and after")
    conversion_actions: list[ConversionAction] | None = None
    business_profile: BusinessProfile | None = None
    search_console_period: Period | None = None
    search_queries: list[SearchQuery] | None = None
    repo: str | None = None
    repo_files: list[str] | None = None
    warnings: list[str] = Field(default_factory=list)

    @property
    def shop_name(self) -> str:
        """Many small shops never gave their Google Ads account a name."""
        if self.account.name != NO_NAME:
            return self.account.name
        return self.business_profile.title if self.business_profile else "Your shop"

    # Lookups used by checks and the policy -------------------------------

    def campaign(self, campaign_id: str | None) -> Campaign | None:
        return next((c for c in self.campaigns if c.id == campaign_id), None)

    def keyword(self, ad_group_id: str | None, criterion_id: str | None) -> Keyword | None:
        return next(
            (
                k
                for k in self.keywords
                if k.ad_group_id == ad_group_id and k.criterion_id == criterion_id
            ),
            None,
        )

    def sitelink(self, asset_id: str | None) -> Sitelink | None:
        return next((s for s in self.sitelinks if s.asset_id == asset_id), None)

    def ads(self) -> list[AdUrl]:
        """Every ad once. Google lists an ad in both halves of a test; the original counts."""
        trials = {c.id for c in self.every_campaign if c.base_id}
        found: dict[str, AdUrl] = {}
        for ad in sorted(self.ad_urls, key=lambda ad: ad.campaign_id in trials):
            found.setdefault(ad.ad_id, ad)
        return list(found.values())

    def ad(self, ad_id: str | None) -> AdUrl | None:
        return next((ad for ad in self.ads() if ad.ad_id == ad_id), None)

    def is_on(self, ad: AdUrl) -> bool:
        """Can people see it? The ad, its ad group and its campaign all have a switch."""
        campaign = self.campaign(ad.campaign_id)
        switches = (campaign.status if campaign else "", ad.group_status, ad.status)
        return all(switch == "ENABLED" for switch in switches)

    def campaign_of(self, ad_group_id: str | None) -> str | None:
        known = {a.ad_group_id: a.campaign_id for a in self.ad_urls if a.campaign_id}
        known |= {k.ad_group_id: k.campaign_id for k in self.keywords}
        return known.get(ad_group_id or "")

    def final_urls(self) -> list[str]:
        """Every URL an enabled ad or sitelink sends people to."""
        urls = {u for s in self.sitelinks for u in s.final_urls}
        urls |= {u for a in self.ad_urls if a.status == "ENABLED" for u in a.final_urls}
        urls |= {u for k in self.keywords if k.status == "ENABLED" for u in k.final_urls}
        return sorted(urls)

    def checked_urls(self) -> list[str]:
        """Final URLs plus the Business Profile's website link: every URL worth a live check."""
        urls = set(self.final_urls())
        if self.business_profile and self.business_profile.website:
            urls.add(self.business_profile.website)
        return sorted(urls)

    def most_per_month(self, changed: dict[str, float] | None = None) -> float:
        """The most Google can bill in a month; ``changed`` holds new daily budgets by id."""
        budgets = {
            c.budget_id or c.id: c.daily_budget or 0  # campaigns can share one budget
            for c in self.campaigns
            if c.status == "ENABLED"
        }
        budgets |= {key: new for key, new in (changed or {}).items() if key in budgets}
        return sum(budgets.values()) * DAYS_PER_MONTH

    def totals(self, which: str) -> Metrics:
        total = Metrics()
        for campaign in self.campaigns:
            total = total + getattr(campaign, which)
        return total
