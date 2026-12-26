from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000, examples=["2011 年 10 月英国净销售额是多少？"])
    session_id: str = Field(default="demo", min_length=1, max_length=80)


class ToolTrace(BaseModel):
    name: str
    arguments: dict[str, Any]
    status: Literal["ok", "error"]
    duration_ms: float
    rows: int | None = None
    error: str | None = None


class Citation(BaseModel):
    id: str
    title: str
    source: str
    anchor: str
    score: float


class AgentReply(BaseModel):
    session_id: str
    answer: str
    mode: Literal["grounded", "knowledge", "refusal", "clarify"]
    intent: str
    result_type: str | None = None
    result: dict[str, Any] | None = None
    chart: dict[str, Any] | None = None
    citations: list[Citation] = Field(default_factory=list)
    trace: list[ToolTrace] = Field(default_factory=list)
    session: dict[str, Any] = Field(default_factory=dict)
    suggestions: list[str] = Field(default_factory=list)
    latency_ms: float
    llm: dict[str, Any] = Field(default_factory=lambda: {"used": False, "provider": "local"})
    planner: dict[str, Any] = Field(default_factory=lambda: {"source": "rules", "mode": "rules"})

