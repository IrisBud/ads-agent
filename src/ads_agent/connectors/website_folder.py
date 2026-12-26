"""The website's code as a folder on this computer: the files GitHub would list.

Uses ``git ls-files`` when the folder is a git checkout (so ignored build output is
left out), and a plain walk otherwise. Read-only: nothing in the folder is changed.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from ads_agent.errors import NotConfiguredError

SKIP_DIRS = {".git", "node_modules", "dist", "build", ".next", ".cache", ".venv", "__pycache__"}


class WebsiteFolder:
    def __init__(self, path: Path) -> None:
        self.path = path.expanduser()

    @property
    def name(self) -> str:
        return self.path.name

    def list_files(self) -> list[str]:
        if not self.path.is_dir():
            raise NotConfiguredError(f"Website folder not found: {self.path}")
        if (self.path / ".git").exists():
            try:
                out = subprocess.run(
                    ["git", "-C", str(self.path), "ls-files"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=30,
                ).stdout
                return sorted(line for line in out.splitlines() if line)
            except (OSError, subprocess.SubprocessError):
                pass  # no git on this computer: walk instead
        files = []
        for root, dirs, names in os.walk(self.path):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in names:
                files.append(str((Path(root) / name).relative_to(self.path)))
        return sorted(files)
