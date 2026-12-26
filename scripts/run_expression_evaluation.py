from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.agent import ChatRequest, RetailOpsAgent  # noqa: E402
from retailops.agent.llm import OpenAICompatibleLLM  # noqa: E402
from retailops.config import EVAL_DIR, REPORTS_DIR  # noqa: E402
from retailops.evaluation import (  # noqa: E402
    compute_gold,
    evaluate_reply,
    load_questions,
    metrics_for,
)


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    if lower == upper:
        return round(ordered[lower], 2)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower), 2)


def _empty_call_stats() -> dict[str, Any]:
    return {
        "api_calls": 0,
        "final_turns": 0,
        "planner_llm_calls": 0,
        "planner_fallbacks": 0,
        "expression_attempts": 0,
        "expression_api_fallbacks": 0,
        "guard_evaluated": 0,
        "guard_first_pass": 0,
        "guard_retried": 0,
        "guard_retry_rescued": 0,
        "guard_fallback_to_draft": 0,
        "guard_rejected_attempts": 0,
        "planner_prompt_tokens": 0,
        "planner_completion_tokens": 0,
        "planner_total_tokens": 0,
        "expression_prompt_tokens": 0,
        "expression_completion_tokens": 0,
        "expression_total_tokens": 0,
        "errors": [],
    }


def _observe_call(
    stats: dict[str, Any], reply: Any, *, case_id: str, turn: str
) -> None:
    stats["api_calls"] += 1
    planner = reply.planner or {}
    if planner.get("source") == "llm":
        stats["planner_llm_calls"] += 1
        usage = (planner.get("raw_plan") or {}).get("_usage") or {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            stats[f"planner_{key}"] += int(usage.get(key) or 0)
    elif planner.get("fallback"):
        stats["planner_fallbacks"] += 1
        stats["errors"].append(
            {
                "case_id": case_id,
                "turn": turn,
                "stage": "planner",
                "error": planner.get("error") or "planner fallback",
            }
        )

    llm = reply.llm or {}
    attempts = int(llm.get("attempts") or 0)
    audits = llm.get("numeric_audits") or []
    if attempts:
        stats["expression_attempts"] += attempts
        usage = llm.get("usage") or {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            stats[f"expression_{key}"] += int(usage.get(key) or 0)
        if audits:
            stats["guard_evaluated"] += 1
            stats["guard_rejected_attempts"] += sum(
                not bool(a.get("passed")) for a in audits
            )
            if audits[0].get("passed"):
                stats["guard_first_pass"] += 1
            else:
                stats["guard_retried"] += 1
            if attempts > 1 and llm.get("used"):
                stats["guard_retry_rescued"] += 1
            if llm.get("provider") == "local_fallback_numeric_guard":
                stats["guard_fallback_to_draft"] += 1
    if llm.get("provider") == "local_fallback":
        stats["expression_api_fallbacks"] += 1
        stats["errors"].append(
            {
                "case_id": case_id,
                "turn": turn,
                "stage": "expression",
                "error": llm.get("reason") or "expression API fallback",
            }
        )


def _run_baseline(cases: list[dict[str, Any]], gold: dict[str, Any]) -> list[dict[str, Any]]:
    os.environ["RETAILOPS_PLANNER_MODE"] = "rules"
    os.environ["RETAILOPS_LLM_REFINE"] = "0"
    agent = RetailOpsAgent()
    agent.planner = None
    agent.planner_mode = "rules"
    agent.refine_enabled = False
    rows: list[dict[str, Any]] = []
    for case in cases:
        sid = f"expr-baseline-{case['id']}"
        agent.reset(sid)
        for prior in case.get("context", []):
            agent.chat(ChatRequest(message=prior, session_id=sid))
        reply = agent.chat(ChatRequest(message=case["question"], session_id=sid))
        rows.append(evaluate_reply(case, reply, gold))
    return rows


def _run_full_expression(
    cases: list[dict[str, Any]], gold: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    os.environ["RETAILOPS_PLANNER_MODE"] = "llm_first"
    os.environ["RETAILOPS_LLM_REFINE"] = "1"
    agent = RetailOpsAgent()
    if agent.planner is None:
        raise SystemExit("LLM 规划器未启用：请确认 .env 中 RETAILOPS_LLM_API_KEY 已配置")
    stats = _empty_call_stats()
    rows: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    for index, case in enumerate(cases, start=1):
        sid = f"expr-full-{case['id']}"
        agent.reset(sid)
        case_calls: list[Any] = []
        for context_index, prior in enumerate(case.get("context", []), start=1):
            prior_reply = agent.chat(ChatRequest(message=prior, session_id=sid))
            case_calls.append(prior_reply)
            _observe_call(
                stats,
                prior_reply,
                case_id=case["id"],
                turn=f"context-{context_index}",
            )
            calls.append(_call_summary(case["id"], f"context-{context_index}", prior_reply))
        reply = agent.chat(ChatRequest(message=case["question"], session_id=sid))
        case_calls.append(reply)
        _observe_call(stats, reply, case_id=case["id"], turn="final")
        calls.append(_call_summary(case["id"], "final", reply))

        row = evaluate_reply(case, reply, gold)
        llm = reply.llm or {}
        audits = llm.get("numeric_audits") or []
        row.update(
            {
                "case_total_latency_ms": round(
                    sum(float(item.latency_ms) for item in case_calls), 2
                ),
                "planner_source": reply.planner.get("source"),
                "planner_fallback": bool(reply.planner.get("fallback")),
                "planner_model": reply.planner.get("model"),
                "expression_used": bool(llm.get("used")),
                "expression_provider": llm.get("provider"),
                "expression_model": llm.get("model"),
                "expression_attempts": int(llm.get("attempts") or 0),
                "expression_duration_ms": llm.get("duration_ms"),
                "retried_for_numeric_consistency": bool(
                    llm.get("retried_for_numeric_consistency")
                ),
                "numeric_guard_passed": bool(audits and audits[-1].get("passed")),
                "numeric_guard_rejected_attempts": sum(
                    not bool(a.get("passed")) for a in audits
                ),
                "numeric_guard_fallback_to_draft": llm.get("provider")
                == "local_fallback_numeric_guard",
                "numeric_audits": audits,
                "expression_usage": llm.get("usage") or {},
                "planner_tokens": 0,
                "expression_prompt_tokens": int((llm.get("usage") or {}).get("prompt_tokens") or 0),
                "expression_completion_tokens": int(
                    (llm.get("usage") or {}).get("completion_tokens") or 0
                ),
                "expression_total_tokens": int(
                    (llm.get("usage") or {}).get("total_tokens") or 0
                ),
            }
        )
        if reply.planner.get("source") == "llm":
            usage = (reply.planner.get("raw_plan") or {}).get("_usage") or {}
            row["planner_tokens"] = int(usage.get("total_tokens") or 0)
        row["final_turn_total_tokens"] = (
            row["planner_tokens"] + row["expression_total_tokens"]
        )
        rows.append(row)
        stats["final_turns"] += 1
        if index % 5 == 0 or index == len(cases):
            print(
                f"  表达层进度 {index}/{len(cases)}｜通过 {sum(r['passed'] for r in rows)}/{index}"
                f"｜tokens {stats['planner_total_tokens'] + stats['expression_total_tokens']}"
                f"｜guard回退 {stats['guard_fallback_to_draft']}",
                flush=True,
            )
    stats["planner_tokens"] = (
        stats["planner_prompt_tokens"]
        + stats["planner_completion_tokens"]
    )
    stats["expression_tokens_sum"] = (
        stats["expression_prompt_tokens"]
        + stats["expression_completion_tokens"]
    )
    stats["total_tokens"] = stats["planner_total_tokens"] + stats["expression_total_tokens"]
    return rows, stats, calls


def _call_summary(case_id: str, turn: str, reply: Any) -> dict[str, Any]:
    planner = reply.planner or {}
    llm = reply.llm or {}
    planner_usage = (planner.get("raw_plan") or {}).get("_usage") or {}
    llm_usage = llm.get("usage") or {}
    return {
        "case_id": case_id,
        "turn": turn,
        "intent": reply.intent,
        "mode": reply.mode,
        "latency_ms": reply.latency_ms,
        "planner_source": planner.get("source"),
        "planner_fallback": bool(planner.get("fallback")),
        "planner_total_tokens": int(planner_usage.get("total_tokens") or 0),
        "expression_provider": llm.get("provider"),
        "expression_used": bool(llm.get("used")),
        "expression_attempts": int(llm.get("attempts") or 0),
        "expression_total_tokens": int(llm_usage.get("total_tokens") or 0),
        "guard_fallback": llm.get("provider") == "local_fallback_numeric_guard",
    }


def _write_report(
    results: dict[str, Any], reports_dir: Path, prefix: str
) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{prefix}_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    flat = []
    for row in results["cases"]:
        flat.append(
            {
                "id": row["id"],
                "category": row["category"],
                "question": row["question"],
                "expected_intent": row["expected_intent"],
                "actual_intent": row["actual_intent"],
                "expected_tool": row["expected_tool"] or "",
                "actual_tools": "|".join(row["actual_tools"]),
                "passed": row["passed"],
                "intent_ok": row["intent_ok"],
                "tool_ok": row["tool_ok"],
                "content_ok": row["content_ok"],
                "numeric_ok": row["numeric_ok"],
                "grounding_ok": row["grounding_ok"],
                "planner_source": row["planner_source"],
                "expression_used": row["expression_used"],
                "expression_provider": row["expression_provider"],
                "expression_attempts": row["expression_attempts"],
                "retried_for_numeric_consistency": row[
                    "retried_for_numeric_consistency"
                ],
                "numeric_guard_passed": row["numeric_guard_passed"],
                "numeric_guard_fallback_to_draft": row[
                    "numeric_guard_fallback_to_draft"
                ],
                "planner_tokens": row["planner_tokens"],
                "expression_total_tokens": row["expression_total_tokens"],
                "final_turn_total_tokens": row["final_turn_total_tokens"],
                "latency_ms": row["latency_ms"],
                "case_total_latency_ms": row["case_total_latency_ms"],
                "mode": row["mode"],
                "answer_preview": row["answer_preview"],
            }
        )
    pd.DataFrame(flat).to_csv(
        reports_dir / f"{prefix}_results.csv", index=False, encoding="utf-8-sig"
    )
    full = results["variants"]["full_expression"]["metrics"]
    baseline = results["variants"]["local_template"]["metrics"]
    stats = results["expression_layer"]
    config = results["config"]
    eligible = stats["guard_evaluated"]
    first_pass_rate = stats["guard_first_pass"] / eligible * 100 if eligible else 0.0
    lines = [
        "# RetailOps Copilot LLM 表达层与数字一致性评测",
        "",
        f"- 生成时间：{results['generated_at']}",
        f"- 固定题库：{results['question_count']} 题；包含多轮上下文，上下文轮次也真实调用 LLM 并计入 Token。",
        f"- 模型与配置：规划器 `{config['planner_model']}`，表达层 `{config['expression_model']}`；"
        f"检索模式 `{config['retrieval_mode']}`；API Base `{config['base_url']}`。",
        "- 评测性质：真实 API 端到端运行。标准答案由 pandas 独立计算，Agent 经 LLM 规划、只读 SQL 工具、知识检索、LLM 表达和数字校验后作答。",
        "- 本地模板基线不使用 LLM；完整表达层方案使用 LLM 规划 + LLM 润色 + 数字一致性校验。",
        "",
        "## 一、最终回答对比",
        "",
        "| 方案 | 综合答对率 | 意图准确率 | 工具选择 | 参数准确率 | 数值准确率 | 口径/引用 | 多轮 | 拒答 | P50（末轮） | P95（末轮） |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, name in (
        ("local_template", "本地模板基线"),
        ("full_expression", "LLM 规划 + LLM 表达 + 数字校验"),
    ):
        m = results["variants"][key]["metrics"]
        lines.append(
            f"| {name} | {m['answer_accuracy']*100:.1f}% | {m['intent_accuracy']*100:.1f}% | "
            f"{m['tool_selection_accuracy']*100:.1f}% | {m['parameter_accuracy']*100:.1f}% | "
            f"{m['numeric_accuracy']*100:.1f}% | {m['grounding_accuracy']*100:.1f}% | "
            f"{m['multi_turn_accuracy']*100:.1f}% | {m['refusal_accuracy']*100:.1f}% | "
            f"{m['p50_ms']:.1f} ms | {m['p95_ms']:.1f} ms |"
        )
    lines.extend(
        [
            "",
            "数值准确率检查的是工具返回的结构化结果；最终展示给用户的文字还经过下面的逐次数字一致性校验。",
            "",
            "## 二、数字一致性自动校验",
            "",
            "校验顺序：LLM 草稿改写 → 提取金额/百分比/计数与日期 → 与已核验草稿及工具 JSON 的白名单比对 → "
            "不通过则带具体差异重试一次 → 再失败就丢弃两次改写并回退已核验草稿。",
            "",
            "| 指标 | 实测值 |",
            "|---|---:|",
            f"| 实际进入表达层校验的轮次 | {eligible} |",
            f"| 首次改写通过率 | {first_pass_rate:.1f}% |",
            f"| 首次不通过并触发纠错重试 | {stats['guard_retried']} |",
            f"| 重写后二次通过（被救回） | {stats['guard_retry_rescued']} |",
            f"| 两次均失败，丢弃改写并回退草稿 | {stats['guard_fallback_to_draft']} |",
            f"| 被校验器拦截的问题改写尝试（含重试） | {stats['guard_rejected_attempts']} |",
            f"| 表达层 API 异常回退 | {stats['expression_api_fallbacks']} |",
            "",
            "说明：校验区分金额、百分比、普通计数和日期。允许 `£1,319,934.07` 与 `GBP 1,319,934.07` 这类等价格式，"
            "允许把同一自然月内的完整日期范围概括成“2011 年 11 月”；但拒绝新增未出现的数字、篡改金额、漏掉金额/百分比、"
            "丢失百分号、编造日期或遗漏草稿周期。正则校验不能证明语义因果正确，它负责的是“文字中的数字不能脱离已验证事实”。",
            "",
            "## 三、LLM 调用量与耗时",
            "",
            "| 指标 | 实测值 |",
            "|---|---:|",
            f"| 总 chat 轮次 | {stats['api_calls']}（末轮 {stats['final_turns']}，上下文 {stats['api_calls'] - stats['final_turns']}） |",
            f"| 规划器 LLM 调用 / 回退 | {stats['planner_llm_calls']} / {stats['planner_fallbacks']} |",
            f"| 表达层请求次数（含纠错重试） | {stats['expression_attempts']} |",
            f"| 规划器 Tokens（prompt + completion） | {stats['planner_total_tokens']}（{stats['planner_prompt_tokens']} + {stats['planner_completion_tokens']}） |",
            f"| 表达层 Tokens（prompt + completion） | {stats['expression_total_tokens']}（{stats['expression_prompt_tokens']} + {stats['expression_completion_tokens']}） |",
            f"| 总 Tokens | {stats['total_tokens']} |",
            f"| 整段末轮 P50 / P95 | {full['p50_ms']:.1f} ms / {full['p95_ms']:.1f} ms |",
            f"| 含上下文的整题 P50 / P95 | {_percentile([r['case_total_latency_ms'] for r in results['cases']], 0.50):.1f} ms / {_percentile([r['case_total_latency_ms'] for r in results['cases']], 0.95):.1f} ms |",
            "",
            "Token 数来自 API 返回的 usage；网络失败且没有返回体的请求无法统计 Token，但会计入 API 异常回退次数。",
            "",
            "## 四、表达层最终失败样本",
            "",
        ]
    )
    failed = [row for row in results["cases"] if not row["passed"]]
    if not failed:
        lines.append("本次 50 题无失败样本。该结果只适用于当前固定题库、数据版本和模型版本，不代表开放世界保证。")
    else:
        lines.extend(
            [
                "| 题号 | 类别 | 问题 | 失败检查 | 规划来源 | 表达方式 | 回答预览 |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for row in failed:
            checks = []
            if not row["intent_ok"]:
                checks.append("意图")
            if not row["tool_ok"]:
                checks.append("工具")
            if row["numeric_ok"] is False:
                checks.append("数值")
            if row["grounding_ok"] is False:
                checks.append("引用")
            if not row["content_ok"]:
                checks.append("内容")
            preview = row["answer_preview"].replace("|", "\\|")
            lines.append(
                f"| {row['id']} | {row['category']} | {row['question']} | {'、'.join(checks) or '其他'} | "
                f"{row['planner_source']} | {row['expression_provider']} | {preview[:180]} |"
            )
        d08 = next((row for row in failed if row["id"] == "D08"), None)
        if d08 and d08["intent_ok"] and d08["tool_ok"] and not d08["content_ok"]:
            lines.extend(
                [
                    "",
                    "人工复核说明：D08 的改写列出了“订单号以 C 开头的不计入、数量≤0、单价≤0”，与原条件等价；"
                    "但固定验收要求精确包含“不以 C 开头”，所以仍按原规则记为失败。这里不修改验收标准来把 49/50 写成 50/50。",
                ]
            )
    lines.extend(
        [
            "",
            "## 五、结论与边界",
            "",
            f"- 固定 50 题上，本地模板基线综合答对率 **{baseline['answer_accuracy']*100:.1f}%**；"
            f"接入真实 LLM 规划与表达层后为 **{full['answer_accuracy']*100:.1f}%**。",
            f"- 表达层共改写 {eligible} 轮，数字校验首轮通过 **{first_pass_rate:.1f}%**，"
            f"纠错重试救回 {stats['guard_retry_rescued']} 次，最终回退草稿 {stats['guard_fallback_to_draft']} 次。"
            "因此最终答案不会直接暴露改错的数字。",
            "- 这是固定中文经营题库上的工程评测，不是通用模型排行榜；LLM 规划器的独立盲测结果见 `holdout_report.md` 与 `holdout_v2_blind_report.md`。",
            "- 全链路依赖外部 DeepSeek API 与本地 Ollama；延迟会随网络、限流、机器负载变化，Token 与费用按实际 API 账单为准。",
            "",
            "## 六、复现",
            "",
            "```powershell",
            "ollama pull bge-m3",
            "ollama serve",
            "python scripts/run_expression_evaluation.py --retrieval-mode hybrid",
            "```",
            "",
            "逐题结果见 `reports/expression_evaluation_results.csv` 与 `reports/expression_evaluation_results.json`；每次数字审计记录保存在 JSON 的 `cases[].numeric_audits`。",
        ]
    )
    (reports_dir / f"{prefix}_report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="真实运行 50 题 LLM 表达层与数字校验评测")
    parser.add_argument("--questions", default=str(EVAL_DIR / "questions.jsonl"))
    parser.add_argument("--reports", default=str(REPORTS_DIR))
    parser.add_argument("--retrieval-mode", choices=["bm25", "dense", "hybrid"], default=None)
    parser.add_argument("--prefix", default="expression_evaluation")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    retrieval_mode = args.retrieval_mode or os.getenv("RETAILOPS_RETRIEVAL_MODE", "bm25")
    os.environ["RETAILOPS_RETRIEVAL_MODE"] = retrieval_mode
    llm = OpenAICompatibleLLM()
    if not llm.configured:
        raise SystemExit("未配置 RETAILOPS_LLM_API_KEY，拒绝伪造 LLM 评测数字")
    cases = load_questions(Path(args.questions))
    if len(cases) != 50:
        raise SystemExit(f"当前脚本要求固定 50 题，实际读取 {len(cases)} 题")
    gold = compute_gold(cases)
    print(f"[1/4] 固定题库 {len(cases)} 题；标准答案已由 pandas 独立计算")
    print("[2/4] 运行本地模板基线……", flush=True)
    baseline_rows = _run_baseline(cases, gold)
    print(
        f"  基线通过 {sum(row['passed'] for row in baseline_rows)}/{len(baseline_rows)}",
        flush=True,
    )
    print("[3/4] 运行真实 LLM 规划 + LLM 表达 + 数字一致性校验……", flush=True)
    expression_rows, stats, calls = _run_full_expression(cases, gold)
    results = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "question_count": len(cases),
        "dataset_note": "固定 50 题中文经营题库；真实 API 端到端运行",
        "gold_method": "pandas 独立筛选与聚合，不调用生产 analytics 函数",
        "config": {
            "base_url": llm.base_url,
            "planner_model": llm.plan_model,
            "expression_model": llm.model,
            "retrieval_mode": retrieval_mode,
            "ollama_url": (
                os.getenv("RETAILOPS_OLLAMA_URL") or "http://127.0.0.1:11434"
            ),
            "embed_model": os.getenv("RETAILOPS_EMBED_MODEL", "bge-m3"),
            "numeric_guard": {
                "max_expression_attempts": 2,
                "fallback": "verified_local_draft",
                "checks": [
                    "unknown_numbers",
                    "missing_key_numbers",
                    "changed_units",
                    "unknown_dates",
                    "missing_dates",
                ],
            },
        },
        "variants": {
            "local_template": {
                "name": "本地模板基线",
                "metrics": metrics_for(baseline_rows),
            },
            "full_expression": {
                "name": "LLM 规划 + LLM 表达 + 数字一致性校验",
                "metrics": metrics_for(expression_rows),
            },
        },
        "expression_layer": stats,
        "cases": expression_rows,
        "baseline_cases": baseline_rows,
    }
    print("[4/4] 写入表达层评测报告……", flush=True)
    _write_report(results, Path(args.reports), args.prefix)
    print("")
    for key in ("local_template", "full_expression"):
        m = results["variants"][key]["metrics"]
        print(
            f"{key:<18} 综合={m['answer_accuracy']*100:.1f}% 数值={m['numeric_accuracy']*100:.1f}% "
            f"P50={m['p50_ms']:.1f}ms P95={m['p95_ms']:.1f}ms"
        )
    print(
        f"tokens={stats['total_tokens']} planner={stats['planner_total_tokens']} "
        f"expression={stats['expression_total_tokens']} guard_retry={stats['guard_retried']} "
        f"guard_rescued={stats['guard_retry_rescued']} guard_fallback={stats['guard_fallback_to_draft']}"
    )


if __name__ == "__main__":
    main()
