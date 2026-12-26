from __future__ import annotations

from types import SimpleNamespace

from retailops.agent import ChatRequest
from retailops.agent.llm import LLMRefinementResult
from retailops.agent.numeric_guard import validate_numeric_consistency


def test_numeric_guard_accepts_equivalent_formatting_and_all_facts():
    draft = (
        "2021 净销售额 £1,319,934.07，增长 30.7%，共 2,490 笔有效订单。"
    )
    refined = (
        "2021 年净销售额为 GBP 1,319,934.07，同比增长 30.7%，"
        "有效订单共 2,490 笔。"
    )
    audit = validate_numeric_consistency(
        draft,
        refined,
        {
            "value": 1319934.07,
            "growth_rate": 0.307,
            "orders": 2490,
        },
    )
    assert audit.passed is True
    assert not audit.unknown_numbers
    assert not audit.missing_key_numbers


def test_numeric_guard_detects_changed_and_missing_number():
    draft = "净销售额 £1,319,934.07，较上期增长 30.7%。"
    refined = "净销售额约 £1,319,934.71，增长约三成。"
    audit = validate_numeric_consistency(draft, refined, {"value": 1319934.07})
    assert audit.passed is False
    assert "1319934.71" in audit.unknown_numbers
    assert "1319934.07" in audit.missing_key_numbers
    assert "30.7" in audit.missing_key_numbers


def test_numeric_guard_detects_percent_unit_loss():
    draft = "增长率为 30.7%。"
    refined = "增长率为 30.7。"
    audit = validate_numeric_consistency(draft, refined, {"growth_rate": 0.307})
    assert audit.passed is False
    assert audit.changed_units == ["30.7: percent->non-percent"]


def test_numeric_guard_allows_full_date_range_to_be_summarized_as_month():
    draft = "2011-11-01 至 2011-11-30，英国净销售额为 GBP 1,319,934.07。"
    refined = "2011 年 11 月，英国净销售额为 £1,319,934.07。"
    audit = validate_numeric_consistency(draft, refined, {})
    assert audit.passed is True
    assert not audit.unknown_dates
    assert not audit.missing_dates


def test_numeric_guard_detects_invented_or_missing_date():
    draft = "2011 年 11 月净销售额为 GBP 1,319,934.07。"
    refined = "2011 年 12 月净销售额为 £1,319,934.07。"
    audit = validate_numeric_consistency(draft, refined, {})
    assert audit.passed is False
    assert audit.unknown_dates == ["2011-12"]
    assert audit.missing_dates == ["2011-11"]

    missing = validate_numeric_consistency(
        draft, "英国净销售额为 £1,319,934.07。", {}
    )
    assert missing.passed is False
    assert missing.missing_dates == ["2011-11"]


def test_numeric_guard_ignores_markdown_ordered_list_markers():
    draft = "英国净销售额为 £1,319,934.07，增长 30.7%。"
    refined = (
        "**核心事实**\n"
        "1. 英国净销售额为 £1,319,934.07。\n"
        "2. 同比增长 30.7%。\n"
    )
    audit = validate_numeric_consistency(draft, refined, {})
    assert audit.passed is True
    assert not audit.unknown_numbers


def test_numeric_guard_accepts_year_only_date_and_yearless_month():
    draft = (
        "2011-08-01 至 2011-10-31，净销售额为 GBP 2,965,540.30；"
        "2011-08 最低，2011-09 次之。"
    )
    refined = (
        "2011 年趋势：8 月到 10 月合计 £2,965,540.30；"
        "其中 8 月最低、9 月次之（统计期 2011-08-01 至 2011-10-31）。"
    )
    audit = validate_numeric_consistency(draft, refined, {})
    assert audit.passed is True
    assert not audit.unknown_dates
    assert not audit.missing_dates


class _SequenceLLM:
    configured = True
    model = "fake-llm"

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def refine_answer_result(self, question, draft, result, citations, feedback=None):
        self.calls.append({"draft": draft, "feedback": feedback})
        text = self.outputs.pop(0)
        return LLMRefinementResult(
            text=text,
            model=self.model,
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
        )


def test_orchestrator_retries_once_then_accepts_number_preserving_rewrite(agent):
    original_llm = agent.llm
    original_refine = agent.refine_enabled
    fake = _SequenceLLM(
        [
            "英国十一月净销售额是 £1,319,934.71。",
            "英国 2011 年 11 月净销售额为 **£1,319,934.07**，客单价为 **£530.09 / 单**。",
        ]
    )
    agent.llm = fake
    agent.refine_enabled = True
    agent.planner = None
    agent.planner_mode = "rules"
    try:
        reply = agent.chat(
            ChatRequest(
                message="英国十一月销售额是多少？",
                session_id="numeric-guard-retry",
            )
        )
    finally:
        agent.llm = original_llm
        agent.refine_enabled = original_refine
    assert len(fake.calls) == 2
    assert fake.calls[1]["feedback"] and "1319934.71" in fake.calls[1]["feedback"]
    assert reply.llm["used"] is True
    assert reply.llm["attempts"] == 2
    assert reply.llm["retried_for_numeric_consistency"] is True
    assert "1,319,934.07" in reply.answer
    assert "1,319,934.71" not in reply.answer


def test_orchestrator_discards_rewrite_after_second_numeric_failure(agent):
    original_llm = agent.llm
    original_refine = agent.refine_enabled
    fake = _SequenceLLM(
        [
            "英国十一月净销售额是 £1,319,934.71。",
            "英国十一月净销售额约 £1.32M。",
        ]
    )
    agent.llm = fake
    agent.refine_enabled = True
    agent.planner = None
    agent.planner_mode = "rules"
    try:
        reply = agent.chat(
            ChatRequest(
                message="英国十一月销售额是多少？",
                session_id="numeric-guard-fallback",
            )
        )
    finally:
        agent.llm = original_llm
        agent.refine_enabled = original_refine
    assert reply.llm["used"] is False
    assert reply.llm["provider"] == "local_fallback_numeric_guard"
    assert reply.llm["attempts"] == 2
    assert reply.trace[-1].name == "numeric_consistency_guard"
    assert reply.trace[-1].status == "error"
    assert "£1,319,934.07" in reply.answer
    assert "£1.32M" not in reply.answer

