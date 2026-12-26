"""Wires settings and secrets into ready-to-use connectors.

Commands ask the context for what they need (``ctx.google_ads()``), so each
command only requires the connections it really uses, and tests can swap in fakes.

Google Ads can live on a different Google account than Search Console and Business
Profile, so there are two Google sign-ins ("roles"): ``ads`` and ``data``.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from ads_agent.agents import ReviewAgent, build_agent, find
from ads_agent.config import ConfigStore, GoogleRole, GoogleToken, Paths, Secrets, Settings
from ads_agent.connectors.business_profile import BusinessProfileClient
from ads_agent.connectors.github import GitHubClient
from ads_agent.connectors.google_ads import GoogleAdsClient
from ads_agent.connectors.google_auth import GoogleCredentials
from ads_agent.connectors.http import make_client
from ads_agent.connectors.search_console import SearchConsoleClient
from ads_agent.connectors.website_folder import WebsiteFolder
from ads_agent.errors import NotConfiguredError
from ads_agent.memory.store import MemoryStore
from ads_agent.skills import Shelf
from ads_agent.storage.audit import AuditLog
from ads_agent.storage.workspace import Workspace


class AppContext:
    def __init__(self, paths: Paths, http: httpx.Client | None = None) -> None:
        self.paths = paths
        self.store = ConfigStore(paths)
        self.settings: Settings = self.store.load_settings()
        self.secrets: Secrets = self.store.load_secrets()
        self.http = http or make_client()
        self.workspace = Workspace(paths.runs)
        self.audit = AuditLog(paths.audit_log)
        self.memory = MemoryStore(paths.memory)
        self._credentials: dict[GoogleRole, GoogleCredentials] = {}

    @classmethod
    def from_env(cls) -> AppContext:
        return cls(Paths.from_env())

    def save(self) -> None:
        self.store.save_settings(self.settings)
        self.store.save_secrets(self.secrets)

    # ---------------------------------------------------------- Google

    def google_credentials(self, role: GoogleRole) -> GoogleCredentials:
        if role not in self._credentials:
            token = self.secrets.google_token(role)
            if not (self.secrets.google_client and token):
                which = "Google Ads" if role == "ads" else "Search Console / Business Profile"
                raise NotConfiguredError(
                    f"No Google sign-in for {which}.", command="setup --only google"
                )

            def save(new: GoogleToken, role: GoogleRole = role) -> None:
                self._save_google_token(role, new)

            self._credentials[role] = GoogleCredentials(
                self.secrets.google_client, token, self.http, on_refresh=save
            )
        return self._credentials[role]

    def reset_google(self) -> None:
        """Forget cached Google credentials, e.g. after a new sign-in."""
        self._credentials.clear()

    def _save_google_token(self, role: GoogleRole, token: GoogleToken) -> None:
        # One sign-in can serve both roles; keep both copies in step.
        for other, existing in list(self.secrets.google_tokens.items()):
            if other == role or existing.refresh_token == token.refresh_token:
                self.secrets.google_tokens[other] = token
        self.store.save_secrets(self.secrets)

    def google_ads(self) -> GoogleAdsClient:
        if not self.settings.google_ads:
            raise NotConfiguredError("Google Ads is not connected.", command="guide")
        return GoogleAdsClient(self.settings.google_ads, self.google_credentials("ads"), self.http)

    def search_console(self) -> SearchConsoleClient | None:
        if not self.settings.search_console:
            return None
        return SearchConsoleClient(self.google_credentials("data"), self.http)

    def business_profile(self) -> BusinessProfileClient | None:
        if not self.settings.business_profile:
            return None
        return BusinessProfileClient(self.google_credentials("data"), self.http)

    # ---------------------------------------------------------- others

    def github(self) -> GitHubClient | None:
        if not self.settings.github:
            return None
        token = self.secrets.github()
        if not token:
            raise NotConfiguredError("The GitHub token is gone.", command="setup --only website")
        return GitHubClient(token, self.http)

    def website_folder(self) -> WebsiteFolder | None:
        if not self.settings.website_folder:
            return None
        return WebsiteFolder(Path(self.settings.website_folder.path))

    def has_model(self) -> bool:
        """Whether a model is connected. Without one, a run is the code checks alone."""
        try:
            provider = find(self.settings.agent.provider)
        except NotConfiguredError:  # a name this version doesn't know
            return False
        return provider.ready and provider.way_in(self.secrets) is not None

    def skills(self) -> Shelf:
        """What the model can read about running ads."""
        return Shelf(self.paths.skills, self.settings.skills)

    def agent(self) -> ReviewAgent:
        """The review agent of the AI company the owner chose."""
        return build_agent(self.settings, self.secrets)
