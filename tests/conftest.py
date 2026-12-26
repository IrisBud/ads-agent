"""Shared fixtures. Every test gets its own empty ADS_AGENT_HOME and no real keys."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from ads_agent.agents import PROVIDERS
from ads_agent.agents.claude import ClaudeSettings
from ads_agent.agents.claude.agent import ClaudeReviewAgent
from ads_agent.config import (
    BusinessProfileSettings,
    GitHubSettings,
    GoogleAdsSettings,
    GoogleOAuthClient,
    GoogleToken,
    Paths,
    SearchConsoleSettings,
)
from ads_agent.context import AppContext
from tests.fakes import FakeAnthropic, FakeWorld


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("ADS_AGENT_HOME", str(home))
    for name in ("GITHUB_TOKEN", *(name for provider in PROVIDERS for name in provider.env)):
        monkeypatch.delenv(name, raising=False)
    # This computer may be signed in to Claude (`ant auth login`); a test never is.
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "no-anthropic"))
    return home


@pytest.fixture
def world() -> FakeWorld:
    return FakeWorld()


@pytest.fixture
def fake_claude() -> FakeAnthropic:
    return FakeAnthropic()


@pytest.fixture
def connected_app(
    isolated_env: Path, world: FakeWorld, fake_claude: FakeAnthropic
) -> Iterator[AppContext]:
    """An AppContext with every service connected to the fake world."""
    app = AppContext(Paths(isolated_env), http=world.client())
    app.settings.github = GitHubSettings(repo="example/site", branch="main")
    app.settings.search_console = SearchConsoleSettings(site_url="sc-domain:example.com")
    app.settings.google_ads = GoogleAdsSettings(customer_id="123-456-7890")
    app.settings.business_profile = BusinessProfileSettings(
        location="locations/555", title="Example Wraps Co"
    )
    app.secrets.google_client = GoogleOAuthClient(client_id="cid", client_secret="csecret")
    token = GoogleToken(
        refresh_token="refresh", access_token="access", expires_at=4_000_000_000, scopes=[]
    )
    app.secrets.google_tokens = {"ads": token, "data": token}
    app.secrets.github_token = "gh-test-token"
    app.secrets.anthropic_api_key = "sk-ant-test"
    app.save()
    app.agent = lambda: ClaudeReviewAgent(ClaudeSettings(), None, client=fake_claude)
    yield app
    app.http.close()
