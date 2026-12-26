"""How the wizard talks to the person. Tests pass a scripted prompter instead."""

from __future__ import annotations

from typing import Protocol

from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm, IntPrompt, Prompt

SHORT_LIST = 9  # above that, "[1/2/3/...]" behind the question is only noise


class Prompter(Protocol):
    def say(self, text: str) -> None: ...
    def ask(self, question: str, *, default: str | None = None, secret: bool = False) -> str: ...
    def confirm(self, question: str, *, default: bool = True) -> bool: ...
    def choose(self, question: str, options: list[str], *, default: int = 0) -> int: ...


class RichPrompter:
    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def say(self, text: str) -> None:
        self.console.print(text)

    def ask(self, question: str, *, default: str | None = None, secret: bool = False) -> str:
        if default is None:
            return Prompt.ask(question, password=secret, console=self.console).strip()
        answer = Prompt.ask(
            question,
            default=default,
            show_default=bool(default),  # not "()" when Enter just skips
            password=secret,
            console=self.console,
        )
        return answer.strip()

    def confirm(self, question: str, *, default: bool = True) -> bool:
        return Confirm.ask(question, default=default, console=self.console)

    def choose(self, question: str, options: list[str], *, default: int = 0) -> int:
        """``default`` is what Enter picks: put the best or the current one there."""
        for number, option in enumerate(options, start=1):
            self.console.print(f"  [bold]{number}[/bold]. {escape(option)}")
        answer = IntPrompt.ask(
            question,
            choices=[str(n) for n in range(1, len(options) + 1)],
            show_choices=len(options) <= SHORT_LIST,
            default=default + 1,
            console=self.console,
        )
        return answer - 1
