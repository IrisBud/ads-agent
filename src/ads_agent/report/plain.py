"""The report in plain words, for the page that ``ads-agent start`` opens.

Same facts as ``report.md``, written for a shop owner: what it is, why it matters, what
you can do. No ids and no match types; every Ads term that is used is explained next to
it. All of it is code, so the page needs no model. Each check has one function here, and
a test makes sure no check is left out.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field

from ads_agent import shop
from ads_agent.analysis.checks.account_changes import AUTOMATED_CLIENTS
from ads_agent.analysis.evidence import NoLead, not_counted, without_a_lead
from ads_agent.analysis.findings import Finding, Findings
from ads_agent.analysis.summary import summarize
from ads_agent.changes.models import Change, Plan
from ads_agent.config import Settings
from ads_agent.guide import SKIPPED, TOPICS, Hint, from_report
from ads_agent.memory.edits import Edit, read_edits
from ads_agent.memory.history import History
from ads_agent.report.in_words import InWords, in_words
from ads_agent.report.looking_back import (
    LookedAt,
    looked_at,
    until_a_day,
    what_changed,
    where_to_wait,
)
from ads_agent.report.wording import Table, dates, day, joined, many, money, quoted, sentence
from ads_agent.snapshot.models import (
    BUDGET_TOLERANCE,
    DAYS_PER_MONTH,
    Keyword,
    Metrics,
    Snapshot,
)

Level = Literal["fix", "look", "idea"]
LEVELS: dict[str, Level] = {"critical": "fix", "warning": "look", "info": "idea"}
MAX_ROWS = 12
NAMED = 3  # names that still read well in one sentence
COUNTING = ("conversions",)  # comes first: if leads aren't counted, the rest can mislead

WORDS: dict[str, str] = {
    "lead": "Someone who contacted you through the ad, for example with the quote form or a "
    "call. Google calls it a conversion.",
    "keyword": "Words you chose. Your ad can show when someone searches for them or for "
    "something close to them.",
    "negative keyword": "A word that stops your ad. With 'jobs' blocked, the ad no longer "
    "shows for 'car wrap jobs'.",
    "sitelink": "Google's name for the extra links under your ad, like 'Gallery' or 'Free Quote'.",
    "search partners": "Other websites that show Google's ads next to their own searches.",
    "Quality Score": "Google's mark from 1 to 10 for how well your ad and your page fit the "
    "keyword. A low mark usually makes each click cost more.",
    "daily budget": "What a campaign may spend on an average day. On a busy day Google can "
    "spend up to twice that, but in a month never more than 30.4 times it.",
    "place": "Where your website stands on average in Google's normal results. 1 is the top.",
}


class Card(BaseModel):
    level: Level
    title: str
    why: str
    do: str
    table: Table | None = None
    words: dict[str, str] = Field(default_factory=dict, description="Ads terms explained")


class Number(BaseModel):
    label: str
    value: str
    note: str = ""


class Proposal(InWords):
    why: str
    careful: str = Field("", description="What to know before a yes")
    stopped: str | None = Field(None, description="Why a safety rule stopped it")
    done: bool = Field(False, description="Made since this report, or already so")
    yours: bool = Field(False, description="The owner's own, not a suggestion from the model")


class PlainReport(BaseModel):
    id: str
    shop: str
    example: bool = False
    period: str
    headline: str
    story: str
    numbers: list[Number]
    words: dict[str, str] = Field(description="Ads terms used at the top, explained")
    cards: list[Card]
    changes: list[LookedAt] = Field(description="What changed, and did it help?")
    changes_since: str = Field(description="First day whose changes are known, or empty")
    wait: str = Field(description="Where the advice below has to wait, or empty")
    proposals: list[Proposal]
    until: list[str] = Field(description="Lines in ads that show until a day")
    fine: list[str] = Field(description="Checked, and nothing wrong")
    missing: list[str] = Field(description="Not checked, and why")
    hints: list[Hint] = Field(description="What isn't connected, and what the guide says about it")


# ----------------------------------------------------------------- helpers


def _table(columns: list[str], rows: list[list[str]], label: str = "") -> Table:
    thing = columns[0].lower()
    label = label or many(len(rows), thing, thing + ("es" if thing.endswith(("ch", "ss")) else "s"))
    more = max(0, len(rows) - MAX_ROWS)
    return Table(label=label, columns=columns, rows=rows[:MAX_ROWS], more=more)


def _if_many(columns: list[str], rows: list[list[str]]) -> Table | None:
    """For cards whose text already says everything when there is only one."""
    return _table(columns, rows) if len(rows) > 1 else None


def _words(*names: str) -> dict[str, str]:
    return {name: WORDS[name] for name in names}


class _Writer:
    """Turns the findings of one check into cards."""

    def __init__(self, snapshot: Snapshot, settings: Settings) -> None:
        self.snapshot = snapshot
        self.settings = settings
        self.currency = snapshot.account.currency
        self.silent = not_counted(snapshot)

    def cash(self, value: float) -> str:
        return money(value, self.currency)

    def without_a_lead(self, found: list[Finding]) -> list[tuple[Keyword, NoLead]]:
        """The keywords of these findings, judged now: last week's report gets today's rule too."""
        cases = []
        for f in found:
            keyword = self.snapshot.keyword(f.facts["ad_group_id"], f.facts["criterion_id"])
            case = keyword and without_a_lead(keyword, self.snapshot, self.settings.rules)
            if keyword and case:
                cases.append((keyword, case))
        return sorted(cases, key=lambda one: -one[1].numbers.cost)

    def too_early(self, found: list[Finding]) -> str:
        """'a' and 'b' have: the start of a sentence about keywords that need more time."""
        cases = [] if self.silent else self.without_a_lead(found)
        names = [k.text for k, case in cases if not (case.enough or case.whole_campaign)]
        if not names:
            return ""
        who = quoted(names) if len(names) <= NAMED else f"{len(names)} keywords"
        return f"{who} {'has' if len(names) == 1 else 'have'}"

    # Each method gets every finding of its check, most serious first.

    def final_urls(self, found: list[Finding]) -> list[Card]:
        broken = [f for f in found if f.severity == "critical"]
        moved = [f for f in found if f.severity != "critical"]
        cards = []
        if broken:
            cards.append(
                Card(
                    level="fix",
                    title=(
                        f"{_link_name(broken[0], quoted=True)} leads to a page that doesn't work"
                        if len(broken) == 1
                        else f"{len(broken)} links in your ads lead to pages that don't work"
                    ),
                    why="You pay for the click, and then the person sees an error."
                    + (
                        f" {broken[0].facts['url']}: {_problem(broken[0].facts['problems'])}."
                        if len(broken) == 1
                        else ""
                    ),
                    do="Repair the page, or give the link in Google Ads the address of a page "
                    "that works.",
                    table=_if_many(
                        ["Link", "Address", "Problem"],
                        [
                            [_link_name(f), f.facts["url"], _problem(f.facts["problems"])]
                            for f in broken
                        ],
                    ),
                    words=_words("sitelink"),
                )
            )
        if moved:
            cards.append(
                Card(
                    level="look",
                    title=f"{many(len(moved), 'link')} in your ads "
                    f"{'takes' if len(moved) == 1 else 'take'} a detour",
                    why="It still works, but the old address could disappear one day, and the "
                    "ad would lead nowhere.",
                    do="Give the link the new address in Google Ads.",
                    table=_table(
                        ["Link", "Now", "Ends at"],
                        [[_link_name(f), f.facts["url"], f.facts["redirects_to"]] for f in moved],
                    ),
                    words=_words("sitelink"),
                )
            )
        return cards

    def conversions(self, found: list[Finding]) -> list[Card]:
        cards = []
        for f in found:
            if f.severity == "critical":
                cards.append(
                    Card(
                        level="fix",
                        title="Google Ads doesn't know what a lead is for you",
                        why="Without that, nobody can say which ads bring customers, and Google "
                        "can't look for more of them.",
                        do="Set this up before anything else: in Google Ads under 'Goals', count "
                        "sent quote forms and calls as your main goal.",
                        words=_words("lead"),
                    )
                )
                continue
            silent = [a["name"] for a in f.facts["silent"]]
            cards.append(
                Card(
                    level="look",
                    title=f"{quoted(silent)} counted nothing in these weeks",
                    why="It can be a quiet month, or the counting is broken. If it is broken, "
                    "your real number of leads is higher than this report says.",
                    do="In Google Ads under 'Goals', look at the status next to it. If it says "
                    "something like 'Inactive' or 'Needs attention', the counting is broken."
                    + (
                        " Until you know, don't pause a keyword because it has no lead."
                        if self.silent
                        else ""
                    ),
                    words=_words("lead"),
                )
            )
        return cards

    def search_terms(self, found: list[Finding]) -> list[Card]:
        offered = self.settings.shop.services
        total = sum(f.facts["cost"] for f in found)
        rows = [
            [
                f.facts["search_term"],
                self.cash(f.facts["cost"]),
                str(f.facts["clicks"]),
                shop.looks_like(f.facts["search_term"], offered) or "Could be a customer",
            ]
            for f in found
        ]
        doubtful = sum(1 for row in rows if row[3] != "Could be a customer")
        others = len(rows) - doubtful
        if not doubtful:
            do = (
                "Nothing looks wrong at first sight, so give it more time. Block a search only "
                "if you would never want that person as a customer."
            )
        else:
            who = f"{many(doubtful, 'search', 'searches')} here" if others else "This"
            do = (
                f"{who} looks like someone who rarely becomes a customer. You can block it "
                if doubtful == 1
                else f"{who if others else 'These'} look like people who rarely become a "
                "customer. You can block those "
            ) + "in Google Ads as a negative keyword."
            if others:
                do += (
                    f" Leave the other{'s' if others > 1 else ' one'}: some customers need more "
                    "than one visit."
                )
        return [
            Card(
                level="look",
                title=f"{self.cash(total)} went to {many(len(found), 'search', 'searches')} "
                "without a lead",
                why="That is what people typed before they clicked your ad.",
                do=do,
                table=_table(["Search", "Cost", "Clicks", "At first sight"], rows),
                words=_words("negative keyword", "lead"),
            )
        ]

    def keywords(self, found: list[Finding]) -> list[Card]:
        """Only the ones that can be judged; about the others there is a line in ``_fine``."""
        cases = self.without_a_lead(found)
        overdue = [one for one in cases if one[1].enough]
        nothing = [one for one in cases if one[1].whole_campaign and not one[1].enough]
        return [
            *([self._overdue(overdue)] if overdue else []),
            *([self._whole_campaign(nothing)] if nothing and not self.silent else []),
        ]

    def _overdue(self, cases: list[tuple[Keyword, NoLead]]) -> Card:
        keyword, first = cases[0]
        one = len(cases) == 1
        if self.silent:
            do = (
                "First find out whether all your leads are counted, see above. Maybe "
                f"{'this keyword' if one else 'these keywords'} brought some, and nobody knows. "
                "Don't pause anything before that."
            )
        else:
            do = (
                "Look first at the page people land on: does it show the price, photos and the "
                f"quote form? If the page is good, pause the keyword{'' if one else 's'}. You can "
                f"switch {'it' if one else 'them'} on again any time."
            )
        if one:
            why = (
                f"It had {many(first.numbers.clicks, 'click')} for "
                f"{self.cash(first.numbers.cost)} in {first.days} days. About {round(first.due)} "
                "leads were due for that, and none was counted."
            )
        else:
            total = self.cash(sum(case.numbers.cost for _, case in cases))
            why = (
                f"Together they cost {total} in {first.days} days. Each of them had so many clicks "
                "that 3 or more leads were due, and none was counted."
            )
        return Card(
            level="look",
            title=f"{quoted([keyword.text]) if one else f'{len(cases)} keywords'} should have "
            "brought leads by now",
            why=why,
            do=do,
            table=_if_many(
                ["Keyword", "Clicks", "Cost", "Leads due"],
                [
                    [
                        keyword.text,
                        str(case.numbers.clicks),
                        self.cash(case.numbers.cost),
                        f"about {round(case.due)}",
                    ]
                    for keyword, case in cases
                ],
            ),
            words=_words("keyword", "lead"),
        )

    def _whole_campaign(self, cases: list[tuple[Keyword, NoLead]]) -> Card:
        whole = {keyword.campaign_id: case.campaign for keyword, case in cases}
        numbers = sum(whole.values(), Metrics())
        names = quoted(c.name for c in self.snapshot.campaigns if c.id in whole)
        one = len(whole) == 1
        return Card(
            level="look",
            title=f"No lead from {names} in {cases[0][1].days} days",
            why=f"{'It' if one else 'They'} had {numbers.clicks} clicks for "
            f"{self.cash(numbers.cost)}. None of {'its' if one else 'their'} keywords brought a "
            "lead, so it isn't the fault of a single one.",
            do="Look at the page people land on: does it show the price, photos and the quote "
            "form? Send yourself a test request there, to see that it arrives. Below 100 clicks "
            "or so, it can also be plain luck.",
            words=_words("keyword", "lead"),
        )

    def search_partners(self, found: list[Finding]) -> list[Card]:
        total = sum(f.facts["partners"]["cost"] for f in found)
        names = quoted([f.facts["campaign_name"] for f in found])
        return [
            Card(
                level="look",
                title=f"{self.cash(total)} went to other websites and brought no lead",
                why="Google also shows your ads outside Google. That is switched on by default, "
                "and it is easy to miss.",
                do=f"In the settings of {names}, under 'Networks', switch off search partners. "
                "You can switch it on again.",
                table=_if_many(
                    ["Campaign", "Cost there", "Clicks there"],
                    [
                        [
                            f.facts["campaign_name"],
                            self.cash(f.facts["partners"]["cost"]),
                            str(f.facts["partners"]["clicks"]),
                        ]
                        for f in found
                    ],
                ),
                words=_words("search partners"),
            )
        ]

    def budgets(self, found: list[Finding]) -> list[Card]:
        names = [f.facts["campaign_name"] for f in found]
        rows = [
            [
                f.facts["campaign_name"],
                self.cash(f.facts["daily_budget"]),
                many(f.facts["conversions"], "lead"),
                self.cash(round(f.facts["cost_per_conversion"])),
            ]
            for f in found
        ]
        one = (
            f" It has {rows[0][1]} a day and brought {rows[0][2]} at {rows[0][3]} each."
            if len(rows) == 1
            else ""
        )
        return [
            Card(
                level="idea",
                title=f"{quoted(names)} uses its whole budget and brings leads"
                if len(found) == 1
                else f"{len(found)} campaigns use their whole budget and bring leads",
                why="On some days the ads probably stop before the day is over." + one,
                do="First block the searches that waste money: that makes room without paying "
                "more. Raise the budget only if you can take on more jobs. Ads Agent never "
                "raises a budget by itself.",
                table=_if_many(["Campaign", "Budget a day", "Leads", "Cost per lead"], rows),
                words=_words("daily budget", "lead"),
            )
        ]

    def account_changes(self, found: list[Finding]) -> list[Card]:
        count = sum(sum(f.facts["by_source"].values()) for f in found)
        names = {c.id: c.name for c in self.snapshot.campaigns}
        days: dict[tuple[dt.date, str], list[Edit]] = {}
        for edit in reversed(read_edits(self.snapshot)):  # newest first
            if edit.by in AUTOMATED_CLIENTS:
                place = names.get(edit.campaign_id or "", "")
                days.setdefault((edit.at.date(), place), []).append(edit)
        rows = [
            [day(date), place, joined(what_changed(edits[::-1], self.cash))]
            for (date, place), edits in days.items()
        ]
        return [
            Card(
                level="look",
                title=f"{many(count, 'change')} in the last 30 days came from Google's "
                "suggestions or automation",
                why="Google can apply its suggestions by itself. Many of them add broader "
                "searches or raise what you spend.",
                do="Keep what you want and undo the rest in Google Ads. To stop it, open "
                "'Recommendations' there and switch off auto-apply.",
                table=_table(["Day", "Campaign", "What changed"], rows, "What Google changed")
                if rows
                else None,
            )
        ]

    def search_console(self, found: list[Finding]) -> list[Card]:
        offered = self.settings.shop.services
        cards = []
        for f in found:
            rows = [
                [
                    q["query"],
                    f"{q['impressions']:,}",
                    f"{q['position']:.0f}",
                    shop.looks_like(q["query"], offered) or "",
                ]
                for q in f.facts["queries"]
            ]
            columns = ["Search", "Times shown", "Place", "Note"]
            if not any(row[3] for row in rows):
                rows, columns = [row[:3] for row in rows], columns[:3]
            cards.append(
                Card(
                    level="idea",
                    title="People already find your website with searches you have no keyword for",
                    why="These come from Google's normal results, so they are real searches, not "
                    "guesses.",
                    do="If one of them is a service you want to sell more of, it can become a "
                    "keyword with its own ad and page.",
                    table=_table(columns, rows),
                    words=_words("keyword", "place"),
                )
            )
        return cards

    def repo_pages(self, found: list[Finding]) -> list[Card]:
        return [
            Card(
                level="look",
                title=f"{many(len(f.facts['urls']), 'ad address', 'ad addresses')} not found in "
                "your website's code",
                why="The page may be gone, or it was never published.",
                do="Open each address once. If it shows an error, repair the page or change the "
                "address in Google Ads.",
                table=_table(["Address"], [[url] for url in f.facts["urls"]]),
            )
            for f in found
        ]

    def quality_scores(self, found: list[Finding]) -> list[Card]:
        return [
            Card(
                level="idea",
                title=f"Google thinks {many(len(f.facts['keywords']), 'keyword')} "
                f"{'fits' if len(f.facts['keywords']) == 1 else 'fit'} your ad or page badly",
                why="With a low mark, each click usually costs more.",
                do="Send the keyword to a page about exactly that service, and use the same "
                "words in the ad.",
                table=_table(
                    ["Keyword", "Google's mark", "Cost"],
                    [
                        [k["keyword"], f"{k['quality_score']} of 10", self.cash(k["cost"])]
                        for k in f.facts["keywords"]
                    ],
                ),
                words=_words("Quality Score", "keyword"),
            )
            for f in found
        ]

    def business_profile(self, found: list[Finding]) -> list[Card]:
        cards = []
        for f in found:
            if "searches" in f.facts:
                cards.append(
                    Card(
                        level="idea",
                        title="People find you on Google Maps with searches you have no keyword "
                        "for",
                        why="They looked for this and Google showed them your shop.",
                        do="If you want more of these customers, it can become a keyword.",
                        table=_table(
                            ["Search", "People in a month"],
                            [[s["search"], f"{s['impressions']:,}"] for s in f.facts["searches"]],
                        ),
                        words=_words("keyword"),
                    )
                )
            elif "url" in f.facts:
                cards.append(
                    Card(
                        level="fix",
                        title="The website button on Google Maps leads to a page that doesn't work",
                        why=f"{f.facts['url']}: {_problem(f.facts['problems'])}.",
                        do="Change the website address in your Business Profile.",
                    )
                )
            else:
                cards.append(
                    Card(
                        level="look",
                        title="Your Google Maps listing has no website button",
                        why="People who find you on Maps can't get to your website.",
                        do="Add the address in your Business Profile, best your quote page.",
                    )
                )
        return cards


# ------------------------------------------------------------------- build


def build(
    snapshot: Snapshot,
    findings: Findings,
    plan: Plan,
    settings: Settings,
    history: History | None = None,
    *,
    example: bool = False,
) -> PlainReport:
    writer = _Writer(snapshot, settings)
    by_check: dict[str, list[Finding]] = {}
    for finding in sorted(findings.items, key=lambda f: f.check not in COUNTING):
        by_check.setdefault(finding.check, []).append(finding)
    cards = _out_of_date(snapshot, history) + _monthly_budget(snapshot, settings)
    for check, found in by_check.items():
        write: Callable[[list[Finding]], list[Card]] | None = getattr(writer, check, None)
        if write is None:  # a new check without its own words yet: still show it
            cards += [Card(level=LEVELS[f.severity], title=f.title, why="", do="") for f in found]
        else:
            cards += write(found)
    cards.sort(key=lambda c: ("fix", "look", "idea").index(c.level))
    headline, story = _headline(snapshot)
    return PlainReport(
        id=snapshot.run_id,
        shop=snapshot.shop_name,
        example=example,
        period=dates(snapshot.current.start, snapshot.current.end),
        headline=headline,
        story=story,
        numbers=_numbers(snapshot, settings),
        words=_words("lead"),
        cards=cards,
        changes=looked_at(history, snapshot.account.currency),
        changes_since=day(history.since) if history else "",
        wait=where_to_wait(history, snapshot.campaigns),
        proposals=_proposals(plan.changes, snapshot, history),
        until=until_a_day(history),
        fine=_fine(snapshot, settings, by_check, writer),
        missing=_missing(snapshot),
        hints=[] if example else from_report(snapshot),
    )


def _headline(snapshot: Snapshot) -> tuple[str, str]:
    total, before = snapshot.totals("current"), snapshot.totals("previous")
    days, cur = snapshot.current.days, snapshot.account.currency
    if not snapshot.campaigns:
        return (
            "You have no ads yet.",
            "The connection works. Building a first campaign together with you is planned, "
            "but Ads Agent can't do it yet.",
        )
    if total.clicks == 0:
        return (
            f"Your ads had no clicks in the last {days} days.",
            "Either they are paused, or almost nobody saw them.",
        )
    if total.conversions == 0:
        return (
            f"{many(total.clicks, 'click')} in {days} days, and no lead counted.",
            f"You spent {money(total.cost, cur)}. Check first that Google Ads counts your leads.",
        )
    story = (
        f"You spent {money(total.cost, cur)} on {many(total.clicks, 'click')}. "
        f"In the {days} days before it was {many(before.conversions, 'lead')} "
        f"for {money(before.cost, cur)}."
    )
    if summarize(snapshot).account.notes:
        story += " These numbers are still small, so don't read a trend into them."
    each = money(round(total.cost_per_conversion or 0), cur)
    return f"{many(total.conversions, 'lead')} in {days} days, at about {each} each.", story


def _numbers(snapshot: Snapshot, settings: Settings) -> list[Number]:
    cur = snapshot.account.currency
    now, before = snapshot.totals("current"), snapshot.totals("previous")
    limit = settings.rules.target_cpa
    cost_note = _per_lead(before, cur) and f"Before: {_per_lead(before, cur)}"
    if limit:
        above = (now.cost_per_conversion or 0) > limit
        cost_note = f"{'Above your limit of' if above else 'Your limit:'} {money(limit, cur)}"
    numbers = [
        Number(label="Leads", value=f"{now.conversions:g}", note=f"Before: {before.conversions:g}"),
        Number(label="Cost per lead", value=_per_lead(now, cur) or "–", note=cost_note or ""),
        Number(
            label="Spent", value=money(now.cost, cur), note=f"Before: {money(before.cost, cur)}"
        ),
    ]
    profile = snapshot.business_profile
    if profile:
        calls = profile.current_actions.get("CALL_CLICKS", 0)
        ways = profile.current_actions.get("BUSINESS_DIRECTION_REQUESTS", 0)
        numbers.append(
            Number(
                label="From Google Maps",
                value=many(calls, "call"),
                note=f"and {many(ways, 'direction request')}, without paying for ads",
            )
        )
    return numbers


def _per_lead(metrics: Metrics, currency: str) -> str:
    cost = metrics.cost_per_conversion
    return money(round(cost), currency) if cost is not None else ""


def _out_of_date(snapshot: Snapshot, history: History | None) -> list[Card]:
    """Lines that should be out of the ads by now, like an offer that is over."""
    ended = [e for e in history.endings if e.last_day < history.today] if history else []
    # A paused ad gets its old line back too, but nobody sees it, so it is nothing to fix first.
    off = {ad.ad_id for ad in snapshot.ads() if not snapshot.is_on(ad)}
    over = [e for e in ended if e.ad_id not in off]
    if not over:
        return []
    lines = {(e.line, e.after, e.last_day): e for e in over}.values()  # often in several ads
    first = over[0]
    return [
        Card(
            level="fix",
            title=f"Your ads still say '{first.line}'"
            if len(lines) == 1
            else f"{len(lines)} lines in your ads are out of date",
            why=f"You wanted {'it' if len(lines) == 1 else 'them'} only until "
            f"{day(max(e.last_day for e in over))}. People who come for an old offer are "
            "disappointed.",
            do="The old text is ready to go back in. Say yes to it below, under 'Suggestions'. Or "
            "keep the line, under 'Change something yourself'.",
            table=_if_many(
                ["Line", "Last day", "Comes back"],
                [[e.line, day(e.last_day), e.after] for e in lines],
            ),
        )
    ]


def _monthly_budget(snapshot: Snapshot, settings: Settings) -> list[Card]:
    limit, cur = settings.shop.monthly_budget, snapshot.account.currency
    possible = snapshot.most_per_month()
    if not limit or possible <= limit * BUDGET_TOLERANCE:
        return []
    live = [c for c in snapshot.campaigns if c.status == "ENABLED" and c.daily_budget]
    return [
        Card(
            level="fix",
            title=f"Your ads may spend {money(round(possible), cur)} a month, more than the "
            f"{money(limit, cur)} you want",
            why="The daily budgets of your campaigns add up to more than your monthly limit.",
            do=f"To stay under it, all daily budgets together may be "
            f"{money(int(limit / DAYS_PER_MONTH), cur)} at most. You can lower one below, under "
            "'Change something yourself'.",
            table=_table(
                ["Campaign", "Budget a day"],
                [[c.name, money(c.daily_budget or 0, cur)] for c in live],
            ),
            words=_words("daily budget"),
        )
    ]


def _fine(
    snapshot: Snapshot, settings: Settings, by_check: dict[str, list[Finding]], writer: _Writer
) -> list[str]:
    """What was checked and is all right. Only things this run really looked at."""
    links, cur = len(snapshot.final_urls()), snapshot.account.currency
    running = any(c.current.clicks for c in snapshot.campaigns)
    limit = settings.shop.monthly_budget
    bad = {f.facts["url"] for f in by_check.get("final_urls", [])}
    rest = links - len(bad)
    which = "The other" if bad else ("The" if rest == 1 else "All")
    works = f"{which} link in your ads works" if rest == 1 else ""
    works = works or f"{which} {rest} links in your ads work"
    counted = [a.name for a in snapshot.conversion_actions or [] if a.primary and a.conversions]
    early = writer.too_early(by_check.get("keywords", []))
    checked: list[tuple[str, bool, str]] = [
        ("", rest > 0, works),
        ("", bool(counted), f"Google Ads counts leads from {quoted(counted)}"),
        ("search_terms", running, "No costly search without a lead"),
        ("keywords", running, "No keyword with many clicks and no lead"),
        ("", bool(early), f"{early} no lead yet, which can still be plain luck"),
        (
            "search_partners",
            any(c.by_network for c in snapshot.campaigns),
            "No money lost on other websites",
        ),
        ("account_changes", True, "No changes by Google's automation in the last 30 days"),
    ]
    fine = [text for check, looked, text in checked if looked and check not in by_check]
    if limit and snapshot.campaigns and not _monthly_budget(snapshot, settings):
        fine.append(f"Your daily budgets fit your limit of {money(limit, cur)} a month")
    return fine


def _missing(snapshot: Snapshot) -> list[str]:
    """What this run couldn't read, apart from whole connections: those are the guide's."""
    names = {topic.name for topic in TOPICS.values()}
    notes = []
    for warning in snapshot.warnings:
        source, _, reason = warning.partition(SKIPPED)
        if source not in names:
            notes.append(f"This time without {source}: {reason}" if reason else warning)
    return notes


# --------------------------------------------------------------- proposals


def _proposals(
    changes: list[Change], snapshot: Snapshot, history: History | None
) -> list[Proposal]:
    """What waits for an answer comes first. Many that one rule stopped share a card."""
    cards: dict[tuple[str, str], Proposal] = {}
    more: Counter[tuple[str, str]] = Counter()
    for number, change in enumerate(changes):
        stopped = change.blocked_reason if change.status == "blocked" else None
        key: tuple[str, str] = (change.action, stopped) if stopped else (str(number), "")
        if key in cards:
            more[key] += 1
            continue
        cards[key] = Proposal(
            **in_words(change, snapshot, history).model_dump(),
            why=change.reason,
            careful=sentence(change.caution or ""),
            stopped=stopped,
            done=change.status in ("applied", "skipped"),
            yours=change.source == "owner",
        )
    for key, others in more.items():
        cards[key].title += f", and {others} more like this"
        cards[key].why = ""  # it was only about the first one
    return sorted(cards.values(), key=lambda p: (p.stopped is not None, p.done))


# ------------------------------------------------------------------ wording


def _link_name(finding: Finding, *, quoted: bool = False) -> str:
    name = finding.facts.get("link_text")
    if not name:
        return "An ad"
    return f"The link '{name}'" if quoted else str(name)


def _problem(problems: list[str]) -> str:
    """'returned 404' → 'The page doesn't exist (404)'."""
    text = ", ".join(problems)
    if "returned 404" in text:
        return "The page doesn't exist (404)"
    if "could not load" in text:
        return "The page doesn't load"
    if "no element with id" in text:
        return "The part of the page it should jump to is missing"
    if "noindex" in text:
        return "The page tells Google to stay away"
    if "not https" in text:
        return "The address isn't secure (no https)"
    return text
