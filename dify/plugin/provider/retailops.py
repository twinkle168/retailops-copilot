from __future__ import annotations

import json
import urllib.request

from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError


class RetailopsProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict[str, str]) -> None:
        base_url = str(credentials.get("api_base", "")).rstrip("/")
        if not base_url:
            raise ToolProviderCredentialValidationError("api_base 不能为空")
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("status") != "ok":
                raise ToolProviderCredentialValidationError("RetailOps 健康检查未返回 ok")
        except ToolProviderCredentialValidationError:
            raise
        except Exception as exc:
            raise ToolProviderCredentialValidationError(
                f"无法连接 RetailOps API：{type(exc).__name__}"
            ) from exc

