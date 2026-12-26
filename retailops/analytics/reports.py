from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .cancellations import analyze_cancellations
from .common import validate_range
from .rfm import run_rfm
from .sales import compare_periods, query_sales_trend, sales_total


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.1f}%"


def compose_report(
    start_date: str,
    end_date: str,
    country: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    start_date, end_date = validate_range(start_date, end_date)
    total = sales_total(start_date, end_date, country, True)
    countries = query_sales_trend(
        start_date, end_date, "country", country, True, top_k=5
    )
    products = query_sales_trend(
        start_date, end_date, "product", country, True, top_k=5
    )
    cancellations = analyze_cancellations(
        start_date, end_date, "country", country, top_k=5
    )
    rfm = run_rfm(country=country, top_k=3)
    report_title = title or f"{start_date} 至 {end_date} 经营分析报告"
    top_country = countries["rows"][0] if countries["rows"] else None
    top_product = products["rows"][0] if products["rows"] else None
    top_segment = rfm["segments"][0] if rfm["segments"] else None
    lines = [
        f"# {report_title}",
        "",
        f"> 生成时间：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} ｜ 数据范围：{start_date} 至 {end_date} ｜ 口径：非取消有效销售，GBP",
        "",
        "## 一、经营结论",
        "",
        f"- 本期净销售额 **£{total['value']:,.2f}**，有效订单 **{total['orders']:,}** 笔，客单价 **£{total['avg_order_value']:,.2f}**。",
        f"- 取消订单金额 **£{cancellations['total_cancellation_value']:,.2f}**，取消金额率 **{cancellations['cancellation_rate'] * 100:.2f}%**。",
    ]
    if top_country:
        lines.append(
            f"- 最大销售市场是 **{top_country['label']}**，贡献 £{top_country['value']:,.2f}（{top_country['share'] * 100:.1f}%）。"
        )
    if top_product:
        lines.append(
            f"- 最畅销商品是 **{top_product['label']}**，销售额 £{top_product['value']:,.2f}。"
        )
    if top_segment:
        lines.append(
            f"- 客户金额贡献最高的客群是 **{top_segment['segment']}**，贡献 £{top_segment['monetary']:,.2f}（{top_segment['monetary_share'] * 100:.1f}%）。"
        )
    lines.extend(["", "## 二、国家 / 地区 Top 5", "", "| 排名 | 国家/地区 | 净销售额 (GBP) | 份额 |", "|---:|---|---:|---:|"])
    for row in countries["rows"]:
        lines.append(f"| {row['rank']} | {row['label']} | {row['value']:,.2f} | {row['share'] * 100:.1f}% |")
    lines.extend(["", "## 三、商品 Top 5", "", "| 排名 | 商品 | 净销售额 (GBP) | 销量 |", "|---:|---|---:|---:|"])
    for row in products["rows"]:
        lines.append(f"| {row['rank']} | {row['label']} | {row['value']:,.2f} | {row['units']:,} |")
    lines.extend(["", "## 四、取消订单观察", "", "| 排名 | 国家/地区 | 取消金额 (GBP) | 取消订单数 |", "|---:|---|---:|---:|"])
    for row in cancellations["rows"]:
        lines.append(
            f"| {row['rank']} | {row['label']} | {row['cancellation_value']:,.2f} | {row['cancellation_orders']} |"
        )
    lines.extend(["", "## 五、RFM 客群结构", "", "| 客群 | 客户数 | 客户占比 | 金额贡献 | 金额占比 |", "|---|---:|---:|---:|---:|"])
    for row in rfm["segments"]:
        lines.append(
            f"| {row['segment']} | {row['customers']:,} | {row['customer_share'] * 100:.1f}% | £{row['monetary']:,.2f} | {row['monetary_share'] * 100:.1f}% |"
        )
    actions = []
    if top_country and top_country["share"] > 0.5:
        actions.append(
            f"收入集中度较高：{top_country['label']} 占 {top_country['share'] * 100:.1f}%，建议稳定核心市场的同时复盘第二梯队市场的转化。"
        )
    if cancellations["cancellation_rate"] > 0.02:
        actions.append(
            f"取消金额率为 {cancellations['cancellation_rate'] * 100:.2f}%，建议按国家和商品继续定位高取消原因。"
        )
    at_risk = next((row for row in rfm["segments"] if row["segment"] == "流失预警"), None)
    if at_risk and at_risk["customers"]:
        actions.append(
            f"流失预警客群含 {at_risk['customers']:,} 人、历史贡献 £{at_risk['monetary']:,.2f}，可优先做召回触达。"
        )
    if not actions:
        actions.append("本期未触发集中度、取消率或流失预警阈值；建议结合下一周期继续观察。")
    lines.extend(["", "## 六、建议动作", ""])
    lines.extend(f"{index}. {text}" for index, text in enumerate(actions, start=1))
    lines.extend(
        [
            "",
            "## 口径与边界",
            "",
            "- 净销售额排除取消单、数量<=0 与单价<=0 的商品明细；金额单位为 GBP。",
            "- RFM 仅覆盖 CustomerID 非空客户，参考日为 " + str(rfm["snapshot_date"]) + "。",
            "- 原数据没有成本、库存、利润字段，本报告不包含毛利、库存或缺货结论。",
        ]
    )
    return {
        "title": report_title,
        "period": [start_date, end_date],
        "markdown": "\n".join(lines),
        "sections": {
            "summary": total,
            "top_countries": countries["rows"],
            "top_products": products["rows"],
            "cancellations": cancellations,
            "rfm": rfm,
        },
        "sources": ["sales", "customer_rfm", "knowledge_base/metric_definitions.md",
                    "knowledge_base/rfm_methodology.md"],
    }

