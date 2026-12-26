"""Get the library of the chosen company's model.

Only the chosen company's library is installed. Started with ``start.command``, Ads Agent has
its own uv in the folder ``.tools`` and fetches the library itself, exactly as written down in
``uv.lock``. Installed with pip, the owner adds it with pip.
"""

from __future__ import annotations

import importlib
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from ads_agent.agents.provider import Provider
from ads_agent.command import START_SCRIPT
from ads_agent.errors import AdsAgentError, NotConfiguredError


def missing(provider: Provider) -> NotConfiguredError:
    if START_SCRIPT in os.environ:
        return NotConfiguredError(
            f"The library for {provider.label} isn't here yet.", command="setup --only model"
        )
    return NotConfiguredError(
        f'{provider.label} isn\'t installed. Run: pip install "ads-agent[{provider.name}]"'
    )


def fetch(provider: Provider, say: Callable[[str], None]) -> None:
    """Add the library to Ads Agent's own folder, for now and for every later start."""
    if START_SCRIPT not in os.environ:
        raise missing(provider)
    folder = Path(os.environ[START_SCRIPT]).parent
    say(f"Getting the library for {provider.label}. This can take a minute.")
    uv = [str(folder / ".tools" / "uv"), "sync", "--project", str(folder)]
    # --inexact: leave everything else in place, this very program is running from there.
    done = subprocess.run([*uv, "--frozen", "--no-dev", "--inexact", "--extra", provider.name])
    if done.returncode:
        raise AdsAgentError(
            "The download didn't work. Check your internet connection, then try again."
        )
    # start.command reads it
    (folder / ".tools" / "model").write_text(provider.name, encoding="utf-8")
    importlib.invalidate_caches()
