from __future__ import annotations

from typing import Any

from ..db import read_connection, rows_as_dict
from .common import AnalyticsError


SEGMENT_DEFINITIONS = {
    "冠军客户": "R>=4 且 F>=4 且 M>=4：近期活跃、购买频繁且贡献高",
    "忠诚客户": "非冠军且 R>=3 且 F>=3：近期有购买且复购稳定",
    "高潜新客": "R>=4 且 F<=2：最近有购买但频次仍低",
    "流失预警": "R<=2 且 M>=3：较久未购买但历史贡献较高",
    "沉睡客户": "R<=2 且 F<=2：久未购买且频次低",
    "一般维系": "不满足以上规则的其他客户",
}

MODEL_CONFIG = {
    "rules": {
        "column": "segment",
        "label": "规则五分位六客群",
        "segments": {
            **SEGMENT_DEFINITIONS,
            "高价值核心客": "冠军客户的业务同义称呼（仅用于规则模型兼容）",
            "稳定成长中坚": "规则模型兼容名称，映射到忠诚客户",
            "近期低频新客": "规则模型兼容名称，映射到高潜新客",
            "沉睡流失客": "规则模型兼容名称，映射到沉睡客户",
            "沉睡低价值客": "规则模型兼容名称，映射到沉睡客户",
            "近期低频客": "规则模型兼容名称，映射到高潜新客",
            "稳定中价值客": "规则模型兼容名称，映射到一般维系",
        },
    },
    "kmeans": {
        "column": "kmeans_segment",
        "label": "旧项目 K-Means k=4（冻结标签）",
        "segments": {
            "沉睡流失客": "K-Means cluster 0：高 Recency、低频、低 Monetary",
            "稳定成长中坚": "K-Means cluster 1：中低 Recency、中频、中高 Monetary",
            "近期低频新客": "K-Means cluster 2：低 Recency、低频、中低 Monetary",
            "高价值核心客": "K-Means cluster 3：低 Recency、高频、高 Monetary",
        },
    },
    "ward": {
        "column": "ward_segment",
        "label": "旧项目 Ward k=4（冻结标签）",
        "segments": {
            "高价值核心客": "Ward cluster 0：低 Recency、高频、高 Monetary",
            "沉睡低价值客": "Ward cluster 1：高 Recency、低频、低 Monetary",
            "近期低频客": "Ward cluster 2：低 Recency、低频、中低 Monetary",
            "稳定中价值客": "Ward cluster 3：中高 Recency、中频、中高 Monetary",
        },
    },
}

MODEL_ALIASES = {
    "rules": "rules",
    "rule": "rules",
    "规则": "rules",
    "五分位": "rules",
    "kmeans": "kmeans",
    "k-means": "kmeans",
    "k_means": "kmeans",
    "k均值": "kmeans",
    "ward": "ward",
    "层次聚类": "ward",
}

LEGACY_METRICS = {
    "kmeans": {
        "silhouette": 0.336574,
        "davies_bouldin": 1.014147,
        "calinski_harabasz": 3571.466444,
        "sse": 3748.084747,
        "sizes": {"0": 1519, "1": 1172, "2": 892, "3": 755},
    },
    "ward": {
        "silhouette": 0.284152,
        "davies_bouldin": 1.105644,
        "calinski_harabasz": 2999.056435,
        "sse": 4230.887382,
        "sizes": {"0": 825, "1": 1509, "2": 716, "3": 1288},
    },
}


def run_rfm(
    segment: str | None = None,
    country: str | None = None,
    top_k: int = 10,
    model: str = "rules",
) -> dict[str, Any]:
    if not isinstance(top_k, int) or not 1 <= top_k <= 100:
        raise ValueError("top_k 必须是 1 到 100 的整数")
    model_key = MODEL_ALIASES.get((model or "rules").strip().lower())
    if model_key is None:
        raise ValueError("model 只允许 rules、kmeans 或 ward")
    if model_key != "rules":
        with read_connection() as conn:
            row = conn.execute(
                "SELECT value FROM dataset_meta WHERE key = 'dataset_kind'"
            ).fetchone()
        dataset_kind = row[0] if row else "builtin"
        if dataset_kind != "builtin":
            raise AnalyticsError(
                "上传的新数据集只自动计算规则五分位六客群；"
                "冻结的 K-Means/Ward 标签只属于内置原始数据，不能套用到新文档客户"
            )
    model_config = MODEL_CONFIG[model_key]
    label_column = model_config["column"]
    where: list[str] = []
    params: list[Any] = []
    if country:
        where.append("country = ?")
        params.append(country)
    if segment:
        legacy_high = "高价值核心客" if model_key in {"kmeans", "ward"} else "冠军客户"
        aliases = {
            "high_value": legacy_high,
            "高价值": legacy_high,
            "高价值客户": legacy_high,
            "champions": legacy_high,
            "loyal": "忠诚客户" if model_key == "rules" else "稳定成长中坚",
            "at_risk": "流失预警" if model_key == "rules" else "沉睡流失客",
        }
        segment = aliases.get(segment.lower(), aliases.get(segment, segment))
        if model_key == "rules":
            compatible = {
                "高价值核心客": "冠军客户",
                "稳定成长中坚": "忠诚客户",
                "近期低频新客": "高潜新客",
                "沉睡流失客": "沉睡客户",
                "沉睡低价值客": "沉睡客户",
                "近期低频客": "高潜新客",
                "稳定中价值客": "一般维系",
            }
            segment = compatible.get(segment, segment)
        if segment not in model_config["segments"]:
            raise ValueError(f"未知客群：{segment}")
        where.append(f"{label_column} = ?")
        params.append(segment)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with read_connection() as conn:
        snapshot = conn.execute(
            "SELECT MAX(reference_date) FROM customer_rfm"
        ).fetchone()[0]
        overview = conn.execute(
            """
            SELECT COUNT(*) AS customers, COALESCE(SUM(monetary), 0) AS monetary,
                   COALESCE(AVG(recency_days), 0) AS avg_recency,
                   COALESCE(AVG(frequency), 0) AS avg_frequency
            FROM customer_rfm
            """
        ).fetchone()
        filtered = conn.execute(
            f"""
            SELECT COUNT(*) AS customers, COALESCE(SUM(monetary), 0) AS monetary,
                   COALESCE(AVG(recency_days), 0) AS avg_recency,
                   COALESCE(AVG(frequency), 0) AS avg_frequency,
                   COALESCE(AVG(r_score), 0) AS avg_r,
                   COALESCE(AVG(f_score), 0) AS avg_f,
                   COALESCE(AVG(m_score), 0) AS avg_m
            FROM customer_rfm {clause}
            """,
            params,
        ).fetchone()
        segments = rows_as_dict(
            conn.execute(
                f"""
                SELECT {label_column} AS segment, COUNT(*) AS customers, SUM(monetary) AS monetary,
                       AVG(recency_days) AS avg_recency, AVG(frequency) AS avg_frequency
                FROM customer_rfm {clause}
                GROUP BY {label_column} ORDER BY monetary DESC
                """,
                params,
            )
        )
        customers = rows_as_dict(
            conn.execute(
                f"""
                SELECT customer_id, country, recency_days, frequency, monetary,
                       r_score, f_score, m_score, {label_column} AS segment,
                       kmeans_cluster, kmeans_segment, ward_cluster, ward_segment
                FROM customer_rfm {clause}
                ORDER BY monetary DESC LIMIT ?
                """,
                params + [top_k],
            )
        )
    total_monetary = float(overview["monetary"] or 0)
    segment_rows = []
    for row in segments:
        segment_rows.append(
            {
                "segment": row["segment"],
                "customers": row["customers"],
                "customer_share": round(row["customers"] / overview["customers"], 6)
                if overview["customers"]
                else 0,
                "monetary": round(float(row["monetary"] or 0), 2),
                "monetary_share": round(float(row["monetary"] or 0) / total_monetary, 6)
                if total_monetary
                else 0,
                "avg_recency_days": round(float(row["avg_recency"] or 0), 1),
                "avg_frequency": round(float(row["avg_frequency"] or 0), 1),
            }
        )
    for row in customers:
        row["monetary"] = round(float(row["monetary"]), 2)
        row["avg_monetary"] = None
    return {
        "metric": "rfm_segmentation",
        "segmentation_model": model_key,
        "segmentation_model_label": model_config["label"],
        "snapshot_date": snapshot,
        "scope": {"segment": segment, "country": country},
        "population": overview["customers"],
        "matched_customers": filtered["customers"],
        "matched_monetary": round(float(filtered["monetary"] or 0), 2),
        "matched_share": round(filtered["customers"] / overview["customers"], 6)
        if overview["customers"]
        else 0,
        "average": {
            "recency_days": round(float(filtered["avg_recency"] or 0), 1),
            "frequency": round(float(filtered["avg_frequency"] or 0), 1),
            "r_score": round(float(filtered["avg_r"] or 0), 2),
            "f_score": round(float(filtered["avg_f"] or 0), 2),
            "m_score": round(float(filtered["avg_m"] or 0), 2),
        },
        "segments": segment_rows,
        "top_customers": customers,
        "definition": {
            "method": (
                "旧项目在 4,338 户标准化 R/F/M 特征上训练并冻结 k=4 聚类标签；"
                "按 CustomerID 对齐到当前客户表，仅用于客群解释与对比，不重新训练"
                if model_key in {"kmeans", "ward"}
                else "仅使用 CustomerID 非空的有效销售；按最近购买日、去重订单数、总消费额分别五等分打 1–5 分"
            ),
            "snapshot_date": snapshot,
            "segments": model_config["segments"],
            "model_metrics": LEGACY_METRICS.get(model_key),
        },
        "notes": [
            "CustomerID 缺失的有效销售计入销售额，但无法归入客户级 RFM",
            "RFM 金额与全店净销售额不可直接对账，因为前者只覆盖可识别客户",
            *(
                [
                    "旧聚类标签来自 twinkle168/retail-rfm-customer-segmentation 的冻结 k=4 成果；"
                    "CustomerID、Recency、Frequency 全量对齐，旧口径先去除完全重复行，"
                    "因此 Monetary 与当前客户表存在小幅政策差异"
                ]
                if model_key in {"kmeans", "ward"}
                else []
            ),
        ],
    }


def customer_country_distribution(top_k: int = 10) -> dict[str, Any]:
    """Summarize identifiable RFM customers by their market country."""
    if not isinstance(top_k, int) or not 1 <= top_k <= 100:
        raise ValueError("top_k 必须是 1 到 100 的整数")
    with read_connection() as conn:
        snapshot = conn.execute(
            "SELECT MAX(reference_date) FROM customer_rfm"
        ).fetchone()[0]
        population = conn.execute("SELECT COUNT(*) FROM customer_rfm").fetchone()[0]
        rows = rows_as_dict(
            conn.execute(
                """
                SELECT country, COUNT(*) AS customers, SUM(monetary) AS monetary
                FROM customer_rfm
                GROUP BY country
                ORDER BY customers DESC, country ASC
                LIMIT ?
                """,
                (top_k,),
            )
        )
        total_monetary = float(
            conn.execute("SELECT COALESCE(SUM(monetary), 0) FROM customer_rfm").fetchone()[0]
        )
    result_rows = []
    for index, row in enumerate(rows, start=1):
        result_rows.append(
            {
                "rank": index,
                "country": row["country"],
                "label": row["country"],
                "customers": row["customers"],
                "share": round(row["customers"] / population, 6) if population else 0,
                "monetary": round(float(row["monetary"] or 0), 2),
                "monetary_share": round(float(row["monetary"] or 0) / total_monetary, 6)
                if total_monetary
                else 0,
            }
        )
    return {
        "metric": "identifiable_customer_count",
        "snapshot_date": snapshot,
        "population": population,
        "rows": result_rows,
        "definition": {
            "label": "可识别客户国家/地区分布",
            "calculation": (
                "基于 customer_rfm，每位客户一行；仅覆盖有效销售中 CustomerID 非空、"
                "能够进入 RFM 建模的客户"
            ),
        },
        "notes": [
            "CustomerID 缺失的交易不能归属到具体客户，因此不计入本分布",
            "客户国家取其在建模销售明细中的常见国家/地区",
        ],
    }

