"""Who is compared with whom: an AI with and without a skill, or one AI with another."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from ads_agent.agents import build_agent, find, offered
from ads_agent.config import Settings
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, NotConfiguredError
from ads_agent.exam.ask import Side
from ads_agent.report.wording import joined
from ads_agent.skills import Skill


def without_and_with(
    app: AppContext, tested: Sequence[Skill], ai: str | None = None
) -> tuple[Side, Side]:
    """The same AI, first without the tested skills, then with them.

    Apart from that, both read the skills that come with Ads Agent and are switched on. The owner's
    own ones stay out unless they are tested: they are about the owner's shop.
    """
    settings = as_if_chosen(app.settings, ai) if ai else app.settings
    shelf = app.skills()
    names = {skill.name for skill in tested}
    base = [s for s in shelf.in_use() if not shelf.is_own(s) and s.name not in names]
    # In their usual order, as in a real review; a skill from a folder comes last.
    known = [s for s in shelf.skills.values() if s in base or s in tested]
    both = [*known, *(s for s in tested if s not in known)]
    it = "it" if len(tested) == 1 else "them"
    return _side(app, settings, base, f"without {it}"), _side(app, settings, both, f"with {it}")


def one_and_another(app: AppContext, other: str) -> tuple[Side, Side]:
    """The AI in use, then another one. Both read the same skills."""
    shelf = app.skills()
    skills = [skill for skill in shelf.in_use() if not shelf.is_own(skill)]
    one = _side(app, app.settings, skills)
    two = _side(app, as_if_chosen(app.settings, other), skills)
    if one.ai == two.ai:
        raise AdsAgentError(f"You use {one.ai} already. Name another one to hold it against.")
    if one.agent.provider == two.agent.provider:  # then the model says it all
        return replace(one, label=one.agent.model), replace(two, label=two.agent.model)
    return one, two


def as_if_chosen(settings: Settings, ai: str) -> Settings:
    """The settings as if the owner had chosen this AI: "claude", or "claude/" and a model."""
    name, _, model = ai.partition("/")
    if name not in (known := [provider.name for provider in offered()]):
        raise AdsAgentError(f'"{name}" is not an AI I can ask. These work: {joined(known)}.')
    section = find(name).settings_in(settings).model_dump(mode="json")
    if model:
        section["model"] = model
    chosen = settings.model_dump(mode="json")
    chosen["agent"]["provider"] = name
    chosen[name] = section
    return Settings.model_validate(chosen)


def _side(app: AppContext, settings: Settings, skills: Sequence[Skill], label: str = "") -> Side:
    provider = find(settings.agent.provider)
    if provider.ready and provider.way_in(app.secrets) is None:
        raise NotConfiguredError(
            f"{provider.label} isn't connected on this computer yet.", command="setup --only model"
        )
    side = Side(
        label=label,
        agent=build_agent(settings, app.secrets),
        skills=tuple(skills),
        settings=provider.settings_in(settings).model_dump(mode="json"),
    )
    return side if label else replace(side, label=side.ai)
