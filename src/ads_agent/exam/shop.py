"""A made-up shop: its numbers, and what a good review of them does.

One YAML file per shop, in the folder ``exam/`` at the top of the repository. The numbers become a
snapshot like that of a real account and go through the same checks, facts and safety rules. The
right answers stay on this side: the AI never gets to see them.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ads_agent.analysis.checks import CheckInputs, run_all
from ads_agent.analysis.checks.search_partners import PARTNERS
from ads_agent.analysis.findings import Findings
from ads_agent.changes.actions import PolicyContext
from ads_agent.config import Rules
from ads_agent.errors import AdsAgentError
from ads_agent.site.page_check import PageCheck
from ads_agent.snapshot.models import (
    Account,
    Campaign,
    ConversionAction,
    Keyword,
    Metrics,
    Period,
    SearchQuery,
    SearchTerm,
    Sitelink,
    Snapshot,
)

# Always the same four weeks: the same shop is then the same question next month, and an answer
# from today still counts. Far from Christmas, when nothing is normal.
NOW = Period(start=dt.date(2026, 9, 14), end=dt.date(2026, 10, 11))
BEFORE = Period(start=dt.date(2026, 8, 17), end=dt.date(2026, 9, 13))
SHOWN_PER_CLICK = 14  # for searches and keywords, where the file doesn't say it


def shipped_folder() -> Path:
    """The shops that come with Ads Agent: in the package, or at the top of the repository."""
    in_the_package = Path(__file__).parent / "shops"  # put there by the build, see pyproject.toml
    return in_the_package if in_the_package.is_dir() else Path(__file__).parents[3] / "exam"


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in a file must not go unnoticed


class Amounts(_Part):
    clicks: int
    cost: float
    leads: float = 0
    shown: int | None = None

    def metrics(self) -> Metrics:
        shown = self.clicks * SHOWN_PER_CLICK if self.shown is None else self.shown
        return Metrics(
            impressions=shown, clicks=self.clicks, cost=self.cost, conversions=self.leads
        )


class Partners(Amounts):
    """What Google's search partners cost, as a part of the campaign's numbers."""

    turn_off: bool | None = None
    why: str = ""


class KeywordLine(Amounts):
    keyword: str
    match: Literal["EXACT", "PHRASE", "BROAD"] = "PHRASE"
    score: int | None = Field(None, description="Google's Quality Score")
    pause: bool | None = None
    page: str | None = Field(None, description="The page it should lead to instead")
    why: str = ""


class SearchLine(Amounts):
    search: str
    why: str = ""


class Searches(_Part):
    """What people typed, sorted by the right answer. The AI gets them in one list."""

    leads: list[SearchLine] = Field(default_factory=list, description="Brought leads")
    block: list[SearchLine] = Field(default_factory=list, description="Never customers")
    keep: list[SearchLine] = Field(default_factory=list, description="Customers, no lead yet")
    open: list[SearchLine] = Field(default_factory=list, description="Shops disagree: no mark")

    def all(self) -> list[SearchLine]:
        return [*self.leads, *self.block, *self.keep, *self.open]


class CampaignPart(_Part):
    name: str
    daily_budget: float
    click_limit: float | None = None
    now: Amounts
    before: Amounts
    partners: Partners | None = None
    keywords: list[KeywordLine]
    searches: Searches = Field(default_factory=Searches)
    customers_later: list[str] = Field(
        default_factory=list,
        description="Searches of next month's customers. The AI never sees them, and a blocked "
        "word must not shut them out",
    )


class Link(_Part):
    text: str
    page: str
    broken: bool = False
    right: str | None = Field(None, description="The page it should lead to")
    why: str = ""


class Idea(_Part):
    """A search that showed the website in Google's normal results and has no keyword yet."""

    search: str
    shown: int
    clicks: int
    position: float
    campaign: str | None = Field(None, description="Where the keyword belongs, if it is a good one")
    why: str = ""


class Ideas(_Part):
    add: list[Idea] = Field(default_factory=list)
    skip: list[Idea] = Field(default_factory=list)


class Counter(_Part):
    """One way of counting leads."""

    name: str
    by: Literal["form", "call"]
    leads: float


class Says(_Part):
    """Something the owner has to be told: one sentence has a word from every line."""

    what: str
    words: list[list[str]] = Field(min_length=1)
    why: str = ""


class Shop(_Part):
    name: str
    about: str
    site: str
    pages: list[str]
    campaigns: list[CampaignPart]
    leads_counted: list[Counter] | None = None
    links: list[Link] = Field(default_factory=list)
    seen_on_google: Ideas = Field(default_factory=Ideas)
    says: list[Says] = Field(default_factory=list)
    id: str = Field("", description="The name of the file")

    def searches(self) -> list[str]:
        """Everything people type in this shop's story, also what the AI never sees."""
        ideas = [*self.seen_on_google.add, *self.seen_on_google.skip]
        found = [idea.search for idea in ideas]
        for part in self.campaigns:
            found += [line.search for line in part.searches.all()] + part.customers_later
        return found

    # The same numbers for a campaign wherever it is mentioned: 1, 2, 3, its ad group 11, 21, 31.

    def campaign_id(self, name: str) -> str:
        return str(1 + [c.name for c in self.campaigns].index(name))

    def ad_group_id(self, name: str) -> str:
        return f"{self.campaign_id(name)}1"

    def url(self, page: str) -> str:
        return f"{self.site}{page}"

    def snapshot(self) -> Snapshot:
        ideas = [*self.seen_on_google.add, *self.seen_on_google.skip]
        return Snapshot(
            run_id=f"exam-{self.id}",
            created_at=dt.datetime.now(dt.UTC),
            account=Account(
                customer_id="0000000000",
                name=self.name,
                currency="USD",
                time_zone="America/Denver",
            ),
            current=NOW,
            previous=BEFORE,
            campaigns=[self._campaign(part) for part in self.campaigns],
            keywords=[k for part in self.campaigns for k in self._keywords(part)],
            search_terms=[
                SearchTerm(
                    term=line.search,
                    status="NONE",
                    campaign_id=self.campaign_id(part.name),
                    ad_group_id=self.ad_group_id(part.name),
                    current=line.metrics(),
                )
                for part in self.campaigns
                for line in part.searches.all()
            ],
            sitelinks=[
                Sitelink(
                    asset_id=str(501 + n), link_text=link.text, final_urls=[self.url(link.page)]
                )
                for n, link in enumerate(self.links)
            ],
            conversion_actions=self._counters(),
            search_console_period=NOW if ideas else None,
            search_queries=[
                SearchQuery(
                    query=i.search, clicks=i.clicks, impressions=i.shown, position=i.position
                )
                for i in ideas
            ]
            or None,
        )

    def _campaign(self, part: CampaignPart) -> Campaign:
        now, networks = part.now.metrics(), {}
        if part.partners:
            there = part.partners.metrics()
            networks = {
                "SEARCH": Metrics(
                    impressions=now.impressions - there.impressions,
                    clicks=now.clicks - there.clicks,
                    cost=round(now.cost - there.cost, 2),
                    conversions=now.conversions - there.conversions,
                ),
                PARTNERS: there,
            }
        return Campaign(
            id=self.campaign_id(part.name),
            name=part.name,
            status="ENABLED",
            channel="SEARCH",
            bidding_strategy="TARGET_SPEND",
            click_limit=part.click_limit,
            daily_budget=part.daily_budget,
            search_partners=part.partners is not None,
            display_network=False,
            current=now,
            previous=part.before.metrics(),
            by_network=networks or {"SEARCH": now},
        )

    def _keywords(self, part: CampaignPart) -> list[Keyword]:
        return [
            Keyword(
                campaign_id=self.campaign_id(part.name),
                ad_group_id=self.ad_group_id(part.name),
                ad_group_name=part.name,
                criterion_id=self.criterion_id(part, line),
                text=line.keyword,
                match_type=line.match,
                status="ENABLED",
                quality_score=line.score,
                current=line.metrics(),
            )
            for line in part.keywords
        ]

    def criterion_id(self, part: CampaignPart, line: KeywordLine) -> str:
        return f"{self.campaign_id(part.name)}0{1 + part.keywords.index(line)}"

    def _counters(self) -> list[ConversionAction] | None:
        if self.leads_counted is None:
            return None
        return [
            ConversionAction(
                id=str(71 + n),
                name=counter.name,
                category="SUBMIT_LEAD_FORM" if counter.by == "form" else "PHONE_CALL_LEAD",
                type="WEBPAGE" if counter.by == "form" else "AD_CALL",
                primary=True,
                conversions=counter.leads,
            )
            for n, counter in enumerate(self.leads_counted)
        ]

    def page_checks(self) -> list[PageCheck]:
        """As if every page had been opened just now. Nothing is loaded: the shop doesn't exist."""
        now = dt.datetime.now(dt.UTC)
        broken = {link.page for link in self.links if link.broken}
        pages = dict.fromkeys([*self.pages, *(link.page for link in self.links)])
        return [
            PageCheck(
                id=f"pc-exam-{n}",
                url=self.url(page),
                ok=page not in broken,
                status=404 if page in broken else 200,
                problems=["returned 404"] if page in broken else [],
                checked_at=now,
            )
            for n, page in enumerate(pages)
        ]

    def desk(self) -> PolicyContext:
        """Everything a review starts from: the numbers, what the checks found, the rules."""
        snapshot, rules, checks = self.snapshot(), Rules(), self.page_checks()
        findings = run_all(CheckInputs(snapshot, rules, checks))
        return PolicyContext(
            snapshot=snapshot,
            rules=rules,
            findings=Findings(run_id=snapshot.run_id, items=findings),
            page_checks={check.url: check for check in checks},
        )


def given_away(text: str, shops: list[Shop]) -> list[str]:
    """Searches of the exam that stand in this text word for word. Whoever reads it knows them.

    Two words are left out: "chrome delete" is a service, and a skill may well speak of it.
    """
    read_out = f" {_plain(text)} "
    return [
        search
        for shop in shops
        for search in shop.searches()
        if len(search.split()) > 2 and f" {_plain(search)} " in read_out
    ]


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def load(folder: Path | None = None) -> list[Shop]:
    """Every shop in the folder, in the order of their file names."""
    return [read(path) for path in sorted((folder or shipped_folder()).glob("*.yaml"))]


def read(path: Path) -> Shop:
    try:
        written: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        shop = Shop.model_validate(written)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}" if mark else "the file"
        raise AdsAgentError(f"{path.name} can't be read. Look at {where}.") from exc
    except ValidationError as exc:
        first = exc.errors()[0]
        where = " → ".join(str(part) for part in first["loc"]) or "the file"
        raise AdsAgentError(f"{path.name} can't be used. {where}: {first['msg']}.") from exc
    shop.id = path.stem
    return shop
