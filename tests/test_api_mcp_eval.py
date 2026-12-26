from __future__ import annotations

import json

from fastapi.testclient import TestClient

from mcp_server.server import handle_message
from retailops.api import app
from retailops.evaluation import load_questions
from retailops.tools import TOOL_DEFINITIONS


client = TestClient(app)


def test_api_health_and_overview():
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["database"]["meta"]["row_count"] == "541909"
    overview = client.get("/api/overview")
    assert overview.status_code == 200
    assert overview.json()["kpis"]["orders"] == 19960
    assert len(overview.json()["trend"]["rows"]) == 13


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


def test_api_tool_returns_real_value_and_validates_bad_input():
    response = client.post(
        "/tools/query-sales-trend",
        json={
            "start_date": "2011-10-01", "end_date": "2011-10-31",
            "group_by": "country", "top_k": 5,
        },
    )
    assert response.status_code == 200
    assert response.json()["rows"][0]["country"] == "United Kingdom"
    assert response.json()["rows"][0]["value"] == 935404.14
    bad = client.post(
        "/tools/query-sales-trend",
        json={
            "start_date": "2011-10-31", "end_date": "2011-10-01",
            "group_by": "country", "top_k": 5,
        },
    )
    assert bad.status_code == 422
    assert "不能晚于" in bad.json()["detail"]


def test_api_chat_and_reset():
    payload = {"message": "2011 年 10 月英国净销售额是多少？", "session_id": "api-test"}
    response = client.post("/api/chat", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["result"]["value"] == 935404.14
    assert body["trace"][0]["name"] == "query_sales_trend"
    reset = client.post("/api/chat/reset", json={"session_id": "api-test"})
    assert reset.json()["ok"] is True
    assert client.get("/api/sessions/api-test").json()["turn_count"] == 0


def test_api_chat_plain_returns_answer_string_for_http_nodes():
    response = client.post(
        "/api/chat/plain",
        json={"message": "净销售额怎么算？", "session_id": "api-plain-test"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "净销售额" in response.text
    assert "Quantity × UnitPrice" in response.text


def test_mcp_handshake_list_and_call_share_the_same_tools():
    init = handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
    )
    assert init["result"]["serverInfo"]["name"] == "retailops-copilot"
    assert handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    listing = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [tool["name"] for tool in listing["result"]["tools"]]
    assert names == [
        "query_sales_trend", "compare_periods", "run_rfm_segmentation",
        "analyze_cancellations", "generate_chart", "compose_weekly_report",
    ]
    called = handle_message(
        {
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {
                "name": "query_sales_trend",
                "arguments": {
                    "start_date": "2011-10-01", "end_date": "2011-10-31",
                    "group_by": "country", "top_k": 3,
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


def test_eval_set_has_50_unique_cases_and_all_gold_available(gold):
    cases = load_questions()
    assert len(cases) == 50
    assert len({case["id"] for case in cases}) == 50
    assert len(gold) == 50
    assert all(case["category"] for case in cases)
    assert sum(case["follow_up"] for case in cases) == 7
    assert sum(case["expected_intent"] == "out_of_scope" for case in cases) == 6


def test_report_results_are_internally_complete():
    result = json.loads(open("reports/evaluation_results.json", encoding="utf-8").read())
    assert result["question_count"] == 50
    assert next(v for v in result["variants"] if v["id"] == "full_local")["metrics"]["answer_accuracy"] == 1.0
    assert len(result["cases"]) == 50
    assert all(case["passed"] for case in result["cases"])

