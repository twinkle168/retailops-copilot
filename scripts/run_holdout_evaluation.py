from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.agent import ChatRequest, RetailOpsAgent  # noqa: E402
from retailops.config import EVAL_DIR, REPORTS_DIR  # noqa: E402
from retailops.evaluation import (  # noqa: E402
    compute_gold,
    evaluate_reply,
    load_questions,
    metrics_for,
)


def _run_variant(
    name: str,
    cases: list[dict],
    gold: dict,
    *,
    use_llm_planner: bool,
) -> tuple[list[dict], dict]:
    os.environ["RETAILOPS_PLANNER_MODE"] = "llm_first" if use_llm_planner else "rules"
    os.environ["RETAILOPS_LLM_REFINE"] = "0"
    agent = RetailOpsAgent()
    if not use_llm_planner:
        agent.planner = None
        agent.planner_mode = "rules"
    rows: list[dict] = []
    prompt_tokens = completion_tokens = total_tokens = 0
    llm_plans = fallback_plans = 0
    for case in cases:
        session_id = f"holdout-{name}-{case['id']}"
        agent.reset(session_id)
        for prior in case.get("context", []):
            agent.chat(ChatRequest(message=prior, session_id=session_id))
        reply = agent.chat(ChatRequest(message=case["question"], session_id=session_id))
        row = evaluate_reply(case, reply, gold)
        row["planner_source"] = reply.planner.get("source")
        row["planner_confidence"] = reply.planner.get("confidence")
        row["planner_model"] = reply.planner.get("model")
        row["planner_error"] = reply.planner.get("error")
        rows.append(row)
        if reply.planner.get("source") == "llm":
            llm_plans += 1
            raw_plan = reply.planner.get("raw_plan") or {}
            usage = raw_plan.get("_usage") or {}
            prompt_tokens += int(usage.get("prompt_tokens") or 0)
            completion_tokens += int(usage.get("completion_tokens") or 0)
            total_tokens += int(usage.get("total_tokens") or 0)
        elif reply.planner.get("fallback"):
            fallback_plans += 1
    meta = {
        "planner": "llm" if use_llm_planner else "rules",
        "model": getattr(getattr(agent, "planner", None), "client", None).plan_model
        if getattr(agent, "planner", None)
        else None,
        "llm_plans": llm_plans,
        "fallback_plans": fallback_plans,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    }
    return rows, meta


def _write_report(results: dict, reports_dir: Path, suffix: str) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"holdout{suffix}_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    flat = [
        {
            "id": row["id"],
            "category": row["category"],
            "question": row["question"],
            "expected_intent": row["expected_intent"],
            "actual_intent": row["actual_intent"],
            "expected_tool": row["expected_tool"] or "",
            "actual_tools": "|".join(row["actual_tools"]),
            "planner_source": row.get("planner_source"),
            "passed": row["passed"],
            "numeric_ok": row["numeric_ok"],
            "grounding_ok": row["grounding_ok"],
            "latency_ms": row["latency_ms"],
            "mode": row["mode"],
            "answer_preview": row["answer_preview"],
        }
        for row in results["cases"]
    ]
    pd.DataFrame(flat).to_csv(
        reports_dir / f"holdout{suffix}_results.csv", index=False, encoding="utf-8-sig"
    )
    lines = [
        "# 未见问法保留测试报告",
        "",
        f"- 生成时间：{results['generated_at']}",
        f"- 固定题库：{results['question_count']} 道独立口语/省略/同义词/诊断盲测题。",
        "- 这组题不参与固定 50 题、不用于逐题补关键词；用于比较规则规划器与 LLM 规划器。",
        "- LLM 版本关闭回答润色，只启用结构化规划器，因此分数差异来自“理解与参数规划”，不是模型文风。",
        "",
        "## 方案对比",
        "",
        "| 方案 | 综合答对率 | 意图准确率 | 工具选择 | 数值准确率 | 口径/引用 | 拒答准确率 | P50 | P95 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for variant in results["variants"]:
        m = variant["metrics"]
        lines.append(
            f"| {variant['name']} | {m['answer_accuracy']*100:.1f}% | "
            f"{m['intent_accuracy']*100:.1f}% | {m['tool_selection_accuracy']*100:.1f}% | "
            f"{m['numeric_accuracy']*100:.1f}% | {m['grounding_accuracy']*100:.1f}% | "
            f"{m['refusal_accuracy']*100:.1f}% | {m['p50_ms']:.1f} ms | {m['p95_ms']:.1f} ms |"
        )
    lines.extend(["", "## 规划器运行信息", ""])
    for variant in results["variants"]:
        meta = variant["meta"]
        lines.append(
            f"- {variant['name']}：LLM 成功规划 {meta['llm_plans']} 题，"
            f"回退 {meta['fallback_plans']} 题，Tokens={meta['total_tokens']}。"
        )
    lines.extend(["", "## LLM 规划器逐题结果", "", "| 题号 | 类别 | 问题 | 意图 | 工具 | 结果 | 规划来源 |", "|---|---|---|---|---|---|---|"])
    for row in results["cases"]:
        lines.append(
            f"| {row['id']} | {row['category']} | {row['question']} | "
            f"{row['actual_intent']} | {','.join(row['actual_tools']) or '—'} | "
            f"{'通过' if row['passed'] else '未通过'} | {row.get('planner_source')} |"
        )
    failed = [row for row in results["cases"] if not row["passed"]]
    lines.extend(["", "## LLM 规划器失败样本", ""])
    if not failed:
        lines.append("本次盲测无失败样本。该结果只代表这 38 题与当前模型/提示词版本。")
    else:
        for row in failed:
            lines.append(
                f"- {row['id']} {row['question']}：期望 {row['expected_intent']}/{row['expected_tool']}，"
                f"实际 {row['actual_intent']}/{row['actual_tools']}；"
                f"intent={row['intent_ok']} tool={row['tool_ok']} content={row['content_ok']} "
                f"numeric={row['numeric_ok']} grounding={row['grounding_ok']}"
            )
    (reports_dir / f"holdout{suffix}_report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", default=str(EVAL_DIR / "holdout_questions.jsonl"))
    parser.add_argument("--suffix", default="")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    cases = load_questions(Path(args.questions))
    gold = compute_gold(cases)
    print(f"[1/3] 载入盲测集：{len(cases)} 题")
    rules_rows, rules_meta = _run_variant(
        "rules", cases, gold, use_llm_planner=False
    )
    print("[2/3] 纯规则规划器完成；开始 LLM 规划器（关闭回答润色）")
    llm_rows, llm_meta = _run_variant(
        "llm_planner", cases, gold, use_llm_planner=True
    )
    results = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "question_count": len(cases),
        "dataset": f"{len(cases)} 道未见口语/省略/同义词/诊断保留题",
        "variants": [
            {
                "id": "rules",
                "name": "规则规划器",
                "meta": rules_meta,
                "metrics": metrics_for(rules_rows),
            },
            {
                "id": "llm_planner",
                "name": "DeepSeek LLM 规划器（无润色）",
                "meta": llm_meta,
                "metrics": metrics_for(llm_rows),
            },
        ],
        "cases": llm_rows,
        "baseline_cases": rules_rows,
    }
    print("[3/3] 写入盲测报告")
    _write_report(results, REPORTS_DIR, args.suffix)
    print("")
    print(f"{'方案':<30}{'综合':>8}{'意图':>8}{'工具':>8}{'数值':>8}{'口径':>8}{'P95':>10}")
    for variant in results["variants"]:
        m = variant["metrics"]
        print(
            f"{variant['name']:<30}{m['answer_accuracy']*100:>7.1f}%"
            f"{m['intent_accuracy']*100:>7.1f}%{m['tool_selection_accuracy']*100:>7.1f}%"
            f"{m['numeric_accuracy']*100:>7.1f}%{m['grounding_accuracy']*100:>7.1f}%"
            f"{m['p95_ms']:>8.1f}ms"
        )
    failed = [row for row in llm_rows if not row["passed"]]
    print("")
    print(f"LLM planner failures={len(failed)}, tokens={llm_meta['total_tokens']}, fallbacks={llm_meta['fallback_plans']}")
    for row in failed:
        print(" ", row["id"], row["question"], "=>", row["actual_intent"], row["actual_tools"])


if __name__ == "__main__":
    main()

