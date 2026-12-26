"""The command to type, spelled the way this owner can type it.

Started from the downloaded folder, there is no ``ads-agent`` command on the computer: the
start script is the command. It says where it is in ``ADS_AGENT_START``, and every message
then names the script.
"""

from __future__ import annotations

import os
import shlex

START_SCRIPT = "ADS_AGENT_START"


def command(args: str) -> str:
    """``command("setup")`` → 'ads-agent setup' or 'sh /Users/me/ads-agent/start.command setup'."""
    script = os.environ.get(START_SCRIPT)
    if not script:
        return f"ads-agent {args}"
    run = f'"{script}"' if os.name == "nt" else f"sh {shlex.quote(script)}"
    return f"{run} {args}"
