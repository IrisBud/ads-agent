"""Final URLs whose page can't be found in the website's code repository.

A page missing from the repo may be built from data, served by a CMS or redirected,
so a URL whose live page check passes is never flagged here: the live check decides.
"""

from __future__ import annotations

import re
import urllib.parse

from ads_agent.analysis.checks.base import CheckInputs
from ads_agent.analysis.findings import Finding, finding_id

PAGE_SUFFIX = re.compile(r"(/index|/page|/\+page)?\.(html?|md|mdx|astro|tsx?|jsx?|vue|svelte|php)$")


def page_key(path: str) -> str:
    """'site/quote/index.html' → 'quote';  'src/pages/about.astro' → 'about'."""
    key = PAGE_SUFFIX.sub("", path.lower())
    return "" if key in ("index", "page") else key


def path_key(url: str) -> str:
    return urllib.parse.urlparse(url).path.strip("/").lower()


def run(inputs: CheckInputs) -> list[Finding]:
    snap = inputs.snapshot
    if not snap.repo_files:
        return []
    page_keys = {page_key(f) for f in snap.repo_files if PAGE_SUFFIX.search(f.lower())}
    live = {c.url for c in inputs.page_checks if c.ok}
    missing = []
    for url in snap.final_urls():
        wanted = path_key(url)
        if wanted == "" or url in live:
            continue  # the home page, or a page that works
        if not any(key == wanted or key.endswith("/" + wanted) for key in page_keys):
            missing.append(url)
    if not missing:
        return []
    return [
        Finding(
            id=finding_id("repo_pages", *missing),
            check="repo_pages",
            severity="warning",
            title=f"{len(missing)} final URLs have no matching page in {snap.repo}",
            facts={"repo": snap.repo, "urls": missing},
        )
    ]
