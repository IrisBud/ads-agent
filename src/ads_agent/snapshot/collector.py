"""Read Google Ads, Search Console, Business Profile and the website code in parallel.

Google Ads is required. Everything else is optional: if a source fails, the snapshot
keeps a warning and the run goes on without it. A few Google Ads queries are optional
too (network split, conversion actions): they add detail, and a run shouldn't stop
because one of them is refused.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

import httpx

from ads_agent.connectors.business_profile import BusinessProfileClient
from ads_agent.connectors.github import GitHubClient
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.connectors.search_console import SearchConsoleClient
from ads_agent.connectors.website_folder import WebsiteFolder
from ads_agent.errors import AdsAgentError
from ads_agent.snapshot import gaql
from ads_agent.snapshot.models import (
    BusinessProfile,
    Campaign,
    Period,
    ProfileSearch,
    Searches,
    SearchQuery,
    Snapshot,
)

REPORTING_LAG_DAYS = 3  # Search Console and Business Profile numbers arrive ~2-3 days late
CHANGE_HISTORY_DAYS = 29  # Google keeps changes for 30 days
COMPARED_DAYS = 90  # long enough for four weeks before and after a change
MAX_WORKERS = 8


def periods(days: int, today: dt.date) -> tuple[Period, Period]:
    """The last ``days`` full days (ending yesterday) and the same length before them."""
    end = today - dt.timedelta(days=1)
    return _pair(end, days)


def _pair(end: dt.date, days: int) -> tuple[Period, Period]:
    current = Period(start=end - dt.timedelta(days=days - 1), end=end)
    prev_end = current.start - dt.timedelta(days=1)
    previous = Period(start=prev_end - dt.timedelta(days=days - 1), end=prev_end)
    return current, previous


def changes_since(today: dt.date) -> dt.date:
    """The first day whose changes Google still remembers completely."""
    return today - dt.timedelta(days=CHANGE_HISTORY_DAYS)


def collect(
    run_id: str,
    ads: GoogleAdsClient,
    *,
    days: int = 28,
    search_console: SearchConsoleClient | None = None,
    site_url: str | None = None,
    business_profile: BusinessProfileClient | None = None,
    location: str | None = None,
    github: GitHubClient | None = None,
    repo: str | None = None,
    branch: str | None = None,
    website_folder: WebsiteFolder | None = None,
    today: dt.date | None = None,
    without: Iterable[str] = (),
) -> Snapshot:
    """Read everything that is connected. Only Google Ads has to answer; ``without`` says which
    connections couldn't even be opened, and why."""
    today = today or dt.date.today()
    current, previous = periods(days, today)
    required: dict[str, str] = {
        "account": gaql.ACCOUNT,
        "campaigns": gaql.CAMPAIGNS,
        "campaigns_current": gaql.campaign_metrics(current),
        "campaigns_previous": gaql.campaign_metrics(previous),
        "keywords": gaql.keywords(current),
        "search_terms": gaql.search_terms(current),
        "negatives": gaql.NEGATIVES,
        "campaign_sitelinks": gaql.CAMPAIGN_SITELINKS,
        "account_sitelinks": gaql.ACCOUNT_SITELINKS,
        "ad_urls": gaql.AD_URLS,
        "changes": gaql.change_events(changes_since(today), today + dt.timedelta(days=1)),
        "every_campaign": gaql.EVERY_CAMPAIGN,  # names the running tests, which must be left alone
    }
    compared = Period(start=today - dt.timedelta(days=COMPARED_DAYS), end=current.end)
    optional: dict[str, str] = {
        "networks": gaql.campaign_networks(current),
        "keywords_before": gaql.keyword_metrics(previous),
        "conversion_actions": gaql.CONVERSION_ACTIONS,
        "conversion_counts": gaql.conversion_counts(current),
        "ad_group_negatives": gaql.AD_GROUP_NEGATIVES,
        "campaign_days": gaql.campaign_days(compared),
        "ad_group_days": gaql.ad_group_days(compared),
    }
    lagged_end = current.end - dt.timedelta(days=REPORTING_LAG_DAYS)
    lagged, lagged_previous = _pair(lagged_end, days)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        ads_jobs = {name: pool.submit(ads.search, q) for name, q in required.items()}
        extra_jobs = {name: pool.submit(ads.search, q) for name, q in optional.items()}
        gsc_job = (
            pool.submit(search_console.top_queries, site_url, lagged.start, lagged.end)
            if search_console and site_url
            else None
        )
        profile_job = (
            pool.submit(_profile, business_profile, location, lagged, lagged_previous, today)
            if business_profile and location
            else None
        )
        if website_folder:
            repo_job: Future[list[str]] | None = pool.submit(website_folder.list_files)
            repo_name: str | None = website_folder.name
        elif github and repo:
            repo_job, repo_name = pool.submit(_repo_files, github, repo, branch), repo
        else:
            repo_job, repo_name = None, None

        rows = {name: job.result() for name, job in ads_jobs.items()}  # Ads errors are fatal
        warnings = [*without]
        extra = {
            name: _optional(job, f"Google Ads ({name})", warnings)
            for name, job in extra_jobs.items()
        }
        gsc_rows = _optional(gsc_job, "Search Console", warnings)
        profile = _optional(profile_job, "Business Profile", warnings)
        repo_files = _optional(repo_job, "Website code", warnings)

    ways, counted = extra["conversion_actions"], extra["conversion_counts"]
    conversion_actions = (
        gaql.parse_conversion_actions(ways, counted)
        if ways is not None and counted is not None  # without the counts, all would look silent
        else None
    )
    return Snapshot(
        run_id=run_id,
        created_at=dt.datetime.now(dt.UTC),
        account=gaql.parse_account(rows["account"]),
        current=current,
        previous=previous,
        campaigns=gaql.parse_campaigns(
            rows["campaigns"],
            rows["campaigns_current"],
            rows["campaigns_previous"],
            extra["networks"],
        ),
        keywords=gaql.parse_keywords(rows["keywords"], extra["keywords_before"]),
        search_terms=gaql.parse_search_terms(rows["search_terms"]),
        negatives=gaql.parse_negatives(rows["negatives"], extra["ad_group_negatives"]),
        sitelinks=gaql.parse_sitelinks(rows["campaign_sitelinks"], rows["account_sitelinks"]),
        ad_urls=gaql.parse_ad_urls(rows["ad_urls"]),
        changes=gaql.parse_change_events(rows["changes"]),
        changes_since=changes_since(today),
        every_campaign=gaql.parse_every_campaign(rows["every_campaign"]),
        days=gaql.parse_days([*(extra["campaign_days"] or []), *(extra["ad_group_days"] or [])]),
        conversion_actions=conversion_actions,
        business_profile=profile,
        search_console_period=lagged if gsc_job else None,
        search_queries=_parse_queries(gsc_rows) if gsc_rows is not None else None,
        repo=repo_name if repo_job else None,
        repo_files=repo_files,
        warnings=warnings,
    )


def read_again(snapshot: Snapshot, ads: GoogleAdsClient, today: dt.date) -> None:
    """Right before a change: the settings, the ads' lines and the changes as they are now.

    The numbers of the report stay. A budget changed by hand since then would otherwise be
    shown, and judged, with its old amount.
    """
    snapshot.changes_since = changes_since(today)
    queries = (
        gaql.CAMPAIGNS,
        gaql.AD_URLS,
        gaql.change_events(snapshot.changes_since, today + dt.timedelta(days=1)),
    )
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        campaigns, ad_urls, changes = pool.map(ads.search, queries)
    report = {"current", "previous", "by_network"}
    numbers = {c.id: c.model_dump(include=report) for c in snapshot.campaigns}
    snapshot.campaigns = [
        Campaign(**{**c.model_dump(), **numbers.get(c.id, {})})
        for c in gaql.parse_campaigns(campaigns, [], [])
    ]
    snapshot.ad_urls = gaql.parse_ad_urls(ad_urls)
    snapshot.changes = gaql.parse_change_events(changes)


def collect_searches(
    ads: GoogleAdsClient | None,
    search_console: SearchConsoleClient | None,
    site_url: str | None,
    business_profile: BusinessProfileClient | None,
    location: str | None,
    *,
    title: str = "",
    today: dt.date | None = None,
    without: Iterable[str] = (),
) -> Searches:
    """What people searched in the last three months. Every source is optional: a shop that
    hasn't advertised yet has only the last two."""
    today = today or dt.date.today()
    period, _ = periods(COMPARED_DAYS, today)
    lagged, _ = _pair(period.end - dt.timedelta(days=REPORTING_LAG_DAYS), COMPARED_DAYS)
    queries = {
        "account": gaql.ACCOUNT,
        "searches": gaql.search_terms(period),
        "keywords": gaql.keywords(period),
        "negatives": gaql.NEGATIVES,
        "ad_group_negatives": gaql.AD_GROUP_NEGATIVES,
    }
    warnings = [*without]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        jobs = {name: pool.submit(ads.search, q) for name, q in queries.items()} if ads else {}
        gsc_job = (
            pool.submit(search_console.top_queries, site_url, lagged.start, lagged.end)
            if search_console and site_url
            else None
        )
        maps_job = (
            pool.submit(_maps_searches, business_profile, location, today)
            if business_profile and location
            else None
        )
        rows = {n: _optional(job, f"Google Ads ({n})", warnings) or [] for n, job in jobs.items()}
        website = _optional(gsc_job, "Search Console", warnings) or []
        maps = _optional(maps_job, "Business Profile", warnings) or []
    account = gaql.parse_account(rows.get("account", []))
    # "Example Wraps | Car Wraps & Tint" and "Example Wraps - Denver" are called Example Wraps
    names = [re.split(r"\s[|–-]\s|,", name)[0] for name in (title, account.name) if name]
    return Searches(
        period=period,
        currency=account.currency,
        names=[name for name in names if name != gaql.NO_NAME],
        ads=gaql.parse_search_terms(rows.get("searches", [])),
        website=_parse_queries(website),
        maps=maps,
        keywords=gaql.parse_keywords(rows.get("keywords", [])),
        negatives=gaql.parse_negatives(
            rows.get("negatives", []), rows.get("ad_group_negatives", [])
        ),
        warnings=warnings,
    )


def _maps_searches(
    client: BusinessProfileClient, location: str, today: dt.date
) -> list[ProfileSearch]:
    """The last three full months together. Google only says "under 15" for most searches; those
    count as zero."""
    total: dict[str, int] = {}
    month = today.replace(day=1)
    for _ in range(3):
        month = (month - dt.timedelta(days=1)).replace(day=1)
        for found in client.search_keywords(location, month):
            total[found["keyword"]] = total.get(found["keyword"], 0) + (found["value"] or 0)
    return [ProfileSearch(keyword=k, value=v) for k, v in total.items()]


def _profile(
    client: BusinessProfileClient,
    location: str,
    current: Period,
    previous: Period,
    today: dt.date,
) -> BusinessProfile:
    info = client.get_location(location)
    daily = client.daily_metrics(location, previous.start, current.end)
    last_month = today.replace(day=1) - dt.timedelta(days=1)
    searches = client.search_keywords(location, last_month)

    def total(metric: str, period: Period) -> int:
        start, end = period.start.isoformat(), period.end.isoformat()
        return sum(v for day, v in daily.get(metric, {}).items() if start <= day <= end)

    phones = info.get("phoneNumbers") or {}
    return BusinessProfile(
        location=location,
        title=info.get("title", ""),
        website=info.get("websiteUri"),
        phone=phones.get("primaryPhone"),
        period=current,
        previous=previous,
        current_actions={m: total(m, current) for m in daily},
        previous_actions={m: total(m, previous) for m in daily},
        searches_month=last_month.strftime("%Y-%m"),
        searches=[ProfileSearch(**s) for s in searches],
    )


def _repo_files(github: GitHubClient, repo: str, branch: str | None) -> list[str]:
    ref = branch or github.get_repo(repo).get("default_branch", "main")
    return github.list_files(repo, ref)


def _optional(job: Future[Any] | None, source: str, warnings: list[str]) -> Any:
    if job is None:
        return None
    try:
        return job.result()
    except AdsAgentError as exc:
        warnings.append(f"{source} skipped: {exc}")
    except httpx.TransportError:  # no answer: a slow or missing connection
        warnings.append(f"{source} skipped: no answer. Run it again in a minute.")
    return None


def _parse_queries(rows: list[dict[str, Any]]) -> list[SearchQuery]:
    return [
        SearchQuery(
            query=r["keys"][0],
            clicks=int(r.get("clicks", 0)),
            impressions=int(r.get("impressions", 0)),
            position=round(float(r.get("position", 0)), 1),
        )
        for r in rows
        if r.get("keys")
    ]
