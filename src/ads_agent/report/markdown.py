"""``report.md``: what happened, what the checks found, and what is proposed."""

from __future__ import annotations

from ads_agent.analysis.findings import Findings
from ads_agent.analysis.summary import Comparison, PeriodSummary
from ads_agent.changes.actions import ACTIONS
from ads_agent.changes.models import Plan
from ads_agent.command import command
from ads_agent.guide import from_report
from ads_agent.memory.history import History
from ads_agent.report.looking_back import LookedAt, looked_at, until_a_day, where_to_wait
from ads_agent.snapshot.models import Snapshot

STATUS_MARK = {
    "proposed": "proposed",
    "blocked": "BLOCKED",
    "validated": "dry run ok",
    "applied": "APPLIED",
    "failed": "FAILED",
    "skipped": "already in effect",
}


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.0f}%"


def _row(label: str, comp: Comparison, currency: str) -> str:
    cur, prev, pct = comp.current, comp.previous, comp.change_pct
    return (
        f"| {label} | {cur.clicks} ({_pct(pct['clicks'])}) | "
        f"{cur.cost:,.2f} {currency} ({_pct(pct['cost'])}) | "
        f"{cur.conversions:g} ({_pct(pct['conversions'])}) | {prev.clicks} / {prev.cost:,.2f} / "
        f"{prev.conversions:g} |"
    )


def _networks(snapshot: Snapshot, currency: str) -> list[str]:
    rows = [
        f"| {c.name} | {network} | {m.clicks} | {m.cost:,.2f} {currency} | {m.conversions:g} |"
        for c in snapshot.campaigns
        for network, m in sorted(c.by_network.items())
        if m.impressions
    ]
    if not rows:
        return []
    return [
        "",
        "### By network",
        "",
        "| Campaign | Network | Clicks | Cost | Conversions |",
        "|---|---|---|---|---|",
        *rows,
    ]


def _profile(summary: PeriodSummary) -> list[str]:
    profile = summary.business_profile
    if profile is None:
        return []
    lines = [
        "",
        f"## Business Profile (Maps): {profile.current_label} vs {profile.previous_label}",
        "",
        "| | This period | Previous | Change |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {label} | {cur} | {prev} | {_pct(pct)} |"
        for label, (cur, prev, pct) in profile.actions.items()
    ]
    return lines


def _change(change: LookedAt) -> list[str]:
    by = f" ({change.by})" if change.by else ""
    lines = [f"- **{change.when} · {change.where}** · {'; '.join(change.what)}{by}"]
    if change.verdict:
        lines.append(f"  - **{change.verdict}.** {change.result} {change.do}".rstrip())
    if change.why:
        lines.append(f"  - Why: {' '.join(change.why)}")
    lines += [f"  - {note}" for note in change.notes]
    return lines


def render(
    snapshot: Snapshot,
    summary: PeriodSummary,
    findings: Findings,
    plan: Plan,
    history: History | None = None,
) -> str:
    cur = snapshot.account.currency
    lines = [
        f"# {snapshot.shop_name}: {summary.current_label} vs {summary.previous_label}",
        "",
        f"Run `{snapshot.run_id}` · account {snapshot.account.customer_id}",
        "",
        "## Summary",
        "",
        plan.summary or "(no summary)",
        "",
        "| | Clicks | Cost | Conversions | Previous: clicks / cost / conv. |",
        "|---|---|---|---|---|",
        _row("**Account**", summary.account, cur),
    ]
    lines += [_row(c.name, c.comparison, cur) for c in summary.campaigns]
    if summary.account.notes:
        lines += ["", "_" + "; ".join(summary.account.notes) + "._"]
    lines += _networks(snapshot, cur)
    lines += _profile(summary)

    changes = looked_at(history, cur)
    if changes:
        lines += ["", "## What changed, and did it help?", ""]
        lines += [line for change in changes for line in _change(change)]
    wait = where_to_wait(history, snapshot.campaigns)
    if wait:
        lines += ["", f"**{wait}**"]
    lines += [line for text in until_a_day(history) for line in ("", text)]

    if plan.observations:
        lines += ["", "## Worth a look", ""] + [f"- {o}" for o in plan.observations]

    lines += ["", f"## Findings ({len(findings.items)})", ""]
    lines += [f"- **{f.severity}** · {f.title} (`{f.id}`)" for f in findings.items] or ["- none"]

    lines += ["", f"## Proposed changes ({len(plan.changes)})", ""]
    if not plan.changes:
        lines.append("Nothing proposed.")
    for change in plan.changes:
        what = ACTIONS[change.action].describe(change, snapshot)
        lines.append(f"- `{change.id}` **{STATUS_MARK[change.status]}** · {what}")
        if change.reason:
            lines.append(f"  - why: {change.reason}")
        if change.blocked_reason:
            lines.append(f"  - blocked: {change.blocked_reason}")

    if snapshot.warnings:
        lines += ["", "## Data warnings", ""] + [f"- {w}" for w in snapshot.warnings]

    if missing := [h for h in from_report(snapshot) if h.state == "missing"]:
        lines += ["", "## Not connected", ""]
        lines += [f"- **{h.name}**: {h.adds} {h.without}" for h in missing]
        lines += ["", f"How to get them: `{command('guide')}`"]

    lines += [
        "",
        "---",
        "This report changed nothing in the account. To review and send changes: "
        f"`{command('apply --run ' + snapshot.run_id)}` "
        "(dry run first, then asks for each change).",
        "",
    ]
    return "\n".join(lines)
