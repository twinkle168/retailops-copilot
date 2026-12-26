from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.config import database_path  # noqa: E402


def _ensure_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(customer_rfm)")}
    columns = {
        "kmeans_cluster": "INTEGER",
        "kmeans_segment": "TEXT",
        "ward_cluster": "INTEGER",
        "ward_segment": "TEXT",
        "cluster_provenance": "TEXT",
    }
    for name, sql_type in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE customer_rfm ADD COLUMN {name} {sql_type}")


def attach(database: Path, labels_path: Path, mapping_path: Path) -> dict:
    metadata = json.loads(mapping_path.read_text(encoding="utf-8"))
    labels = pd.read_csv(labels_path)
    required = {"CustomerID", "Recency", "Frequency", "Monetary", "KMeansCluster", "WardCluster"}
    missing = required - set(labels.columns)
    if missing:
        raise SystemExit(f"标签文件缺少字段：{sorted(missing)}")
    if labels["CustomerID"].duplicated().any():
        raise SystemExit("标签文件存在重复 CustomerID")

    conn = sqlite3.connect(database)
    try:
        _ensure_columns(conn)
        current = pd.read_sql_query(
            "SELECT customer_id AS CustomerID, recency_days AS Recency, "
            "frequency AS Frequency, monetary AS Monetary FROM customer_rfm",
            conn,
        )
        label_ids = set(labels["CustomerID"].astype(int))
        current_ids = set(current["CustomerID"].astype(int))
        if label_ids != current_ids:
            raise SystemExit(
                f"客户集合不一致：仅标签有 {len(label_ids-current_ids)}，"
                f"仅数据库有 {len(current_ids-label_ids)}"
            )
        comparison = labels.merge(current, on="CustomerID", suffixes=("_old", "_current"))
        if not (comparison["Recency_old"] == comparison["Recency_current"]).all():
            raise SystemExit("Recency 与当前数据库不一致，拒绝附加旧标签")
        if not (comparison["Frequency_old"] == comparison["Frequency_current"]).all():
            raise SystemExit("Frequency 与当前数据库不一致，拒绝附加旧标签")
        monetary_diff = comparison["Monetary_old"] - comparison["Monetary_current"]
        diff_rows = int((abs(monetary_diff) > 0.011).sum())

        maps = metadata["mapping"]
        rows = []
        for row in labels.itertuples(index=False):
            kc, wc = int(row.KMeansCluster), int(row.WardCluster)
            rows.append(
                (
                    maps["kmeans"][str(kc)],
                    maps["ward"][str(wc)],
                    kc,
                    wc,
                    metadata["version"],
                    int(row.CustomerID),
                )
            )
        conn.executemany(
            """
            UPDATE customer_rfm
            SET kmeans_segment = ?, ward_segment = ?, kmeans_cluster = ?,
                ward_cluster = ?, cluster_provenance = ?
            WHERE customer_id = ?
            """,
            rows,
        )
        meta_values = {
            "legacy_cluster_version": metadata["version"],
            "legacy_cluster_source": metadata["source_repository"],
            "legacy_cluster_k": str(metadata["k"]),
            "legacy_cluster_aligned_customers": str(len(labels)),
            "legacy_cluster_monetary_diff_rows": str(diff_rows),
            "legacy_cluster_monetary_diff_sum_gbp": f"{float(monetary_diff.sum()):.3f}",
        }
        conn.executemany(
            "INSERT OR REPLACE INTO dataset_meta(key, value) VALUES (?, ?)",
            sorted(meta_values.items()),
        )
        conn.commit()
        return meta_values
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="把旧 K-Means/Ward 冻结标签附加到 customer_rfm")
    parser.add_argument("--labels", required=True, help="formal_cluster_labels_k4.csv 路径")
    parser.add_argument(
        "--mapping",
        default=str(ROOT / "data" / "reference" / "cluster_model_metadata_k4.json"),
    )
    parser.add_argument("--database", default=str(database_path()))
    args = parser.parse_args()
    result = attach(
        Path(args.database).expanduser().resolve(),
        Path(args.labels).expanduser().resolve(),
        Path(args.mapping).expanduser().resolve(),
    )
    print(json.dumps({"ok": True, "attached": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

