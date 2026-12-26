"""Connect Google, one small step at a time. The terminal wizard and the page share this.

An owner shouldn't have to know which Google login holds what. So nothing is asked first:
sign in once, look at what that login can open, pick the obvious account, and ask for
another login only for what is missing. A working sign-in is never thrown away before a
new one has proved it opens the same things.

Every answer from Google becomes one ``Look`` per service: ready, or what is wrong in one
sentence with the page that fixes it.
"""

from __future__ import annotations

import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from ads_agent.config import (
    BusinessProfileSettings,
    GoogleAdsSettings,
    GoogleOAuthClient,
    GoogleRole,
    GoogleToken,
    SearchConsoleSettings,
)
from ads_agent.connectors.business_profile import BusinessProfileClient
from ads_agent.connectors.google_ads import (
    GoogleAdsClient,
    TokenSource,
    list_accessible_customers,
)
from ads_agent.connectors.google_auth import (
    SCOPE_BUSINESS_PROFILE,
    SCOPE_GOOGLE_ADS,
    SCOPE_SEARCH_CONSOLE,
    GoogleCredentials,
    read_client_text,
    sign_in,
)
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.connectors.search_console import SearchConsoleClient
from ads_agent.context import AppContext
from ads_agent.errors import (
    AdsAgentError,
    ApiDisabledError,
    ApiError,
    AuthError,
    NotConfiguredError,
)
from ads_agent.snapshot import gaql
from ads_agent.snapshot.models import NO_NAME

Service = Literal["ads", "search_console", "business_profile"]
State = Literal[
    "ready",  # works; ``choices`` holds what it can open
    "signed_out",  # no sign-in yet, or Google ended it
    "not_allowed",  # signed in, but the box for this service wasn't ticked
    "switched_off",  # the service is off in the owner's Cloud project
    "needs_access",  # Google must first say yes to the project
    "nothing_here",  # this login has no account of this service
    "no_answer",  # no internet, or a problem on Google's side
]
SignIn = Callable[..., GoogleToken]

CONSOLE = "https://console.cloud.google.com"
GOOGLE_ADS = "https://ads.google.com/"
MAX_ACCOUNTS = 20
# The Ads API's codes (AuthorizationError). These are about the Cloud project, so they hold for
# every real account; a test account can still open, and must not be taken for the shop's.
PROJECT_REFUSED = {
    "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION",
    "DEVELOPER_TOKEN_NOT_APPROVED",  # the same, from before 2026
    "MISSING_TOS",
}
CLOSED_ACCOUNT = {"CUSTOMER_NOT_ENABLED", "CUSTOMER_NOT_FOUND"}


@dataclass(frozen=True)
class ServiceInfo:
    name: str
    scope: str
    role: GoogleRole
    apis: tuple[str, ...]
    api_name: str


SERVICES: dict[Service, ServiceInfo] = {
    "ads": ServiceInfo(
        "Google Ads", SCOPE_GOOGLE_ADS, "ads", ("googleads.googleapis.com",), "Google Ads API"
    ),
    "search_console": ServiceInfo(
        "Search Console",
        SCOPE_SEARCH_CONSOLE,
        "data",
        ("searchconsole.googleapis.com",),
        "Search Console API",
    ),
    "business_profile": ServiceInfo(
        "Business Profile",
        SCOPE_BUSINESS_PROFILE,
        "data",
        (
            "mybusinessaccountmanagement.googleapis.com",
            "mybusinessbusinessinformation.googleapis.com",
            "businessprofileperformance.googleapis.com",
        ),
        "Business Profile APIs",
    ),
}


class Choice(BaseModel):
    """One account, website or business this sign-in can open."""

    id: str
    label: str
    note: str = ""
    through: str | None = Field(None, description="Google Ads: the manager account it sits under")


class Look(BaseModel):
    """What a service answered just now."""

    service: Service
    state: State
    message: str = ""
    link: str | None = Field(None, description="The page that fixes it")
    choices: list[Choice] = Field(default_factory=list)
    chosen: str | None = Field(None, description="In use, or the one that clearly fits")


# ------------------------------------------------------------------- links


def _console(path: str, project: str | None, **params: str) -> str:
    if project:
        params["project"] = project
    return f"{CONSOLE}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")


def key_page() -> str:
    """Google's one-page form for a key that only the owner's own login can use.

    "Personal mode" needs no app review and the sign-in has no 7-day end. The two
    settings are the ones Google's own guide passes in this link; the second says that an
    AI model may use the connection, which is true once the owner adds one.
    """
    return _console("/auth/overview/personal", None, clientType="desktop", isAgent="true")


def switch_on_page(api: str, project: str | None) -> str:
    return _console("/flows/enableapi", project, apiid=api)


def ads_access_page(project: str | None) -> str:
    return _console("/google/ads-apis/overview", project)


def publish_page(project: str | None) -> str:
    return _console("/auth/audience", project)


# ------------------------------------------------------------------- setup


class GoogleSetup:
    def __init__(self, app: AppContext, sign_in_fn: SignIn = sign_in) -> None:
        self.app = app
        self._sign_in = sign_in_fn
        self._new_client: GoogleOAuthClient | None = None

    # --------------------------------------------------------- the key file

    @property
    def client(self) -> GoogleOAuthClient | None:
        return self._new_client or self.app.secrets.google_client

    @property
    def has_new_key(self) -> bool:
        """A key was chosen that hasn't signed in yet, next to one that has."""
        return self._new_client is not None

    @property
    def project(self) -> str | None:
        return self.client.project if self.client else None

    def save_key(self, text: str) -> GoogleOAuthClient:
        """Take the key file's text. Sign-ins belong to the key they were made with, so with
        a working sign-in the old key stays in use until the new one has signed in too."""
        client = read_client_text(text)
        current = self.app.secrets.google_client
        if current and self.app.secrets.google_tokens and current.client_id != client.client_id:
            self._new_client = client
        else:
            self._new_client = None
            self.app.secrets.google_client = client
            self.app.save()
        return client

    # ------------------------------------------------------------- sign in

    def wanted(self, services: Iterable[Service]) -> list[Service]:
        """The services one sign-in must cover: those asked for, plus the connected ones that
        share the same stored sign-in and would otherwise lose it."""
        asked = set(services)
        roles = {SERVICES[s].role for s in asked}
        return [
            s
            for s, info in SERVICES.items()
            if s in asked or (info.role in roles and self.connected(s))
        ]

    def connected(self, service: Service) -> bool:
        return getattr(self.app.settings, _SETTING[service]) is not None

    def sign_in(self, services: Iterable[Service], **options: Any) -> GoogleToken:
        """Sign in once for these services and keep it for each one it can open.

        A sign-in already stored stays if the new login opens less than it does: an owner
        with two logins can pick either of them on Google's page without breaking the other.
        """
        client = self.client
        if client is None:
            raise NotConfiguredError("First choose the key file you downloaded from Google.")
        wanted = self.wanted(services)
        token = self._sign_in(client, [SERVICES[s].scope for s in wanted], self.app.http, **options)
        roles: list[GoogleRole] = list(dict.fromkeys(SERVICES[s].role for s in wanted))
        kept = {} if self._new_client else dict(self.app.secrets.google_tokens)
        for role in roles:
            old = kept.get(role)
            if old and len(roles) > 1:
                mine = [s for s in wanted if SERVICES[s].role == role]
                if self._opens(token, client, mine) < self._opens(old, client, mine):
                    continue
            kept[role] = token
        self.app.secrets.google_client = client
        self.app.secrets.google_tokens = kept
        self._new_client = None
        self.app.reset_google()
        self.app.save()
        return token

    def not_granted(self, token: GoogleToken, services: Iterable[Service]) -> list[Service]:
        """Boxes the owner left empty on Google's page."""
        return [
            s
            for s in self.wanted(services)
            if token.scopes and SERVICES[s].scope not in token.scopes
        ]

    def _opens(self, token: GoogleToken, client: GoogleOAuthClient, services: list[Service]) -> int:
        """2: the account in use, 1: something (or we can't tell), 0: nothing."""
        credentials = GoogleCredentials(client, token, self.app.http)
        best = 0
        for service in services:
            if token.scopes and SERVICES[service].scope not in token.scopes:
                continue
            try:
                ids = self._ids(service, credentials)
            except AuthError:
                continue  # ended or refused: this sign-in opens nothing
            except (AdsAgentError, httpx.TransportError):
                best = max(best, 1)
                continue
            best = max(best, 2 if self._current(service) in ids else (1 if ids else 0))
        return best

    def _ids(self, service: Service, credentials: TokenSource) -> list[str]:
        if service == "ads":
            return list_accessible_customers(credentials, self.app.http, self._ads_version())
        if service == "search_console":
            sites = SearchConsoleClient(credentials, self.app.http).list_sites()
            return [s["siteUrl"] for s in sites if s.get("permissionLevel") != "siteUnverifiedUser"]
        locations = BusinessProfileClient(credentials, self.app.http).list_locations()
        return [loc["name"] for loc in locations]

    # ---------------------------------------------------------------- look

    def look(self, service: Service, website: str | None = None) -> Look:
        """Ask one service what this sign-in can open. Never raises for a Google problem."""
        info = SERVICES[service]
        token = self.app.secrets.google_token(info.role)
        if self.app.secrets.google_client is None or token is None:
            return Look(service=service, state="signed_out", message=f"{info.name}: not signed in.")
        if token.scopes and info.scope not in token.scopes:
            return Look(
                service=service,
                state="not_allowed",
                message=f"The box for {info.name} wasn't ticked on Google's page. "
                "Sign in again and tick every box.",
            )
        try:
            choices = self._choices(service)
        except httpx.TransportError:
            return Look(service=service, state="no_answer", message=NO_CONNECTION)
        except AdsAgentError as error:
            return self._problem(service, error)
        if not choices:
            return Look(
                service=service,
                state="nothing_here",
                message=NOTHING_HERE[service],
                link=SEARCH_CONSOLE_USERS if service == "search_console" else None,
            )
        chosen, choices = self._best(service, choices, website or self.website())
        return Look(service=service, state="ready", choices=choices, chosen=chosen)

    def _problem(self, service: Service, error: AdsAgentError) -> Look:
        info, project = SERVICES[service], self.project
        if isinstance(error, ApiDisabledError):
            api = _named_api(error, info.apis)
            return Look(
                service=service,
                state="switched_off",
                message=f"The {info.api_name} is still switched off in your Google project. "
                "Switch it on, then check again. Google can need a few minutes for it.",
                link=switch_on_page(api, project),
            )
        if isinstance(error, AuthError):
            if error.reason == "ACCESS_TOKEN_SCOPE_INSUFFICIENT":
                return Look(
                    service=service,
                    state="not_allowed",
                    message=f"The box for {info.name} wasn't ticked on Google's page. "
                    "Sign in again and tick every box.",
                )
            return Look(
                service=service,
                state="signed_out",
                message="Google ended this sign-in. Sign in again.",
            )
        if isinstance(error, ApiError):
            if service == "ads" and error.status == 403:
                message, link = _ads_refusal(error.reason, project)
                return Look(service=service, state="needs_access", message=message, link=link)
            if service == "business_profile" and error.status in (403, 429):
                return Look(
                    service=service,
                    state="needs_access",
                    message="Google must first approve your project for the Business Profile. "
                    "That can take days, and everything else works without it.",
                    link=PROFILE_ACCESS_PAGE,
                )
        return Look(
            service=service, state="no_answer", message=f"{info.name} gave an error: {error}"
        )

    # ------------------------------------------------------------- choices

    def _choices(self, service: Service) -> list[Choice]:
        credentials = self.app.google_credentials(SERVICES[service].role)
        if service == "ads":
            return self._ads_accounts(credentials)
        if service == "search_console":
            return [Choice(id=s, label=_site_label(s)) for s in self._ids(service, credentials)]
        return [
            Choice(
                id=loc["name"],
                label=loc.get("title", "") or loc["name"],
                note=host(loc.get("websiteUri")) or "",
            )
            for loc in BusinessProfileClient(credentials, self.app.http).list_locations()
        ]

    def _ads_accounts(self, credentials: TokenSource) -> list[Choice]:
        """Every real account, also those under a manager account, the busiest one first."""
        found: dict[str, tuple[float, Choice]] = {}
        refused: ApiError | None = None
        for customer_id in self._ids("ads", credentials)[:MAX_ACCOUNTS]:
            try:
                for spend, choice in self._open_account(credentials, customer_id):
                    if choice.id not in found or found[choice.id][1].through:
                        found[choice.id] = (spend, choice)  # direct access beats a detour
            except ApiDisabledError:
                raise
            except ApiError as error:
                if error.status != 403 or error.reason in PROJECT_REFUSED:
                    raise
                if error.reason not in CLOSED_ACCOUNT:
                    refused = error
        if not found and refused:
            raise refused
        return [c for _, c in sorted(found.values(), key=lambda pair: -pair[0])]

    def _open_account(
        self, credentials: TokenSource, customer_id: str
    ) -> list[tuple[float, Choice]]:
        def client(cid: str, manager: str | None = None) -> GoogleAdsClient:
            return GoogleAdsClient(
                GoogleAdsSettings(
                    customer_id=cid, login_customer_id=manager, api_version=self._ads_version()
                ),
                credentials,
                self.app.http,
            )

        def card(cid: str, name: str, currency: str, manager: str | None) -> tuple[float, Choice]:
            rows = client(cid, manager).search(gaql.ACCOUNT_SPEND)
            spend = gaql.micros(rows[0], "metrics.costMicros") if rows else None
            note = f"{spend or 0:,.0f} {currency} spent in the last 30 days"
            return spend or 0.0, Choice(id=cid, label=name, note=note, through=manager)

        rows = client(customer_id).search(gaql.ACCOUNT_CARD)
        account = gaql.parse_account(rows)
        if not (rows and gaql.pick(rows[0], "customer.manager")):
            return [card(customer_id, account.name, account.currency, None)]
        cards = []
        for row in client(customer_id, customer_id).search(gaql.MANAGED_ACCOUNTS):
            cards.append(
                card(
                    str(gaql.pick(row, "customerClient.id")),
                    gaql.pick(row, "customerClient.descriptiveName") or NO_NAME,
                    gaql.pick(row, "customerClient.currencyCode", ""),
                    customer_id,
                )
            )
        return cards

    def _best(
        self, service: Service, choices: list[Choice], website: str | None
    ) -> tuple[str | None, list[Choice]]:
        """The one in use, or the only one, or the one for the shop's website; best first."""
        current = self._current(service)
        wanted_host = host(website)

        def rank(choice: Choice) -> int:
            if choice.id == current:
                return 0
            fits = host(choice.id if service == "search_console" else choice.note)
            if service != "ads" and wanted_host and fits == wanted_host:
                return 1 if choice.id.startswith("sc-domain:") else 2
            return 3

        ordered = sorted(choices, key=rank)  # keeps "busiest first" among equals
        clear = len(ordered) == 1 or rank(ordered[0]) < 3 or service == "ads"
        return (ordered[0].id if clear else None), ordered

    def _current(self, service: Service) -> str | None:
        settings = self.app.settings
        if service == "ads":
            return settings.google_ads.customer_id.replace("-", "") if settings.google_ads else None
        if service == "search_console":
            return settings.search_console.site_url if settings.search_console else None
        return settings.business_profile.location if settings.business_profile else None

    def _ads_version(self) -> str:
        current = self.app.settings.google_ads
        return (current or GoogleAdsSettings(customer_id="0000000000")).api_version

    # -------------------------------------------------------------- choose

    def choose(self, look: Look, choice_id: str | None = None) -> Choice:
        """Save one of the choices of a ``ready`` look (the best one when none is named)."""
        wanted = choice_id or look.chosen
        choice = next((c for c in look.choices if c.id == wanted), None)
        if choice is None:
            raise AdsAgentError("That one isn't on the list any more. Check again and pick one.")
        settings = self.app.settings
        if look.service == "ads":
            settings.google_ads = GoogleAdsSettings(
                customer_id=choice.id,
                login_customer_id=choice.through,
                api_version=self._ads_version(),
            )
        elif look.service == "search_console":
            settings.search_console = SearchConsoleSettings(site_url=choice.id)
        else:
            settings.business_profile = BusinessProfileSettings(
                location=choice.id, title=choice.label
            )
        self.app.save()
        return choice

    def forget(self, service: Service) -> None:
        setattr(self.app.settings, _SETTING[service], None)
        self.app.save()

    def website(self) -> str | None:
        """The shop's website: where its ads send people."""
        try:
            ads = gaql.parse_ad_urls(self.app.google_ads().search(gaql.AD_URLS))
        except (AdsAgentError, httpx.TransportError):
            return None
        hosts = Counter(host(url) for ad in ads for url in ad.final_urls)
        hosts.pop(None, None)
        return hosts.most_common(1)[0][0] if hosts else None


_SETTING: dict[Service, str] = {
    "ads": "google_ads",
    "search_console": "search_console",
    "business_profile": "business_profile",
}
NOTHING_HERE: dict[Service, str] = {
    "ads": "This Google login has no Google Ads account. Use the one you open Google Ads with.",
    "search_console": "This Google login has no website in Search Console. In Search Console open "
    "'Settings', then 'Users and permissions', and add this login there.",
    "business_profile": "This Google login has no Business Profile.",
}
SEARCH_CONSOLE_USERS = "https://search.google.com/search-console/users"
PROFILE_ACCESS_PAGE = "https://developers.google.com/my-business/content/prereqs"


def host(value: str | None) -> str | None:
    """'https://www.example.com/quote/', 'sc-domain:example.com' → 'example.com'."""
    if not value:
        return None
    text = value.removeprefix("sc-domain:").strip()
    if "://" not in text:
        text = "https://" + text
    try:
        name = urllib.parse.urlsplit(text).hostname
    except ValueError:
        return None
    return name.removeprefix("www.") if name else None


def _site_label(site_url: str) -> str:
    if site_url.startswith("sc-domain:"):
        return f"{site_url.removeprefix('sc-domain:')} (the whole website)"
    return site_url


def _ads_refusal(reason: str | None, project: str | None) -> tuple[str, str]:
    """What to do when Google Ads says no, and where."""
    if reason == "MISSING_TOS":
        return (
            "Google wants you to accept the terms of the Google Ads API once. Accept them on "
            "Google's page, then check again.",
            ads_access_page(project),
        )
    if reason == "INCOMPLETE_SIGNUP":
        return (
            "This Google Ads account isn't finished yet. Open Google Ads, answer what is still "
            "missing there, then check again.",
            GOOGLE_ADS,
        )
    return (
        "Google still has your project on 'Test', which can't open real ads accounts. On "
        "Google's page open 'Upgrade access level' and apply for Explorer access. It is free, "
        "and Google usually says yes by itself.",
        ads_access_page(project),
    )


def _named_api(error: ApiDisabledError, apis: tuple[str, ...]) -> str:
    """The Business Profile has three APIs; Google's answer names the one that is off."""
    text = f"{error.details}"
    return next((api for api in apis if api in text), apis[0])
