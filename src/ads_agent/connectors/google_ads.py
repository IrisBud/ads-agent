"""Google Ads API over REST: GAQL reads in, MutateOperation JSON out.

This is the "download JSON, upload JSON" channel. Reads are ``googleAds:search``;
writes are ``googleAds:mutate`` with ``validateOnly`` for a dry run. Access comes
from the owner's Google Cloud project (developer tokens are no longer needed).
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx

from ads_agent.config import GoogleAdsSettings
from ads_agent.connectors.http import raise_for_error

BASE_URL = "https://googleads.googleapis.com"
SERVICE = "Google Ads API"


class TokenSource(Protocol):
    def access_token(self) -> str: ...


def clean_customer_id(value: str) -> str:
    digits = value.replace("-", "").strip()
    if not (digits.isdigit() and len(digits) == 10):
        raise ValueError(f"A Google Ads customer id has 10 digits, got {value!r}")
    return digits


class GoogleAdsClient:
    def __init__(
        self, settings: GoogleAdsSettings, tokens: TokenSource, http: httpx.Client
    ) -> None:
        self.settings = settings
        self.customer_id = clean_customer_id(settings.customer_id)
        self._tokens = tokens
        self._http = http
        self._base = f"{BASE_URL}/{settings.api_version}"

    # ------------------------------------------------------------- reads

    def search(self, query: str) -> list[dict[str, Any]]:
        """Run one GAQL query and return every row (follows page tokens)."""
        rows: list[dict[str, Any]] = []
        body: dict[str, Any] = {"query": " ".join(query.split())}
        while True:
            data = self._post(f"/customers/{self.customer_id}/googleAds:search", body)
            rows.extend(data.get("results", []))
            token = data.get("nextPageToken")
            if not token:
                return rows
            body["pageToken"] = token

    # ------------------------------------------------------------ writes

    def mutate(self, operations: list[dict[str, Any]], *, validate_only: bool) -> dict[str, Any]:
        """Send MutateOperations all-or-nothing. validate_only=True changes nothing."""
        return self._post(
            f"/customers/{self.customer_id}/googleAds:mutate",
            {
                "mutateOperations": operations,
                "partialFailure": False,
                "validateOnly": validate_only,
                "responseContentType": "MUTABLE_RESOURCE",
            },
        )

    # ----------------------------------------------------------- helpers

    def _headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._tokens.access_token()}"}
        if self.settings.login_customer_id:
            headers["login-customer-id"] = clean_customer_id(self.settings.login_customer_id)
        return headers

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = self._http.post(self._base + path, json=body, headers=self._headers())
        raise_for_error(SERVICE, response)
        result: dict[str, Any] = response.json()
        return result


def list_accessible_customers(
    tokens: TokenSource, http: httpx.Client, api_version: str
) -> list[str]:
    """Customer ids the signed-in Google account can open directly."""
    response = http.get(
        f"{BASE_URL}/{api_version}/customers:listAccessibleCustomers",
        headers={"Authorization": f"Bearer {tokens.access_token()}"},
    )
    raise_for_error(SERVICE, response)
    names = response.json().get("resourceNames", [])
    return [name.split("/")[-1] for name in names]
