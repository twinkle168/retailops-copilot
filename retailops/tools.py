from __future__ import annotations

from typing import Any, Callable

from .analytics import (
    analyze_cancellations,
    compare_periods,
    compose_report,
    generate_chart,
    query_sales_trend,
    run_rfm,
)
from .datasets import dataset_context


def _sales_trend(args: dict[str, Any]) -> dict[str, Any]:
    return query_sales_trend(
        start_date=args["start_date"],
        end_date=args["end_date"],
        group_by=args.get("group_by", "month"),
        country=args.get("country"),
        exclude_cancellations=args.get("exclude_cancellations", True),
        top_k=args.get("top_k", 10),
    )


def _compare(args: dict[str, Any]) -> dict[str, Any]:
    return compare_periods(
        current_start=args["current_start"],
        current_end=args["current_end"],
        previous_start=args["previous_start"],
        previous_end=args["previous_end"],
        country=args.get("country"),
        exclude_cancellations=args.get("exclude_cancellations", True),
        by=args.get("by", "country"),
        top_k=args.get("top_k", 8),
    )


def _rfm(args: dict[str, Any]) -> dict[str, Any]:
    return run_rfm(
        segment=args.get("segment"),
        country=args.get("country"),
        top_k=args.get("top_k", 10),
        model=args.get("model", "rules"),
    )


def _cancellations(args: dict[str, Any]) -> dict[str, Any]:
    return analyze_cancellations(
        start_date=args["start_date"],
        end_date=args["end_date"],
        group_by=args.get("group_by", "country"),
        country=args.get("country"),
        top_k=args.get("top_k", 10),
    )


def _chart(args: dict[str, Any]) -> dict[str, Any]:
    return generate_chart(
        start_date=args["start_date"],
        end_date=args["end_date"],
        chart_type=args.get("chart_type", "line"),
        group_by=args.get("group_by", "month"),
        country=args.get("country"),
        exclude_cancellations=args.get("exclude_cancellations", True),
        top_k=args.get("top_k", 10),
    )


def _report(args: dict[str, Any]) -> dict[str, Any]:
    return compose_report(
        start_date=args["start_date"],
        end_date=args["end_date"],
        country=args.get("country"),
        title=args.get("title"),
    )


TOOL_FUNCTIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "query_sales_trend": _sales_trend,
    "compare_periods": _compare,
    "run_rfm_segmentation": _rfm,
    "analyze_cancellations": _cancellations,
    "generate_chart": _chart,
    "compose_weekly_report": _report,
}


def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name not in TOOL_FUNCTIONS:
        raise ValueError(f"未知工具：{name}")
    if not isinstance(arguments, dict):
        raise ValueError("tools/call 的 arguments 必须是对象")
    payload = dict(arguments)
    dataset_id = payload.pop("dataset_id", None)
    with dataset_context(dataset_id) as record:
        result = dict(TOOL_FUNCTIONS[name](payload))
        result["dataset_id"] = record.dataset_id
        result["dataset_label"] = record.label
        result["dataset_kind"] = record.dataset_kind
        if record.dataset_kind != "builtin":
            result["dataset_notes"] = [
                "当前结果来自上传的新交易数据集；RFM 仅使用规则五分位重新计算",
                "冻结 K-Means/Ward 标签只属于内置原始数据，不适用于本数据集",
            ]
        return result


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "query_sales_trend",
        "description": (
            "查询指定日期范围内、按月份/国家/商品/天汇总的净销售额。"
            "默认排除取消订单；结果包含 GBP 金额、订单数、销量与份额。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_date": {"type": "string", "description": "YYYY-MM-DD，包含"},
                "end_date": {"type": "string", "description": "YYYY-MM-DD，包含"},
                "group_by": {
                    "type": "string", "enum": ["month", "country", "product", "day"], "default": "month",
                },
                "country": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "description": "英文国家名，可省略",
                },
                "exclude_cancellations": {"type": "boolean", "default": True},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
            },
            "required": ["start_date", "end_date"],
        },
    },
    {
        "name": "compare_periods",
        "description": "对比本期与上期的净销售额，计算差额和增长率，并返回国家或商品层面的变动驱动。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "current_start": {"type": "string"}, "current_end": {"type": "string"},
                "previous_start": {"type": "string"}, "previous_end": {"type": "string"},
                "country": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "exclude_cancellations": {"type": "boolean", "default": True},
                "by": {"type": "string", "enum": ["country", "product"], "default": "country"},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
            },
            "required": ["current_start", "current_end", "previous_start", "previous_end"],
        },
    },
    {
        "name": "run_rfm_segmentation",
        "description": "读取客户 RFM 五分位结果，返回客群人数、金额贡献、平均 R/F/M 或指定客群/国家的客户明细。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "segment": {
                    "anyOf": [
                        {
                            "type": "string",
                            "enum": ["冠军客户", "忠诚客户", "高潜新客", "流失预警", "沉睡客户", "一般维系"],
                        },
                        {"type": "null"},
                    ],
                },
                "country": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
                "model": {
                    "type": "string",
                    "enum": ["rules", "kmeans", "ward"],
                    "default": "rules",
                    "description": "规则六客群，或旧项目冻结的 K-Means/Ward 四聚类标签",
                },
            },
        },
    },
    {
        "name": "analyze_cancellations",
        "description": "分析指定周期以 C 开头取消订单的金额、取消率，以及按国家或商品分布。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_date": {"type": "string"}, "end_date": {"type": "string"},
                "group_by": {"type": "string", "enum": ["country", "product"], "default": "country"},
                "country": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
            "required": ["start_date", "end_date"],
        },
    },
    {
        "name": "generate_chart",
        "description": "返回可渲染的折线图或柱状图数据规约，不生成不受控图片；计算口径与销售工具一致。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_date": {"type": "string"}, "end_date": {"type": "string"},
                "chart_type": {"type": "string", "enum": ["line", "bar"], "default": "line"},
                "group_by": {"type": "string", "enum": ["month", "country", "product", "day"], "default": "month"},
                "country": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "exclude_cancellations": {"type": "boolean", "default": True},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
            },
            "required": ["start_date", "end_date"],
        },
    },
    {
        "name": "compose_weekly_report",
        "description": "组合销售、国家/商品 Top、取消订单和 RFM，生成带口径、建议与边界的经营报告；传入任意周/月区间。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_date": {"type": "string"}, "end_date": {"type": "string"},
                "country": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "title": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
            "required": ["start_date", "end_date"],
        },
    },
]

# Added uniformly so MCP clients, OpenAPI callers and plugin tools can address
# either the built-in dataset or an isolated uploaded dataset.
for _tool in TOOL_DEFINITIONS:
    _tool["inputSchema"]["properties"]["dataset_id"] = {
        "anyOf": [{"type": "string"}, {"type": "null"}],
        "description": (
            "可选数据集 ID。省略或 builtin_uci 使用内置 UCI 数据；"
            "上传数据使用 /datasets/upload 返回的 ds_xxx。"
        ),
        "default": None,
    }

