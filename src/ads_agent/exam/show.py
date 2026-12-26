"""The exam in the terminal: what is about to happen, how far it is, and what came out."""

from __future__ import annotations

from dataclasses import dataclass

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from ads_agent.exam.ask import Answer, Exam, Question, marks_of
from ads_agent.exam.compare import Comparison, Moved
from ads_agent.exam.marks import Result
from ads_agent.report.wording import many

ROWS = 8  # of each kind
RESULTS: dict[Result, str] = {
    "right": "Right",
    "missed": "Left undone",
    "harm": "Would have done harm",
}


@dataclass(frozen=True)
class Words:
    """The question of this exam, what each verdict means, and what is new: "with it"."""

    title: str
    better: str
    worse: str
    new: str


def before(console: Console, exam: Exam, words: Words) -> None:
    """What is about to happen, what leaves the computer, and what it can cost."""
    first, second = exam.sides
    times = f"{exam.rounds} times"
    done = len(exam.questions) - len(exam.open())
    console.print(f"[bold]{escape(words.title)}[/bold]\n")
    if first.ai == second.ai:
        who = f"{first.ai} reviews {many(len(exam.shops), 'made-up shop')}: {times} {first.label} "
        who += f"and {times} {second.label}."
    else:
        who = f"Both review {many(len(exam.shops), 'made-up shop')}, {times} each."
    already = f" {done} of them are answered already." if done else ""
    console.print(escape(f"{who} That makes {len(exam.questions)} questions.{already}"))
    if done == len(exam.questions):
        return
    console.print(
        "Each one takes up to two minutes. Only the made-up shops and the skills are sent. Your "
        "own account isn't even read.\n\n"
        "With a free key it costs nothing, but it can take days: a big model answers only about "
        "20 free questions a day. When they are used up it stops, and the same command goes on "
        "from there. With a paid key, four questions cost about as much as one review of your own "
        "ads."
    )


def progress(console: Console, exam: Exam, question: Question, answer: Answer) -> None:
    done = len(exam.questions) - len(exam.open())
    marks = marks_of(question.shop, answer)
    right = sum(mark.result == "right" for mark in marks)
    said = escape(answer.problem) if answer.problem else f"{right} of {len(marks)} right"
    console.print(
        f"{done:3} of {len(exam.questions)}  {escape(question.shop.name)}, "
        f"{escape(question.side.label)}: {said}"
    )


def result(console: Console, exam: Exam, words: Words) -> Comparison:
    """The details first and the verdict last: the end is what stays on the screen."""
    first, second = exam.sides
    found = Comparison(exam.marks(first), exam.marks(second))
    _decisions(console, "What neither ever got right", found.nobody(), exam)
    moved = found.moved()
    title = f"{escape(words.new)} (a single line can be luck)"
    _decisions(console, f"Better {title}", [row for row in moved if row.by > 0], exam)
    _decisions(console, f"Worse {title}", [row for row in moved if row.by < 0], exam)

    console.print(f"\n[bold]{escape(words.title)}[/bold]")
    table = Table("", first.label, second.label)
    for kind, name in RESULTS.items():
        row = []
        for sheets in (found.first, found.second):
            of = found.total(sheets)
            count = found.total(sheets, kind)
            row.append(f"{count} of {of} ({count / of:.0%})")
        table.add_row(name, *row)
    console.print(table)
    verdict = {
        "better": f"[bold green]{escape(words.better)}[/bold green]",
        "worse": f"[bold red]{escape(words.worse)}[/bold red]",
        "unclear": "[bold yellow]No clear difference.[/bold yellow]",
    }[found.verdict]
    console.print(f"{verdict} Luck alone makes a gap like this {odds(found.chance)}.")
    harm, harm_now = (found.total(sheets, "harm") for sheets in (found.first, found.second))
    if found.verdict == "better" and harm_now > harm:
        console.print(
            f"[yellow]More harm too, though: {many(harm_now, 'time')} instead of {harm}. "
            f'Look at the lines under "Worse {escape(words.new)}".[/yellow]'
        )
    return found


def _decisions(console: Console, title: str, rows: list[Moved], exam: Exam) -> None:
    if not rows:
        return
    first, second = exam.sides
    console.print(f"\n[bold]{title}[/bold]")
    table = Table("Right decision", first.label, second.label)
    for row in rows[:ROWS]:
        color = "green" if row.by > 0 else ("red" if row.by < 0 else "white")
        text = escape(row.decision) + (f"\n[dim]{escape(row.why)}[/dim]" if row.why else "")
        table.add_row(text, f"{row.first} of {row.of}", f"[{color}]{row.second} of {row.of}[/]")
    console.print(table)
    if len(rows) > ROWS:
        console.print(f"and {len(rows) - ROWS} more")


def odds(chance: float) -> str:
    if chance < 0.01:
        return "less than once in 100 exams"
    if chance < 0.3:
        return f"about once in {round(1 / chance)} exams"
    if chance < 0.95:
        return f"in about {round(chance * 10)} of 10 exams"
    return "in nearly every exam"
