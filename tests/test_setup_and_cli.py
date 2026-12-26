"""The first-launch wizard and the command line."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from ads_agent import cli, pipeline
from ads_agent.agents import Provider, library
from ads_agent.agents.claude import PROVIDER as CLAUDE
from ads_agent.agents.claude import ClaudeSettings
from ads_agent.agents.claude.agent import NO_CREDENTIAL, ClaudeReviewAgent
from ads_agent.agents.gemini import PROVIDER as GEMINI
from ads_agent.changes.models import Change, Plan
from ads_agent.config import ConfigStore, GoogleOAuthClient, GoogleToken, Paths
from ads_agent.connectors.google_auth import (
    SCOPE_BUSINESS_PROFILE,
    SCOPE_GOOGLE_ADS,
    SCOPE_SEARCH_CONSOLE,
)
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, AuthError, NotConfiguredError
from ads_agent.setup.prompter import RichPrompter
from ads_agent.setup.wizard import Wizard
from tests.fakes import (
    BusyAgent,
    FakeAnthropic,
    FakeWorld,
    ScriptedPrompter,
    claude_answer,
    http_client,
    noon,
)


@pytest.fixture
def fresh_app(isolated_env: Path, world: FakeWorld) -> AppContext:
    """Like the real thing: Claude works once there is a key, and not before."""
    app = AppContext(Paths(isolated_env), http=world.client())
    fake = FakeAnthropic()

    def agent() -> ClaudeReviewAgent:
        if not CLAUDE.key_in(app.secrets):
            raise NotConfiguredError(NO_CREDENTIAL)
        return ClaudeReviewAgent(ClaudeSettings(), None, client=fake)

    app.agent = agent  # type: ignore[method-assign]
    return app


def fake_sign_in(scopes_seen: list[list[str]]) -> Any:
    """Each sign-in is another Google login: r1/a1, then r2/a2, ..."""

    def sign_in(client: Any, scopes: list[str], http: Any, **kwargs: Any) -> GoogleToken:
        scopes_seen.append(scopes)
        n = len(scopes_seen)
        return GoogleToken(
            refresh_token=f"r{n}", access_token=f"a{n}", expires_at=4_000_000_000, scopes=scopes
        )

    return sign_in


def only_second_login(monkeypatch: pytest.MonkeyPatch, client: str, method: str) -> None:
    """The first Google login has nothing of this service, the second one has."""
    from ads_agent.setup import google as google_mod

    connector = getattr(google_mod, client)
    real = getattr(connector, method)

    def answer(self: Any) -> Any:
        return real(self) if self._tokens.access_token() == "a2" else []

    monkeypatch.setattr(connector, method, answer)


class TestWizard:
    def test_full_setup(self, fresh_app: AppContext, tmp_path: Path, isolated_env: Path) -> None:
        client_file = tmp_path / "client.json"
        client_file.write_text(json.dumps({"installed": {"client_id": "id", "client_secret": "s"}}))
        ui = ScriptedPrompter(
            {
                "website's code": 1,  # GitHub
                "Repository": "example/site",
                "GitHub token": "gh-test",
                "client JSON": str(client_file),
                "Search Console?": True,
                "Business Profile": True,
                "Which company's model": 0,  # Claude
                "Your Claude key": "sk-ant-test",
            }
        )
        scopes: list[list[str]] = []
        Wizard(fresh_app, ui, sign_in_fn=fake_sign_in(scopes)).run()

        assert scopes == [[SCOPE_GOOGLE_ADS, SCOPE_SEARCH_CONSOLE, SCOPE_BUSINESS_PROFILE]]
        store = ConfigStore(Paths(isolated_env))
        settings, secrets = store.load_settings(), store.load_secrets()
        assert settings.github and settings.github.branch == "main"
        assert settings.website_folder is None
        assert (
            settings.search_console and settings.search_console.site_url == "sc-domain:example.com"
        )
        assert settings.business_profile and settings.business_profile.location == "locations/555"
        assert settings.google_ads and settings.google_ads.customer_id == "1234567890"
        assert secrets.google_tokens["ads"] == secrets.google_tokens["data"]
        assert secrets.github_token == "gh-test" and secrets.anthropic_api_key == "sk-ant-test"
        assert stat.S_IMODE((isolated_env / "secrets.json").stat().st_mode) == 0o600
        assert any("Example Wraps Co" in line for line in ui.said)
        assert any("Claude Test" in line for line in ui.said)

    def test_full_setup_asks_for_a_key_and_names_the_browser_sign_in(
        self, fresh_app: AppContext
    ) -> None:
        ui = ScriptedPrompter({"Which company's model": 0, "Your Claude key": "sk-ant-test"})
        Wizard(fresh_app, ui).run("model")
        assert any("platform.claude.com/keys/api-keys" in line for line in ui.said)
        assert any("ant auth login" in line for line in ui.said)
        assert fresh_app.secrets.anthropic_api_key == "sk-ant-test"

    def test_a_wrong_model_key_is_asked_again(
        self, fresh_app: AppContext, isolated_env: Path
    ) -> None:
        def agent() -> Any:
            key = CLAUDE.key_in(fresh_app.secrets)
            if not key:
                raise NotConfiguredError(NO_CREDENTIAL)
            if key != "right":
                raise AuthError("Claude doesn't accept this key.")
            return ClaudeReviewAgent(ClaudeSettings(), None, client=FakeAnthropic())

        fresh_app.agent = agent  # type: ignore[method-assign]
        ui = ScriptedPrompter({"Which company's model": 0, "Your Claude key": ["", "old", "right"]})
        Wizard(fresh_app, ui).run("model")
        assert any("Paste it, then press Enter" in line for line in ui.said)
        assert any("doesn't accept this key" in line for line in ui.said)
        store = ConfigStore(Paths(isolated_env))
        assert store.load_secrets().anthropic_api_key == "right"

        # Months later the saved key has run out: Enter keeps it, and then I ask for a new one.
        fresh_app.secrets.anthropic_api_key = "ran out"
        ui = ScriptedPrompter(
            {"Which company's model": 0, "Use a new key": False, "Your Claude key": "right"}
        )
        Wizard(fresh_app, ui).run("model")
        assert ui.defaults["Use a new key?"] is False
        assert store.load_secrets().anthropic_api_key == "right"

    def test_a_missing_library_is_fetched_first(
        self, fresh_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fetched: list[str] = []
        monkeypatch.setattr(Provider, "installed", lambda self: False)
        monkeypatch.setattr(library, "fetch", lambda provider, say: fetched.append(provider.name))
        ui = ScriptedPrompter({"Which company's model": 0, "Your Claude key": "sk-ant-test"})
        Wizard(fresh_app, ui).run("model")
        assert fetched == ["claude"]

    def test_model_step_uses_the_console_sign_in(
        self, fresh_app: AppContext, isolated_env: Path
    ) -> None:
        fake = FakeAnthropic()  # `ant auth login` done: the SDK finds it without a key
        fresh_app.agent = lambda: ClaudeReviewAgent(  # type: ignore[method-assign]
            ClaudeSettings(), None, client=fake
        )
        ui = ScriptedPrompter({"Which company's model": 0})
        Wizard(fresh_app, ui).run("claude")  # the 0.1.0 name of the step still works
        assert not any("key" in q for q in ui.asked)
        assert any("Console sign-in" in line for line in ui.said)
        assert CLAUDE.key_in(ConfigStore(Paths(isolated_env)).load_secrets()) is None

    def test_model_step_gemini(self, fresh_app: AppContext) -> None:
        pytest.importorskip("google.adk")
        checked: list[str] = []

        class Gemini:
            provider = "gemini"
            model = "gemini-3.8-flash"

            def check_access(self) -> str:
                checked.append(GEMINI.key_in(fresh_app.secrets) or "")
                return "Gemini Test"

        fresh_app.agent = lambda: Gemini()  # type: ignore[method-assign,assignment,return-value]
        ui = ScriptedPrompter({"Which company's model": 1, "Your Gemini key": "g-test"})
        Wizard(fresh_app, ui).run("model")
        assert fresh_app.settings.agent.provider == "gemini"
        assert checked == ["g-test"]
        assert any("Gemini Test" in line for line in ui.said)

    def google(self, app: AppContext, answers: dict[str, Any], sign_in: Any) -> ScriptedPrompter:
        """Run the Google step with a saved key."""
        app.secrets.google_client = GoogleOAuthClient(client_id="id", client_secret="s")
        ui = ScriptedPrompter({"Use another key file": False, **answers})
        Wizard(app, ui, sign_in_fn=sign_in).run(only="google")
        return ui

    def test_enter_at_the_key_file_asks_again(self, fresh_app: AppContext, tmp_path: Path) -> None:
        """Pressing Enter here used to crash with a page of technical text (2026-12-16)."""
        folder = tmp_path / "My Files"
        folder.mkdir()
        client_file = folder / "client secret.json"
        client_file.write_text(json.dumps({"installed": {"client_id": "id", "client_secret": "s"}}))
        dragged = str(client_file).replace(" ", "\\ ") + " "  # how a Mac writes a dragged file
        ui = ScriptedPrompter(
            {
                "client JSON": ["", str(folder), dragged],
                "Search Console?": False,
                "Business Profile": False,
            }
        )
        Wizard(fresh_app, ui, sign_in_fn=fake_sign_in([])).run(only="google")
        assert fresh_app.secrets.google_client is not None
        assert any("Drag it into this window" in line for line in ui.said)
        assert any("That is a folder" in line for line in ui.said)

    def test_wrong_key_files_are_explained(self, fresh_app: AppContext, tmp_path: Path) -> None:
        website_key = tmp_path / "web.json"
        website_key.write_text(json.dumps({"web": {"client_id": "id", "client_secret": "s"}}))
        photo = tmp_path / "photo.jpg"
        photo.write_bytes(b"\xff\xd8\xff\xe0")
        ui = ScriptedPrompter(
            {"client JSON": [str(tmp_path / "gone.json"), str(website_key), str(photo)]}
        )
        with pytest.raises(NotConfiguredError, match="isn't the key file from Google"):
            Wizard(fresh_app, ui, sign_in_fn=fake_sign_in([])).run(only="google")
        assert any("can't find that file" in line for line in ui.said)
        assert any("made for a website" in line for line in ui.said)
        assert fresh_app.secrets.google_client is None

    def test_offers_another_login_only_for_what_is_missing(
        self, fresh_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nobody is asked first which login holds what (2026-12-16, 12-19)."""
        only_second_login(monkeypatch, "BusinessProfileClient", "list_locations")
        scopes: list[list[str]] = []
        ui = self.google(
            fresh_app,
            {"Search Console?": False, "Business Profile (Google": True, "another Google": True},
            fake_sign_in(scopes),
        )
        assert scopes == [[SCOPE_GOOGLE_ADS, SCOPE_BUSINESS_PROFILE], [SCOPE_BUSINESS_PROFILE]]
        tokens = fresh_app.secrets.google_tokens
        assert (tokens["ads"].refresh_token, tokens["data"].refresh_token) == ("r1", "r2")
        assert fresh_app.settings.google_ads and fresh_app.settings.business_profile
        assert not any("same Google account" in q for q in ui.asked)
        question = next(q for q in ui.asked if "another Google login" in q)
        assert "This Google login has no Business Profile." in question
        assert ui.defaults[question] is True

    def test_the_first_login_can_be_the_one_without_ads(
        self, fresh_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from ads_agent.setup import google as google_mod

        real = google_mod.list_accessible_customers

        def second_login_only(tokens: Any, http: Any, version: str) -> list[str]:
            return real(tokens, http, version) if tokens.access_token() == "a2" else []

        monkeypatch.setattr(google_mod, "list_accessible_customers", second_login_only)
        scopes: list[list[str]] = []
        self.google(
            fresh_app,
            {"Search Console?": True, "Business Profile (Google": False, "another Google": True},
            fake_sign_in(scopes),
        )
        assert scopes == [[SCOPE_GOOGLE_ADS, SCOPE_SEARCH_CONSOLE], [SCOPE_GOOGLE_ADS]]
        tokens = fresh_app.secrets.google_tokens
        assert (tokens["ads"].refresh_token, tokens["data"].refresh_token) == ("r2", "r1")

    def test_ads_only_needs_one_sign_in(self, fresh_app: AppContext) -> None:
        scopes: list[list[str]] = []
        self.google(
            fresh_app,
            {"Search Console?": False, "Business Profile (Google": False},
            fake_sign_in(scopes),
        )
        assert scopes == [[SCOPE_GOOGLE_ADS]]
        assert set(fresh_app.secrets.google_tokens) == {"ads"}

    def test_a_working_sign_in_is_kept_by_default(self, connected_app: AppContext) -> None:
        def no_sign_in(*args: Any, **kwargs: Any) -> GoogleToken:
            raise AssertionError("no sign-in needed")

        before = connected_app.settings.model_copy(deep=True)
        ui = self.google(
            connected_app,
            {"Search Console?": True, "Business Profile (Google": True, "Sign in again": False},
            no_sign_in,
        )
        assert ui.defaults["Your Google sign-in works. Sign in again anyway?"] is False
        assert connected_app.settings.search_console == before.search_console
        assert connected_app.settings.business_profile == before.business_profile
        assert set(connected_app.secrets.google_tokens) == {"ads", "data"}

    def test_a_service_that_does_not_answer_keeps_its_setting(
        self, connected_app: AppContext, world: FakeWorld
    ) -> None:
        world.business_profile_fails = True
        ui = self.google(
            connected_app,
            {"Search Console?": True, "Business Profile (Google": True, "Sign in again": False},
            fake_sign_in([]),
        )
        assert any("Business Profile skipped" in line for line in ui.said)
        assert connected_app.settings.business_profile is not None

    def test_ads_403_keeps_sign_ins_and_explains(
        self, fresh_app: AppContext, world: FakeWorld, isolated_env: Path
    ) -> None:
        world.ads_permission_denied = True
        with pytest.raises(AdsAgentError, match="Explorer access"):
            self.google(
                fresh_app,
                {"Search Console?": True, "Business Profile (Google": False},
                fake_sign_in([]),
            )
        saved = ConfigStore(Paths(isolated_env))
        assert set(saved.load_secrets().google_tokens) == {"ads", "data"}
        assert saved.load_settings().search_console is not None

    def test_missing_scope_is_reported(self, fresh_app: AppContext) -> None:
        def partial(client: Any, scopes: list[str], http: Any, **kwargs: Any) -> GoogleToken:
            return GoogleToken(
                refresh_token="r", access_token="a", expires_at=4_000_000_000, scopes=scopes[:1]
            )

        ui = self.google(
            fresh_app,
            {"Search Console?": True, "Business Profile (Google": False, "another Google": False},
            partial,
        )
        assert any("didn't grant: Search Console" in line for line in ui.said)

    def test_a_sign_in_with_an_end_date_is_announced(self, fresh_app: AppContext) -> None:
        def testing(client: Any, scopes: list[str], http: Any, **kwargs: Any) -> GoogleToken:
            return GoogleToken(
                refresh_token="r", access_token="a", expires_at=4_000_000_000, ends_at=1.0
            )

        ui = self.google(
            fresh_app, {"Search Console?": False, "Business Profile (Google": False}, testing
        )
        assert any("Publish app" in line for line in ui.said)

    def test_the_model_can_be_skipped(self, fresh_app: AppContext) -> None:
        ui = ScriptedPrompter({"Which company's model": 2})
        Wizard(fresh_app, ui).run(only="model")
        assert ui.defaults["Which company's model should run your agent?"] == 2  # Enter skips
        assert any("No model connected" in line for line in ui.said)

    def test_website_folder(self, fresh_app: AppContext, tmp_path: Path) -> None:
        site = tmp_path / "site"
        site.mkdir()
        (site / "index.html").write_text("<h1>Hi</h1>")
        ui = ScriptedPrompter({"website's code": 0, "Folder path": str(site)})
        Wizard(fresh_app, ui).run(only="website")
        assert fresh_app.settings.website_folder is not None
        assert fresh_app.settings.website_folder.path == str(site.resolve())
        assert any("1 files" in line for line in ui.said)

    def test_skip_website_with_old_step_name(self, fresh_app: AppContext) -> None:
        ui = ScriptedPrompter({"website's code": 2})
        Wizard(fresh_app, ui).run(only="github")
        assert fresh_app.settings.github is None and fresh_app.settings.website_folder is None
        assert ui.asked == ["Where is your website's code?"]

    def test_unknown_step(self, fresh_app: AppContext) -> None:
        with pytest.raises(AdsAgentError, match="--only must be one of"):
            Wizard(fresh_app, ScriptedPrompter({})).run(only="nope")


# ------------------------------------------------------------------ CLI

runner = CliRunner()


@pytest.fixture
def cli_app(connected_app: AppContext, monkeypatch: pytest.MonkeyPatch) -> AppContext:
    monkeypatch.setattr(cli, "context", lambda: connected_app)
    return connected_app


def invoke(*args: str, input: str | None = None) -> Any:
    return runner.invoke(cli.app, list(args), input=input, env={"COLUMNS": "200"})


def test_a_long_list_comes_without_a_row_of_numbers(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", lambda *_: "10")
    assert RichPrompter().choose("Which line?", [f"Line {n}" for n in range(1, 13)]) == 9
    long_list = capsys.readouterr().out
    assert "12. Line 12" in long_list and "1/2/3" not in long_list


class TestCli:
    def test_version_and_help(self) -> None:
        assert "ads-agent 0.2.0" in invoke("version").output
        assert "setup" in invoke("--help").output

    def test_status_shows_a_console_sign_in(
        self, cli_app: AppContext, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cli_app.secrets.anthropic_api_key = None
        monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "anthropic"))
        assert "Console sign-in" not in invoke("status").output
        (tmp_path / "anthropic" / "configs").mkdir(parents=True)
        (tmp_path / "anthropic" / "configs" / "default.json").write_text("{}")
        assert "Console sign-in" in invoke("status").output

    def test_status(self, cli_app: AppContext) -> None:
        result = invoke("status")
        assert result.exit_code == 0
        assert "example/site" in result.output and "claude-opus-5-5" in result.output
        assert "Example Wraps Co" in result.output and "same sign-in" in result.output

    def test_errors_are_one_line(self, isolated_env: Path) -> None:
        result = invoke("plan")
        assert result.exit_code == 1
        assert "No runs yet. Run: ads-agent run" in result.output
        assert "Traceback" not in result.output

    def test_messages_name_the_command_this_owner_has(
        self, isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ADS_AGENT_START", "/Users/me/my shop/start.command")
        output = " ".join(invoke("plan").output.split())
        assert "No runs yet. Run: sh '/Users/me/my shop/start.command' run" in output

    def test_no_internet_is_one_line(
        self, cli_app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("[Errno 8] nodename nor servname provided")

        monkeypatch.setattr(cli_app, "http", http_client(offline))
        result = invoke("run", "--no-llm")
        assert result.exit_code == 1
        assert "Can't reach the internet right now" in result.output
        assert "Traceback" not in result.output and "Errno" not in result.output

    def test_a_broken_settings_file_is_one_line(self, isolated_env: Path) -> None:
        isolated_env.mkdir()
        (isolated_env / "settings.json").write_text('{"google_ads": ')
        result = invoke("status")
        assert result.exit_code == 1
        assert "settings.json can't be read" in " ".join(result.output.split())
        assert "Traceback" not in result.output

    def test_a_run_works_without_a_model(self, cli_app: AppContext) -> None:
        cli_app.secrets.anthropic_api_key = None
        result = invoke("run")
        assert result.exit_code == 0, result.output
        assert "No model is connected" in result.output

    def test_a_busy_ai_costs_only_the_suggestions(self, cli_app: AppContext) -> None:
        cli_app.agent = BusyAgent  # type: ignore[method-assign]
        result = invoke("run")
        assert result.exit_code == 0, result.output
        output = " ".join(result.output.split())
        assert "Report: " in output
        assert f"! Report only, without suggestions. {BusyAgent.WHY}" in output
        assert "To ask again, about this same report: ads-agent analyze" in output
        assert "What repairs it" not in output
        result = invoke("analyze")
        assert result.exit_code == 1 and f"✗ {BusyAgent.WHY}" in result.output

    def test_a_key_that_ended_costs_only_the_suggestions(self, cli_app: AppContext) -> None:
        def no_key() -> None:
            raise AuthError("Claude rejected the API key.", command="setup --only model")

        cli_app.agent = no_key  # type: ignore[assignment, method-assign]
        result = invoke("run")
        assert result.exit_code == 0, result.output
        output = " ".join(result.output.split())
        assert "! Report only, without suggestions. Claude rejected the API key." in output
        assert "What repairs it: ads-agent setup --only model" in output
        assert "To ask again, about this same report: ads-agent analyze" in output

    def test_yes_needs_change_ids(self, cli_app: AppContext) -> None:
        result = invoke("apply", "--yes")
        assert result.exit_code == 1
        assert "--yes needs explicit --change ids" in result.output

    def test_weekly_review_without_model(self, cli_app: AppContext) -> None:
        result = invoke("run", "--no-llm")
        assert result.exit_code == 0, result.output
        assert "Example Wraps Co" in result.output
        assert "No changes proposed." in result.output
        assert "Snapshot" in invoke("runs").output

    def test_what_changed_and_did_it_help(self, cli_app: AppContext, world: FakeWorld) -> None:
        world.owner_changes_the_budget(noon(days_ago=14), 40, 50)
        assert invoke("run", "--no-llm").exit_code == 0
        result = invoke("changes")
        assert result.exit_code == 0, result.output
        output = " ".join(result.output.split())
        assert "· Wraps - Search Daily budget from $40 to $50 (by hand in Google Ads)" in output
        assert "No clear difference yet." in output
        assert "Every change since" in output and "Wait with other changes in" in output
        for run in cli_app.workspace.list_runs():
            run.path(pipeline.CHANGES).unlink()
        assert "from before Ads Agent kept changes" in invoke("changes").output

    @pytest.mark.parametrize(("answer", "changed"), [("n", False), ("y", True)])
    def test_yes_still_asks_when_the_moment_is_bad(
        self, cli_app: AppContext, world: FakeWorld, answer: str, changed: bool
    ) -> None:
        """--yes was meant for the change as it was shown, without this warning."""
        invoke("run", "--no-llm")
        run = cli_app.workspace.get_run("latest")
        plan = run.load(pipeline.PLAN, Plan)
        fields: dict[str, Any] = {"ad_group_id": "11", "criterion_id": "101"}
        plan.changes = [Change(id="own-1", action="pause_keyword", source="owner", **fields)]
        run.save(pipeline.PLAN, plan)
        world.owner_changes_the_budget(noon(days_ago=2), 40, 50)
        result = invoke("apply", "--change", "own-1", "--yes", input=f"{answer}\n")
        assert result.exit_code == 0, result.output
        assert "Careful: The change of" in " ".join(result.output.split())
        assert bool(world.mutations) == changed

    @pytest.mark.parametrize(
        ("answers", "budget"), [("n\n", 50), ("y\n60\n", 50), ("y\nno\n", 50), ("y\n70\n", 70)]
    )
    def test_yes_still_asks_before_a_lot_more_money(
        self, cli_app: AppContext, world: FakeWorld, answers: str, budget: float
    ) -> None:
        invoke("run", "--no-llm")
        run = cli_app.workspace.get_run("latest")
        plan = run.load(pipeline.PLAN, Plan)
        fields: dict[str, Any] = {"campaign_id": "1", "daily_budget": 70}
        plan.changes = [Change(id="own-1", action="set_campaign_budget", source="owner", **fields)]
        run.save(pipeline.PLAN, plan)
        result = invoke("apply", "--change", "own-1", "--yes", input=answers)
        assert result.exit_code == 0, result.output
        assert "Careful: That is 40% more than now." in result.output
        assert world.budget == budget

    def test_review_plan_apply_audit(
        self, cli_app: AppContext, fake_claude: FakeAnthropic, world: FakeWorld
    ) -> None:
        fake_claude.answer = claude_answer
        assert invoke("run").exit_code == 0
        assert "chg-001" in invoke("plan").output
        dry = invoke("apply", "--dry-run")
        assert dry.exit_code == 0 and dry.output.count("validated") == 3
        assert world.mutations == []
        # Interactive: approve the first change, refuse the other two.
        result = invoke("apply", input="y\nn\nn\n")
        assert result.exit_code == 0, result.output
        assert result.output.count("applied") >= 1
        assert len(world.mutations) == 1
        assert "verified" in invoke("audit").output
