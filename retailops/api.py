from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, Field

from .analytics.common import AnalyticsError
from .db import database_status
from .tools import TOOL_DEFINITIONS, call_tool


app = FastAPI(
    title="RetailOps Copilot API",
    version="1.0.0",
    description=(
        "RetailOps Copilot 的确定性只读分析工具层，供 Dify 原生编排、Dify 插件、"
        "OpenAPI 与 MCP Server 共用。数据库连接强制只读，所有金额由 SQL 计算。"
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _custom_openapi() -> dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    # Dify's OpenAPI tool importer requires at least one server entry. Docker
    # deployments reaching this service from Dify use host.docker.internal.
    schema["servers"] = [{
        "url": os.getenv("RETAILOPS_OPENAPI_SERVER_URL", "http://host.docker.internal:8001").rstrip("/"),
        "description": "RetailOps FastAPI (reachable from Dify Docker)",
    }]
    app.openapi_schema = schema
    return schema


app.openapi = _custom_openapi  # type: ignore[method-assign]

class SalesTrendRequest(BaseModel):
    start_date: str = Field(examples=["2011-10-01"])
    end_date: str = Field(examples=["2011-10-31"])
    group_by: str = Field(default="country", examples=["country"])
    country: str | None = None
    exclude_cancellations: bool = True
    top_k: int = Field(default=5, ge=1, le=100)


class CompareRequest(BaseModel):
    current_start: str
    current_end: str
    previous_start: str
    previous_end: str
    country: str | None = None
    exclude_cancellations: bool = True
    by: str = "country"
    top_k: int = Field(default=5, ge=1, le=50)


class RfmRequest(BaseModel):
    segment: str | None = None
    country: str | None = None
    top_k: int = Field(default=10, ge=1, le=100)
    model: str = Field(default="rules", pattern="^(rules|kmeans|ward)$")


class CancellationRequest(BaseModel):
    start_date: str
    end_date: str
    group_by: str = "country"
    country: str | None = None
    top_k: int = Field(default=5, ge=1, le=50)


class ChartRequest(BaseModel):
    start_date: str
    end_date: str
    chart_type: str = "line"
    group_by: str = "month"
    country: str | None = None
    exclude_cancellations: bool = True
    top_k: int = Field(default=10, ge=1, le=100)


class ReportRequest(BaseModel):
    start_date: str
    end_date: str
    country: str | None = None
    title: str | None = None


def _run(function, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return function(*args, **kwargs)
    except (AnalyticsError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/health", tags=["system"], summary="数据库与工具健康检查")
def health() -> dict[str, Any]:
    try:
        status = database_status()
        return {
            "status": "ok",
            "database": status,
            "service": {
                "name": "retailops-tool-backend",
                "tools": len(TOOL_DEFINITIONS),
                "read_only_sql": True,
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/openapi-tools.json", include_in_schema=False)
def openapi_tools() -> dict[str, Any]:
    """OpenAPI document restricted to the six deterministic Dify tool routes."""
    schema = app.openapi()
    filtered = {key: value for key, value in schema.items() if key != "paths"}
    filtered["paths"] = {
        path: item for path, item in schema.get("paths", {}).items()
        if path.startswith("/tools/")
    }
    return filtered


@app.get("/api/capabilities", tags=["system"], summary="工具清单（与 MCP tools/list 一致）")
def capabilities() -> dict[str, Any]:
    return {"tools": TOOL_DEFINITIONS, "count": len(TOOL_DEFINITIONS)}


# Tool routes intentionally mirror the names in MCP tools/list.
@app.post(
    "/tools/query-sales-trend",
    tags=["tools"],
    operation_id="query_sales_trend",
    summary="Query sales totals, rankings or trends",
    description="Query GBP net or adjusted sales by month, country, product or day.",
)
def api_sales_trend(request: SalesTrendRequest) -> dict[str, Any]:
    return _run(call_tool, "query_sales_trend", request.model_dump())


@app.post(
    "/tools/compare-periods",
    tags=["tools"],
    operation_id="compare_periods",
    summary="Compare two periods",
    description="Compare GBP sales between two inclusive periods and return growth and drivers.",
)
def api_compare(request: CompareRequest) -> dict[str, Any]:
    return _run(call_tool, "compare_periods", request.model_dump())


@app.post(
    "/tools/run-rfm",
    tags=["tools"],
    operation_id="run_rfm_segmentation",
    summary="Run RFM segmentation",
    description="Query rule-based or frozen K-Means/Ward RFM segments for identifiable customers.",
)
def api_rfm(request: RfmRequest) -> dict[str, Any]:
    return _run(call_tool, "run_rfm_segmentation", request.model_dump())


@app.post(
    "/tools/analyze-cancellations",
    tags=["tools"],
    operation_id="analyze_cancellations",
    summary="Analyze cancellation orders",
    description="Query cancellation value, cancellation rate and country or product distribution.",
)
def api_cancellations(request: CancellationRequest) -> dict[str, Any]:
    return _run(call_tool, "analyze_cancellations", request.model_dump())


@app.post(
    "/tools/generate-chart",
    tags=["tools"],
    operation_id="generate_chart",
    summary="Generate chart data",
    description="Return a verifiable line or bar chart data specification from SQL aggregates.",
)
def api_chart(request: ChartRequest) -> dict[str, Any]:
    return _run(call_tool, "generate_chart", request.model_dump())


@app.post(
    "/tools/compose-weekly-report",
    tags=["tools"],
    operation_id="compose_weekly_report",
    summary="Compose an operating report",
    description="Combine sales, country/product rankings, cancellations and RFM into one report.",
)
def api_report(request: ReportRequest) -> dict[str, Any]:
    return _run(call_tool, "compose_weekly_report", request.model_dump())


@app.get("/", include_in_schema=False)
def home():
    return {
        "service": "RetailOps Copilot deterministic tool backend",
        "status": "ok",
        "health": "/api/health",
        "docs": "/docs",
        "openapi_tools": "/openapi-tools.json",
    }

