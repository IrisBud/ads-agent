"""Google Business Profile APIs, read-only: the profile, its daily actions, its searches.

The Business Profile APIs have no read-only scope (``business.manage`` is the only one),
so this module only ever sends GET requests. Access needs the owner's Cloud project to be
approved for the Business Profile APIs (free; 300 requests a minute once approved).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx

from ads_agent.connectors.google_ads import TokenSource
from ads_agent.connectors.http import raise_for_error

ACCOUNTS_API = "https://mybusinessaccountmanagement.googleapis.com/v1"
INFO_API = "https://mybusinessbusinessinformation.googleapis.com/v1"
PERF_API = "https://businessprofileperformance.googleapis.com/v1"
SERVICE = "Business Profile API"

DAILY_METRICS = (
    "CALL_CLICKS",
    "WEBSITE_CLICKS",
    "BUSINESS_DIRECTION_REQUESTS",
    "BUSINESS_IMPRESSIONS_MOBILE_SEARCH",
    "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH",
    "BUSINESS_IMPRESSIONS_MOBILE_MAPS",
    "BUSINESS_IMPRESSIONS_DESKTOP_MAPS",
)
LOCATION_FIELDS = "name,title,websiteUri,phoneNumbers,regularHours,categories"

Params = list[tuple[str, str | int | float | bool | None]]


def _date(prefix: str, day: dt.date) -> Params:
    return [
        (f"{prefix}.year", day.year),
        (f"{prefix}.month", day.month),
        (f"{prefix}.day", day.day),
    ]


class BusinessProfileClient:
    def __init__(self, tokens: TokenSource, http: httpx.Client) -> None:
        self._tokens = tokens
        self._http = http

    def list_locations(self) -> list[dict[str, Any]]:
        """Every location of every account this sign-in can manage."""
        accounts = self._get(f"{ACCOUNTS_API}/accounts").get("accounts", [])
        locations: list[dict[str, Any]] = []
        for account in accounts:
            page: str | None = None
            while True:
                params: Params = [("readMask", LOCATION_FIELDS), ("pageSize", 100)]
                if page:
                    params.append(("pageToken", page))
                data = self._get(f"{INFO_API}/{account['name']}/locations", params)
                locations += data.get("locations", [])
                page = data.get("nextPageToken")
                if not page:
                    break
        return locations

    def get_location(self, location: str) -> dict[str, Any]:
        return self._get(f"{INFO_API}/{location}", [("readMask", LOCATION_FIELDS)])

    def daily_metrics(
        self, location: str, start: dt.date, end: dt.date
    ) -> dict[str, dict[str, int]]:
        """{metric: {iso date: value}}. A day Google leaves out counts as 0."""
        params: Params = [("dailyMetrics", m) for m in DAILY_METRICS]
        params += _date("dailyRange.startDate", start) + _date("dailyRange.endDate", end)
        data = self._get(f"{PERF_API}/{location}:fetchMultiDailyMetricsTimeSeries", params)
        result: dict[str, dict[str, int]] = {}
        for block in data.get("multiDailyMetricTimeSeries", []):
            for series in block.get("dailyMetricTimeSeries", []):
                values = result.setdefault(series["dailyMetric"], {})
                for point in series.get("timeSeries", {}).get("datedValues", []):
                    d = point["date"]
                    day = dt.date(d["year"], d["month"], d["day"]).isoformat()
                    values[day] = int(point.get("value", 0))
        return result

    def search_keywords(self, location: str, month: dt.date) -> list[dict[str, Any]]:
        """Searches that showed the profile in one month: exact counts, or 'under N'."""
        params: Params = [
            ("monthlyRange.startMonth.year", month.year),
            ("monthlyRange.startMonth.month", month.month),
            ("monthlyRange.endMonth.year", month.year),
            ("monthlyRange.endMonth.month", month.month),
            ("pageSize", 100),
        ]
        data = self._get(f"{PERF_API}/{location}/searchkeywords/impressions/monthly", params)
        keywords = []
        for item in data.get("searchKeywordsCounts", []):
            value = item.get("insightsValue", {})
            keywords.append(
                {
                    "keyword": item["searchKeyword"],
                    "value": int(value["value"]) if "value" in value else None,
                    "under": int(value["threshold"]) if "threshold" in value else None,
                }
            )
        return keywords

    def _get(self, url: str, params: Params | None = None) -> dict[str, Any]:
        response = self._http.get(
            url,
            params=params or [],
            headers={"Authorization": f"Bearer {self._tokens.access_token()}"},
        )
        raise_for_error(SERVICE, response)
        data: dict[str, Any] = response.json()
        return data
