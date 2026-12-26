from __future__ import annotations

from typing import Any

from ..db import read_connection, rows_as_dict
from .common import (
    AnalyticsError,
    definition_payload,
    ensure_dataset_range,
    money,
    rate,
    validate_range,
)


GROUP_COLUMNS = {
    "month": ("substr(invoice_date, 1, 7)", "month"),
    "country": ("country", "country"),
    "product": ("stock_code", "stock_code"),
    "day": ("substr(invoice_date, 1, 10)", "day"),
}


def _sales_filter(exclude_cancellations: bool, alias: str = "s") -> str:
    if exclude_cancellations:
        return f"{alias}.is_valid_sale = 1"
    return f"{alias}.is_revenue_line = 1"


def _country_clause(country: str | None, params: list[Any], alias: str = "s") -> str:
    if not country:
        return ""
    params.append(_resolve_country(country))
    return f" AND {alias}.country = ?"


def _resolve_country(country: str) -> str:
    needle = country.strip().lower()
    with read_connection() as conn:
        exact = conn.execute(
            "SELECT DISTINCT country FROM sales WHERE lower(country) = ?", (needle,)
        ).fetchone()
        if exact:
            return exact[0]
        fuzzy = conn.execute(
            "SELECT country, COUNT(*) n FROM sales WHERE lower(country) LIKE ? "
            "GROUP BY country ORDER BY n DESC LIMIT 1",
            (f"%{needle}%",),
        ).fetchone()
    if fuzzy:
        return fuzzy[0]
    raise AnalyticsError(f"数据中没有国家/地区“{country}”")


def country_names() -> list[str]:
    with read_connection() as conn:
        return [row[0] for row in conn.execute("SELECT DISTINCT country FROM sales ORDER BY country")]


def sales_total(
    start_date: str,
    end_date: str,
    country: str | None = None,
    exclude_cancellations: bool = True,
) -> dict[str, Any]:
    start_date, end_date = validate_range(start_date, end_date)
    params: list[Any] = [start_date, end_date]
    with read_connection() as conn:
        ensure_dataset_range(conn, start_date, end_date)
        where = (
            f"{_sales_filter(exclude_cancellations)} AND substr(s.invoice_date, 1, 10) "
            "BETWEEN ? AND ?"
        )
        where += _country_clause(country, params)
        row = conn.execute(
            f"""
            SELECT COALESCE(SUM(s.revenue), 0) AS value,
                   COUNT(DISTINCT s.invoice_no) AS orders,
                   COUNT(DISTINCT s.customer_id) AS customers,
                   COUNT(*) AS line_items,
                   ROUND(COALESCE(SUM(s.revenue), 0) /
                         NULLIF(COUNT(DISTINCT s.invoice_no), 0), 2) AS avg_order_value
            FROM sales s
            WHERE {where}
            """,
            params,
        ).fetchone()
    return {
        "metric": "net_sales_gbp" if exclude_cancellations else "adjusted_sales_gbp",
        "value": money(row["value"]),
        "orders": row["orders"],
        "customers": row["customers"],
        "line_items": row["line_items"],
        "avg_order_value": money(row["avg_order_value"]),
        "start_date": start_date,
        "end_date": end_date,
        "country": country,
        "definition": definition_payload(
            "net_sales_gbp" if exclude_cancellations else "adjusted_sales_gbp",
            exclude_cancellations,
        ),
        "notes": [
            "统计周期为 start_date 至 end_date，两端均包含",
            "客户数仅统计 CustomerID 非空且去重后的客户",
        ],
    }


def query_sales_trend(
    start_date: str,
    end_date: str,
    group_by: str = "month",
    country: str | None = None,
    exclude_cancellations: bool = True,
    top_k: int = 10,
) -> dict[str, Any]:
    start_date, end_date = validate_range(start_date, end_date)
    group_key = (group_by or "month").strip().lower()
    if group_key not in GROUP_COLUMNS:
        raise AnalyticsError("group_by 只允许：month、country、product、day")
    if not isinstance(top_k, int) or not 1 <= top_k <= 100:
        raise AnalyticsError("top_k 必须是 1 到 100 的整数")

    expression, output_key = GROUP_COLUMNS[group_key]
    params: list[Any] = [start_date, end_date]
    with read_connection() as conn:
        ensure_dataset_range(conn, start_date, end_date)
        where = (
            f"{_sales_filter(exclude_cancellations)} AND substr(s.invoice_date, 1, 10) "
            "BETWEEN ? AND ?"
        )
        where += _country_clause(country, params)
        select_label = "s.stock_code" if group_key == "product" else expression
        inner_group = (
            "s.stock_code, COALESCE(s.description, s.stock_code)"
            if group_key == "product"
            else expression
        )
        sql = f"""
            SELECT {select_label} AS label,
                   {expression if group_key != "product" else "s.stock_code"} AS group_id,
                   SUM(s.revenue) AS value,
                   COUNT(DISTINCT s.invoice_no) AS orders,
                   SUM(s.quantity) AS units
            FROM sales s
            WHERE {where}
            GROUP BY {inner_group}
            ORDER BY {"label ASC" if group_key in {"month", "day"} else "value DESC"}
            {"LIMIT ?" if group_key in {"country", "product"} else ""}
        """
        query_params = list(params)
        if group_key in {"country", "product"}:
            query_params.append(top_k)
        rows = rows_as_dict(conn.execute(sql, query_params))
        if group_key == "product":
            # The display label is the most frequent description for that StockCode
            # inside the same filtered scope; the stable join key remains StockCode.
            description_sql = f"""
                SELECT s.description
                FROM sales s
                WHERE {where} AND s.stock_code = ? AND s.description IS NOT NULL
                GROUP BY s.description
                ORDER BY COUNT(*) DESC, s.description ASC
                LIMIT 1
            """
            for row in rows:
                description_row = conn.execute(
                    description_sql, params + [row["group_id"]]
                ).fetchone()
                row["label"] = (
                    description_row[0] if description_row and description_row[0] else row["group_id"]
                )
        total = conn.execute(
            f"SELECT COALESCE(SUM(s.revenue), 0) FROM sales s WHERE {where}", params
        ).fetchone()[0]

    result_rows = [
        {
            output_key: row["label"],
            "label": row["label"],
            "group_id": row["group_id"],
            "value": money(row["value"]),
            "orders": row["orders"],
            "units": int(row["units"] or 0),
            "share": rate(row["value"], total),
        }
        for row in rows
    ]
    for index, row in enumerate(result_rows, start=1):
        row["rank"] = index
    return {
        "metric": "net_sales_gbp" if exclude_cancellations else "adjusted_sales_gbp",
        "group_by": group_key,
        "start_date": start_date,
        "end_date": end_date,
        "country": country,
        "exclude_cancellations": exclude_cancellations,
        "top_k": top_k if group_key in {"country", "product"} else None,
        "total_value": money(total),
        "rows": result_rows,
        "definition": definition_payload(
            "net_sales_gbp" if exclude_cancellations else "adjusted_sales_gbp",
            exclude_cancellations,
        ),
        "notes": [
            "份额 = 当前分组销售额 / 当前筛选范围总销售额",
            "商品按 StockCode 分组，并展示该商品编码在筛选范围内出现次数最多的描述",
        ],
    }


def compare_periods(
    current_start: str,
    current_end: str,
    previous_start: str,
    previous_end: str,
    country: str | None = None,
    exclude_cancellations: bool = True,
    by: str = "country",
    top_k: int = 8,
) -> dict[str, Any]:
    start_a, end_a = validate_range(previous_start, previous_end)
    start_b, end_b = validate_range(current_start, current_end)
    if not isinstance(top_k, int) or not 1 <= top_k <= 50:
        raise AnalyticsError("top_k 必须是 1 到 50 的整数")
    by_key = (by or "country").strip().lower()
    if by_key not in {"country", "product"}:
        raise AnalyticsError("compare_periods 的 by 只允许 country 或 product")
    previous = sales_total(start_a, end_a, country, exclude_cancellations)
    current = sales_total(start_b, end_b, country, exclude_cancellations)
    breakdown = query_sales_trend(
        start_b, end_b, by_key, country, exclude_cancellations, top_k=100
    )
    prev_breakdown = query_sales_trend(
        start_a, end_a, by_key, country, exclude_cancellations, top_k=100
    )
    prev_map = {row["group_id"]: row for row in prev_breakdown["rows"]}
    drivers = []
    for row in breakdown["rows"]:
        old = prev_map.get(row["group_id"], {"value": 0.0, "label": row["label"]})
        change = money(row["value"] - old["value"])
        drivers.append(
            {
                **row,
                "previous_value": money(old["value"]),
                "change": change,
                "growth_rate": rate(change, old["value"]) if old["value"] else None,
            }
        )
    drivers.sort(key=lambda item: item["change"])
    current_val, previous_val = current["value"], previous["value"]
    delta = money(current_val - previous_val)
    return {
        "metric": current["metric"],
        "current": current,
        "previous": previous,
        "change": delta,
        "growth_rate": rate(delta, previous_val) if previous_val else None,
        "direction": "增长" if delta > 0 else ("下降" if delta < 0 else "持平"),
        "by": by_key,
        "drivers": drivers[:top_k],
        # Keep the complete, deterministically sorted driver set for diagnosis:
        # negative slices explain declines, while `all_drivers` also contains the
        # largest positive contributors needed when the overall change is growth.
        "all_drivers": drivers,
        "definition": current["definition"],
        "notes": ["增长率 =(本期-上期)/上期；上期为 0 时不计算增长率"],
    }


def compare_country_sales(
    start_date: str,
    end_date: str,
    countries: list[str],
    exclude_cancellations: bool = True,
) -> dict[str, Any]:
    start_date, end_date = validate_range(start_date, end_date)
    if not isinstance(countries, list) or not 2 <= len(countries) <= 10:
        raise AnalyticsError("compare_country_sales 需要 2 到 10 个国家/地区")
    resolved: list[str] = []
    for country in countries:
        canonical = _resolve_country(country)
        if canonical not in resolved:
            resolved.append(canonical)
    if len(resolved) < 2:
        raise AnalyticsError("国家对比至少需要两个不同国家/地区")
    params: list[Any] = [start_date, end_date, *resolved]
    placeholders = ",".join("?" for _ in resolved)
    with read_connection() as conn:
        ensure_dataset_range(conn, start_date, end_date)
        rows = rows_as_dict(
            conn.execute(
                f"""
                SELECT s.country,
                       SUM(s.revenue) AS value,
                       COUNT(DISTINCT s.invoice_no) AS orders,
                       COUNT(DISTINCT s.customer_id) AS customers
                FROM sales s
                WHERE {_sales_filter(exclude_cancellations)}
                  AND substr(s.invoice_date, 1, 10) BETWEEN ? AND ?
                  AND s.country IN ({placeholders})
                GROUP BY s.country
                ORDER BY value DESC, s.country ASC
                """,
                params,
            )
        )
    values = {
        row["country"]: {
            "label": row["country"],
            "country": row["country"],
            "value": money(row["value"]),
            "orders": row["orders"],
            "customers": row["customers"],
        }
        for row in rows
    }
    missing = [country for country in resolved if country not in values]
    if missing:
        raise AnalyticsError(f"以下国家在查询范围内没有有效销售：{', '.join(missing)}")
    ranked = sorted(values.values(), key=lambda row: (-row["value"], row["country"]))
    for index, row in enumerate(ranked, start=1):
        row["rank"] = index
    difference = money(ranked[0]["value"] - ranked[1]["value"])
    ratio = round(ranked[0]["value"] / ranked[1]["value"], 4) if ranked[1]["value"] else None
    return {
        "metric": "net_sales_gbp" if exclude_cancellations else "adjusted_sales_gbp",
        "start_date": start_date,
        "end_date": end_date,
        "countries": resolved,
        "exclude_cancellations": exclude_cancellations,
        "rows": ranked,
        "winner": ranked[0],
        "runner_up": ranked[1],
        "difference": difference,
        "ratio": ratio,
        "definition": definition_payload(
            "net_sales_gbp" if exclude_cancellations else "adjusted_sales_gbp",
            exclude_cancellations,
        ),
        "notes": [
            "对比使用同一统计周期和同一取消订单口径",
            "差额 = 第一名销售额 - 第二名销售额；倍数 = 第一名 / 第二名",
        ],
    }


def generate_chart(
    start_date: str,
    end_date: str,
    chart_type: str = "line",
    group_by: str = "month",
    country: str | None = None,
    exclude_cancellations: bool = True,
    top_k: int = 10,
) -> dict[str, Any]:
    chart_key = (chart_type or "line").strip().lower()
    if chart_key not in {"line", "bar"}:
        raise AnalyticsError("chart_type 只允许 line 或 bar")
    data = query_sales_trend(
        start_date, end_date, group_by, country, exclude_cancellations, top_k
    )
    return {
        "chart_type": chart_key,
        "title": f"{start_date} 至 {end_date} 销售额",
        "x": [row["label"] for row in data["rows"]],
        "series": [
            {
                "name": data["definition"]["label"],
                "unit": "GBP",
                "data": [row["value"] for row in data["rows"]],
            }
        ],
        "source": {
            "metric": data["metric"],
            "period": [start_date, end_date],
            "group_by": group_by,
            "country": country,
            "exclude_cancellations": exclude_cancellations,
        },
        "definition": data["definition"],
    }

