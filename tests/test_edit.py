"""``ads-agent edit``: the owner changes something, one question at a time."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from typer.testing import CliRunner

from ads_agent import cli, pipeline
from ads_agent.changes.models import Change, Plan
from ads_agent.context import AppContext
from ads_agent.edit import Editor
from ads_agent.memory.endings import Ending
from ads_agent.memory.store import Memory, account_time
from ads_agent.report.in_words import InWords
from ads_agent.report.plain import PlainReport
from ads_agent.snapshot.models import CampaignRef, Snapshot
from ads_agent.web.session import Session
from tests.fakes import FakeAds, FakeWorld, ScriptedPrompter
from tests.test_owner_changes import FIRST, NEW, OLD, TODAY, ad, ctx, ending, row, shop

CUSTOMER_ID = "1234567890"
FREE_QUOTE = "Free Quote In A Day"
OFFER = "Holiday: 10% Off"


@pytest.fixture
def shop_app(connected_app: AppContext, monkeypatch: pytest.MonkeyPatch) -> AppContext:
    """A shop with one report, made without a model."""
    monkeypatch.setattr(cli, "context", lambda: connected_app)
    run, _ = pipeline.pull(connected_app, 28)
    pipeline.analyze(connected_app, run, use_model=False)
    return connected_app


def edit(*answers: object) -> str:
    """What the owner types, line by line, and what the terminal shows."""
    typed = "".join(f"{answer}\n" for answer in answers)
    result = CliRunner().invoke(cli.app, ["edit"], input=typed, env={"COLUMNS": "300"})
    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


def plan_of(app: AppContext) -> Plan:
    return app.workspace.get_run().load(pipeline.PLAN, Plan)


def memory_of(app: AppContext) -> Memory:
    memory = app.memory.load(CUSTOMER_ID)
    assert memory
    return memory


def page(app: AppContext) -> PlainReport:
    session = Session(app)
    newest: str = session.state()["report"]
    return session.report(newest)


def yesterday() -> dt.date:
    return account_time("America/Chicago").date() - dt.timedelta(days=1)


LIMIT, BUDGET, LINE = 1, 2, 3  # the first question
THIRD, WRITE, UNTIL, FOR_GOOD = 3, 1, 2, 3  # which line, and what to do with it


class TestInTheTerminal:
    def test_a_report_comes_first(
        self, connected_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cli, "context", lambda: connected_app)
        result = CliRunner().invoke(cli.app, ["edit"])
        assert result.exit_code == 1 and "Make a first report" in result.output
        assert "ads-agent start" in result.output  # the page connects first, if needed

    def test_a_click_price_limit(self, shop_app: AppContext, world: FakeWorld) -> None:
        said = edit(LIMIT, "abc", 60, 6.5, "The last leads were too expensive.", "y")
        assert "Wraps - Search: at most $8 now, a click cost $4.67 on average" in said
        assert "Please write an amount, like 6 or 6.50." in said
        assert "One click could then cost more than the budget for a whole day." in said
        assert "Pay at most $6.50 instead of $8 for one click in 'Wraps - Search'" in said
        assert "Done. It is in your ads now." in said
        assert "()" not in said and "?:" not in said
        assert world.click_limit == 6.5 and len(world.mutations) == 1
        (own,) = plan_of(shop_app).changes
        assert (own.id, own.status, own.source) == ("own-1", "applied", "owner")
        (note,) = memory_of(shop_app).notes
        assert (note.kind, note.campaign_id) == ("price", "1")
        assert note.reason == "The last leads were too expensive."
        (shown,) = page(shop_app).proposals
        assert shown.done and shown.yours and shown.why == note.reason

    def test_the_numbers_go_on(self, shop_app: AppContext, world: FakeWorld) -> None:
        edit(LIMIT, 7, "", "y")
        edit(LIMIT, 6, "", "y")
        assert [c.id for c in plan_of(shop_app).changes] == ["own-1", "own-2"]
        assert world.click_limit == 6

    @pytest.mark.parametrize(
        ("again", "budget", "said"),
        [("7", 50, "That is not the same amount. Nothing changed."), ("70", 70, "Done.")],
    )
    def test_a_lot_more_money(
        self, shop_app: AppContext, world: FakeWorld, again: str, budget: float, said: str
    ) -> None:
        output = edit(BUDGET, 70, "", "y", again)
        assert "Careful: That is 40% more than now." in output and said in output
        assert world.budget == budget

    @pytest.mark.parametrize("answers", [(LIMIT, 6, "", "n"), (BUDGET, 70, "", "y", "oops")])
    def test_a_no_leaves_no_trace(
        self, shop_app: AppContext, world: FakeWorld, answers: tuple[object, ...]
    ) -> None:
        assert "Nothing changed." in edit(*answers)
        assert world.mutations == [] and plan_of(shop_app).changes == []
        assert memory_of(shop_app).notes == []

    def test_what_is_live_counts_not_the_report(
        self, shop_app: AppContext, world: FakeWorld
    ) -> None:
        world.budget = 80  # raised by hand since the report
        said = edit(BUDGET, 75, "", "y")
        assert "$80 a day now" in said and "Careful" not in said
        assert "Lower the daily budget of 'Wraps - Search' from $80 to $75" in said
        assert "It is like that already, so nothing changed." in edit(BUDGET, 75, "")

    def test_a_line_until_a_day_and_back(self, shop_app: AppContext, world: FakeWorld) -> None:
        said = edit(LINE, THIRD, WRITE, "x" * 31, "Call Now!!", OFFER, "someday", "Jan 31", "", "y")
        assert "31 characters, 1 too many for a headline." in said
        assert "Google doesn't allow the same sign twice in a row." in said
        assert "Please write the day like" in said
        assert "Done. It is in your ads now. The first report after Jan 31 asks you to put" in said
        headlines = [line["text"] for line in world.ad_lines["headlines"]]
        assert headlines == [FIRST, "Color Or Clear", OFFER]
        assert page(shop_app).until == [
            f"'{OFFER}' shows until Jan 31. The first report after that asks you to put "
            f"'{FREE_QUOTE}' back."
        ]

        over = Ending(ad_id="601", line=OFFER, after=FREE_QUOTE, last_day=yesterday())
        shop_app.memory.note(CUSTOMER_ID, [], [over])  # weeks later
        run, _ = pipeline.pull(shop_app, 28)
        pipeline.analyze(shop_app, run, use_model=False)
        session = Session(shop_app)
        report = session.report(run.id)
        assert report.until == []
        assert report.cards[0].title == f"Your ads still say '{OFFER}'"
        assert [p.title for p in report.proposals] == [
            f"Put '{FREE_QUOTE}' back into the ad of 'Wraps'"
        ]
        result = CliRunner().invoke(cli.app, ["apply", "--run", run.id], input="y\n")
        assert result.exit_code == 0 and "applied" in result.output, result.output
        assert world.ad_lines["headlines"][2]["text"] == FREE_QUOTE
        assert memory_of(shop_app).endings == []
        report = session.report(run.id)  # the same report, a moment later
        assert not [c for c in report.cards if "still say" in c.title]
        assert [p.done for p in report.proposals] == [True]

    def test_a_line_that_is_there_gets_a_last_day(
        self, shop_app: AppContext, world: FakeWorld
    ) -> None:
        said = edit(LINE, THIRD, UNTIL, "2020-01-01", "Jan 2", FREE_QUOTE, FIRST, "Color Change")
        assert "That day is over already." in said
        assert f"The ad already has the line '{FREE_QUOTE}'." in said
        assert "Saved, and nothing changed in your ads." in said
        assert world.mutations == [] and plan_of(shop_app).changes == []
        (kept,) = memory_of(shop_app).endings
        assert (kept.line, kept.after, kept.last_day.month) == (FREE_QUOTE, "Color Change", 1)
        # Only another day: Enter keeps the text that comes back.
        assert "(until Jan 2, then 'Color Change')" in edit(LINE, THIRD, UNTIL, "Jan 9", "")
        (kept,) = memory_of(shop_app).endings
        assert (kept.after, kept.last_day.day) == ("Color Change", 9)
        report = shop_app.workspace.get_run().path(pipeline.REPORT)
        pipeline.analyze(shop_app, shop_app.workspace.get_run(), use_model=False)
        assert f"\n'{FREE_QUOTE}' shows until Jan 9." in report.read_text()

    @pytest.mark.parametrize(
        ("answers", "said", "left"),
        [
            ((UNTIL, "Jan 9", ""), "The first report after Jan 9 asks you", 1),
            ((FOR_GOOD,), f"'{FREE_QUOTE}' stays for good.", 0),
        ],
    )
    def test_the_owner_keeps_a_line_that_is_over(
        self,
        shop_app: AppContext,
        world: FakeWorld,
        answers: tuple[object, ...],
        said: str,
        left: int,
    ) -> None:
        """Then the way back no longer waits in the report."""
        over = Ending(ad_id="601", line=FREE_QUOTE, after="Free Quote", last_day=yesterday())
        shop_app.memory.note(CUSTOMER_ID, [], [over])
        pipeline.analyze(shop_app, shop_app.workspace.get_run(), use_model=False)
        assert [p.title for p in page(shop_app).proposals] == [
            "Put 'Free Quote' back into the ad of 'Wraps'"
        ]
        assert said in edit(LINE, THIRD, *answers)
        shown = page(shop_app)
        assert shown.proposals == [] and not [c for c in shown.cards if "still say" in c.title]
        assert len(memory_of(shop_app).endings) == left and world.mutations == []

    def test_a_line_that_ended_since_the_report(
        self, shop_app: AppContext, world: FakeWorld
    ) -> None:
        over = Ending(ad_id="601", line=FREE_QUOTE, after="Free Quote", last_day=yesterday())
        shop_app.memory.note(CUSTOMER_ID, [], [over])
        asked = []

        def confirm(change: Change, words: InWords) -> bool:
            asked.append(words.title)
            return True

        run = shop_app.workspace.get_run()
        send: dict[str, Any] = {"change_ids": None, "dry_run": False, "confirm": confirm}
        assert [o.status for o in pipeline.apply(shop_app, run, **send)] == ["applied"]
        assert asked == ["Put 'Free Quote' back into the ad of 'Wraps'"]
        assert world.ad_lines["headlines"][2] == {"text": "Free Quote"}
        assert pipeline.apply(shop_app, run, **send) == []  # nothing left to do

    def test_own_changes_stay_when_the_model_is_asked(
        self, shop_app: AppContext, world: FakeWorld
    ) -> None:
        edit(LIMIT, 7, "", "y")
        over = Ending(ad_id="601", line=FREE_QUOTE, after="Free Quote", last_day=yesterday())
        shop_app.memory.note(CUSTOMER_ID, [], [over])
        run = shop_app.workspace.get_run()
        for _ in range(2):  # and nothing doubles
            plan = pipeline.analyze(shop_app, run, use_model=False).plan
            assert [(c.id, c.status) for c in plan.changes] == [
                ("own-1", "applied"),
                ("back-1", "proposed"),
            ]


class TestQuestions:
    """A bigger account: two campaigns, a test, and the same line in several ads."""

    def run(
        self,
        app: AppContext,
        monkeypatch: pytest.MonkeyPatch,
        snapshot: Snapshot,
        answers: dict[str, Any],
        *,
        test: bool = False,
        yes: bool = True,
    ) -> tuple[ScriptedPrompter, list[Change]]:
        where = ctx(snapshot, test=test)
        run = app.workspace.get_run()
        ads = FakeAds([row(one) for one in snapshot.ad_urls])
        live = pipeline.Live(run, run.load(pipeline.PLAN, Plan), where, ads)  # type: ignore[arg-type]
        monkeypatch.setattr(pipeline, "go_live", lambda *_: live)
        asked: list[Change] = []

        def confirm(change: Change, _: InWords) -> bool:
            asked.append(change)
            return yes

        prompter = ScriptedPrompter({"Why?": "", **answers})
        Editor(app, prompter, confirm).run()
        return prompter, asked

    def test_what_can_be_chosen(
        self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other half of a test follows the original, and paused ones come last."""
        snapshot = shop()
        first, second = snapshot.campaigns
        trial = first.model_copy(update={"id": "3", "name": "Wraps test"})
        paused = first.model_copy(update={"id": "4", "name": "Old", "status": "PAUSED"})
        protected = first.model_copy(update={"id": "5", "name": "Hands off"})
        snapshot.campaigns = [paused, trial, protected, first, second]
        snapshot.every_campaign = [CampaignRef(id="3", name="Wraps test", base_id="1")]
        shop_app.settings.rules.protected_campaign_ids = ["5"]
        prompter, asked = self.run(
            shop_app,
            monkeypatch,
            snapshot,
            {"What do you want": 0, "which campaign": 1, "new limit": "5"},
        )
        names = [option.split(":")[0] for option in prompter.offered["In which campaign?"]]
        assert names == ["Wraps - Search", "PPF", "Old (paused)"]
        assert [(c.campaign_id, c.click_limit) for c in asked] == [("2", 5)]

    def test_both_halves_of_a_test_are_noted(
        self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Google lists the change once for each half, and both are the owner's."""

        class Limits(FakeAds):
            def search(self, query: str) -> list[dict[str, Any]]:
                micros = "7000000" if self.applied else "8000000"
                return [{"campaign": {"targetSpend": {"cpcBidCeilingMicros": micros}}}] * 2

        snapshot = shop()
        snapshot.every_campaign = [CampaignRef(id="2", name="PPF", base_id="1")]
        run = shop_app.workspace.get_run()
        plan = run.load(pipeline.PLAN, Plan)
        live = pipeline.Live(run, plan, ctx(snapshot, test=True), Limits())  # type: ignore[arg-type]
        monkeypatch.setattr(pipeline, "go_live", lambda *_: live)
        answers = {"What do you want": 0, "new limit": "7", "Why?": "Fewer dear clicks."}
        prompter = ScriptedPrompter(answers)
        Editor(shop_app, prompter, lambda *_: True).run()
        assert "Which campaign?" not in prompter.asked  # there is only one to choose
        assert [(n.campaign_id, n.kind, n.reason) for n in memory_of(shop_app).notes] == [
            ("1", "price", "Fewer dear clicks."),
            ("2", "price", "Fewer dear clicks."),
        ]

    def test_no_campaign_has_such_a_limit(
        self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        snapshot = shop()
        for campaign in snapshot.campaigns:
            campaign.bidding_strategy = "MAXIMIZE_CONVERSIONS"
        prompter, asked = self.run(shop_app, monkeypatch, snapshot, {"What do you want": 0})
        assert "'Maximize clicks'" in prompter.said[-1] and asked == []
        snapshot.campaigns, snapshot.ad_urls = [], []
        for number, words in enumerate(["is no campaign", "is no campaign with", "is no ad"]):
            prompter, _ = self.run(shop_app, monkeypatch, snapshot, {"What do you want": number})
            assert words in prompter.said[-1]

    def test_the_same_line_in_other_ads(
        self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other = ad("602", campaign="2", ad_group="PPF", status="PAUSED")
        snapshot = shop(other, ad(), ad("603", offer="Another line"))
        answers = {
            "What do you want to change": 2,
            "Which ad": 0,
            "Which line": 1,
            "What do you want to do": 0,
            "1 other ad in 'PPF' also says it": True,
            "new text": NEW,
            "last day": "Jan 9",
        }
        prompter, asked = self.run(shop_app, monkeypatch, snapshot, answers)
        assert prompter.offered["Which ad?"] == [
            f"Wraps: {FIRST} | {OLD}",
            f"Wraps: {FIRST} | Another line",
            f"PPF (paused): {FIRST} | {OLD}",
        ]
        assert [(c.id, c.ad_id, c.end_date) for c in asked] == [
            ("own-1", "601", "2027-01-09"),
            ("own-2", "602", "2027-01-09"),
        ]

    def test_only_this_ad(self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
        answers = {
            "What do you want to change": 2,
            "Which ad": 0,
            "Which line": 1,
            "What do you want to do": 0,
            "also says it": False,
            "new text": NEW,
            "last day": "",
        }
        snapshot = shop(ad(), ad("602", ad_group="PPF"))
        prompter, asked = self.run(shop_app, monkeypatch, snapshot, answers, yes=False)
        assert [(c.ad_id, c.end_date) for c in asked] == [("601", None)]
        assert prompter.said[-1] == "Nothing changed."

    def test_a_last_day_for_every_copy(
        self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other ads that say it, and the copy in the test."""
        snapshot = shop(
            ad(offer=NEW), ad("701", campaign="2", offer=NEW), ad("602", ad_group="Tint", offer=NEW)
        )
        snapshot.every_campaign = [CampaignRef(id="2", name="PPF", base_id="1")]
        answers = {
            "What do you want to change": 2,
            "Which ad": 0,
            "Which line": 1,
            "What do you want to do": 1,
            "also says it": True,
            "last day": "Dec 24",
            "text after": OLD,
        }
        _, asked = self.run(shop_app, monkeypatch, snapshot, answers, test=True)
        assert asked == []
        assert memory_of(shop_app).endings == [
            ending(ad_id, days=22) for ad_id in ("601", "602", "701")
        ]

    def test_an_offer_after_an_offer(
        self, shop_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It leads back to the line from before both offers, and says so."""
        snapshot = shop(ad(offer=NEW))
        where = ctx(snapshot)
        assert where.history and where.today == TODAY
        where.history.endings = [ending(days=3)]
        run = shop_app.workspace.get_run()

        class Changed(FakeAds):
            def search(self, query: str) -> list[dict[str, Any]]:
                offer = "New Year: Free Tint" if self.applied else NEW
                return [row(ad(offer=offer))]

        plan = run.load(pipeline.PLAN, Plan)
        live = pipeline.Live(run, plan, where, Changed())  # type: ignore[arg-type]
        monkeypatch.setattr(pipeline, "go_live", lambda *_: live)
        prompter = ScriptedPrompter(
            {
                "What do you want to change": 2,
                "Which line": 1,
                "What do you want to do": 0,
                "new text": "New Year: Free Tint",
                "last day": "Jan 31",
                "Why?": "",
            }
        )
        Editor(shop_app, prompter, lambda *_: True).run()
        assert prompter.offered["Which line?"][1] == f"{NEW} (until Dec 5, then '{OLD}')"
        assert f"asks you to put '{OLD}' in its place" in prompter.said[-1]
        assert memory_of(shop_app).endings == [
            Ending(
                ad_id="601",
                line="New Year: Free Tint",
                after=OLD,
                last_day=dt.date(2027, 1, 31),
            )
        ]
