"""End to end: pull → analyze → dry run → apply, against the fake Google, GitHub and website."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ads_agent import pipeline
from ads_agent.analysis.findings import Findings
from ads_agent.changes.models import Change, Plan
from ads_agent.context import AppContext
from ads_agent.errors import ModelUnavailableError, NotConfiguredError
from ads_agent.memory.store import account_time
from ads_agent.snapshot.models import Snapshot
from ads_agent.storage.files import read_json
from ads_agent.storage.workspace import Run
from tests.fakes import (
    QUOTE,
    BusyAgent,
    FakeAnthropic,
    FakeGeminiRunner,
    FakeWorld,
    claude_answer,
    noon,
)


def test_pull_writes_a_snapshot(connected_app: AppContext) -> None:
    run, snapshot = pipeline.pull(connected_app, 28)
    assert run.has(pipeline.SNAPSHOT)
    assert snapshot.account.customer_id == "1234567890"
    assert snapshot.repo_files == ["index.html", "quote/index.html"]
    assert snapshot.search_queries and snapshot.search_queries[0].query == "car wrap denver"
    assert snapshot.campaigns[0].current.clicks == 300
    assert snapshot.campaigns[0].previous.clicks == 250
    assert snapshot.warnings == []


def test_pull_without_google_ads_leaves_no_run(connected_app: AppContext) -> None:
    connected_app.settings.google_ads = None
    with pytest.raises(NotConfiguredError):
        pipeline.pull(connected_app, 28)
    assert connected_app.workspace.list_runs() == []


def test_search_console_outage_is_a_warning(connected_app: AppContext, world: FakeWorld) -> None:
    world.search_console_fails = True
    _, snapshot = pipeline.pull(connected_app, 28)
    assert snapshot.search_queries is None
    assert "Search Console skipped" in snapshot.warnings[0]


def test_analyze_without_model(connected_app: AppContext, fake_claude: FakeAnthropic) -> None:
    run, _ = pipeline.pull(connected_app, 28)
    result = pipeline.analyze(connected_app, run, use_model=False)
    checks = {f.check for f in result.findings.items}
    assert checks == {
        "search_terms",
        "keywords",
        "final_urls",
        "budgets",
        "search_console",
        "search_partners",
        "conversions",
        "quality_scores",
        "business_profile",
    }
    assert result.plan.changes == []
    assert fake_claude.requests == []
    assert run.has(pipeline.REPORT) and run.has(pipeline.PAGE_CHECKS)


def test_full_cycle(
    connected_app: AppContext, world: FakeWorld, fake_claude: FakeAnthropic
) -> None:
    fake_claude.answer = claude_answer
    run, _ = pipeline.pull(connected_app, 28)

    result = pipeline.analyze(connected_app, run)
    assert [(c.id, c.status) for c in result.plan.changes] == [
        ("chg-001", "proposed"),
        ("chg-002", "proposed"),
        ("chg-003", "proposed"),
    ]
    checked = {c["url"] for c in read_json(run.path(pipeline.PAGE_CHECKS))}
    assert QUOTE in checked  # the new URL was checked live before the policy judged it
    assert "Spend held steady" in run.path(pipeline.REPORT).read_text()
    trace = read_json(run.path(pipeline.TRACE))
    assert trace["analyze"]["model_call"]["model"] == "claude-opus-5-5"
    assert "pull_seconds" in trace

    # Dry run: every change validated with Google, nothing changed.
    outcomes = pipeline.apply(
        connected_app, run, change_ids=None, dry_run=True, confirm=lambda c, t: True
    )
    assert [o.status for o in outcomes] == ["validated"] * 3
    assert world.mutations == []

    # Apply: the owner approves two of the three.
    def confirm(change: Change, text: str) -> bool:
        return change.id in {"chg-001", "chg-003"}

    outcomes = pipeline.apply(connected_app, run, change_ids=None, dry_run=False, confirm=confirm)
    assert {o.change_id: o.status for o in outcomes} == {
        "chg-001": "applied",
        "chg-002": "validated",
        "chg-003": "applied",
    }
    assert len(world.mutations) == 2
    assert world.asset_urls["501"] == [QUOTE]
    assert world.keyword_status["101"] == "ENABLED"

    plan = run.load(pipeline.PLAN, Plan)
    assert plan.get("chg-001").status == "applied"  # type: ignore[union-attr]
    events = [e["event"] for e in connected_app.audit.read()]
    assert events.count("applied") == 2 and events.count("verified") == 2

    # Running apply again never sends an applied change twice.
    again = pipeline.apply(
        connected_app, run, change_ids=["chg-001"], dry_run=False, confirm=lambda c, t: True
    )
    assert again[0].message == "already applied in an earlier run"
    assert len(world.mutations) == 2


def test_hand_edited_plan_is_checked_again(connected_app: AppContext, world: FakeWorld) -> None:
    run, _ = pipeline.pull(connected_app, 28)
    pipeline.analyze(connected_app, run, use_model=False)
    plan = run.load(pipeline.PLAN, Plan)
    plan.changes.append(
        Change(
            id="own-1",
            action="set_click_limit",
            source="owner",
            campaign_id="1",
            click_limit=80,
        )
    )
    run.save(pipeline.PLAN, plan)
    run.load(pipeline.FINDINGS, Findings)
    outcomes = pipeline.apply(
        connected_app, run, change_ids=["own-1"], dry_run=False, confirm=lambda c, t: True
    )
    assert outcomes[0].status == "blocked"
    assert "cost more than the budget for a whole day" in outcomes[0].message
    assert world.mutations == []


def add_own_change(app: AppContext, run: Run, **fields: Any) -> None:
    """What an owner can do by hand: write a change into plan.json."""
    plan = run.load(pipeline.PLAN, Plan)
    plan.changes.append(Change(source="owner", **fields))
    run.save(pipeline.PLAN, plan)


PAUSE: dict[str, Any] = {"action": "pause_keyword", "ad_group_id": "11", "criterion_id": "101"}


class TestLookingBack:
    def test_every_run_looks_at_earlier_changes(
        self, connected_app: AppContext, world: FakeWorld
    ) -> None:
        world.owner_changes_the_budget(noon(days_ago=14), 40, 50)
        run, snapshot = pipeline.pull(connected_app, 28)
        history = pipeline.earlier_changes(connected_app, run, snapshot)
        assert history and [r.campaign for r in history.records] == ["Wraps - Search"]
        assert history.records[0].look and history.records[0].look.outcome == "same"
        pipeline.analyze(connected_app, run, use_model=False)
        report = run.path(pipeline.REPORT).read_text()
        assert "## What changed, and did it help?" in report
        assert "Daily budget from $40 to $50 (by hand in Google Ads)" in report
        assert "**No clear difference yet.**" in report

    def test_the_report_says_where_to_wait(
        self, connected_app: AppContext, world: FakeWorld
    ) -> None:
        world.owner_changes_the_budget(noon(days_ago=3), 40, 50)
        run, _ = pipeline.pull(connected_app, 28)
        pipeline.analyze(connected_app, run, use_model=False)
        report = run.path(pipeline.REPORT).read_text()
        assert "**Wait with other changes in 'Wraps - Search' until" in report

    def test_a_run_from_before_this_has_no_history(self, connected_app: AppContext) -> None:
        run, snapshot = pipeline.pull(connected_app, 28)
        run.path(pipeline.CHANGES).unlink()
        assert pipeline.earlier_changes(connected_app, run, snapshot) is None
        result = pipeline.analyze(connected_app, run, use_model=False)
        assert "did it help" not in Path(result.report_path).read_text()

    def test_a_change_made_after_the_report_counts_too(
        self, connected_app: AppContext, world: FakeWorld
    ) -> None:
        """The report knows nothing of it, so Google's list is read again before applying."""
        run, _ = pipeline.pull(connected_app, 28)
        pipeline.analyze(connected_app, run, use_model=False)
        add_own_change(connected_app, run, id="own-1", **PAUSE)
        world.owner_changes_the_budget(noon(days_ago=1), 50, 60)
        cautions = []

        def confirm(change: Change, text: str) -> bool:
            cautions.append(change.caution or "")
            return False

        pipeline.apply(connected_app, run, change_ids=["own-1"], dry_run=False, confirm=confirm)
        assert len(cautions) == 1 and "is still being compared" in cautions[0]
        assert world.mutations == []

    def test_the_reason_is_remembered(self, connected_app: AppContext, world: FakeWorld) -> None:
        run, _ = pipeline.pull(connected_app, 28)
        pipeline.analyze(connected_app, run, use_model=False)
        add_own_change(connected_app, run, id="own-1", reason="It never brought a lead.", **PAUSE)
        dry: dict[str, Any] = {"change_ids": ["own-1"], "confirm": lambda c, t: True}
        pipeline.apply(connected_app, run, dry_run=True, **dry)
        memory = connected_app.memory.load("1234567890")
        assert memory and memory.notes == []  # a dry run changes nothing
        pipeline.apply(connected_app, run, dry_run=False, **dry)
        memory = connected_app.memory.load("1234567890")
        assert memory
        (note,) = memory.notes
        assert (note.kind, note.campaign_id, note.reason) == (
            "keywords",
            "1",
            "It never brought a lead.",
        )
        pipeline.apply(connected_app, run, dry_run=False, **dry)  # already done: no second note
        memory = connected_app.memory.load("1234567890")
        assert memory and len(memory.notes) == 1

    def test_each_change_is_noted_the_moment_it_was_sent(self, connected_app: AppContext) -> None:
        """An owner may think for a while between two answers."""
        run, _ = pipeline.pull(connected_app, 28)
        pipeline.analyze(connected_app, run, use_model=False)
        add_own_change(connected_app, run, id="own-1", **PAUSE)
        add_own_change(connected_app, run, id="own-2", **{**PAUSE, "criterion_id": "102"})
        pipeline.apply(
            connected_app, run, change_ids=None, dry_run=False, confirm=lambda c, t: True
        )
        sent = [c.sent_at for c in run.load(pipeline.PLAN, Plan).changes]
        assert sent[0] and sent[1] and sent[0] < sent[1]
        zone = run.load(pipeline.SNAPSHOT, Snapshot).account.time_zone
        memory = connected_app.memory.load("1234567890")
        assert memory
        assert [n.at for n in memory.notes] == [account_time(zone, at) for at in sent]

    def test_stopping_halfway_keeps_what_was_done(
        self, connected_app: AppContext, world: FakeWorld
    ) -> None:
        run, _ = pipeline.pull(connected_app, 28)
        pipeline.analyze(connected_app, run, use_model=False)
        add_own_change(connected_app, run, id="own-1", **PAUSE)
        add_own_change(connected_app, run, id="own-2", **{**PAUSE, "criterion_id": "102"})

        def confirm(change: Change, text: str) -> bool:
            if change.id == "own-2":
                raise KeyboardInterrupt
            return True

        with pytest.raises(KeyboardInterrupt):
            pipeline.apply(connected_app, run, change_ids=None, dry_run=False, confirm=confirm)
        plan = run.load(pipeline.PLAN, Plan)
        assert {c.id: c.status for c in plan.changes} == {
            "own-1": "applied",
            "own-2": "validated",
        }
        memory = connected_app.memory.load("1234567890")
        assert memory and len(memory.notes) == 1


def test_without_an_answer_there_is_a_report_all_the_same(
    connected_app: AppContext, fake_claude: FakeAnthropic
) -> None:
    ready, busy = connected_app.agent, BusyAgent()
    connected_app.agent = lambda: busy  # type: ignore[method-assign]
    run, _ = pipeline.pull(connected_app, 28)
    heard: list[str] = []
    result = pipeline.analyze(connected_app, run, say=heard.append)
    assert str(result.no_answer) == busy.WHY and result.plan.changes == []
    assert result.findings.items
    assert f"without suggestions. {busy.WHY}" in run.path(pipeline.REPORT).read_text()
    assert read_json(run.path(pipeline.TRACE))["analyze"]["no_answer"] == busy.WHY
    assert heard == ["Too many people are using Claude right now. Asking again in 30 seconds", ""]

    # Asked again about the same report, now with an answer.
    connected_app.agent = ready  # type: ignore[method-assign]
    fake_claude.answer = claude_answer
    result = pipeline.analyze(connected_app, run)
    assert len(result.plan.changes) == 3 and result.no_answer is None

    # Once more, and nobody answers: the suggestions that are there stay.
    connected_app.agent = lambda: busy  # type: ignore[method-assign]
    with pytest.raises(ModelUnavailableError):
        pipeline.analyze(connected_app, run)
    assert len(run.load(pipeline.PLAN, Plan).changes) == 3


def test_gemini_agent_feeds_the_same_shared_steps(connected_app: AppContext) -> None:
    """Switching the provider changes only the review; facts, policy and plan are shared."""
    gemini = pytest.importorskip("ads_agent.agents.gemini.agent")
    from ads_agent.agents.gemini import GeminiSettings

    connected_app.settings.agent.provider = "gemini"
    connected_app.agent = lambda: gemini.GeminiReviewAgent(  # type: ignore[method-assign]
        GeminiSettings(), "g-test", runner_factory=lambda a: FakeGeminiRunner(a, claude_answer)
    )
    run, _ = pipeline.pull(connected_app, 28)
    result = pipeline.analyze(connected_app, run)
    assert [(c.id, c.status) for c in result.plan.changes] == [
        ("chg-001", "proposed"),
        ("chg-002", "proposed"),
        ("chg-003", "proposed"),
    ]
    call = read_json(run.path(pipeline.TRACE))["analyze"]["model_call"]
    assert (call["provider"], call["model"]) == ("gemini", "gemini-3.8-flash")
