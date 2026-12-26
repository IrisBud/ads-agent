"""All skills on this computer, and which ones the model reads."""

from __future__ import annotations

from pathlib import Path

from ads_agent.config import SkillSettings
from ads_agent.errors import AdsAgentError
from ads_agent.skills.skill import FILE, NAME, Skill, SkillError, read
from ads_agent.storage.files import write_text

ON_FROM_THE_START = ("small-shop-google-ads", "wrap-shop-google-ads")
"""Of the skills that come with Ads Agent. A new one stays off until a maintainer adds it here,
or an owner switches it on."""

TEMPLATE = "TEMPLATE.md"


def shipped_folder() -> Path:
    """The skills that come with Ads Agent: in the package, or at the top of the repository."""
    in_the_package = Path(__file__).parent / "shipped"  # put there by the build, see pyproject.toml
    return in_the_package if in_the_package.is_dir() else Path(__file__).parents[3] / "skills"


class Shelf:
    """First the skills that come with Ads Agent, then the owner's own. The model reads them in
    this order. An own skill with the name of one of ours takes its place."""

    def __init__(self, own: Path, chosen: SkillSettings, shipped: Path | None = None) -> None:
        self.own = own
        self.chosen = chosen
        self.shipped = shipped or shipped_folder()
        self.skills: dict[str, Skill] = {}
        self.broken: dict[str, str] = {}
        folders = [path.parent for path in sorted(self.shipped.glob(f"*/*/{FILE}"))]
        if own.is_dir():
            folders += sorted(p for p in own.iterdir() if p.is_dir() and p.name[0] != ".")
        for folder in folders:
            try:
                skill = read(folder)
            except SkillError as error:
                self.broken[folder.name] = str(error)
            else:
                self.skills.pop(skill.name, None)
                self.skills[skill.name] = skill

    def is_own(self, skill: Skill) -> bool:
        return skill.folder.parent == self.own

    def is_on(self, skill: Skill) -> bool:
        """An own skill is on, because the owner put it there. Until they say otherwise."""
        if skill.name in self.chosen.on or skill.name in self.chosen.off:
            return skill.name in self.chosen.on
        return self.is_own(skill) or skill.name in ON_FROM_THE_START

    def in_use(self) -> list[Skill]:
        """What the model reads."""
        return [skill for skill in self.skills.values() if self.is_on(skill)]

    def switch(self, name: str, on: bool) -> None:
        """Only what differs from the start is written down, so new defaults reach everybody."""
        skill = self.find(name)
        for names in (self.chosen.on, self.chosen.off):
            if name in names:
                names.remove(name)
        if self.is_on(skill) != on:
            (self.chosen.on if on else self.chosen.off).append(name)

    def find(self, name: str) -> Skill:
        if name in self.skills:
            return self.skills[name]
        if name in self.broken:
            raise SkillError(self.broken[name])
        raise AdsAgentError(f'There is no skill called "{name}".', command="skills")

    def start_new(self, name: str) -> Path:
        """A folder for a skill of the owner's own, with the template in it."""
        if not NAME.fullmatch(name):
            raise SkillError("A name has small letters, numbers and hyphens in it, like my-shop.")
        path = self.own / name / FILE
        if path.parent.exists():
            raise SkillError(f"You already have that one: {path}")
        template = (self.shipped / TEMPLATE).read_text(encoding="utf-8")
        write_text(path, template.replace("name: NAME", f"name: {name}", 1))
        return path
