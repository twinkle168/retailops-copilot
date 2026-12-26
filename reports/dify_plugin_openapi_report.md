# Dify Plugin 实装与 OpenAPI 工具导入报告

- 验证时间：2026-12-26（本机时区）
- Dify：`1.17.0`
- Plugin Daemon：`0.6.10-local`（`docker-plugin_daemon-1`）
- RetailOps：`http://127.0.0.1:8001`（Docker 容器 `retailops-copilot`，healthy）

## 1. 插件打包产物

| 文件 | 大小 | SHA256 |
|---|---:|---|
| `dist/retailops-plugin.difypkg`（未签名） | 23,239 bytes | `D0A40C11D07E5CC95FE26C08310A5AF78CF3BC1D2050A363AEB54171ADEB36B6` |
| `dist/retailops-plugin-signed.difypkg`（最终安装） | 24,136 bytes | `58B6E69E9C20A537AA1791046B326918C34F3C41C3B915E9D8C30DE61ED59D49` |
| `dify/keys/retailops-public.pem`（验签公钥） | 775 bytes | — |
| `.secrets/retailops-private.pem`（私钥，Git 忽略） | 3,243 bytes | 不在仓库提交 |

实际使用的打包工具是 `docker-plugin_daemon-1` 内置的 Dify CLI：

```text
/app/commandline plugin package /tmp/retailops-plugin -o /tmp/retailops-plugin.difypkg
/app/commandline signature sign /tmp/retailops-plugin.difypkg \
  -p /tmp/retailops_signing/retailops.private.pem -c community
/app/commandline signature verify /tmp/retailops-plugin.signed.difypkg \
  -p /tmp/retailops_signing/retailops.public.pem
```

CLI 输出：`plugin packaged successfully`、`plugin signed successfully`、`plugin verified successfully`。

## 2. 本地第三方验签配置

Dify 默认 `FORCE_VERIFYING_SIGNATURE=true`，未签名自研包会被拒绝。实际采用 Dify 中间件示例同款的第三方签名配置，并通过项目内 override 文件持久化：

```text
dify/docker-compose.plugin-thirdparty.override.yml
```

```yaml
FORCE_VERIFYING_SIGNATURE: "false"
THIRD_PARTY_SIGNATURE_VERIFICATION_ENABLED: "true"
THIRD_PARTY_SIGNATURE_VERIFICATION_PUBLIC_KEYS: /app/keys/retailops-public.pem
```

项目公钥只读挂载进 `plugin_daemon`；私钥仅在 Git 忽略的 `.secrets/` 中，用于本地签名。生产环境应使用安全密钥管理或 Marketplace 官方签名，不应把本地自签配置当成公共 Marketplace 发布签名。

## 3. Dify 实际安装结果

- Plugin ID：`twinkle168/retailops`
- 版本：`0.0.3`
- Unique Identifier：`twinkle168/retailops:0.0.3@17484366fbca34ab356fb20ce2cff76372088355e28fcefbf801d8caaca07ffa`
- 验签结果：`verified=true`、`verification.authorized_category=community`
- 安装任务：`01a2b0e7-0bd1-7a1e-8243-b607d36db306`，最终 `status=success`、`message=installed`
- 插件守护进程日志：`Installed tool: retailops`，随后 `local runtime ready ... pid=410`
- Dify 已安装插件列表：`twinkle168/retailops 0.0.3 source=package`
- Tool Provider：`twinkle168/retailops/retailops`
- 凭证：`Local RetailOps API`，`api_base=http://host.docker.internal:8001`，通过插件 `RetailOpsProvider` 真实调用 `/api/health` 校验
- Dify Tool Manager 注册六个工具：
  - `query_sales_trend`
  - `compare_periods`
  - `run_rfm_segmentation`
  - `analyze_cancellations`
  - `generate_chart`
  - `compose_weekly_report`

## 4. 六个插件工具真实调用

通过 Dify `ToolManager.get_tool_runtime(...).invoke(...)` 调用插件运行时；请求经 `plugin_daemon` → 插件 Python 进程 → `host.docker.internal:8001/tools/*` → SQLite，返回真实 JSON：

| 插件工具 | 实测返回 |
|---|---|
| `query_sales_trend` | 英国 2011-10：`total_value=935404.14`、`orders=1811` |
| `compare_periods` | 英国 2011-11 vs 2011-10：`1319934.07` vs `935404.14`，`change=384529.93`，`growth_rate=0.411084` |
| `run_rfm_segmentation` | 规则冠军客户：`matched_customers=941`，`matched_monetary=5741913.58` |
| `analyze_cancellations` | 2011-10 全店：`total_cancellation_value=81895.5`，`cancellation_rate=0.066411` |
| `generate_chart` | `chart_type=bar`、标题“2011-01-01 至 2011-12-09 销售额” |
| `compose_weekly_report` | 返回 `markdown/sections/sources/title`，报告 Markdown 长度 8,481 字符 |

这说明不仅是“列表里出现插件”，而是六个插件类都已通过 Dify 插件 SDK 实例化并真实执行。

## 5. 打包/启动过程中真实修复的问题

1. Dify 1.17 manifest 要求 `created_at`，已补齐 ISO 时间。
2. 打包器要求存在 `_assets/`，已加入 `_assets/icon.svg`。
3. Dify 插件作者名不允许空格，已将 `Huang Meilin` 规范为 `twinkle168`，并同步 provider/tools YAML。
4. Tool Provider tag 必须是 Dify 枚举；`data-analysis` 非法，已改为 `finance`、`productivity`（保留 `business`）。
5. 每个工具 YAML 必须声明 `extra.python.source` 指向自己的实现文件。
6. Dify 类加载器要求每个工具源码只有一个 `Tool` 子类；原 `RetailopsTool(Tool)` 被导入后会被计为第二个子类。已重构为普通函数 `invoke_retailops_tool(...)`，六个具体工具分别直接继承 `Tool`。
7. Dify 本地自研插件必须验签；已生成项目专钥、签名、公钥验签并配置第三方验证。

## 6. OpenAPI 工具实际导入

FastAPI 原 `/openapi.json` 缺少 Dify 强制要求的 `servers` 字段，且包含非工具接口。已在 `retailops/api.py`：

- 为 FastAPI 自定义 OpenAPI 增加 `servers`，默认 `http://host.docker.internal:8001`，支持环境变量 `RETAILOPS_OPENAPI_SERVER_URL`；
- 增加 `/openapi-tools.json`，只暴露 6 个 `/tools/*` 接口；
- 为 6 个接口添加稳定 `operationId`，分别是原 MCP 工具名。

实际导入结果：

- Dify `/tool-provider/api/remote` 成功获取 `http://host.docker.internal:8001/openapi-tools.json`，HTTP 200；
- Dify OpenAPI parser 解析出 6 个工具：`query_sales_trend`、`compare_periods`、`run_rfm_segmentation`、`analyze_cancellations`、`generate_chart`、`compose_weekly_report`；
- 自定义 Tool Provider：`RetailOps OpenAPI`（数据库 ID `51ed7c38-3c2b-4f60-841b-3cda400baa7e`，type `api`，author 当前工作区账户，认证 `auth_type=none`，标签 `business/finance`）；
- Dify `/tool-provider/api/tools?provider=RetailOps OpenAPI` 返回上述六个名称；
- Dify `/tool-provider/api/test/pre` 真实调用导入后的 `query_sales_trend`：英国 2011-10、country、top1 返回 `total_value=935404.14`、`orders=1811`、`units=503311`。

## 7. UI 证据

- `docs/screenshots/dify-tools-plugin.png`：Dify “集成 → 工具插件”页面显示 `RetailOps 零售经营分析 0.0.3`，标记 `LOCAL PLUGIN`。
- `docs/screenshots/dify-tools-openapi.png`：Dify “Swagger API 作为工具”页面显示导入后的 `RetailOps OpenAPI`。
- Dify 工具页同时存在原生插件 Provider 与 OpenAPI 自定义 Provider，二者调用同一个 RetailOps FastAPI analytics 层。

## 8. 复现命令

RetailOps OpenAPI 专用规范：

```text
http://127.0.0.1:8001/openapi-tools.json
```

在已有 Dify 容器中重建插件守护进程：

```powershell
docker compose `
  -f D:\dify-main\docker\docker-compose.yaml `
  -f C:\Users\17678\Desktop\AI应用\retailops-copilot\dify\docker-compose.plugin-thirdparty.override.yml `
  up -d --no-deps plugin_daemon
```

最终可安装产物为 `dist/retailops-plugin-signed.difypkg`；若重新打包，必须用 `.secrets/retailops-private.pem` 以 `community` 类别签名。
