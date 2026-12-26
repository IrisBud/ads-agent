"""What an AI company's folder tells the rest of the program about itself.

Each folder in here (``claude/``, ``gemini/``, ``chatgpt/``) fills in a ``PROVIDER`` in its
``__init__.py``. The setup, the status and the page read it before the owner has chosen anyone,
so it must not load the company's library. Only ``build`` does.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from ads_agent.config import Secrets, Settings
from ads_agent.errors import AdsAgentError

if TYPE_CHECKING:
    from ads_agent.agents.base import ReviewAgent


class ModelSettings(BaseModel):
    """The company's own section in settings.json. Its folder names the model and can add more."""

    model: str
    max_output_tokens: int = 16000


@dataclass(frozen=True)
class SignIn:
    """A way in without a key, such as a sign-in in the browser that the library finds itself."""

    name: str
    is_here: Callable[[], bool]


@dataclass(frozen=True)
class Provider:
    """One AI company.

    name:      the folder's name, the value in settings.json and the extra in pyproject.toml
    library:   the module that is there once the extra is installed
    settings:  its section in settings.json, with the defaults
    secret:    what its key is called in secrets.json
    env:       environment variables that can hold the key; the first one that is set wins
    key_help:  how a shop owner gets a key, step by step
    small:     a small, quick model to try things out with, once somebody has seen it work
    build:     makes the agent from the settings and the key; None while nobody has written it
    """

    name: str
    title: str
    company: str
    library: str
    settings: type[ModelSettings]
    secret: str
    env: tuple[str, ...]
    key_help: str = ""
    small: str = ""
    sign_in: SignIn | None = None
    build: Callable[[Any, str | None], ReviewAgent] | None = None

    @property
    def label(self) -> str:
        return f"{self.title} ({self.company})"

    @property
    def ready(self) -> bool:
        """Whether an owner can choose it."""
        return self.build is not None

    def installed(self) -> bool:
        """Whether its library is on this computer."""
        try:
            return importlib.util.find_spec(self.library) is not None
        except ModuleNotFoundError:  # not even its parent package
            return False

    def settings_in(self, settings: Settings) -> ModelSettings:
        """Its section of settings.json. What isn't there has its default."""
        section = (settings.model_extra or {}).get(self.name, {})
        try:
            return self.settings.model_validate(section)
        except ValidationError as exc:
            wrong = ", ".join(sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]}))
            raise AdsAgentError(
                f'The part "{self.name}" in settings.json can\'t be used'
                + (f" (look at: {wrong})" if wrong else "")
                + ". If you edited it by hand, undo that edit."
            ) from exc

    def key_in(self, secrets: Secrets) -> str | None:
        """The owner's key: from the environment, else the saved one."""
        from_env = (os.environ.get(name) for name in self.env)
        return next((key for key in from_env if key), None) or getattr(secrets, self.secret, None)

    def save_key(self, secrets: Secrets, key: str) -> None:
        setattr(secrets, self.secret, key)

    def way_in(self, secrets: Secrets) -> str | None:
        """How this computer gets in, or None: "API key", or the name of a sign-in."""
        if self.key_in(secrets):
            return "API key"
        if self.sign_in and self.installed() and self.sign_in.is_here():
            return self.sign_in.name
        return None
