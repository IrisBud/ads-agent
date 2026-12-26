"""What wrap shops sell, in the words people search for.

General trade knowledge only: nothing here comes from a real shop's account. The owner
ticks the services they offer; the report then says of each costly search whether it looks
like a customer. It is a hint for the owner's eye. Nothing is blocked because of it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ShopService:
    name: str
    words: tuple[str, ...]


SERVICES: dict[str, ShopService] = {
    "color_wraps": ShopService(
        "Color change wraps",
        ("car wrap", "car wraps", "vinyl wrap", "vinyl wraps", "color change", "full wrap"),
    ),
    "commercial_wraps": ShopService(
        "Business and fleet wraps",
        ("fleet", "commercial wrap", "van wrap", "trailer wrap", "food truck", "box truck"),
    ),
    "ppf": ShopService(
        "Paint protection film (PPF)",
        ("ppf", "paint protection", "clear bra", "protective film"),
    ),
    "tint": ShopService("Window tint", ("tint", "tints", "tinting", "window film")),
    "ceramic": ShopService("Ceramic coating", ("ceramic coating", "ceramic coat", "nano coating")),
    "detailing": ShopService(
        "Detailing and paint correction",
        ("detailing", "auto detail", "car detail", "paint correction", "car wash", "buffing"),
    ),
    "signs": ShopService("Signs and decals", ("signs", "decal", "decals", "banner", "lettering")),
    "wheels": ShopService(
        "Wheels and powder coating",
        ("powder coat", "powder coating", "rim repair", "wheel repair", "caliper painting"),
    ),
}

# Searches that rarely come from someone who wants a shop to do the work.
RARELY_CUSTOMERS: dict[str, tuple[str, ...]] = {
    "Wants to do it themselves": (
        "diy",
        "how to",
        "yourself",
        "kit",
        "kits",
        "tutorial",
        "roll",
        "rolls",
        "amazon",
        "ebay",
        "walmart",
        "supplies",
        "wholesale",
    ),
    "Looks for work or training": (
        "jobs",
        "hiring",
        "salary",
        "careers",
        "training",
        "course",
        "courses",
        "classes",
        "certification",
    ),
    "Looks for something free": ("free", "template", "templates", "mockup", "simulator"),
}
WANTS_A_PRICE = {"quote", "quotes", "estimate", "estimates"}  # "free quote" is a customer


def looks_like(search: str, offered: list[str]) -> str | None:
    """Why this search may not be a customer, or None. ``offered`` empty: not answered yet."""
    words = _words(search)
    if WANTS_A_PRICE & set(words):
        words = [word for word in words if word != "free"]
    for reason, phrases in RARELY_CUSTOMERS.items():
        if any(_has(words, phrase) for phrase in phrases):
            return reason
    named = services_in(search)
    if offered and named and not set(named) & set(offered):
        return f"You don't offer this: {SERVICES[named[0]].name}"
    return None


def services_in(search: str) -> list[str]:
    """The services a search names, as keys of ``SERVICES``."""
    words = _words(search)
    return [k for k, s in SERVICES.items() if any(_has(words, phrase) for phrase in s.words)]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _has(words: list[str], phrase: str) -> bool:
    wanted = phrase.split()
    return any(words[i : i + len(wanted)] == wanted for i in range(len(words)))
