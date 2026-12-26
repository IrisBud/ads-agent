"""Start and end dates for assets that run for a while (promotions, holiday callouts)."""

from __future__ import annotations

import datetime as dt

from ads_agent.changes.models import Change


def dates_problem(change: Change, today: dt.date, *, need_end: bool) -> str | None:
    try:
        start = dt.date.fromisoformat(change.start_date) if change.start_date else None
        end = dt.date.fromisoformat(change.end_date) if change.end_date else None
    except ValueError:
        return "dates must be YYYY-MM-DD"
    if need_end and end is None:
        return "an end date is required"
    if start and start < today:
        return "the start date is in the past; leave it out to start now"
    if end and end < today:
        return "the end date is in the past"
    if start and end and end < start:
        return "the end date is before the start date"
    return None


def date_fields(change: Change) -> dict[str, str]:
    fields = {}
    if change.start_date:
        fields["startDate"] = change.start_date
    if change.end_date:
        fields["endDate"] = change.end_date
    return fields
