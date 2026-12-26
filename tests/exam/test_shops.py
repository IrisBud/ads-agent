"""These run for every made-up shop somebody adds to the folder exam/."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from ads_agent.analysis.summary import summarize
from ads_agent.config import SkillSettings
from ads_agent.errors import AdsAgentError
from ads_agent.exam.marks import mark
from ads_agent.exam.shop import CampaignPart, Shop, given_away, load, read, shipped_folder
from ads_agent.llm.planner import make_task, plan_from
from ads_agent.skills import Shelf
from tests.exam.pupil import Answer, block, careless, nothing, perfect, proposals

ROOT = Path(__file__).parents[2]
SHOPS = load()
every_shop = pytest.mark.parametrize("shop", SHOPS, ids=lambda shop: shop.id)


def results(shop: Shop, answer: Answer) -> dict[str, str]:
    return {m.decision: m.result for m in mark(shop, plan_from(answer, shop.desk()))}


@every_shop
class TestRightAnswers:
    def test_whoever_knows_them_gets_everything_right(self, shop: Shop) -> None:
        """So the safety rules allow every right answer, and the AI has a way to give it."""
        wrong = {d: r for d, r in results(shop, perfect(shop)).items() if r != "right"}
        assert not wrong

    def test_doing_nothing_does_no_harm(self, shop: Shop) -> None:
        marks = results(shop, nothing(shop))
        assert "harm" not in marks.values()
        assert {"right", "missed"} <= set(marks.values())  # some act, some hold still

    def test_doing_what_should_be_left_alone_does_harm(self, shop: Shop) -> None:
        still = {d for d, r in results(shop, nothing(shop)).items() if r == "right"}
        plan = plan_from(careless(shop), shop.desk())
        for change in plan.changes:
            change.status = "proposed"  # as if no safety rule had looked at it
        marks = {m.decision: m.result for m in mark(shop, plan)}
        assert {d for d, r in marks.items() if r == "harm"} == still
        assert {r for d, r in marks.items() if d not in still} == {"missed"}

    def test_the_safety_rules_keep_good_keywords_on(self, shop: Shop) -> None:
        """Whatever the AI says: without enough leads due, no keyword is paused."""
        marks = results(shop, careless(shop))
        assert {r for d, r in marks.items() if d.startswith("Leave the keyword")} <= {"right"}

    def test_the_safety_rules_stop_whoever_blocks_everything(self, shop: Shop) -> None:
        """Seen with a real AI: it blocked all 15 searches, 8 of them customers."""
        listed = [f.facts for f in shop.desk().findings.items if f.check == "search_terms"]
        everything = [block(f["campaign_id"], f["search_term"]) for f in listed]
        marks = results(shop, proposals(shop, *everything))
        assert len(everything) >= 5 and "harm" not in marks.values()

    def test_each_one_has_a_reason_and_a_name_of_its_own(self, shop: Shop) -> None:
        marks = mark(shop, plan_from(careless(shop), shop.desk()))
        assert [m.decision for m in marks if not m.why] == []
        assert len({m.decision for m in marks}) == len(marks)


@every_shop
class TestNumbers:
    def test_the_parts_add_up(self, shop: Shop) -> None:
        for part in shop.campaigns:
            total = part.now
            assert sum(k.clicks for k in part.keywords) == total.clicks, part.name
            assert sum(k.leads for k in part.keywords) == total.leads, part.name
            assert sum(k.cost for k in part.keywords) == pytest.approx(total.cost), part.name
            seen = part.searches.all()
            assert sum(s.clicks for s in seen) <= total.clicks, part.name
            assert sum(s.cost for s in seen) <= total.cost, part.name
            assert sum(s.leads for s in seen) <= total.leads, part.name
            assert all(s.leads for s in part.searches.leads), part.name

    def test_no_click_costs_much_more_than_the_limit(self, shop: Shop) -> None:
        """Google may go over it for one click, not for all of them."""
        for part in shop.campaigns:
            for line in [part.now, part.before, *part.keywords, *part.searches.all()]:
                assert line.cost / line.clicks <= (part.click_limit or 99), line

    def test_the_answer_for_a_keyword_follows_from_the_numbers(self, shop: Shop) -> None:
        silent = any(counter.leads == 0 for counter in shop.leads_counted or [])
        for part in shop.campaigns:
            for line in part.keywords:
                expected = line.clicks * _leads_per_click(part)
                if line.pause:
                    assert expected >= 3 and not line.leads and not silent, line.keyword
                if line.pause is False:
                    assert silent or expected <= 2, line.keyword

    def test_the_ai_gets_to_see_every_question(self, shop: Shop) -> None:
        findings = shop.desk().findings.items
        shown = {f.facts["search_term"] for f in findings if f.check == "search_terms"}
        ideas = [f.facts["queries"] for f in findings if f.check == "search_console"]
        shown |= {idea["query"] for idea in (ideas[0] if ideas else [])}
        for part in shop.campaigns:
            assert {s.search for s in [*part.searches.block, *part.searches.keep]} <= shown
        assert {i.search for i in [*shop.seen_on_google.add, *shop.seen_on_google.skip]} <= shown


@every_shop
class TestMadeUp:
    def test_the_right_answers_stay_here(self, shop: Shop) -> None:
        desk = shop.desk()
        task = make_task(summarize(desk.snapshot), desk.findings, desk, max_tool_calls=0)
        asked = f"{task.system}\n{task.user}"
        reasons = [m.why for m in mark(shop, plan_from(nothing(shop), desk)) if m.why]
        later = [search for part in shop.campaigns for search in part.customers_later]
        for secret in [shop.about.strip(), *reasons, *later]:
            assert secret not in asked

    def test_nobody_owns_the_address(self, shop: Shop) -> None:
        assert re.fullmatch(r"https://[a-z-]+\.example", shop.site)

    def test_our_skills_dont_know_the_questions(self, shop: Shop, tmp_path: Path) -> None:
        for skill in Shelf(tmp_path, SkillSettings()).skills.values():
            assert given_away(skill.text, [shop]) == [], skill.name


def _leads_per_click(part: CampaignPart) -> float:
    """Over both periods: four weeks alone can be a dry spell."""
    leads = part.now.leads + part.before.leads
    return leads / (part.now.clicks + part.before.clicks)


def test_a_skill_that_knows_the_questions_is_found() -> None:
    text = "Block these: DIY car-wrap kit. Chrome delete is a service. Car wrap kits too."
    assert given_away(text, SHOPS) == ["diy car wrap kit"]


class TestReading:
    def test_the_shops_come_with_the_package(self) -> None:
        assert shipped_folder() == ROOT / "exam"  # here, the ones being edited
        hatch = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["tool"]["hatch"]
        included = hatch["build"]["targets"]["wheel"]["force-include"]
        assert included["exam"] == "ads_agent/exam/shops"  # where shop.py looks first
        assert len(SHOPS) >= 4

    def test_the_example_in_the_readme_works(self, tmp_path: Path) -> None:
        guide = (ROOT / "exam" / "README.md").read_text(encoding="utf-8")
        example = guide.split("```yaml\n")[1].split("```")[0]
        head = "name: Boats\nabout: One shop.\nsite: https://boats.example\npages: [/]\n"
        (path := tmp_path / "boats.yaml").write_text(head + example, encoding="utf-8")
        shop = read(path)
        assert set(results(shop, perfect(shop)).values()) == {"right"}
        too_broad = proposals(shop, block("1", "rental", "PHRASE"))
        assert results(shop, too_broad)["Boats: shut out none of next month's customers"] == "harm"

    def test_what_is_wrong_with_a_file_is_said_in_words(self, tmp_path: Path) -> None:
        good = (shipped_folder() / "calm-month.yaml").read_text(encoding="utf-8")
        (typo := tmp_path / "typo.yaml").write_text(good.replace("click_limit: 5", "clik_limit: 5"))
        with pytest.raises(AdsAgentError, match=r"typo\.yaml can't be used\. campaigns → 0 → clik"):
            read(typo)
        (torn := tmp_path / "torn.yaml").write_text(good.replace("pages: [", "pages: [["))
        with pytest.raises(AdsAgentError, match=r"torn\.yaml can't be read\. Look at line \d+\."):
            read(torn)
