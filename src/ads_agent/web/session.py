"""What the page shows and what its buttons do, without any HTTP in it.

One ``Session`` lives as long as the start window. Slow work (Google's sign-in, reading the
accounts) runs in the background, one job at a time, and the page asks ``state()`` how far
it is. The page only ever gets what it has to show: never a key, a token or a client secret.
"""

from __future__ import annotations

import re
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, field_validator

from ads_agent import __version__, demo, pipeline
from ads_agent.agents import find, offered_names
from ads_agent.analysis.findings import Findings
from ads_agent.changes.models import Plan
from ads_agent.command import command
from ads_agent.config import ShopSettings
from ads_agent.connectors.google_auth import sign_in
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError, AuthError, NotConfiguredError
from ads_agent.guide import hint
from ads_agent.report.plain import PlainReport, build
from ads_agent.report.wording import amount
from ads_agent.setup.google import (
    SERVICES,
    GoogleSetup,
    Look,
    Service,
    SignIn,
    key_page,
    publish_page,
)
from ads_agent.shop import SERVICES as SHOP_SERVICES
from ads_agent.snapshot.models import Snapshot
from ads_agent.storage.workspace import Run

REPORT_DAYS = 28
SIGN_IN_PAGE_SECONDS = 10
EXAMPLE = demo.RUN_ID
BROKEN = "Something went wrong here. The start window shows the details."
STOPPED = "Something else was started, so this one stopped."
# What the page connects. The Business Profile needs Google's approval first, so it stays
# in the terminal wizard; a profile connected there is shown and used here too.
PAGE_SERVICES: tuple[Service, ...] = ("ads", "search_console")

Job = Literal["sign_in", "check", "report", "suggest"]
Replaced = Callable[[], bool]


class ShopAnswers(BaseModel):
    """The form 'About your shop'. Empty answers are fine; each one switches on a check."""

    services: list[str] = Field(default_factory=list, max_length=len(SHOP_SERVICES))
    monthly_budget: float | None = None
    lead_limit: float | None = None
    protected: str = Field("", max_length=1000)

    @field_validator("services")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        return [key for key in SHOP_SERVICES if key in value]

    @field_validator("monthly_budget", "lead_limit", mode="before")
    @classmethod
    def _an_amount(cls, value: Any) -> float | None:
        return amount(value) if isinstance(value, str) else value


class Session:
    def __init__(self, app: AppContext, sign_in_fn: SignIn = sign_in) -> None:
        self.app = app
        self.google = GoogleSetup(app, sign_in_fn)
        self.page_url = ""  # where Google sends the browser back to; the server fills it in
        self._lock = threading.RLock()
        self._busy: dict[str, str] | None = None
        self._error: dict[str, str] | None = None
        self._number = 0  # of the newest job; older ones notice and stop
        self._looks: dict[Service, Look] = {}

    # --------------------------------------------------------------- state

    def state(self) -> dict[str, Any]:
        """Everything the page needs to draw itself."""
        with self._lock:
            settings, secrets = self.app.settings, self.app.secrets
            token = secrets.google_token("ads")
            return {
                "version": __version__,
                "folder": str(self.app.paths.home),
                "busy": self._busy,
                "error": self._error,
                "google": {
                    "key": self.google.client is not None,
                    "key_page": key_page(),
                    "signed_in": token is not None and not self.google.has_new_key,
                    "connected": settings.google_ads is not None and token is not None,
                    "ends": bool(token and token.ends_at),
                    "publish_page": publish_page(self.google.project),
                    "checked": bool(self._looks),
                    "services": [self._service(s) for s in self._shown_services()],
                },
                "shop": {
                    "services": settings.shop.services,
                    "monthly_budget": settings.shop.monthly_budget,
                    "lead_limit": settings.rules.target_cpa,
                    "protected": ", ".join(settings.rules.protected_keywords),
                    "choices": [{"id": k, "name": s.name} for k, s in SHOP_SERVICES.items()],
                },
                "report": self._newest_report(),
                "model": find(settings.agent.provider).title if self.app.has_model() else None,
                "models": offered_names(),
                "commands": {
                    "apply": command("apply"),
                    "edit": command("edit"),
                    "model": command("setup --only model"),
                    "keywords": command("keywords"),
                },
            }

    def _shown_services(self) -> list[Service]:
        extra: list[Service] = ["business_profile"] if self.app.settings.business_profile else []
        return [*PAGE_SERVICES, *extra]

    def _service(self, service: Service) -> dict[str, Any]:
        look = self._looks.get(service) or Look(service=service, state="signed_out")
        return {
            "name": SERVICES[service].name,
            **look.model_dump(),
            "hint": hint(service, "missing").model_dump(),
        }

    def _newest_report(self) -> str | None:
        runs = self.app.workspace.list_runs()
        return next((run.id for run in reversed(runs) if run.has(pipeline.PLAN)), None)

    # ---------------------------------------------------------------- jobs

    def _start(self, job: Job, text: str, work: Callable[[Replaced], None]) -> None:
        """Run ``work`` in the background. A new job makes an older one stop and be ignored."""
        with self._lock:
            self._stop()
            number = self._number
            self._busy = {"job": job, "text": text}

        def replaced() -> bool:
            return number != self._number

        def run() -> None:
            error: dict[str, str] | None = None
            try:
                work(replaced)
            except (AuthError, NotConfiguredError) as problem:
                error = {"text": str(problem), "fix": "connect"}
            except AdsAgentError as problem:
                error = {"text": str(problem)}
            except httpx.TransportError:
                error = {"text": NO_CONNECTION}
            except Exception:  # shown in the start window; the page stays usable
                traceback.print_exc()
                error = {"text": BROKEN}
            with self._lock:
                if not replaced():
                    self._busy = None
                    self._error = {"job": job, **error} if error else None

        threading.Thread(target=run, daemon=True).start()

    def _stop(self) -> None:
        self._number += 1
        self._busy = self._error = None

    def _say(self, job: Job, text: str, replaced: Replaced) -> None:
        with self._lock:
            if not replaced():
                self._busy = {"job": job, "text": text}

    def wait(self, seconds: float = 30) -> None:
        """Until the running job is done (for tests)."""
        end = time.monotonic() + seconds
        while self._busy and time.monotonic() < end:
            time.sleep(0.01)

    # -------------------------------------------------------------- Google

    def save_key(self, text: str) -> None:
        with self._lock:
            self.google.save_key(text)
            self._stop()  # a sign-in still waiting belongs to the old key
            self._looks = {}

    def sign_in(self, services: list[Service] | None = None) -> str:
        """Start a sign-in and return Google's page for it, for the browser to open."""
        wanted = services or self._shown_services()
        page: list[str] = []
        ready = threading.Event()

        def show(url: str) -> None:
            page.append(url)
            ready.set()

        def work(replaced: Replaced) -> None:
            try:
                self.google.sign_in(
                    wanted,
                    show_url=show,
                    open_browser=False,
                    back_to=self.page_url or None,
                    stop=replaced,
                )
            finally:
                ready.set()
            self._check(replaced)

        self._start("sign_in", "Waiting for Google", work)
        ready.wait(SIGN_IN_PAGE_SECONDS)
        if not page:
            raise AdsAgentError((self._error or {}).get("text") or "That didn't start. Try again.")
        return page[0]

    def check(self) -> None:
        """Ask Google again what works, after the owner switched something on."""
        self._start("check", "Asking Google what it can see", self._check)

    def _check(self, replaced: Replaced) -> None:
        self._say("check", "Asking Google what it can see", replaced)
        looks: dict[Service, Look] = {}
        for service in self._shown_services():
            looks[service] = look = self.google.look(service)
            if replaced():
                return
            if look.state == "ready" and look.chosen:
                # Take the obvious one; the page shows it and asks "Is this your shop?".
                self.google.choose(look)
        with self._lock:
            self._looks = looks

    def choose(self, service: Service, choice_id: str) -> None:
        with self._lock:
            look = self._looks.get(service)
            if look is None or look.state != "ready":
                raise AdsAgentError("Check the connection again first.")
            self.google.choose(look, choice_id)
            self._looks[service] = look.model_copy(update={"chosen": choice_id})

    # ---------------------------------------------------------------- shop

    def save_shop(self, answers: ShopAnswers) -> None:
        with self._lock:
            settings = self.app.settings
            settings.shop = ShopSettings(
                services=answers.services, monthly_budget=answers.monthly_budget
            )
            settings.rules.target_cpa = answers.lead_limit
            words = re.split(r"[,\n]", answers.protected)
            settings.rules.protected_keywords = [w.strip() for w in words if w.strip()]
            self.app.save()

    # -------------------------------------------------------------- report

    def make_report(self) -> None:
        """Read the accounts and run the code checks: seconds, and it costs nothing."""
        self.app.google_ads()  # not connected yet: say so now, not in the background

        def work(replaced: Replaced) -> None:
            run, _ = pipeline.pull(self.app, REPORT_DAYS)
            self._say("report", "Checking your ads and the pages they lead to", replaced)
            pipeline.analyze(self.app, run, use_model=False)

        self._start("report", "Reading your Google Ads", work)

    def suggest(self) -> None:
        """Ask the owner's AI model about the newest report. Minutes, and it uses their credit,
        so only ever after a click."""
        run = self.app.workspace.get_run()
        doing = "Asking for suggestions"

        def work(replaced: Replaced) -> None:
            def say(why: str) -> None:
                if replaced():  # nobody waits for it any more, and each question counts
                    raise AdsAgentError(STOPPED)
                self._say("suggest", why or doing, replaced)

            pipeline.analyze(self.app, run, use_model=True, say=say)

        self._start("suggest", doing, work)

    def report(self, run_id: str) -> PlainReport:
        if run_id == EXAMPLE:
            snapshot, findings, plan, history = demo.report()
            return build(snapshot, findings, plan, demo.settings(), history, example=True)
        run: Run = self.app.workspace.get_run(run_id)
        snapshot = run.load(pipeline.SNAPSHOT, Snapshot)
        return build(
            snapshot,
            run.load(pipeline.FINDINGS, Findings),
            run.load(pipeline.PLAN, Plan),
            self.app.settings,
            pipeline.earlier_changes(self.app, run, snapshot),
        )
