"""``ads-agent edit``: the owner changes something, one question at a time.

It shows what is live right now, asks in plain words and checks each answer with the rules that
every change has to pass. Nothing is sent before the last question, which says what will happen.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import TypeVar

from rich.markup import escape

from ads_agent import pipeline
from ads_agent.changes.actions.change_ad_text import copies_in_test, limit_for, text_problem
from ads_agent.changes.actions.set_campaign_budget import sharing
from ads_agent.changes.actions.set_click_limit import no_limit_here
from ads_agent.changes.executor import Outcome
from ads_agent.changes.models import Change, NewLine, next_id
from ads_agent.changes.policy import review
from ads_agent.changes.put_back import endings_of
from ads_agent.command import command
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError
from ads_agent.memory.endings import Ending, find
from ads_agent.pipeline import Confirm
from ads_agent.report.wording import a_day, amount, dates, day, many, money, quoted, sentence
from ads_agent.setup.prompter import Prompter
from ads_agent.snapshot.models import AdLine, AdUrl, Campaign

T = TypeVar("T")

PLACES = {
    "HEADLINE_1": "always first",
    "HEADLINE_2": "always second",
    "HEADLINE_3": "always third",
    "DESCRIPTION_1": "always first",
    "DESCRIPTION_2": "always second",
}


class Editor:
    def __init__(self, app: AppContext, prompter: Prompter, confirm: Confirm) -> None:
        self.app = app
        self.prompter = prompter
        self.confirm = confirm

    def run(self) -> None:
        runs = [run for run in self.app.workspace.list_runs() if run.has(pipeline.PLAN)]
        if not runs:
            raise AdsAgentError(
                "Make a first report, so Ads Agent knows your ads.", command="start"
            )
        self.live = pipeline.go_live(self.app, runs[-1])
        self.snapshot, self.history = self.live.ctx.snapshot, self.live.history
        self.prompter.say(
            "This is what is live in your Google Ads right now. Nothing changes before you say "
            "yes at the end."
        )
        what = self.prompter.choose(
            "What do you want to change?",
            [
                "The most one click may cost",
                "A daily budget",
                "A line of text in an ad, for good or until a day",
            ],
        )
        changes = (self._click_limit, self._budget, self._line)[what]()
        if not changes:
            return
        why = self.prompter.ask("Why? You will see it next to the result (Enter skips)", default="")
        for change in changes:
            change.reason = why
            self._tell(change, pipeline.make(self.app, self.live, change, self.confirm))

    # --------------------------------------------------------------- money

    def _click_limit(self) -> list[Change]:
        campaigns = self._campaigns()
        fitting = [c for c in campaigns if no_limit_here(c) is None]
        if not fitting:
            reason = no_limit_here(campaigns[0]) if campaigns else "there is no campaign"
            self.prompter.say(sentence(reason or ""))
            return []

        period = self.snapshot.current
        when = dates(period.start, period.end)

        def now(campaign: Campaign) -> str:
            limit, price = campaign.click_limit, campaign.click_price
            most = f"at most {self._cash(limit)} now" if limit else "no limit now"
            return most + (
                f", a click cost {self._cash(price)} on average ({when})" if price else ""
            )

        campaign = self._pick("In which campaign?", fitting, lambda c: f"{self._name(c)}: {now(c)}")
        return [
            self._ask(
                "The new limit for one click, like 6 or 6.50",
                lambda text: self._change(
                    "set_click_limit", campaign_id=campaign.id, click_limit=_money(text)
                ),
            )
        ]

    def _budget(self) -> list[Change]:
        fitting = [c for c in self._campaigns() if c.budget_id and c.daily_budget]
        if not fitting:
            self.prompter.say("There is no campaign with a daily budget.")
            return []

        def now(campaign: Campaign) -> str:
            others = [c.name for c in sharing(campaign, self.snapshot)]
            shared = f", together with {quoted(others)}" if others else ""
            return f"{self._name(campaign)}: {self._cash(campaign.daily_budget)} a day now{shared}"

        campaign = self._pick("Which campaign?", fitting, now)
        return [
            self._ask(
                "The new budget for an average day, like 40",
                lambda text: self._change(
                    "set_campaign_budget", campaign_id=campaign.id, daily_budget=_money(text)
                ),
            )
        ]

    # ---------------------------------------------------------- a line of text

    def _line(self) -> list[Change]:
        ads = self._ads()
        if not ads:
            self.prompter.say("There is no ad whose text can be changed.")
            return []
        ad = self._pick("Which ad?", ads, self._ad_name)
        line = self._pick(
            "Which line?", [*ad.headlines, *ad.descriptions], lambda one: self._line_name(ad, one)
        ).text
        options = ["Write something else there", "Keep it, but only until a day"]
        if find(self.history.endings, ad.ad_id, line):
            options.append("Keep it for good")
        what = self.prompter.choose("What do you want to do with it?", options)
        same = [other for other in ads if other.ad_id != ad.ad_id and line in other.texts]
        if same:
            where = quoted(dict.fromkeys(other.ad_group for other in same))
            say = "says" if len(same) == 1 else "say"
            question = f"{many(len(same), 'other ad')} in {where} also {say} it. The same there?"
            same = same if self.prompter.confirm(question) else []
        if what:
            (self._only_until if what == 1 else self._for_good)([ad, *same], line)
            return []
        first = self._ask(
            f"The new text, at most {limit_for(ad, line)} characters",
            lambda text: self._change(
                "change_ad_text", ad_id=ad.ad_id, lines=[NewLine(old=line, new=text)]
            ),
        )
        last_day = self._day("The last day it shows, like Jan 31 (Enter: no last day)")
        first.end_date = last_day.isoformat() if last_day else None
        others = [first.model_copy(update={"ad_id": other.ad_id}) for other in same]
        for number, other in enumerate(others, start=1):
            other.id = next_id("own", [*self.live.plan.changes, first, *others[: number - 1]])
        return [first, *others]

    def _only_until(self, ads: list[AdUrl], line: str) -> None:
        """Nothing is sent: only the last day and the text after it are remembered."""
        last_day = self._day("The last day it shows, like Jan 31", needed=True)
        assert last_day
        most = limit_for(ads[0], line)
        known = find(self.history.endings, ads[0].ad_id, line)  # then only the day is new
        while True:
            after = self.prompter.ask(
                f"The text after that day, at most {most} characters",
                default=known.after if known else None,
            )
            back = [NewLine(old=line, new=after)]
            problem = next(filter(None, (text_problem(ad, back) for ad in ads)), None)
            if not problem:
                break
            self.prompter.say(escape(sentence(problem)))
        endings = [
            Ending(ad_id=ad.ad_id, line=line, after=after, last_day=last_day)
            for ad in self._with_copies(ads, line)
        ]
        pipeline.set_last_days(self.app, self.live, endings)
        self.prompter.say(
            f"Saved, and nothing changed in your ads. {self._reminder(last_day, after)}"
        )

    def _for_good(self, ads: list[AdUrl], line: str) -> None:
        """Nothing is sent: the last day is forgotten."""
        gone = [(ad.ad_id, line) for ad in self._with_copies(ads, line)]
        pipeline.set_last_days(self.app, self.live, gone=gone)
        self.prompter.say(
            f"Saved, and nothing changed in your ads. '{escape(line)}' stays for good."
        )

    def _with_copies(self, ads: list[AdUrl], line: str) -> list[AdUrl]:
        """The copies of these ads in a running test always get the same."""
        here = [NewLine(old=line, new=line)]
        copies = [copies_in_test(ad, here, self.snapshot, self.history) for ad in ads]
        return [*ads, *(copy for found in copies for copy in found)]

    # -------------------------------------------------------------- helpers

    def _change(self, action: str, **fields: object) -> Change:
        number = next_id("own", self.live.plan.changes)
        return Change.model_validate({"id": number, "action": action, "source": "owner", **fields})

    def _ask(self, question: str, make: Callable[[str], Change]) -> Change:
        """Until an answer passes the rules, so nobody has to start again."""
        while True:
            try:
                change = make(self.prompter.ask(question))
                problem = review(change, self.live.ctx, self.live.plan.customer_id)
            except ValueError as wrong:
                problem = str(wrong)
            if problem is None:
                return change
            self.prompter.say(escape(sentence(problem)))

    def _day(self, question: str, *, needed: bool = False) -> dt.date | None:
        today = self.live.ctx.today
        while True:
            typed = self.prompter.ask(question, default=None if needed else "")
            if not typed and not needed:
                return None
            try:
                found = a_day(typed, today)
            except ValueError as wrong:
                self.prompter.say(str(wrong))
                continue
            if found >= today:
                return found
            self.prompter.say("That day is over already.")

    def _pick(self, question: str, options: list[T], name: Callable[[T], str]) -> T:
        if len(options) == 1:
            self.prompter.say(escape(name(options[0])))
            return options[0]
        return options[self.prompter.choose(question, [name(option) for option in options])]

    def _campaigns(self) -> list[Campaign]:
        """Running ones first. The other half of a test always gets the same as the original."""
        left_out = {c.id for c in self.snapshot.every_campaign if c.base_id}
        left_out |= set(self.app.settings.rules.protected_campaign_ids)
        found = [c for c in self.snapshot.campaigns if c.id not in left_out]
        return sorted(found, key=lambda c: c.status != "ENABLED")

    def _ads(self) -> list[AdUrl]:
        """The ones people see first."""
        campaigns = {c.id for c in self._campaigns()}
        found = [a for a in self.snapshot.ads() if a.headlines and a.campaign_id in campaigns]
        return sorted(found, key=lambda ad: not self.snapshot.is_on(ad))

    def _name(self, campaign: Campaign) -> str:
        return campaign.name + ("" if campaign.status == "ENABLED" else " (paused)")

    def _ad_name(self, ad: AdUrl) -> str:
        first = " | ".join(line.text for line in ad.headlines[:2])
        return f"{ad.ad_group}{'' if self.snapshot.is_on(ad) else ' (paused)'}: {first}"

    def _line_name(self, ad: AdUrl, line: AdLine) -> str:
        where = f" ({PLACES[line.pin]})" if line.pin in PLACES else ""
        ending = find(self.history.endings, ad.ad_id, line.text)
        until = f" (until {day(ending.last_day)}, then '{ending.after}')" if ending else ""
        return f"{line.text}{where}{until}"

    def _cash(self, value: float | None) -> str:
        return money(value or 0, self.snapshot.account.currency)

    def _reminder(self, last_day: dt.date, after: str) -> str:
        return (
            f"The first report after {day(last_day)} asks you to put '{escape(after)}' in its "
            "place. "
            f"Make one then: {command('start')}"
        )

    def _tell(self, change: Change, outcome: Outcome) -> None:
        if outcome.status == "applied":
            text = "[green]Done.[/green] It is in your ads now."
            if ends := endings_of(change, self.history):
                text += f" {self._reminder(ends[0].last_day, ends[0].after)}"
            else:
                text += " The next reports show if it helped."
        else:
            text = {
                "validated": "Nothing changed.",
                "skipped": "It is like that already, so nothing changed.",
                "blocked": f"Not possible: {escape(sentence(outcome.message))}",
            }.get(outcome.status, f"[red]That didn't work:[/red] {escape(outcome.message)}")
        self.prompter.say(text)


def _money(text: str) -> float:
    try:
        value = amount(text)
    except ValueError:
        value = None
    if value is None:
        raise ValueError("Please write an amount, like 6 or 6.50")
    return value
