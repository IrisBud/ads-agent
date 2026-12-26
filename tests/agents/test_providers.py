"""One folder per AI company: each describes itself, and the shared code knows no names."""

from __future__ import annotations

import dataclasses
import json
import pkgutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

from ads_agent import agents
from ads_agent.agents import PROVIDERS, Provider, build_agent, find, offered, offered_names
from ads_agent.agents.chatgpt import PROVIDER as CHATGPT
from ads_agent.agents.claude import PROVIDER as CLAUDE
from ads_agent.agents.gemini import PROVIDER as GEMINI
from ads_agent.config import ConfigStore, Paths, Secrets, Settings
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, NotConfiguredError

ROOT = Path(__file__).parents[2]


class TestFolders:
    def test_every_folder_is_in_the_list(self) -> None:
        folders = {m.name for m in pkgutil.iter_modules(agents.__path__) if m.ispkg}
        assert folders == {p.name for p in PROVIDERS}

    @pytest.mark.parametrize("provider", offered(), ids=lambda p: p.name)
    def test_one_that_can_be_chosen_is_complete(self, provider: Provider) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
        extras = project["optional-dependencies"]
        assert provider.name in extras  # start.command and pip add the library by this name
        assert provider.name in extras["all"][0]
        assert provider.settings().model
        assert provider.env and provider.secret.endswith("_api_key")
        assert provider.key_help.startswith(f"{provider.title} needs a key")
        assert "https://" in provider.key_help
        assert (Path(__file__).parent / f"test_{provider.name}.py").exists()

    def test_nobodys_library_is_loaded_before_the_choice(self) -> None:
        """An owner has one company's library, or none. Everything else must still start."""
        code = (
            "import sys, ads_agent.cli, ads_agent.web.server\n"
            "print([m for m in ('anthropic', 'google.adk', 'google.genai', 'openai', 'agents')"
            " if m in sys.modules])"
        )
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert (done.stdout.strip(), done.stderr) == ("[]", "")


class TestChoosing:
    def test_claude_is_the_default(self) -> None:
        agent = build_agent(Settings(), Secrets(anthropic_api_key="sk-ant-test"))
        assert (agent.provider, agent.model) == ("claude", "claude-opus-5-5")

    def test_gemini_when_chosen(self) -> None:
        pytest.importorskip("google.adk")
        settings = Settings.model_validate({"agent": {"provider": "gemini"}})
        agent = build_agent(settings, Secrets(gemini_api_key="g-test"))
        assert (agent.provider, agent.model) == ("gemini", "gemini-3.8-flash")

    def test_a_missing_library_says_what_to_install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import builtins

        real_import = builtins.__import__

        def no_gemini(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "ads_agent.agents.gemini.agent":
                raise ImportError("no google-adk")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_gemini)
        settings = Settings.model_validate({"agent": {"provider": "gemini"}})
        with pytest.raises(NotConfiguredError, match=r"ads-agent\[gemini\]"):
            build_agent(settings, Secrets())

    def test_a_place_that_nobody_has_filled_yet(self, isolated_env: Path) -> None:
        assert not CHATGPT.ready and CHATGPT not in offered()
        app = AppContext(Paths(isolated_env))
        app.settings.agent.provider = "chatgpt"
        CHATGPT.save_key(app.secrets, "sk-test")
        assert not app.has_model()
        with pytest.raises(NotConfiguredError, match="Choose Claude or Gemini") as error:
            app.agent()
        assert "ChatGPT (OpenAI) doesn't work with Ads Agent yet" in str(error.value)
        assert error.value.command == "setup --only model"

    def test_a_name_nobody_knows(self, isolated_env: Path) -> None:
        app = AppContext(Paths(isolated_env))
        app.settings.agent.provider = "hal"
        assert not app.has_model()  # the report still works
        with pytest.raises(NotConfiguredError, match='the AI model "hal"') as error:
            app.agent()
        assert error.value.command == "setup --only model"

    def test_names_for_a_sentence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert offered_names() == "Claude or Gemini"
        ready = dataclasses.replace(CHATGPT, build=lambda settings, key: None)  # type: ignore[arg-type,return-value]
        monkeypatch.setattr(agents, "PROVIDERS", (CLAUDE, GEMINI, ready))
        assert offered_names() == "Claude, Gemini or ChatGPT"
        monkeypatch.setattr(agents, "PROVIDERS", (GEMINI, CHATGPT))
        assert offered_names() == "Gemini"


class TestLibrary:
    def test_is_it_here(self) -> None:
        assert CLAUDE.installed()  # the tests install both
        assert not dataclasses.replace(GEMINI, library="no_such_parent.adk").installed()
        assert not dataclasses.replace(GEMINI, library="no_such_library").installed()


class TestSettingsAndKeys:
    def test_files_from_before_lose_nothing(self, isolated_env: Path) -> None:
        """Up to December 2026 each company had fixed fields in config.py."""
        settings = {
            **Settings().model_dump(mode="json"),
            "agent": {"provider": "gemini", "max_tool_calls": 10},
            "claude": {"model": "claude-x", "effort": "low", "max_output_tokens": 9000},
            "gemini": {"model": "gemini-x", "max_output_tokens": 8000},
        }
        secrets = {
            **Secrets().model_dump(mode="json"),
            "anthropic_api_key": "sk-ant-test",
            "gemini_api_key": None,
        }
        isolated_env.mkdir()
        (isolated_env / "settings.json").write_text(json.dumps(settings))
        (isolated_env / "secrets.json").write_text(json.dumps(secrets))
        app = AppContext(Paths(isolated_env))
        assert CLAUDE.settings_in(app.settings).model_dump() == settings["claude"]
        assert GEMINI.settings_in(app.settings).model == "gemini-x"
        assert (CLAUDE.key_in(app.secrets), GEMINI.key_in(app.secrets)) == ("sk-ant-test", None)
        app.save()
        assert json.loads((isolated_env / "settings.json").read_text()) == settings
        assert json.loads((isolated_env / "secrets.json").read_text()) == secrets

    def test_what_isnt_set_has_its_default(self) -> None:
        settings = Settings.model_validate({"claude": {"effort": "low"}})
        assert CLAUDE.settings_in(settings).model_dump() == {
            "model": "claude-opus-5-5",
            "max_output_tokens": 16000,
            "effort": "low",
        }
        assert GEMINI.settings_in(settings).model == "gemini-3.8-flash"

    def test_a_mistyped_value_is_one_sentence(self) -> None:
        settings = Settings.model_validate({"claude": {"effort": "hihg"}})
        with pytest.raises(AdsAgentError, match=r'The part "claude" in settings\.json') as error:
            CLAUDE.settings_in(settings)
        assert "look at: effort" in str(error.value)

    def test_the_environment_comes_first(self, monkeypatch: pytest.MonkeyPatch) -> None:
        secrets = Secrets(gemini_api_key="file")
        assert GEMINI.key_in(secrets) == "file"
        monkeypatch.setenv("GOOGLE_API_KEY", "google-env")
        assert GEMINI.key_in(secrets) == "google-env"
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-env")
        assert GEMINI.key_in(secrets) == "gemini-env"

    def test_a_new_company_needs_no_new_field(self, isolated_env: Path) -> None:
        store = ConfigStore(Paths(isolated_env))
        secrets = store.load_secrets()
        CHATGPT.save_key(secrets, "sk-test")
        store.save_secrets(secrets)
        assert CHATGPT.key_in(store.load_secrets()) == "sk-test"
        assert (isolated_env / "secrets.json").stat().st_mode & 0o777 == 0o600

    def test_ways_in(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        assert CLAUDE.way_in(Secrets(anthropic_api_key="k")) == "API key"
        assert CLAUDE.way_in(Secrets()) is None and GEMINI.way_in(Secrets()) is None
        monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
        (tmp_path / "configs").mkdir()
        (tmp_path / "configs" / "default.json").write_text("{}")
        assert CLAUDE.way_in(Secrets()) == "Console sign-in"
        monkeypatch.setattr(Provider, "installed", lambda self: False)
        assert CLAUDE.way_in(Secrets()) is None  # only its library can use that sign-in


def test_find() -> None:
    assert find("gemini") is GEMINI
