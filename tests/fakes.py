"""Fake outside services, so every test runs offline and never touches a real account.

- ``FakeAds``: an object with the GoogleAdsClient methods, for unit tests.
- ``FakeWorld``: one ``httpx.MockTransport`` that answers like Google Ads (with state:
  a negative added by a mutate shows up in the next read), Search Console, GitHub,
  Google's token endpoint and a small website.
- ``FakeAnthropic``: stands in for ``anthropic.Anthropic`` (the tool runner), canned answers.
- ``FakeGeminiRunner``: stands in for Google ADK's ``InMemoryRunner``, canned answers.
- ``ScriptedPrompter``: an owner who answers the questions in the terminal.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx

from ads_agent.agents import ReviewOutcome, ReviewTask
from ads_agent.errors import ApiError, ModelUnavailableError
from ads_agent.memory.store import account_time
from ads_agent.snapshot.gaql import pick

Rows = list[dict[str, Any]]


def http_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    """An httpx client that answers every request with ``handler``."""
    return httpx.Client(transport=httpx.MockTransport(handler))


class FakeTokens:
    def access_token(self) -> str:
        return "test-access-token"


class FakeAds:
    """Answers reads with ``before`` until a real (non-validate) mutate, then ``after``."""

    def __init__(
        self,
        before: Rows | None = None,
        after: Rows | None = None,
        fail_on: str | None = None,
    ) -> None:
        self.before = before or []
        self.after = after if after is not None else self.before
        self.fail_on = fail_on  # "validate" or "apply"
        self.searches: list[str] = []
        self.mutations: list[tuple[list[dict[str, Any]], bool]] = []

    @property
    def applied(self) -> bool:
        return any(not validate for _, validate in self.mutations)

    def search(self, query: str) -> Rows:
        self.searches.append(query)
        return self.after if self.applied else self.before

    def mutate(self, operations: list[dict[str, Any]], *, validate_only: bool) -> dict[str, Any]:
        stage = "validate" if validate_only else "apply"
        if self.fail_on == stage:
            raise ApiError("Google Ads API", 400, "INVALID_ARGUMENT: test failure")
        self.mutations.append((operations, validate_only))
        return {} if validate_only else {"mutateOperationResponses": [{"result": "ok"}]}


class ScriptedPrompter:
    """Answers each question by the first key found in its text; records what was asked."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.asked: list[str] = []
        self.said: list[str] = []
        self.offered: dict[str, list[str]] = {}
        self.defaults: dict[str, Any] = {}

    def _answer(self, question: str) -> Any:
        self.asked.append(question)
        for key, value in self.answers.items():
            if key in question:
                return value
        raise AssertionError(f"No scripted answer for: {question}")

    def say(self, text: str) -> None:
        self.said.append(text)

    def ask(self, question: str, *, default: str | None = None, secret: bool = False) -> str:
        answer = self._answer(question)
        return str(answer.pop(0) if isinstance(answer, list) else answer)

    def confirm(self, question: str, *, default: bool = True) -> bool:
        self.defaults[question] = default
        return bool(self._answer(question))

    def choose(self, question: str, options: list[str], *, default: int = 0) -> int:
        self.offered[question] = options
        self.defaults[question] = default
        return int(self._answer(question))


# ------------------------------------------------------------------ HTTP world


def noon(days_ago: int) -> dt.datetime:
    """In the time zone of the made-up account, like Google's change history."""
    today = account_time("America/Chicago").date()
    return dt.datetime.combine(today - dt.timedelta(days=days_ago), dt.time(12))


def _micros(amount: float) -> str:
    return str(int(amount * 1_000_000))


def _metrics(impressions: int, clicks: int, cost: float, conversions: float) -> dict[str, Any]:
    return {
        "impressions": str(impressions),
        "clicks": str(clicks),
        "costMicros": _micros(cost),
        "conversions": conversions,
    }


@dataclass
class FakeWorld:
    """Every outside service in one mock transport. Inspect ``requests`` after a test."""

    customer_id: str = "1234567890"
    today: dt.date = field(default_factory=dt.date.today)
    negatives: Rows = field(
        default_factory=lambda: [
            {
                "campaign": {"id": "1"},
                "campaignCriterion": {"keyword": {"text": "free", "matchType": "EXACT"}},
            }
        ]
    )
    keyword_status: dict[str, str] = field(
        default_factory=lambda: {"101": "ENABLED", "102": "ENABLED"}
    )
    asset_urls: dict[str, list[str]] = field(
        default_factory=lambda: {
            "501": ["https://example.com/#contact"],
            "502": ["https://example.com/gallery/"],
        }
    )
    pages: dict[str, tuple[int, str]] = field(
        default_factory=lambda: {
            "https://example.com/": (200, "<html><body><h1>Home</h1></body></html>"),
            "https://example.com/gallery/": (200, "<html><body>Gallery</body></html>"),
            "https://example.com/quote/": (
                200,
                '<html><body><form id="quote"></form></body></html>',
            ),
        }
    )
    search_partners: bool = True
    budget: float = 50
    click_limit: float | None = 8
    ad_lines: dict[str, Rows] = field(
        default_factory=lambda: {
            "headlines": [
                {"text": "Car Wraps In Denver", "pinnedField": "HEADLINE_1"},
                {"text": "Color Or Clear", "assetPerformanceLabel": "PENDING"},
                {"text": "Free Quote In A Day"},
            ],
            "descriptions": [
                {"text": "3M and Avery film, fitted by our own team."},
                {"text": "Send us a photo of your car and get a price."},
            ],
        }
    )
    changes: Rows = field(default_factory=list)  # what Google's change history answers
    ads_permission_denied: bool = False
    search_console_fails: bool = False
    business_profile_fails: bool = False
    requests: list[httpx.Request] = field(default_factory=list)
    mutations: list[dict[str, Any]] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=self.transport(), follow_redirects=False)

    # ---------------------------------------------------------------- routing

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host == "googleads.googleapis.com":
            return self._google_ads(request)
        if host == "searchconsole.googleapis.com":
            return self._search_console(request)
        if host == "api.github.com":
            return self._github(request)
        if host in BUSINESS_PROFILE_HOSTS:
            return self._business_profile(request)
        if host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "refreshed-token", "expires_in": 3600})
        if host == "example.com":
            url = str(request.url)
            status, html = self.pages.get(url, (404, "<html>Not found</html>"))
            return httpx.Response(status, text=html)
        return httpx.Response(404, json={"error": {"message": f"unknown host {host}"}})

    # ------------------------------------------------------------ Google Ads

    def _google_ads(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("customers:listAccessibleCustomers"):
            return httpx.Response(200, json={"resourceNames": [f"customers/{self.customer_id}"]})
        body = json.loads(request.content)
        if self.ads_permission_denied:
            return httpx.Response(
                403,
                json={
                    "error": {
                        "status": "PERMISSION_DENIED",
                        "message": "The caller does not have permission",
                    }
                },
            )
        if path.endswith("googleAds:search"):
            return httpx.Response(200, json={"results": self.rows_for(body["query"])})
        if path.endswith("googleAds:mutate"):
            if not body["validateOnly"]:
                for operation in body["mutateOperations"]:
                    self._apply(operation)
            return httpx.Response(200, json={"mutateOperationResponses": [{}]})
        return httpx.Response(404, json={"error": {"message": "unknown path"}})

    def rows_for(self, query: str) -> Rows:
        if "FROM customer LIMIT" in query:
            return [
                {
                    "customer": {
                        "id": self.customer_id,
                        "descriptiveName": "Example Wraps Co",
                        "currencyCode": "USD",
                        "timeZone": "America/Chicago",
                    }
                }
            ]
        if "FROM customer WHERE segments.date DURING LAST_30_DAYS" in query:
            return [{"metrics": {"costMicros": _micros(1400)}}]
        if "FROM ad_group_criterion WHERE ad_group_criterion.negative = TRUE" in query:
            return [
                {
                    "campaign": {"id": "1"},
                    "adGroup": {"id": "11"},
                    "adGroupCriterion": {"keyword": {"text": "ppf", "matchType": "BROAD"}},
                }
            ]
        if "FROM keyword_view" in query:
            assert "ad_group_criterion.negative = FALSE" in query
            if self._is_this_period(query):
                ours, other = _metrics(900, 90, 260.0, 0), _metrics(1500, 150, 600.0, 8)
            else:
                ours, other = _metrics(300, 30, 80.0, 0), _metrics(1400, 140, 560.0, 7)
            return [
                self._keyword("101", "vinyl wrap", "BROAD", ours),
                self._keyword("102", "car wrap denver", "PHRASE", other),
            ]
        if "FROM search_term_view" in query:
            return [
                self._term("diy wrap kit", _metrics(200, 20, 45.0, 0)),
                self._term("car wrap denver price", _metrics(100, 10, 30.0, 2)),
            ]
        if "FROM campaign_criterion" in query:
            wanted = re.search(r"campaign\.id = (\d+)", query)
            return [
                n for n in self.negatives if not wanted or n["campaign"]["id"] == wanted.group(1)
            ]
        if "FROM campaign_asset" in query:
            return [self._sitelink("502", "Gallery", campaign_id="1")]
        if "FROM customer_asset" in query:
            return [self._sitelink("501", "Free Quote")]
        if "FROM ad_group_ad" in query:
            return [
                {
                    "campaign": {"id": "1"},
                    "adGroup": {"id": "11", "name": "Wraps", "status": "ENABLED"},
                    "adGroupAd": {
                        "ad": {
                            "id": "601",
                            "finalUrls": ["https://example.com/"],
                            "responsiveSearchAd": self.ad_lines,
                        },
                        "status": "ENABLED",
                    },
                }
            ]
        if "FROM change_event" in query:
            return self.changes
        if "campaign.base_campaign" in query:
            return [{"campaign": {"id": "1", "name": "Wraps - Search", "experimentType": "BASE"}}]
        if query.startswith("SELECT campaign.id, segments.date"):
            return [self._day(number) for number in range(1, 29)]
        if "FROM ad_group WHERE segments.date" in query:
            return [self._day(1) | {"adGroup": {"id": "11"}}]
        if "FROM ad_group_criterion" in query:
            criterion = re.search(r"criterion_id = (\d+)", query)
            status = self.keyword_status.get(criterion.group(1) if criterion else "", "ENABLED")
            return [{"adGroupCriterion": {"status": status}}]
        if "FROM asset WHERE" in query:
            asset = re.search(r"asset\.id = (\d+)", query)
            return [{"asset": {"finalUrls": self.asset_urls.get(asset.group(1) if asset else "")}}]
        if "segments.ad_network_type" in query:
            return [
                {
                    "campaign": {"id": "1"},
                    "segments": {"adNetworkType": "SEARCH"},
                    "metrics": _metrics(800, 260, 1150.0, 10),
                },
                {
                    "campaign": {"id": "1"},
                    "segments": {"adNetworkType": "SEARCH_PARTNERS"},
                    "metrics": _metrics(200, 40, 250.0, 0),
                },
            ]
        if "segments.conversion_action" in query:
            return [
                {
                    "segments": {
                        "conversionAction": f"customers/{self.customer_id}/conversionActions/71"
                    },
                    "metrics": {"allConversions": 10},
                },
            ]
        if "FROM conversion_action" in query:
            return [
                self._conversion("71", "Quote form", primary=True),
                self._conversion("72", "Calls from ads", primary=True),
            ]
        if "campaign.network_settings.target_search_network FROM campaign" in query:
            return [
                {"campaign": {"networkSettings": {"targetSearchNetwork": self.search_partners}}}
            ]
        if "FROM campaign" in query and "segments.date" in query:
            now, before = _metrics(1000, 300, 1400.0, 10), _metrics(900, 250, 1200.0, 8)
            values = now if self._is_this_period(query) else before
            return [{"campaign": {"id": "1"}, "metrics": values}]
        if "FROM campaign" in query:
            return [
                {
                    "campaign": {
                        "id": "1",
                        "name": "Wraps - Search",
                        "status": "ENABLED",
                        "advertisingChannelType": "SEARCH",
                        "biddingStrategyType": "TARGET_SPEND",
                        "targetSpend": {"cpcBidCeilingMicros": _micros(self.click_limit)}
                        if self.click_limit
                        else {},
                        "networkSettings": {
                            "targetSearchNetwork": self.search_partners,
                            "targetContentNetwork": False,
                        },
                    },
                    "campaignBudget": {"id": "91", "amountMicros": _micros(self.budget)},
                }
            ]
        raise AssertionError(f"FakeWorld has no rows for query: {query}")

    def owner_changes_the_budget(self, at: dt.datetime, old: float, new: float) -> None:
        """What Google's change history says after the owner did this in Google Ads."""
        self.changes.insert(
            0,
            {
                "changeEvent": {
                    "resourceName": f"customers/{self.customer_id}/changeEvents/{at:%d%H%M}~1~1",
                    "changeDateTime": f"{at:%Y-%m-%d %H:%M:%S}.000000",
                    "changeResourceType": "CAMPAIGN_BUDGET",
                    "changeResourceName": f"customers/{self.customer_id}/campaignBudgets/91",
                    "clientType": "GOOGLE_ADS_WEB_CLIENT",
                    "resourceChangeOperation": "UPDATE",
                    "campaign": f"customers/{self.customer_id}/campaigns/1",
                    "changedFields": "amountMicros",
                    "oldResource": {"campaignBudget": {"amountMicros": _micros(old)}},
                    "newResource": {"campaignBudget": {"amountMicros": _micros(new)}},
                }
            },
        )

    def _is_this_period(self, query: str) -> bool:
        """Of the two periods, the current one started in the last 30 days."""
        start = re.search(r"BETWEEN '(\d{4}-\d\d-\d\d)'", query)
        assert start
        return (self.today - dt.date.fromisoformat(start[1])).days <= 30

    @staticmethod
    def _day(days_ago: int) -> dict[str, Any]:
        date = dt.date.today() - dt.timedelta(days=days_ago)
        return {
            "campaign": {"id": "1"},
            "segments": {"date": date.isoformat()},
            "metrics": _metrics(40, 10, 50.0, 0),
        }

    def _apply(self, operation: dict[str, Any]) -> None:
        self.mutations.append(operation)
        (inner,) = operation.values()
        for path in filter(None, inner.get("updateMask", "").split(",")):
            assert pick(inner["update"], path) is not None, f"{path} is in the mask, but not sent"
        if "campaignCriterionOperation" in operation:
            created = operation["campaignCriterionOperation"]["create"]
            campaign_id = created["campaign"].rsplit("/", 1)[-1]
            self.negatives.append(
                {
                    "campaign": {"id": campaign_id},
                    "campaignCriterion": {"keyword": created["keyword"]},
                }
            )
        elif "adGroupCriterionOperation" in operation:
            name = operation["adGroupCriterionOperation"]["update"]["resourceName"]
            self.keyword_status[name.rsplit("~", 1)[-1]] = "PAUSED"
        elif "campaignOperation" in operation:
            update = operation["campaignOperation"]["update"]
            if "targetSpend" in update:
                self.click_limit = int(update["targetSpend"]["cpcBidCeilingMicros"]) / 1_000_000
            else:
                self.search_partners = update["networkSettings"]["targetSearchNetwork"]
        elif "campaignBudgetOperation" in operation:
            update = operation["campaignBudgetOperation"]["update"]
            self.budget = int(update["amountMicros"]) / 1_000_000
        elif "adOperation" in operation:
            self.ad_lines = operation["adOperation"]["update"]["responsiveSearchAd"]
        elif "assetOperation" in operation:
            update = operation["assetOperation"]["update"]
            self.asset_urls[update["resourceName"].rsplit("/", 1)[-1]] = update["finalUrls"]

    @staticmethod
    def _keyword(
        criterion_id: str, text: str, match: str, metrics: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "campaign": {"id": "1"},
            "adGroup": {"id": "11", "name": "Wraps"},
            "adGroupCriterion": {
                "criterionId": criterion_id,
                "keyword": {"text": text, "matchType": match},
                "status": "ENABLED",
                "qualityInfo": {"qualityScore": 3 if match == "BROAD" else 7},
            },
            "metrics": metrics,
        }

    @staticmethod
    def _conversion(action_id: str, name: str, *, primary: bool) -> dict[str, Any]:
        return {
            "conversionAction": {
                "id": action_id,
                "name": name,
                "category": "SUBMIT_LEAD_FORM",
                "type": "WEBPAGE",
                "primaryForGoal": primary,
            }
        }

    @staticmethod
    def _term(text: str, metrics: dict[str, Any]) -> dict[str, Any]:
        return {
            "searchTermView": {"searchTerm": text, "status": "NONE"},
            "campaign": {"id": "1"},
            "adGroup": {"id": "11"},
            "metrics": metrics,
        }

    def _sitelink(self, asset_id: str, text: str, campaign_id: str | None = None) -> dict[str, Any]:
        row: dict[str, Any] = {
            "asset": {
                "id": asset_id,
                "finalUrls": self.asset_urls[asset_id],
                "sitelinkAsset": {"linkText": text},
            }
        }
        if campaign_id:
            row["campaign"] = {"id": campaign_id}
        return row

    # ---------------------------------------------------- Search Console, GitHub

    def _search_console(self, request: httpx.Request) -> httpx.Response:
        if self.search_console_fails:
            return httpx.Response(503, json={"error": {"message": "backend error"}})
        if request.url.path.endswith("/sites"):
            return httpx.Response(
                200,
                json={
                    "siteEntry": [
                        {"siteUrl": "sc-domain:example.com", "permissionLevel": "siteOwner"},
                        {"siteUrl": "https://other.test/", "permissionLevel": "siteUnverifiedUser"},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "rows": [
                    {
                        "keys": ["car wrap denver"],
                        "clicks": 12,
                        "impressions": 300,
                        "position": 4.2,
                    },
                    {
                        "keys": ["ceramic coating denver"],
                        "clicks": 2,
                        "impressions": 120,
                        "position": 9.1,
                    },
                ]
            },
        )

    def _business_profile(self, request: httpx.Request) -> httpx.Response:
        if self.business_profile_fails:
            return httpx.Response(403, json={"error": {"message": "PERMISSION_DENIED"}})
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json={"accounts": [{"name": "accounts/77"}]})
        if path == "/v1/accounts/77/locations":
            return httpx.Response(200, json={"locations": [PROFILE]})
        if path == f"/v1/{LOCATION}":
            return httpx.Response(200, json=PROFILE)
        if path.endswith(":fetchMultiDailyMetricsTimeSeries"):
            return httpx.Response(200, json=_profile_series(request))
        if path.endswith("/searchkeywords/impressions/monthly"):
            return httpx.Response(
                200,
                json={
                    "searchKeywordsCounts": [
                        {"searchKeyword": "car wrap denver", "insightsValue": {"value": "120"}},
                        {
                            "searchKeyword": "paint protection film",
                            "insightsValue": {"value": "40"},
                        },
                        {"searchKeyword": "wrap shop", "insightsValue": {"threshold": "15"}},
                    ]
                },
            )
        return httpx.Response(404, json={"error": {"message": f"unknown path {path}"}})

    def _github(self, request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "index.html", "type": "blob"},
                        {"path": "quote/index.html", "type": "blob"},
                        {"path": "quote", "type": "tree"},
                    ]
                },
            )
        return httpx.Response(
            200, json={"full_name": "example/site", "private": True, "default_branch": "main"}
        )


BUSINESS_PROFILE_HOSTS = (
    "mybusinessaccountmanagement.googleapis.com",
    "mybusinessbusinessinformation.googleapis.com",
    "businessprofileperformance.googleapis.com",
)
LOCATION = "locations/555"
PROFILE = {
    "name": LOCATION,
    "title": "Example Wraps Co",
    "websiteUri": "https://example.com/quote/",
    "phoneNumbers": {"primaryPhone": "(555) 010-0000"},
}


def _profile_series(request: httpx.Request) -> dict[str, Any]:
    params = request.url.params
    start = dt.date(*(int(params[f"dailyRange.startDate.{p}"]) for p in ("year", "month", "day")))
    end = dt.date(*(int(params[f"dailyRange.endDate.{p}"]) for p in ("year", "month", "day")))
    days = [start + dt.timedelta(days=n) for n in range((end - start).days + 1)]
    per_day = {"CALL_CLICKS": 1, "WEBSITE_CLICKS": 2, "BUSINESS_IMPRESSIONS_MOBILE_MAPS": 30}
    series = [
        {
            "dailyMetric": metric,
            "timeSeries": {
                "datedValues": [
                    {"date": {"year": d.year, "month": d.month, "day": d.day}, "value": str(v)}
                    for d in days
                ]
            },
        }
        for metric, v in per_day.items()
        if metric in params.get_list("dailyMetrics")
    ]
    return {"multiDailyMetricTimeSeries": [{"dailyMetricTimeSeries": series}]}


# ------------------------------------------------------------------ Claude


class BusyAgent:
    """An AI company that is still too busy after its agent waited and asked again."""

    WHY = "Too many people are using Claude right now. Try again later."

    def __init__(self) -> None:
        self.asked = 0

    def check_access(self) -> str:
        return "Claude Test"

    def review(self, task: ReviewTask) -> ReviewOutcome:
        self.asked += 1
        task.say("Too many people are using Claude right now. Asking again in 30 seconds")
        task.say("")
        raise ModelUnavailableError(self.WHY)


class FakeAnthropic:
    """Stands in for ``anthropic.Anthropic``: records requests, returns a canned answer.

    ``tool_calls`` scripts the tools the fake model calls before it answers; they run for
    real (through the SDK's tool objects), and their results land in ``tool_results``.
    """

    def __init__(
        self,
        answer: dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        *,
        stop_reason: str = "end_turn",
        text: str | None = None,
        tool_calls: list[tuple[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.answer = answer or {"summary": "Quiet period.", "observations": [], "proposals": []}
        self.stop_reason = stop_reason
        self.text = text
        self.tool_calls = tool_calls or []
        self.tool_results: list[Any] = []
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(
            messages=SimpleNamespace(tool_runner=self._tool_runner, create=self._create)
        )
        self.models = SimpleNamespace(
            retrieve=lambda model: SimpleNamespace(id=model, display_name="Claude Test")
        )

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(kwargs)
        return next(self._run(kwargs))

    def _tool_runner(self, **kwargs: Any) -> Iterator[SimpleNamespace]:
        self.requests.append(kwargs)
        return self._run(kwargs)

    def _run(self, kwargs: dict[str, Any]) -> Iterator[SimpleNamespace]:
        if self.tool_calls:
            tools = {tool.name: tool for tool in kwargs["tools"]}
            blocks = [SimpleNamespace(type="tool_use", name=n, input=i) for n, i in self.tool_calls]
            yield self._message(kwargs, blocks, "tool_use")
            self.tool_results = [tools[n].call(i) for n, i in self.tool_calls]
        if self.text is not None:
            text = self.text
        else:
            answer = self.answer(kwargs) if callable(self.answer) else self.answer
            text = json.dumps(answer)
        blocks = [
            SimpleNamespace(type="thinking", thinking="..."),
            SimpleNamespace(type="text", text=text),
        ]
        yield self._message(kwargs, blocks, self.stop_reason)

    @staticmethod
    def _message(kwargs: dict[str, Any], content: list[Any], stop: str) -> SimpleNamespace:
        return SimpleNamespace(
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=300),
            stop_reason=stop,
            content=content,
            _request_id="req_test",
        )


# ------------------------------------------------------------------ Gemini


class FakeGeminiRunner:
    """Stands in for ADK's ``InMemoryRunner``. It gets the real ``LlmAgent`` our code built,
    calls that agent's tools as scripted, then answers with JSON."""

    def __init__(
        self,
        agent: Any,
        answer: dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]],
        *,
        tool_calls: list[tuple[str, dict[str, Any]]] | None = None,
        finish_reason: str = "STOP",
        text: str | None = None,
    ) -> None:
        self.agent = agent
        self.answer = answer
        self.tool_calls = tool_calls or []
        self.finish_reason = finish_reason
        self.text = text
        self.tool_results: list[Any] = []
        self.runs: list[dict[str, Any]] = []
        self.closed = False
        self.session_service = SimpleNamespace(create_session=self._create_session)

    async def _create_session(self, **kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(id="session-1", **kwargs)

    async def run_async(self, **kwargs: Any) -> AsyncIterator[SimpleNamespace]:
        self.runs.append(kwargs)
        tools = {fn.__name__: fn for fn in self.agent.tools}
        for name, args in self.tool_calls:
            yield gemini_event(calls=[name])
            self.tool_results.append(tools[name](**args))
        if self.text is not None:
            text = self.text
        else:
            request = {"messages": [{"content": kwargs["new_message"].parts[0].text}]}
            answer = self.answer(request) if callable(self.answer) else self.answer
            text = json.dumps(answer)
        yield gemini_event(text=text, final=True, finish_reason=self.finish_reason)

    async def close(self) -> None:
        self.closed = True


def gemini_event(
    *,
    calls: list[str] | None = None,
    text: str | None = None,
    final: bool = False,
    finish_reason: str | None = None,
    error_code: str | None = None,
) -> SimpleNamespace:
    content = SimpleNamespace(parts=[SimpleNamespace(text=text)]) if text is not None else None
    return SimpleNamespace(
        get_function_calls=lambda: [SimpleNamespace(name=n) for n in calls or []],
        usage_metadata=SimpleNamespace(
            prompt_token_count=900, candidates_token_count=200, thoughts_token_count=50
        ),
        finish_reason=SimpleNamespace(name=finish_reason) if finish_reason else None,
        error_code=error_code,
        error_message=None,
        is_final_response=lambda: final,
        content=content,
    )


QUOTE = "https://example.com/quote/"


def claude_answer(request: dict[str, Any]) -> dict[str, Any]:
    """Answer like the model would (Claude or Gemini), using the finding ids in the facts."""
    facts = json.loads(request["messages"][0]["content"].split("\n", 1)[1])
    ids = {f["check"]: f["id"] for f in facts["findings"]}
    empty = dict.fromkeys(
        (
            "campaign_id",
            "ad_group_id",
            "criterion_id",
            "asset_id",
            "keyword_text",
            "match_type",
            "url",
        )
    )
    return {
        "summary": "Spend held steady; one DIY search wasted money.",
        "observations": ["The Free Quote sitelink points at a missing section."],
        "proposals": [
            {
                **empty,
                "action": "add_negative_keyword",
                "finding_id": ids["search_terms"],
                "reason": "DIY buyers don't hire installers",
                "campaign_id": "1",
                "keyword_text": "diy",
                "match_type": "PHRASE",
            },
            {
                **empty,
                "action": "pause_keyword",
                "finding_id": ids["keywords"],
                "reason": "120 clicks, no lead",
                "ad_group_id": "11",
                "criterion_id": "101",
            },
            {
                **empty,
                "action": "update_sitelink_url",
                "finding_id": ids["final_urls"],
                "reason": "the quote page works",
                "asset_id": "501",
                "url": QUOTE,
            },
        ],
    }
