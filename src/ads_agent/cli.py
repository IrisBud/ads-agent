"""Command line: ``ads-agent <command>``. Thin wrappers over ``pipeline`` and ``setup``."""

from __future__ import annotations

import functools
import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, TypeVar

import httpx
import typer
from rich.console import Console
from rich.markup import escape
from rich.padding import Padding
from rich.table import Table

from ads_agent import __version__, pipeline
from ads_agent.agents import find, offered_names
from ads_agent.changes.actions import ACTIONS
from ads_agent.changes.models import Change, Plan
from ads_agent.command import command
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.context import AppContext
from ads_agent.edit import Editor
from ads_agent.errors import AdsAgentError, ModelUnavailableError
from ads_agent.exam import show
from ads_agent.exam.ask import Exam, Side
from ads_agent.exam.marks import mark
from ads_agent.exam.shop import given_away, load
from ads_agent.exam.sides import one_and_another, without_and_with
from ads_agent.guide import GOOGLE, TOPICS, Hint, connected, look_around, next_best
from ads_agent.report.in_words import InWords
from ads_agent.report.keywords import WHAT_THEY_MEAN, next_steps, start_with, tables
from ads_agent.report.looking_back import looked_at, until_a_day, where_to_wait
from ads_agent.report.wording import amount, joined, quoted, sentence
from ads_agent.setup.prompter import RichPrompter
from ads_agent.setup.wizard import STEPS, Wizard
from ads_agent.skills import Shelf, Skill
from ads_agent.skills.check import problems
from ads_agent.skills.skill import read
from ads_agent.snapshot.models import Snapshot
from ads_agent.storage.workspace import Run

app = typer.Typer(
    name="ads-agent",
    help="A Google Ads tool run by an agent. Code does the exact work; the model "
    f"({offered_names()}) does the judgment; "
    "nothing changes in your account until you approve it.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
TONES = {"good": "green", "bad": "red", "wait": "yellow", "none": "bold"}
F = TypeVar("F", bound=Callable[..., Any])

RunOption = Annotated[str, typer.Option("--run", help="Run id, or 'latest'")]
DaysOption = Annotated[int, typer.Option("--days", min=7, max=90, help="Days per period")]


def friendly_errors(func: F) -> F:
    """Show our errors as one red line instead of a traceback, with the command that helps."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except AdsAgentError as exc:
            message = str(exc) + (f" Run: {command(exc.command)}" if exc.command else "")
        except httpx.TransportError:
            message = NO_CONNECTION
        except EOFError:
            message = "No answer came in, so I stopped. Nothing in your ads changed."
        console.print(f"[red]✗ {escape(message)}[/red]")
        raise typer.Exit(1)

    return wrapper  # type: ignore[return-value]


def context() -> AppContext:
    return AppContext.from_env()


# ---------------------------------------------------------------- setup


@app.command()
@friendly_errors
def start(
    port: Annotated[int, typer.Option(help="0 picks a free one", min=0, max=65535)] = 0,
    browser: Annotated[bool, typer.Option(help="Open the page in your browser")] = True,
) -> None:
    """Open Ads Agent as a page in your browser. The easiest way in."""
    from ads_agent.web.server import serve

    serve(context(), port=port, open_browser=browser, say=typer.echo)


@app.command()
@friendly_errors
def setup(
    only: Annotated[str | None, typer.Option(help=f"Re-run one step: {', '.join(STEPS)}")] = None,
) -> None:
    """Connect website code, Google Ads, Search Console, Business Profile and the model."""
    Wizard(context(), RichPrompter(console)).run(only)


@app.command()
@friendly_errors
def status() -> None:
    """Show what is connected."""
    app_ctx = context()
    s = app_ctx.settings
    table = Table("Connection", "Setting", "Credential", title=f"ads-agent {__version__}")
    website = s.website_folder.path if s.website_folder else (s.github.repo if s.github else "—")
    website_cred = "token" if s.github and app_ctx.secrets.github() else "—"
    table.add_row("Website code", website, "folder" if s.website_folder else website_cred)
    ads_token, data_token = (app_ctx.secrets.google_token(r) for r in ("ads", "data"))
    shared = bool(ads_token and data_token and ads_token.refresh_token == data_token.refresh_token)
    data_cred = "same sign-in" if shared else ("signed in" if data_token else "—")
    table.add_row(
        "Google Ads",
        s.google_ads.customer_id if s.google_ads else "—",
        "signed in" if ads_token else "—",
    )
    table.add_row(
        "Search Console", s.search_console.site_url if s.search_console else "—", data_cred
    )
    profile = s.business_profile
    table.add_row(
        "Business Profile", (profile.title or profile.location) if profile else "—", data_cred
    )
    provider = find(s.agent.provider)
    table.add_row(
        f"Agent: {provider.label}",
        provider.settings_in(s).model,
        provider.way_in(app_ctx.secrets) or "—",
    )
    console.print(table)
    console.print(f"Data folder: {app_ctx.paths.home}")
    if not all(connected(app_ctx).values()):
        _print_command("What is missing, and how to get it:", "guide")


@app.command()
@friendly_errors
def guide() -> None:
    """What is missing, what works without it, and how to get it."""
    with console.status("Asking every connection whether it works…"):
        hints = look_around(context())
    for item in hints:
        mark = {"works": "[green]✓[/green]", "missing": "[dim]–[/dim]", "broken": "[red]✗[/red]"}
        now = item.now or "not connected"
        console.print(f"{mark[item.state]} [bold]{item.name}[/bold]: {escape(now)}")
    first = next_best(hints)
    if first is None:
        console.print("\nEverything is connected. Nothing to do here.")
        return
    console.print(
        "\nNobody needs all of them. Each one works without the others, and this is what one "
        "more would add. The first one helps most."
    )
    for item in [first, *(h for h in hints if h.state != "works" and h is not first)]:
        _print_hint(item)


def _print_hint(item: Hint) -> None:
    console.print(f"\n[bold]{item.name}[/bold]")
    lines = [f"What it adds: {item.adds}", f"Without it: {item.without}"]
    if item.state == "broken":
        lines.insert(0, f"[red]It worked before.[/red] {escape(item.now)}")
    lines += [f"[bold]{case.when}?[/bold] {case.do}" for case in item.cases]
    for line in lines:
        console.print(Padding(line, (0, 0, 0, 2)))
    if item.link:
        console.print(f"  Google's page: {item.link}", soft_wrap=True, highlight=False)
    how = "If it stays like this, connect it again" if item.state == "broken" else "To connect it"
    console.print(f"  {how}: {item.command}", soft_wrap=True, highlight=False)


# ------------------------------------------------------------------ runs


@app.command()
@friendly_errors
def pull(days: DaysOption = 28) -> None:
    """Read the accounts into a new run (read-only)."""
    with console.status("Reading Google Ads, Search Console, Business Profile and website code…"):
        run, snapshot = pipeline.pull(context(), days)
    _print_snapshot(run.id, snapshot)


@app.command()
@friendly_errors
def analyze(
    run: RunOption = "latest",
    no_llm: Annotated[
        bool, typer.Option("--no-llm", help="Code checks only; don't call the model")
    ] = False,
) -> None:
    """Check a run, ask the agent for a summary and proposals, and write the report."""
    app_ctx = context()
    target = app_ctx.workspace.get_run(run)
    use_model = _use_model(app_ctx, no_llm)
    result = _analyze(app_ctx, target, use_model)
    console.print(f"\n[bold]{len(result.findings.items)} findings[/bold]")
    _print_summary(result)
    _print_plan(result.plan, target.load(pipeline.SNAPSHOT, Snapshot))
    _print_end(result)


@app.command(name="run")
@friendly_errors
def run_all(
    days: DaysOption = 28,
    no_llm: Annotated[
        bool, typer.Option("--no-llm", help="Code checks only; don't call the model")
    ] = False,
) -> None:
    """pull + analyze in one go: the weekly review."""
    app_ctx = context()
    use_model = _use_model(app_ctx, no_llm)
    with console.status("Reading the accounts…"):
        target, snapshot = pipeline.pull(app_ctx, days)
    _print_snapshot(target.id, snapshot)
    result = _analyze(app_ctx, target, use_model)
    console.print()
    _print_summary(result)
    _print_plan(result.plan, snapshot)
    _print_end(result)


def _analyze(app_ctx: AppContext, target: Run, use_model: bool) -> pipeline.AnalyzeResult:
    doing = "Checking pages and data" + (", then asking the AI" if use_model else "")
    with console.status(f"{doing}…") as status:

        def say(why: str) -> None:
            status.update(f"{escape(why or doing)}…")

        return pipeline.analyze(app_ctx, target, use_model=use_model, say=say)


def _print_summary(result: pipeline.AnalyzeResult) -> None:
    text = escape(result.plan.summary)
    if text:
        console.print(f"[yellow]! {text}[/yellow]" if result.no_answer else text)


def _print_end(result: pipeline.AnalyzeResult) -> None:
    console.print(f"\nReport: {result.report_path}")
    if result.no_answer:
        if result.no_answer.command:
            _print_command("What repairs it:", result.no_answer.command)
        _print_command("To ask again, about this same report:", "analyze")


@app.command()
@friendly_errors
def plan(run: RunOption = "latest") -> None:
    """Show the changes proposed in a run."""
    target = context().workspace.get_run(run)
    _print_plan(target.load(pipeline.PLAN, Plan), target.load(pipeline.SNAPSHOT, Snapshot))
    console.print(f"\nPlan file (you can edit it): {target.path(pipeline.PLAN)}")


@app.command()
@friendly_errors
def apply(
    run: RunOption = "latest",
    change: Annotated[
        list[str] | None, typer.Option("--change", "-c", help="Only these change ids")
    ] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Validate with Google only")] = False,
    yes: Annotated[
        bool, typer.Option("--yes", help="Approve the listed --change ids without asking")
    ] = False,
) -> None:
    """Say yes or no to each proposed change. Google checks each one first."""
    if yes and not change:
        raise AdsAgentError(
            "--yes needs explicit --change ids, so nothing is approved by accident."
        )
    app_ctx = context()
    target = app_ctx.workspace.get_run(run)

    def confirm(item: Change, words: InWords) -> bool:
        # Asked even with --yes when there is something to know first: the yes came without it.
        return (yes and not item.caution and not item.ask_again) or _confirm(item, words)

    outcomes = pipeline.apply(app_ctx, target, change_ids=change, dry_run=dry_run, confirm=confirm)
    if not outcomes:
        console.print("Nothing to apply.")
        return
    table = Table("Change", "Result", "Detail")
    colors = {"applied": "green", "failed": "red", "blocked": "yellow"}
    for o in outcomes:
        color = colors.get(o.status, "white")
        table.add_row(o.change_id, f"[{color}]{o.status}[/{color}]", o.message)
    console.print(table)


@app.command()
@friendly_errors
def edit() -> None:
    """Change something yourself: the price of a click, a daily budget or a line in an ad."""
    Editor(context(), RichPrompter(console), _confirm).run()


@app.command()
@friendly_errors
def changes(run: RunOption = "latest") -> None:
    """Show what changed in your ads, newest last, and whether it helped."""
    app_ctx = context()
    target = app_ctx.workspace.get_run(run)
    snapshot = target.load(pipeline.SNAPSHOT, Snapshot)
    history = pipeline.earlier_changes(app_ctx, target, snapshot)
    if history is None:
        raise AdsAgentError("This run is from before Ads Agent kept changes.", command="run")
    for item in reversed(looked_at(history, snapshot.account.currency)):
        by = f" ({item.by})" if item.by else ""
        console.print(f"[bold]{item.when} · {escape(item.where)}[/bold]")
        console.print(escape("; ".join(item.what) + by))
        if item.verdict:
            console.print(f"[{TONES[item.tone]}]{item.verdict}.[/] {item.result} {item.do}")
        why = [f"Why: {' '.join(item.why)}"] if item.why else []
        for note in (*why, *item.notes):
            console.print(f"[dim]{escape(note)}[/dim]")
        console.print()
    console.print(f"Every change since {history.since:%b %d, %Y} is remembered.")
    for text in (where_to_wait(history, snapshot.campaigns), *until_a_day(history)):
        if text:
            console.print(escape(text))


@app.command()
@friendly_errors
def keywords(
    planner: Annotated[
        Path | None, typer.Option("--planner", help="A list saved from Google's Keyword Planner")
    ] = None,
    town: Annotated[str, typer.Option("--town", help="Your town, for words to look up")] = "",
) -> None:
    """Find keywords: what people search, by service, and what has no keyword yet."""
    app_ctx = context()
    with console.status("Reading what people searched in the last three months…"):
        result = pipeline.find_keywords(app_ctx, planner, town)
    found = result.keywords
    for warning in found.warnings:
        console.print(f"[yellow]! Not read: {escape(warning)}[/yellow]")
    if not found.ideas:
        console.print(
            "Nothing could be read this time, so there are no numbers."
            if found.warnings
            else "Nobody was seen searching for your shop yet, so there are no numbers."
        )
    for item in tables(found, result.currency, short=True):
        # "Now" would say "No keyword" in every row.
        table = Table(*item.columns[:-1], title=escape(item.label), title_justify="left")
        for row in item.rows:
            table.add_row(*(escape(cell) for cell in row[:-1]))
        console.print(table)
        if item.more:
            console.print(f"[dim]and {item.more} more in the file below[/dim]")
        console.print()
    console.print(f"[dim]{WHAT_THEY_MEAN}[/dim]\n")
    if phrases := start_with(found):
        console.print("[bold]Phrases that reach most of these searches[/bold]")
        for line in phrases:
            console.print(f"- {escape(line)}", highlight=False)
        console.print()
    for step in next_steps(found):
        console.print(f"- {escape(step)}")
    console.print(f"\nThe whole list: {result.path}", soft_wrap=True, highlight=False)
    there = connected(app_ctx)
    if more := [TOPICS[s].name for s in GOOGLE if not there[s]]:
        _print_command(
            f"\nMore searches would come from {joined(more)}. How to get there:", "guide"
        )


# ---------------------------------------------------------------- skills

skills_app = typer.Typer(invoke_without_command=True)
app.add_typer(skills_app, name="skills")
HOW_TO_SHARE = "https://github.com/Loganpxu/ads-agent/blob/main/skills/README.md"


@skills_app.callback()
@friendly_errors
def skills(ctx: typer.Context) -> None:
    """Show what the model knows about running ads. Switch a skill on or off, write your own."""
    if ctx.invoked_subcommand:
        return
    shelf = context().skills()
    in_use = shelf.in_use()
    _print_skills(shelf, "The model reads these before it suggests anything:", in_use)
    rest = [skill for skill in shelf.skills.values() if skill not in in_use]
    _print_skills(shelf, "It doesn't read these:", rest)
    for name, why in shelf.broken.items():
        console.print(f"[yellow]! {escape(name)} can't be used. {escape(why)}[/yellow]\n")
    _print_command("Switch one off, or on again:", "skills off NAME")
    _print_command("Write down what you know yourself:", "skills new my-shop")


@skills_app.command(name="on")
@friendly_errors
def skill_on(name: str) -> None:
    """Let the model read a skill."""
    _switch(name, on=True)


@skills_app.command(name="off")
@friendly_errors
def skill_off(name: str) -> None:
    """Keep a skill from the model."""
    _switch(name, on=False)


@skills_app.command(name="new")
@friendly_errors
def skill_new(name: str) -> None:
    """Write down what you know about your shop or your trade, for the model to read."""
    path = context().skills().start_new(name)
    console.print("[green]✓[/green] It's ready to fill in. Open it, write, and save it:\n")
    opened = f"open -e {shlex.quote(str(path))}" if sys.platform == "darwin" else str(path)
    console.print(f"  {opened}\n", soft_wrap=True, highlight=False)
    console.print(
        "The notes in it say how. It stays on this computer, and the model reads it in the next "
        "review.\n"
    )
    _print_command("See whether it works, or is ready to share:", f"skills check {name}")


@skills_app.command(name="check")
@friendly_errors
def skill_check(
    skill: Annotated[str, typer.Argument(help="Its name, or its folder")],
) -> None:
    """See whether a skill works and is ready to share with other shops."""
    checked = _find_skill(context(), skill)
    found = problems(checked)
    console.print(f"[green]✓[/green] The model can read it: {checked.words:,} words.")
    if not found:
        console.print(f"[green]✓[/green] It's ready to share. How: {HOW_TO_SHARE}\n")
        what_for = "Does it make the suggestions better? Find out:"
        _print_command(what_for, f"exam skill {shlex.quote(skill)}")
        return
    console.print("\nBefore you share it with other shops:")
    for problem in found:
        console.print(Padding(escape(f"- {problem}"), (0, 0, 0, 2)))
    raise typer.Exit(1)


def _find_skill(app_ctx: AppContext, skill: str) -> Skill:
    """By its name, or by its folder."""
    folder = Path(skill).expanduser()
    return read(folder.resolve()) if folder.is_dir() else app_ctx.skills().find(skill)


# ------------------------------------------------------------------ exam

exam_app = typer.Typer(invoke_without_command=True)
app.add_typer(exam_app, name="exam")
RoundsOption = Annotated[
    int, typer.Option("--rounds", min=2, max=20, help="How often each side reviews each shop")
]
YesOption = Annotated[bool, typer.Option("--yes", help="Start without asking")]


@exam_app.callback()
@friendly_errors
def exam(ctx: typer.Context) -> None:
    """Find out whether a skill, or another AI, makes the suggestions better."""
    if ctx.invoked_subcommand:
        return
    shops = load()
    decisions = sum(len(mark(shop, None)) for shop in shops)
    console.print(
        "Does a skill, or another AI, make the suggestions better? The exam finds out.\n\n"
        f"The AI reviews {len(shops)} made-up shops with {decisions} decisions in them: block this "
        "search or not, pause that keyword or wait. For each one, the right answer is known. An AI "
        "doesn't answer the same twice, so every shop is asked more than once.\n"
    )
    _print_command("Does a skill help?", "exam skill wrap-shop-google-ads")
    _print_command("\nIs another AI better?", "exam ai claude")


@exam_app.command(name="skill")
@friendly_errors
def exam_skill(
    skills: Annotated[
        list[str], typer.Argument(help="Its name, or its folder. Several are tested together")
    ],
    ai: Annotated[
        str | None, typer.Option("--ai", help="Another AI than yours, like claude")
    ] = None,
    rounds: RoundsOption = 2,
    yes: YesOption = False,
) -> None:
    """The same AI without a skill and with it."""
    app_ctx = context()
    tested = [_find_skill(app_ctx, skill) for skill in skills]
    names = joined([skill.name for skill in tested])
    if len(tested) == 1:
        words = show.Words(f"Does {names} help?", "It helps.", "It does harm.", "with it")
    else:
        words = show.Words(f"Do {names} help?", "They help.", "They do harm.", "with them")
    for skill in tested:
        if known := given_away(skill.text, load()):
            console.print(
                f"[yellow]! {escape(skill.name)} has searches of the exam in it, word for word: "
                f"{escape(quoted(known))}. So a good result says little.[/yellow]\n"
            )
    same = " ".join(["exam skill", *map(shlex.quote, skills)])
    sides = without_and_with(app_ctx, tested, ai)
    agent = sides[0].agent
    small = find(agent.provider).small
    quicker = f"{same} --ai {agent.provider}/{small}" if small not in ("", agent.model) else ""
    _examine(app_ctx, sides, words, rounds, yes, same + (f" --ai {ai}" if ai else ""), quicker)


@exam_app.command(name="ai")
@friendly_errors
def exam_ai(
    other: Annotated[str, typer.Argument(help="claude or gemini, or one of its models: claude/…")],
    rounds: RoundsOption = 2,
    yes: YesOption = False,
) -> None:
    """Your AI, then another one, on the same shops."""
    app_ctx = context()
    sides = one_and_another(app_ctx, other)
    one, two = (side.label for side in sides)
    better, worse = f"{two} does better.", f"{two} does worse."
    words = show.Words(f"{one} or {two}?", better, worse, f"with {two}")
    _examine(app_ctx, sides, words, rounds, yes, f"exam ai {other}")


def _why_it_waits(why: str) -> None:
    if why:
        console.print(f"     {escape(why)}.")


def _examine(
    app_ctx: AppContext,
    sides: tuple[Side, Side],
    words: show.Words,
    rounds: int,
    yes: bool,
    again: str,
    quicker: str = "",
) -> None:
    """Ask what isn't answered yet, then show what came out.

    again: the same command. quicker: the one with a small model, for when this one is too busy.
    """
    exam = Exam(sides, load(), rounds, app_ctx.paths.exam)
    show.before(console, exam, words)
    if exam.open() and not yes and not typer.confirm("\nStart?", default=True):
        return
    try:
        for question in exam.questions:
            if question.path.exists():  # kept from before, or just asked in another window
                continue
            with console.status(f"{question.shop.name}, {question.side.label}…"):
                answer = exam.ask(question, say=_why_it_waits)
            show.progress(console, exam, question, answer)
    except (KeyboardInterrupt, ModelUnavailableError) as stop:
        if isinstance(stop, ModelUnavailableError):
            console.print(f"[red]✗ {escape(str(stop))}[/red]")
        done = len(exam.questions) - len(exam.open())
        console.print(
            f"{done} of {len(exam.questions)} answers are in and saved. The same command goes on "
            "from there."
        )
        if quicker and isinstance(stop, ModelUnavailableError):
            what_for = "\nA small model answers in seconds, and more questions a day for free:"
            _print_command(what_for, quicker)
        raise typer.Exit(1) from None
    found = show.result(console, exam, words)
    if found.verdict == "unclear":
        what_for = "\nMore rounds can see a smaller difference. The answers so far still count:"
        _print_command(what_for, f"{again} --rounds {2 * rounds}")
    console.print(f"\nEvery answer in full: {app_ctx.paths.exam}", soft_wrap=True)


@app.command()
@friendly_errors
def runs() -> None:
    """List runs, newest last."""
    table = Table("Run", "Snapshot", "Plan", "Report")
    for item in context().workspace.list_runs():
        has = {
            name: "✓" if item.has(name) else ""
            for name in (pipeline.SNAPSHOT, pipeline.PLAN, pipeline.REPORT)
        }
        table.add_row(item.id, has[pipeline.SNAPSHOT], has[pipeline.PLAN], has[pipeline.REPORT])
    console.print(table)


@app.command()
@friendly_errors
def audit(limit: Annotated[int, typer.Option(help="How many entries")] = 20) -> None:
    """Show the latest entries of the audit log (everything sent to Google Ads)."""
    entries = context().audit.read()[-limit:]
    table = Table("When", "Event", "Run", "Change", "Action")
    for e in entries:
        table.add_row(
            e["at"], e["event"], e.get("run_id", ""), e.get("change_id", ""), e.get("action", "")
        )
    console.print(table)


@app.command()
def version() -> None:
    """Print the version."""
    console.print(f"ads-agent {__version__}")


# --------------------------------------------------------------- output


def _confirm(item: Change, words: InWords) -> bool:
    """Say what will happen, then ask. A lot more money is asked twice."""
    console.print(f"\n[bold]{escape(words.title)}[/bold]")
    facts = [("What happens", words.effect), ("Why", item.reason), ("To undo it", words.undo)]
    if item.caution:
        facts.append(("[yellow]Careful[/yellow]", sentence(item.caution)))
    if item.ask_again:
        facts.append(("[yellow]Careful[/yellow]", sentence(item.ask_again)))
    for label, text in facts:
        if text:
            console.print(Padding(f"{label}: {escape(text)}", (0, 0, 0, 2), expand=False))
    if not typer.confirm("  Do this now?", default=False):
        return False
    if not item.ask_again:
        return True
    try:
        typed = amount(typer.prompt("  Type the new amount again to confirm"))
    except ValueError:
        typed = None
    if typed == (item.daily_budget or item.click_limit):
        return True
    console.print("  That is not the same amount.")
    return False


def _use_model(app_ctx: AppContext, no_llm: bool) -> bool:
    """The model is optional: without one connected, a run is the code checks alone."""
    if no_llm:
        return False
    if app_ctx.has_model():
        for name, why in app_ctx.skills().broken.items():
            console.print(f"[yellow]! The skill {escape(name)} isn't read. {escape(why)}[/yellow]")
        return True
    console.print(
        "No model is connected, so this is the report without proposals. "
        f"To add one: [bold]{command('setup --only model')}[/bold]"
    )
    return False


def _print_command(what_for: str, args: str) -> None:
    """On a line of its own, whole, so it can be copied."""
    console.print(what_for)
    console.print(f"  {command(args)}", soft_wrap=True, highlight=False)


def _switch(name: str, *, on: bool) -> None:
    app_ctx = context()
    app_ctx.skills().switch(name, on)
    app_ctx.save()
    what = "reads" if on else "no longer reads"
    console.print(f"[green]✓[/green] The model {what} {escape(name)}.")


def _print_skills(shelf: Shelf, title: str, skills: list[Skill]) -> None:
    if not skills:
        return
    console.print(f"{title}\n")
    for skill in skills:
        whose = " (yours)" if shelf.is_own(skill) else ""
        console.print(f"[bold]{escape(skill.name)}[/bold]{whose}")
        console.print(Padding(escape(skill.description), (0, 0, 1, 2)))


def _print_snapshot(run_id: str, snapshot: Snapshot) -> None:
    totals = snapshot.totals("current")
    console.print(
        f"[green]✓[/green] Run [bold]{run_id}[/bold]: {snapshot.shop_name}, "
        f"{snapshot.current.label()}: {totals.clicks} clicks, "
        f"{totals.cost:,.2f} {snapshot.account.currency}, {totals.conversions:g} conversions"
    )
    for warning in snapshot.warnings:
        console.print(f"[yellow]! {warning}[/yellow]")


def _print_plan(plan: Plan, snapshot: Snapshot) -> None:
    if not plan.changes:
        console.print("No changes proposed.")
        return
    table = Table("Id", "Status", "Change", "Why / blocked because")
    above = ""
    for c in plan.changes:
        detail = c.blocked_reason or c.reason
        same = c.blocked_reason and detail == above  # one rule can stop many at once
        what = ACTIONS[c.action].describe(c, snapshot)
        table.add_row(c.id, c.status, what, "as above" if same else detail)
        above = detail
    console.print(table)


if __name__ == "__main__":
    app()
