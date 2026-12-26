from __future__ import annotations

from typing import Any

from ..db import read_connection, rows_as_dict
from .common import AnalyticsError, ensure_dataset_range, money, rate, validate_range
from .sales import sales_total


def analyze_cancellations(
    start_date: str,
    end_date: str,
    group_by: str = "country",
    country: str | None = None,
    top_k: int = 10,
) -> dict[str, Any]:
    start_date, end_date = validate_range(start_date, end_date)
    group_key = (group_by or "country").strip().lower()
    if group_key not in {"country", "product"}:
        raise AnalyticsError("group_by 只允许 country 或 product")
    if not isinstance(top_k, int) or not 1 <= top_k <= 50:
        raise AnalyticsError("top_k 必须是 1 到 50 的整数")
    params: list[Any] = [start_date, end_date]
    with read_connection() as conn:
        ensure_dataset_range(conn, start_date, end_date)
        where = (
            "s.is_cancellation = 1 AND substr(s.invoice_date, 1, 10) BETWEEN ? AND ?"
        )
        if country:
            where += " AND s.country = ?"
            params.append(country)
        label = (
            "s.country" if group_key == "country" else "COALESCE(s.description, s.stock_code)"
        )
        group = "s.country" if group_key == "country" else "s.stock_code, COALESCE(s.description, s.stock_code)"
        rows = rows_as_dict(
            conn.execute(
                f"""
                SELECT {label} AS label,
                       {"s.country" if group_key == "country" else "s.stock_code"} AS group_id,
                       ABS(SUM(s.revenue)) AS cancellation_value,
                       COUNT(DISTINCT s.invoice_no) AS cancellation_orders,
                       ABS(SUM(s.quantity)) AS cancelled_units
                FROM sales s
                WHERE {where}
                GROUP BY {group}
                ORDER BY cancellation_value DESC
                LIMIT ?
                """,
                params + [top_k],
            )
        )
        summary = conn.execute(
            f"""
            SELECT ABS(COALESCE(SUM(s.revenue), 0)) AS value,
                   COUNT(DISTINCT s.invoice_no) AS orders,
                   ABS(COALESCE(SUM(s.quantity), 0)) AS units
            FROM sales s WHERE {where}
            """,
            params,
        ).fetchone()
    valid_sales = sales_total(start_date, end_date, country, exclude_cancellations=True)
    cancellation_value = money(summary["value"])
    denominator = cancellation_value + valid_sales["value"]
    result_rows = []
    for index, row in enumerate(rows, start=1):
        result_rows.append(
            {
                group_key: row["label"],
                "label": row["label"],
                "group_id": row["group_id"],
                "rank": index,
                "cancellation_value": money(row["cancellation_value"]),
                "cancellation_orders": row["cancellation_orders"],
                "cancelled_units": int(row["cancelled_units"] or 0),
            }
        )
    return {
        "metric": "cancellation_value_gbp",
        "group_by": group_key,
        "start_date": start_date,
        "end_date": end_date,
        "country": country,
        "total_cancellation_value": cancellation_value,
        "cancellation_orders": summary["orders"],
        "cancelled_units": int(summary["units"] or 0),
        "valid_net_sales": valid_sales["value"],
        "cancellation_rate": rate(cancellation_value, denominator),
        "rows": result_rows,
        "definition": {
            "metric": "cancellation_value_gbp",
            "label": "取消金额",
            "unit": "GBP",
            "calculation": (
                "取消单为 InvoiceNo 以 C 开头的明细；取消金额取 Quantity×UnitPrice 的绝对值。"
                "取消率 = 取消金额 / (取消金额 + 非取消有效净销售额)。"
            ),
        },
        "notes": [
            "取消订单数按 InvoiceNo 去重",
            "未把 Quantity<0 且 InvoiceNo 不以 C 开头的库存调整行计入取消订单",
        ],
    }

