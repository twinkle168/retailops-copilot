from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import ChatRequest, RetailOpsAgent
from .analytics import (
    analyze_cancellations,
    compose_report,
    generate_chart,
    query_sales_trend,
    run_rfm,
    sales_total,
)
from .analytics.common import AnalyticsError
from .config import REPORTS_DIR, WEB_DIR
from .db import database_status
from .rag import KnowledgeBase
from .tools import TOOL_DEFINITIONS, call_tool


app = FastAPI(
    title="RetailOps Copilot API",
    version="1.0.0",
    description=(
        "面向电商运营的零售经营分析 Agent。FastAPI 与 MCP Server 共用 analytics 函数；"
        "数据库连接强制只读，所有金额由 SQL 计算，LLM 只作为可选表达层。"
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

agent = RetailOpsAgent()
knowledge = KnowledgeBase()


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


class ResetRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=80)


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
            "agent": {
                "knowledge_passages": len(knowledge.search("RFM 客群 指标口径", top_k=20)),
                "llm_configured": agent.llm.configured,
                "planner_mode": agent.planner_mode,
                "mode": (
                    "llm-first+grounded-tools"
                    if agent.planner is not None
                    else "rules-fallback+grounded-tools"
                ),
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


@app.get("/api/overview", tags=["system"], summary="经营总览与首页图表数据")
def overview() -> dict[str, Any]:
    status = database_status()
    meta = status["meta"]
    start = meta["date_min"][:10]
    end = meta["date_max"][:10]
    total = _run(sales_total, start, end)
    trend = _run(query_sales_trend, start, end, "month", top_k=20)
    countries = _run(query_sales_trend, start, end, "country", top_k=6)
    rfm = _run(run_rfm, top_k=5)
    cancellations = _run(analyze_cancellations, start, end, "country", top_k=5)
    return {
        "meta": meta,
        "kpis": {
            "net_sales_gbp": total["value"],
            "orders": total["orders"],
            "identifiable_customers": total["customers"],
            "avg_order_value_gbp": total["avg_order_value"],
            "cancellation_rate": cancellations["cancellation_rate"],
            "cancellation_value_gbp": cancellations["total_cancellation_value"],
        },
        "trend": trend,
        "countries": countries,
        "rfm": rfm,
        "quality_checks": status["quality_checks"],
        "notes": [
            "全周期总览包含 2010-12 与 2011-12 两个不完整边界月；趋势图不能把末月变化直接归因于经营恶化。",
            "数据库以只读 URI 打开；API 和 MCP 只调用白名单分析函数，不接受任意 SQL。",
        ],
    }


@app.post("/api/chat", tags=["agent"], summary="中文经营分析对话（支持多轮上下文）")
def chat(request: ChatRequest):
    reply = agent.chat(request)
    return reply.model_dump()


@app.post(
    "/api/chat/plain",
    tags=["agent"],
    summary="Dify 等纯文本客户端使用的对话接口",
    response_class=PlainTextResponse,
)
def chat_plain(request: ChatRequest) -> PlainTextResponse:
    """Return the same grounded answer as text for HTTP nodes expecting a string body."""
    reply = agent.chat(request)
    return PlainTextResponse(reply.answer, media_type="text/plain; charset=utf-8")


@app.post("/api/chat/reset", tags=["agent"], summary="清空指定会话的上下文")
def reset_chat(request: ResetRequest) -> dict[str, Any]:
    agent.reset(request.session_id)
    return {"ok": True, "session_id": request.session_id}


@app.get("/api/sessions/{session_id}", tags=["agent"], summary="查看当前多轮上下文")
def get_session(session_id: str) -> dict[str, Any]:
    return agent.get_session(session_id)


@app.get("/api/knowledge", tags=["rag"], summary="查看进入 RAG 的知识文档")
def list_knowledge() -> dict[str, Any]:
    return {"documents": knowledge.documents(), "count": len(knowledge.documents())}


@app.get("/api/knowledge/search", tags=["rag"], summary="BM25 检索调试")
def search_knowledge(q: str, top_k: int = 3) -> dict[str, Any]:
    return {"query": q, "results": [p.to_dict() for p in knowledge.search(q, top_k=top_k)]}


@app.get("/api/evaluation", tags=["evaluation"], summary="读取最近一次真实评测结果")
def evaluation() -> dict[str, Any]:
    path = REPORTS_DIR / "evaluation_results.json"
    if not path.exists():
        return {"available": False, "message": "尚未运行评测：python scripts/run_evaluation.py"}
    return {"available": True, **json.loads(path.read_text(encoding="utf-8"))}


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


if WEB_DIR.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")


@app.get("/", include_in_schema=False)
def home():
    index = WEB_DIR / "index.html"
    if index.exists():
        return FileResponse(index)
    return {"message": "RetailOps Copilot API", "docs": "/docs"}

