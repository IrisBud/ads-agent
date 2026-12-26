"""Shared rules for responsive search ads and keywords, new ones and changed ones.

Google's limits: 3-15 headlines of up to 30 characters, 2-4 descriptions of up to 90,
display paths of up to 15. Checking them here gives the owner a plain reason before
Google's dry run does.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ads_agent.changes.models import Change

HEADLINE_MAX, DESCRIPTION_MAX, PATH_MAX = 30, 90, 15
KEYWORD_MAX_WORDS, KEYWORD_MAX_CHARS = 10, 80
# Letters, digits, spaces and a little punctuation: nothing that needs quoting.
_KEYWORD_OK = re.compile(r"^[\w][\w &.+'-]*$")
# {LOCATION(City):Denver} or {KeyWord:Car Wraps}: Google fills it in; what follows the colon counts.
_FILLED_IN = re.compile(r"\{(?:[^{}()]*\([^()]*\)|[^{}():]*)(?::([^{}]*))?\}")
_PHONE = re.compile(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
_TWICE = re.compile(r"([^\w\s])\1")


def ad_problem(change: Change) -> str | None:
    """Why the change's ad text breaks Google's limits, or None."""
    heads, descs = change.headlines, change.descriptions
    if not 3 <= len(heads) <= 15:
        return f"a responsive search ad needs 3-15 headlines, not {len(heads)}"
    if not 2 <= len(descs) <= 4:
        return f"a responsive search ad needs 2-4 descriptions, not {len(descs)}"
    problems = [
        *(line_problem(h, HEADLINE_MAX) for h in heads),
        *(line_problem(d, DESCRIPTION_MAX) for d in descs),
    ]
    if problem := next(filter(None, problems), None):
        return problem
    if len({h.lower() for h in heads}) != len(heads):
        return "two headlines are the same"
    for path in (change.path1, change.path2):
        if path and (len(path) > PATH_MAX or "/" in path or " " in path):
            return f"display path '{path}' must be one word of up to {PATH_MAX} characters"
    if change.path2 and not change.path1:
        return "path2 needs path1"
    return None


def line_problem(text: str, most: int) -> str | None:
    """Why Google would refuse this headline or description, or None."""
    if not text.strip():
        return "a line can't be empty"
    if (length := width(text)) > most:
        what = "headline" if most == HEADLINE_MAX else "description"
        return f"'{text}' has {length} characters, {length - most} too many for a {what}"
    if _PHONE.search(text):
        return f"'{text}' has a phone number, which Google doesn't allow in the text of an ad"
    if twice := _TWICE.search(text):
        return f"'{text}' has '{twice[0]}': Google doesn't allow the same sign twice in a row"
    return None


def width(text: str) -> int:
    """Characters as Google counts them: a Chinese, Japanese or Korean one counts twice."""
    shown = _FILLED_IN.sub(lambda filled: filled[1] or "", text)
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in shown)


def keyword_problem(text: str, match_type: str | None) -> str | None:
    if match_type not in ("EXACT", "PHRASE"):
        return "new keywords must be EXACT or PHRASE, never BROAD"
    if len(text) > KEYWORD_MAX_CHARS or len(text.split()) > KEYWORD_MAX_WORDS:
        return f"keyword '{text}' is too long"
    if not _KEYWORD_OK.match(text):
        return f"keyword '{text}' has characters we don't send"
    return None


def responsive_search_ad(change: Change) -> dict[str, Any]:
    """The REST ``ad`` body for a responsive search ad."""
    rsa: dict[str, Any] = {
        "headlines": [{"text": h} for h in change.headlines],
        "descriptions": [{"text": d} for d in change.descriptions],
    }
    if change.path1:
        rsa["path1"] = change.path1
    if change.path2:
        rsa["path2"] = change.path2
    return {"finalUrls": [change.url], "responsiveSearchAd": rsa}


def same_ad(row_ad: dict[str, Any], change: Change) -> bool:
    """Does an ad read from the account carry this change's headlines and URL?"""
    rsa = row_ad.get("responsiveSearchAd") or {}
    heads = sorted(h.get("text", "") for h in rsa.get("headlines", []))
    return heads == sorted(change.headlines) and row_ad.get("finalUrls") == [change.url]
