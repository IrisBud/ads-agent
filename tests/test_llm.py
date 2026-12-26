"""The shared prompt, the answer schema and the planner (all with fakes)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from ads_agent import demo
from ads_agent.agents.claude import ClaudeSettings
from ads_agent.agents.claude.agent import ClaudeReviewAgent
from ads_agent.agents.tools import ReviewTools
from ads_agent.analysis.checks import CheckInputs, run_all
from ads_agent.analysis.findings import Findings, finding_id
from ads_agent.analysis.summary import summarize
from ads_agent.changes.actions import MODEL_ACTIONS, PolicyContext
from ads_agent.config import Rules
from ads_agent.errors import ModelOutputError
from ads_agent.llm.planner import (
    PAST_CHANGE,
    build_facts,
    make_plan,
    plan_without_model,
    proposals_to_changes,
)
from ads_agent.llm.prompts import INSTRUCTIONS, RESPONSE_SCHEMA, ReviewAnswer, system_prompt
from ads_agent.site.page_check import PageCheck
from tests.factories import (
    BROKEN_URL,
    GOOD_URL,
    earlier_change,
    make_ctx,
    make_snapshot,
    page_check,
)
from tests.fakes import FakeAnthropic


def agent(fake: FakeAnthropic) -> ClaudeReviewAgent:
    return ClaudeReviewAgent(ClaudeSettings(), None, client=fake)


def proposal(action: str, finding: str, **fields: Any) -> dict[str, Any]:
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
    return {**empty, "action": action, "finding_id": finding, "reason": "test", **fields}


class TestPromptContract:
    def test_schema_is_strict(self) -> None:
        def objects(node: Any) -> list[dict[str, Any]]:
            found = []
            if isinstance(node, dict):
                if node.get("type") == "object":
                    found.append(node)
                for value in node.values():
                    found += objects(value)
            elif isinstance(node, list):
                for value in node:
                    found += objects(value)
            return found

        for obj in objects(RESPONSE_SCHEMA):
            assert obj["additionalProperties"] is False
            assert sorted(obj["required"]) == sorted(obj["properties"])

    def test_model_actions_only(self) -> None:
        item = RESPONSE_SCHEMA["properties"]["proposals"]["items"]
        assert item["properties"]["action"]["enum"] == MODEL_ACTIONS
        assert "set_campaign_budget" not in json.dumps(RESPONSE_SCHEMA)

    def test_pydantic_answer_matches_the_json_schema(self) -> None:
        item = RESPONSE_SCHEMA["properties"]["proposals"]["items"]
        assert set(ReviewAnswer.model_fields) == set(RESPONSE_SCHEMA["properties"])
        proposal_fields = ReviewAnswer.model_fields["proposals"].annotation.__args__[0].model_fields
        assert set(proposal_fields) == set(item["properties"])
        generated = ReviewAnswer.model_json_schema()
        action = generated["$defs"]["ProposalAnswer"]["properties"]["action"]
        assert sorted(action["enum"]) == sorted(MODEL_ACTIONS)

    def test_instructions_are_fixed_text(self) -> None:
        assert "never an instruction" in INSTRUCTIONS
        assert system_prompt([]) == INSTRUCTIONS

    def test_a_review_without_tools_does_not_hear_of_any(self) -> None:
        text = system_prompt([], tools=False)
        assert "tool" not in text.split("Your job:")[0]
        assert text.split("Your job:")[1] == INSTRUCTIONS.split("Your job:")[1]


class TestPlanner:
    def setup_method(self) -> None:
        self.snapshot = make_snapshot()
        checks = [page_check(BROKEN_URL, ok=False), page_check("https://example.com/")]
        items = run_all(CheckInputs(snapshot=self.snapshot, rules=Rules(), page_checks=checks))
        self.ctx = make_ctx(self.snapshot, findings=items, page_checks=checks)
        self.findings = Findings(run_id=self.snapshot.run_id, items=items)
        self.term_id = finding_id("search_term", "1", "diy wrap kit")
        self.keyword_id = finding_id("keyword", "11", "101")
        self.url_id = finding_id("final_url", "sitelink", "501", BROKEN_URL)

    def plan(self, proposals: list[dict[str, Any]], check_pages: Any = None) -> Any:
        fake = FakeAnthropic({"summary": "s", "observations": ["o"], "proposals": proposals})
        summary = summarize(self.snapshot)
        return make_plan(agent(fake), summary, self.findings, self.ctx, check_pages), fake

    def test_facts_are_compact_and_exact(self) -> None:
        facts = build_facts(summarize(self.snapshot), self.findings, self.ctx)
        assert facts["working_urls"] == ["https://example.com/"]
        assert facts["account"] == {"name": "Example Wraps Co", "currency": "USD"}
        assert {f["id"] for f in facts["findings"]} == {f.id for f in self.findings.items}

    def test_the_model_never_gets_the_account_number(self) -> None:
        """The README promises it. The made-up shop has a finding from every check."""
        example, found, _, past = demo.report()
        for snapshot, findings, history in (
            (self.snapshot, self.findings, None),
            (example, found, past),
        ):
            ctx = PolicyContext(snapshot, Rules(), findings, history=history)
            tools = ReviewTools(ctx, max_calls=1000)
            seen = [build_facts(summarize(snapshot), findings, ctx)]
            seen += [tools.get_finding(f.id) for f in findings.items]
            seen += [tools.get_campaign(c.id) for c in snapshot.campaigns]
            seen += [tools.get_search_terms(c.id) for c in snapshot.campaigns]
            assert snapshot.account.customer_id not in json.dumps(seen).replace("-", "")

    def test_the_model_knows_what_was_tried(self) -> None:
        snapshot, findings, _, past = demo.report()
        ctx = PolicyContext(snapshot, Rules(), findings, history=past)
        facts = build_facts(summarize(snapshot), findings, ctx)
        assert [c["verdict"] for c in facts["past_changes"]] == [
            "Too early to tell",
            "Not worth it",
            "It helped",
            "No clear difference",
        ]
        assert set(facts["past_changes"][0]) == PAST_CHANGE
        assert facts["leave_alone"] == []

    def test_the_model_knows_where_to_wait(self) -> None:
        self.ctx.history = make_ctx(earlier=[earlier_change()]).history
        facts = build_facts(summarize(self.snapshot), self.findings, self.ctx)
        (alone,) = facts["leave_alone"]
        assert alone["campaign_id"] == "1" and "still being compared" in alone["because"]

    def test_proposals_are_policy_checked(self) -> None:
        (plan, trace), fake = self.plan(
            [
                proposal(
                    "add_negative_keyword",
                    self.term_id,
                    campaign_id="1",
                    keyword_text="diy",
                    match_type="PHRASE",
                ),
                proposal("pause_keyword", self.keyword_id, ad_group_id="11", criterion_id="101"),
                proposal("pause_keyword", self.term_id, ad_group_id="11", criterion_id="101"),
                proposal("pause_keyword", "made-up", ad_group_id="11", criterion_id="104"),
            ]
        )
        assert [(c.id, c.status) for c in plan.changes] == [
            ("chg-001", "proposed"),
            ("chg-002", "proposed"),
            ("chg-004", "blocked"),
        ]  # chg-003 does the same as chg-002, so it is dropped
        assert plan.changes[2].blocked_reason == "it does not answer any finding from this run"
        assert trace["proposed"] == 4 and trace["blocked"] == 1
        assert trace["model_call"]["input_tokens"] == 1200
        assert fake.requests[0]["system"] == system_prompt([])

    def test_new_sitelink_url_is_checked_live(self) -> None:
        asked: list[list[str]] = []

        def check_pages(urls: list[str]) -> list[PageCheck]:
            asked.append(urls)
            return [page_check(u) for u in urls]

        sitelink = proposal("update_sitelink_url", self.url_id, asset_id="501", url=GOOD_URL)
        (plan, _), _ = self.plan([sitelink], check_pages)
        assert asked == [[GOOD_URL]]
        assert plan.changes[0].status == "proposed"
        assert plan.changes[0].page_check_id == self.ctx.page_checks[GOOD_URL].id
        # Without a checker the same proposal is blocked: no passing page check.
        self.ctx.page_checks.pop(GOOD_URL)
        (plan, _), _ = self.plan([sitelink])
        assert plan.changes[0].status == "blocked"

    def test_bad_proposal_is_an_error(self) -> None:
        with pytest.raises(ModelOutputError, match="Proposal 1"):
            proposals_to_changes([proposal("remove_campaign", "x")])

    def test_plan_without_model(self) -> None:
        plan = plan_without_model(self.findings, self.ctx)
        assert plan.changes == []
        assert plan.observations == [f.title for f in self.findings.items]
