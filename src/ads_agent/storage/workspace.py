"""Runs on disk. Each run is one folder, so every step can be inspected and re-run.

runs/<run_id>/snapshot.json      what was read from the accounts (exact facts)
runs/<run_id>/changes.json       earlier changes, and whether each one helped
runs/<run_id>/findings.json      what the code checks found
runs/<run_id>/page_checks.json   live checks of final URLs
runs/<run_id>/plan.json          proposed changes, their status and results
runs/<run_id>/report.md          the human-readable summary
runs/<run_id>/trace.json         model, tokens and timings of the run
"""

from __future__ import annotations

import datetime as dt
import secrets
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from ads_agent.errors import AdsAgentError
from ads_agent.storage.files import read_json, write_json, write_text

M = TypeVar("M", bound=BaseModel)


def new_run_id(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    return now.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


class Run:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    @property
    def id(self) -> str:
        return self.folder.name

    def path(self, name: str) -> Path:
        return self.folder / name

    def has(self, name: str) -> bool:
        return self.path(name).exists()

    def save(self, name: str, data: object) -> Path:
        target = self.path(name)
        if isinstance(data, str):
            write_text(target, data)
        else:
            write_json(target, data)
        return target

    def load(self, name: str, model: type[M]) -> M:
        if not self.has(name):
            raise AdsAgentError(f"Run {self.id} has no {name} yet.")
        return model.model_validate(read_json(self.path(name)))


class Workspace:
    def __init__(self, runs_dir: Path) -> None:
        self.runs_dir = runs_dir

    def create_run(self) -> Run:
        folder = self.runs_dir / new_run_id()
        folder.mkdir(parents=True, exist_ok=False)
        return Run(folder)

    def list_runs(self) -> list[Run]:
        if not self.runs_dir.exists():
            return []
        return [Run(p) for p in sorted(self.runs_dir.iterdir()) if p.is_dir()]

    def get_run(self, run_id: str | None = None) -> Run:
        """A run by id, or the newest one when run_id is None or 'latest'."""
        runs = self.list_runs()
        if not runs:
            raise AdsAgentError("No runs yet.", command="run")
        if run_id in (None, "latest"):
            return runs[-1]
        for run in runs:
            if run.id == run_id:
                return run
        raise AdsAgentError(f"No run named {run_id}.", command="runs")
