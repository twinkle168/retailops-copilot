from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Generator
from typing import Any

from dify_plugin.entities.tool import ToolInvokeMessage


def invoke_retailops_tool(
    tool: Any,
    endpoint: str,
    parameter_names: tuple[str, ...],
    tool_parameters: dict[str, Any],
) -> Generator[ToolInvokeMessage, None, None]:
    """Call one deterministic RetailOps endpoint and yield Dify messages.

    Dify 1.17 resolves a Tool YAML by loading exactly one Tool subclass from
    its source file. Keeping this as a helper (not a Tool subclass) prevents
    the imported base class from being counted as a second Tool subclass.
    """
    base_url = str(tool.runtime.credentials.get("api_base", "")).rstrip("/")
    if not base_url:
        yield tool.create_text_message("RetailOps API 地址未配置")
        return
    payload = {
        key: tool_parameters[key]
        for key in parameter_names
        if key in tool_parameters and tool_parameters[key] is not None
    }
    request = urllib.request.Request(
        f"{base_url}{endpoint}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=50) as response:
            result = json.loads(response.read().decode("utf-8"))
        yield tool.create_json_message(result)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        yield tool.create_text_message(f"RetailOps 工具返回 HTTP {exc.code}：{body}")
    except Exception as exc:
        yield tool.create_text_message(f"RetailOps 工具调用失败：{type(exc).__name__}")

