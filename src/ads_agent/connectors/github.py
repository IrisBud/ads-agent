"""GitHub REST API (read-only in this beta): find the website's pages in its repo.

Knowing the files lets the tool check that every ad and sitelink points at a page
that exists in the code, the first half of a "linked change" (Ads + website).
"""

from __future__ import annotations

from typing import Any

import httpx

from ads_agent.connectors.http import raise_for_error

BASE_URL = "https://api.github.com"
SERVICE = "GitHub API"


class GitHubClient:
    def __init__(self, token: str, http: httpx.Client) -> None:
        self._http = http
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def get_repo(self, repo: str) -> dict[str, Any]:
        response = self._http.get(f"{BASE_URL}/repos/{repo}", headers=self._headers)
        raise_for_error(SERVICE, response)
        data: dict[str, Any] = response.json()
        return data

    def list_files(self, repo: str, ref: str) -> list[str]:
        """Every file path in the repo at ``ref`` (one request, recursive tree)."""
        response = self._http.get(
            f"{BASE_URL}/repos/{repo}/git/trees/{ref}",
            params={"recursive": "1"},
            headers=self._headers,
        )
        raise_for_error(SERVICE, response)
        tree = response.json().get("tree", [])
        return sorted(item["path"] for item in tree if item.get("type") == "blob")
