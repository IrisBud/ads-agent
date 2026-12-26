"""The setup wizard in the terminal. Each step connects one service and proves it works with a read.

Order follows how an owner thinks about it: the website's code first (GitHub or a
folder on this computer), then Google (Google Ads, Search Console, Business Profile),
then the AI company whose model runs the review, the owner's choice, or none. Google
Ads can be on a different Google account than Search Console and the Business Profile;
then there are two sign-ins. Every step can be skipped or re-run alone:
``ads-agent setup --only website|google|model``. A step that doesn't work out never stops
the next one: hardly any shop has everything. Nothing here changes any account; every check
is a read.

Enter must always be the safe answer: it keeps what is already connected. The Google part
is ``setup/google.py``, shared with the page that ``ads-agent start`` opens.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import httpx
from rich.markup import escape

from ads_agent.agents import Provider, library, offered, offered_names
from ads_agent.command import command
from ads_agent.config import GitHubSettings, WebsiteFolderSettings
from ads_agent.connectors.github import GitHubClient
from ads_agent.connectors.google_auth import NOT_A_KEY, sign_in
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.connectors.website_folder import WebsiteFolder
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, AuthError, NotConfiguredError
from ads_agent.guide import SOURCES, TOPICS, connected
from ads_agent.setup.google import (
    SERVICES,
    GoogleSetup,
    Look,
    Service,
    SignIn,
    key_page,
    publish_page,
)
from ads_agent.setup.prompter import Prompter

STEPS = ("website", "google", "model")
ALIASES = {"github": "website", "claude": "model"}  # names from 0.1.0
WEBSITE_SOURCES = ["A folder on this computer", "A GitHub repository", "Skip"]
NO_MODEL = "No model for now (the checks and the report work without one)"
PICK: dict[Service, str] = {
    "ads": "Which Google Ads account?",
    "search_console": "Which property?",
    "business_profile": "Which business?",
}
SIGN_IN_FIXES = ("signed_out", "not_allowed", "nothing_here")
TRIES = 3
MAX_KEY_FILE_BYTES = 100_000
T = TypeVar("T")


def read_key_file(answer: str) -> str:
    """The text of a file whose path was typed, pasted or dragged into the window."""
    raw = answer.strip()
    if not raw:
        raise NotConfiguredError("I need the file first. Drag it into this window, then Enter.")
    spellings = [raw, raw.strip("'\"")]
    try:
        parts = shlex.split(raw)  # a dragged file has its spaces written as "\\ "
    except ValueError:
        parts = []
    if len(parts) == 1:
        spellings.append(parts[0])
    path = next((p for s in spellings if (p := Path(s).expanduser()).exists()), None)
    if path is None:
        raise NotConfiguredError(f"I can't find that file: {raw}")
    if path.is_dir():
        raise NotConfiguredError("That is a folder. I need the .json file inside it.")
    try:
        if path.stat().st_size > MAX_KEY_FILE_BYTES:
            raise NotConfiguredError(NOT_A_KEY)
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise NotConfiguredError(NOT_A_KEY) from error
    except OSError as error:
        raise NotConfiguredError(
            f"This computer didn't let me read that file ({error.strerror}). "
            "Copy it to another folder, for example your Documents, and try that one."
        ) from error


class Wizard:
    def __init__(self, app: AppContext, ui: Prompter, sign_in_fn: SignIn = sign_in) -> None:
        self.app = app
        self.ui = ui
        self.google_setup = GoogleSetup(app, sign_in_fn)

    def run(self, only: str | None = None) -> None:
        only = ALIASES.get(only, only) if only else None
        if only and only not in STEPS:
            raise AdsAgentError(f"--only must be one of: {', '.join(STEPS)}")
        self.ui.say(
            "[bold]ads-agent setup[/bold]\n"
            "I'll connect your website's code, Google Ads, Search Console, your Business Profile "
            f"and the model ({offered_names()}). Each one is checked with a read; nothing in your "
            "accounts changes.\n"
            "Settings are saved in "
            f"{self.app.paths.home} (secrets with owner-only permissions).\n"
        )
        steps = {"website": self.website, "google": self.google, "model": self.model}
        if only:
            steps[only]()
            self.app.save()
        else:
            for name in STEPS:
                self._never_stop(steps[name], again=name)
                self.app.save()
        self._end()

    def _never_stop(self, step: Callable[[], None], again: str) -> None:
        """What can't be connected today is said, and then the next step comes."""
        try:
            step()
        except (AdsAgentError, httpx.TransportError) as problem:
            why = str(problem) if isinstance(problem, AdsAgentError) else NO_CONNECTION
            self.ui.say(
                f"[yellow]![/yellow] {escape(why)}\n"
                "That's all right, the rest works without it. To try it again later: "
                f"[bold]{command('setup --only ' + again)}[/bold]"
            )

    def _end(self) -> None:
        there = connected(self.app)
        marks = [
            f"[green]✓[/green] {TOPICS[s].name}" if there[s] else f"[dim]– {TOPICS[s].name}[/dim]"
            for s in SOURCES
        ]
        self.ui.say("\n[bold green]Setup done.[/bold green]\n" + "\n".join(marks))
        if there["ads"]:
            self.ui.say(
                f"\nNext: [bold]{command('run')}[/bold], or [bold]{command('start')}[/bold] for "
                "the page."
            )
        elif there["search_console"] or there["business_profile"]:
            self.ui.say(
                "\nWithout Google Ads there is no report yet. But you can already find out what "
                f"people search: [bold]{command('keywords')}[/bold]"
            )
        if not all(there.values()):
            self.ui.say(
                "What each one would add, what works without it and how to get it: "
                f"[bold]{command('guide')}[/bold]"
            )

    def _retry(self, step: Callable[[], T]) -> T:
        """After a wrong answer, say why and ask again instead of ending the setup."""
        for _ in range(TRIES - 1):
            try:
                return step()
            except AdsAgentError as error:
                self.ui.say(f"[yellow]![/yellow] {escape(str(error))}")
        return step()

    # ------------------------------------------------------------ 1. Website

    def website(self) -> None:
        self.ui.say("\n[bold]1. Website code[/bold] lets me check that ads point at real pages.")
        settings = self.app.settings
        current = 0 if settings.website_folder else (1 if settings.github else 2)
        source = self.ui.choose("Where is your website's code?", WEBSITE_SOURCES, default=current)
        if source == 0:
            self._retry(self._website_folder)
        elif source == 1:
            self._github()
        else:
            self.app.settings.website_folder = None
            self.app.settings.github = None

    def _website_folder(self) -> None:
        current = self.app.settings.website_folder
        answer = self.ui.ask("Folder path", default=current.path if current else None)
        if not answer:
            raise NotConfiguredError("I need the folder first. Drag it into this window.")
        path = Path(answer).expanduser()
        files = WebsiteFolder(path).list_files()
        self.app.settings.website_folder = WebsiteFolderSettings(path=str(path.resolve()))
        self.app.settings.github = None
        self.ui.say(f"[green]✓[/green] {path.name}: {len(files)} files")

    def _github(self) -> None:
        current = self.app.settings.github.repo if self.app.settings.github else None
        repo = self.ui.ask("Repository (owner/name)", default=current).strip("/")
        token = self.app.secrets.github()
        if not token:
            self.ui.say(
                "Create a fine-grained token at github.com/settings/personal-access-tokens:\n"
                "only this repository, permission Contents: Read-only."
            )
            token = self.ui.ask("GitHub token", secret=True)
            self.app.secrets.github_token = token
        info = GitHubClient(token, self.app.http).get_repo(repo)
        self.app.settings.github = GitHubSettings(repo=repo, branch=info.get("default_branch"))
        self.app.settings.website_folder = None
        visibility = "private" if info.get("private") else "public"
        self.ui.say(
            f"[green]✓[/green] {info.get('full_name')} "
            f"({visibility}, branch {info.get('default_branch')})"
        )

    # ------------------------- 2. Google: Ads, Search Console, Business Profile

    def google(self) -> None:
        self.ui.say("\n[bold]2. Google[/bold]: Google Ads, Search Console, your Business Profile.")
        self._key_file()
        services = self._wanted_services()
        looks = {s: self.google_setup.look(s) for s in services}
        missing = [s for s in services if looks[s].state in SIGN_IN_FIXES]
        again: list[Service] = []
        if self.google_setup.has_new_key:
            again = services
        elif missing:
            again = missing
        elif self.ui.confirm("Your Google sign-in works. Sign in again anyway?", default=False):
            again = services
        if again:
            self._google_sign_in(again)

        done: dict[Service, Look] = {}
        for service in services:
            look = self.google_setup.look(service) if again else looks[service]
            done[service] = self._settle(service, look, done)
        if done["ads"].state != "ready":  # the rest is optional, Google Ads isn't
            raise AdsAgentError(_with_link(done["ads"]))

    def _wanted_services(self) -> list[Service]:
        services: list[Service] = ["ads"]
        optional: dict[Service, tuple[str, bool]] = {
            "search_console": ("Connect Search Console?", True),
            "business_profile": (
                "Connect your Business Profile (Google Maps)? Google must approve that first.",
                self.app.settings.business_profile is not None,
            ),
        }
        for service, (question, default) in optional.items():
            if self.ui.confirm(question, default=default):
                services.append(service)
            else:
                self.google_setup.forget(service)
        return services

    def _key_file(self) -> None:
        if self.google_setup.client and not self.ui.confirm(
            "Your Google key is saved. Use another key file?", default=False
        ):
            return
        self.ui.say(
            "You need a free key of your own from Google, made with the login you use for\n"
            "Google Ads:\n"
            f"  1. Open {key_page()}\n"
            "  2. 'Desktop app' is already chosen. Accept the terms and press Continue.\n"
            "  3. Press 'Download JSON'. Then drag that file into this window.\n"
            "More help: docs/google-cloud-setup.md"
        )

        def ask() -> None:
            self.google_setup.save_key(
                read_key_file(self.ui.ask("Path to the client JSON you downloaded"))
            )

        self._retry(ask)
        self.ui.say("[green]✓[/green] Key saved")

    def _google_sign_in(self, services: list[Service]) -> None:
        names = " and ".join(SERVICES[s].name for s in services)
        self.ui.say(
            f"Opening Google's sign-in page in your browser. Sign in with the login you use for "
            f"{names}, and tick every box."
        )
        token = self.google_setup.sign_in(services, show_url=self._show_url)
        self.ui.say("[green]✓[/green] Signed in to Google")
        missing = self.google_setup.not_granted(token, services)
        if missing:
            self.ui.say(
                "[yellow]![/yellow] Google didn't grant: "
                f"{', '.join(SERVICES[s].name for s in missing)}. The boxes weren't all ticked."
            )
        if token.ends_at:
            page = publish_page(self.google_setup.project)
            self.ui.say(
                "[yellow]![/yellow] Google will end this sign-in in about 7 days, because your "
                f"project is on 'Testing'. Press 'Publish app' on {page} and sign in once more; "
                "then it stays."
            )

    def _settle(self, service: Service, look: Look, done: dict[Service, Look]) -> Look:
        """Pick the account of one service, with another Google login if this one has none.

        What was connected before stays in the settings when a service doesn't answer now."""
        name, role = SERVICES[service].name, SERVICES[service].role
        neighbour = next(
            (s for s, o in done.items() if SERVICES[s].role == role and o.state == "ready"), None
        )
        for _ in range(TRIES - 1):
            if look.state not in SIGN_IN_FIXES:
                break
            if neighbour:
                self.ui.say(
                    f"[yellow]![/yellow] {look.message} It must be on the same login as "
                    f"{SERVICES[neighbour].name}. Add that login as a user, then run this again."
                )
                break
            if not self.ui.confirm(
                f"{look.message} Sign in with another Google login for {name}?", default=True
            ):
                break
            self._google_sign_in([service])
            look = self.google_setup.look(service)
        if look.state != "ready":
            if service != "ads":
                self.ui.say(f"[yellow]![/yellow] {name} skipped: {escape(_with_link(look))}")
            return look
        index = 0
        if len(look.choices) > 1:
            labels = [f"{c.label} ({c.note})" if c.note else c.label for c in look.choices]
            index = self.ui.choose(PICK[service], labels)
        choice = self.google_setup.choose(look, look.choices[index].id)
        number = f" ({choice.id})" if service == "ads" else ""
        self.ui.say(f"[green]✓[/green] {name}: {escape(choice.label)}{number}")
        return look

    def _show_url(self, url: str) -> None:
        self.ui.say(f"If the browser didn't open, paste this link into it:\n{url}")

    # -------------------------------------------------------------- 3. Model

    def model(self) -> None:
        self.ui.say(
            "\n[bold]3. The model[/bold] explains the numbers and proposes changes.\n"
            "It only ever sees a short summary of the facts and what its read-only tools\n"
            "return, never your logins. Every change still waits for your OK."
        )
        agent = self.app.settings.agent
        in_use = agent.provider if self.app.has_model() else None
        providers = offered()
        choice = self.ui.choose(
            "Which company's model should run your agent?",
            [p.label + (" (current)" if p.name == in_use else "") for p in providers] + [NO_MODEL],
            default=next((i for i, p in enumerate(providers) if p.name == in_use), len(providers)),
        )
        if choice == len(providers):
            self.ui.say(f"No model connected. Add one any time: {command('setup --only model')}")
            return
        provider = providers[choice]
        if not provider.installed():
            library.fetch(provider, self.ui.say)
        agent.provider = provider.name
        if not self._access_on_this_computer(provider):
            self.ui.say(f"\n{provider.key_help}")
            self._retry(lambda: self._new_key(provider))

    def _access_on_this_computer(self, provider: Provider) -> bool:
        """Use a saved key, or a sign-in without one if the company has that."""
        has_key = bool(provider.key_in(self.app.secrets))
        how = ""
        if has_key:
            if self.ui.confirm("Use a new key?", default=False):
                return False
        elif provider.sign_in:
            how = f", with your {provider.title} {provider.sign_in.name} (no key)"
        else:
            return False
        try:
            self._check_model(provider, how)
        except (NotConfiguredError, AuthError) as error:
            if has_key:
                self.ui.say(f"[yellow]![/yellow] {escape(str(error))}")
            return False
        return True

    def _new_key(self, provider: Provider) -> None:
        key = self.ui.ask(f"Your {provider.title} key", secret=True)
        if not key:
            raise NotConfiguredError("I need the key first. Paste it, then press Enter.")
        provider.save_key(self.app.secrets, key)
        self._check_model(provider)

    def _check_model(self, provider: Provider, how: str = "") -> None:
        agent = self.app.agent()
        name = agent.check_access()
        self.ui.say(f"[green]✓[/green] {provider.label}: {name} ({agent.model}){how}")


def _with_link(look: Look) -> str:
    return look.message + (f"\n{look.link}" if look.link else "")
