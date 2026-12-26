"""Hardly any shop has everything. Whatever is missing or broken, the rest goes on, and the guide
says what is missing, what works without it and how to get it."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from ads_agent import cli, demo, pipeline
from ads_agent.analysis.findings import Findings
from ads_agent.changes.models import Plan
from ads_agent.config import (
    BusinessProfileSettings,
    GitHubSettings,
    GoogleAdsSettings,
    GoogleOAuthClient,
    GoogleToken,
    Paths,
    SearchConsoleSettings,
    WebsiteFolderSettings,
)
from ads_agent.context import AppContext
from ads_agent.errors import NotConfiguredError
from ads_agent.guide import SOURCES, TOPICS, connected, look_around, next_best
from ads_agent.report.plain import PlainReport, build
from ads_agent.setup.wizard import Wizard
from ads_agent.snapshot.models import Snapshot
from ads_agent.web.session import Session
from tests.fakes import FakeWorld, ScriptedPrompter

SEARCH_CONSOLE = ("works", "missing", "signed out", "no answer")
PROFILE = ("works", "missing", "signed out", "refused")
WEBSITE = ("folder", "missing", "folder gone", "github", "github without a token")
BROKEN = {"signed out", "no answer", "refused", "folder gone", "github without a token"}


def shop(home: Path, ads: str, console: str, profile: str, website: str) -> AppContext:
    """A shop where each connection works, is missing, or stopped working in its own way."""
    world = FakeWorld(
        search_console_fails=console == "no answer", business_profile_fails=profile == "refused"
    )
    app = AppContext(Paths(home), http=world.client())
    token = GoogleToken(
        refresh_token="refresh", access_token="access", expires_at=4_000_000_000, scopes=[]
    )
    app.secrets.google_client = GoogleOAuthClient(client_id="cid", client_secret="csecret")
    if ads != "missing":
        app.settings.google_ads = GoogleAdsSettings(customer_id="123-456-7890")
    if ads == "works":
        app.secrets.google_tokens["ads"] = token
    if console != "missing":
        app.settings.search_console = SearchConsoleSettings(site_url="sc-domain:example.com")
    if profile != "missing":
        app.settings.business_profile = BusinessProfileSettings(location="locations/555")
    if "signed out" not in (console, profile):  # the two share one sign-in
        app.secrets.google_tokens["data"] = token
    folder = home / "site"
    if website == "folder":
        folder.mkdir(parents=True)
        (folder / "index.html").write_text("<h1>Example Wraps</h1>")
    if website.startswith("folder"):
        app.settings.website_folder = WebsiteFolderSettings(path=str(folder))
    if website.startswith("github"):
        app.settings.github = GitHubSettings(repo="example/site", branch="main")
    if website == "github":
        app.secrets.github_token = "gh-test-token"
    app.save()
    return app


def report_of(app: AppContext) -> PlainReport:
    run, _ = pipeline.pull(app, 28)
    pipeline.analyze(app, run, use_model=False)
    parts = (
        run.load(pipeline.SNAPSHOT, Snapshot),
        run.load(pipeline.FINDINGS, Findings),
        run.load(pipeline.PLAN, Plan),
    )
    return build(*parts, app.settings)


class TestNothingStopsTheRest:
    @pytest.mark.parametrize("console", SEARCH_CONSOLE)
    def test_a_report_needs_only_google_ads(self, tmp_path: Path, console: str) -> None:
        for number, (profile, website) in enumerate(itertools.product(PROFILE, WEBSITE)):
            result = report_of(shop(tmp_path / str(number), "works", console, profile, website))
            assert result.headline and result.numbers
            states = {h.source: h.state for h in result.hints}
            wanted = {"search_console": console, "business_profile": profile, "website": website}
            if "signed out" in (console, profile):  # the shared sign-in is gone for both
                wanted |= {
                    k: "signed out"
                    for k in ("search_console", "business_profile")
                    if wanted[k] != "missing"
                }
            assert states == {
                source: "broken" if how in BROKEN else "missing"
                for source, how in wanted.items()
                if how in BROKEN or how == "missing"
            }

    @pytest.mark.parametrize("ads", ["works", "missing", "signed out"])
    def test_keywords_come_from_what_is_there(self, tmp_path: Path, ads: str) -> None:
        for number, (console, profile) in enumerate(itertools.product(SEARCH_CONSOLE, PROFILE)):
            app = shop(tmp_path / str(number), ads, console, profile, "missing")
            if {ads, console, profile} == {"missing"}:
                with pytest.raises(Exception, match="No Google account is connected yet"):
                    pipeline.find_keywords(app)
                continue
            found = pipeline.find_keywords(app).keywords
            shared = "signed out" not in (console, profile)
            readable = ads == "works" or (shared and "works" in (console, profile))
            assert bool(found.ideas) == readable, (ads, console, profile)
            assert found.ideas or found.warnings

    def test_no_report_without_google_ads(self, tmp_path: Path) -> None:
        app = shop(tmp_path, "missing", "works", "missing", "missing")
        with pytest.raises(NotConfiguredError, match="not connected") as stop:
            pipeline.pull(app, 28)
        assert stop.value.command == "guide"
        assert not app.workspace.list_runs()


class TestLookingAround:
    def states(self, app: AppContext) -> dict[str, str]:
        return {h.source: h.state for h in look_around(app)}

    def test_everything_works(self, tmp_path: Path) -> None:
        app = shop(tmp_path, "works", "works", "works", "folder")
        app.secrets.anthropic_api_key = "sk-ant-test"
        hints = look_around(app)
        assert [h.source for h in hints] == list(SOURCES)
        assert {h.state for h in hints} == {"works"} and next_best(hints) is None
        assert hints[3].now == "site, 1 file" and not any(h.cases for h in hints)

    def test_nothing_is_there(self, isolated_env: Path) -> None:
        app = AppContext(Paths(isolated_env), http=FakeWorld().client())
        hints = look_around(app)
        assert {h.state for h in hints} == {"missing"}
        assert next_best(hints) is hints[0] and hints[0].source == "ads"
        assert not any(connected(app).values())
        for one in hints:
            assert one.adds and one.without and one.cases and "setup --only" in one.command

    def test_what_broke_comes_first(self, tmp_path: Path) -> None:
        app = shop(tmp_path, "works", "missing", "refused", "folder gone")
        hints = look_around(app)
        first = next_best(hints)
        assert first and (first.source, first.state) == ("business_profile", "broken")
        assert "approve" in first.now and first.link and not first.cases
        assert "not found" in next(h.now for h in hints if h.source == "website")

    def test_no_internet(self, tmp_path: Path) -> None:
        def nobody(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        app = shop(tmp_path, "works", "works", "works", "github")
        app.http = httpx.Client(transport=httpx.MockTransport(nobody))
        states = self.states(app)
        assert states.pop("model") == "missing"
        assert set(states.values()) == {"broken"}

    def test_the_account_is_gone_from_this_login(self, tmp_path: Path) -> None:
        app = shop(tmp_path, "works", "works", "missing", "missing")
        app.settings.search_console = SearchConsoleSettings(site_url="sc-domain:old.example")
        assert self.states(app)["search_console"] == "broken"

    def test_every_source_has_its_words(self) -> None:
        assert set(TOPICS) == set(SOURCES)
        for topic in TOPICS.values():
            for text in (topic.adds, topic.without, *topic.cases.values()):
                assert text.endswith("."), text


NOBODY: dict[str, Any] = {
    "Where is your website's code?": 1,
    "Repository": "example/site",
    "GitHub token": "wrong",
    "Path to the client JSON": "/nowhere.json",
    "Which company's model": 0,
    "Your Anthropic key": "sk-ant-test",
    "Use a new key?": False,
}


class TestTheSetupGoesOn:
    def test_one_step_after_another(
        self, isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No code, no key file: the AI model is still asked for, and the end says what is there."""
        app = AppContext(Paths(isolated_env), http=FakeWorld().client())
        monkeypatch.setattr(app, "github", lambda: None)
        ui = ScriptedPrompter(NOBODY)
        wizard = Wizard(app, ui)
        done: list[str] = []
        monkeypatch.setattr(wizard, "model", lambda: done.append("model"))
        wizard.run()
        said = "\n".join(ui.said)
        assert done == ["model"]
        assert "the rest works without it" in said and "setup --only google" in said
        assert "– Google Ads" in said and "ads-agent guide" in said
        assert "ads-agent run" not in said  # nothing to report on yet

    def test_a_single_step_still_says_no(self, isolated_env: Path) -> None:
        app = AppContext(Paths(isolated_env), http=FakeWorld().client())
        with pytest.raises(NotConfiguredError):
            Wizard(app, ScriptedPrompter(NOBODY)).run("google")

    def test_without_ads_it_points_to_the_keywords(self, tmp_path: Path) -> None:
        app = shop(tmp_path, "missing", "works", "missing", "missing")
        ui = ScriptedPrompter({})
        Wizard(app, ui)._end()
        assert "ads-agent keywords" in "\n".join(ui.said)


class TestWhereItShows:
    def test_the_command(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        app = shop(tmp_path, "works", "missing", "refused", "folder")
        monkeypatch.setattr(cli, "context", lambda: app)
        shown = CliRunner().invoke(cli.app, ["guide"])
        assert shown.exit_code == 0
        text = " ".join(shown.output.split())
        assert (
            "✓ Google Ads: Example Wraps Co" in text and "– Search Console: not connected" in text
        )
        assert "It worked before." in text and "Users and permissions" in text
        assert "What is missing" in CliRunner().invoke(cli.app, ["status"]).output

    def test_keywords_say_where_more_would_come_from(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = shop(tmp_path, "missing", "no answer", "missing", "missing")
        monkeypatch.setattr(cli, "context", lambda: app)
        shown = CliRunner().invoke(cli.app, ["keywords"])
        text = " ".join(shown.output.split())
        assert shown.exit_code == 0 and "Nothing could be read this time" in text
        assert "Google Ads and Business Profile" in text and "ads-agent guide" in text

    def test_the_page(self, tmp_path: Path) -> None:
        session = Session(shop(tmp_path, "works", "missing", "missing", "missing"))
        for service in session.state()["google"]["services"]:
            assert service["hint"]["cases"] and "token" not in str(service)

    def test_the_written_report(self, tmp_path: Path) -> None:
        app = shop(tmp_path, "works", "missing", "works", "folder")
        run, _ = pipeline.pull(app, 28)
        result = pipeline.analyze(app, run, use_model=False)
        text = Path(result.report_path).read_text()
        assert "## Not connected" in text and "**Search Console**" in text
        assert "**Business Profile**" not in text

    def test_not_in_the_made_up_shop(self) -> None:
        snapshot, findings, plan, history = demo.report()
        example = build(snapshot, findings, plan, demo.settings(), history, example=True)
        assert example.hints == []
