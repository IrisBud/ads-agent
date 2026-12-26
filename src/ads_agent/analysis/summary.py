"""This period vs the one before, computed exactly, with the minimum-data rules applied.

Small accounts get few conversions, and a model will read a trend into noise. When
there isn't enough data, the summary says so instead of reporting a change.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ads_agent.snapshot.models import Metrics, Snapshot

MIN_CLICKS_FOR_RATES = 30
MIN_CONVERSIONS_FOR_CPA = 5


class Comparison(BaseModel):
    current: Metrics
    previous: Metrics
    change_pct: dict[str, float | None]
    notes: list[str] = Field(default_factory=list)


class CampaignLine(BaseModel):
    id: str
    name: str
    status: str
    daily_budget: float | None
    click_limit: float | None = Field(None, description="The most one click may cost, if set")
    comparison: Comparison


class ProfileSummary(BaseModel):
    """Business Profile actions, this period vs the one before (both shifted for lag)."""

    current_label: str
    previous_label: str
    actions: dict[str, tuple[int, int, float | None]] = Field(
        description="label -> (this period, previous period, change %)"
    )


class PeriodSummary(BaseModel):
    current_label: str
    previous_label: str
    account: Comparison
    campaigns: list[CampaignLine]
    business_profile: ProfileSummary | None = None


PROFILE_LABELS = {
    "CALL_CLICKS": "Calls",
    "WEBSITE_CLICKS": "Website clicks",
    "BUSINESS_DIRECTION_REQUESTS": "Direction requests",
    "BUSINESS_IMPRESSIONS_MOBILE_SEARCH": "Views: Search, phone",
    "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH": "Views: Search, computer",
    "BUSINESS_IMPRESSIONS_MOBILE_MAPS": "Views: Maps, phone",
    "BUSINESS_IMPRESSIONS_DESKTOP_MAPS": "Views: Maps, computer",
}


def pct_change(current: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return round((current - previous) / previous * 100, 1)


def compare(current: Metrics, previous: Metrics) -> Comparison:
    notes = []
    if current.clicks < MIN_CLICKS_FOR_RATES:
        notes.append(f"under {MIN_CLICKS_FOR_RATES} clicks: rates are not reliable yet")
    if current.conversions < MIN_CONVERSIONS_FOR_CPA:
        notes.append(f"under {MIN_CONVERSIONS_FOR_CPA} conversions: cost per lead is not a trend")
    return Comparison(
        current=current,
        previous=previous,
        change_pct={
            field: pct_change(getattr(current, field), getattr(previous, field))
            for field in ("impressions", "clicks", "cost", "conversions")
        },
        notes=notes,
    )


def summarize(snapshot: Snapshot) -> PeriodSummary:
    return PeriodSummary(
        current_label=snapshot.current.label(),
        previous_label=snapshot.previous.label(),
        account=compare(snapshot.totals("current"), snapshot.totals("previous")),
        campaigns=[
            CampaignLine(
                id=c.id,
                name=c.name,
                status=c.status,
                daily_budget=c.daily_budget,
                click_limit=c.click_limit,
                comparison=compare(c.current, c.previous),
            )
            for c in snapshot.campaigns
        ],
        business_profile=_profile_summary(snapshot),
    )


def _profile_summary(snapshot: Snapshot) -> ProfileSummary | None:
    profile = snapshot.business_profile
    if profile is None:
        return None
    actions = {}
    for metric, label in PROFILE_LABELS.items():
        cur = profile.current_actions.get(metric, 0)
        prev = profile.previous_actions.get(metric, 0)
        actions[label] = (cur, prev, pct_change(cur, prev))
    return ProfileSummary(
        current_label=profile.period.label(),
        previous_label=profile.previous.label(),
        actions=actions,
    )
