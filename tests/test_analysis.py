from __future__ import annotations

import datetime as dt
from typing import ClassVar

import httpx

from ads_agent.analysis.checks import CHECKS, CheckInputs, run_all
from ads_agent.analysis.checks.repo_pages import page_key, path_key
from ads_agent.analysis.findings import Findings, finding_id
from ads_agent.analysis.summary import compare, pct_change, summarize
from ads_agent.config import Rules
from ads_agent.report.markdown import render
from ads_agent.site.page_check import check_url, check_urls
from tests.factories import BROKEN_URL, NOW, change, m, make_plan, make_snapshot, page_check
from tests.fakes import http_client


def inputs(rules: Rules | None = None, **snapshot_overrides: object) -> CheckInputs:
    return CheckInputs(
        snapshot=make_snapshot(**snapshot_overrides),
        rules=rules or Rules(),
        page_checks=[page_check(BROKEN_URL, ok=False, problems=["no element with id '#contact'"])],
    )


def titles(check: str, given: CheckInputs | None = None) -> list[str]:
    return [f.title for f in CHECKS[check](given or inputs())]


class TestChecks:
    def test_search_terms(self) -> None:
        found = CHECKS["search_terms"](inputs())
        # Costly and unconverted only; not below the cost floor, converting, or excluded.
        assert [f.facts["search_term"] for f in found] == ["diy wrap kit", "wrap jobs near me"]
        assert found[0].allowed_actions == ["add_negative_keyword"]
        assert found[0].id == finding_id("search_term", "1", "diy wrap kit")

    def test_search_terms_respects_protected_words(self) -> None:
        rules = Rules(protected_keywords=["diy"])
        found = CHECKS["search_terms"](inputs(rules))
        assert [f.facts["search_term"] for f in found] == ["wrap jobs near me"]

    def test_keywords(self) -> None:
        found = CHECKS["keywords"](inputs())
        names = [f.facts["keyword"] for f in found]
        assert names == [
            "vinyl wrap",
            "cybertruck wrap",
            "wrap shop",
        ]  # not new, converting, paused
        assert [f.allowed_actions for f in found] == [["pause_keyword"], [], []]
        assert [f.severity for f in found] == ["warning", "info", "info"]  # see test_evidence.py

    def test_keywords_target_cpa_unlocks_spend_rule(self) -> None:
        found = CHECKS["keywords"](inputs(Rules(target_cpa=36, protected_keywords=["cyber"])))
        allowed = {f.facts["keyword"]: f.allowed_actions for f in found}
        assert allowed["new keyword"] == ["pause_keyword"]  # 110 spent is more than 3 x 36
        assert "cybertruck wrap" not in allowed

    def test_final_urls(self) -> None:
        found = CHECKS["final_urls"](inputs())
        assert len(found) == 1
        assert found[0].severity == "critical"
        assert found[0].facts["asset_id"] == "501"
        assert found[0].allowed_actions == ["update_sitelink_url"]

    def test_budgets(self) -> None:
        assert titles("budgets") == ["'PPF' used 100% of its budget and is converting"]

    def test_account_changes_only_counts_automation(self) -> None:
        found = CHECKS["account_changes"](inputs())
        assert found[0].facts["by_source"] == {"GOOGLE_ADS_RECOMMENDATIONS": 1}

    def test_search_console_gaps(self) -> None:
        found = CHECKS["search_console"](inputs())
        queries = [q["query"] for q in found[0].facts["queries"]]
        assert queries == ["ceramic coating denver", "paint protection film"]
        assert CHECKS["search_console"](inputs(search_queries=None)) == []

    def test_repo_pages(self) -> None:
        found = CHECKS["repo_pages"](inputs())
        assert found[0].facts["urls"] == ["https://example.com/gallery/"]
        assert CHECKS["repo_pages"](inputs(repo_files=None)) == []

    def test_page_and_path_keys(self) -> None:
        assert page_key("site/quote/index.html") == "site/quote"
        assert page_key("src/pages/about.astro") == "src/pages/about"
        assert page_key("index.html") == ""
        assert path_key("https://example.com/quote/?x=1#top") == "quote"

    def test_run_all_sorts_by_severity(self) -> None:
        found = run_all(inputs())
        order = {"critical": 0, "warning": 1, "info": 2}
        assert [order[f.severity] for f in found] == sorted(order[f.severity] for f in found)
        assert len({f.id for f in found}) == len(found)


class TestSummary:
    def test_pct_change(self) -> None:
        assert pct_change(110, 100) == 10.0
        assert pct_change(5, 0) is None

    def test_thin_data_is_flagged(self) -> None:
        comparison = compare(m(clicks=10, conversions=1), m(clicks=8))
        assert len(comparison.notes) == 2
        assert compare(m(clicks=300, conversions=10), m(clicks=250, conversions=8)).notes == []

    def test_summarize(self) -> None:
        summary = summarize(make_snapshot())
        assert summary.current_label == "Nov 04–Dec 01"
        assert summary.account.current.clicks == 340
        assert [c.name for c in summary.campaigns] == ["Wraps - Search", "PPF"]


class TestPageCheck:
    PAGES: ClassVar[dict[str, tuple[int, str]]] = {
        "/ok": (200, '<html><div id="contact"></div></html>'),
        "/noindex": (200, '<meta name="robots" content="noindex">'),
        "/gone": (404, "nope"),
    }

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/down":
            raise httpx.ConnectError("refused")
        status, html = self.PAGES[request.url.path]
        return httpx.Response(status, text=html)

    def test_cases(self) -> None:
        client = http_client(self.handler)
        assert check_url("https://example.com/ok#contact", client).ok
        assert check_url("https://example.com/ok#missing", client).problems == [
            "no element with id '#missing' on the page"
        ]
        assert check_url("https://example.com/gone", client).problems == ["returned 404"]
        assert check_url("https://example.com/noindex", client).problems == [
            "page is marked noindex"
        ]
        assert "not https" in check_url("http://example.com/ok", client).problems
        down = check_url("https://example.com/down", client)
        assert not down.ok and down.problems[0].startswith("could not load")

    def test_check_urls_dedupes(self) -> None:
        client = http_client(self.handler)
        checks = check_urls(["https://example.com/ok", "https://example.com/ok"], client)
        assert len(checks) == 1

    def test_freshness(self) -> None:
        url = "https://example.com/quote/"
        assert page_check(url).is_fresh_pass_for(url, NOW)
        assert not page_check(url).is_fresh_pass_for("https://example.com/other/", NOW)
        assert not page_check(url, age=dt.timedelta(hours=2)).is_fresh_pass_for(url, NOW)
        assert not page_check(url, ok=False).is_fresh_pass_for(url, NOW)


class TestReport:
    def test_render(self) -> None:
        snap = make_snapshot()
        findings = Findings(run_id=snap.run_id, items=run_all(inputs()))
        blocked = change("pause_keyword", ad_group_id="11", criterion_id="102", reason="no leads")
        blocked.status, blocked.blocked_reason = "blocked", "keyword has conversions"
        plan = make_plan([blocked])
        plan.summary = "Spend rose."
        text = render(snap, summarize(snap), findings, plan)
        assert text.startswith("# Example Wraps Co: Nov 04–Dec 01 vs Oct 07–Nov 03")
        assert "Spend rose." in text
        assert "**BLOCKED** · Pause keyword 'car wrap denver' [PHRASE] in 'Wraps'" in text
        assert "blocked: keyword has conversions" in text
        assert f"ads-agent apply --run {snap.run_id}" in text
