"""What is missing before a skill can be shared with other shops.

``ads-agent skills check`` runs this, and so do the tests for every skill in the repository. A
person still reads each one: code can't tell whether advice is good.
"""

from __future__ import annotations

import re

from ads_agent.skills.skill import FILE, NAME, Skill

MAX_DESCRIPTION = 1024  # of the open format
MAX_SHARED_WORDS = 1000
RESERVED = ("claude", "anthropic")  # Anthropic's apps refuse a skill with these in its name
TAG = re.compile(r"</?[a-z][^>\n]*>?", re.IGNORECASE)
PRIVATE = {
    "an email address": re.compile(r"[\w.+-]+@[\w-]+\.\w+"),
    "a phone number or an account number": re.compile(
        r"(?<!\d)(?:\+?\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)"
    ),
    "an amount of money": re.compile(
        r"[$€£¥]\s?\d|\b\d[\d.,]*\s?(?:dollars?|euros?|usd|eur)\b", re.IGNORECASE
    ),
}


def problems(skill: Skill) -> list[str]:
    """One sentence for each thing to fix. Empty means ready to share."""
    found: list[str] = []
    if skill.head.get("name") != skill.name:
        found.append(f"The name at the top and the folder's name differ. Make both: {skill.name}")
    if not NAME.fullmatch(skill.name) or any(word in skill.name for word in RESERVED):
        found.append(
            "The name may only have small letters, numbers and single hyphens, at most 64 "
            f"characters, and none of these words: {', '.join(RESERVED)}."
        )
    if len(skill.description) > MAX_DESCRIPTION:
        found.append(f"The description is longer than {MAX_DESCRIPTION} characters.")
    if skill.words > MAX_SHARED_WORDS:
        found.append(
            f"It has {skill.words:,} words. For sharing, {MAX_SHARED_WORDS:,} is the most: every "
            "shop pays for them in every review."
        )
    metadata = skill.head.get("metadata")
    if not (isinstance(metadata, dict) and str(metadata.get("based-on") or "").strip()):
        found.append(
            "Say where you know it from: at the top, under metadata, in the line based-on."
        )
    if skill.hidden:
        found.append(
            "Take out the notes (<!-- … -->) and invisible characters. Whoever reads the skill "
            "has to see everything that is in it."
        )
    if tag := TAG.search(skill.text):
        found.append(f"Write plain text, without anything in angle brackets: {tag[0]}")
    for what, pattern in PRIVATE.items():
        if match := pattern.search(f"{skill.description}\n{metadata}\n{skill.text}"):
            found.append(f"It has {what} in it: {match[0]}. Take it out.")
    others = sorted(p.name for p in skill.folder.iterdir() if p.name not in (FILE, ".DS_Store"))
    if others:
        found.append(f"Only {FILE} belongs in the folder. Take out: {', '.join(others)}.")
    return found
