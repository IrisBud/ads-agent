"""The run, step by step. The CLI calls these; each step reads and writes the run folder.

pull     → snapshot.json, changes.json          (code: read the accounts, look at every
                                                 earlier change again)
analyze  → page_checks.json, findings.json,     (code: checks)
           plan.json, report.md, trace.json     (agent: summary + proposals; code: policy)
apply    → plan.json updated, audit.jsonl       (code: read the settings again, dry run,
                                                 owner's OK, apply, read back)

``find_keywords`` stands apart: it reads what people search and writes a list. It changes nothing.

``apply`` sends changes that are in the plan. ``make`` sends one the owner just described
(``ads-agent edit``); both go through the same rules and the same steps.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from pydantic import TypeAdapter

from ads_agent.agents.base import Say, silent
from ads_agent.analysis.checks import CheckInputs, run_all
from ads_agent.analysis.findings import Findings
from ads_agent.analysis.keyword_list import KeywordList, make_list, read_planner
from ads_agent.analysis.summary import summarize
from ads_agent.changes.actions import ACTIONS, PolicyContext, page_urls
from ads_agent.changes.executor import Executor, Outcome
from ads_agent.changes.models import Change, Plan
from ads_agent.changes.policy import review_all
from ads_agent.changes.put_back import endings_of, replaced, with_put_back
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, NotConfiguredError
from ads_agent.llm.planner import make_plan, plan_without_model
from ads_agent.memory.endings import Ending
from ads_agent.memory.history import History
from ads_agent.memory.store import Note, account_time
from ads_agent.report.in_words import InWords, in_words
from ads_agent.report.keywords import as_file
from ads_agent.report.markdown import render
from ads_agent.site.page_check import PageCheck, check_url, check_urls
from ads_agent.snapshot.collector import collect, collect_searches, read_again
from ads_agent.snapshot.models import Snapshot
from ads_agent.storage.files import read_json, write_text
from ads_agent.storage.workspace import Run

SNAPSHOT = "snapshot.json"
CHANGES = "changes.json"
PAGE_CHECKS = "page_checks.json"
FINDINGS = "findings.json"
PLAN = "plan.json"
REPORT = "report.md"
TRACE = "trace.json"
T = TypeVar("T")

Confirm = Callable[[Change, InWords], bool]


@dataclass
class AnalyzeResult:
    findings: Findings
    plan: Plan
    report_path: str
    trace: dict[str, Any]
    no_answer: AdsAgentError | None = None
    """Why the model was asked and suggested nothing. The report is there all the same."""


def _if_open(connect: Callable[[], T | None], name: str, without: list[str]) -> T | None:
    """One connection that doesn't open never stops the others: it is noted in ``without``."""
    try:
        return connect()
    except NotConfiguredError as problem:
        without.append(f"{name} skipped: {problem}")
        return None


def pull(app: AppContext, days: int) -> tuple[Run, Snapshot]:
    started = time.monotonic()
    ads = app.google_ads()  # the only one a report can't do without
    without: list[str] = []
    search_console = _if_open(app.search_console, "Search Console", without)
    business_profile = _if_open(app.business_profile, "Business Profile", without)
    github = _if_open(app.github, "Website code", without)
    website_folder = app.website_folder()
    run = app.workspace.create_run()
    settings = app.settings
    snapshot = collect(
        run.id,
        ads,
        days=days,
        search_console=search_console,
        site_url=settings.search_console.site_url if settings.search_console else None,
        business_profile=business_profile,
        location=settings.business_profile.location if settings.business_profile else None,
        website_folder=website_folder,
        github=github,
        repo=settings.github.repo if settings.github else None,
        branch=settings.github.branch if settings.github else None,
        without=without,
    )
    run.save(SNAPSHOT, snapshot)
    run.save(CHANGES, app.memory.update(snapshot))
    run.save(TRACE, {"pull_seconds": round(time.monotonic() - started, 2)})
    return run, snapshot


@dataclass
class FoundKeywords:
    keywords: KeywordList
    currency: str
    path: Path


def find_keywords(app: AppContext, planner: Path | None = None, town: str = "") -> FoundKeywords:
    """What people search, by service, and which of it has no keyword yet. Read-only."""
    settings = app.settings
    if not (settings.google_ads or settings.search_console or settings.business_profile):
        raise AdsAgentError("No Google account is connected yet.", command="setup --only google")
    volumes = read_planner(planner) if planner else None  # a wrong file fails before the reading
    profile = settings.business_profile
    without: list[str] = []
    ads = _if_open(app.google_ads, "Google Ads", without) if settings.google_ads else None
    searches = collect_searches(
        ads,
        _if_open(app.search_console, "Search Console", without),
        settings.search_console.site_url if settings.search_console else None,
        _if_open(app.business_profile, "Business Profile", without),
        profile.location if profile else None,
        title=profile.title if profile else "",
        without=without,
    )
    found = make_list(searches, settings.shop.services, town, volumes)
    path = app.paths.keywords / f"{dt.date.today()}.md"
    write_text(path, as_file(found, searches.currency))
    return FoundKeywords(found, searches.currency, path)


def analyze(
    app: AppContext, run: Run, *, use_model: bool = True, say: Say = silent
) -> AnalyzeResult:
    """The checks, the model's suggestions, the report. ``say`` hears what the model waits for."""
    snapshot = run.load(SNAPSHOT, Snapshot)
    checks = check_urls(snapshot.checked_urls(), app.http)
    findings = Findings(
        run_id=run.id,
        items=run_all(CheckInputs(snapshot=snapshot, rules=app.settings.rules, page_checks=checks)),
    )
    run.save(FINDINGS, findings)

    ctx = PolicyContext(
        snapshot=snapshot,
        rules=app.settings.rules,
        findings=findings,
        page_checks={c.url: c for c in checks},
        history=earlier_changes(app, run, snapshot),
        monthly_budget=app.settings.shop.monthly_budget,
    )
    # The owner's own changes stay in the plan when the model is asked later.
    own = [c for c in run.load(PLAN, Plan).changes if c.source == "owner"] if run.has(PLAN) else []
    own = with_put_back(own, snapshot, ctx.history)
    summary = summarize(snapshot)
    trace: dict[str, Any] = {"findings": len(findings.items)}
    plan, no_answer = plan_without_model(findings, ctx), None
    if use_model:

        def check_pages(urls: list[str]) -> list[PageCheck]:
            return check_urls(urls, app.http)

        try:
            plan, model_trace = make_plan(
                app.agent(),
                summary,
                findings,
                ctx,
                check_pages,
                max_tool_calls=app.settings.agent.max_tool_calls,
                skills=app.skills().in_use(),
                say=say,
            )
            trace.update(model_trace)
        except AdsAgentError as problem:
            if run.has(PLAN):
                raise  # this report is there already and stays as it is
            no_answer = problem
            plan.summary = f"Report only, without suggestions. {problem}"
            trace["no_answer"] = str(problem)
    plan.changes = review_all([*own, *plan.changes], ctx, plan.customer_id)

    all_checks = list(ctx.page_checks.values())
    run.save(PAGE_CHECKS, TypeAdapter(list[PageCheck]).dump_python(all_checks, mode="json"))
    trace["page_checks"] = len(all_checks)
    run.save(PLAN, plan)
    report_path = run.save(REPORT, render(snapshot, summary, findings, plan, ctx.history))
    _merge_trace(run, {"analyze": trace})
    return AnalyzeResult(findings, plan, str(report_path), trace, no_answer)


@dataclass
class Live:
    """A report's run with the account as it is now, ready for changes."""

    run: Run
    plan: Plan
    ctx: PolicyContext
    ads: GoogleAdsClient

    @property
    def history(self) -> History:
        assert self.ctx.history is not None
        return self.ctx.history


def go_live(app: AppContext, run: Run) -> Live:
    """Read what may have changed since the report: settings, ad lines and Google's changes."""
    snapshot = run.load(SNAPSHOT, Snapshot)
    ads = app.google_ads()
    today = account_time(snapshot.account.time_zone).date()
    read_again(snapshot, ads, today)
    ctx = PolicyContext(
        snapshot=snapshot,
        rules=app.settings.rules,
        findings=run.load(FINDINGS, Findings),
        history=app.memory.update(snapshot, today),
        monthly_budget=app.settings.shop.monthly_budget,
    )
    return Live(run, run.load(PLAN, Plan), ctx, ads)


def apply(
    app: AppContext,
    run: Run,
    *,
    change_ids: list[str] | None,
    dry_run: bool,
    confirm: Confirm,
) -> list[Outcome]:
    live = go_live(app, run)
    plan, ctx = live.plan, live.ctx
    plan.changes = with_put_back(plan.changes, ctx.snapshot, ctx.history)  # ended since then
    for url in page_urls(plan.changes):
        ctx.page_checks[url] = check_url(url, app.http)  # live, right now
    # A plan edited by hand gets the same checks as a fresh one before anything runs.
    plan.changes = review_all(plan.changes, ctx, plan.customer_id)
    return _send(app, live, plan.select(change_ids), dry_run=dry_run, confirm=confirm)


def make(app: AppContext, live: Live, change: Change, confirm: Confirm) -> Outcome:
    """One change the owner just described. It joins the plan with their yes, not before."""

    def agreed(item: Change, words: InWords) -> bool:
        yes = confirm(item, words)
        if yes:
            live.plan.changes.append(item)
        return yes

    return _send(app, live, [change], dry_run=False, confirm=agreed)[0]


def set_last_days(
    app: AppContext, live: Live, new: Iterable[Ending] = (), gone: Iterable[tuple[str, str]] = ()
) -> None:
    """The owner gave lines another last day, or none (``gone``). Nothing is sent."""
    app.memory.note(live.plan.customer_id, [], new, gone)
    memory = app.memory.load(live.plan.customer_id)
    live.history.endings = memory.endings if memory else []
    live.plan.changes = with_put_back(live.plan.changes, live.ctx.snapshot, live.history)
    live.run.save(PLAN, live.plan)


def _send(
    app: AppContext, live: Live, chosen: list[Change], *, dry_run: bool, confirm: Confirm
) -> list[Outcome]:
    plan, ctx = live.plan, live.ctx

    def ask(change: Change, _: str) -> bool:
        return confirm(change, in_words(change, ctx.snapshot, ctx.history))

    executor = Executor(live.ads, app.audit, lambda url: check_url(url, app.http))
    sent_before = {c.id: c.sent_at for c in chosen}
    try:
        outcomes = executor.run(plan, ctx, chosen, dry_run=dry_run, confirm=ask)
    finally:  # also when the owner stops halfway: what was sent stays on record
        live.run.save(PLAN, plan)
        sent = [c for c in chosen if c.sent_at != sent_before[c.id]]
        app.memory.note(
            plan.customer_id,
            [note for c in sent for note in _notes(c, ctx.snapshot)],
            [ending for c in sent for ending in endings_of(c, ctx.history)],
            [gone for c in sent if c.status == "applied" for gone in replaced(c)],
        )
    entry = {f"apply_{dt.datetime.now():%Y%m%d-%H%M%S}": [o.__dict__ for o in outcomes]}
    _merge_trace(live.run, entry)
    return outcomes


def earlier_changes(app: AppContext, run: Run, snapshot: Snapshot) -> History | None:
    """What the run knows of earlier changes; None for a run from before Ads Agent looked back.

    The last days of ad lines come from the memory: since the report, a line may have got one
    or may be gone.
    """
    if not run.has(CHANGES):
        return None
    history = run.load(CHANGES, History)
    memory = app.memory.load(snapshot.account.customer_id)
    if memory:
        history.endings = memory.endings
    return history


def _notes(change: Change, snapshot: Snapshot) -> list[Note]:
    """Google lists a change in both halves of a test once for each half, so note both."""
    action = ACTIONS[change.action]
    places: list[str | None] = [*sorted(action.reach(change, snapshot))]
    return [
        Note(
            at=account_time(snapshot.account.time_zone, change.sent_at),
            kind=action.kind,
            campaign_id=campaign_id,
            reason=change.reason,
        )
        for campaign_id in places or [None]
    ]


def _merge_trace(run: Run, extra: dict[str, Any]) -> None:
    current = read_json(run.path(TRACE)) if run.has(TRACE) else {}
    run.save(TRACE, {**current, **extra})
