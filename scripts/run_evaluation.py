from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.config import EVAL_DIR, REPORTS_DIR  # noqa: E402
from retailops.evaluation import load_questions, run_suite, write_outputs  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="运行 50 题真实评测并生成 JSON / CSV / Markdown 报告")
    parser.add_argument("--questions", default=str(EVAL_DIR / "questions.jsonl"))
    parser.add_argument("--reports", default=str(REPORTS_DIR))
    args = parser.parse_args()
    started = time.time()
    cases = load_questions(Path(args.questions))
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise SystemExit("题库存在重复 ID")
    print(f"[1/3] 载入固定题库：{len(cases)} 题")
    print("[2/3] 逐方案运行；标准值由 pandas 独立计算，Agent 通过 SQL 工具作答")
    results = run_suite(cases)
    print("[3/3] 写入真实评测报告")
    write_outputs(results, Path(args.reports), EVAL_DIR)
    print("")
    print(f"{'方案':<28}{'综合':>8}{'意图':>8}{'工具':>8}{'数值':>8}{'口径':>8}{'多轮':>8}{'拒答':>8}{'P95':>10}")
    for variant in results["variants"]:
        m = variant["metrics"]
        print(
            f"{variant['name']:<28}"
            f"{m['answer_accuracy']*100:>7.1f}%"
            f"{m['intent_accuracy']*100:>7.1f}%"
            f"{m['tool_selection_accuracy']*100:>7.1f}%"
            f"{m['numeric_accuracy']*100:>7.1f}%"
            f"{m['grounding_accuracy']*100:>7.1f}%"
            f"{m['multi_turn_accuracy']*100:>7.1f}%"
            f"{m['refusal_accuracy']*100:>7.1f}%"
            f"{m['p95_ms']:>8.1f}ms"
        )
    failures = [row for row in results["cases"] if not row["passed"]]
    print("")
    if failures:
        print(f"完整本地链路失败 {len(failures)} 题：")
        for row in failures:
            print(
                f"  {row['id']} {row['question']} | intent={row['actual_intent']} "
                f"tools={row['actual_tools']} checks="
                f"intent:{row['intent_ok']} tool:{row['tool_ok']} content:{row['content_ok']} "
                f"numeric:{row['numeric_ok']} grounding:{row['grounding_ok']}"
            )
    else:
        print("完整本地链路：固定题库无失败样本")
    print(f"完成，耗时 {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()

