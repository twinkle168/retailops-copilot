from __future__ import annotations

import copy
import calendar
import os
import re
import threading
import time
from datetime import date, timedelta
from typing import Any, Callable

from ..analytics import (
    analyze_cancellations,
    compare_country_sales,
    compare_periods,
    compose_report,
    customer_country_distribution,
    generate_chart,
    query_sales_trend,
    run_rfm,
    sales_total,
)
from ..analytics.common import AnalyticsError
from ..analytics.sales import country_names
from ..config import dataset_year
from ..db import read_connection
from ..rag import KnowledgeBase, RetrievedPassage
from .llm import OpenAICompatibleLLM
from .llm_planner import LLMPlanner, PlannerError
from .numeric_guard import correction_feedback, validate_numeric_consistency
from .parser import ParsedQuestion, parse_question
from .schemas import AgentReply, ChatRequest, Citation, ToolTrace


EMPTY_SESSION = {
    "current_intent": None,
    "current_metric": None,
    "start_date": None,
    "end_date": None,
    "group_by": None,
    "country": None,
    "exclude_cancellations": True,
    "top_k": None,
    "last_result_type": None,
    "last_results": [],
    "last_subject": None,
    "last_result": None,
    "turn_count": 0,
}


def _dataset_reference_date() -> date:
    with read_connection() as conn:
        value = conn.execute(
            "SELECT MAX(substr(invoice_date, 1, 10)) FROM sales"
        ).fetchone()[0]
    return date.fromisoformat(value)


def _money(value: float | int | None) -> str:
    return f"£{float(value or 0):,.2f}"


def _percent(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "不适用"
    return f"{value * 100:+.1f}%" if signed else f"{value * 100:.1f}%"


def _period_text(start: str, end: str) -> str:
    return f"{start} 至 {end}"


class RetailOpsAgent:
    def __init__(
        self,
        knowledge: KnowledgeBase | None = None,
        llm: OpenAICompatibleLLM | None = None,
    ) -> None:
        self.knowledge = knowledge or KnowledgeBase()
        self.llm = llm or OpenAICompatibleLLM()
        self.refine_enabled = os.getenv("RETAILOPS_LLM_REFINE", "1").strip().lower() not in {
            "0",
            "false",
            "off",
            "no",
        }
        configured_mode = os.getenv("RETAILOPS_PLANNER_MODE", "").strip().lower()
        self.planner_mode = configured_mode or ("llm_first" if self.llm.configured else "rules")
        self.planner = (
            LLMPlanner(self.llm)
            if self.llm.configured and self.planner_mode in {"llm_first", "llm_only"}
            else None
        )
        self._local = threading.local()
        self.reference_date = _dataset_reference_date()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def reset(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._sessions.get(session_id, EMPTY_SESSION))

    def _session_for(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._sessions.get(session_id, EMPTY_SESSION))

    def _save_session(self, session_id: str, session: dict[str, Any]) -> None:
        with self._lock:
            self._sessions[session_id] = copy.deepcopy(session)

    def chat(self, request: ChatRequest) -> AgentReply:
        started = time.perf_counter()
        session = self._session_for(request.session_id)
        session["turn_count"] = int(session.get("turn_count", 0)) + 1
        known_countries = country_names()
        parsed = parse_question(
            request.message,
            known_countries=known_countries,
            default_year=dataset_year(),
            session=session,
            reference_date=self.reference_date,
        )
        planning: dict[str, Any] = {
            "source": "rules",
            "mode": self.planner_mode,
            "fallback": False,
        }
        if self.planner is not None:
            try:
                planned = self.planner.plan_question(
                    request.message,
                    session=session,
                    reference_date=self.reference_date,
                    known_countries=known_countries,
                )
                parsed = planned.parsed
                planning = {
                    "source": "llm",
                    "mode": self.planner_mode,
                    "model": self.planner.client.plan_model,
                    "confidence": planned.raw_plan.get("confidence"),
                    "fallback": False,
                    "raw_plan": planned.raw_plan,
                }
            except Exception as exc:
                planning = {
                    "source": "rules_fallback",
                    "mode": self.planner_mode,
                    "model": self.planner.client.plan_model,
                    "fallback": True,
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                }
        self._local.planning = planning
        passages = self.knowledge.search(
            self._retrieval_query(parsed), top_k=4
        )
        if parsed.intent == "out_of_scope":
            return self._finish(
                request,
                session,
                started,
                answer=self._refusal_answer(parsed, passages),
                mode="refusal",
                intent=parsed.intent,
                result_type="guardrail",
                result={"boundary": "UCI Online Retail 不包含库存、成本、利润等字段"},
                passages=passages[:2],
                suggestions=[
                    "数据里有哪些字段？",
                    "2011 年 10 月英国净销售额是多少？",
                    "哪些国家的取消金额最高？",
                ],
            )
        if parsed.intent == "clarify":
            return self._finish(
                request,
                session,
                started,
                answer=(
                    f"**还需要补充一个条件。**  \n"
                    f"{parsed.clarification or '请补充时间、国家或指标范围。'}"
                ),
                mode="clarify",
                intent="clarify",
                result_type="needs_clarification",
                result={"clarification_question": parsed.clarification},
                passages=passages[:1],
                suggestions=["2011 年 10 月英国净销售额是多少？", "生成 2011 年 10 月经营报告"],
            )
        if parsed.intent == "metric_definition":
            definition_passages = passages[:2]
            include_all_related = False
            if re.search(r"为什么|为啥|原因|理由", parsed.raw) and re.search(
                r"取消|冲销", parsed.raw
            ):
                rationale = self.knowledge.search(
                    "为什么净销售额默认排除取消订单 销售冲销 撤销 净额口径", top_k=5
                )
                focused = next(
                    (item for item in rationale if "为什么" in item.title),
                    None,
                )
                if focused is not None:
                    related = self.knowledge.search("取消金额与取消率 判定标准", top_k=3)
                    definition_passages = [focused] + [
                        item for item in related if item.id != focused.id
                    ][:1]
            if re.search(
                r"rfm|客群|分群|冠军客户|流失预警|沉睡客户|五等分|五分位|"
                r"每一档|每档|同分|并列值|qcut|[RFM]\s*分数|最近购买日|总消费额",
                parsed.raw,
                re.I,
            ):
                selected: list[RetrievedPassage] = []
                for query in [
                    "RFM 输入范围与快照日",
                    "五分位打分",
                    "客群规则",
                ]:
                    candidates = [
                        item
                        for item in self.knowledge.search(query, top_k=5)
                        if item.source.endswith("rfm_methodology.md")
                    ]
                    if candidates and all(candidates[0].id != item.id for item in selected):
                        selected.append(candidates[0])
                if selected:
                    definition_passages = selected[:3]
                    include_all_related = True
            return self._finish(
                request,
                session,
                started,
                answer=self._definition_answer(
                    definition_passages, include_all_related=include_all_related
                ),
                mode="knowledge",
                intent=parsed.intent,
                result_type="definition",
                result={"passages": [p.to_dict() for p in definition_passages]},
                passages=definition_passages,
                suggestions=[
                    "2011 年 10 月英国净销售额是多少？",
                    "取消订单算不算净销售额？",
                    "RFM 的 R、F、M 分别代表什么？",
                ],
            )
        if parsed.intent == "explain_result":
            return self._handle_explain_result(
                request, session, parsed, passages, started
            )

        try:
            if parsed.intent == "data_quality":
                return self._handle_data_quality(
                    request, session, parsed, passages, started
                )
            if parsed.intent == "report":
                return self._handle_report(request, session, parsed, passages, started)
            if parsed.intent == "rfm":
                return self._handle_rfm(request, session, parsed, passages, started)
            if parsed.intent == "customer_distribution":
                return self._handle_customer_distribution(
                    request, session, parsed, passages, started
                )
            if parsed.intent == "cancellations":
                return self._handle_cancellations(request, session, parsed, passages, started)
            if parsed.intent == "compare":
                return self._handle_compare(request, session, parsed, passages, started)
            if parsed.intent == "country_compare":
                return self._handle_country_compare(request, session, parsed, passages, started)
            if parsed.intent == "diagnose":
                return self._handle_diagnosis(request, session, parsed, passages, started)
            return self._handle_sales(request, session, parsed, passages, started)
        except (AnalyticsError, ValueError) as exc:
            return self._tool_error(request, session, parsed, passages, started, str(exc))
        except Exception as exc:  # Defensive boundary: never leak stack traces to end users.
            return self._tool_error(
                request,
                session,
                parsed,
                passages,
                started,
                f"分析服务暂时不可用（{type(exc).__name__}）",
            )

    @staticmethod
    def _retrieval_query(parsed: ParsedQuestion) -> str:
        definition_query = parsed.raw
        if any(
            word in parsed.raw.lower()
            for word in ["净销售额", "计入净销售额", "收入", "营业额", "营收", "gmv"]
        ):
            definition_query += " 净销售额 定义 统计范围 有效商品明细 订单号不以C开头 数量大于0 单价大于0"
        if re.search(r"为什么|为啥|原因|理由", parsed.raw) and "取消" in parsed.raw:
            definition_query += " 为什么净销售额默认排除取消订单 销售冲销 撤销 净额口径"
        if any(word in parsed.raw for word in ["取消率", "取消金额", "取消单"]):
            definition_query += " 取消金额与取消率 判定标准"
        if "客单价" in parsed.raw or "有效订单" in parsed.raw:
            definition_query += " 有效订单数与客单价 分母 去重 InvoiceNo"
        if re.search(
            r"rfm|客群|分群|冠军客户|流失预警|沉睡客户|五等分|五分位|"
            r"每一档|每档|同分|并列值|qcut|[RFM]\s*分数|最近购买日|总消费额",
            parsed.raw,
            re.I,
        ):
            definition_query += " RFM 五分位打分 客群规则 输入范围与快照日"
        additions = {
            "out_of_scope": "数据中不存在的字段 库存 利润 成本 拒答边界",
            "metric_definition": definition_query,
            "sales_query": parsed.raw + " 净销售额 统计范围 回答要求 份额",
            "compare": parsed.raw + " 净销售额 增长率 份额 回答要求",
            "cancellations": parsed.raw + " 取消金额 取消率 判定标准 统计范围",
            "rfm": parsed.raw + " RFM 五分位 客群规则 使用边界",
            "report": parsed.raw + " 经营报告组织方式 口径 边界 RFM",
            "diagnose": parsed.raw + " 销售额下降排查顺序 周期对比 取消订单 国家与商品排名",
            "explain_result": parsed.raw + " 数值与引用约束 口径",
            "customer_distribution": parsed.raw + " RFM 输入范围 使用边界 CustomerID 非空",
            "data_quality": parsed.raw + " 重复行 重复订单 订单明细 去重口径 数据质量",
        }
        return additions.get(parsed.intent, parsed.raw)

    @staticmethod
    def _citation(row: RetrievedPassage) -> Citation:
        return Citation(
            id=row.id,
            title=row.title,
            source=row.source,
            anchor=row.anchor,
            score=row.score,
        )

    @staticmethod
    def _source_line(passages: list[RetrievedPassage]) -> str:
        if not passages:
            return ""
        unique = []
        for passage in passages:
            label = passage.source.replace("knowledge_base/", "").replace(".md", "")
            item = f"{label} · {passage.title}"
            if item not in unique:
                unique.append(item)
        return "\n\n依据：" + "；".join(unique)

    def _finish(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        started: float,
        *,
        answer: str,
        mode: str,
        intent: str,
        result_type: str | None,
        result: dict[str, Any] | None,
        passages: list[RetrievedPassage],
        trace: list[ToolTrace] | None = None,
        chart: dict[str, Any] | None = None,
        suggestions: list[str] | None = None,
        mutate_session: bool = True,
    ) -> AgentReply:
        trace = trace or []
        llm_meta: dict[str, Any] = {"used": False, "provider": "local"}
        source_suffix = self._source_line(passages[:3])
        if (
            mutate_session
            and self.refine_enabled
            and self.llm.configured
            and mode in {"grounded", "knowledge"}
            and result is not None
        ):
            llm_started = time.perf_counter()
            draft_answer = answer
            audits: list[dict[str, Any]] = []
            attempts = 0
            prompt_tokens = completion_tokens = total_tokens = 0
            accepted_text: str | None = None
            try:
                first = self.llm.refine_answer_result(
                    request.message,
                    draft_answer,
                    result,
                    [self._citation(p).model_dump() for p in passages[:3]],
                )
                attempts = 1
                prompt_tokens += first.prompt_tokens
                completion_tokens += first.completion_tokens
                total_tokens += first.total_tokens
                first_audit = validate_numeric_consistency(
                    draft_answer, first.text, result
                )
                audits.append(first_audit.to_dict())
                if first_audit.passed:
                    accepted_text = first.text
                else:
                    second = self.llm.refine_answer_result(
                        request.message,
                        draft_answer,
                        result,
                        [self._citation(p).model_dump() for p in passages[:3]],
                        feedback=correction_feedback(first_audit),
                    )
                    attempts = 2
                    prompt_tokens += second.prompt_tokens
                    completion_tokens += second.completion_tokens
                    total_tokens += second.total_tokens
                    second_audit = validate_numeric_consistency(
                        draft_answer, second.text, result
                    )
                    audits.append(second_audit.to_dict())
                    if second_audit.passed:
                        accepted_text = second.text
                duration_ms = round((time.perf_counter() - llm_started) * 1000, 1)
                if accepted_text is None:
                    answer = draft_answer + source_suffix
                    trace.append(
                        ToolTrace(
                            name="numeric_consistency_guard",
                            arguments={"model": self.llm.model, "attempts": attempts},
                            status="error",
                            duration_ms=duration_ms,
                            error="LLM 改写未通过数字一致性校验，已丢弃并回退核验草稿",
                        )
                    )
                    llm_meta = {
                        "used": False,
                        "provider": "local_fallback_numeric_guard",
                        "model": self.llm.model,
                        "attempts": attempts,
                        "numeric_audits": audits,
                        "usage": {
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": completion_tokens,
                            "total_tokens": total_tokens,
                        },
                    }
                else:
                    answer = accepted_text + source_suffix
                    llm_meta = {
                        "used": True,
                        "provider": "openai_compatible",
                        "model": self.llm.model,
                        "attempts": attempts,
                        "retried_for_numeric_consistency": attempts > 1,
                        "numeric_validation": audits[-1],
                        "numeric_audits": audits,
                        "usage": {
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": completion_tokens,
                            "total_tokens": total_tokens,
                        },
                        "duration_ms": duration_ms,
                    }
            except Exception as exc:
                trace.append(
                    ToolTrace(
                        name="llm_refine_answer",
                        arguments={"model": self.llm.model},
                        status="error",
                        duration_ms=0,
                        error=f"{type(exc).__name__}: 已回退到本地模板",
                    )
                )
                answer = draft_answer + source_suffix
                llm_meta = {
                    "used": False,
                    "provider": "local_fallback",
                    "reason": type(exc).__name__,
                    "attempts": attempts,
                    "numeric_audits": audits,
                }
        elif mutate_session:
            answer = answer + source_suffix
        if (
            mutate_session
            and mode == "grounded"
            and result is not None
            and result_type != "explanation"
        ):
            # Keep the complete prior result so method/why follow-ups explain
            # verified evidence instead of silently rerunning a different query.
            session["last_result"] = copy.deepcopy(result)
        if mutate_session:
            self._save_session(request.session_id, session)
        return AgentReply(
            session_id=request.session_id,
            answer=answer,
            mode=mode,
            intent=intent,
            result_type=result_type,
            result=result,
            chart=chart,
            citations=[self._citation(p) for p in passages[:3]],
            trace=trace,
            session=session,
            suggestions=suggestions or [],
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            llm=llm_meta,
            planner=getattr(
                self._local,
                "planning",
                {"source": "rules", "mode": self.planner_mode, "fallback": False},
            ),
        )

    @staticmethod
    def _definition_answer(
        passages: list[RetrievedPassage], include_all_related: bool = False
    ) -> str:
        if not passages:
            return "知识库中暂时没有检索到对应口径。我不能凭模型记忆补充指标定义。"
        primary = passages[0]
        lines = [f"**{primary.title}**", "", primary.content]
        related = passages[1:3] if include_all_related else passages[1:2]
        for passage in related:
            if include_all_related or passage.score >= primary.score * 0.78:
                lines.extend(["", f"**相关规则：{passage.title}**", "", passage.content])
        return "\n".join(lines)

    @staticmethod
    def _refusal_answer(parsed: ParsedQuestion, passages: list[RetrievedPassage]) -> str:
        text = parsed.raw
        if any(word in text for word in ["库存", "存货", "缺货", "在途"]):
            missing = "库存量、在途库存、安全库存和缺货率"
            alternative = "我可以继续帮你查某个月、国家或商品的销售额、取消金额与 RFM 客群。"
        elif any(
            word in text
            for word in ["利润", "毛利", "成本", "净利润", "采购价", "进货价", "赚钱", "赚得", "盈利"]
        ):
            missing = "成本、采购价、费用和利润字段"
            alternative = "现有账本只能计算销售额、取消金额和客户贡献，不能计算毛利或净利润。"
        elif any(word in text for word in ["供应商", "交期", "物流", "配送", "快递"]):
            missing = "供应商、采购交期、物流轨迹和履约时效字段"
            alternative = "我可以查询历史交易中的国家、商品、销售额和取消订单。"
        elif any(
            word in text
            for word in ["预测", "下个月", "下月", "未来", "一定能卖", "保证做到"]
        ):
            missing = "未来需求字段，也没有经过验证的需求预测模型"
            alternative = "我可以做历史趋势和同期对比，但不能承诺下月销量或给出确定性预测。"
        elif any(word.lower() in text.lower() for word in ["广告", "roi", "营销费用", "投放"]):
            missing = "广告曝光、点击、投放费用和归因字段"
            alternative = "现有数据只能观察销售结果，无法判断投放带来的增量或 ROI。"
        elif any(word in text for word in ["投诉", "满意", "退款", "退货"]):
            missing = "独立退款金额、退款原因、退货原因或客户满意度字段"
            alternative = (
                "现有数据只能分析 InvoiceNo 以 C 开头的取消订单金额与数量；"
                "不能把取消单等同于完整退款，也不能推断客户为什么取消或投诉。"
            )
        else:
            missing = "对应指标所需的字段"
            alternative = "请把问题限定在交易金额、订单、国家、商品、取消订单或 RFM 客群范围内。"
        return (
            f"**这个问题超出当前数据范围。**  \n"
            f"UCI Online Retail 原始账本没有{missing}，所以无法可靠计算或判断。{alternative}\n\n"
            "这是数据边界，不是工具调用失败；我不会用主观假设补一个数字。"
        )

    def _tool_error(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
        message: str,
    ) -> AgentReply:
        # Do not mutate data context on a failed query.
        previous = self._session_for(request.session_id)
        previous["turn_count"] = int(previous.get("turn_count", 0)) + 1
        safe_message = message
        if "不在数据覆盖期" in message:
            safe_message += "。请改用数据覆盖期内的日期。"
        answer = (
            f"**这次查询没有执行成功。**  \n原因：{safe_message}\n\n"
            "我没有据此猜测任何数值，也没有改动上一轮有效上下文。"
        )
        return AgentReply(
            session_id=request.session_id,
            answer=answer,
            mode="clarify",
            intent=parsed.intent,
            result_type="tool_error",
            result={"error": safe_message},
            citations=[self._citation(p) for p in passages[:1]],
            trace=[
                ToolTrace(
                    name="analytics",
                    arguments={"intent": parsed.intent},
                    status="error",
                    duration_ms=round((time.perf_counter() - started) * 1000, 2),
                    error=safe_message,
                )
            ],
            session=previous,
            suggestions=["2011 年 10 月英国净销售额是多少？", "数据覆盖哪些日期？"],
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            llm={"used": False, "provider": "local"},
        )

    def _require_period(
        self, request: ChatRequest, session: dict[str, Any], parsed: ParsedQuestion
    ) -> tuple[str, str] | None:
        if parsed.periods:
            return parsed.periods[0]
        if session.get("start_date") and session.get("end_date"):
            return session["start_date"], session["end_date"]
        return None

    def _clarify_period(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        return self._finish(
            request,
            session,
            started,
            answer=(
                "**还需要一个时间范围。**  \n请告诉我月份或起止日期，例如“2011 年 10 月”或"
                "“2011-10-01 至 2011-11-30”。数据覆盖 2010-12-01 至 2011-12-09。"
            ),
            mode="clarify",
            intent=parsed.intent,
            result_type="needs_period",
            result=None,
            passages=passages[:1],
            suggestions=["2011 年 10 月各国家销售额前五名", "生成 2011 年 10 月经营报告"],
        )

    def _handle_explain_result(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        prior = session.get("last_result")
        prior_type = session.get("last_result_type")
        if not prior or prior_type in {
            None, "definition", "guardrail", "tool_error", "needs_period",
        }:
            return self._finish(
                request,
                session,
                started,
                answer=(
                    "**当前没有可解释的上一轮分析结论。**  \n"
                    "请先问一个数据问题，例如“十月哪个国家卖得最好？”，"
                    "然后再问“为什么英国排第一？”或“这个结论是怎么得出来的？”。"
                ),
                mode="clarify",
                intent="explain_result",
                result_type="explanation",
                result={"explanation_type": "no_prior_result"},
                passages=[],
                trace=[],
                suggestions=["十月哪个国家卖得最好？", "十月和十一月哪个卖得多？"],
            )

        lines: list[str] = []
        query = "数值与引用约束 口径"
        if prior_type == "sales_rank":
            definition = prior.get("definition") or {}
            rows = prior.get("rows") or []
            top = rows[0]
            group_label = "国家/地区" if prior.get("group_by") == "country" else "商品"
            scope = f"，范围为 {prior.get('country')}" if prior.get("country") else ""
            lines = [
                "**这是上一轮排名结论的计算逻辑。**",
                f"- 统计周期：{_period_text(prior['start_date'], prior['end_date'])}{scope}。",
                f"- 指标口径：{definition.get('calculation', '净销售额口径')}；单位 {definition.get('unit', 'GBP')}。",
                f"- 聚合方式：先按{group_label}汇总净销售额，再按净销售额从高到低排序。",
                f"- 排序结果：{top['label']} 为 {_money(top['value'])}，是当前纳入比较的 "
                f"{group_label}中最高值，占查询范围总净销售额 {_percent(top.get('share'))}。",
                f"- 份额计算：{top['label']} 净销售额 {_money(top['value'])} ÷ 查询范围总净销售额 "
                f"{_money(prior.get('total_value'))} = {_percent(top.get('share'))}。",
            ]
            if len(rows) > 1:
                lines.append(
                    "- 其他排名："
                    + "；".join(
                        f"{row['rank']}. {row['label']} {_money(row['value'])}"
                        for row in rows[1:4]
                    )
                    + "。"
                )
            query = "净销售额 定义 统计范围 份额 国家与商品排名分析"
        elif prior_type == "sales_total":
            definition = prior.get("definition") or {}
            scope = f"，范围为 {prior['country']}" if prior.get("country") else ""
            lines = [
                "**这是上一轮总额结论的计算逻辑。**",
                f"- 统计周期：{_period_text(prior['start_date'], prior['end_date'])}{scope}。",
                f"- 指标口径：{definition.get('calculation', '净销售额口径')}；单位 {definition.get('unit', 'GBP')}。",
                f"- 净销售额：筛选后的有效销售明细 `revenue` 求和，得到 {_money(prior['value'])}。",
                f"- 有效订单：对非取消有效销售的 `InvoiceNo` 去重计数，得到 {prior['orders']:,} 笔。",
                f"- 客单价：净销售额 {_money(prior['value'])} ÷ 有效订单 {prior['orders']:,} = "
                f"{_money(prior.get('avg_order_value'))} / 单。",
                f"- 可识别客户：对有效销售中 `CustomerID` 非空值去重，得到 {prior.get('customers', 0):,} 人。",
            ]
            query = "净销售额 有效订单数与客单价 统计范围 回答要求"
        elif prior_type == "sales_trend":
            definition = prior.get("definition") or {}
            group_label = "月份" if prior.get("group_by") == "month" else "日期"
            lines = [
                "**这是上一轮趋势结论的计算逻辑。**",
                f"- 统计周期：{_period_text(prior['start_date'], prior['end_date'])}。",
                f"- 口径：{definition.get('calculation', '净销售额口径')}。",
                f"- 先按{group_label}分组，再分别汇总每组的有效销售 `revenue`，最后按时间升序展示。",
            ]
            for row in (prior.get("rows") or [])[:4]:
                lines.append(f"- {row['label']}：{_money(row['value'])}，{row['orders']:,} 笔有效订单。")
            query = "净销售额 统计范围 回答要求"
        elif prior_type == "compare":
            current, previous = prior.get("current") or {}, prior.get("previous") or {}
            lines = [
                "**这是上一轮“哪个卖得多/增长与否”结论的计算逻辑。**",
                f"- 本期：{_period_text(current['start_date'], current['end_date'])}，净销售额 {_money(current['value'])}。",
                f"- 上期：{_period_text(previous['start_date'], previous['end_date'])}，净销售额 {_money(previous['value'])}。",
                f"- 变动额 = 本期 {_money(current['value'])} - 上期 {_money(previous['value'])} = {_money(prior.get('change'))}。",
                f"- 增长率 = 变动额 ÷ 上期 = {_percent(prior.get('growth_rate'), True)}，所以结论为“{prior.get('direction')}”。",
            ]
            query = "净销售额 份额 增长率 统计范围 回答要求"
        elif prior_type == "country_compare":
            winner, runner = prior.get("winner") or {}, prior.get("runner_up") or {}
            lines = [
                "**这是上一轮国家/地区对比结论的计算逻辑。**",
                f"- 统计周期：{_period_text(prior['start_date'], prior['end_date'])}；使用同一周期和同一取消订单口径。",
                f"- 分别计算所选国家的净销售额：{winner['country']} {_money(winner['value'])}，"
                f"{runner['country']} {_money(runner['value'])}。",
                f"- 按净销售额从高到低排序，差额 = {_money(winner['value'])} - {_money(runner['value'])} "
                f"= {_money(prior.get('difference'))}。",
                f"- 因此 {winner['country']} 排名第一，结论为“{winner['country']} 卖得更好”。",
            ]
            query = "净销售额 统计范围 国家与商品排名分析 回答要求"
        elif prior_type == "cancellations":
            definition = prior.get("definition") or {}
            lines = [
                "**这是上一轮取消订单结论的计算逻辑。**",
                f"- 统计周期：{_period_text(prior['start_date'], prior['end_date'])}。",
                f"- 取消判定：{definition.get('calculation', 'InvoiceNo 以 C 开头')}",
                f"- 共识别 {prior.get('cancellation_orders', 0):,} 张取消单，取消金额 {_money(prior.get('total_cancellation_value'))}。",
                f"- 取消率 = 取消金额 ÷（取消金额 + 非取消有效净销售额）= {_percent(prior.get('cancellation_rate'))}。",
            ]
            query = "取消金额与取消率 判定标准 取消订单的口径"
        elif prior_type in {"rfm_overview", "rfm_segment", "customer_distribution"}:
            definition = prior.get("definition") or {}
            method = definition.get("method") or definition.get("calculation") or "RFM 与可识别客户口径"
            lines = [
                "**这是上一轮客户/RFM 结论的计算逻辑。**",
                f"- 方法口径：{method}。",
                f"- 客户总体：{prior.get('population', prior.get('matched_customers', 0)):,} 位可识别客户。",
                "- R/F/M 分别排序后五等分打 1–5 分，再按冠军、忠诚、高潜新客、流失预警、沉睡、一般维系的互斥规则分类。",
            ]
            if prior_type == "customer_distribution":
                lines = [
                    "**这是上一轮客户国家分布结论的计算逻辑。**",
                    f"- 口径：{method}。",
                    "- 对 `customer_rfm` 按国家/地区分组，统计每组客户数，并按客户数从高到低排序。",
                    f"- 客户总体为 {prior.get('population', 0):,} 位可识别客户。",
                ]
            query = "RFM 五分位打分 客群规则 使用边界"
        elif prior_type == "report":
            lines = [
                "**上一轮经营报告不是模型自由生成，而是多工具组合。**",
                "- 先由销售工具计算净销售额、国家 Top 和商品 Top。",
                "- 再由取消订单工具计算取消金额、取消率与分布。",
                "- 然后读取 RFM 客群人数与金额贡献。",
                "- 最后按报告模板组织结论、证据、建议、口径与数据边界；没有成本/库存/利润字段。",
            ]
            query = "经营报告组织方式 口径与边界"
        else:
            lines = [
                "**上一轮结论来自已执行的结构化分析工具。**",
                f"- 上一轮结果类型：{prior_type or '未知'}。",
                "- 金额、排名、份额和增长率来自工具返回结果，不是语言模型估算。",
            ]

        data_passages = self.knowledge.search(query, top_k=2)
        return self._finish(
            request,
            session,
            started,
            answer="\n".join(lines),
            mode="knowledge",
            intent="explain_result",
            result_type="explanation",
            result={
                "explanation_type": prior_type,
                "depends_on": session.get("last_results") or [],
                "verified_facts": prior,
            },
            passages=data_passages,
            trace=[],
            suggestions=["换成上个月再看", "把取消订单也算进去再看"],
        )

    def _handle_sales(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        period = self._require_period(request, session, parsed)
        if not period:
            return self._clarify_period(request, session, parsed, passages, started)
        start, end = period
        country = parsed.country or session.get("country")
        exclude = (
            parsed.exclude_cancellations
            if parsed.exclude_cancellations is not None
            else bool(session.get("exclude_cancellations", True))
        )
        group_by = (
            parsed.group_by
            or (session.get("group_by") if parsed.is_follow_up else None)
            or "total"
        )
        if group_by not in {"total", "country", "product", "month", "day"}:
            group_by = "total"
        top_k = parsed.top_k or (
            session.get("top_k") if parsed.is_follow_up and session.get("top_k") else None
        ) or (5 if group_by in {"country", "product"} else 10)
        trace: list[ToolTrace] = []
        invoke = time.perf_counter()
        if group_by == "total":
            result = sales_total(start, end, country, exclude)
            trace.append(
                ToolTrace(
                    name="query_sales_trend",
                    arguments={
                        "operation": "total",
                        "start_date": start,
                        "end_date": end,
                        "country": country,
                        "exclude_cancellations": exclude,
                    },
                    status="ok",
                    duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                    rows=1,
                )
            )
            answer = self._sales_total_answer(result)
            result_type = "sales_total"
            chart = None
        else:
            result = query_sales_trend(
                start, end, group_by, country, exclude, top_k=top_k
            )
            trace.append(
                ToolTrace(
                    name="query_sales_trend",
                    arguments={
                        "start_date": start,
                        "end_date": end,
                        "group_by": group_by,
                        "country": country,
                        "exclude_cancellations": exclude,
                        "top_k": top_k,
                    },
                    status="ok",
                    duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                    rows=len(result["rows"]),
                )
            )
            answer = self._sales_trend_answer(result)
            result_type = "sales_trend" if group_by in {"month", "day"} else "sales_rank"
            chart = None
            if parsed.wants_chart or group_by == "month":
                chart_started = time.perf_counter()
                chart = generate_chart(
                    start, end, "line" if group_by in {"month", "day"} else "bar",
                    group_by, country, exclude, top_k=top_k,
                )
                trace.append(
                    ToolTrace(
                        name="generate_chart",
                        arguments={"chart_type": "line" if group_by in {"month", "day"} else "bar",
                                   "group_by": group_by},
                        status="ok",
                        duration_ms=round((time.perf_counter() - chart_started) * 1000, 2),
                        rows=len(chart["x"]),
                    )
                )
        if parsed.period_note:
            answer += f"\n\n**时间口径**：{parsed.period_note}。"
        if group_by == "country":
            session["last_results"] = [
                {"label": row["label"], "group_id": row["group_id"], "value": row["value"]}
                for row in result["rows"]
            ]
            session["last_subject"] = result["rows"][0]["country"] if result["rows"] else None
        elif group_by == "product":
            session["last_results"] = [
                {"label": row["label"], "group_id": row["group_id"], "value": row["value"]}
                for row in result["rows"]
            ]
            session["last_subject"] = None
        else:
            session["last_results"] = []
            session["last_subject"] = country
        session.update(
            {
                "current_intent": "sales_query",
                "current_metric": result["metric"],
                "start_date": start,
                "end_date": end,
                "group_by": group_by,
                "country": country,
                "exclude_cancellations": exclude,
                "top_k": top_k if group_by in {"country", "product"} else None,
                "last_result_type": result_type,
            }
        )
        suggestions = self._sales_suggestions(result_type)
        data_passages = self.knowledge.search(
            "净销售额 统计范围 回答要求 份额 取消订单口径", top_k=2
        )
        return self._finish(
            request, session, started, answer=answer, mode="grounded", intent="sales_query",
            result_type=result_type, result=result, passages=data_passages, trace=trace,
            chart=chart, suggestions=suggestions,
        )

    @staticmethod
    def _definition_footer(result: dict[str, Any]) -> str:
        definition = result["definition"]
        return (
            f"\n\n**口径**：{definition['calculation']}。金额单位：{definition['unit']}。"
        )

    def _sales_total_answer(self, result: dict[str, Any]) -> str:
        scope = f"，{result['country']}" if result.get("country") else ""
        return (
            f"**结论**  \n{_period_text(result['start_date'], result['end_date'])}{scope}的"
            f"{result['definition']['label']}为 **{_money(result['value'])}**。\n\n"
            f"- 有效订单：**{result['orders']:,}** 笔\n"
            f"- 客单价：**{_money(result['avg_order_value'])} / 单**\n"
            f"- 可识别客户：**{result['customers']:,}** 人（仅 CustomerID 非空）\n"
            f"- 有效明细：**{result['line_items']:,}** 行"
            + self._definition_footer(result)
        )

    def _sales_trend_answer(self, result: dict[str, Any]) -> str:
        rows = result["rows"]
        if not rows:
            return (
                f"**当前范围没有匹配记录。**  \n{_period_text(result['start_date'], result['end_date'])}"
                f"{('，' + result['country']) if result.get('country') else ''}没有可汇总的有效销售。"
            )
        title = {
            "month": "月度销售趋势",
            "day": "日销售趋势",
            "country": f"国家/地区销售额 Top {result['top_k']}",
            "product": f"商品销售额 Top {result['top_k']}",
        }[result["group_by"]]
        lines = [
            f"**{title}**  \n统计周期：{_period_text(result['start_date'], result['end_date'])}"
            + (f"｜范围：{result['country']}" if result.get("country") else "")
            + f"｜{result['definition']['label']}合计 **{_money(result['total_value'])}**",
            "",
        ]
        for row in rows:
            if result["group_by"] in {"month", "day"}:
                lines.append(f"- **{row['label']}**：{_money(row['value'])}（{row['orders']:,} 单）")
            else:
                lines.append(
                    f"{row['rank']}. **{row['label']}** — {_money(row['value'])}，"
                    f"份额 {_percent(row['share'])}"
                )
        lines.append(self._definition_footer(result))
        return "\n".join(lines)

    def _sales_suggestions(self, result_type: str) -> list[str]:
        if result_type == "sales_rank":
            return ["把取消订单也算进去再看", "第一名的客户主要是哪类？", "换成 2011 年 11 月再看"]
        if result_type == "sales_trend":
            return ["11 月比 10 月增长了吗？", "销售额最高的五个国家是谁？", "生成这个月的经营报告"]
        return ["各国家销售额前五名是谁？", "生成这个月的经营报告", "取消订单最多的国家是哪些？"]

    @staticmethod
    def _previous_period(start_date: str, end_date: str) -> tuple[str, str]:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if start.day == 1 and end.day == calendar.monthrange(end.year, end.month)[1] and (
            start.year, start.month
        ) == (end.year, end.month):
            previous_month_end = start - timedelta(days=1)
            previous_month_start = previous_month_end.replace(day=1)
            return previous_month_start.isoformat(), previous_month_end.isoformat()
        days = (end - start).days + 1
        previous_end = start - timedelta(days=1)
        previous_start = previous_end - timedelta(days=days - 1)
        return previous_start.isoformat(), previous_end.isoformat()

    def _handle_compare(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        if len(parsed.periods) >= 2:
            current, previous = parsed.periods[0], parsed.periods[1]
        else:
            current = parsed.periods[0] if parsed.periods else (
                (session["start_date"], session["end_date"])
                if session.get("start_date") and session.get("end_date")
                else None
            )
            if not current:
                return self._clarify_period(request, session, parsed, passages, started)
            if (
                parsed.is_follow_up
                and session.get("previous_start_date")
                and session.get("previous_end_date")
            ):
                previous = (session["previous_start_date"], session["previous_end_date"])
            else:
                previous = self._previous_period(*current)
        country = parsed.country or session.get("country")
        exclude = (
            parsed.exclude_cancellations
            if parsed.exclude_cancellations is not None
            else bool(session.get("exclude_cancellations", True))
        )
        by = parsed.group_by if parsed.group_by in {"country", "product"} else "country"
        top_k = parsed.top_k or 5
        invoke = time.perf_counter()
        result = compare_periods(
            current[0], current[1], previous[0], previous[1],
            country=country, exclude_cancellations=exclude, by=by, top_k=top_k,
        )
        trace = [
            ToolTrace(
                name="compare_periods",
                arguments={
                    "current_start": current[0], "current_end": current[1],
                    "previous_start": previous[0], "previous_end": previous[1],
                    "country": country, "exclude_cancellations": exclude, "by": by,
                },
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=len(result["drivers"]),
            )
        ]
        cur, prev = result["current"], result["previous"]
        direction = result["direction"]
        lines = [
            f"**结论：{direction}**  \n本期（{_period_text(cur['start_date'], cur['end_date'])}）"
            f"{cur['definition']['label']} **{_money(cur['value'])}**，上期"
            f"（{_period_text(prev['start_date'], prev['end_date'])}）为 **{_money(prev['value'])}**；"
            f"变动 **{_money(result['change'])}**，增长率 **{_percent(result['growth_rate'], True)}**。",
            "",
        ]
        if result["drivers"]:
            lines.append(f"**主要变动（按 {by}）**")
            for row in result["drivers"][:3]:
                lines.append(
                    f"- {row['label']}：{_money(row['previous_value'])} → {_money(row['value'])}，"
                    f"变动 {_money(row['change'])}（{_percent(row['growth_rate'], True)}）"
                )
        lines.append(self._definition_footer(result))
        session.update(
            {
                "current_intent": "compare",
                "current_metric": result["metric"],
                "start_date": cur["start_date"], "end_date": cur["end_date"],
                "previous_start_date": prev["start_date"], "previous_end_date": prev["end_date"],
                "group_by": by, "country": country, "exclude_cancellations": exclude,
                "top_k": top_k, "last_result_type": "compare", "last_results": [],
                "last_subject": country,
            }
        )
        data_passages = self.knowledge.search("净销售额 增长率 份额 统计范围 回答要求", top_k=2)
        return self._finish(
            request, session, started, answer="\n".join(lines), mode="grounded",
            intent="compare", result_type="compare", result=result, passages=data_passages,
            trace=trace, suggestions=["2011 年 11 月销售额最高的五个国家是谁？", "生成 2011 年 11 月经营报告"],
        )

    def _handle_country_compare(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        if not parsed.periods:
            return self._clarify_period(request, session, parsed, passages, started)
        start, end = parsed.periods[0]
        exclude = (
            parsed.exclude_cancellations
            if parsed.exclude_cancellations is not None
            else bool(session.get("exclude_cancellations", True))
        )
        invoke = time.perf_counter()
        result = compare_country_sales(
            start, end, parsed.countries, exclude_cancellations=exclude
        )
        trace = [
            ToolTrace(
                name="query_sales_trend",
                arguments={
                    "operation": "compare_countries",
                    "start_date": start,
                    "end_date": end,
                    "countries": parsed.countries,
                    "exclude_cancellations": exclude,
                },
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=len(result["rows"]),
            )
        ]
        winner, runner_up = result["winner"], result["runner_up"]
        lines = [
            f"**结论：{winner['country']} 卖得更好**  ",
            f"统计周期：{start} 至 {end}。{winner['country']} 净销售额 "
            f"**{_money(winner['value'])}**，{runner_up['country']} 为 "
            f"**{_money(runner_up['value'])}**。",
            "",
            f"- {winner['country']} 比 {runner_up['country']} 多 "
            f"**{_money(result['difference'])}**"
            + (f"，约为对方的 {result['ratio']:.2f} 倍" if result["ratio"] is not None else ""),
            f"- {winner['country']}：{winner['orders']:,} 笔有效订单，"
            f"{winner['customers']:,} 位可识别客户",
            f"- {runner_up['country']}：{runner_up['orders']:,} 笔有效订单，"
            f"{runner_up['customers']:,} 位可识别客户",
            self._definition_footer(result),
        ]
        if parsed.period_note:
            lines.append(f"\n**时间口径**：{parsed.period_note}。")
        session.update(
            {
                "current_intent": "country_compare",
                "current_metric": result["metric"],
                "start_date": start,
                "end_date": end,
                "group_by": "country",
                "country": None,
                "exclude_cancellations": exclude,
                "top_k": len(parsed.countries),
                "last_result_type": "country_compare",
                "last_results": [
                    {"label": row["country"], "group_id": row["country"], "value": row["value"]}
                    for row in result["rows"]
                ],
                "last_subject": winner["country"],
            }
        )
        data_passages = self.knowledge.search(
            "净销售额 统计范围 回答要求 份额 国家 排名", top_k=2
        )
        return self._finish(
            request,
            session,
            started,
            answer="\n".join(lines),
            mode="grounded",
            intent="country_compare",
            result_type="country_compare",
            result=result,
            passages=data_passages,
            trace=trace,
            suggestions=[
                f"上个月 {winner['country']} 卖了多少？",
                f"{winner['country']} 十月份取消金额是多少？",
                "第一名的客户主要是哪类？",
            ],
        )

    def _handle_diagnosis(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        if len(parsed.periods) >= 2:
            current, previous = parsed.periods[0], parsed.periods[1]
        else:
            current = parsed.periods[0] if parsed.periods else (
                (session["start_date"], session["end_date"])
                if session.get("start_date") and session.get("end_date")
                else None
            )
            if not current:
                return self._clarify_period(request, session, parsed, passages, started)
            if (
                parsed.is_follow_up
                and session.get("previous_start_date")
                and session.get("previous_end_date")
            ):
                previous = (session["previous_start_date"], session["previous_end_date"])
            else:
                previous = self._previous_period(*current)

        country = parsed.country or (
            session.get("country") if parsed.is_follow_up else None
        )
        exclude = (
            parsed.exclude_cancellations
            if parsed.exclude_cancellations is not None
            else bool(session.get("exclude_cancellations", True))
        )
        primary_dimension = "product" if country else "country"
        trace: list[ToolTrace] = []

        invoke = time.perf_counter()
        overall = compare_periods(
            current[0],
            current[1],
            previous[0],
            previous[1],
            country=country,
            exclude_cancellations=exclude,
            by=primary_dimension,
            top_k=5,
        )
        trace.append(
            ToolTrace(
                name="compare_periods",
                arguments={
                    "operation": "diagnosis_overall",
                    "current": list(current),
                    "previous": list(previous),
                    "country": country,
                    "by": primary_dimension,
                },
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=len(overall["drivers"]),
            )
        )
        drivers = overall.get("all_drivers") or overall["drivers"]
        if overall["change"] >= 0:
            main_driver = max(drivers, key=lambda row: row["change"]) if drivers else None
        else:
            main_driver = min(drivers, key=lambda row: row["change"]) if drivers else None

        drilldown: dict[str, Any] | None = None
        if country is None and main_driver is not None:
            invoke = time.perf_counter()
            drilldown = compare_periods(
                current[0],
                current[1],
                previous[0],
                previous[1],
                country=main_driver["group_id"],
                exclude_cancellations=exclude,
                by="product",
                top_k=3,
            )
            trace.append(
                ToolTrace(
                    name="compare_periods",
                    arguments={
                        "operation": "diagnosis_product_drilldown",
                        "country": main_driver["group_id"],
                        "current": list(current),
                        "previous": list(previous),
                        "by": "product",
                    },
                    status="ok",
                    duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                    rows=len(drilldown["drivers"]),
                )
            )

        invoke = time.perf_counter()
        cancel_current = analyze_cancellations(
            current[0], current[1], "country", country, top_k=3
        )
        cancel_previous = analyze_cancellations(
            previous[0], previous[1], "country", country, top_k=3
        )
        trace.append(
            ToolTrace(
                name="analyze_cancellations",
                arguments={
                    "operation": "diagnosis_cancellation_delta",
                    "current": list(current),
                    "previous": list(previous),
                    "country": country,
                },
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=2,
            )
        )
        cancellation_delta_pp = round(
            (cancel_current["cancellation_rate"] - cancel_previous["cancellation_rate"]) * 100,
            2,
        )

        cur = overall["current"]
        prev = overall["previous"]
        direction = overall["direction"]
        scope = country or "全店"
        lines = [
            f"**诊断结论**  \n{scope}在 {_period_text(current[0], current[1])} 的净销售额为 "
            f"**{_money(cur['value'])}**，较 {_period_text(previous[0], previous[1])} 的 "
            f"**{_money(prev['value'])}** {direction} **{_money(abs(overall['change']))}**"
            f"（{_percent(overall['growth_rate'], True)}）。",
            "",
            "**证据链：先定位主要驱动，再做下一层拆解**",
        ]
        if main_driver:
            driver_name = "国家/地区" if primary_dimension == "country" else "商品"
            lines.append(
                f"1. **主要{driver_name}驱动：{main_driver['label']}**。"
                f"它从 {_money(main_driver['previous_value'])} 变为 "
                f"{_money(main_driver['value'])}，变动 **{_money(main_driver['change'])}**"
                f"（{_percent(main_driver['growth_rate'], True)}）。"
            )
        if drilldown and drilldown["drivers"]:
            drill_driver = (
                max(drilldown["drivers"], key=lambda row: row["change"])
                if drilldown["change"] >= 0
                else min(drilldown["drivers"], key=lambda row: row["change"])
            )
            lines.append(
                f"2. **对 {main_driver['label']} 下钻到商品：{drill_driver['label']}** "
                f"变动 **{_money(drill_driver['change'])}**，是该市场变动最大的商品。"
            )
        lines.append(
            f"{3 if drilldown else 2}. **取消订单侧观察**：取消金额率从 "
            f"{_percent(cancel_previous['cancellation_rate'])} 变为 "
            f"{_percent(cancel_current['cancellation_rate'])}，变化 "
            f"**{cancellation_delta_pp:+.2f} 个百分点**。"
        )
        lines.extend(
            [
                "",
                "**可以拿去验证的业务假设**",
                "- 优先核对主要驱动国家/商品在同期是否存在断货、价格变化、促销结束或大客户订单波动；当前数据没有这些字段，不能把假设写成事实。",
                "- 对主要驱动市场查看客户明细和订单结构，分辨是少数大单变化还是广泛客户变化。",
                "- 若取消率同时上升，再按主要驱动国家/商品核对高取消订单金额，区分销售下降与冲销增加。",
                "",
                "**边界**：以上是历史数据上的关联与分层拆解，不是因果证明。RFM 只有 2011-12-10 单一时点快照，不能用于本期对过去期间的变化归因。",
                self._definition_footer(overall).strip(),
            ]
        )
        session.update(
            {
                "current_intent": "diagnose",
                "current_metric": overall["metric"],
                "start_date": current[0],
                "end_date": current[1],
                "previous_start_date": previous[0],
                "previous_end_date": previous[1],
                "group_by": primary_dimension,
                "country": country,
                "exclude_cancellations": exclude,
                "last_result_type": "diagnosis",
                "last_results": drivers[:3],
                "last_subject": main_driver["group_id"] if main_driver else country,
            }
        )
        data_passages = self.knowledge.search(
            "销售额下降排查顺序 预测与因果边界 取消金额与取消率", top_k=3
        )
        return self._finish(
            request,
            session,
            started,
            answer="\n".join(lines),
            mode="grounded",
            intent="diagnose",
            result_type="diagnosis",
            result={
                "overall": overall,
                "main_driver": main_driver,
                "drilldown": drilldown,
                "cancellation_current": cancel_current,
                "cancellation_previous": cancel_previous,
                "cancellation_delta_pp": cancellation_delta_pp,
            },
            passages=data_passages,
            trace=trace,
            suggestions=["主要驱动国家的客户主要是哪类？", "主要驱动国家前三大商品是谁？", "这个结论是怎么得出来的？"],
        )

    def _handle_data_quality(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        if parsed.periods:
            start, end = parsed.periods[0]
        else:
            start, end = session.get("start_date"), session.get("end_date")
        country = parsed.country or (
            session.get("country") if parsed.is_follow_up else None
        )
        where = ["1 = 1"]
        params: list[Any] = []
        if start and end:
            where.append("substr(invoice_date, 1, 10) BETWEEN ? AND ?")
            params.extend([start, end])
        if country:
            where.append("country = ?")
            params.append(country)
        clause = " AND ".join(where)
        invoke = time.perf_counter()
        with read_connection() as conn:
            potential_duplicate_sale = (
                "is_duplicate_surplus = 1 AND quantity > 0 AND unit_price > 0 "
                "AND upper(invoice_no) NOT LIKE 'C%'"
            )
            row = dict(
                conn.execute(
                    f"""
                    SELECT COALESCE(SUM(CASE WHEN is_valid_sale = 1 THEN 1 ELSE 0 END), 0) AS valid_lines,
                           COUNT(DISTINCT CASE WHEN is_valid_sale = 1 THEN invoice_no END) AS distinct_orders,
                           COALESCE(SUM(CASE WHEN {potential_duplicate_sale} THEN 1 ELSE 0 END), 0) AS surplus_rows,
                           COUNT(DISTINCT CASE WHEN {potential_duplicate_sale} THEN invoice_no END) AS affected_invoices,
                           COALESCE(SUM(CASE WHEN {potential_duplicate_sale} THEN revenue ELSE 0 END), 0) AS surplus_revenue,
                           COALESCE(SUM(CASE WHEN is_valid_sale = 1 THEN revenue ELSE 0 END), 0) AS current_net
                    FROM sales
                    WHERE {clause}
                    """,
                    params,
                ).fetchone()
            )
        duration = round((time.perf_counter() - invoke) * 1000, 2)
        surplus_rows = int(row["surplus_rows"] or 0)
        affected = int(row["affected_invoices"] or 0)
        surplus_revenue = round(float(row["surplus_revenue"] or 0), 2)
        current_net = round(float(row["current_net"] or 0), 2)
        deduplicated_net = current_net
        included_net = round(current_net + surplus_revenue, 2)
        valid_lines = int(row["valid_lines"] or 0)
        distinct_orders = int(row["distinct_orders"] or 0)
        scope = _period_text(start, end) if start and end else "全周期"
        if country:
            scope += f"，{country}"
        lines = [
            "**结论：没有计入。当前净销售额已排除‘八个字段完全相同的后续重复行’，"
            "只保留重复组第一次出现的记录；同一订单里的多条不同商品明细仍分别计入销售额，"
            "订单数只按 InvoiceNo 去重一次。**",
            "",
            f"- 对账范围：{scope}。",
            f"- 当前净销售额：**{_money(current_net)}**，不包含完全重复后续行。",
            f"- 完全重复后续行：**{surplus_rows:,} 行**，涉及 **{affected:,} 张订单**；"
            f"这些行本可构成 **{_money(surplus_revenue)}** 的销售额，但按当前政策被排除；"
            f"若错误计入，净销售额会是 **{_money(included_net)}**。",
            f"- 多商品订单明细：当前范围共有 **{valid_lines:,} 条有效明细**、"
            f"**{distinct_orders:,} 张有效订单**；一张订单多条商品是正常业务明细，"
            "不是整行重复，销售额应按明细累加。",
            "",
            "**口径提示**：当前 `sales.is_valid_sale` 同时要求非取消、数量>0、单价>0、"
            "且 `is_duplicate_surplus=0`；取消订单指标也排除重复后续行。该规则与旧 K-Means/Ward "
            "客户 RFM 的重复行政策一致，当前净销售额与客户级 Monetary 不再存在这一政策差异。",
        ]
        session.update(
            {
                "last_result_type": "data_quality_duplicates",
                "last_results": [
                    {
                        "label": "完全重复后续行",
                        "group_id": "duplicate_surplus",
                        "value": surplus_revenue,
                    }
                ],
            }
        )
        audit_passages = self.knowledge.search(
            "重复行 重复订单 同一订单多条商品 去重口径 数据质量", top_k=3
        )
        return self._finish(
            request,
            session,
            started,
            answer="\n".join(lines),
            mode="grounded",
            intent="data_quality",
            result_type="data_quality_duplicates",
            result={
                "scope": {"start_date": start, "end_date": end, "country": country},
                "current_net_sales": current_net,
                "duplicate_surplus_rows": surplus_rows,
                "affected_invoices": affected,
                "duplicate_surplus_revenue": surplus_revenue,
                "net_sales_if_dedup": deduplicated_net,
                "net_sales_if_duplicates_included": included_net,
                "valid_lines": valid_lines,
                "distinct_orders": distinct_orders,
            },
            passages=audit_passages,
            trace=[
                ToolTrace(
                    name="audit_duplicate_rows",
                    arguments={"start_date": start, "end_date": end, "country": country},
                    status="ok",
                    duration_ms=duration,
                    rows=1,
                )
            ],
            suggestions=["那排除重复行后是多少？", "这个口径会影响 RFM 吗？", "销售额口径具体是什么？"],
        )

    def _handle_cancellations(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        period = self._require_period(request, session, parsed)
        if not period:
            return self._clarify_period(request, session, parsed, passages, started)
        start, end = period
        country = parsed.country or (session.get("country") if parsed.is_follow_up else None)
        group_by = parsed.group_by or "country"
        top_k = parsed.top_k or 5
        invoke = time.perf_counter()
        result = analyze_cancellations(start, end, group_by, country, top_k)
        trace = [
            ToolTrace(
                name="analyze_cancellations",
                arguments={"start_date": start, "end_date": end, "group_by": group_by,
                           "country": country, "top_k": top_k},
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=len(result["rows"]),
            )
        ]
        scope = f"，{country}" if country else ""
        lines = [
            f"**结论**  \n{_period_text(start, end)}{scope}的取消金额为 "
            f"**{_money(result['total_cancellation_value'])}**，取消金额率 "
            f"**{_percent(result['cancellation_rate'])}**；共 {result['cancellation_orders']:,} 张取消单、"
            f"{result['cancelled_units']:,} 件取消商品。",
            "",
            f"**取消金额最高的 {len(result['rows'])} 个{'国家/地区' if group_by == 'country' else '商品'}**",
        ]
        for row in result["rows"]:
            lines.append(
                f"{row['rank']}. **{row['label']}** — {_money(row['cancellation_value'])}，"
                f"{row['cancellation_orders']:,} 张取消单"
            )
        lines.append(
            f"\n**口径**：{result['definition']['calculation']} 金额单位：GBP。"
        )
        session.update(
            {
                "current_intent": "cancellations",
                "current_metric": "cancellation_value_gbp",
                "start_date": start, "end_date": end, "group_by": group_by,
                "country": country, "top_k": top_k, "last_result_type": "cancellations",
                "last_results": [
                    {"label": row["label"], "group_id": row["group_id"],
                     "value": row["cancellation_value"]}
                    for row in result["rows"]
                ],
                "last_subject": result["rows"][0]["country"] if group_by == "country" and result["rows"] else country,
            }
        )
        data_passages = self.knowledge.search("取消金额 取消率 判定标准 统计范围 回答要求", top_k=2)
        return self._finish(
            request, session, started, answer="\n".join(lines), mode="grounded",
            intent="cancellations", result_type="cancellations", result=result,
            passages=data_passages, trace=trace,
            suggestions=["第一名的客户主要是哪类？", "2011 年 11 月取消金额是多少？", "生成这个月的经营报告"],
        )

    def _handle_rfm(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        country = parsed.country
        if parsed.referential_country and not country:
            country = session.get("last_subject")
            if not country and session.get("last_results"):
                country = session["last_results"][0].get("group_id")
        segment = parsed.segment
        model = parsed.rfm_model or "rules"
        top_k = parsed.top_k or 5
        invoke = time.perf_counter()
        result = run_rfm(segment=segment, country=country, top_k=top_k, model=model)
        trace = [
            ToolTrace(
                name="run_rfm_segmentation",
                arguments={"segment": segment, "country": country, "top_k": top_k, "model": model},
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=len(result["top_customers"]),
            )
        ]
        scope = f"{country}的" if country else "全店"
        lines: list[str] = []
        if model in {"kmeans", "ward"}:
            lines.extend(
                [
                    f"**分群模型**：{result['segmentation_model_label']}。"
                    "这是旧项目冻结模型的客群标签，不是本次重新训练。",
                    "",
                ]
            )
        if segment:
            lines.append(
                f"**结论**  \n{scope}**{segment}**共有 **{result['matched_customers']:,} 人**，"
                f"占全部可识别客户 {_percent(result['matched_share'])}，历史贡献 "
                f"**{_money(result['matched_monetary'])}**。\n\n"
                f"- 平均最近购买间隔：{result['average']['recency_days']:.1f} 天\n"
                f"- 平均有效订单数：{result['average']['frequency']:.1f} 单\n"
                f"- 平均 R/F/M 得分：{result['average']['r_score']:.2f} / "
                f"{result['average']['f_score']:.2f} / {result['average']['m_score']:.2f}"
            )
            if result["top_customers"]:
                lines.extend(["", f"**{scope}该客群金额 Top {len(result['top_customers'])} 客户**"])
                for index, customer in enumerate(result["top_customers"][:5], start=1):
                    lines.append(
                        f"{index}. 客户 {customer['customer_id']} — {_money(customer['monetary'])}，"
                        f"R/F/M={customer['r_score']}/{customer['f_score']}/{customer['m_score']}"
                    )
        else:
            if not result["segments"]:
                answer = f"当前范围内没有可识别的 RFM 客户。{scope}可能缺少 CustomerID。"
            else:
                top = result["segments"][0]
                lines.append(
                    f"**结论**  \n{scope}可识别客户共 **{result['matched_customers']:,} 人**。"
                    f"按历史消费金额，贡献最高的是 **{top['segment']}**："
                    f"{top['customers']:,} 人（{_percent(top['customer_share'])}），贡献 "
                    f"**{_money(top['monetary'])}**，占可识别客户金额的 "
                    f"**{_percent(top['monetary_share'])}**。\n\n**客群金额贡献**"
                )
                for index, row in enumerate(result["segments"], start=1):
                    lines.append(
                        f"{index}. **{row['segment']}** — {row['customers']:,} 人，"
                        f"{_money(row['monetary'])}（{_percent(row['monetary_share'])}）"
                    )
            if not lines:
                lines.append(f"**当前范围没有匹配的 RFM 客户。**  \n{scope}暂时查不到可识别客户。")
        lines.append(
            f"\n**口径**：{result['definition']['method']}。RFM 快照日为 "
            f"{result['snapshot_date']}；仅覆盖 CustomerID 非空客户，金额与全店净销售额不可直接对账。"
        )
        session.update(
            {
                "current_intent": "rfm", "current_metric": "rfm_segmentation",
                "group_by": "segment" if not segment else None, "country": country,
                "last_result_type": "rfm_segment" if segment else "rfm_overview",
                "last_results": [
                    {"label": row["segment"], "group_id": row["segment"], "value": row["monetary"]}
                    for row in result["segments"]
                ],
                "last_subject": country,
            }
        )
        data_passages = self.knowledge.search(
            "旧 K-Means Ward 聚类成果接入" if model in {"kmeans", "ward"} else "RFM 五分位打分 客群规则 使用边界",
            top_k=2,
        )
        return self._finish(
            request, session, started, answer="\n".join(lines), mode="grounded", intent="rfm",
            result_type="rfm_segment" if segment else "rfm_overview", result=result,
            passages=data_passages, trace=trace,
            suggestions=["哪些客群贡献的金额最多？", "英国客户主要是哪几类？", "取消订单最多的国家是哪些？"],
        )

    def _handle_customer_distribution(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        top_k = parsed.top_k or 10
        invoke = time.perf_counter()
        result = customer_country_distribution(top_k=top_k)
        trace = [
            ToolTrace(
                name="run_rfm_segmentation",
                arguments={"operation": "country_distribution", "top_k": top_k},
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=len(result["rows"]),
            )
        ]
        lines = [
            f"**结论**  \n按有效销售中 CustomerID 非空、可进入 RFM 建模的客户口径，"
            f"共有 **{result['population']:,} 位可识别客户**。客户数最多的 "
            f"{len(result['rows'])} 个国家/地区如下：",
            "",
        ]
        for row in result["rows"]:
            lines.append(
                f"{row['rank']}. **{row['country']}** — {row['customers']:,} 人，"
                f"占可识别客户 {row['share'] * 100:.1f}%"
            )
        lines.extend(
            [
                "",
                f"**口径**：{result['definition']['calculation']}。"
                f"RFM 快照日为 {result['snapshot_date']}。",
                "CustomerID 缺失的交易无法归属到具体客户，因此不计入该分布。",
            ]
        )
        session.update(
            {
                "current_intent": "customer_distribution",
                "current_metric": "identifiable_customer_count",
                "start_date": None,
                "end_date": None,
                "group_by": "country",
                "country": None,
                "top_k": top_k,
                "last_result_type": "customer_distribution",
                "last_results": [
                    {"label": row["country"], "group_id": row["country"], "value": row["customers"]}
                    for row in result["rows"]
                ],
                "last_subject": result["rows"][0]["country"] if result["rows"] else None,
            }
        )
        data_passages = self.knowledge.search("RFM 输入范围 使用边界 仅 CustomerID 非空", top_k=2)
        return self._finish(
            request,
            session,
            started,
            answer="\n".join(lines),
            mode="grounded",
            intent="customer_distribution",
            result_type="customer_distribution",
            result=result,
            passages=data_passages,
            trace=trace,
            suggestions=["英国客户主要是哪几类？", "哪些客群贡献的金额最多？", "第一名的客户主要是哪类？"],
        )

    def _handle_report(
        self,
        request: ChatRequest,
        session: dict[str, Any],
        parsed: ParsedQuestion,
        passages: list[RetrievedPassage],
        started: float,
    ) -> AgentReply:
        period = self._require_period(request, session, parsed)
        if not period:
            return self._clarify_period(request, session, parsed, passages, started)
        start, end = period
        country = parsed.country or session.get("country")
        label = "经营周报" if "周报" in parsed.raw else ("经营月报" if "月报" in parsed.raw or (
            date.fromisoformat(start).day == 1 and (date.fromisoformat(end) - date.fromisoformat(start)).days >= 26
        ) else "经营分析报告")
        title = f"{start} 至 {end} {label}" + (f"｜{country}" if country else "")
        invoke = time.perf_counter()
        result = compose_report(start, end, country=country, title=title)
        trace = [
            ToolTrace(
                name="compose_weekly_report",
                arguments={"start_date": start, "end_date": end, "country": country, "title": title},
                status="ok",
                duration_ms=round((time.perf_counter() - invoke) * 1000, 2),
                rows=1,
            )
        ]
        session.update(
            {
                "current_intent": "report", "current_metric": "operating_report",
                "start_date": start, "end_date": end, "country": country,
                "exclude_cancellations": True, "group_by": "report",
                "last_result_type": "report", "last_results": [], "last_subject": country,
            }
        )
        data_passages = self.knowledge.search("经营报告组织方式 净销售额 回答要求 边界", top_k=2)
        return self._finish(
            request, session, started, answer=result["markdown"], mode="grounded",
            intent="report", result_type="report", result=result, passages=data_passages,
            trace=trace, suggestions=["把取消订单也算进去再看 10 月国家排名", "英国客户主要是哪几类？", "11 月比 10 月增长了吗？"],
        )

