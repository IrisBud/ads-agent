"""Check that a final URL really works before an ad or sitelink points at it.

A passing check gets an id. Changing a sitelink URL requires a passing check of that
exact URL from the last hour, so an ad can never point at a page that isn't live,
or at a ``#section`` the page doesn't have (the case that motivated this tool).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import httpx
from pydantic import BaseModel, Field

MAX_AGE = dt.timedelta(hours=1)
MAX_WORKERS = 8


class PageCheck(BaseModel):
    id: str
    url: str
    ok: bool
    status: int | None = None
    final_url: str | None = None
    redirected_to: str | None = Field(
        None, description="Where the URL redirects, if it does (the page still works)"
    )
    problems: list[str] = Field(default_factory=list)
    checked_at: dt.datetime

    def is_fresh_pass_for(self, url: str, now: dt.datetime | None = None) -> bool:
        """A passing, recent check of exactly this URL, which doesn't redirect elsewhere."""
        now = now or dt.datetime.now(dt.UTC)
        return (
            self.ok
            and not self.redirected_to
            and self.url == url
            and now - self.checked_at <= MAX_AGE
        )


def check_url(url: str, http: httpx.Client) -> PageCheck:
    checked_at = dt.datetime.now(dt.UTC)
    check_id = "pc-" + hashlib.sha256(f"{url}|{checked_at.isoformat()}".encode()).hexdigest()[:12]
    problems: list[str] = []
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        problems.append("not https")
    try:
        response = http.get(url, follow_redirects=True)
    except httpx.HTTPError as exc:
        return PageCheck(
            id=check_id,
            url=url,
            ok=False,
            problems=[f"could not load: {exc}"],
            checked_at=checked_at,
        )

    if response.status_code != 200:
        problems.append(f"returned {response.status_code}")
    if parsed.fragment and not _has_anchor(response.text, parsed.fragment):
        problems.append(f"no element with id '#{parsed.fragment}' on the page")
    if re.search(r'<meta[^>]+name=["\']robots["\'][^>]+noindex', response.text, re.I):
        problems.append("page is marked noindex")
    final_url = str(response.url)
    redirected = final_url.split("#")[0] != url.split("#")[0]
    return PageCheck(
        id=check_id,
        url=url,
        ok=not problems,
        status=response.status_code,
        final_url=final_url,
        redirected_to=final_url if redirected else None,
        problems=problems,
        checked_at=checked_at,
    )


def check_urls(urls: list[str], http: httpx.Client) -> list[PageCheck]:
    unique = sorted(set(urls))
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return list(pool.map(lambda u: check_url(u, http), unique))


def _has_anchor(html: str, fragment: str) -> bool:
    # Static HTML only: an id added later by JavaScript is not seen (reported as missing).
    name = re.escape(urllib.parse.unquote(fragment))
    return re.search(rf'\b(id|name)\s*=\s*["\']{name}["\']', html) is not None
