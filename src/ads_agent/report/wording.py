"""Money, counts, dates and lists of names, the way a report says them and an owner types them."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable

from pydantic import BaseModel, Field


class Table(BaseModel):
    label: str = Field(description="What it lists, like '5 searches'")
    columns: list[str]
    rows: list[list[str]]
    more: int = Field(0, description="Rows left out")


def money(value: float, currency: str) -> str:
    """'$1,394', '$7.75', '1,394 EUR'."""
    digits = 0 if abs(value) >= 100 or value == int(value) else 2
    number = f"{value:,.{digits}f}"
    return f"${number}" if currency == "USD" else f"{number} {currency}"


def amount(text: str) -> float | None:
    """'$1,500', '1500.50' or '1 500' as a number, None when empty."""
    digits = re.sub(r"[\s$€£]", "", text)
    if not digits:
        return None
    digits = re.sub(r",(?=\d{3}(\D|$))", "", digits)  # thousands
    if not re.fullmatch(r"\d{1,8}([.,]\d{1,2})?", digits):
        raise ValueError("Please write a number, like 1500.")
    return float(digits.replace(",", ".")) or None


def many(count: float, one: str, more: str | None = None) -> str:
    """'1 lead', '15 leads'."""
    return f"{count:,.10g} {one if count == 1 else (more or one + 's')}"


def day(date: dt.date) -> str:
    """'Dec 6'."""
    return f"{date:%b} {date.day}"


DAY_FORMS = ("%Y-%m-%d", "%m %d %Y", "%m %d %y", "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y")


def a_day(text: str, today: dt.date) -> dt.date:
    """'Jan 31', '1/31', '1/31/2027' or '2027-01-31'. Without a year it is the next one."""
    typed = " ".join(re.sub(r"[.,/]", " ", text).split())
    for form in DAY_FORMS:
        for written in (typed, f"{typed} {today.year}", f"{typed} {today.year + 1}"):
            try:
                found = dt.datetime.strptime(written, form).date()
            except ValueError:
                continue
            if written == typed or found >= today:
                return found
    raise ValueError(f"Please write the day like {day(today)} or {today}.")


def dates(start: dt.date, end: dt.date) -> str:
    """'Dec 6', 'Nov 25 to Dec 22'."""
    return day(start) if start == end else f"{day(start)} to {day(end)}"


def quoted(names: Iterable[object]) -> str:
    """ "'a', 'b' and 'c'"."""
    return joined([f"'{name}'" for name in names])


def joined(parts: list[str]) -> str:
    """'a, b and c'."""
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def sentence(text: str) -> str:
    """'pause it' -> 'Pause it.'"""
    end = "" if text.endswith((".", "!", "?")) else "."
    return f"{text[:1].upper()}{text[1:]}{end}" if text else ""
