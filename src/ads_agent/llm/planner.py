"""Turn exact facts into a plan: the agent proposes, the policy check disposes.

This is shared code: the same facts, tools, prompt and policy whichever company's
model the owner chose (``ads_agent.agents``). The agent sees the compact facts below
(never raw API rows), may call the read-only tools in ``agents/tools.py``, and answers
in the schema from ``prompts.py``. Every proposal then goes through the same policy
check as a hand-written change; anything that breaks a rule is kept in the plan as
"blocked", with the reason, so the owner can see what was rejected and why.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from pydantic import ValidationError

from ads_agent.agents.base import AgentUsage, ReviewAgent, ReviewTask, Say, silent
from ads_agent.agents.tools import PageChecker, ReviewTools
from ads_agent.analysis.findings import Findings
from ads_agent.analysis.summary import PeriodSummary
from ads_agent.changes.actions import PolicyContext, page_urls
from ads_agent.changes.models import Change, Plan
from ads_agent.changes.policy import bad_moment, review_all
from ads_agent.errors import ModelOutputError
from ads_agent.llm.prompts import PROMPT_VERSION, RESPONSE_SCHEMA, system_prompt
from ads_agent.report.looking_back import looked_at
from ads_agent.skills import Skill

DEFAULT_MAX_TOOL_CALLS = 10
PAST_CHANGES = 12  # the newest; older ones say little about this month
PAST_CHANGE = {"when", "where", "what", "by", "why", "verdict", "result"}


def build_facts(summary: PeriodSummary, findings: Findings, ctx: PolicyContext) -> dict[str, Any]:
    snap = ctx.snapshot
    return {
        "account": {"name": snap.shop_name, "currency": snap.account.currency},
        "this_period": summary.current_label,
        "previous_period": summary.previous_label,
        "account_totals": summary.account.model_dump(mode="json"),
        "campaigns": [c.model_dump(mode="json") for c in summary.campaigns],
        "findings": [f.model_dump(mode="json") for f in findings.items],
        "past_changes": [
            c.model_dump(include=PAST_CHANGE)
            for c in looked_at(ctx.history, snap.account.currency)
            if c.verdict
        ][:PAST_CHANGES],
        "leave_alone": [
            {"campaign_id": c.id, "because": because}
            for c in snap.campaigns
            if (because := bad_moment("keywords", c.id, ctx.history))
        ],
        "working_urls": sorted(url for url, check in ctx.page_checks.items() if check.ok),
        # A keyword isn't judged by its clicks alone, and that number looks as if it were.
        "owner_rules": ctx.rules.model_dump(mode="json", exclude={"min_clicks_to_judge_keyword"}),
        "data_warnings": snap.warnings,
    }


def make_plan(
    agent: ReviewAgent,
    summary: PeriodSummary,
    findings: Findings,
    ctx: PolicyContext,
    check_pages: PageChecker | None = None,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    skills: Sequence[Skill] = (),
    say: Say = silent,
) -> tuple[Plan, dict[str, Any]]:
    """Ask the agent, check every proposal, and return the plan plus a trace record.

    ``check_pages`` serves the agent's ``check_page`` tool, and afterwards checks any new
    URL it proposed that wasn't checked yet, so the policy judges it on a live check
    instead of blocking it as "not checked".
    """
    task = make_task(summary, findings, ctx, check_pages, max_tool_calls, skills, say)
    outcome = agent.review(task)
    plan = plan_from(outcome.answer, ctx, check_pages)
    proposed = len(outcome.answer.get("proposals", []))
    return plan, trace_record(outcome.usage, proposed, plan, skills)


def make_task(
    summary: PeriodSummary,
    findings: Findings,
    ctx: PolicyContext,
    check_pages: PageChecker | None = None,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    skills: Sequence[Skill] = (),
    say: Say = silent,
) -> ReviewTask:
    """Everything the agent gets to see. Without tool calls it is one single question."""
    facts = build_facts(summary, findings, ctx)
    return ReviewTask(
        system=system_prompt(skills, tools=max_tool_calls > 0),
        user="Facts for this run (JSON):\n" + json.dumps(facts, ensure_ascii=False),
        tools=ReviewTools(ctx, check_pages, max_calls=max_tool_calls),
        schema=RESPONSE_SCHEMA,
        say=say,
    )


def plan_from(
    answer: dict[str, Any], ctx: PolicyContext, check_pages: PageChecker | None = None
) -> Plan:
    """The answer as a plan, with every proposal checked against the rules."""
    changes = proposals_to_changes(answer.get("proposals", []))
    unchecked = sorted(page_urls(changes) - ctx.page_checks.keys())
    if unchecked and check_pages:
        ctx.page_checks.update({check.url: check for check in check_pages(unchecked)})
    return Plan(
        run_id=ctx.snapshot.run_id,
        created_at=dt.datetime.now(dt.UTC),
        customer_id=ctx.snapshot.account.customer_id,
        summary=str(answer.get("summary", "")),
        observations=[str(o) for o in answer.get("observations", [])],
        changes=review_all(changes, ctx, ctx.snapshot.account.customer_id),
    )


def plan_without_model(findings: Findings, ctx: PolicyContext) -> Plan:
    """Used with --no-llm: the findings are the report, and nothing is proposed."""
    return Plan(
        run_id=ctx.snapshot.run_id,
        created_at=dt.datetime.now(dt.UTC),
        customer_id=ctx.snapshot.account.customer_id,
        summary="Report only (no model): see the findings below.",
        observations=[f.title for f in findings.items],
    )


def proposals_to_changes(proposals: list[dict[str, Any]]) -> list[Change]:
    changes = []
    for number, raw in enumerate(proposals, start=1):
        fields = {k: v for k, v in raw.items() if v is not None}
        try:
            changes.append(Change(id=f"chg-{number:03d}", source="model", **fields))
        except ValidationError as exc:
            raise ModelOutputError(
                f"Proposal {number} did not fit the change schema: {exc}"
            ) from exc
    return changes


def trace_record(
    usage: AgentUsage, proposed: int, plan: Plan, skills: Sequence[Skill]
) -> dict[str, Any]:
    return {
        "prompt_version": PROMPT_VERSION,
        "skills": [skill.name for skill in skills],
        "model_call": asdict(usage),
        "proposed": proposed,
        "blocked": sum(1 for c in plan.changes if c.status == "blocked"),
        "blocked_reasons": {c.id: c.blocked_reason for c in plan.changes if c.blocked_reason},
    }
