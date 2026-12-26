"""New ads, ad groups, keywords, promotions and callouts, and pausing an ad."""

from __future__ import annotations

from typing import Any

import pytest

from ads_agent.changes.actions import ACTIONS, page_urls
from ads_agent.changes.executor import Executor
from ads_agent.changes.models import Change, KeywordSpec
from ads_agent.changes.policy import review
from ads_agent.snapshot.models import AdUrl
from tests.factories import CUSTOMER_ID, change, finding, make_ctx, make_plan, make_snapshot
from tests.factories import page_check as fresh_check
from tests.fakes import FakeAds

PAGE = "https://example.com/services/tesla/"
HEADLINES = ["Tesla Wraps in Denver", "Tesla PPF Installers", "Free Quote Today"]
DESCRIPTIONS = [
    "Wraps and paint protection film for every Tesla.",
    "In-house install at our Denver shop. Call or book online.",
]


def why(item: Change, *, checked: bool = True, **ctx: Any) -> str | None:
    checks = [fresh_check(PAGE)] if checked else []
    return review(item, make_ctx(page_checks=checks, **ctx), CUSTOMER_ID)


def ad_change(action: str = "create_responsive_search_ad", **fields: Any) -> Change:
    fields.setdefault("url", PAGE)
    fields.setdefault("headlines", HEADLINES)
    fields.setdefault("descriptions", DESCRIPTIONS)
    if action == "create_responsive_search_ad":
        fields.setdefault("ad_group_id", "11")
    return change(action, **fields)


def group_change(**fields: Any) -> Change:
    fields.setdefault("campaign_id", "1")
    fields.setdefault("name", "Tesla")
    fields.setdefault(
        "keywords",
        [
            KeywordSpec(text="tesla wrap", match_type="PHRASE"),
            KeywordSpec(text="tesla ppf", match_type="EXACT"),
        ],
    )
    return ad_change("create_ad_group", **fields)


# ------------------------------------------------------------------ registry


def test_new_types_are_owner_only_except_add_keyword() -> None:
    for name in (
        "add_callout",
        "add_promotion",
        "create_ad_group",
        "create_responsive_search_ad",
        "pause_ad",
    ):
        assert not ACTIONS[name].model_may_propose
        item = change(name, source="model", finding_id="f-1")
        reason = review(item, make_ctx(findings=[finding("f-1", [name])]), CUSTOMER_ID)
        assert reason is not None
    assert ACTIONS["add_keyword"].model_may_propose


def test_new_pages_get_a_live_check() -> None:
    assert page_urls([ad_change(), group_change(), change("add_callout", url=PAGE)]) == {PAGE}


# ------------------------------------------------------------- responsive ad


class TestResponsiveSearchAd:
    def test_allowed_with_a_checked_page(self) -> None:
        assert why(ad_change()) is None
        assert "not checked" in (why(ad_change(), checked=False) or "")

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({"headlines": HEADLINES[:2]}, "3-15 headlines"),
            ({"descriptions": DESCRIPTIONS[:1]}, "2-4 descriptions"),
            ({"headlines": [*HEADLINES[:2], "x" * 31]}, "31 characters, 1 too many for a headline"),
            ({"descriptions": [DESCRIPTIONS[0], "y" * 95]}, "5 too many for a description"),
            ({"headlines": [*HEADLINES[:2], " "]}, "can't be empty"),
            ({"headlines": [*HEADLINES[:2], "Free Quote!!"]}, "the same sign twice in a row"),
            ({"descriptions": [DESCRIPTIONS[0], "Call (555) 010-0000 now."]}, "a phone number"),
            ({"headlines": [*HEADLINES[:2], HEADLINES[0].upper()]}, "same"),
            ({"path1": "tesla wraps"}, "display path"),
            ({"path2": "ppf"}, "path2 needs path1"),
            ({"ad_group_id": "99"}, "not in the snapshot"),
            ({"url": "http://example.com/"}, "https://"),
        ],
    )
    def test_blocked(self, fields: dict[str, Any], expected: str) -> None:
        assert expected in (why(ad_change(**fields)) or "")

    def test_operation_and_read_back(self) -> None:
        action = ACTIONS["create_responsive_search_ad"]
        item = ad_change(path1="tesla", path2="ppf")
        op = action.operation(item, CUSTOMER_ID)["adGroupAdOperation"]["create"]
        assert op["adGroup"] == f"customers/{CUSTOMER_ID}/adGroups/11"
        assert op["ad"]["finalUrls"] == [PAGE]
        assert op["ad"]["responsiveSearchAd"]["path2"] == "ppf"
        assert [h["text"] for h in op["ad"]["responsiveSearchAd"]["headlines"]] == HEADLINES
        live = {
            "finalUrls": [PAGE],
            "responsiveSearchAd": {"headlines": [{"text": h} for h in reversed(HEADLINES)]},
        }
        assert action.is_done(item, FakeAds([{"adGroupAd": {"ad": live}}]))  # type: ignore[arg-type]
        assert not action.is_done(item, FakeAds([]))  # type: ignore[arg-type]
        assert "3 headlines" in action.describe(item, make_snapshot())


# ------------------------------------------------------------------ ad group


class TestCreateAdGroup:
    def test_allowed(self) -> None:
        assert why(group_change()) is None

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({"campaign_id": "9"}, "campaign is not in the snapshot"),
            ({"name": "wraps"}, "already has an ad group called"),
            ({"keywords": []}, "1-20 keywords"),
            ({"keywords": [KeywordSpec(text="tesla wrap", match_type="BROAD")]}, "never BROAD"),
            (
                {"keywords": [KeywordSpec(text="tesla", match_type="EXACT")] * 2},
                "listed twice",
            ),
            ({"keywords": [KeywordSpec(text='tesla "wrap"', match_type="EXACT")]}, "characters"),
        ],
    )
    def test_blocked(self, fields: dict[str, Any], expected: str) -> None:
        assert expected in (why(group_change(**fields)) or "")

    def test_a_negative_blocks_its_keyword(self) -> None:
        # the campaign has the negative "free" [EXACT]: only "free" itself is blocked
        assert why(group_change(keywords=[KeywordSpec(text="free", match_type="EXACT")])) == (
            "negative 'free' [EXACT] blocks 'free'"
        )

    def test_not_a_search_campaign(self) -> None:
        snap = make_snapshot()
        snap.campaigns[0].channel = "PERFORMANCE_MAX"
        assert "Search campaigns" in (why(group_change(), snapshot=snap) or "")

    def test_one_atomic_mutate_with_a_temporary_id(self) -> None:
        ops = ACTIONS["create_ad_group"].operations(group_change(), CUSTOMER_ID)
        temp = f"customers/{CUSTOMER_ID}/adGroups/-1"
        assert ops[0]["adGroupOperation"]["create"]["resourceName"] == temp
        assert (
            ops[0]["adGroupOperation"]["create"]["campaign"]
            == f"customers/{CUSTOMER_ID}/campaigns/1"
        )
        assert "cpcBidMicros" not in ops[0]["adGroupOperation"]["create"]
        keywords = [o["adGroupCriterionOperation"]["create"] for o in ops[1:3]]
        assert [(k["adGroup"], k["keyword"]["text"]) for k in keywords] == [
            (temp, "tesla wrap"),
            (temp, "tesla ppf"),
        ]
        assert ops[3]["adGroupAdOperation"]["create"]["adGroup"] == temp
        assert ACTIONS["create_ad_group"].operation(group_change(), CUSTOMER_ID) == ops[0]

    def test_read_back_by_name(self) -> None:
        action = ACTIONS["create_ad_group"]
        assert action.is_done(group_change(), FakeAds([{"adGroup": {"name": "TESLA"}}]))  # type: ignore[arg-type]
        assert not action.is_done(group_change(), FakeAds([{"adGroup": {"name": "Wraps"}}]))  # type: ignore[arg-type]
        assert "'tesla ppf' [EXACT]" in action.describe(group_change(), make_snapshot())


# ------------------------------------------------------------------- keyword


class TestAddKeyword:
    def item(self, **fields: Any) -> Change:
        fields.setdefault("ad_group_id", "11")
        fields.setdefault("keyword_text", "paint protection film denver")
        fields.setdefault("match_type", "PHRASE")
        return change("add_keyword", **fields)

    def test_allowed(self) -> None:
        assert why(self.item(), checked=False) is None
        assert why(self.item(url=PAGE)) is None
        assert "not checked" in (why(self.item(url=PAGE), checked=False) or "")

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({"match_type": "BROAD"}, "never BROAD"),
            ({"keyword_text": "car wrap denver"}, "already has this keyword"),
            ({"keyword_text": "free"}, "would block it"),
            ({"ad_group_id": "99"}, "not in the snapshot"),
            ({"keyword_text": " ".join(["word"] * 11)}, "too long"),
        ],
    )
    def test_blocked(self, fields: dict[str, Any], expected: str) -> None:
        assert expected in (why(self.item(**fields), checked=False) or "")

    def test_the_model_may_add_one_for_a_search_console_finding(self) -> None:
        item = self.item(source="model", finding_id="f-1")
        ctx = make_ctx(findings=[finding("f-1", ["add_keyword"])])
        assert review(item, ctx, CUSTOMER_ID) is None

    def test_operation_and_read_back(self) -> None:
        action = ACTIONS["add_keyword"]
        op = action.operation(self.item(keyword_text="PPF Denver", url=PAGE), CUSTOMER_ID)
        assert op == {
            "adGroupCriterionOperation": {
                "create": {
                    "adGroup": f"customers/{CUSTOMER_ID}/adGroups/11",
                    "status": "ENABLED",
                    "keyword": {"text": "ppf denver", "matchType": "PHRASE"},
                    "finalUrls": [PAGE],
                }
            }
        }
        row = {
            "adGroupCriterion": {
                "keyword": {"text": "Paint protection film denver", "matchType": "PHRASE"}
            }
        }
        assert action.is_done(self.item(), FakeAds([row]))  # type: ignore[arg-type]
        assert not action.is_done(self.item(match_type="EXACT"), FakeAds([row]))  # type: ignore[arg-type]
        assert "to 'Wraps'" in action.describe(self.item(), make_snapshot())


# ------------------------------------------------------------------- pause ad


class TestPauseAd:
    def item(self, ad_id: str = "601") -> Change:
        return change("pause_ad", ad_group_id="11", ad_id=ad_id)

    def test_snapshot_rules(self) -> None:
        assert why(self.item(), checked=False) is None
        assert "not in the snapshot" in (why(self.item("999"), checked=False) or "")
        paused = make_snapshot(
            ad_urls=[AdUrl(ad_id="601", ad_group_id="11", final_urls=[], status="PAUSED")]
        )
        assert "already PAUSED" in (why(self.item(), checked=False, snapshot=paused) or "")

    def test_never_the_last_enabled_ad(self) -> None:
        action = ACTIONS["pause_ad"]
        alone = FakeAds([{"adGroupAd": {"ad": {"id": "601"}}}])
        assert "last enabled ad" in (action.live_check(self.item(), alone) or "")  # type: ignore[arg-type]
        new = {"adGroupAd": {"ad": {"id": "602"}, "policySummary": {"approvalStatus": "UNKNOWN"}}}
        pending = FakeAds([{"adGroupAd": {"ad": {"id": "601"}}}, new])
        assert "approved yet" in (action.live_check(self.item(), pending) or "")  # type: ignore[arg-type]
        new["adGroupAd"]["policySummary"]["approvalStatus"] = "APPROVED"
        two = FakeAds([{"adGroupAd": {"ad": {"id": "601"}}}, new])
        assert action.live_check(self.item(), two) is None  # type: ignore[arg-type]

    def test_executor_blocks_it_live(self, tmp_path: Any) -> None:
        from ads_agent.storage.audit import AuditLog

        ads = FakeAds([{"adGroupAd": {"ad": {"id": "601"}, "status": "ENABLED"}}])
        item = self.item()
        executor = Executor(ads, AuditLog(tmp_path / "audit.jsonl"), fresh_check)  # type: ignore[arg-type]
        [outcome] = executor.run(
            make_plan([item]), make_ctx(), [item], dry_run=True, confirm=lambda *_: True
        )
        assert outcome.status == "blocked" and "last enabled ad" in outcome.message
        assert ads.mutations == []

    def test_operation_and_read_back(self) -> None:
        action = ACTIONS["pause_ad"]
        assert action.operation(self.item(), CUSTOMER_ID) == {
            "adGroupAdOperation": {
                "update": {
                    "resourceName": f"customers/{CUSTOMER_ID}/adGroupAds/11~601",
                    "status": "PAUSED",
                },
                "updateMask": "status",
            }
        }
        assert action.is_done(self.item(), FakeAds([{"adGroupAd": {"status": "PAUSED"}}]))  # type: ignore[arg-type]
        assert action.describe(self.item(), make_snapshot()) == "Pause ad 601 in ad group 11"


# ------------------------------------------------------- promotion and callout


class TestPromotion:
    def item(self, **fields: Any) -> Change:
        fields.setdefault("campaign_id", "1")
        fields.setdefault("text", "Ceramic coating jobs")
        fields.setdefault("percent_off", 20)
        fields.setdefault("end_date", "2027-01-01")
        fields.setdefault("url", PAGE)
        return change("add_promotion", **fields)

    def test_allowed(self) -> None:
        assert why(self.item()) is None

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({"text": "x" * 21}, "1-20 characters"),
            ({"percent_off": 95}, "1-90"),
            ({"end_date": "2026-11-30"}, "end date is in the past"),
            ({"start_date": "2026-11-15"}, "start date is in the past"),
            ({"start_date": "2027-02-01"}, "before the start date"),
            ({"end_date": "Jan 1"}, "YYYY-MM-DD"),
            ({"campaign_id": "9"}, "not in the snapshot"),
        ],
    )
    def test_blocked(self, fields: dict[str, Any], expected: str) -> None:
        assert expected in (why(self.item(**fields)) or "")

    def test_operations_and_read_back(self) -> None:
        action = ACTIONS["add_promotion"]
        ops = action.operations(self.item(start_date="2026-12-07"), CUSTOMER_ID)
        asset = ops[0]["assetOperation"]["create"]
        assert asset["resourceName"] == f"customers/{CUSTOMER_ID}/assets/-1"
        assert asset["promotionAsset"] == {
            "promotionTarget": "Ceramic coating jobs",
            "percentOff": "200000",
            "languageCode": "en",
            "startDate": "2026-12-07",
            "endDate": "2027-01-01",
        }
        link = ops[1]["campaignAssetOperation"]["create"]
        assert (link["asset"], link["fieldType"]) == (asset["resourceName"], "PROMOTION")
        assert (
            action.operation(self.item(), CUSTOMER_ID)
            == action.operations(self.item(), CUSTOMER_ID)[0]
        )
        row = {
            "asset": {
                "promotionAsset": {
                    "promotionTarget": "ceramic coating JOBS",
                    "endDate": "2027-01-01",
                }
            }
        }
        assert action.is_done(self.item(), FakeAds([row]))  # type: ignore[arg-type]
        assert not action.is_done(self.item(end_date="2027-01-02"), FakeAds([row]))  # type: ignore[arg-type]
        assert "20% off" in action.describe(self.item(), make_snapshot())


class TestCallout:
    def item(self, **fields: Any) -> Change:
        fields.setdefault("campaign_id", "1")
        fields.setdefault("text", "Spring Tint From $149")
        fields.setdefault("end_date", "2027-01-01")
        return change("add_callout", **fields)

    def test_rules(self) -> None:
        assert why(self.item(), checked=False) is None
        assert "1-25 characters" in (why(self.item(text="x" * 26), checked=False) or "")
        assert "past" in (why(self.item(end_date="2026-12-01"), checked=False) or "")

    def test_operations_and_read_back(self) -> None:
        action = ACTIONS["add_callout"]
        ops = action.operations(self.item(), CUSTOMER_ID)
        assert ops[0]["assetOperation"]["create"]["calloutAsset"] == {
            "calloutText": "Spring Tint From $149",
            "endDate": "2027-01-01",
        }
        assert ops[1]["campaignAssetOperation"]["create"]["fieldType"] == "CALLOUT"
        assert action.operation(self.item(), CUSTOMER_ID) == ops[0]
        row = {"asset": {"calloutAsset": {"calloutText": "spring tint FROM $149"}}}
        assert action.is_done(self.item(), FakeAds([row]))  # type: ignore[arg-type]
        assert "until 2027-01-01" in action.describe(self.item(), make_snapshot())


def test_executor_sends_every_operation_in_one_mutate(tmp_path: Any) -> None:
    from ads_agent.storage.audit import AuditLog

    ads = FakeAds([], after=[{"asset": {"calloutAsset": {"calloutText": "Spring Tint From $149"}}}])
    item = TestCallout().item()
    executor = Executor(ads, AuditLog(tmp_path / "audit.jsonl"), fresh_check)  # type: ignore[arg-type]
    [outcome] = executor.run(
        make_plan([item]), make_ctx(), [item], dry_run=False, confirm=lambda *_: True
    )
    assert outcome.status == "applied"
    assert [(len(ops), validate) for ops, validate in ads.mutations] == [(2, True), (2, False)]
