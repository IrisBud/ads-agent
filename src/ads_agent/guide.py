"""The guide: what is missing, what works without it, and how an owner gets it.

Hardly any shop has everything. An agency runs the ads, a cousin made the website, nobody ever
opened Search Console. That never stops the rest: every part of Ads Agent works with what is there,
and the guide says what one more connection would add.

It is a part of its own, with fixed rules and no AI: it has to work before an AI is connected, it
costs nothing, and it can't make up a step that doesn't exist. The steps are the ones in Google's
own help pages. ``ads-agent guide``, the report and the page all show what it says.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, get_args

import httpx
from pydantic import BaseModel, Field

from ads_agent.command import command
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError
from ads_agent.report.wording import many
from ads_agent.setup.google import (
    GOOGLE_ADS,
    PROFILE_ACCESS_PAGE,
    SEARCH_CONSOLE_USERS,
    GoogleSetup,
    Service,
)
from ads_agent.snapshot.models import Snapshot

Source = Literal["ads", "search_console", "business_profile", "website", "model"]
State = Literal["works", "missing", "broken"]
SOURCES: tuple[Source, ...] = get_args(Source)  # what helps most comes first
GOOGLE: tuple[Service, ...] = ("ads", "search_console", "business_profile")
SKIPPED = " skipped: "


@dataclass(frozen=True)
class Topic:
    name: str
    adds: str
    without: str
    connect: str
    """The command that connects it."""
    link: str | None = None
    cases: dict[str, str] = field(default_factory=dict)
    """Where an owner may stand, and what to do then."""


TOPICS: dict[Source, Topic] = {
    "ads": Topic(
        name="Google Ads",
        adds="What your ads cost, what they bring, and what to change.",
        without="There is no report about your ads. You can still find keywords from Search "
        "Console and Google Maps, and look around in the made-up shop.",
        connect="setup --only google",
        link=GOOGLE_ADS,
        cases={
            "It's under another login": "Sign in with the login you open Google Ads with.",
            "Somebody runs the ads for you": "Ask them to add your Google login in Google Ads, "
            "under 'Admin', then 'Access and security'. Best is an account that belongs to you: "
            "then everything it learned stays with you when you change who looks after it.",
            "You don't advertise yet": "Find out what people search first, with Search Console. "
            "Ads Agent can't build your first campaign yet, but it finds the words for it.",
        },
    ),
    "search_console": Topic(
        name="Search Console",
        adds="Which searches already find your website for free. The best source for keywords.",
        without="Everything about your ads works. Keywords come only from the searches your ads "
        "already show for.",
        connect="setup --only google",
        link=SEARCH_CONSOLE_USERS,
        cases={
            "Somebody else looks after your website": "Ask them to add your Google login in Search "
            "Console, under 'Settings', then 'Users and permissions'.",
            "Nobody ever opened it": "Add your website at search.google.com/search-console. It is "
            "free. The first numbers can take a few days.",
            "You have no website": "Skip it.",
        },
    ),
    "business_profile": Topic(
        name="Business Profile",
        adds="Calls, direction requests and searches on Google Maps, without paying for ads.",
        without="Everything about your ads works. Calls from Google Maps aren't in the report.",
        connect="setup --only google",
        link=PROFILE_ACCESS_PAGE,
        cases={
            "Your shop is on Google Maps": "Google wants to approve you first. Your profile must "
            "be verified and active for 60 days, with a website on it. Ask on Google's page, and "
            "connect it after the yes.",
            "Somebody else looks after it": "Ask them to add your Google login in the profile, "
            "under 'Business Profile settings', then 'People and access'.",
            "Your shop isn't on Google Maps": "Add it at business.google.com. It is free and "
            "brings calls by itself, with or without ads.",
        },
    ),
    "website": Topic(
        name="Website code",
        adds="Whether every ad leads to a page that is really in your website's code.",
        without="Ads Agent still opens every page your ads lead to and checks that it works.",
        connect="setup --only website",
        cases={
            "The code is on this computer or on GitHub": "Connect the folder or the repository. "
            "It is only read.",
            "Somebody else built your website": "Ask for a copy of the code, or for access on "
            "GitHub. Best is a copy that belongs to you: then a page and the ad that leads to it "
            "can be changed together.",
            "It's made with Wix, Squarespace or the like": "There is no code to connect. Skip it.",
        },
    ),
    "model": Topic(
        name="AI model",
        adds="Suggestions, one yes or no at a time.",
        without="The report, the checks, the keywords and your own changes work without an AI.",
        connect="setup --only model",
        cases={
            "You want to try it for free": "Take Gemini. It has a free level. On it, Google "
            "may use what it gets to improve its products.",
            "You have an account with one of the companies": "Use its key. You pay that company "
            "for what you use.",
        },
    ),
}


class Case(BaseModel):
    when: str
    do: str


class Hint(BaseModel):
    """What the guide says about one connection."""

    source: Source
    name: str
    state: State
    now: str = Field("", description="What is connected, or what went wrong")
    adds: str
    without: str
    cases: list[Case] = Field(description="Empty when it is connected, or was until now")
    link: str | None = None
    command: str = Field(description="What connects it, ready to type")


def hint(source: Source, state: State, now: str = "", link: str | None = None) -> Hint:
    topic = TOPICS[source]
    cases = topic.cases if state == "missing" else {}
    return Hint(
        source=source,
        name=topic.name,
        state=state,
        now=now,
        adds=topic.adds,
        without=topic.without,
        cases=[Case(when=when, do=do) for when, do in cases.items()],
        link=link or (topic.link if state == "missing" else None),
        command=command(topic.connect),
    )


def next_best(hints: list[Hint]) -> Hint | None:
    """What to do first: repair what worked before, then add what helps most."""
    broken = [h for h in hints if h.state == "broken"]
    return next(iter(broken + [h for h in hints if h.state == "missing"]), None)


def connected(app: AppContext) -> dict[Source, bool]:
    """What is set up on this computer. Asks nobody, so it can't tell whether it still works."""
    settings, secrets = app.settings, app.secrets
    data = secrets.google_token("data") is not None
    return {
        "ads": settings.google_ads is not None and secrets.google_token("ads") is not None,
        "search_console": settings.search_console is not None and data,
        "business_profile": settings.business_profile is not None and data,
        "website": settings.website_folder is not None
        or (settings.github is not None and secrets.github() is not None),
        "model": app.has_model(),
    }


def look_around(app: AppContext, google: GoogleSetup | None = None) -> list[Hint]:
    """Ask every connection whether it works right now. Read-only, and one never stops another."""
    google = google or GoogleSetup(app)
    return [
        *(_google(app, google, service) for service in GOOGLE),
        _website(app),
        _model(app),
    ]


def from_report(snapshot: Snapshot) -> list[Hint]:
    """What this report had to do without."""
    said: dict[str, str] = {}
    for warning in snapshot.warnings:
        name, _, reason = warning.partition(SKIPPED)
        said[name] = reason
    read: dict[Source, bool] = {
        "search_console": snapshot.search_queries is not None,
        "business_profile": snapshot.business_profile is not None,
        "website": snapshot.repo_files is not None,
    }
    hints = []
    for source, there in read.items():
        if there:
            continue
        reason = said.get(TOPICS[source].name, "")
        hints.append(hint(source, "broken" if reason else "missing", reason))
    return hints


# ------------------------------------------------------------ one at a time


def _google(app: AppContext, google: GoogleSetup, service: Service) -> Hint:
    if not google.connected(service):
        return hint(service, "missing")
    look = google.look(service)
    if look.state != "ready":
        return hint(service, "broken", look.message, look.link)
    settings = app.settings
    in_use = {
        "ads": settings.google_ads and settings.google_ads.customer_id.replace("-", ""),
        "search_console": settings.search_console and settings.search_console.site_url,
        "business_profile": settings.business_profile and settings.business_profile.location,
    }[service]
    mine = next((c.label for c in look.choices if c.id == in_use), None)
    if mine is None:
        text = "This login can't open the one that was connected any more. Connect it again."
        return hint(service, "broken", text)
    return hint(service, "works", mine)


def _website(app: AppContext) -> Hint:
    settings = app.settings
    try:
        if folder := app.website_folder():
            return hint(
                "website", "works", f"{folder.name}, {many(len(folder.list_files()), 'file')}"
            )
        if settings.github and (github := app.github()):
            github.get_repo(settings.github.repo)
            return hint("website", "works", settings.github.repo)
    except httpx.TransportError:
        return hint("website", "broken", NO_CONNECTION)
    except AdsAgentError as problem:
        return hint("website", "broken", str(problem))
    return hint("website", "missing")


def _model(app: AppContext) -> Hint:
    if not app.has_model():
        return hint("model", "missing")
    return hint("model", "works", app.settings.agent.provider.capitalize())
