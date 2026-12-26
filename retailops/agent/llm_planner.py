from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from .llm import OpenAICompatibleLLM
from .parser import SEGMENT_ALIASES, ParsedQuestion, _extract_countries


ALLOWED_INTENTS = {
    "sales_query",
    "compare",
    "country_compare",
    "rfm",
    "cancellations",
    "report",
    "customer_distribution",
    "metric_definition",
    "explain_result",
    "out_of_scope",
    "diagnose",
    "clarify",
    "data_quality",
}
ALLOWED_GROUPS = {"total", "country", "product", "month", "day", "segment"}
ALLOWED_SEGMENTS = {
    "冠军客户",
    "忠诚客户",
    "高潜新客",
    "流失预警",
    "沉睡客户",
    "一般维系",
    "高价值核心客",
    "稳定成长中坚",
    "近期低频新客",
    "沉睡流失客",
    "沉睡低价值客",
    "稳定中价值客",
    "近期低频客",
}


class PlannerError(RuntimeError):
    """Raised when the LLM planner cannot produce a valid, typed plan."""


PLANNER_SYSTEM_PROMPT = """你是 RetailOps Copilot 的结构化查询规划器，只输出一个 JSON 对象，不输出解释或 Markdown。

你的职责是把中文问题整理成可校验的参数；绝不计算金额，绝不编造工具结果，绝不回答业务问题本身。

可选 intent 只能从以下值中选择：
- sales_query：销售总额、趋势、国家/商品排行、订单数、客单价等
- compare：同一范围对比两个时期
- country_compare：同一时期对比两个及以上国家
- rfm：RFM 客群、高价值客户、客群贡献、某国客户结构
- cancellations：取消订单金额、取消率、取消订单数、取消国家/商品分布
- report：生成周报/月报/经营分析报告
- customer_distribution：可识别客户分布到哪些国家/地区
- metric_definition：指标定义、计算方法、原理、逻辑、依据、RFM 分档细节
- explain_result：追问上一轮结论为什么成立、怎么得出来、计算过程
- diagnose：诊断某个时期相对上一时期的增长/下降原因，需要拆解驱动并形成证据链
- out_of_scope：库存、成本、利润、供应商、物流、投诉、退款、确定性预测、广告 ROI 等当前数据不支持的问题
- clarify：问题确实缺少无法从会话安全继承的关键条件，必须先向用户澄清
- data_quality：追问重复订单/重复行、客户编号缺失等数据质量口径，或上一轮指标是否包含这些记录

特别注意：
- “生意怎么样/表现如何/帮我看看”如果没有明确要求生成报告，也没有给出可安全继承的完整范围，应选 clarify，不要选 report。
- 用户问题中的前提可能错误（例如实际增长却问“为什么下降”）；仍选择 diagnose 并抽取客观时间，不要为了迎合前提改方向。
- 问“冠军客户/忠诚客户/流失预警”等六类规则客群时 rfm_model=rules；明确问 K-Means、k均值或其“高价值核心客/稳定成长中坚”等名称时 rfm_model=kmeans；明确问 Ward/层次聚类时 rfm_model=ward。
- 没有明确说 K-Means/Ward 时默认规则模型；“高价值客户/高价值客群”默认映射规则客群“冠军客户”，只有明确说“高价值核心客”或指定聚类模型时才映射旧聚类标签。

日期规则：
- 数据集覆盖 2010-12-01 至 2011-12-09；默认年份 2011。
- 数据截止日就是“今天”的参考日。上个月=2011-11，本月=2011-12（仅统计到 12-09）。
- 所有日期输出 YYYY-MM-DD，区间两端包含。
- “十月和十一月哪个卖得多”：current 是较晚的 11 月，previous 是 10 月。
- “10 月比 9 月为什么下降”：current 是 10 月，previous 是 9 月。
- 未提及且不能从会话安全继承的日期填 null，不要猜。
- 如果用户已经给出明确日期，但日期超出 2010-12-01 至 2011-12-09（例如 2021 年 10 月），仍按其业务意图分类（如 sales_query）并原样保留该日期，让只读工具返回“不在数据覆盖期”；不要改成 clarify，也不要擅自替换年份。

输出固定 JSON 结构：
{
  "intent": "allowed_intent",
  "confidence": 0.0,
  "current_start": "YYYY-MM-DD or null",
  "current_end": "YYYY-MM-DD or null",
  "previous_start": "YYYY-MM-DD or null",
  "previous_end": "YYYY-MM-DD or null",
  "country": "英文国家名或 null",
  "countries": ["英文国家名"],
  "group_by": "total|country|product|month|day|segment|null",
  "top_k": "正整数或 null",
  "exclude_cancellations": "true|false|null",
  "segment": "规则客群或旧聚类客群名称；无法确定时 null",
  "rfm_model": "rules|kmeans|ward|null",
  "data_quality_topic": "duplicates|missing_customers|general|null",
  "wants_chart": false,
  "is_follow_up": false,
  "time_note": "涉及相对日期时写清数据截止日与换算结果，否则 null",
  "clarification_question": "intent=clarify 时写给用户的问题，否则 null",
  "normalized_question": "保留原意、不改变数字和范围的规范化中文问题"
}

合并会话规则：
- 用户明确给出的字段覆盖会话旧值；只补充“再看 11 月/换成法国/去掉取消单”时只改对应字段。
- “第一名/这个国家”可从会话 last_subject 解析成具体英文国家名。
- “把取消订单也算进去”用于 sales_query，exclude_cancellations=false；不是 cancellations intent。
- “去掉/排除取消订单”用于 sales_query，exclude_cancellations=true。
"""


@dataclass
class PlannerResult:
    parsed: ParsedQuestion
    raw_plan: dict[str, Any]
    model: str


def _nullable_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "n/a"}:
        return None
    return text


def _parse_iso(value: Any, field: str) -> str | None:
    text = _nullable_text(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise PlannerError(f"{field} 不是合法 YYYY-MM-DD：{text!r}") from exc


def _extract_json_object(content: str) -> dict[str, Any]:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as first_error:
        start = cleaned.find("{")
        if start < 0:
            raise PlannerError("LLM 规划器未返回 JSON 对象")
        try:
            # `raw_decode` accepts a valid first JSON object followed by harmless
            # whitespace/trailing explanation, and is immune to a stray `}` later.
            payload, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        except json.JSONDecodeError as exc:
            raise PlannerError(
                f"LLM 规划器 JSON 解析失败：{exc.msg} (initial: {first_error.msg})"
            ) from exc
    if not isinstance(payload, dict):
        raise PlannerError("LLM 规划器返回的 JSON 顶层必须是对象")
    return payload


class LLMPlanner:
    """OpenAI-compatible structured planner with strict deterministic validation."""

    def __init__(self, client: OpenAICompatibleLLM | None = None) -> None:
        self.client = client or OpenAICompatibleLLM()

    @property
    def configured(self) -> bool:
        return self.client.configured

    def _session_context(self, session: dict[str, Any]) -> dict[str, Any]:
        keys = [
            "current_intent",
            "current_metric",
            "start_date",
            "end_date",
            "previous_start_date",
            "previous_end_date",
            "group_by",
            "country",
            "exclude_cancellations",
            "top_k",
            "last_result_type",
            "last_subject",
        ]
        context = {key: session.get(key) for key in keys if session.get(key) is not None}
        if session.get("last_results"):
            context["last_results_preview"] = session["last_results"][:3]
        return context

    def plan(
        self,
        question: str,
        *,
        session: dict[str, Any],
        reference_date: date,
        known_countries: list[str],
    ) -> dict[str, Any]:
        if not self.configured:
            raise PlannerError("LLM 规划器未配置 API Key")
        user_payload = {
            "reference_date": reference_date.isoformat(),
            "known_countries": known_countries,
            "session": self._session_context(session),
            "question": question,
        }
        response = None
        max_attempts = 2
        for attempt in range(max_attempts):
            try:
                response = httpx.post(
                    f"{self.client.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.client.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.client.plan_model,
                        "temperature": 0,
                        "max_tokens": 1200,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                            {
                                "role": "user",
                                "content": json.dumps(user_payload, ensure_ascii=False),
                            },
                        ],
                    },
                    timeout=20.0,
                )
                if (
                    response.status_code in {429, 500, 502, 503, 504}
                    and attempt < max_attempts - 1
                ):
                    time.sleep(1.0)
                    continue
                response.raise_for_status()
                break
            except httpx.RequestError:
                if attempt >= max_attempts - 1:
                    raise
                time.sleep(1.0)
        if response is None:
            raise PlannerError("LLM 规划器请求未返回响应")
        body = response.json()
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise PlannerError("LLM 规划器响应缺少 choices[0].message.content") from exc
        plan = _extract_json_object(content)
        validated = self.validate_plan(
            plan,
            question=question,
            reference_date=reference_date,
            known_countries=known_countries,
        )
        usage = body.get("usage") or {}
        validated["_usage"] = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
        }
        return validated

    def validate_plan(
        self,
        plan: dict[str, Any],
        *,
        question: str,
        reference_date: date,
        known_countries: list[str],
    ) -> dict[str, Any]:
        intent = _nullable_text(plan.get("intent"))
        if intent not in ALLOWED_INTENTS:
            raise PlannerError(f"LLM 规划器返回未知 intent：{intent!r}")
        try:
            confidence = float(plan.get("confidence", 0))
        except (TypeError, ValueError) as exc:
            raise PlannerError("confidence 必须是数字") from exc
        confidence = max(0.0, min(1.0, confidence))

        current_start = _parse_iso(plan.get("current_start"), "current_start")
        current_end = _parse_iso(plan.get("current_end"), "current_end")
        previous_start = _parse_iso(plan.get("previous_start"), "previous_start")
        previous_end = _parse_iso(plan.get("previous_end"), "previous_end")
        if bool(current_start) != bool(current_end):
            raise PlannerError("current_start/current_end 必须成对出现")
        if bool(previous_start) != bool(previous_end):
            raise PlannerError("previous_start/previous_end 必须成对出现")
        if current_start and current_end and current_start > current_end:
            raise PlannerError("current_start 晚于 current_end")
        if previous_start and previous_end and previous_start > previous_end:
            raise PlannerError("previous_start 晚于 previous_end")

        raw_countries = plan.get("countries") or []
        if not isinstance(raw_countries, list):
            raise PlannerError("countries 必须是数组")
        candidate_text = " ".join(str(item) for item in raw_countries if item)
        if plan.get("country"):
            candidate_text += " " + str(plan["country"])
        countries = _extract_countries(candidate_text, known_countries)

        group_by = _nullable_text(plan.get("group_by"))
        if group_by not in ALLOWED_GROUPS:
            group_by = None
        top_k = plan.get("top_k")
        if top_k in ("", None, "null"):
            top_k = None
        else:
            try:
                top_k = int(top_k)
            except (TypeError, ValueError) as exc:
                raise PlannerError("top_k 必须是整数") from exc
            if not 1 <= top_k <= 100:
                raise PlannerError("top_k 必须在 1 到 100 之间")

        exclude = plan.get("exclude_cancellations")
        if exclude not in (True, False, None, "true", "false", "null"):
            raise PlannerError("exclude_cancellations 必须是 true/false/null")
        if exclude == "true":
            exclude = True
        elif exclude == "false":
            exclude = False
        elif exclude == "null":
            exclude = None

        rfm_model = (_nullable_text(plan.get("rfm_model")) or "").lower() or None
        if rfm_model not in {None, "rules", "kmeans", "ward"}:
            raise PlannerError(f"未知 rfm_model：{rfm_model!r}")
        data_quality_topic = _nullable_text(plan.get("data_quality_topic"))
        if data_quality_topic not in {
            None,
            "duplicates",
            "missing_customers",
            "general",
        }:
            raise PlannerError(f"未知 data_quality_topic：{data_quality_topic!r}")
        normalized_question = _nullable_text(plan.get("normalized_question")) or question
        segment = _nullable_text(plan.get("segment"))
        if segment:
            if rfm_model in {"kmeans", "ward"} and segment in {
                "冠军客户",
                "高价值客户",
                "高价值",
                "champions",
            }:
                segment = "高价值核心客"
            else:
                segment = SEGMENT_ALIASES.get(segment, segment)
            if segment not in ALLOWED_SEGMENTS:
                raise PlannerError(f"未知 RFM segment：{segment!r}")
        elif intent == "rfm" and rfm_model in {None, "rules"}:
            # “高价值客户” is intentionally routed to the deterministic rules
            # segment unless the user explicitly names a legacy clustering model
            # or its exact label “高价值核心客”.
            question_text = f"{question} {normalized_question}"
            if "高价值核心客" not in question_text:
                for alias, canonical in sorted(
                    SEGMENT_ALIASES.items(), key=lambda pair: -len(pair[0])
                ):
                    if alias in question_text:
                        segment = canonical
                        break

        clarification = _nullable_text(plan.get("clarification_question"))
        if intent == "clarify" and not clarification:
            clarification = "还需要补充哪些时间、国家或指标范围？"
        time_note = _nullable_text(plan.get("time_note"))
        return {
            "intent": intent,
            "confidence": round(confidence, 3),
            "current_start": current_start,
            "current_end": current_end,
            "previous_start": previous_start,
            "previous_end": previous_end,
            "country": countries[0] if countries else None,
            "countries": countries,
            "group_by": group_by,
            "top_k": top_k,
            "exclude_cancellations": exclude,
            "segment": segment,
            "rfm_model": rfm_model,
            "data_quality_topic": data_quality_topic,
            "wants_chart": bool(plan.get("wants_chart")),
            "is_follow_up": bool(plan.get("is_follow_up")),
            "time_note": time_note,
            "clarification_question": clarification,
            "normalized_question": normalized_question,
        }

    def to_parsed_question(self, plan: dict[str, Any]) -> ParsedQuestion:
        periods: list[tuple[str, str]] = []
        if plan.get("current_start") and plan.get("current_end"):
            periods.append((plan["current_start"], plan["current_end"]))
        if plan.get("previous_start") and plan.get("previous_end"):
            periods.append((plan["previous_start"], plan["previous_end"]))
        intent = plan["intent"]
        countries = list(plan.get("countries") or [])
        group_by = plan.get("group_by")
        if intent in {"cancellations", "country_compare", "customer_distribution"} and group_by in {
            None,
            "total",
        }:
            group_by = "country"
        if intent == "diagnose" and group_by in {None, "total"}:
            group_by = "product" if plan.get("country") else "country"
        data_quality_topic = _nullable_text(plan.get("data_quality_topic"))
        return ParsedQuestion(
            raw=plan["normalized_question"],
            intent=intent,
            periods=periods,
            country=plan.get("country"),
            countries=countries,
            group_by=group_by,
            segment=plan.get("segment"),
            top_k=plan.get("top_k"),
            exclude_cancellations=plan.get("exclude_cancellations"),
            wants_chart=bool(plan.get("wants_chart")),
            is_follow_up=bool(plan.get("is_follow_up")),
            period_note=plan.get("time_note"),
            clarification=plan.get("clarification_question"),
            rfm_model=plan.get("rfm_model"),
            data_quality_topic=data_quality_topic,
        )

    def plan_question(
        self,
        question: str,
        *,
        session: dict[str, Any],
        reference_date: date,
        known_countries: list[str],
    ) -> PlannerResult:
        plan = self.plan(
            question,
            session=session,
            reference_date=reference_date,
            known_countries=known_countries,
        )
        return PlannerResult(
            parsed=self.to_parsed_question(plan),
            raw_plan=plan,
            model=self.client.plan_model,
        )

