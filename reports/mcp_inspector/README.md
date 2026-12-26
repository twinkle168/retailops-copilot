# 官方 MCP Inspector 验证证据

- 验证日期：2026-12-26（本机时区）
- Inspector 包：`@modelcontextprotocol/inspector@2.20.0`（npm 官方 registry）
- Inspector CLI / Web 版本：`2.20.0`
- MCP Server：`mcp_server/server.py`
- Transport：stdio
- Server Info：`retailops-copilot` `1.0.0`

## 1. 安装方式

本机只有 Codex 随附的 `node.exe`，没有全局 npm。为保持可复现，把 npm 12.2.3 与 Inspector 2.20.0 装到 Git 忽略的 `.tools/`：

```text
.tools/npm/
.tools/inspector/node_modules/@modelcontextprotocol/inspector/
```

Inspector 官方 bin 为 `mcp-inspector`，本机实际入口：

```text
.tools/inspector/node_modules/@modelcontextprotocol/inspector/clients/launcher/build/index.js
```

版本原始输出见 `inspector_version.txt`、`inspector_cli_version.txt`。

## 2. CLI 原始证据

所有命令均通过官方 Inspector CLI 以 `--transport stdio` 实际启动当前仓库的 Python MCP Server：

```powershell
node <inspector-launcher> --cli --transport stdio `
  --cwd <repo> --format json --quiet `
  --method initialize --output reports/mcp_inspector/initialize.json `
  -- python -X utf8 mcp_server/server.py
```

### initialize

`initialize.json`：

```json
{
  "serverInfo": {"name": "retailops-copilot", "version": "1.0.0"},
  "protocolVersion": "2025-11-25",
  "capabilities": {"tools": {"listChanged": false}},
  "instructions": "RetailOps 零售经营分析工具。先查指标口径，再调用工具；金额单位为 GBP，不允许编造库存、利润或预测值。"
}
```

Inspector 客户端协商到 MCP `2025-11-25`，服务端返回 tools capability。

### tools/list --strict

`tools_list.json`（7,394 bytes）列出：

```text
query_sales_trend
compare_periods
run_rfm_segmentation
analyze_cancellations
generate_chart
compose_weekly_report
```

`tools_list.stderr.log` 为空，CLI 退出码 `0`，最终结果：**0 errors, 0 warnings across 6 tools**。

初次 strict 检查曾发现 8 个可移植性 warning：可选字段使用 JSON Schema `type: ["string","null"]`，部分把工具 schema 映射到单 `type` 方言的客户端可能不接受。已把 `retailops/tools.py` 中所有 nullable 字段改为：

```json
{"anyOf": [{"type": "string"}, {"type": "null"}]}
```

RFM `segment` 使用 `anyOf`：一个 `type:string + enum` 分支与一个 `type:null` 分支。修复后重跑 strict，warning 清零。

### tools/call：query_sales_trend

Inspector 原始返回 `tools_call_query_sales_trend.json`：

- `isError=false`
- 内容为 JSON 文本而不是 MCP protocol error
- 英国 2011-10 `total_value=935404.14`
- `rows[0].country=United Kingdom`
- `orders=1811`
- `units=503311`
- `share=1`
- CLI 退出码 `0`，stderr 为空

### tools/call：analyze_cancellations

`tools_call_analyze_cancellations.json`：

- `isError=false`
- `total_cancellation_value=81895.5`
- `cancellation_rate=0.066411`
- `cancellation_orders=362`
- CLI 退出码 `0`，stderr 为空

## 3. 官方 Web UI 证据

实际启动官方 Web UI：

```powershell
node <inspector-launcher> --web --transport stdio --cwd <repo> -- `
  python -X utf8 mcp_server/server.py
```

Inspector Web 运行在 `http://127.0.0.1:6274`；启动日志里的本地会话 token 已从证据中移除，Web 进程在截图完成后停止。

浏览器实际结果：

- `docs/screenshots/mcp-inspector-connected.png`：Inspector 2.20.0 页面显示 `retailops-copilot` Connected、STDIO、MCP `2025-11-25`，Protocol 记录 `INITIALIZE`、`NOTIFICATIONS/INITIALIZED`、`TOOLS/LIST`。
- `docs/screenshots/mcp-inspector-tools.png`：Tools 页面显示 `Tools (6)` 和六个工具。
- `docs/screenshots/mcp-inspector-tool-result.png`：在 UI 中填写 `query_sales_trend` 参数并点击 Execute Tool；右侧消息 `TOOLS/CALL query_sales_trend OK`，左侧 Result/History 显示 `total_value: 935404.14`、`value: 935404.14`、`orders: 1811`、`units: 503311`、`rank: 1`。

## 4. 证据文件

| 文件 | 内容 |
|---|---|
| `inspector_version.txt` | launcher 版本 2.20.0 |
| `inspector_cli_version.txt` | CLI 版本 2.20.0 |
| `initialize.json` | 官方 Inspector 初始化返回 |
| `tools_list.json` | 六工具完整 inputSchema |
| `tools_list.stdout.log` / `.stderr.log` | strict 检查输出与空 stderr |
| `tools_call_query_sales_trend.json` | 真实销售查询返回 |
| `tools_call_analyze_cancellations.json` | 真实取消查询返回 |
| `docs/screenshots/mcp-inspector-*.png` | 官方 Web UI 连接、六工具、真实调用结果 |

此次验证补齐了项目之前“MCP 自测有但缺官方 Inspector 证据”的缺口。
