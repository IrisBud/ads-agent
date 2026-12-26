"""One skill, read from its folder.

``SKILL.md`` starts with a few lines of YAML (name, description), then comes plain text for the
model. Nothing else in the folder is read, and nothing is ever run.

The model gets what a person sees who reads the skill: notes in ``<!-- -->`` and invisible
characters are left out, so nobody can hide something in there.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ads_agent.errors import AdsAgentError

FILE = "SKILL.md"
NAME = re.compile(r"(?=.{1,64}\Z)[a-z0-9]+(-[a-z0-9]+)*")
MAX_WORDS = 2000  # the model reads every word in every review, and the owner pays for it
_HEAD = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*(?:\n(.*))?\Z", re.DOTALL)
_NOTE = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)


class SkillError(AdsAgentError):
    """A folder that can't be used as a skill, and why."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str
    """What the model reads."""
    folder: Path
    head: dict[str, Any]
    """The lines at the top, as they are in the file."""
    hidden: bool
    """Whether the file has something that a reader doesn't see."""

    @property
    def words(self) -> int:
        return len(self.text.split())


def read(folder: Path) -> Skill:
    """The skill in this folder. The folder's name is the skill's name."""
    head, body = _parts(folder / FILE)
    description = str(head.get("description") or "").strip()
    if not description:
        raise SkillError(
            "The description at the top is still empty. One or two sentences: what does it know, "
            "and when does it help?"
        )
    text = visible(body).strip()
    if not any(line.strip("-* ") for line in text.splitlines() if not line.startswith("#")):
        raise SkillError("There is no text under the lines at the top yet.")
    skill = Skill(folder.name, description, text, folder, head, hidden=visible(body) != body)
    if skill.words > MAX_WORDS:
        raise SkillError(
            f"It is too long: {skill.words:,} words, and {MAX_WORDS:,} is the most. The model "
            "reads all of it every time, and you pay for that."
        )
    return skill


def visible(text: str) -> str:
    """The text as a reader sees it: no notes, no invisible characters."""
    return "".join(c for c in _NOTE.sub("", text) if unicodedata.category(c) != "Cf")


def _parts(path: Path) -> tuple[dict[str, Any], str]:
    """The lines at the top of the file, and the text below them."""
    try:
        found = _HEAD.match(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise SkillError(f"There is no file {FILE} in it.") from exc
    except UnicodeDecodeError as exc:
        raise SkillError(f"{FILE} isn't plain text. Save it as plain text.") from exc
    if not found:
        raise SkillError(
            f"{FILE} has to start with a line of three hyphens (---), then the name and the "
            "description, then three hyphens again."
        )
    try:
        head = yaml.safe_load(found[1])
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"Line {mark.line + 2}" if mark else "A line at the top"
        raise SkillError(
            f'{where} can\'t be read. A text with a colon in it needs straight quotes: "like this".'
        ) from exc
    if not isinstance(head, dict):
        raise SkillError('The lines at the top need a name each, like description: "…".')
    return head, found[2] or ""
