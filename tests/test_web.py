"""The page that ``ads-agent start`` opens: its session, its server and who may talk to it."""

from __future__ import annotations

import http.client
import json
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from ads_agent.agents import ReviewOutcome, ReviewTask
from ads_agent.cli import app as cli_app
from ads_agent.config import GoogleToken, Paths
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.context import AppContext
from ads_agent.errors import (
    AdsAgentError,
    AuthError,
    ModelUnavailableError,
    NotConfiguredError,
)
from ads_agent.web import server as server_mod
from ads_agent.web.server import FILES, KEY_HEADER, MAX_BODY, PageServer, serve
from ads_agent.web.session import BROKEN, EXAMPLE, Session, ShopAnswers, amount
from tests.fakes import FakeAnthropic, FakeWorld, claude_answer, http_client

FAR = 4_000_000_000
GOOGLE_PAGE = "https://accounts.google.com/o/oauth2/v2/auth?client_id=x"
KEY_FILE = json.dumps(
    {
        "installed": {
            "client_id": "571-abc.apps.googleusercontent.com",
            "client_secret": "client-secret-value",
            "project_id": "my-shop",
        }
    }
)


def signs_in(
    client: Any, scopes: list[str], http: Any, *, show_url: Callable[[str], None], **options: Any
) -> GoogleToken:
    """The owner said yes on Google's page."""
    show_url(GOOGLE_PAGE)
    return GoogleToken(
        refresh_token="refresh-value", access_token="access-value", expires_at=FAR, scopes=scopes
    )


def waits(
    client: Any, scopes: list[str], http: Any, *, show_url: Any, stop: Any, **options: Any
) -> GoogleToken:
    """The owner never finishes on Google's page."""
    show_url(GOOGLE_PAGE)
    while not stop():
        threading.Event().wait(0.005)
    raise AuthError("No answer came back from Google. Start the sign-in again.")


@pytest.fixture
def app(isolated_env: Path, world: FakeWorld) -> AppContext:
    """Nothing connected yet."""
    return AppContext(Paths(isolated_env), http=world.client())


@pytest.fixture
def session(app: AppContext) -> Session:
    return Session(app, signs_in)


def connect(session: Session) -> None:
    session.save_key(KEY_FILE)
    assert session.sign_in() == GOOGLE_PAGE
    session.wait()


class TestFirstSetup:
    def test_from_nothing_to_the_first_report(self, session: Session, world: FakeWorld) -> None:
        google = session.state()["google"]
        assert not (google["key"] or google["signed_in"] or google["connected"])

        connect(session)
        state = session.state()
        google = state["google"]
        assert google["key"] and google["signed_in"] and google["connected"] and google["checked"]
        assert [(s["name"], s["state"], s["chosen"]) for s in google["services"]] == [
            ("Google Ads", "ready", "1234567890"),
            ("Search Console", "ready", "sc-domain:example.com"),
        ]
        assert state["busy"] is None and state["error"] is None and state["report"] is None

        session.save_shop(ShopAnswers(services=["tint"], monthly_budget="1000"))
        session.make_report()
        session.wait()
        state = session.state()
        assert state["error"] is None and state["report"]
        report = session.report(state["report"])
        assert (report.shop, report.example) == ("Example Wraps Co", False)
        assert any("more than the $1,000 you want" in c.title for c in report.cards)
        assert world.mutations == []  # looking never changes anything

    def test_the_answers_are_still_there_after_a_restart(self, session: Session) -> None:
        connect(session)
        session.save_shop(ShopAnswers(services=["ppf"], lead_limit="$120", protected="tesla"))
        again = Session(AppContext(session.app.paths, http=session.app.http)).state()
        assert again["google"]["connected"] and not again["google"]["checked"]
        assert (again["shop"]["services"], again["shop"]["lead_limit"]) == (["ppf"], 120)
        assert again["shop"]["protected"] == "tesla"

    def test_the_page_never_gets_a_secret(self, session: Session) -> None:
        connect(session)
        session.app.secrets.anthropic_api_key = "model-key-value"
        shown = json.dumps(session.state())
        assert "my-shop" in shown  # the project's name is in the links; that is all
        for secret in ("client-secret-value", "refresh-value", "access-value", "model-key-value"):
            assert secret not in shown

    def test_a_wrong_key_file_is_explained(self, session: Session) -> None:
        with pytest.raises(AdsAgentError, match="Desktop app"):
            session.save_key('{"web": {"client_id": "1"}}')
        assert session.state()["google"]["key"] is False

    def test_a_sign_in_that_ends_after_a_week_is_marked(self, app: AppContext) -> None:
        def for_a_week(*args: Any, **options: Any) -> GoogleToken:
            token = signs_in(*args, **options)
            return token.model_copy(update={"ends_at": FAR})

        session = Session(app, for_a_week)
        connect(session)
        google = session.state()["google"]
        assert google["ends"] and google["publish_page"].endswith("/auth/audience?project=my-shop")

    def test_picking_another_account(self, session: Session, world: FakeWorld) -> None:
        def two(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("listAccessibleCustomers"):
                names = ["customers/1234567890", "customers/2222222222"]
                return httpx.Response(200, json={"resourceNames": names})
            if "2222222222" in request.url.path:
                card = {"id": "2222222222", "descriptiveName": "Second Shop", "currencyCode": "USD"}
                spend = "LAST_30_DAYS" in request.content.decode()
                return httpx.Response(200, json={"results": [] if spend else [{"customer": card}]})
            return world.handle(request)

        session.app.http = http_client(two)
        with pytest.raises(AdsAgentError, match="Check the connection again"):
            session.choose("ads", "2222222222")
        connect(session)
        assert session.state()["google"]["services"][0]["chosen"] == "1234567890"  # the busy one
        session.choose("ads", "2222222222")
        assert session.state()["google"]["services"][0]["chosen"] == "2222222222"
        settings = session.app.settings.google_ads
        assert settings and settings.customer_id == "2222222222"
        with pytest.raises(AdsAgentError, match="isn't on the list"):
            session.choose("ads", "999")

    def test_a_profile_from_the_terminal_setup_is_shown_too(
        self, connected_app: AppContext
    ) -> None:
        session = Session(connected_app, signs_in)
        session.check()
        session.wait()
        services = session.state()["google"]["services"]
        assert [s["service"] for s in services] == ["ads", "search_console", "business_profile"]
        assert services[2]["state"] == "ready"


class TestJobs:
    def test_a_new_sign_in_replaces_a_waiting_one(self, app: AppContext) -> None:
        session = Session(app, waits)
        session.save_key(KEY_FILE)
        session.sign_in()
        assert session.state()["busy"] == {"job": "sign_in", "text": "Waiting for Google"}
        session.google._sign_in = signs_in  # this time the owner finishes
        session.sign_in()
        session.wait()
        state = session.state()
        assert state["google"]["connected"]
        assert state["error"] is None  # the first one's "no answer" is old news

    def test_a_new_key_ends_a_waiting_sign_in(self, app: AppContext) -> None:
        session = Session(app, waits)
        session.save_key(KEY_FILE)
        session.sign_in()
        session.save_key(KEY_FILE)
        assert session.state()["busy"] is None

    def test_a_sign_in_that_cannot_start_says_why(self, app: AppContext) -> None:
        def fails(*args: Any, **options: Any) -> GoogleToken:
            raise AuthError("Google refused the key.")

        session = Session(app, fails)
        session.save_key(KEY_FILE)
        with pytest.raises(AdsAgentError, match="Google refused the key"):
            session.sign_in()

    def test_without_internet(self, session: Session) -> None:
        connect(session)

        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        session.app.http = http_client(offline)
        session.app.reset_google()
        session.make_report()
        session.wait()
        assert session.state()["error"] == {"job": "report", "text": NO_CONNECTION}

    def test_an_ended_sign_in_leads_to_the_connection(self, session: Session) -> None:
        connect(session)
        old = GoogleToken(refresh_token="old")
        session.app.secrets.google_tokens = {"ads": old, "data": old}
        session.app.http = http_client(
            lambda request: httpx.Response(400, json={"error": "invalid_grant"})
        )
        session.app.reset_google()
        session.make_report()
        session.wait()
        error = session.state()["error"]
        assert error["fix"] == "connect" and "Google ended this sign-in" in error["text"]

    def test_a_bug_is_not_shown_as_is(
        self, session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        connect(session)
        monkeypatch.setattr("ads_agent.pipeline.pull", lambda *a: 1 / 0)
        session.make_report()
        session.wait()
        assert session.state()["error"] == {"job": "report", "text": BROKEN}
        assert "ZeroDivisionError" in capsys.readouterr().err  # the start window has the details

    def test_a_report_needs_a_connection_first(self, session: Session) -> None:
        with pytest.raises(NotConfiguredError):
            session.make_report()

    def test_the_model_is_only_asked_after_a_click(
        self, connected_app: AppContext, fake_claude: FakeAnthropic
    ) -> None:
        fake_claude.answer = claude_answer
        session = Session(connected_app)
        session.make_report()
        session.wait()
        assert session.state()["model"] == "Claude"
        assert fake_claude.requests == [] and session.report("latest").proposals == []
        session.suggest()
        session.wait()
        assert session.state()["error"] is None and len(fake_claude.requests) == 1
        assert len(session.report("latest").proposals) == 3

    def test_it_says_what_the_ai_waits_for(self, connected_app: AppContext) -> None:
        ai = Waiting()
        connected_app.agent = lambda: ai  # type: ignore[method-assign]
        session = Session(connected_app)
        session.make_report()
        session.wait()
        session.suggest()
        assert ai.waits.wait(5)
        assert session.state()["busy"] == {"job": "suggest", "text": ai.WHY}
        ai.go_on.set()
        session.wait()
        assert session.state()["error"] == {"job": "suggest", "text": "Still nothing."}
        assert ai.asked == 2

    def test_nobody_is_asked_again_for_nothing(self, connected_app: AppContext) -> None:
        """The owner made a new report meanwhile, and every question counts."""
        ai = Waiting()
        connected_app.agent = lambda: ai  # type: ignore[method-assign]
        session = Session(connected_app)
        session.make_report()
        session.wait()
        session.suggest()
        assert ai.waits.wait(5)
        session.make_report()
        ai.go_on.set()
        session.wait()
        assert ai.stopped.wait(5) and ai.asked == 1
        assert session.state()["error"] is None


class Waiting:
    """An AI that is too busy at first. It waits until the test lets it ask again."""

    WHY = "Too many people are using Claude right now. Asking again in 30 seconds"

    def __init__(self) -> None:
        self.asked = 0
        self.waits, self.go_on, self.stopped = (threading.Event() for _ in range(3))

    def review(self, task: ReviewTask) -> ReviewOutcome:
        self.asked += 1
        task.say(self.WHY)
        self.waits.set()
        self.go_on.wait(5)
        try:
            task.say("")
        except AdsAgentError:
            self.stopped.set()
            raise
        self.asked += 1
        raise ModelUnavailableError("Still nothing.")


class TestShopAnswers:
    @pytest.mark.parametrize(
        ("text", "value"),
        [
            ("1500", 1500),
            ("$1,500", 1500),
            ("1 500.50", 1500.5),
            ("12,50", 12.5),
            ("1,234,567", 1234567),
            ("  ", None),
            ("0", None),
        ],
    )
    def test_amounts(self, text: str, value: float | None) -> None:
        assert amount(text) == value

    @pytest.mark.parametrize("text", ["about 1000", "-5", "1.500.00", "1e5", "12345678901"])
    def test_not_an_amount(self, text: str) -> None:
        with pytest.raises(ValueError, match="Please write a number"):
            amount(text)

    def test_saved_where_the_rules_look(self, session: Session) -> None:
        session.save_shop(
            ShopAnswers(
                services=["tint", "nonsense", "ppf"],
                monthly_budget=900,
                lead_limit="80",
                protected=" My Shop , tesla\n\n,",
            )
        )
        settings = session.app.settings
        assert settings.shop.services == ["ppf", "tint"] and settings.shop.monthly_budget == 900
        assert settings.rules.target_cpa == 80
        assert settings.rules.protected_keywords == ["My Shop", "tesla"]


# ------------------------------------------------------------------ server


class Browser:
    """Sends exactly the headers a test names, unlike a helpful HTTP library."""

    def __init__(self, server: PageServer) -> None:
        self.server = server

    def ask(
        self, method: str, path: str, body: bytes = b"", **headers: str
    ) -> tuple[int, dict[str, str], Any]:
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        sent = {"Host": f"127.0.0.1:{self.server.port}", "Content-Length": str(len(body))}
        for name, value in {**sent, **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
            connection.putheader(name, value)
        connection.endheaders(body)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        kind = response.headers["Content-Type"]
        found = json.loads(data) if kind.startswith("application/json") else data.decode()
        return response.status, dict(response.headers), found

    def page(self, method: str, path: str, data: Any = None) -> tuple[int, Any]:
        """Like our own page: with the key."""
        body = b"" if data is None else json.dumps(data).encode()
        status, _, answer = self.ask(method, path, body, **{KEY_HEADER: self.server.key})
        return status, answer


@pytest.fixture
def browser(session: Session) -> Iterator[Browser]:
    server = PageServer(session)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield Browser(server)
    server.shutdown()
    server.server_close()
    thread.join(5)


class TestWhoMayAsk:
    def test_only_this_computer(self, browser: Browser) -> None:
        assert browser.server.server_address[0] == "127.0.0.1"

    def test_nothing_without_the_key(self, browser: Browser) -> None:
        for headers in ({}, {KEY_HEADER: "wrong"}, {KEY_HEADER: "wröng"}):
            status, _, answer = browser.ask("GET", "/api/state", **headers)
            assert (status, list(answer)) == (403, ["error"])
        assert browser.ask("POST", "/api/quit")[0] == 403
        assert browser.page("GET", "/api/state")[0] == 200

    def test_nothing_for_another_website(self, browser: Browser) -> None:
        """A site whose name points at 127.0.0.1 has its own name in the Host header."""
        key = {KEY_HEADER: browser.server.key}
        assert browser.ask("GET", "/api/state", Host="evil.example", **key)[0] == 403
        assert browser.ask("GET", "/", Host="evil.example")[0] == 403

    def test_the_key_is_new_every_time_and_only_in_the_link(self, browser: Browser) -> None:
        other = PageServer(browser.server.session)
        other.server_close()
        assert other.key != browser.server.key
        assert browser.server.url.endswith(f"/#key={browser.server.key}")
        for path in FILES:
            assert browser.server.key not in browser.ask("GET", path)[2]

    def test_the_page_may_load_nothing_from_elsewhere(self, browser: Browser) -> None:
        for path in FILES:
            status, headers, text = browser.ask("GET", path)
            assert status == 200 and text
            assert headers["Content-Security-Policy"].startswith("default-src 'none'")
            assert headers["X-Content-Type-Options"] == "nosniff"
            assert not re.search(r"(src|href)=.?https?:|@import|url\(", text)

    def test_names_from_an_account_stay_text(self) -> None:
        script = (Path(server_mod.__file__).parent / "static" / "app.js").read_text("utf-8")
        for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            assert risky not in script


class TestAnswers:
    def test_the_whole_way_through_the_page(self, browser: Browser) -> None:
        page, session = browser.page, browser.server.session
        assert page("POST", "/api/key", {"text": KEY_FILE}) == (200, {"ok": True})
        assert page("POST", "/api/sign-in", {}) == (200, {"url": GOOGLE_PAGE})
        session.wait()
        assert page("POST", "/api/sign-in", {"service": "search_console"})[0] == 200
        session.wait()
        assert page("POST", "/api/check", {})[0] == 200
        session.wait()
        assert page("POST", "/api/choose", {"service": "ads", "id": "1234567890"})[0] == 200
        assert page("POST", "/api/shop", {"services": ["tint"], "lead_limit": ""})[0] == 200
        assert page("POST", "/api/report", {})[0] == 200
        session.wait()
        status, state = page("GET", "/api/state")
        assert status == 200
        status, report = page("GET", f"/api/report?id={state['report']}")
        assert status == 200 and report["shop"] == "Example Wraps Co"

    def test_the_made_up_shop_needs_nothing(self, browser: Browser) -> None:
        status, report = browser.page("GET", f"/api/report?id={EXAMPLE}")
        assert status == 200 and report["example"] and len(report["proposals"]) == 5

    @pytest.mark.parametrize(
        ("method", "path", "data", "status", "words"),
        [
            ("POST", "/api/key", {"text": "x" * MAX_BODY}, 400, "too big"),
            ("POST", "/api/key", {}, 400, "isn't the key file"),
            ("POST", "/api/choose", {"service": "nope"}, 400, "Unknown connection"),
            ("POST", "/api/report", {}, 400, "Google Ads"),
            ("GET", "/api/report?id=../../secrets", None, 400, ""),
            ("GET", "/api/report", None, 400, "No runs yet"),
            ("GET", "/api/nothing", None, 404, "no such page"),
            ("GET", "/../config.json", None, 404, "no such page"),
            ("POST", "/", {}, 404, "no such page"),
        ],
    )
    def test_problems_in_words(
        self, browser: Browser, method: str, path: str, data: Any, status: int, words: str
    ) -> None:
        found, answer = browser.page(method, path, data)
        assert found == status and words in answer["error"]

    def test_a_wrong_answer_names_its_field(self, browser: Browser) -> None:
        assert browser.page("POST", "/api/shop", {"monthly_budget": "a lot"}) == (
            400,
            {"error": "Please write a number, like 1500.", "field": "monthly_budget"},
        )
        status, answer = browser.page("POST", "/api/shop", {"protected": "x" * 2000})
        assert (status, answer["field"]) == (400, "protected")

    def test_unreadable_requests(self, browser: Browser) -> None:
        key = {KEY_HEADER: browser.server.key}
        assert browser.ask("POST", "/api/key", b"{no", **key)[0] == 400
        assert browser.ask("POST", "/api/key", b"[1]", **key)[0] == 400
        assert browser.ask("POST", "/api/key", Content_Length="many", **key)[0] == 400

    def test_bugs_and_no_internet(
        self,
        browser: Browser,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        def breaks(error: Exception) -> None:
            def state(self: Session) -> Any:
                raise error

            monkeypatch.setattr(Session, "state", state)

        breaks(RuntimeError("inner detail"))
        assert browser.page("GET", "/api/state") == (500, {"error": BROKEN})
        assert "inner detail" in capsys.readouterr().err
        breaks(httpx.ConnectError("down"))
        assert browser.page("GET", "/api/state") == (502, {"error": NO_CONNECTION})


class TestStart:
    def test_prints_the_link_opens_the_page_and_stops_with_quit(
        self, app: AppContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        said: list[str] = []
        opened: list[str] = []

        def press_quit(url: str) -> None:
            opened.append(url)
            address, key = url.split("/#key=")
            quitting = httpx.post(f"{address}/api/quit", headers={KEY_HEADER: key}, json={})
            assert quitting.status_code == 200

        def later(url: str) -> bool:
            threading.Timer(0.1, press_quit, [url]).start()
            return True

        monkeypatch.setattr("webbrowser.open", later)
        serve(app, port=0, open_browser=True, say=said.append)
        assert opened and opened[0] in said[0]
        assert "Keep this window open" in said[1] and said[-1].startswith("Stopped.")

    def test_ctrl_c_is_a_normal_end(self, app: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
        def interrupted(self: PageServer, poll_interval: float) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(PageServer, "serve_forever", interrupted)
        said: list[str] = []
        serve(app, port=0, open_browser=False, say=said.append)
        assert said[-1].startswith("Stopped.")

    def test_a_taken_port_is_explained(self, browser: Browser) -> None:
        with pytest.raises(AdsAgentError, match="is taken by another program"):
            PageServer(browser.server.session, browser.server.port)

    def test_the_command(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(server_mod, "serve", lambda app, **options: calls.append(options))
        result = CliRunner().invoke(cli_app, ["start", "--port", "8123", "--no-browser"])
        assert result.exit_code == 0, result.output
        assert (calls[0]["port"], calls[0]["open_browser"]) == (8123, False)
