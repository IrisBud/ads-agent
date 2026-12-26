"""Google Search Console API (read-only): which searches show the site, and how often."""

from __future__ import annotations

import datetime as dt
import urllib.parse
from typing import Any

import httpx

from ads_agent.connectors.google_ads import TokenSource
from ads_agent.connectors.http import raise_for_error

BASE_URL = "https://searchconsole.googleapis.com/webmasters/v3"
SERVICE = "Search Console API"
MAX_ROWS = 1000


class SearchConsoleClient:
    def __init__(self, tokens: TokenSource, http: httpx.Client) -> None:
        self._tokens = tokens
        self._http = http

    def list_sites(self) -> list[dict[str, Any]]:
        response = self._http.get(f"{BASE_URL}/sites", headers=self._headers())
        raise_for_error(SERVICE, response)
        sites: list[dict[str, Any]] = response.json().get("siteEntry", [])
        return sites

    def top_queries(self, site_url: str, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
        """Up to 1,000 queries for the period, most clicks first."""
        site = urllib.parse.quote(site_url, safe="")
        response = self._http.post(
            f"{BASE_URL}/sites/{site}/searchAnalytics/query",
            headers=self._headers(),
            json={
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "dimensions": ["query"],
                "rowLimit": MAX_ROWS,
            },
        )
        raise_for_error(SERVICE, response)
        rows: list[dict[str, Any]] = response.json().get("rows", [])
        return rows

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._tokens.access_token()}"}
