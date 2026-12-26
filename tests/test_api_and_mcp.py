from __future__ import annotations

import json

from fastapi.testclient import TestClient

from mcp_server.server import handle_message
from retailops.api import app
from retailops.tools import TOOL_DEFINITIONS


client = TestClient(app)


def test_health_reports_real_database_status():
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"]["meta"]["row_count"] == "541909"
    assert body["service"] == {
        "name": "retailops-tool-backend",
        "tools": 6,
        "read_only_sql": True,
    }


def test_root_exposes_only_the_tool_backend_entrypoints():
    root = client.get("/")
    assert root.status_code == 200
    assert root.json() == {
        "service": "RetailOps Copilot deterministic tool backend",
        "status": "ok",
        "health": "/api/health",
        "docs": "/docs",
        "openapi_tools": "/openapi-tools.json",
    }
    assert set(app.openapi()["paths"]) == {
        "/api/capabilities",
        "/api/health",
        "/datasets",
        "/datasets/upload",
        "/datasets/{dataset_id}",
        "/tools/analyze-cancellations",
        "/tools/compare-periods",
        "/tools/compose-weekly-report",
        "/tools/generate-chart",
        "/tools/query-sales-trend",
        "/tools/run-rfm",
    }


def test_openapi_tools_document_has_servers_and_exactly_six_tool_ids():
    response = client.get("/openapi-tools.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["servers"][0]["url"] == "http://host.docker.internal:8001"
    assert set(schema["paths"]) == {
        "/tools/query-sales-trend",
        "/tools/compare-periods",
        "/tools/run-rfm",
        "/tools/analyze-cancellations",
        "/tools/generate-chart",
        "/tools/compose-weekly-report",
    }
    operation_ids = {
        operation["operationId"]
        for path in schema["paths"].values()
        for operation in path.values()
    }
    assert operation_ids == {
        "query_sales_trend",
        "compare_periods",
        "run_rfm_segmentation",
        "analyze_cancellations",
        "generate_chart",
        "compose_weekly_report",
    }


def test_tool_route_returns_real_value_and_validates_bad_input():
    response = client.post(
        "/tools/query-sales-trend",
        json={
            "start_date": "2011-10-01",
            "end_date": "2011-10-31",
            "group_by": "country",
            "top_k": 5,
        },
    )
    assert response.status_code == 200
    assert response.json()["rows"][0]["country"] == "United Kingdom"
    assert response.json()["rows"][0]["value"] == 935404.14
    bad = client.post(
        "/tools/query-sales-trend",
        json={
            "start_date": "2011-10-31",
            "end_date": "2011-10-01",
            "group_by": "country",
            "top_k": 5,
        },
    )
    assert bad.status_code == 422
    assert "不能晚于" in bad.json()["detail"]


def test_capabilities_match_the_six_mcp_tools():
    payload = client.get("/api/capabilities").json()
    assert payload["count"] == 6
    assert [tool["name"] for tool in payload["tools"]] == [
        "query_sales_trend",
        "compare_periods",
        "run_rfm_segmentation",
        "analyze_cancellations",
        "generate_chart",
        "compose_weekly_report",
    ]


def test_mcp_handshake_list_and_call_share_the_same_tools():
    init = handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
    )
    assert init["result"]["serverInfo"]["name"] == "retailops-copilot"
    assert handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    listing = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [tool["name"] for tool in listing["result"]["tools"]]
    assert names == [tool["name"] for tool in TOOL_DEFINITIONS]
    called = handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "query_sales_trend",
                "arguments": {
                    "start_date": "2011-10-01",
                    "end_date": "2011-10-31",
                    "group_by": "country",
                    "top_k": 3,
                },
            },
        }
    )
    payload = json.loads(called["result"]["content"][0]["text"])
    assert called["result"]["isError"] is False
    assert payload["rows"][0]["value"] == 935404.14
    failed = handle_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "DROP", "arguments": {}}}
    )
    assert "工具调用失败" in failed["result"]["content"][0]["text"]


def test_mcp_tool_schemas_use_portable_anyof_for_nullable_fields():
    for tool in TOOL_DEFINITIONS:
        for name, schema in tool["inputSchema"]["properties"].items():
            assert not isinstance(schema.get("type"), list), (tool["name"], name)
            if name in {"country", "title"}:
                assert schema["anyOf"] == [{"type": "string"}, {"type": "null"}]
        if tool["name"] == "run_rfm_segmentation":
            assert tool["inputSchema"]["properties"]["segment"]["anyOf"][1] == {"type": "null"}
