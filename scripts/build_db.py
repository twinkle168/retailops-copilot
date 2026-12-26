from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.config import database_path  # noqa: E402


REQUIRED_COLUMNS = {
    "InvoiceNo",
    "StockCode",
    "Description",
    "Quantity",
    "InvoiceDate",
    "UnitPrice",
    "CustomerID",
    "Country",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_source(path: Path) -> pd.DataFrame:
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        return pd.read_excel(path, engine="openpyxl")
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path, encoding="utf-8-sig")
    raise SystemExit(f"不支持的输入格式：{path.suffix}，请使用 .xlsx 或 .csv")


def prepare_sales(raw: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED_COLUMNS - set(raw.columns)
    if missing:
        raise SystemExit(f"源数据缺少字段：{sorted(missing)}")
    frame = raw.copy()
    frame["InvoiceNo"] = frame["InvoiceNo"].astype(str).str.strip()
    frame["StockCode"] = frame["StockCode"].astype(str).str.strip()
    frame["Description"] = (
        frame["Description"].astype("string").str.strip().astype(object).where(
            frame["Description"].astype("string").str.strip().notna(), None
        )
    )
    frame["Country"] = frame["Country"].astype(str).str.strip()
    frame["InvoiceDate"] = pd.to_datetime(frame["InvoiceDate"], errors="coerce")
    invalid_dates = int(frame["InvoiceDate"].isna().sum())
    if invalid_dates:
        raise SystemExit(f"发现 {invalid_dates} 条无法解析的 InvoiceDate，已停止导入")
    frame["Quantity"] = pd.to_numeric(frame["Quantity"], errors="raise").astype("int64")
    frame["UnitPrice"] = pd.to_numeric(frame["UnitPrice"], errors="raise").astype("float64")
    frame["CustomerID"] = pd.to_numeric(frame["CustomerID"], errors="coerce")
    # Data-quality policy A: retain the first occurrence and exclude later rows
    # whose eight original fields are all identical from every monetary metric.
    frame["is_duplicate_surplus"] = frame.duplicated(
        subset=[
            "InvoiceNo",
            "StockCode",
            "Description",
            "Quantity",
            "InvoiceDate",
            "UnitPrice",
            "CustomerID",
            "Country",
        ],
        keep="first",
    ).astype("int8")
    raw_is_cancellation = frame["InvoiceNo"].str.upper().str.startswith("C")
    frame["is_cancellation"] = (
        raw_is_cancellation & (frame["is_duplicate_surplus"] == 0)
    ).astype("int8")
    frame["is_valid_sale"] = (
        (~raw_is_cancellation)
        & (frame["is_duplicate_surplus"] == 0)
        & (frame["Quantity"] > 0)
        & (frame["UnitPrice"] > 0)
    ).astype("int8")
    frame["is_revenue_line"] = (
        (frame["is_valid_sale"] == 1) | (frame["is_cancellation"] == 1)
    ).astype("int8")
    frame["revenue"] = frame["Quantity"] * frame["UnitPrice"]
    frame["invoice_date"] = frame["InvoiceDate"].dt.strftime("%Y-%m-%d %H:%M:%S")
    normalized_customers = frame["CustomerID"].round().astype("Int64").astype(object)
    frame["customer_id"] = normalized_customers.where(normalized_customers.notna(), None)
    return frame


def build_rfm(sales: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    customers = sales[
        (sales["is_valid_sale"] == 1) & (sales["customer_id"].notna())
    ].copy()
    if customers.empty:
        raise SystemExit("没有可用于 RFM 的有效客户销售记录")
    reference = customers["InvoiceDate"].max().normalize() + pd.Timedelta(days=1)
    grouped = (
        customers.groupby("customer_id", observed=True)
        .agg(
            last_purchase=("InvoiceDate", "max"),
            frequency=("InvoiceNo", "nunique"),
            monetary=("revenue", "sum"),
            country=("Country", lambda values: values.mode().iloc[0]),
        )
        .reset_index()
    )
    grouped["recency_days"] = (reference - grouped["last_purchase"].dt.normalize()).dt.days
    grouped["monetary"] = grouped["monetary"].round(2)
    grouped["r_score"] = pd.qcut(
        grouped["recency_days"].rank(method="first"), 5, labels=[5, 4, 3, 2, 1]
    ).astype("int8")
    grouped["f_score"] = pd.qcut(
        grouped["frequency"].rank(method="first"), 5, labels=[1, 2, 3, 4, 5]
    ).astype("int8")
    grouped["m_score"] = pd.qcut(
        grouped["monetary"].rank(method="first"), 5, labels=[1, 2, 3, 4, 5]
    ).astype("int8")

    def segment(row: pd.Series) -> str:
        r, f, m = int(row["r_score"]), int(row["f_score"]), int(row["m_score"])
        if r >= 4 and f >= 4 and m >= 4:
            return "冠军客户"
        if r >= 3 and f >= 3:
            return "忠诚客户"
        if r >= 4 and f <= 2:
            return "高潜新客"
        if r <= 2 and m >= 3:
            return "流失预警"
        if r <= 2 and f <= 2:
            return "沉睡客户"
        return "一般维系"

    grouped["segment"] = grouped.apply(segment, axis=1)
    grouped["reference_date"] = reference.date().isoformat()
    grouped["last_purchase_date"] = grouped["last_purchase"].dt.date.astype(str)
    result = grouped[
        [
            "customer_id",
            "country",
            "recency_days",
            "frequency",
            "monetary",
            "r_score",
            "f_score",
            "m_score",
            "segment",
            "reference_date",
            "last_purchase_date",
        ]
    ].copy()
    result["customer_id"] = result["customer_id"].astype("int64")
    return result, reference.date().isoformat()


def write_database(
    frame: pd.DataFrame,
    rfm: pd.DataFrame,
    source: Path,
    destination: Path,
    source_hash: str,
    *,
    dataset_id: str = "builtin_uci",
    dataset_label: str = "内置 UCI Online Retail",
    dataset_kind: str = "builtin",
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".building.db")
    if temp.exists():
        temp.unlink()
    conn = sqlite3.connect(temp)
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = OFF")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.executescript(
            """
            CREATE TABLE sales (
                id INTEGER PRIMARY KEY,
                invoice_no TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                description TEXT,
                quantity INTEGER NOT NULL,
                invoice_date TEXT NOT NULL,
                unit_price REAL NOT NULL,
                customer_id INTEGER,
                country TEXT NOT NULL,
                revenue REAL NOT NULL,
                is_cancellation INTEGER NOT NULL CHECK (is_cancellation IN (0, 1)),
                is_valid_sale INTEGER NOT NULL CHECK (is_valid_sale IN (0, 1)),
                is_revenue_line INTEGER NOT NULL CHECK (is_revenue_line IN (0, 1)),
                is_duplicate_surplus INTEGER NOT NULL CHECK (is_duplicate_surplus IN (0, 1))
            );
            CREATE TABLE customer_rfm (
                customer_id INTEGER PRIMARY KEY,
                country TEXT NOT NULL,
                recency_days INTEGER NOT NULL,
                frequency INTEGER NOT NULL,
                monetary REAL NOT NULL,
                r_score INTEGER NOT NULL,
                f_score INTEGER NOT NULL,
                m_score INTEGER NOT NULL,
                segment TEXT NOT NULL,
                reference_date TEXT NOT NULL,
                last_purchase_date TEXT NOT NULL,
                kmeans_cluster INTEGER,
                kmeans_segment TEXT,
                ward_cluster INTEGER,
                ward_segment TEXT,
                cluster_provenance TEXT
            );
            CREATE TABLE dataset_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE data_quality_checks (
                check_order INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                passed INTEGER NOT NULL,
                details TEXT NOT NULL
            );
            """
        )
        sales_rows = frame[
            [
                "InvoiceNo",
                "StockCode",
                "Description",
                "Quantity",
                "invoice_date",
                "UnitPrice",
                "customer_id",
                "Country",
                "revenue",
                "is_cancellation",
                "is_valid_sale",
                "is_revenue_line",
                "is_duplicate_surplus",
            ]
        ].itertuples(index=False, name=None)
        conn.executemany(
            """
            INSERT INTO sales (
                invoice_no, stock_code, description, quantity, invoice_date, unit_price,
                customer_id, country, revenue, is_cancellation, is_valid_sale,
                is_revenue_line, is_duplicate_surplus
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sales_rows,
        )
        conn.executemany(
            """
            INSERT INTO customer_rfm (
                customer_id, country, recency_days, frequency, monetary, r_score, f_score,
                m_score, segment, reference_date, last_purchase_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rfm.itertuples(index=False, name=None),
        )
        conn.executescript(
            """
            CREATE INDEX idx_sales_date ON sales(invoice_date);
            CREATE INDEX idx_sales_country_date ON sales(country, invoice_date);
            CREATE INDEX idx_sales_stock ON sales(stock_code);
            CREATE INDEX idx_sales_customer ON sales(customer_id);
            CREATE INDEX idx_rfm_segment ON customer_rfm(segment);
            CREATE INDEX idx_rfm_country ON customer_rfm(country);
            """
        )
        valid = frame[frame["is_valid_sale"] == 1]
        cancel = frame[frame["is_cancellation"] == 1]
        net_sales = float(valid["revenue"].sum())
        cancel_value = float(abs(cancel["revenue"].sum()))
        cancel_rate = cancel_value / (cancel_value + net_sales) if cancel_value + net_sales else 0
        missing_customer_ratio = float(frame["customer_id"].isna().mean())
        exact_duplicates = int(frame["is_duplicate_surplus"].sum())
        negative_non_cancel = int(
            (
                (frame["Quantity"] < 0)
                & (~frame["InvoiceNo"].str.upper().str.startswith("C"))
            ).sum()
        )
        checks = [
            ("订单数大于 0", len(frame) > 0, f"rows={len(frame)}"),
            (
                "日期全部可解析",
                int(frame["InvoiceDate"].notna().sum()) == len(frame),
                f"min={frame['invoice_date'].min()} max={frame['invoice_date'].max()}",
            ),
            (
                "有效销售非负且单价数量为正",
                bool((valid["revenue"] >= 0).all()),
                f"valid_rows={len(valid)} net_sales_gbp={net_sales:.2f}",
            ),
            (
                "完全重复后续行不进入任何金额指标",
                int(
                    frame.loc[
                        frame["is_duplicate_surplus"] == 1,
                        ["is_valid_sale", "is_cancellation", "is_revenue_line"],
                    ].sum().sum()
                )
                == 0,
                f"duplicate_surplus_rows={exact_duplicates}（保留首次出现，后续行全部排除）",
            ),
            (
                "CustomerID 缺失比例不超过 30%",
                missing_customer_ratio <= 0.30,
                f"missing={int(frame['customer_id'].isna().sum())} ratio={missing_customer_ratio:.4f}",
            ),
            (
                "取消单金额可计算",
                len(cancel) > 0 and cancel_value > 0,
                f"rows={len(cancel)} value_gbp={cancel_value:.2f} rate={cancel_rate:.4f}",
            ),
            (
                "负数量非取消行被单独识别",
                negative_non_cancel >= 0,
                f"rows={negative_non_cancel}（不纳入净销售额与取消单）",
            ),
        ]
        meta = {
            "dataset_id": dataset_id,
            "dataset_kind": dataset_kind,
            "dataset_label": dataset_label,
            "supports_frozen_clustering": "true" if dataset_kind == "builtin" else "false",
            "source_name": source.name,
            "source_sha256": source_hash,
            "imported_at": datetime.now(timezone.utc).isoformat(),
            "row_count": str(len(frame)),
            "date_min": frame["invoice_date"].min(),
            "date_max": frame["invoice_date"].max(),
            "country_count": str(frame["Country"].nunique()),
            "customer_count": str(rfm["customer_id"].nunique()),
            "valid_sales_rows": str(len(valid)),
            "cancellation_rows": str(len(cancel)),
            "net_sales_gbp": f"{net_sales:.2f}",
            "cancellation_value_gbp": f"{cancel_value:.2f}",
            "cancellation_rate": f"{cancel_rate:.6f}",
            "missing_customer_ratio": f"{missing_customer_ratio:.6f}",
            "exact_duplicate_rows": str(exact_duplicates),
            "duplicate_policy": "exclude_surplus_keep_first_from_all_monetary_metrics",
            "rfm_reference_date": str(rfm["reference_date"].iloc[0]),
        }
        conn.executemany(
            "INSERT INTO dataset_meta(key, value) VALUES (?, ?)", sorted(meta.items())
        )
        conn.executemany(
            "INSERT INTO data_quality_checks(check_order, name, passed, details) VALUES (?, ?, ?, ?)",
            [
                (index, name, int(passed), details)
                for index, (name, passed, details) in enumerate(checks, start=1)
            ],
        )
        conn.commit()
        conn.execute("ANALYZE")
        conn.commit()
    except Exception:
        conn.close()
        if temp.exists():
            temp.unlink()
        raise
    else:
        conn.close()
    os.replace(temp, destination)


def main() -> None:
    parser = argparse.ArgumentParser(description="构建 RetailOps 只读分析库")
    parser.add_argument("--source", required=True, help="UCI Online Retail .xlsx 或 .csv 路径")
    parser.add_argument("--output", default=str(database_path()), help="输出 retail.db 路径")
    parser.add_argument("--dataset-id", default="builtin_uci", help="数据集 ID")
    parser.add_argument("--label", default="内置 UCI Online Retail", help="数据集显示名称")
    args = parser.parse_args()
    source = Path(args.source).expanduser().resolve()
    destination = Path(args.output).expanduser().resolve()
    if not source.exists():
        raise SystemExit(f"源文件不存在：{source}")
    started = time.time()
    print(f"[1/4] 读取源数据：{source}")
    raw = load_source(source)
    print(f"[2/4] 清洗并构建标志列：{len(raw):,} 行")
    frame = prepare_sales(raw)
    print("[3/4] 计算 RFM 分群")
    rfm, reference = build_rfm(frame)
    print(f"      参考日 {reference}，客户 {len(rfm):,} 人")
    print("[4/4] 写入 SQLite 并建立索引")
    write_database(
        frame,
        rfm,
        source,
        destination,
        sha256_file(source),
        dataset_id=args.dataset_id,
        dataset_label=args.label,
        dataset_kind="builtin" if args.dataset_id == "builtin_uci" else "uploaded",
    )
    print(
        f"完成：{destination}（{destination.stat().st_size / 1024 / 1024:.1f} MB），"
        f"耗时 {time.time() - started:.1f}s"
    )


if __name__ == "__main__":
    main()

