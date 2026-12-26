from __future__ import annotations

import datetime as dt
import stat
from pathlib import Path

import pytest

from ads_agent.config import ConfigStore, GitHubSettings, Paths, Rules, Secrets, Settings
from ads_agent.errors import AdsAgentError
from ads_agent.storage.audit import AuditLog
from ads_agent.storage.files import read_json, write_json
from ads_agent.storage.workspace import Workspace, new_run_id


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class TestConfig:
    def test_paths_follow_env(self, isolated_env: Path) -> None:
        paths = Paths.from_env()
        assert paths.home == isolated_env
        assert paths.settings == isolated_env / "settings.json"
        assert paths.runs == isolated_env / "runs"

    def test_missing_files_give_defaults(self, isolated_env: Path) -> None:
        store = ConfigStore(Paths(isolated_env))
        settings = store.load_settings()
        assert settings.google_ads is None
        assert settings.agent.provider == "claude"
        assert settings.rules == Rules()
        assert store.load_secrets() == Secrets()

    def test_round_trip(self, isolated_env: Path) -> None:
        store = ConfigStore(Paths(isolated_env))
        settings = Settings(github=GitHubSettings(repo="example/site"))
        settings.rules.protected_keywords = ["cybertruck"]
        store.save_settings(settings)
        assert store.load_settings() == settings

    def test_secrets_are_private(self, isolated_env: Path) -> None:
        store = ConfigStore(Paths(isolated_env))
        store.save_secrets(Secrets(github_token="gh-test"))
        assert mode(isolated_env / "secrets.json") == 0o600
        assert mode(isolated_env) == 0o700
        assert store.load_secrets().github_token == "gh-test"

    def test_env_vars_win_over_file(self, monkeypatch: pytest.MonkeyPatch) -> None:
        secrets = Secrets(github_token="from-file")
        assert secrets.github() == "from-file"
        monkeypatch.setenv("GITHUB_TOKEN", "from-env")
        assert secrets.github() == "from-env"


class TestFiles:
    def test_write_json_is_atomic_and_readable(self, tmp_path: Path) -> None:
        target = tmp_path / "a" / "data.json"
        write_json(target, {"x": 1})
        write_json(target, Rules())
        assert read_json(target)["max_budget_change_pct"] == 20
        assert list(target.parent.iterdir()) == [target]  # no .tmp left behind


class TestWorkspace:
    def test_run_ids_sort_by_time(self) -> None:
        early = new_run_id(dt.datetime(2026, 12, 1, 9, 0, 0))
        late = new_run_id(dt.datetime(2026, 12, 2, 9, 0, 0))
        assert early.startswith("20261201-090000-")
        assert early < late

    def test_create_list_and_get(self, tmp_path: Path) -> None:
        workspace = Workspace(tmp_path / "runs")
        with pytest.raises(AdsAgentError, match="No runs yet"):
            workspace.get_run()
        first = workspace.create_run()
        first.save("report.md", "# hi")
        first.save("data.json", {"a": 1})
        assert first.has("report.md")
        assert first.path("report.md").read_text() == "# hi"
        assert workspace.get_run("latest").id == first.id
        assert workspace.get_run(first.id).id == first.id
        with pytest.raises(AdsAgentError, match="No run named"):
            workspace.get_run("nope")
        with pytest.raises(AdsAgentError, match=r"has no plan\.json"):
            first.load("plan.json", Rules)


class TestAudit:
    def test_append_and_read(self, tmp_path: Path) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        assert log.read() == []
        log.record("dry_run_ok", change_id="chg-001", operation={"x": 1})
        log.record("applied", change_id="chg-001")
        entries = log.read()
        assert [e["event"] for e in entries] == ["dry_run_ok", "applied"]
        assert entries[0]["operation"] == {"x": 1}
        assert entries[0]["at"].endswith("+00:00")
