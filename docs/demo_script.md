# Dify 原生编排 Demo 讲解提纲

仓库不包含录屏文件；这份提纲只用于面试或作品集现场展示，主线为 **Dify 原生编排、工具协议接入、MCP 与 Docker 落地**。

## 0:00–0:20 项目定位

口播：RetailOps Copilot 的重点是让确定性经营分析工具真正进入 Dify 原生编排，而不是把聊天页面套一个后端。大模型和节点编排在 Dify，金额、排名、RFM、取消订单和报告数据由只读 SQL 工具计算。

画面：Dify 应用 `RetailOps Copilot - dddify完整版` 的 25 节点画布。

## 0:20–1:00 原生聊天链路

打开 `http://127.0.0.1/chat/LhPxuslRYEgFPnxG`，依次输入：

```text
净销售额怎么算？
2011 年 10 月英国净销售额是多少？
2011 年 10 月各国家销售额前五名是谁？
第一名的客户主要是哪类？
现在库存还有多少？
```

讲解：

- 第一题走 `Question Classifier → Knowledge Retrieval → LLM`，不调用数据工具。
- 第二题走 `Parameter Extractor → Code 白名单校验 → IF → HTTP /tools/query-sales-trend → 结果自检 → LLM`，返回 `£935,404.14`、周期、GBP 与排除取消单口径。
- 追问继续使用 Dify 会话变量保存时间、国家和口径；“第一名”解析为 United Kingdom 后走 RFM。
- 库存题走数据边界拒答，不编造金额。

## 1:00–1:30 工作流节点职责

切到 Dify 编排画布：

1. 开始 → `Code` 组装本轮问题和历史槽位 → `Question Classifier` 四分类。
2. 口径分支：原生 `Knowledge Retrieval`（5 文档、47 chunks、`bge-m3` hybrid）→ 口径 LLM → Answer。
3. 数据分支：原生 `Parameter Extractor` → `Code` 校验日期/国家/枚举与槽位继承 → IF 路由。
4. 通过后仅调用 `/tools/*`；`Code` 自检 HTTP JSON；LLM 只基于工具事实表达；Assigner 只在成功路径写回会话变量。

强调：这不是 3 节点 HTTP 套壳，分类、检索、抽取、校验、工具选择和状态写回都是真实 Dify 节点。

## 1:30–2:05 上传新交易数据并切换会话数据集

在 Web App 点击“从本地上传”，上传一份与原数据同结构、但时间范围不同的 `.xlsx` 或 `.csv`，输入“上传并切换到这个数据集”：

- 原生 HTTP 节点以 multipart/form-data 把 `sys.files` 发送到 `/datasets/upload`。
- 后端校验八个字段、日期和数值，隔离构建 `ds_xxx/retail.db`，重新计算质量闸门与规则 RFM。
- 成功 Answer 展示 `dataset_id`、行数、客户数、国家数与真实覆盖期。
- 继续问新数据中的月份/国家销售额，再问“第一名的客户主要是哪类？”，确认查询和 RFM 都使用新 `dataset_id`。
- 要求 K-Means 时明确拒绝，说明冻结聚类只属于内置原始数据。
- 说“切回内置数据”，再次查询 2011-10 英国净销售额应恢复 `£935,404.14`。

## 2:05–2:30 两条 Dify 工具接入

展示“集成 → 工具插件”：

- `RetailOps 零售经营分析 0.0.3`，`LOCAL PLUGIN`，已签名安装。
- Dify ToolManager 实际调用 6 个插件工具：销售、周期对比、RFM、取消订单、图表、报告。

展示“Swagger API 作为工具”：

- 自定义 Provider `RetailOps OpenAPI`。
- `/openapi-tools.json` 只暴露 6 个工具接口与稳定 `operationId`。
- 真实调用 `query_sales_trend` 返回 `935,404.14`。

## 2:30–2:50 MCP 验证

打开 `docs/screenshots/mcp-inspector-tools.png` 与 `mcp-inspector-tool-result.png`：

- 官方 Inspector `2.20.0` 通过 `stdio` 连接 `mcp_server/server.py`。
- `initialize / tools/list / tools/call` 全部成功。
- `tools/list --strict`：**0 errors / 0 warnings across 6 tools**。
- `tools/call query_sales_trend`：`OK`、`total_value=935404.14`、`orders=1811`。

## 2:50–3:05 工程落地

终端可执行：

```powershell
python -m pytest
docker ps --filter name=retailops-copilot
curl.exe http://127.0.0.1:8001/api/health
```

收尾：这个项目落地的是 Dify 25 节点原生编排、聊天上传新交易数据并绑定会话、Dify 插件/OpenAPI 工具接入与 MCP 协议验证；所有服务只在本机运行，证据在 `reports/` 与 `docs/screenshots/`。
