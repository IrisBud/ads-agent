"""``start.command``, and what the tool does differently when it was started with it."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ads_agent.agents import build_agent, library
from ads_agent.agents.claude import PROVIDER as CLAUDE
from ads_agent.agents.gemini import PROVIDER as GEMINI
from ads_agent.command import START_SCRIPT, command
from ads_agent.config import Secrets, Settings
from ads_agent.errors import AdsAgentError, NotConfiguredError

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "start.command"


class TestScript:
    def test_can_be_double_clicked_and_is_plain_sh(self) -> None:
        assert SCRIPT.stat().st_mode & stat.S_IXUSR
        assert SCRIPT.read_text("utf-8").startswith("#!/bin/sh\n")
        assert subprocess.run(["sh", "-n", str(SCRIPT)]).returncode == 0

    def test_what_it_downloads_is_never_committed(self) -> None:
        assert ".tools/" in (ROOT / ".gitignore").read_text("utf-8").splitlines()

    @pytest.fixture
    def folder(self, tmp_path: Path) -> Path:
        """A folder with a space in its name, where uv is already in place (a stand-in)."""
        folder = tmp_path / "my shop" / "ads-agent"
        (folder / ".tools").mkdir(parents=True)
        (folder / "start.command").write_text(SCRIPT.read_text("utf-8"), "utf-8")
        version = re.search(r"^UV_VERSION=(\S+)$", SCRIPT.read_text("utf-8"), re.MULTILINE)
        assert version
        uv = folder / ".tools" / "uv"
        uv.write_text(
            f'#!/bin/sh\n[ "$1" = --version ] && {{ echo "uv {version[1]} (x)"; exit; }}\n'
            'echo "start: $ADS_AGENT_START"\necho "env: $UV_PROJECT_ENVIRONMENT"\n'
            'for word in "$@"; do echo "[$word]"; done\nexit 3\n',
            "utf-8",
        )
        uv.chmod(0o755)
        return folder

    def run(self, folder: Path, *args: str) -> list[str]:
        """What uv was asked to do."""
        script = [str(folder / "start.command"), *args]
        done = subprocess.run(["sh", *script], capture_output=True, text=True, cwd="/")
        assert done.returncode == 3, done.stderr  # the program's own exit code comes through
        return done.stdout.splitlines()

    def test_opens_the_page_when_nothing_else_is_asked(self, folder: Path) -> None:
        lines = self.run(folder)
        real = folder.resolve()
        assert lines[:2] == [f"start: {real}/start.command", f"env: {real}/.tools/env"]
        assert lines[2:] == [
            "[run]",
            "[--project]",
            f"[{real}]",
            "[--frozen]",
            "[--no-dev]",
            "[ads-agent]",
            "[start]",
        ]

    def test_passes_other_commands_on_and_keeps_the_models_library(self, folder: Path) -> None:
        (folder / ".tools" / "model").write_text("claude")
        lines = self.run(folder, "apply", "-c", "chg 1")
        assert lines[7:] == [
            "[--extra]",
            "[claude]",
            "[ads-agent]",
            "[apply]",
            "[-c]",
            "[chg 1]",
        ]


class TestLibrary:
    @pytest.fixture
    def started(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        """Started with the script; records what uv is asked to do."""
        monkeypatch.setenv(START_SCRIPT, str(tmp_path / "start.command"))
        (tmp_path / ".tools").mkdir()
        self.code = 0
        calls: list[list[str]] = []

        def run(args: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            return subprocess.CompletedProcess(args, self.code)

        monkeypatch.setattr(library.subprocess, "run", run)
        return calls

    def test_is_fetched_once_and_noted_for_later_starts(
        self, started: list[list[str]], tmp_path: Path
    ) -> None:
        said: list[str] = []
        library.fetch(GEMINI, said.append)
        assert started[0][:2] == [str(tmp_path / ".tools" / "uv"), "sync"]
        assert started[0][-3:] == ["--inexact", "--extra", "gemini"]
        assert (tmp_path / ".tools" / "model").read_text() == "gemini"
        assert "Gemini (Google)" in said[0]

    def test_a_failed_download_changes_nothing(
        self, started: list[list[str]], tmp_path: Path
    ) -> None:
        self.code = 2
        with pytest.raises(AdsAgentError, match="Check your internet connection"):
            library.fetch(CLAUDE, lambda text: None)
        assert not (tmp_path / ".tools" / "model").exists()

    def test_with_pip_the_owner_adds_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(START_SCRIPT, raising=False)
        with pytest.raises(NotConfiguredError, match=r'pip install "ads-agent\[claude\]"'):
            library.fetch(CLAUDE, lambda text: None)

    def test_a_missing_library_names_the_way_to_get_it(
        self, started: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_library(*args: Any) -> Any:
            raise ImportError("anthropic")

        monkeypatch.setattr("ads_agent.agents.claude.agent.ClaudeReviewAgent", no_library)
        with pytest.raises(NotConfiguredError) as info:
            build_agent(Settings(), Secrets())
        assert info.value.command == "setup --only model"


@pytest.mark.skipif(os.name == "nt", reason="the script is for a Mac or Linux")
def test_messages_name_the_script(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(START_SCRIPT, "/Users/me/my shop/start.command")
    assert command("apply") == "sh '/Users/me/my shop/start.command' apply"
