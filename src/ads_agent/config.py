"""Settings (safe to show) and secrets (never shown), stored under one home folder.

Layout of ``$ADS_AGENT_HOME`` (default ``~/.ads-agent``)::

    settings.json      connections, the chosen AI model and the owner's rules
    secrets.json       OAuth client, refresh token, API keys (mode 0600)
    audit.jsonl        one line per event that touched an account
    memory/<id>.json   every change in the ads and whether it helped (Google forgets them)
    skills/<name>/     skills the owner wrote or added (the others come with Ads Agent)
    exam/              what an AI answered about the made-up shops (``ads-agent exam``)
    runs/<run_id>/     snapshot, findings, plan and report of each run
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ads_agent.storage.files import load_json, write_json

HOME_ENV = "ADS_AGENT_HOME"
GOOGLE_ADS_API_VERSION = "v26"


@dataclass(frozen=True)
class Paths:
    home: Path

    @classmethod
    def from_env(cls) -> Paths:
        raw = os.environ.get(HOME_ENV) or str(Path.home() / ".ads-agent")
        return cls(Path(raw).expanduser())

    @property
    def settings(self) -> Path:
        return self.home / "settings.json"

    @property
    def secrets(self) -> Path:
        return self.home / "secrets.json"

    @property
    def audit_log(self) -> Path:
        return self.home / "audit.jsonl"

    @property
    def memory(self) -> Path:
        return self.home / "memory"

    @property
    def skills(self) -> Path:
        return self.home / "skills"

    @property
    def exam(self) -> Path:
        return self.home / "exam"

    @property
    def keywords(self) -> Path:
        return self.home / "keywords"

    @property
    def runs(self) -> Path:
        return self.home / "runs"


# ---------------------------------------------------------------- settings


class GitHubSettings(BaseModel):
    repo: str = Field(description="owner/name of the website's code repository")
    branch: str | None = Field(default=None, description="None means the repo's default branch")


class WebsiteFolderSettings(BaseModel):
    """The website's code as a folder on this computer (instead of, or as well as, GitHub)."""

    path: str = Field(description="Absolute path of the website's code folder")


class SearchConsoleSettings(BaseModel):
    site_url: str = Field(
        description="Property as Search Console names it, e.g. sc-domain:example.com"
    )


class BusinessProfileSettings(BaseModel):
    location: str = Field(description="Location resource name, e.g. locations/1234567890")
    title: str = ""


class GoogleAdsSettings(BaseModel):
    customer_id: str = Field(description="10 digits, no dashes")
    login_customer_id: str | None = Field(
        default=None, description="Manager account id, only when access comes through a manager"
    )
    api_version: str = GOOGLE_ADS_API_VERSION


class AgentSettings(BaseModel):
    """Which company's model runs the review. Everything before and after it is shared code."""

    provider: str = Field("claude", description="A folder in ads_agent/agents/")
    max_tool_calls: int = Field(
        10,
        ge=0,
        description="Most read-tool calls the agent may make in one review. With 0 it answers "
        "from the facts alone, which is one single request to the AI company",
    )


class SkillSettings(BaseModel):
    """Skills the owner switched by hand. The rest is as it comes, see ``skills/shelf.py``."""

    on: list[str] = Field(default_factory=list)
    off: list[str] = Field(default_factory=list)


class ShopSettings(BaseModel):
    """What the owner told us about the shop. Each answer is used in the report."""

    services: list[str] = Field(
        default_factory=list, description="Keys of shop.SERVICES; empty means not answered"
    )
    monthly_budget: float | None = Field(None, description="Most the owner wants to spend a month")


class Rules(BaseModel):
    """The owner's exact rules. The policy check enforces them on every change."""

    max_budget_change_pct: float = Field(
        20, description="A higher raise of a budget or a click price limit, in %, is asked twice"
    )
    min_clicks_to_judge_keyword: int = Field(
        20, description="Below this, a keyword is too new to pause"
    )
    min_cost_to_flag_search_term: float = Field(
        5.0, description="Search terms cheaper than this are noise"
    )
    target_cpa: float | None = Field(
        None, description="The most one lead may cost; a keyword is judged by it too"
    )
    recent_change_days: int = Field(
        7, description="The model leaves anything changed this recently alone"
    )
    protected_keywords: list[str] = Field(default_factory=list, description="Never pause or negate")
    protected_campaign_ids: list[str] = Field(default_factory=list, description="Never touch")


class Settings(BaseModel):
    """settings.json. It can also hold a section for each AI company, such as "claude". Those are
    kept as they are: what is in them is defined in the company's folder in ``agents/``."""

    model_config = ConfigDict(extra="allow")

    github: GitHubSettings | None = None
    website_folder: WebsiteFolderSettings | None = None
    search_console: SearchConsoleSettings | None = None
    business_profile: BusinessProfileSettings | None = None
    google_ads: GoogleAdsSettings | None = None
    shop: ShopSettings = Field(default_factory=ShopSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    skills: SkillSettings = Field(default_factory=SkillSettings)
    rules: Rules = Field(default_factory=Rules)


# ----------------------------------------------------------------- secrets


class GoogleOAuthClient(BaseModel):
    client_id: str
    client_secret: str
    project_id: str | None = None

    @property
    def project(self) -> str | None:
        """The Cloud project for links to Google's pages: its id, or the number in the client id."""
        number = self.client_id.split("-", 1)[0]
        return self.project_id or (number if number.isdigit() else None)


class GoogleToken(BaseModel):
    refresh_token: str
    access_token: str = ""
    expires_at: float = 0
    scopes: list[str] = Field(default_factory=list)
    ends_at: float | None = Field(
        None, description="When Google ends the whole sign-in; None means it keeps working"
    )


GoogleRole = Literal["ads", "data"]
"""Which Google sign-in a service uses: "ads" for Google Ads; "data" for Search Console
and Business Profile. Both can be the same Google account (one sign-in stored twice)."""


class Secrets(BaseModel):
    """secrets.json. The key of an AI company is kept next to these, under the name that its
    folder in ``agents/`` gives it."""

    model_config = ConfigDict(extra="allow")

    google_client: GoogleOAuthClient | None = None
    google_tokens: dict[GoogleRole, GoogleToken] = Field(default_factory=dict)
    github_token: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _one_token_to_roles(cls, data: Any) -> Any:
        # Files from 0.1.0 hold a single "google_token" used for every Google service.
        if isinstance(data, dict) and data.get("google_token") and not data.get("google_tokens"):
            data = dict(data)
            token = data.pop("google_token")
            data["google_tokens"] = {"ads": token, "data": token}
        elif isinstance(data, dict):
            data = {k: v for k, v in data.items() if k != "google_token"}
        return data

    def google_token(self, role: GoogleRole) -> GoogleToken | None:
        return self.google_tokens.get(role)

    def github(self) -> str | None:
        return os.environ.get("GITHUB_TOKEN") or self.github_token


# ------------------------------------------------------------------- store


class ConfigStore:
    """Loads and saves settings and secrets. Secrets are always written 0600."""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths

    def load_settings(self) -> Settings:
        if not self.paths.settings.exists():
            return Settings()
        return load_json(self.paths.settings, Settings)

    def save_settings(self, settings: Settings) -> None:
        write_json(self.paths.settings, settings)

    def load_secrets(self) -> Secrets:
        if not self.paths.secrets.exists():
            return Secrets()
        return load_json(self.paths.secrets, Secrets)

    def save_secrets(self, secrets: Secrets) -> None:
        write_json(self.paths.secrets, secrets, private=True)
