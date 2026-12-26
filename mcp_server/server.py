from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retailops.tools import TOOL_DEFINITIONS, call_tool  # noqa: E402


PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "retailops-copilot", "version": "1.0.0"}


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    # JSON-RPC notifications have no id and must not receive a response.
    if request_id is None and isinstance(method, str) and method.startswith("notifications/"):
        return None
    try:
        if method == "initialize":
            return _result(
                request_id,
                {
                    "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": (
                        "RetailOps 零售经营分析工具。先查指标口径，再调用工具；"
                        "金额单位为 GBP，不允许编造库存、利润或预测值。"
                    ),
                },
            )
        if method == "ping":
            return _result(request_id, {})
        if method == "tools/list":
            return _result(request_id, {"tools": TOOL_DEFINITIONS})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str):
                return _error(request_id, -32602, "tools/call 缺少 name")
            try:
                data = call_tool(name, arguments)
                return _result(
                    request_id,
                    {
                        "content": [
                            {"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}
                        ],
                        "isError": False,
                    },
                )
            except (ValueError, KeyError, TypeError) as exc:
                return _result(
                    request_id,
                    {"content": [{"type": "text", "text": f"工具调用失败：{exc}"}], "isError": True},
                )
        return _error(request_id, -32601, f"不支持的 MCP 方法：{method}")
    except Exception as exc:
        return _error(request_id, -32603, f"内部错误：{type(exc).__name__}: {exc}")


def serve() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
            response = handle_message(message)
        except json.JSONDecodeError as exc:
            response = _error(None, -32700, f"JSON 解析失败：{exc}")
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()


def self_test() -> None:
    initialized = handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": PROTOCOL_VERSION}}
    )
    listing = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    called = handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "query_sales_trend",
                "arguments": {
                    "start_date": "2011-10-01", "end_date": "2011-10-31",
                    "group_by": "country", "top_k": 3,
                },
            },
        }
    )
    assert initialized and initialized["result"]["serverInfo"]["name"] == "retailops-copilot"
    assert listing and len(listing["result"]["tools"]) == 6
    payload = json.loads(called["result"]["content"][0]["text"])
    assert called["result"]["isError"] is False
    assert payload["rows"][0]["country"] == "United Kingdom"
    print(
        json.dumps(
            {
                "ok": True,
                "protocol": initialized["result"]["protocolVersion"],
                "tools": [tool["name"] for tool in listing["result"]["tools"]],
                "sample": {
                    "period": [payload["start_date"], payload["end_date"]],
                    "top_country": payload["rows"][0],
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RetailOps MCP stdio server")
    parser.add_argument("--self-test", action="store_true", help="不进入 stdio 循环，执行协议握手自测")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        serve()

