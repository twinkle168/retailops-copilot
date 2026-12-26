# RetailOps Copilot：Dify 原生编排的零售经营分析助理

> 用 Dify 原生节点完成理解、检索、校验、工具调用与表达；Python / SQL 只负责确定性算数。

RetailOps Copilot 是一个面向零售经营分析的垂直 AI 应用。仓库主线只有一条：**Dify 1.17.0 的 26 节点原生 Chatflow**。问题分类、知识检索、参数抽取、Code 校验、条件分支、新交易文件上传、HTTP 工具、结果自检、回答表达和会话变量写回都在 Dify 中完成。

同一套只读分析工具还分别接入了 **Dify 插件**、**OpenAPI 自定义工具** 与 **MCP Server**，用于验证工具层的可复用性与协议落地。仓库不包含另建的前端聊天页面，交互入口是 Dify 自己的 Web App。

![在 Dify 中上传新交易文件并切换数据集](docs/screenshots/dify-upload-dataset.png)

## 真实落地结果

| 项目 | 当前状态 |
|---|---|
| Dify 应用 | `RetailOps Copilot - dddify完整版`，App ID `aaa33416-b458-48af-a994-4bf358d392d8` |
| 发布版本 | `检查清单修复`，`version_number=13` |
| Web App | `http://127.0.0.1/chat/LhPxuslRYEgFPnxG` |
| 原生编排 | **26 个真实 Dify 节点**；支持上传新交易文档并绑定当前会话；检查清单 0 问题；不是 HTTP 聊天代理套壳 |
| 原生知识库 | 5 份口径手册、**47 chunks**、`bge-m3` high-quality 索引、hybrid Top K=4 |
| 数据后端 | Docker 容器 `retailops-copilot` healthy；SQLite 只读；**541,909 行**、38 个国家/地区、4,338 位可识别客户 |
| 确定性工具 | 6 个 `POST /tools/*`；参数化 SQL；无任意 SQL 工具 |
| 自研插件 | `twinkle168/retailops 0.0.3` 已打包、签名、验签、安装；ToolManager 实际调用 **6/6** 工具成功 |
| OpenAPI | `RetailOps OpenAPI` 自定义 Provider 解析 6 个稳定 `operationId`，并真实调用 `query_sales_trend` |
| MCP | 官方 Inspector **2.20.0** 通过 `stdio` 验证 initialize / tools/list / tools/call；strict **0 errors / 0 warnings across 6 tools** |
| 自动化测试 | **26 passed**：分析工具、多数据集隔离上传、API、OpenAPI 工具规范、MCP 协议与 schema |

所有结果来自本机真实运行；没有公网部署，也没有把本地自签插件写成 Marketplace 已上架。

## 架构

```text
                              ┌─────────────────────────────────────┐
                              │            Dify 1.17.0              │
                              │                                     │
  用户上传新交易文件 ────────► │  26 节点原生 Chatflow               │
                              │  ├─ Code：组装本轮问题 + 历史槽位   │
                              │  ├─ Question Classifier 四分类      │
                              │  ├─ 原生 Knowledge Retrieval         │
                              │  ├─ 原生 Parameter Extractor         │
                              │  ├─ Code：校验 / 继承 / 白名单路由  │
                              │  ├─ IF → 原生 HTTP Request           │
                              │  ├─ Code：工具结果自检               │
                              │  ├─ LLM：只读工具 JSON 表达          │
                              │  ├─ Assigner：成功才写回会话变量     │
                              │  └─ 上传分支：隔离建库 + 会话绑定    │
                              └────────────────┬────────────────────┘
                                               │ POST /tools/*
                    ┌──────────────────────────┼──────────────────────────┐
                    │                          │                          │
           Dify 插件 Provider          Dify OpenAPI Provider        MCP 客户端
        twinkle168/retailops 0.0.3    RetailOps OpenAPI       官方 Inspector 2.20.0
                    │                          │                          │
                    └──────────────────────────┼──────────────────────────┘
                                               ▼
                                 FastAPI 工具后端 :8001
                       /tools/query-sales-trend      /tools/compare-periods
                       /tools/run-rfm                /tools/analyze-cancellations
                       /tools/generate-chart         /tools/compose-weekly-report
                                               │
                                      Python analytics 白名单函数
                                               │ 只读连接 PRAGMA query_only=ON
                                               ▼
                                  SQLite：UCI Online Retail 交易库
```

职责边界：

- **Dify**：意图分类、口径 RAG、参数抽取、节点编排、模型表达、会话变量与最终回答。
- **工具后端**：日期/枚举校验后的确定性计算，所有金额、订单数、客户数、取消额和 RFM 指标均由参数化 SQL 得出。
- **插件 / OpenAPI / MCP**：只是同一套工具的不同协议入口，不是三套重复业务实现。

## Dify 原生 26 节点

```text
开始
  → Code：读取会话变量，组装问题与历史槽位
  → Question Classifier（指标口径 / 数据查询 / 超范围 / 澄清）
      ├─ 指标口径 → 原生 Knowledge Retrieval → 口径 LLM → Answer
      ├─ 超范围 → 数据边界拒答 Answer
      ├─ 信息不足或闲聊 → 澄清 Answer
      ├─ 上传新交易数据文件 → 原生 HTTP multipart → Code 校验上传结果
      │                         → IF → Assigner 绑定 dataset_id/覆盖期并清空旧槽位
      │                         → 成功 Answer / 失败 Answer
      ├─ 切回内置数据 → Assigner 恢复 builtin_uci 与内置覆盖期 → Answer
      └─ 数据查询 → 原生 Parameter Extractor
                      → Code：日期/国家/枚举校验 + 槽位继承 + 白名单路由
                      → IF route == ok
                          ├─ false → 参数/边界错误 Answer（不写状态）
                          └─ true → 原生 HTTP Request（仅 /tools/*）
                                      → Code：解析结果、自检错误与首行主体
                                      → LLM：只依据工具事实表达
                                      → Assigner：成功路径写回会话变量
                                      → Answer
```

关键设计：

- **先查说明书再回答**：口径问题走 Dify 原生知识库，不把 54 万行交易灌进向量库。
- **槽位继承**：把本轮问题与 `current_intent / current_start_date / current_end_date / current_country / current_group_by / current_exclude / current_top_k / last_subject` 一起交给分类器和参数抽取器。
- **指代解析**：如“第一名的客户主要是哪类？”将上次国家排行首行主体 `United Kingdom` 解析为 RFM 查询对象。
- **失败保护**：参数校验、HTTP 工具或结果自检失败时不执行成功路径，也不覆盖已有会话变量。
- **只读事实**：工具返回结构化 JSON，LLM 只表达，不计算金额。
- **上传隔离**：`sys.files` 由 Dify 原生 HTTP 节点以 multipart 发送到 `/datasets/upload`；相同文件按 SHA256 幂等去重。
- **动态覆盖期**：上传成功后 `active_dataset_id / dataset_start_date / dataset_end_date / dataset_label` 写入会话变量；后续所有工具请求携带 `dataset_id`，日期边界不再写死。
- **不会串库**：上传新数据或切回内置数据时清空旧时间、国家与查询槽位；上传失败不改变当前绑定。
- **RFM 边界**：上传数据只按新客户重新计算规则五分位六客群；冻结 K-Means/Ward 只保留给内置原始数据。

上传格式与原数据相同：`InvoiceNo, StockCode, Description, Quantity, InvoiceDate, UnitPrice, CustomerID, Country`，支持 `.xlsx / .xlsm / .csv`，默认最大 100 MB。实跑样例 `new_sales_2024.xlsx` 被构建为 `ds_3d24cbc0d340ac26`：64 行、2024-01-05 至 2024-03-25、20 位客户、3 个国家、质量闸门 7/7。随后同会话查询 2024 年 3 月英国净销售额返回 `1027.0 GBP`；再问“第一名的客户主要是哪类？”会基于新数据计算规则 RFM；显式说“切回内置数据”后再次查询 2011-10 英国净销售额仍返回 `935,404.14`。

详细节点说明见 [dify/RetailOps_Native_Orchestration.md](dify/RetailOps_Native_Orchestration.md)，实跑矩阵见 [reports/dify_native_orchestration_report.md](reports/dify_native_orchestration_report.md)。

## 6 个确定性工具

| HTTP 路径 | operationId / MCP / 插件工具名 | 用途 |
|---|---|---|
| `POST /tools/query-sales-trend` | `query_sales_trend` | 销售总额、月度趋势、国家/商品/天排行 |
| `POST /tools/compare-periods` | `compare_periods` | 两周期差额、增长率与变动驱动 |
| `POST /tools/run-rfm` | `run_rfm_segmentation` | 规则五分位六客群，或冻结 K-Means/Ward 四客群 |
| `POST /tools/analyze-cancellations` | `analyze_cancellations` | 取消金额、取消率、国家/商品分布 |
| `POST /tools/generate-chart` | `generate_chart` | 可核验的折线/柱状图数据规约 |
| `POST /tools/compose-weekly-report` | `compose_weekly_report` | 组合销售、国家/商品、取消与 RFM 的经营报告 |

实跑代表结果：

- 英国 2011-10 净销售额：`£935,404.14`，有效订单 `1,811` 笔。
- 英国 2011-11 净销售额：`£1,319,934.07`；相对 2011-10 增长 `41.1%`。
- 2011-10 全店取消金额：`£81,895.50`，取消率 `6.64%`。
- 规则 RFM 冠军客户：`941` 人，贡献 `£5,741,913.58`。

## Dify 插件、OpenAPI 与 MCP 证据

### 1. 自研 Dify 插件

- 源码：[dify/plugin/](dify/plugin/)
- 可安装产物：[dist/retailops-plugin-signed.difypkg](dist/retailops-plugin-signed.difypkg)
- 插件 ID：`twinkle168/retailops`，版本 `0.0.3`
- 已实际验签并以 `community` 类别安装到本地 `plugin_daemon`
- Dify ToolManager 已实际调用全部 6 个工具并返回真实 JSON

![Dify 插件已安装](docs/screenshots/dify-tools-plugin.png)

### 2. OpenAPI 自定义工具

- 专用规范：`http://127.0.0.1:8001/openapi-tools.json`
- 只暴露 6 个 `/tools/*` 路径，带 `servers` 与稳定 `operationId`
- Dify 自定义 Provider：`RetailOps OpenAPI`
- 已通过 Dify 实际调用 `query_sales_trend`，返回英国 2011-10 `total_value=935404.14`、`orders=1811`

![RetailOps OpenAPI Provider](docs/screenshots/dify-tools-openapi.png)

完整打包、验签、六工具调用与 OpenAPI 解析记录见 [reports/dify_plugin_openapi_report.md](reports/dify_plugin_openapi_report.md)。

### 3. 官方 MCP Inspector

- 服务：[mcp_server/server.py](mcp_server/server.py)，JSON-RPC `stdio`
- 与 FastAPI 共用 `retailops.tools` / `retailops.analytics`
- 官方 `@modelcontextprotocol/inspector@2.20.0` 已完成 CLI 与 Web UI 验证
- `tools/list --strict`：**0 errors, 0 warnings across 6 tools**
- `tools/call query_sales_trend`：`isError=false`，495 ms，`total_value=935404.14`

![MCP Inspector 工具列表](docs/screenshots/mcp-inspector-tools.png)

![MCP Inspector 真实调用结果](docs/screenshots/mcp-inspector-tool-result.png)

原始 JSON、stderr/stdout 与复现命令见 [reports/mcp_inspector/README.md](reports/mcp_inspector/README.md)。

## 快速开始

### 1. 启动确定性工具后端

```powershell
# 若本机已有 data/retail.db
.\start.ps1

# 或使用 Docker
docker compose up -d --build
```

检查：

```powershell
curl.exe http://127.0.0.1:8001/api/health
curl.exe http://127.0.0.1:8001/openapi-tools.json
```

健康检查应返回 `status=ok`、`row_count=541909`、`tools=6`、`upload_enabled=true`。根路径 `GET /` 只返回 API 入口信息，Swagger 位于 `http://127.0.0.1:8001/docs`。多数据集接口为 `POST /datasets/upload`、`GET /datasets`、`GET /datasets/{dataset_id}`。

### 2. 导入 Dify 原生应用

1. 在 Dify 1.17.0 导入 [dify/RetailOps_Native_Orchestration_v1.yml](dify/RetailOps_Native_Orchestration_v1.yml)。
2. 重新选择工作区可用的 DeepSeek 模型，绑定 `RetailOps 经营口径知识库`，或按 [knowledge_base/](knowledge_base/) 五份手册重新建库。
3. 确认工作流环境变量 `RETAILOPS_API_BASE=http://host.docker.internal:8001`。
4. 发布后打开 Web App，先问“净销售额怎么算？”，再问“2011 年 10 月英国净销售额是多少？”。

从运行实例重新导出的 DSL 位于 [dify/RetailOps_Native_Orchestration_dify_1.17_export.yml](dify/RetailOps_Native_Orchestration_dify_1.17_export.yml)。

### 3. 导入 OpenAPI / 安装插件 / 验证 MCP

- OpenAPI 导入 URL：`http://host.docker.internal:8001/openapi-tools.json`
- 插件安装包：[dist/retailops-plugin-signed.difypkg](dist/retailops-plugin-signed.difypkg)
- MCP 自检：`python mcp_server\server.py --self-test`
- 插件本地第三方验签配置：[dify/docker-compose.plugin-thirdparty.override.yml](dify/docker-compose.plugin-thirdparty.override.yml)

## 工程结构

```text
retailops/
  analytics/          # 只读 SQL、RFM、取消订单、图表规约与报告
  api.py              # FastAPI：健康检查、6 个 /tools/*、专用 OpenAPI
  tools.py            # 工具白名单与 MCP / 插件共用定义
  db.py / config.py   # 只读 SQLite 连接与数据版本检查
mcp_server/server.py  # MCP JSON-RPC stdio 服务
dify/
  plugin/             # 自研 Dify 插件源码
  RetailOps_Native_Orchestration*.yml
  RetailOps_Native_Orchestration.md
dify/keys/            # 插件验签公钥（私钥不提交）
dist/                 # 未签名与已签名 .difypkg
knowledge_base/       # 5 份口径与边界手册
eval/gold.json        # 独立标准答案，用于验证分析工具
reports/              # Dify 原生、插件 / OpenAPI、MCP Inspector 实跑证据
docs/                 # 截图、简历表述与面试讲解提纲
tests/                # 26 项 pytest
scripts/build_db.py   # 从 UCI Online Retail xlsx 构建只读 SQLite
```

## 测试

```powershell
python -m pytest
```

当前 **26 项测试全部通过**：

- 数据库完整性、质量闸门与独立标准答案对照；
- 销售、对比、取消、RFM、图表与报告确定性计算；
- 上传新 `.xlsx/.csv` 自动建库、隔离查询、SHA256 幂等、非法 schema 拒绝与上传数据 RFM 边界；
- FastAPI `/tools/*` 真值返回与非法参数校验；
- 专用 OpenAPI 仅暴露 6 个工具与稳定 `operationId`；
- MCP `initialize / tools/list / tools/call`、错误处理与 nullable schema 可移植性。

## 验证边界

- Dify 版本与本机实跑证据对应当前工作区；模型供应商凭证只保存在本机 Dify / `.env`，不入库。
- 原生版支持口径、销售、对比、取消、RFM 与报告；重复行审计不在原生路由内，会明确提示不支持。
- Dify 侧 LLM 只依据工具事实表达，但未实现独立 Python 数字改写重试器，不夸大护栏能力。
- 插件采用本地第三方验签配置，只在本机验证通过，不代表已上架 Marketplace。
- 所有服务只绑定本机，不提供公网部署。
