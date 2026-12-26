# Dify 接入说明

## 交付了什么

- `RetailOps_Chatflow_v1.yml`：已经在 Dify 1.17.0 实际导入、运行并发布 v1 的 Chatflow DSL。它通过 raw JSON 请求调用 `/api/chat/plain`，输出节点直接读取 HTTP 字符串 `body`。
- `RetailOps_Chatflow_dify_1.17_export.yml`：从本机 Dify 1.17.0 重新导出的实测版本，与 v1 文件一致。
- `RetailOps_Native_Orchestration_v1.yml`：17 节点原生版可导入 DSL 生成结果。
- `RetailOps_Native_Orchestration_dify_1.17_export.yml`：从本机实际运行的原生应用导出的最终 DSL。
- `RetailOps_Native_Orchestration.md`：原生节点职责、会话变量与设计说明（已从蓝图更新为实装）。
- `../dist/retailops-plugin-signed.difypkg`：用 Dify 内置 CLI 打包、签名、验签并实际安装的 `twinkle168/retailops 0.0.3`。
- `docker-compose.plugin-thirdparty.override.yml` + `keys/retailops-public.pem`：本地第三方插件验签配置。
- FastAPI `/openapi.json` 已补 `servers`；专用 `/openapi-tools.json` 仅暴露六个 `/tools/*` 工具端点。
- `../reports/dify_plugin_openapi_report.md`：插件打包/签名/安装/六工具调用与 OpenAPI 导入/调用的完整实测记录。

## 当前验证边界

本机 Docker Desktop 和 Dify 1.17.0 已运行，Dify Web 位于 http://127.0.0.1/ ，RetailOps 容器位于 http://127.0.0.1:8001/ 。现在有**两个独立应用**：

1. `RetailOps Copilot`（原版，App ID `3e8900e1-3509-4045-8728-776871e940f6`）：`start → http-request(/api/chat/plain) → answer`，由 FastAPI Agent 完成完整 RAG/工具/数字护栏。
2. `RetailOps Copilot - dddify完整版`（App ID `aaa33416-b458-48af-a994-4bf358d392d8`，Web `http://127.0.0.1/chat/LhPxuslRYEgFPnxG`）：已实际导入、发布 `dddify完整版`（version 10）并运行，17 个 Dify 原生节点，不调用 `/api/chat/plain`。

原生版真实运行证据见 `reports/dify_native_orchestration_report.md`，截图 `docs/screenshots/dify-native-workflow.png` 和 `docs/screenshots/dify-native-chat.png`。英国 2011-10 净销售额 `£935,404.14`、2011-11 `£1,319,934.07`、含取消单调整后 `£1,277,409.79`、高价值/冠军客户 941 人等均已实跑。

此外，**自研插件与 OpenAPI 工具均已实际安装**：

- `twinkle168/retailops 0.0.3`：Dify 验签 `community`、安装任务 `success`、插件守护进程 `Installed tool: retailops` 且 runtime ready；已通过 Dify `ToolManager` 真实调用全部六个插件工具并返回真实数据。
- `RetailOps OpenAPI`：Dify 自定义 Tool Provider，成功解析六个 operationId；Dify `/tool-provider/api/test/pre` 真实调用 `query_sales_trend` 返回 `935404.14`。截图 `docs/screenshots/dify-tools-plugin.png`、`docs/screenshots/dify-tools-openapi.png`。

Dify 1.17.0 实际适配点：

1. `allowed_file_upload_methods` 使用 `local_file`，不是旧版 `local`。
2. HTTP JSON Body 使用 `type: raw-text` 的单个原始 JSON 字符串，避免旧版多 key JSON 触发 `json body type should have exactly one item`。
3. FastAPI 额外提供 `/api/chat/plain` 返回 `reply.answer` 纯文本，因为 Dify 1.17 的 HTTP 节点 `body` 是 String，不会自动拆出 JSON 的 `answer` 字段。
4. Dify `.env` 的 `SSRF_PROXY_ALLOW_PRIVATE_IPS` 与 `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS` 只放行当前 `host.docker.internal` 宿主地址；必须重建 `ssrf_proxy` 容器后生效。
5. 原生 Parameter Extractor 的可选 string 缺失值是 `""`、number 是 `0`、boolean 是 `false`；原生版用字符串参数和 Code 层区分“未提及”和“显式 false”。
6. 原生 LLM 节点设置 `reasoning_format: separated`，避免 DeepSeek 的 `<think>` 内容进入最终 Answer。
7. Question Classifier 要读取“本轮问题 + 历史槽位”的 Code 输出；“再看 11 月”若不先注入历史，会被短句分类器误判。
8. Dify 1.17 插件 manifest 需 `created_at` 和 `_assets/`；工具 YAML 需 `extra.python.source`；每个工具源码只能定义一个 `Tool` 子类。
9. Dify 开启验签时，本地自研包需用 Dify CLI 生成密钥、按 `community` 签名，并由 plugin_daemon 配置第三方公钥验证。

## 导入后的 5 步检查

1. 启动本项目：`python -m uvicorn retailops.api:app --host 0.0.0.0 --port 8001`。
2. 测试 `http://127.0.0.1:8001/api/health` 返回 `status=ok`。
3. 原版可导入 `RetailOps_Chatflow_v1.yml`；原生版可导入 `RetailOps_Native_Orchestration_v1.yml`。两者均已在当前 Dify 导入并发布。
4. 如果 Dify 运行在 Docker，把环境变量 `RETAILOPS_API_BASE` 保持为 `http://host.docker.internal:8001`；Windows 旧版 Docker 若无法解析，可在 Compose 的网络中把 `retailops` 作为服务名。
5. 在 HTTP 节点确认 JSON Body 为 `message={{#sys.query#}}`、`session_id=dify-{{#sys.user_id#}}`；在 Answer 节点选择 HTTP 响应的 `body`。若导入版本不支持 `{{#http_request.body#}}`，用界面变量选择器点选响应 Body 即可。

如果使用 Dify Cloud，本机 `localhost` 不可达，需要用 ngrok / Cloudflare Tunnel 提供 HTTPS 地址，并把 `RETAILOPS_API_BASE` 改成隧道地址。正式作品集建议录制“本机 Docker Dify + 本地 Agent”的同机演示，避免把临时隧道写进说明。

## OpenAPI 自定义工具

服务启动后，在 Dify 工具页选择“导入 OpenAPI 规范”，推荐 URL：

```text
http://host.docker.internal:8001/openapi-tools.json
```

专用规范只包含六个 `/tools/*` 接口并带 `servers`，Dify 解析后的工具名为清晰稳定的 `operationId`（如 `query_sales_trend`）。本机已实际创建名为 `RetailOps OpenAPI` 的自定义 Provider。

服务端共有 6 个业务接口：

| OpenAPI 路径 | 对应 MCP 工具 | 用途 |
|---|---|---|
| `POST /tools/query-sales-trend` | `query_sales_trend` | 销售总额、按月/国家/商品/天汇总 |
| `POST /tools/compare-periods` | `compare_periods` | 两周期差额、增长率和变动驱动 |
| `POST /tools/run-rfm` | `run_rfm_segmentation` | RFM 客群规模、金额贡献、客户 |
| `POST /tools/analyze-cancellations` | `analyze_cancellations` | 取消金额、取消率、国家/商品分布 |
| `POST /tools/generate-chart` | `generate_chart` | 折线/柱状图数据规约 |
| `POST /tools/compose-weekly-report` | `compose_weekly_report` | 组合分析生成经营报告 |

## RetailOps Copilot - dddify完整版

实际链路为 `start → code(context) → question-classifier → knowledge-retrieval/llm/answer 或 parameter-extractor → code(validator/router) → if-else → http-request(/tools/*) → code(result parser) → llm(answer) → assigner → answer`。另含 out-of-scope 与 clarify 两个独立 Answer 分支，共 17 节点。

本机原生知识库 `RetailOps 经营口径知识库`（ID `1478441b-b581-4440-8976-d7e3d897161e`）已导入 5 份 Markdown、6,038 words、47 chunks，使用 `bge-m3` high-quality 索引和 hybrid 检索（向量 0.7 / 关键词 0.3，Top K=4）。它不包含原始 54 万行交易。

实际限制：原生版的重复行审计意图尚未路由；其表达层尚无原 FastAPI Agent 的 Python `numeric_guard` 自动重试/回退。需要数字强护栏时继续使用原版，需要展示 Dify 原生节点编排时使用原生版。详细实跑矩阵见 `reports/dify_native_orchestration_report.md`。

## 自研插件

源码位于 `plugin/`；版本 `0.0.3` 已用 Dify 自带 `/app/commandline plugin package` 打成 `.difypkg`，用项目专钥签名后安装。Provider ID 为 `twinkle168/retailops/retailops`，凭证 `api_base=http://host.docker.internal:8001`，Dify 中实际注册并跑通六个工具。完整产物、SHA256、调试修复与验签配置见 `../reports/dify_plugin_openapi_report.md`。私钥只在项目根 `.secrets/`（Git 忽略），不得提交。

