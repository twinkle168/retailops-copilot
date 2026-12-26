from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.config import EVAL_DIR, REPORTS_DIR  # noqa: E402
from retailops.rag import KnowledgeBase  # noqa: E402


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower, upper = math.floor(position), math.ceil(position)
    if lower == upper:
        return round(ordered[lower], 2)
    return round(
        ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower), 2
    )


def _load_queries(path: Path, valid_ids: set[str]) -> list[dict[str, Any]]:
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("检索评测集存在重复 ID")
    for row in rows:
        missing = [pid for pid in row["relevant"] if pid not in valid_ids]
        if missing:
            raise SystemExit(f"{row['id']} 的 relevant 包含不存在的片段：{missing}")
    return rows


def _evaluate_mode(
    mode: str, queries: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    kb = KnowledgeBase(mode=mode)
    started = time.perf_counter()
    kb._load()
    if mode in {"dense", "hybrid"}:
        kb._ensure_dense_vectors()
        # Load the model with a query outside the benchmark and do not reuse it.
        kb.embedder.embed(["零售经营分析口径"])
        kb._query_cache.clear()
    startup_ms = round((time.perf_counter() - started) * 1000, 2)

    rows: list[dict[str, Any]] = []
    fallback_count = 0
    for item in queries:
        started_query = time.perf_counter()
        passages = kb.search(item["query"], top_k=5)
        latency_ms = round((time.perf_counter() - started_query) * 1000, 2)
        ranked_ids = [passage.id for passage in passages]
        first_rank = next(
            (
                rank
                for rank, pid in enumerate(ranked_ids, start=1)
                if pid in item["relevant"]
            ),
            None,
        )
        used_dense = any("dense" in passage.retrievers for passage in passages)
        fallback = mode in {"dense", "hybrid"} and not used_dense
        fallback_count += int(fallback)
        rows.append(
            {
                "mode": mode,
                "id": item["id"],
                "category": item["category"],
                "query": item["query"],
                "relevant": "|".join(item["relevant"]),
                "top5_ids": "|".join(ranked_ids),
                "top5_retrievers": "|".join(
                    "+".join(passage.retrievers) for passage in passages
                ),
                "first_relevant_rank": first_rank,
                "recall_at_3": bool(first_rank and first_rank <= 3),
                "recall_at_5": bool(first_rank and first_rank <= 5),
                "reciprocal_rank_at_5": round(1.0 / first_rank, 6)
                if first_rank and first_rank <= 5
                else 0.0,
                "latency_ms": latency_ms,
                "fallback_to_bm25": fallback,
            }
        )

    latencies = [row["latency_ms"] for row in rows]
    metrics = {
        "mode": mode,
        "recall_at_3": round(statistics.mean(row["recall_at_3"] for row in rows), 4),
        "recall_at_5": round(statistics.mean(row["recall_at_5"] for row in rows), 4),
        "mrr_at_5": round(
            statistics.mean(row["reciprocal_rank_at_5"] for row in rows), 4
        ),
        "top1_hit_rate": round(
            statistics.mean(row["first_relevant_rank"] == 1 for row in rows), 4
        ),
        "p50_ms": _percentile(latencies, 0.50),
        "p95_ms": _percentile(latencies, 0.95),
        "mean_ms": round(statistics.mean(latencies), 2),
        "startup_ms": startup_ms,
        "fallback_count": fallback_count,
    }
    return metrics, rows


def _write_report(results: dict[str, Any], reports_dir: Path) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "retrieval_evaluation_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    flat_rows = [row for mode in results["modes"] for row in mode["cases"]]
    pd.DataFrame(flat_rows).to_csv(
        reports_dir / "retrieval_evaluation_results.csv",
        index=False,
        encoding="utf-8-sig",
    )
    best_recall = max(results["modes"], key=lambda row: row["metrics"]["recall_at_5"])
    best_mrr = max(results["modes"], key=lambda row: row["metrics"]["mrr_at_5"])
    fastest = min(results["modes"], key=lambda row: row["metrics"]["p50_ms"])
    lines = [
        "# RetailOps Copilot 召回评测报告",
        "",
        f"- 生成时间：{results['generated_at']}",
        f"- 知识库：{results['passage_count']} 个 Markdown 章节片段，向量维度 {results['embedding_dimension'] or '仅 BM25 / 未取得'}。",
        f"- 评测集：{results['query_count']} 条中文问题，人工按章节内容标注相关片段；不参与检索参数拟合。",
        f"- 检索设置：取 Top 5；混合检索使用 RRF，`score = Σ 1/(60 + rank)`；Embedding 模型 `{results['embedding_model']}`，运行在 `{results['ollama_url']}`。",
        "- 延迟口径：模型与 25 条章节向量预热后，单条查询从输入到返回 Top 5 的端到端耗时；不包含冷启动。",
        "",
        "## 一、对比结果",
        "",
        "| 方法 | Recall@3 | Recall@5 | MRR@5 | Top-1 命中率 | P50 | P95 | 启动耗时 | 回退次数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    display = {"bm25": "BM25（jieba + 同义词扩展）", "dense": "Dense（bge-m3 余弦）", "hybrid": "Hybrid（BM25 + Dense，RRF）"}
    for mode in results["modes"]:
        m = mode["metrics"]
        lines.append(
            f"| {display[m['mode']]} | {m['recall_at_3']*100:.1f}% | "
            f"{m['recall_at_5']*100:.1f}% | {m['mrr_at_5']:.4f} | "
            f"{m['top1_hit_rate']*100:.1f}% | {m['p50_ms']:.2f} ms | "
            f"{m['p95_ms']:.2f} ms | {m['startup_ms']:.1f} ms | {m['fallback_count']} |"
        )
    lines.extend(
        [
            "",
            "## 二、按类别看 Recall@5",
            "",
            "| 类别 | 题数 | BM25 | Dense | Hybrid |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    categories = list(dict.fromkeys(row["category"] for row in results["modes"][0]["cases"]))
    by_mode = {
        mode["metrics"]["mode"]: {
            row["id"]: row for row in mode["cases"]
        }
        for mode in results["modes"]
    }
    for category in categories:
        ids = [
            row["id"]
            for row in results["modes"][0]["cases"]
            if row["category"] == category
        ]
        values = []
        for mode in ("bm25", "dense", "hybrid"):
            values.append(
                sum(by_mode[mode][qid]["recall_at_5"] for qid in ids) / len(ids) * 100
            )
        lines.append(
            f"| {category} | {len(ids)} | {values[0]:.1f}% | {values[1]:.1f}% | {values[2]:.1f}% |"
        )
    lines.extend(
        [
            "",
            "## 三、逐题未命中（Top 5 内没有相关片段）",
            "",
            "| 题号 | 问题 | BM25 | Dense | Hybrid |",
            "|---|---|---|---|---|",
        ]
    )
    misses = []
    for mode_cases in results["modes"][0]["cases"]:
        flags = [by_mode[mode][mode_cases["id"]]["recall_at_5"] for mode in ("bm25", "dense", "hybrid")]
        if not all(flags):
            mark = lambda ok: "命中" if ok else "未命中"
            misses.append(
                f"| {mode_cases['id']} | {mode_cases['query']} | {mark(flags[0])} | {mark(flags[1])} | {mark(flags[2])} |"
            )
    if misses:
        lines.extend(misses)
    else:
        lines.append("| — | 三种方法均在 Top 5 命中全部问题 | — | — | — |")
    lines.extend(
        [
            "",
            "## 四、结论与边界",
            "",
            f"- Recall@5 最高：**{display[best_recall['metrics']['mode']]}**（{best_recall['metrics']['recall_at_5']*100:.1f}%）；"
            f" MRR@5 最高：**{display[best_mrr['metrics']['mode']]}**（{best_mrr['metrics']['mrr_at_5']:.4f}）。",
            f"- P50 最低：**{display[fastest['metrics']['mode']]}**（{fastest['metrics']['p50_ms']:.2f} ms）。Dense 和 Hybrid 的单次查询包含一次 Ollama HTTP 调用，因此延迟高于纯 BM25。",
            "- 召回率只衡量“正确章节是否进入 Top K”，不等同于最终回答准确率；端到端回答质量看 `expression_evaluation_report.md` 与 `evaluation_report.md`。",
            "- 知识库只有 25 个章节片段，本结果不能外推到大型企业知识库；它证明的是当前项目内 BM25、语义向量与 RRF 融合的真实可复现对照。",
            "- Hybrid 不是每次每题都优于单路：BM25 擅长精确术语（字段名、指标名），Dense 擅长同义改写，RRF 用排名融合降低只依赖单路的波动。",
            "",
            "## 五、复现",
            "",
            "```powershell",
            "ollama pull bge-m3",
            "ollama serve",
            "python scripts/run_retrieval_evaluation.py",
            "```",
            "",
            "逐题 Top 5、首相关排名、延迟与回退标记见 `reports/retrieval_evaluation_results.csv`。",
        ]
    )
    (reports_dir / "retrieval_evaluation_report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="比较 BM25、bge-m3 dense 与 RRF hybrid 召回")
    parser.add_argument("--questions", default=str(EVAL_DIR / "retrieval_questions.jsonl"))
    parser.add_argument("--reports", default=str(REPORTS_DIR))
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    kb = KnowledgeBase(mode="bm25")
    kb._load()
    valid_ids = {passage["id"] for passage in kb._passages}
    queries = _load_queries(Path(args.questions), valid_ids)
    print(f"[1/3] 载入检索评测集：{len(queries)} 题，知识库 {len(valid_ids)} 个片段")

    modes = []
    for index, mode in enumerate(("bm25", "dense", "hybrid"), start=1):
        print(f"[2/3] 运行 {mode} ({index}/3)……")
        metrics, cases = _evaluate_mode(mode, queries)
        modes.append({"metrics": metrics, "cases": cases})
        if mode in {"dense", "hybrid"} and metrics["fallback_count"]:
            raise SystemExit(
                f"{mode} 有 {metrics['fallback_count']} 次回退到 BM25；本次无法给出真实 dense 对比，请检查 Ollama。"
            )
        if mode in {"dense", "hybrid"}:
            kb_dense = KnowledgeBase(mode=mode)
            kb_dense._load()
            kb_dense._ensure_dense_vectors()
            dimension = len(kb_dense._dense_vectors[0])
        else:
            dimension = None

    results = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "query_count": len(queries),
        "passage_count": len(valid_ids),
        "embedding_model": kb.embedder.model,
        "ollama_url": kb.embedder.base_url,
        "embedding_dimension": dimension,
        "rrf_k": 60,
        "top_k": 5,
        "latency_note": "embedding model and corpus vectors warmed; query cache cleared; per-query latency includes Ollama HTTP call",
        "modes": modes,
    }
    print("[3/3] 写入召回评测报告")
    _write_report(results, Path(args.reports))
    print("")
    print(f"{'方法':<12}{'R@3':>9}{'R@5':>9}{'MRR@5':>10}{'P50':>11}{'P95':>11}")
    for mode in modes:
        m = mode["metrics"]
        print(
            f"{m['mode']:<12}{m['recall_at_3']*100:>8.1f}%{m['recall_at_5']*100:>8.1f}%"
            f"{m['mrr_at_5']:>10.4f}{m['p50_ms']:>9.1f}ms{m['p95_ms']:>9.1f}ms"
        )


if __name__ == "__main__":
    main()
