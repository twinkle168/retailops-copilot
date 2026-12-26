from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from retailops.agent import ChatRequest
from retailops.agent.llm import OpenAICompatibleLLM
from retailops.agent.llm_planner import (
    LLMPlanner,
    PlannerError,
    PlannerResult,
    _extract_json_object,
)
from retailops.agent.parser import ParsedQuestion


COUNTRIES = ["United Kingdom", "France", "USA", "Germany"]


def test_planner_validator_coerces_fuzzy_paraphrase_into_typed_plan():
    planner = LLMPlanner(OpenAICompatibleLLM())
    raw = {
        "intent": "country_compare",
        "confidence": 0.91,
        "current_start": "2011-11-01",
        "current_end": "2011-11-30",
        "previous_start": None,
        "previous_end": None,
        "country": None,
        "countries": ["英国", "法国"],
        "group_by": "country",
        "top_k": 2,
        "exclude_cancellations": None,
        "segment": None,
        "wants_chart": False,
        "is_follow_up": True,
        "time_note": "按数据截止日 2011-12-09 理解，上个月指 2011 年 11 月",
        "clarification_question": None,
        "normalized_question": "上个月英国和法国的生意谁更旺？",
    }
    plan = planner.validate_plan(
        raw, question=raw["normalized_question"], reference_date=date(2011, 12, 9), known_countries=COUNTRIES
    )
    parsed = planner.to_parsed_question(plan)
    assert parsed.intent == "country_compare"
    assert parsed.countries == ["United Kingdom", "France"]
    assert parsed.country == "United Kingdom"
    assert parsed.periods == [("2011-11-01", "2011-11-30")]
    assert parsed.period_note and "2011 年 11 月" in parsed.period_note
    assert plan["confidence"] == 0.91


def test_planner_validator_rejects_unknown_intent_and_bad_dates():
    planner = LLMPlanner(OpenAICompatibleLLM())
    with pytest.raises(PlannerError, match="未知 intent"):
        planner.validate_plan(
            {"intent": "invent_magic_tool", "confidence": 0.8},
            question="x",
            reference_date=date(2011, 12, 9),
            known_countries=COUNTRIES,
        )
    with pytest.raises(PlannerError, match="YYYY-MM-DD"):
        planner.validate_plan(
            {"intent": "sales_query", "current_start": "去年某天", "current_end": "2011-10-31"},
            question="x",
            reference_date=date(2011, 12, 9),
            known_countries=COUNTRIES,
        )


def test_planner_json_extractor_keeps_first_complete_object_with_trailing_text():
    payload = _extract_json_object('{"intent":"clarify","confidence":0.9}\n补充说明 {"x":1}')
    assert payload == {"intent": "clarify", "confidence": 0.9}


def test_planner_normalizes_legacy_cluster_model_and_high_value_segment():
    planner = LLMPlanner(OpenAICompatibleLLM())
    plan = planner.validate_plan(
        {
            "intent": "rfm",
            "confidence": 0.94,
            "rfm_model": "kmeans",
            "segment": "高价值客户",
        },
        question="K-Means 里的高价值客户有多少？",
        reference_date=date(2011, 12, 9),
        known_countries=COUNTRIES,
    )
    assert plan["rfm_model"] == "kmeans"
    assert plan["segment"] == "高价值核心客"


def test_planner_maps_unqualified_high_value_customer_to_rules_champion():
    planner = LLMPlanner(OpenAICompatibleLLM())
    plan = planner.validate_plan(
        {"intent": "rfm", "confidence": 0.82, "rfm_model": None, "segment": None},
        question="高价值客户有多少人？",
        reference_date=date(2011, 12, 9),
        known_countries=COUNTRIES,
    )
    assert plan["rfm_model"] is None
    assert plan["segment"] == "冠军客户"


def test_planner_normalizes_customer_suffix_alias_for_rule_segment():
    planner = LLMPlanner(OpenAICompatibleLLM())
    plan = planner.validate_plan(
        {"intent": "rfm", "confidence": 0.9, "rfm_model": "rules", "segment": "流失预警客户"},
        question="流失预警客户有多少人？",
        reference_date=date(2011, 12, 9),
        known_countries=COUNTRIES,
    )
    assert plan["segment"] == "流失预警"


def test_planner_extracts_duplicate_data_quality_followup():
    planner = LLMPlanner(OpenAICompatibleLLM())
    plan = planner.validate_plan(
        {
            "intent": "data_quality",
            "confidence": 0.96,
            "data_quality_topic": "duplicates",
            "is_follow_up": True,
        },
        question="那重复订单也算上了是吗？",
        reference_date=date(2011, 12, 9),
        known_countries=COUNTRIES,
    )
    parsed = planner.to_parsed_question(plan)
    assert parsed.intent == "data_quality"
    assert parsed.data_quality_topic == "duplicates"


class _FakePlanner:
    def __init__(self, parsed: ParsedQuestion, confidence: float = 0.93):
        self.parsed = parsed
        self.confidence = confidence
        self.client = SimpleNamespace(plan_model="fake-deepseek")

    def plan_question(self, *args, **kwargs) -> PlannerResult:
        return PlannerResult(
            parsed=self.parsed,
            raw_plan={"confidence": self.confidence, "normalized_question": self.parsed.raw},
            model="fake-deepseek",
        )


def test_agent_uses_llm_plan_first_and_records_planner_metadata(agent):
    parsed = ParsedQuestion(
        raw="十月哪个市场最能打？",
        intent="sales_query",
        periods=[("2011-10-01", "2011-10-31")],
        group_by="country",
        top_k=1,
    )
    agent.planner_mode = "llm_first"
    agent.planner = _FakePlanner(parsed)
    try:
        reply = agent.chat(ChatRequest(message=parsed.raw, session_id="fake-llm-plan"))
    finally:
        agent.planner = None
        agent.planner_mode = "rules"
    assert reply.planner["source"] == "llm"
    assert reply.planner["model"] == "fake-deepseek"
    assert reply.planner["fallback"] is False
    assert reply.result_type == "sales_rank"
    assert reply.result["rows"] == [
        {
            **reply.result["rows"][0],
            "label": "United Kingdom",
            "value": 935404.14,
        }
    ]


def test_agent_validates_planner_clarify_instead_of_guessing(agent):
    parsed = ParsedQuestion(
        raw="帮我看看那个生意怎么样",
        intent="clarify",
        clarification="请补充要看的时间、国家和指标。",
    )
    agent.planner_mode = "llm_first"
    agent.planner = _FakePlanner(parsed)
    try:
        reply = agent.chat(ChatRequest(message=parsed.raw, session_id="fake-clarify"))
    finally:
        agent.planner = None
        agent.planner_mode = "rules"
    assert reply.mode == "clarify"
    assert reply.result_type == "needs_clarification"
    assert "时间和国家和指标" in reply.answer or "时间、国家和指标" in reply.answer


def test_rule_fallback_builds_evidence_chain_for_growth_diagnosis(agent):
    reply = agent.chat(
        ChatRequest(
            message="为什么 2011 年 11 月比 10 月增长这么多？",
            session_id="diagnosis-rules",
        )
    )
    assert reply.mode == "grounded"
    assert reply.intent == "diagnose"
    assert reply.result_type == "diagnosis"
    assert [item.name for item in reply.trace].count("compare_periods") == 2
    assert "证据链" in reply.answer
    assert "取消订单侧观察" in reply.answer
    assert "不是因果证明" in reply.answer
    assert reply.result["overall"]["change"] == 352603.05

