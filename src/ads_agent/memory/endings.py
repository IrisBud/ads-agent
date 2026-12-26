"""Lines in ads that show until a day.

Google has an end date for offers and callouts, but not for a line in an ad. So Ads Agent
remembers the last day and the line that comes back, and asks for it once the day is over
(``changes/put_back.py``). Nothing in the ads changes by itself.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from pydantic import BaseModel, Field

from ads_agent.snapshot.models import Snapshot


class Ending(BaseModel):
    ad_id: str
    line: str = Field(description="What the ad says until the last day")
    after: str = Field(description="What it says again from the day after")
    last_day: dt.date


def find(endings: Iterable[Ending], ad_id: str | None, line: str) -> Ending | None:
    return next((e for e in endings if e.ad_id == ad_id and e.line == line), None)


def with_new(known: list[Ending], new: list[Ending]) -> list[Ending]:
    """A line has one last day: a newer one replaces it."""
    return [e for e in known if not find(new, e.ad_id, e.line)] + new


def still_there(endings: list[Ending], snapshot: Snapshot) -> list[Ending]:
    """Without lines that were changed since, here or by hand, and ads that are gone."""
    lines = {ad.ad_id: ad.texts for ad in snapshot.ad_urls}
    if not any(lines.values()):  # a report from before the lines were read
        return endings
    return [e for e in endings if e.line in lines.get(e.ad_id, [])]
