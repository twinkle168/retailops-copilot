# Dify 原生编排接入说明

仓库只保留 **`RetailOps Copilot - dddify完整版`** 这一条 Dify 主线。它不是在 Dify 里套一个 HTTP 聊天壳，而是把问题分类、知识检索、参数抽取、校验、新交易文件上传、工具调用、结果自检、表达和会话变量写回都放在 Dify 原生节点中完成。

## 交付物

- `RetailOps_Native_Orchestration_v1.yml`：可由脚本重建的 25 节点原生编排模板。
- `RetailOps_Native_Orchestration_dify_1.17_export.yml`：从本机 Dify 1.17.0 运行实例导出的 DSL。
- `RetailOps_Native_Orchestration.md`：节点职责、会话变量、结果自检与路由说明。
- `plugin/`：自研 Dify 插件源码，注册 6 个零售分析工具。
- `../dist/retailops-plugin-signed.difypkg`：最终签名插件包；未签名包同时保留用于校验构建产物。
- `keys/retailops-public.pem` 与 `docker-compose.plugin-thirdparty.override.yml`：本地第三方插件验签配置；私钥只在 Git 忽略的 `.secrets/`。
- `../reports/dify_native_orchestration_report.md`：原生应用的实跑矩阵。
- `../reports/dify_upload_dataset_report.md`：Dify 聊天上传新交易数据、会话绑定、追问与切回内置数据的端到端记录。
- `../reports/dify_plugin_openapi_report.md`：插件安装、ToolManager 六工具调用与 OpenAPI 导入实跑记录。

## 当前运行实例

- Dify：`1.17.0`，本机 `http://127.0.0.1/`
- 应用：`RetailOps Copilot - dddify完整版`
- App ID：`aaa33416-b458-48af-a994-4bf358d392d8`
- Web App：`http://127.0.0.1/chat/LhPxuslRYEgFPnxG`
- 已发布版本：`version_number=12`，标记 `支持上传新数据集`
- 节点数：25
- 原生知识库：5 份口径文档、47 chunks、`bge-m3` high-quality 索引与 hybrid 检索

实际链路：

```text
开始
  → 原生 Code：读取会话变量，组装本轮问题 + 历史槽位
  → Question Classifier（4 类）
      ├─ 指标口径 → Knowledge Retrieval → LLM → Answer
      ├─ 超出范围 → Answer（边界拒答）
      ├─ 澄清/闲聊 → Answer（澄清模板）
      ├─ 上传新交易文件 → 原生 HTTP multipart → Code 校验 → IF
      │                     → Assigner 绑定 dataset_id/覆盖期并清空旧槽位 → Answer
      ├─ 切回内置数据 → Assigner 恢复 builtin_uci → Answer
      └─ 数据查询 → Parameter Extractor
                      → Code：日期/国家/枚举校验 + 槽位继承 + 白名单路由
                      → IF
                          ├─ 校验失败 → Answer（不写会话变量）
                          └─ 通过 → HTTP Request（仅 /tools/*）
                                      → Code：结果自检
                                      → LLM：只读工具 JSON 生成回答
                                      → Assigner：仅成功路径写回会话变量
                                      → Answer
```

## 工具后端边界

Dify 只调用 FastAPI 的确定性只读工具：

| HTTP 路径 | OpenAPI operationId / MCP 工具名 | 用途 |
|---|---|---|
| `POST /tools/query-sales-trend` | `query_sales_trend` | 销售额、趋势、国家/商品/天排行 |
| `POST /tools/compare-periods` | `compare_periods` | 两周期差额、增长率与驱动 |
| `POST /tools/run-rfm` | `run_rfm_segmentation` | 规则五分位或冻结 K-Means/Ward RFM |
| `POST /tools/analyze-cancellations` | `analyze_cancellations` | 取消金额、取消率与分布 |
| `POST /tools/generate-chart` | `generate_chart` | 可核验的折线/柱状图数据规约 |
| `POST /tools/compose-weekly-report` | `compose_weekly_report` | 多工具组合经营报告 |

工具后端不提供聊天接口，也不保存模型密钥。参数化 SQL 在只读 SQLite 连接上运行，没有任意 SQL 工具。

## 导入后的检查

1. 启动工具后端：`python -m uvicorn retailops.api:app --host 0.0.0.0 --port 8001`。
2. 访问 `http://127.0.0.1:8001/api/health`，应返回 `status=ok`、`row_count=541909`、`tools=6`、`upload_enabled=true`。
3. 在 Dify 导入 `RetailOps_Native_Orchestration_v1.yml`，选择或重新绑定模型与本地知识库。
4. 确认环境变量 `RETAILOPS_API_BASE=http://host.docker.internal:8001`；该地址只在 Docker 内访问宿主机工具服务时使用，不涉及公网部署。
5. 用“净销售额怎么算？”检查知识检索分支，用“2011 年 10 月英国净销售额是多少？”检查参数抽取、Code 校验、HTTP 工具和结果表达分支。
6. 在 Web App 点击“从本地上传”，选择与原数据同结构的 `.xlsx / .xlsm / .csv`，附带一句“上传并切换到这个数据集”。成功后会返回 `dataset_id`、真实覆盖期和行数；这个会话后续查询自动使用新数据。
7. 同会话说“切回内置数据”可恢复 `builtin_uci`；新开会话默认也是内置数据。

## OpenAPI 工具

启动后端后，Dify 可导入：

```text
http://host.docker.internal:8001/openapi-tools.json
```

该规范只暴露 6 个 `/tools/*` 接口，带稳定 `operationId` 与 `servers`。本机已创建自定义 Provider `RetailOps OpenAPI`，解析出 6 个工具，并真实调用 `query_sales_trend` 返回英国 2011-10 净销售额 `935,404.14`、订单 `1,811`。

## 自研插件

插件 ID 为 `twinkle168/retailops`，版本 `0.0.3`，最终安装包为 `../dist/retailops-plugin-signed.difypkg`。已通过 Dify ToolManager 真实调用全部 6 个插件工具，返回真实销售、取消、RFM 与报告数据。完整打包、签名、安装和调用记录见 `../reports/dify_plugin_openapi_report.md`。

## 已知边界

- 原生版支持指标口径、销售查询、周期对比、取消订单、RFM 与经营报告；重复行审计不在原生路由内，会明确提示不支持。
- 数据分支的金额来自只读工具 JSON；LLM 只负责表达。Dify 侧未复刻独立 Python 数字改写重试器。
- 本地插件采用项目专钥签名与第三方公钥验签，只在本机 Dify 验证通过，不代表已上架 Dify Marketplace。
- 所有服务只绑定本机，不提供公网部署。
