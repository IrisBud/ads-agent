"""The keyword list in words: a short one for the terminal, the whole one as a file."""

from __future__ import annotations

from ads_agent.analysis.keyword_list import OTHER, OWN_NAME, Idea, KeywordList
from ads_agent.command import command
from ads_agent.report.wording import Table, dates, many, money

SHORT = 8  # rows for each service in the terminal
COLUMNS = ["Search", "Leads", "Ad clicks", "Website", "Maps", "A month", "Now"]
WHAT_THEY_MEAN = (
    "Leads and ad clicks come from your ads. Website and Maps say how often you were shown for "
    "that search, not how often it was typed. A month is Keyword Planner's number."
)


def tables(found: KeywordList, currency: str, *, short: bool) -> list[Table]:
    """One for each service. ``short``: only what has no keyword yet."""
    result = []
    for service in found.services():
        ideas = found.of(service)
        shown = [idea for idea in ideas if idea.is_new] if short else ideas
        if short and service == OWN_NAME:
            continue
        rows = [_row(idea, currency) for idea in shown[: SHORT if short else None]]
        label = f"{service}: {many(sum(i.is_new for i in ideas), 'search', 'searches')}"
        label += " without a keyword" + (", look twice" if service == OTHER else "")
        if rows:
            result.append(
                Table(label=label, columns=COLUMNS, rows=rows, more=len(shown) - len(rows))
            )
    return result


def start_with(found: KeywordList) -> list[str]:
    """'Window tint: 'window tinting', 'car tint''. One line for each service with a gap."""
    lines = []
    for service in found.services():
        phrases = found.start_with(service) if service not in (OWN_NAME, OTHER) else []
        if phrases:
            lines.append(f"{service}: {', '.join(phrases)}")
    return lines


def _row(idea: Idea, currency: str) -> list[str]:
    website = f"{idea.website:,}" if idea.website else ""
    if idea.place:
        website += f" (place {idea.place:.0f})"
    clicks = f"{idea.clicks:,} for {money(idea.cost, currency)}" if idea.clicks else ""
    counts = (f"{n:,}" if n else "" for n in (idea.maps, idea.planner))
    return [
        idea.search,
        f"{idea.leads:g}" if idea.leads else "",
        clicks,
        website,
        *counts,
        now(idea),
    ]


def now(idea: Idea) -> str:
    if idea.not_a_customer:
        return idea.not_a_customer
    if idea.blocked_by:
        return f"Blocked by '{idea.blocked_by}'"
    if idea.keyword:
        return (
            idea.keyword[0].upper() + idea.keyword[1:]
            if " already " in idea.keyword
            else (f"Keyword '{idea.keyword}'")
        )
    return "No keyword"


def next_steps(found: KeywordList) -> list[str]:
    """What to do with the list."""
    steps = [
        "Begin with the service that matters most to you. Add its phrases as phrase match "
        "keywords, in an ad group of its own, with a page that answers them. Leave out what you "
        "don't do.",
    ]
    if found.to_look_up:
        steps.append(
            "For some of what you offer there are no numbers yet. Look these up in Keyword Planner "
            "on the Google Ads website (Tools, Planning), for your towns: "
            f"{', '.join(found.to_look_up)}. Save the list there, then: "
            f"{command('keywords --planner FILE')}"
        )
    return steps


def _bold(lines: list[str]) -> list[str]:
    return [line.replace(":", ":**", 1) for line in lines]


def as_file(found: KeywordList, currency: str) -> str:
    lines = [
        "# Keywords, and what speaks for them",
        "",
        f"What people searched, {dates(found.period.start, found.period.end)}. {WHAT_THEY_MEAN}",
        "",
        *(f"- {step}" for step in next_steps(found)),
        *(f"- Not read: {warning}" for warning in found.warnings),
    ]
    if phrases := start_with(found):
        lines += ["", "## Start with these", "", *(f"- **{line}" for line in _bold(phrases))]
    for table in tables(found, currency, short=False):
        lines += ["", f"## {table.label}", "", f"| {' | '.join(table.columns)} |"]
        lines.append("|" + "---|" * len(table.columns))
        lines += [f"| {' | '.join(cell.replace('|', '/') for cell in row)} |" for row in table.rows]
    return "\n".join(lines) + "\n"
