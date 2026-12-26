"""Which keywords the shop should have, each with the numbers that speak for it.

Works before the first campaign too: what people searched when they found the website or the
Maps listing needs no ads. Code only: a number is read, never guessed, and an idea without
one is listed apart. Nothing here changes an account.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ads_agent import shop
from ads_agent.analysis.checks.search_console import words
from ads_agent.analysis.checks.search_terms import blocks
from ads_agent.errors import AdsAgentError
from ads_agent.snapshot.models import Keyword, NegativeKeyword, Period, Searches

MIN_SHOWN = 10  # showings of the website in the period; fewer can be anything
OWN_NAME = "Your shop's name"
OTHER = "Something else"
ENOUGH = 3  # searches with a number behind them; below that, a service needs ideas to look up
MAX_START = 10
MIN_START = 30  # showings a phrase must reach to be worth starting with
WORTH_IT = 0.03  # ... and its share of what the service is missing
FILLERS = {"a", "an", "and", "at", "for", "in", "of", "on", "the", "to"}


@dataclass
class Idea:
    """One search, in all its spellings, and what is known about it."""

    search: str
    service: str = OTHER
    leads: float = 0
    clicks: int = 0
    cost: float = 0
    website: int = 0
    place: float | None = None
    maps: int = 0
    planner: int = 0
    keyword: str = ""  # the shop's keyword that already reaches it
    blocked_by: str = ""
    not_a_customer: str = ""

    @property
    def is_new(self) -> bool:
        return not (self.keyword or self.blocked_by or self.not_a_customer)

    @property
    def strength(self) -> tuple[float, int]:
        """A lead beats any number of showings."""
        return self.leads, max(self.website, self.maps, self.planner)


@dataclass
class KeywordList:
    period: Period
    ideas: list[Idea]
    to_look_up: list[str]
    warnings: list[str]

    def services(self) -> list[str]:
        """The one with the most that is missing first; the shop's name and the rest last."""

        def missing(service: str) -> tuple[bool, int]:
            found = sum(idea.strength[1] for idea in self.of(service) if idea.is_new)
            return service in (OWN_NAME, OTHER), -found

        return sorted({idea.service for idea in self.ideas}, key=missing)

    def of(self, service: str) -> list[Idea]:
        return [idea for idea in self.ideas if idea.service == service]

    def start_with(self, service: str) -> list[str]:
        """The few phrases that reach most of what is missing: a phrase match keyword also shows
        for longer searches with the same words in them."""
        left = [idea for idea in self.of(service) if idea.is_new]
        least = max(MIN_START, sum(idea.strength[1] for idea in left) * WORTH_IT)
        phrases = {phrase for idea in left for phrase in _phrases(idea.search)}
        chosen: list[str] = []
        while phrases and len(chosen) < MAX_START:
            # Of two that reach the same searches, the longer one is closer to what was typed.
            reach = {p: (_reach(p, left), len(p.split()), p) for p in phrases}
            best = max(phrases, key=reach.__getitem__)
            if reach[best][0] < least:
                break
            chosen.append(best)
            left = [i for i in left if not words(best, 1) <= words(i.search, 1)]
            phrases.discard(best)
        return chosen


def _reach(phrase: str, ideas: list[Idea]) -> int:
    """Showings of the searches that have all its words in them."""
    wanted = words(phrase, 1)
    return sum(i.strength[1] for i in ideas if wanted <= words(i.search, 1))


def make_list(
    found: Searches, offered: list[str], town: str = "", planner: dict[str, int] | None = None
) -> KeywordList:
    """``offered``: keys of ``shop.SERVICES``; empty means the owner hasn't said yet."""
    ideas: dict[frozenset[str], Idea] = {}
    longest: dict[frozenset[str], int] = {}

    def idea(search: str, weight: int) -> Idea:
        key = frozenset(words(search, 1) - FILLERS)  # "car wraps in denver" is "denver car wrap"
        item = ideas.setdefault(key, Idea(search=search.lower()))
        if weight > longest.get(key, -1):
            item.search, longest[key] = search.lower(), weight  # the way most people type it
        return item

    for term in found.ads:
        item = idea(term.term, term.current.impressions)
        item.leads += term.current.conversions
        item.clicks += term.current.clicks
        item.cost += term.current.cost
        item.keyword = item.keyword or "your ads already show"
    for query in found.website:
        item = idea(query.query, query.impressions)
        if query.impressions > item.website:
            item.place = query.position
        item.website += query.impressions
    for listed in found.maps:
        idea(listed.keyword, listed.impressions).maps += listed.impressions
    for search, monthly in (planner or {}).items():
        item = idea(search, monthly)
        item.planner = max(item.planner, monthly)

    live = [k for k in found.keywords if k.status == "ENABLED"]
    kept = [i for i in ideas.values() if i.leads or i.website >= MIN_SHOWN or i.maps or i.planner]
    for item in kept:
        item.service = _service(item.search, found.names)
        item.keyword = _reached_by(item.search, live, found.negatives) or item.keyword
        if not item.leads:  # whoever became a lead is a customer, whatever the words say
            item.blocked_by = _blocked_by(item.search, live, found.negatives)
            item.not_a_customer = shop.looks_like(item.search, offered) or ""
    kept.sort(key=lambda i: i.strength, reverse=True)
    return KeywordList(found.period, kept, _to_look_up(kept, offered, town), found.warnings)


def _phrases(search: str) -> list[str]:
    """Two to four words in a row that name a service: 'ppf near me', never just 'near me'.
    A single word like 'ppf' would also reach people who mean something else."""
    typed = re.findall(r"[a-z0-9']+", search)
    parts = [typed[i : i + n] for n in (2, 3, 4) for i in range(len(typed) - n + 1)]
    return [" ".join(part) for part in parts if _reads_well(part)]


def _reads_well(part: list[str]) -> bool:
    """Not a piece like 'tx ppf' or 'wraps near'."""
    first, last = part[0], part[-1]
    if {first, last} & FILLERS or last == "near" or (len(first) < 3 and first.isalpha()):
        return False
    return _service(" ".join(part), []) != OTHER


def _service(search: str, names: Iterable[str]) -> str:
    typed = "".join(re.findall(r"[a-z0-9]+", search))
    for name in names:
        squeezed = "".join(re.findall(r"[a-z0-9]+", name.lower()))
        if len(squeezed) > 3 and squeezed in typed:
            return OWN_NAME
    if named := shop.services_in(search):
        return shop.SERVICES[named[0]].name
    return shop.SERVICES["color_wraps"].name if {"wrap", "wrapping"} & words(search) else OTHER


def _reached_by(search: str, live: list[Keyword], negatives: list[NegativeKeyword]) -> str:
    """Google also matches by meaning, so this can miss one. It never claims too much."""
    typed = words(search, 1)
    for keyword in live:
        wanted = words(keyword.text, 1)
        if not wanted or not (
            wanted == typed or (wanted < typed and keyword.match_type != "EXACT")
        ):
            continue
        if not any(
            n.campaign_id == keyword.campaign_id
            and n.ad_group_id in (None, keyword.ad_group_id)
            and blocks(n, search)
            for n in negatives
        ):
            return keyword.text
    return ""


def _blocked_by(search: str, live: list[Keyword], negatives: list[NegativeKeyword]) -> str:
    """Only when no campaign would show an ad. A word blocked in one ad group often just sends the
    search to another one."""
    everywhere = [n for n in negatives if n.ad_group_id is None and blocks(n, search)]
    campaigns = {k.campaign_id for k in live}
    if campaigns and campaigns <= {n.campaign_id for n in everywhere}:
        return everywhere[0].text
    return ""


def _to_look_up(ideas: list[Idea], offered: list[str], town: str) -> list[str]:
    """For a service that hardly anybody was seen searching for: words to check, not to use."""
    result = []
    for key in offered:
        service = shop.SERVICES[key]
        known = [i for i in ideas if i.service == service.name and not i.not_a_customer]
        if len(known) < ENOUGH:
            ends = ["near me", "cost", *([town.lower()] if town else [])]
            result += [service.words[0], *(f"{service.words[0]} {end}" for end in ends)]
    return result


def read_planner(path: Path) -> dict[str, int]:
    """The list that Keyword Planner saves: search -> how often a month.

    Google writes tabs and UTF-16, a spreadsheet saves the same list with commas. New accounts
    get a range ("1K – 10K") instead of a number; then the lower end counts.
    """
    try:
        raw = path.expanduser().read_bytes()
    except OSError as error:
        raise AdsAgentError(f"I can't open {path}: {error.strerror}.") from error
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    lines = raw.decode(encoding, errors="replace").splitlines()
    for number, line in enumerate(lines):
        rows = csv.DictReader(lines[number:], delimiter="\t" if "\t" in line else ",")
        columns = [c for c in rows.fieldnames or [] if c]
        monthly = next((c for c in columns if c.lower().startswith("avg. monthly searches")), None)
        if monthly and "Keyword" in columns:
            found = {(row["Keyword"] or "").strip(): _lower_end(row[monthly]) for row in rows}
            return {search: count for search, count in found.items() if search and count}
    raise AdsAgentError(
        f"{path.name} isn't a list from Keyword Planner. There, choose "
        '"Get search volume and forecasts" or "Discover new keywords", then the download arrow.'
    )


def _lower_end(text: str | None) -> int:
    match = re.match(r"\s*([\d.,]+)\s*([KM]?)", text or "", re.IGNORECASE)
    if not match:
        return 0
    size = {"": 1, "K": 1_000, "M": 1_000_000}[match[2].upper()]
    return int(float(match[1].replace(",", "") or 0) * size)
