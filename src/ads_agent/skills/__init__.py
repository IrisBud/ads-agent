"""Skills: what people learned about running ads, as text the model reads before it judges.

A skill is a folder with a ``SKILL.md`` in the open format of https://agentskills.io, so the same
folder also works in other apps that know the format.

- ``skill.py`` reads one folder.
- ``shelf.py`` has all of them, those that come with Ads Agent (the folder ``skills/`` at the top
  of the repository) and the owner's own (``~/.ads-agent/skills/``), and knows which are in use.
- ``check.py`` says what is missing before one can be shared.
"""

from __future__ import annotations

from ads_agent.skills.shelf import Shelf
from ads_agent.skills.skill import Skill, SkillError

__all__ = ["Shelf", "Skill", "SkillError"]
