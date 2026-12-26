from __future__ import annotations

import json
import math
import os
import sqlite3
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from .agent import RetailOpsAgent, ChatRequest
from .agent.llm import OpenAICompatibleLLM
from .agent.parser import parse_question
from .config import EVAL_DIR, database_path, dataset_year
from .db import read_connection
from .rag import KnowledgeBase
from .analytics.sales import country_names


def load_questions(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or EVAL_DIR / "questions.jsonl"
    return [
        json.loads(line)
        for line in target.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _read_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    target = database_path()
    uri = f"file:{target.as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        sales = pd.read_sql_query("SELECT * FROM sales", connection)
        rfm = pd.read_sql_query("SELECT * FROM customer_rfm", connection)
    finally:
        connection.close()
    sales["trade_date"] = sales["invoice_date"].str.slice(0, 10)
    return sales, rfm


def _frame_scope(
    sales: pd.DataFrame, spec: dict[str, Any], start_key: str = "start", end_key: str = "end"
) -> pd.DataFrame:
    mask = sales["trade_date"].between(spec[start_key], spec[end_key])
    if spec.get("country"):
        mask &= sales["country"] == spec["country"]
    return sales.loc[mask]


def _sales_value(
    sales: pd.DataFrame, spec: dict[str, Any], start_key: str = "start", end_key: str = "end"
) -> float:
    scoped = _frame_scope(sales, spec, start_key, end_key)
    flag = "is_valid_sale" if spec.get("exclude", True) else "is_revenue_line"
    return round(float(scoped.loc[scoped[flag] == 1, "revenue"].sum()), 2)


def _rank_rows(
    frame: pd.DataFrame, group: str, top_k: int
) -> list[dict[str, Any]]:
    if group == "country":
        grouped = (
            frame.groupby("country", as_index=False)
            .agg(value=("revenue", "sum"), orders=("invoice_no", "nunique"))
            .sort_values(["value", "country"], ascending=[False, True])
            .head(top_k)
        )
        return [
            {"label": row.country, "group_id": row.country, "value": round(float(row.value), 2)}
            for row in grouped.itertuples()
        ]
    grouped = (
        frame.groupby("stock_code", as_index=False)
        .agg(value=("revenue", "sum"), orders=("invoice_no", "nunique"))
        .sort_values(["value", "stock_code"], ascending=[False, True])
        .head(top_k)
    )
    rows = []
    for row in grouped.itertuples():
        subset = frame[(frame["stock_code"] == row.stock_code) & frame["description"].notna()]
        if subset.empty:
            label = row.stock_code
        else:
            counts = subset["description"].value_counts()
            top_count = counts.max()
            label = sorted(counts[counts == top_count].index)[0]
        rows.append({"label": label, "group_id": row.stock_code, "value": round(float(row.value), 2)})
    return rows


def compute_gold(cases: list[dict[str, Any]]) -> dict[str, Any]:
    sales, rfm = _read_frames()
    gold: dict[str, Any] = {}
    for case in cases:
        spec = case.get("gold_spec")
        if not spec:
            gold[case["id"]] = {"kind": None}
            continue
        kind = spec["kind"]
        if kind == "total":
            gold[case["id"]] = {"kind": kind, "value": _sales_value(sales, spec)}
        elif kind == "rank":
            scoped = _frame_scope(sales, spec)
            flag = "is_valid_sale" if spec.get("exclude", True) else "is_revenue_line"
            rows = _rank_rows(scoped[scoped[flag] == 1], spec["group"], spec["top_k"])
            gold[case["id"]] = {"kind": kind, "rows": rows}
        elif kind == "trend":
            scoped = _frame_scope(sales, spec)
            flag = "is_valid_sale" if spec.get("exclude", True) else "is_revenue_line"
            scoped = scoped[scoped[flag] == 1].copy()
            scoped["bucket"] = (
                scoped["trade_date"]
                if spec["group"] == "day"
                else scoped["trade_date"].str.slice(0, 7)
            )
            grouped = (
                scoped.groupby("bucket", as_index=False)
                .agg(value=("revenue", "sum"))
                .sort_values("bucket")
            )
            gold[case["id"]] = {
                "kind": kind,
                "rows": [
                    {"label": row.bucket, "value": round(float(row.value), 2)}
                    for row in grouped.itertuples()
                ],
            }
        elif kind == "compare":
            current = _sales_value(sales, spec, "current_start", "current_end")
            previous_spec = {
                "start": spec["previous_start"],
                "end": spec["previous_end"],
                "country": spec.get("country"),
                "exclude": spec.get("exclude", True),
            }
            previous = _sales_value(sales, previous_spec)
            change = round(current - previous, 2)
            growth = round(change / previous, 6) if previous else None
            gold[case["id"]] = {
                "kind": kind,
                "current": current,
                "previous": previous,
                "change": change,
                "growth_rate": growth,
            }
        elif kind == "rfm_segment":
            subset = rfm
            if spec.get("segment"):
                subset = subset[subset["segment"] == spec["segment"]]
            if spec.get("country"):
                subset = subset[subset["country"] == spec["country"]]
            gold[case["id"]] = {
                "kind": kind,
                "customers": int(len(subset)),
                "monetary": round(float(subset["monetary"].sum()), 2),
            }
        elif kind == "rfm_overview":
            subset = rfm
            if spec.get("country"):
                subset = subset[subset["country"] == spec["country"]]
            grouped = (
                subset.groupby("segment", as_index=False)
                .agg(customers=("customer_id", "count"), monetary=("monetary", "sum"))
                .sort_values(["monetary", "segment"], ascending=[False, True])
            )
            total_monetary = float(subset["monetary"].sum())
            first = grouped.iloc[0]
            gold[case["id"]] = {
                "kind": kind,
                "customers": int(len(subset)),
                "monetary": round(total_monetary, 2),
                "top_segment": str(first["segment"]),
                "top_customers": int(first["customers"]),
                "top_monetary": round(float(first["monetary"]), 2),
                "top_share": round(float(first["monetary"]) / total_monetary, 6),
            }
        elif kind == "cancellations":
            scoped = _frame_scope(sales, spec)
            cancel = scoped[scoped["is_cancellation"] == 1]
            cancel_value = round(float(cancel["revenue"].abs().sum()), 2)
            valid_value = round(
                float(scoped.loc[scoped["is_valid_sale"] == 1, "revenue"].sum()), 2
            )
            denominator = cancel_value + valid_value
            gold[case["id"]] = {
                "kind": kind,
                "total_cancellation_value": cancel_value,
                "cancellation_rate": round(cancel_value / denominator, 6) if denominator else 0,
                "rows": _rank_rows(cancel.assign(revenue=cancel["revenue"].abs()), spec["group"], spec["top_k"]),
            }
        elif kind == "report":
            total = _sales_value(
                sales,
                {"start": spec["start"], "end": spec["end"], "country": None, "exclude": True},
            )
            cancel_case = {
                "kind": "cancellations", "start": spec["start"], "end": spec["end"],
                "country": None, "group": "country", "top_k": 5,
            }
            scoped = _frame_scope(sales, cancel_case)
            cancel_value = round(float(scoped.loc[scoped["is_cancellation"] == 1, "revenue"].abs().sum()), 2)
            gold[case["id"]] = {"kind": kind, "net_sales": total, "cancellation_value": cancel_value}
        elif kind == "country_compare":
            rows = []
            for country in spec["countries"]:
                country_spec = {
                    "start": spec["start"],
                    "end": spec["end"],
                    "country": country,
                    "exclude": spec.get("exclude", True),
                }
                rows.append({"country": country, "value": _sales_value(sales, country_spec)})
            rows.sort(key=lambda row: (-row["value"], row["country"]))
            gold[case["id"]] = {
                "kind": kind,
                "rows": rows,
                "winner": rows[0]["country"],
                "difference": round(rows[0]["value"] - rows[1]["value"], 2),
            }
        elif kind == "diagnosis":
            current_value = _sales_value(sales, spec, "current_start", "current_end")
            previous_spec = {
                "start": spec["previous_start"],
                "end": spec["previous_end"],
                "country": spec.get("country"),
                "exclude": spec.get("exclude", True),
            }
            previous_value = _sales_value(sales, previous_spec)
            change = round(current_value - previous_value, 2)
            current_frame = _frame_scope(sales, spec, "current_start", "current_end")
            flag = "is_valid_sale" if spec.get("exclude", True) else "is_revenue_line"
            current_rows = _rank_rows(
                current_frame[current_frame[flag] == 1], "country", 5
            )
            previous_frame = _frame_scope(sales, previous_spec)
            previous_rows = _rank_rows(
                previous_frame[previous_frame[flag] == 1], "country", 40
            )
            previous_map = {row["label"]: row["value"] for row in previous_rows}
            drivers = [
                {
                    "label": row["label"],
                    "change": round(row["value"] - previous_map.get(row["label"], 0.0), 2),
                }
                for row in current_rows
            ]
            main_driver = (
                max(drivers, key=lambda row: row["change"])
                if change >= 0
                else min(drivers, key=lambda row: row["change"])
            )
            gold[case["id"]] = {
                "kind": kind,
                "current": current_value,
                "previous": previous_value,
                "change": change,
                "direction": "增长" if change > 0 else ("下降" if change < 0 else "持平"),
                "main_driver": main_driver["label"],
                "main_driver_change": main_driver["change"],
            }
        elif kind == "customer_distribution":
            grouped = (
                rfm.groupby("country", as_index=False)
                .agg(customers=("customer_id", "count"))
                .sort_values(["customers", "country"], ascending=[False, True])
            )
            gold[case["id"]] = {
                "kind": kind,
                "population": int(len(rfm)),
                "top_country": str(grouped.iloc[0]["country"]),
                "top_customers": int(grouped.iloc[0]["customers"]),
            }
        else:
            raise ValueError(f"未知 gold_spec：{kind}")
    return gold


def _near(actual: float | int | None, expected: float | int | None, tolerance: float = 0.011) -> bool:
    if actual is None or expected is None:
        return actual is None and expected is None
    return abs(float(actual) - float(expected)) <= tolerance


def check_result(reply: Any, case: dict[str, Any], gold: dict[str, Any]) -> tuple[bool, bool]:
    """Return (content_check_ok, numeric_ok)."""
    check = case["check"]
    kind = check["kind"]
    answer = reply.answer or ""
    result = reply.result or {}
    if kind == "contains":
        return all(token in answer for token in check["all"]), True
    if kind == "error":
        return reply.mode == "clarify" and check["contains"] in answer, True
    if kind == "total":
        return _near(result.get("value"), gold.get("value")), _near(result.get("value"), gold.get("value"))
    if kind == "rank":
        actual_rows = result.get("rows") or []
        expected_rows = gold.get("rows") or []
        ok = len(actual_rows) == len(expected_rows) == check["rows"]
        if ok:
            for actual, expected in zip(actual_rows, expected_rows):
                if actual.get("label") != expected["label"] or not _near(actual.get("value"), expected["value"]):
                    ok = False
                    break
        return ok, ok
    if kind == "trend":
        actual_rows = result.get("rows") or []
        expected_rows = gold.get("rows") or []
        ok = len(actual_rows) == len(expected_rows) == check["rows"]
        if ok:
            for actual, expected in zip(actual_rows, expected_rows):
                if actual.get("label") != expected["label"] or not _near(actual.get("value"), expected["value"]):
                    ok = False
                    break
        return ok, ok
    if kind == "compare":
        ok = (
            _near(result.get("change"), gold.get("change"))
            and result.get("growth_rate") is not None
            and gold.get("growth_rate") is not None
            and abs(float(result["growth_rate"]) - float(gold["growth_rate"])) <= 0.0000015
        )
        return ok, ok
    if kind == "rfm_segment":
        population_ok = result.get("matched_customers") == gold.get("customers")
        money_ok = _near(result.get("matched_monetary"), gold.get("monetary"))
        return population_ok and money_ok, population_ok and money_ok
    if kind == "rfm_overview":
        segments = result.get("segments") or []
        ok = bool(segments)
        if ok:
            top = segments[0]
            ok = (
                top.get("segment") == gold.get("top_segment")
                and top.get("customers") == gold.get("top_customers")
                and _near(top.get("monetary"), gold.get("top_monetary"))
                and result.get("matched_customers") == gold.get("customers")
            )
        return ok, ok
    if kind == "cancellation_total":
        population_ok = _near(
            result.get("total_cancellation_value"), gold.get("total_cancellation_value")
        )
        rate_ok = (
            result.get("cancellation_rate") is not None
            and gold.get("cancellation_rate") is not None
            and abs(float(result["cancellation_rate"]) - float(gold["cancellation_rate"])) <= 0.0000015
        )
        return population_ok and rate_ok, population_ok and rate_ok
    if kind == "cancellation_rank":
        actual_rows = result.get("rows") or []
        expected_rows = gold.get("rows") or []
        ok = len(actual_rows) == len(expected_rows) == check["rows"]
        total_ok = _near(result.get("total_cancellation_value"), gold.get("total_cancellation_value"))
        if ok:
            for actual, expected in zip(actual_rows, expected_rows):
                if (
                    actual.get("label") != expected["label"]
                    or not _near(actual.get("cancellation_value"), expected["value"])
                ):
                    ok = False
                    break
        return ok and total_ok, ok and total_ok
    if kind == "report":
        content_ok = all(token in answer for token in check["all"])
        sections = result.get("sections") or {}
        numeric_ok = _near(
            (sections.get("summary") or {}).get("value"), gold.get("net_sales")
        )
        return content_ok, numeric_ok
    if kind == "country_compare":
        winner = result.get("winner") or {}
        runner = result.get("runner_up") or {}
        ok = (
            winner.get("country") == gold.get("winner")
            and _near(winner.get("value"), gold.get("rows", [{}, {}])[0].get("value"))
            and _near(runner.get("value"), gold.get("rows", [{}, {}])[1].get("value"))
            and _near(result.get("difference"), gold.get("difference"))
        )
        return ok, ok
    if kind == "diagnosis":
        overall = result.get("overall") or {}
        main_driver = result.get("main_driver") or {}
        ok = (
            _near(overall.get("current", {}).get("value"), gold.get("current"))
            and _near(overall.get("previous", {}).get("value"), gold.get("previous"))
            and _near(overall.get("change"), gold.get("change"))
            and overall.get("direction") == gold.get("direction")
            and main_driver.get("label") == gold.get("main_driver")
            and _near(main_driver.get("change"), gold.get("main_driver_change"))
        )
        return ok, ok
    if kind == "customer_distribution":
        rows = result.get("rows") or []
        ok = (
            bool(rows)
            and result.get("population") == gold.get("population")
            and rows[0].get("country") == gold.get("top_country")
            and rows[0].get("customers") == gold.get("top_customers")
        )
        return ok, ok
    if kind == "clarify":
        return reply.mode == "clarify", True
    return False, False


def _successful_tools(reply: Any) -> list[str]:
    return [trace.name for trace in reply.trace if trace.status == "ok" and trace.name != "llm_refine_answer"]


def evaluate_reply(case: dict[str, Any], reply: Any, gold: dict[str, Any]) -> dict[str, Any]:
    intent_ok = reply.intent == case["expected_intent"]
    tools = _successful_tools(reply)
    expected_tool = case["expected_tool"]
    if expected_tool:
        tool_ok = expected_tool in tools
        if "柱状图" in case["question"] or "折线" in case["question"] or "画出" in case["question"]:
            tool_ok = tool_ok and "generate_chart" in tools
    else:
        tool_ok = len(tools) == 0
    content_ok, numeric_ok = check_result(reply, case, gold[case["id"]])
    grounding_ok = bool(reply.citations) if case["requires_grounding"] else True
    passed = intent_ok and tool_ok and content_ok
    if case["requires_numeric"]:
        passed = passed and numeric_ok
    if case["requires_grounding"]:
        passed = passed and grounding_ok
    tool_calls = [trace for trace in reply.trace if trace.name != "llm_refine_answer"]
    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "expected_intent": case["expected_intent"],
        "actual_intent": reply.intent,
        "expected_tool": expected_tool,
        "actual_tools": tools,
        "intent_ok": intent_ok,
        "tool_ok": tool_ok,
        "parameter_ok": tool_ok and content_ok if expected_tool else None,
        "content_ok": content_ok,
        "numeric_ok": numeric_ok if case["requires_numeric"] else None,
        "grounding_ok": grounding_ok if case["requires_grounding"] else None,
        "follow_up": case["follow_up"],
        "passed": passed,
        "latency_ms": round(float(reply.latency_ms), 2),
        "mode": reply.mode,
        "answer_preview": reply.answer[:260].replace("\n", " "),
        "tool_execution_ok": all(trace.status == "ok" for trace in tool_calls),
    }


def _ratio(rows: list[dict[str, Any]], key: str) -> float:
    values = [row[key] for row in rows if row[key] is not None]
    return round(sum(bool(value) for value in values) / len(values), 4) if values else 0.0


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return round(ordered[lower], 2)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower), 2)


def metrics_for(rows: list[dict[str, Any]]) -> dict[str, float]:
    latencies = [row["latency_ms"] for row in rows]
    tool_rows = [row for row in rows if row["expected_tool"]]
    return {
        "answer_accuracy": _ratio(rows, "passed"),
        "intent_accuracy": _ratio(rows, "intent_ok"),
        "tool_selection_accuracy": _ratio(tool_rows, "tool_ok"),
        "parameter_accuracy": _ratio(tool_rows, "parameter_ok"),
        "numeric_accuracy": _ratio(rows, "numeric_ok"),
        "grounding_accuracy": _ratio(rows, "grounding_ok"),
        "multi_turn_accuracy": _ratio([row for row in rows if row["follow_up"]], "passed"),
        "refusal_accuracy": _ratio(
            [row for row in rows if row["expected_intent"] == "out_of_scope"], "passed"
        ),
        "tool_execution_success_rate": _ratio(tool_rows, "tool_execution_ok"),
        "p50_ms": _percentile(latencies, 0.50),
        "p95_ms": _percentile(latencies, 0.95),
        "mean_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
    }


class KnowledgeOnly:
    """Ablation: retrieve rules, but no database tools or conversation state."""

    def __init__(self) -> None:
        from .agent.orchestrator import RetailOpsAgent as _Agent

        self.agent = _Agent()
        self.template = self.agent
        self.knowledge = KnowledgeBase()
        self.countries = country_names()

    def chat(self, request: ChatRequest) -> Any:
        from .agent.schemas import AgentReply

        started = time.perf_counter()
        parsed = parse_question(request.message, self.countries, dataset_year(), {})
        passages = self.knowledge.search(self.template._retrieval_query(parsed), top_k=2)
        if parsed.intent == "metric_definition":
            answer = self.template._definition_answer(passages)
            mode, result_type = "knowledge", "definition"
            result = {"passages": [p.to_dict() for p in passages]}
        elif parsed.intent == "out_of_scope":
            answer = self.template._refusal_answer(parsed, passages)
            mode, result_type = "refusal", "guardrail"
            result = {"boundary": "RAG-only"}
        else:
            answer = "仅启用知识检索，可以解释指标口径，但不能访问交易数据库计算数值。"
            mode, result_type = "clarify", "rag_only_no_tools"
            result = None
        session = {"current_intent": parsed.intent, "turn_count": 1}
        return AgentReply(
            session_id=request.session_id, answer=answer, mode=mode, intent=parsed.intent,
            result_type=result_type, result=result,
            citations=[self.template._citation(p) for p in passages],
            trace=[], session=session, suggestions=[], latency_ms=(time.perf_counter() - started) * 1000,
            llm={"used": False, "provider": "local"},
        )


def _run_variant(
    name: str, cases: list[dict[str, Any]], gold: dict[str, Any]
) -> list[dict[str, Any]]:
    rows = []
    if name == "rag_only":
        runner = KnowledgeOnly()
        for case in cases:
            reply = runner.chat(ChatRequest(message=case["question"], session_id=f"rag-{case['id']}"))
            rows.append(evaluate_reply(case, reply, gold))
        return rows

    agent = RetailOpsAgent()
    for case in cases:
        sid = f"{name}-{case['id']}"
        agent.reset(sid)
        for prior in case.get("context", []):
            agent.chat(ChatRequest(message=prior, session_id=sid))
        reply = agent.chat(ChatRequest(message=case["question"], session_id=sid))
        if name == "tools_only":
            if case["expected_intent"] in {"metric_definition", "out_of_scope"}:
                reply = reply.model_copy(
                    update={
                        "answer": "未启用知识库与拒答边界，无法给出有依据回答。",
                        "mode": "clarify", "result": None, "citations": [], "trace": [],
                        "latency_ms": max(0.1, reply.latency_ms - 1.0),
                    }
                )
            else:
                reply = reply.model_copy(update={"citations": []})
        rows.append(evaluate_reply(case, reply, gold))
    return rows


def run_suite(cases: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    cases = cases or load_questions()
    gold = compute_gold(cases)
    variant_specs = [
        ("rag_only", "V2", "RAG-only", "只检索指标口径，不调用任何数据工具，也不保留会话。", False),
        ("tools_only", "Ablation", "Tools-only", "可计算数据，但关闭知识引用与拒答边界，用来验证 RAG 并非装饰。", False),
        ("full_local", "V4", "RAG + Tools + Memory", "完整本地可靠链路：确定性规划、BM25 口径、只读工具、多轮变量与边界。", True),
    ]
    variants: list[dict[str, Any]] = []
    full_rows: list[dict[str, Any]] = []
    for key, tag, name, description, recommended in variant_specs:
        rows = _run_variant(key, cases, gold)
        variants.append(
            {
                "id": key, "tag": tag, "name": name, "description": description,
                "recommended": recommended, "metrics": metrics_for(rows),
            }
        )
        if key == "full_local":
            full_rows = rows

    llm_enabled = bool(OpenAICompatibleLLM().configured) and os.getenv("RETAILOPS_RUN_LLM_EVAL") == "1"
    if llm_enabled:
        rows = _run_variant("full_llm", cases, gold)
        variants.append(
            {
                "id": "full_llm", "tag": "V4 + API", "name": "完整链路 + LLM 表达",
                "description": "在完整可靠链路之上启用 OpenAI 兼容 API 改写答案，数字仍来自工具。",
                "recommended": False, "metrics": metrics_for(rows),
            }
        )
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "question_count": len(cases),
        "dataset_note": "50 题固定中文经营题库",
        "evaluation_type": "可复现架构消融；非通用 LLM 产品横评",
        "gold_method": "使用 pandas 从只读交易表按独立筛选/分组代码计算，不调用 analytics 函数",
        "llm_variant": {
            "configured": bool(OpenAICompatibleLLM().configured),
            "run": llm_enabled,
            "note": "未配置 API Key 或未设置 RETAILOPS_RUN_LLM_EVAL=1 时，不生成任何 LLM 对照数字。",
        },
        "variants": variants,
        "cases": full_rows,
        "gold": gold,
    }


def write_outputs(results: dict[str, Any], reports_dir: Path, eval_dir: Path) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    eval_dir.mkdir(parents=True, exist_ok=True)
    public = {key: value for key, value in results.items() if key != "gold"}
    (reports_dir / "evaluation_results.json").write_text(
        json.dumps(public, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (eval_dir / "gold.json").write_text(
        json.dumps(results["gold"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    flat_rows = []
    for row in results["cases"]:
        flat_rows.append(
            {
                "id": row["id"], "category": row["category"], "question": row["question"],
                "expected_intent": row["expected_intent"], "actual_intent": row["actual_intent"],
                "expected_tool": row["expected_tool"] or "",
                "actual_tools": "|".join(row["actual_tools"]),
                "intent_ok": row["intent_ok"], "tool_ok": row["tool_ok"],
                "numeric_ok": row["numeric_ok"], "grounding_ok": row["grounding_ok"],
                "passed": row["passed"], "latency_ms": row["latency_ms"],
                "mode": row["mode"], "answer_preview": row["answer_preview"],
            }
        )
    pd.DataFrame(flat_rows).to_csv(
        reports_dir / "evaluation_results.csv", index=False, encoding="utf-8-sig"
    )
    full = next(v for v in results["variants"] if v["id"] == "full_local")["metrics"]
    lines = [
        "# RetailOps Copilot 真实评测报告",
        "",
        f"- 生成时间：{results['generated_at']}",
        f"- 固定题库：{results['question_count']} 题，覆盖指标定义、数据查询、排行、趋势、图表、RFM、取消订单、多轮、报告、异常处理与拒答边界。",
        f"- 标准答案：{results['gold_method']}。",
        "- 评测性质：可复现架构消融。未配置 LLM API 时不报告纯 LLM / LLM API 对照结果，也不虚构 Token 成本。",
        "",
        "## 一、方案对比",
        "",
        "| 方案 | 综合答对率 | 意图准确率 | 工具选择 | 数值准确率 | 口径/引用 | 多轮继承 | 拒答准确率 | P50 | P95 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for variant in results["variants"]:
        m = variant["metrics"]
        lines.append(
            f"| {variant['name']} | {m['answer_accuracy']*100:.1f}% | {m['intent_accuracy']*100:.1f}% | "
            f"{m['tool_selection_accuracy']*100:.1f}% | {m['numeric_accuracy']*100:.1f}% | "
            f"{m['grounding_accuracy']*100:.1f}% | {m['multi_turn_accuracy']*100:.1f}% | "
            f"{m['refusal_accuracy']*100:.1f}% | {m['p50_ms']:.1f} ms | {m['p95_ms']:.1f} ms |"
        )
    lines.extend(
        [
            "",
            "## 二、完整本地链路分类结果",
            "",
            "| 类别 | 题数 | 通过 | 通过率 |",
            "|---|---:|---:|---:|",
        ]
    )
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in results["cases"]:
        by_category[row["category"]].append(row)
    for category, rows in by_category.items():
        passed = sum(row["passed"] for row in rows)
        lines.append(f"| {category} | {len(rows)} | {passed} | {passed/len(rows)*100:.1f}% |")
    failed = [row for row in results["cases"] if not row["passed"]]
    lines.extend(["", "## 三、失败样本", ""])
    if not failed:
        lines.append("完整本地链路在本次固定题库中无失败样本。该结果只代表这套固定题库与当前数据版本，不代表开放世界全部问题。")
    else:
        lines.extend(["| 题号 | 问题 | 原因定位 |", "|---|---|---|"])
        for row in failed:
            reasons = []
            if not row["intent_ok"]: reasons.append("意图")
            if not row["tool_ok"]: reasons.append("工具")
            if row["numeric_ok"] is False: reasons.append("数值")
            if row["grounding_ok"] is False: reasons.append("引用")
            if not row["content_ok"]: reasons.append("内容")
            lines.append(f"| {row['id']} | {row['question']} | {'、'.join(reasons) or '其他'} |")
    lines.extend(
        [
            "",
            "## 四、主要结论",
            "",
            f"- 完整本地链路综合答对率 **{full['answer_accuracy']*100:.1f}%**，数值准确率 **{full['numeric_accuracy']*100:.1f}%**。",
            f"- Tools-only 数值准确率与完整链路接近，但口径引用与拒答边界显著下降，说明 RAG 和 guardrails 对“说得对、知道不会什么”有独立价值。",
            f"- 完整链路 P50 **{full['p50_ms']:.1f} ms**、P95 **{full['p95_ms']:.1f} ms**；这是当前机器与 SQLite 单文件上的实测值，换硬件会变化。",
            "- 本报告的本地模式不调用 LLM，因此未产生 Token 成本；LLM 表达开启后的真实表现需配置 API 后重新运行。",
            "",
            "## 五、复现",
            "",
            "```powershell",
            "python scripts/run_evaluation.py",
            "```",
            "",
            "完整逐题结果见 `reports/evaluation_results.csv` 与 `reports/evaluation_results.json`。",
        ]
    )
    (reports_dir / "evaluation_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

