from __future__ import annotations

from datetime import date, datetime
from typing import Any


class AnalyticsError(ValueError):
    """A user-correctable analytics validation error."""


def parse_date(value: str, field_name: str = "date") -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise AnalyticsError(f"{field_name} 必须是 YYYY-MM-DD 格式，收到：{value!r}") from exc


def validate_range(start_date: str, end_date: str) -> tuple[str, str]:
    start = parse_date(start_date, "start_date")
    end = parse_date(end_date, "end_date")
    if start > end:
        raise AnalyticsError("start_date 不能晚于 end_date")
    return start.isoformat(), end.isoformat()


def money(value: float) -> float:
    return round(float(value or 0), 2)


def rate(numerator: float, denominator: float) -> float:
    if not denominator:
        return 0.0
    return round(float(numerator) / float(denominator), 6)


def date_bounds(conn) -> tuple[str, str]:
    row = conn.execute(
        "SELECT MIN(substr(invoice_date, 1, 10)), MAX(substr(invoice_date, 1, 10)) FROM sales"
    ).fetchone()
    return row[0], row[1]


def ensure_dataset_range(conn, start_date: str, end_date: str) -> None:
    minimum, maximum = date_bounds(conn)
    if end_date < minimum or start_date > maximum:
        raise AnalyticsError(
            f"查询范围 {start_date} 至 {end_date} 不在数据覆盖期 {minimum} 至 {maximum} 内"
        )


def definition_payload(metric: str, exclude_cancellations: bool) -> dict[str, Any]:
    if metric == "net_sales_gbp":
        calculation = (
            "有效商品明细 Quantity × UnitPrice 汇总；排除取消订单、数量<=0、非正单价明细，"
            "以及八字段完全相同的后续重复行（保留首次出现）"
            if exclude_cancellations
            else "在净销售额基础上加入以 C 开头的取消单负数冲减，得到含取消单调整后销售额"
        )
        return {
            "metric": metric,
            "label": "净销售额" if exclude_cancellations else "含取消单调整后销售额",
            "unit": "GBP",
            "calculation": calculation,
            "exclude_cancellations": exclude_cancellations,
        }
    if metric in {"adjusted_sales_gbp", "gross_sales_gbp"}:
        return {
            "metric": "adjusted_sales_gbp",
            "label": "含取消单调整后销售额",
            "unit": "GBP",
            "calculation": (
                "有效销售明细加上 InvoiceNo 以 C 开头的取消单负数冲减；"
                "有效销售与取消单均排除八字段完全相同的后续重复行；"
                "即对 is_revenue_line=1 的明细汇总 Quantity×UnitPrice"
            ),
            "exclude_cancellations": False,
        }
    if metric == "cancellation_value_gbp":
        return {
            "metric": metric,
            "label": "取消金额",
            "unit": "GBP",
            "calculation": "InvoiceNo 以 C 开头的取消明细中，Quantity × UnitPrice 的绝对值汇总",
            "exclude_cancellations": False,
        }
    return {"metric": metric, "label": metric, "unit": "", "calculation": ""}

