# 可写进简历的真实表述

以下内容只描述当前仓库保留的 **Dify 原生编排、工具协议接入与本地落地验证**。投递前请自己重新运行测试并理解每条技术表述。

## 简历项目版本

**RetailOps Copilot：基于 Dify 原生编排的零售经营分析助理｜个人项目**

- 基于 UCI Online Retail 的 **541,909 条真实交易、38 个国家/地区和 4,338 位可识别客户**，构建 Python + SQLite + FastAPI 确定性只读工具后端；封装销售趋势、周期对比、RFM、取消订单、图表规约与经营报告 6 个白名单工具，所有金额由参数化 SQL 计算，数据库连接强制只读。
- 在 **Dify 1.17.0** 中实际编排并发布 26 节点原生 Chatflow：`Question Classifier` 六分类、Dify 原生 Knowledge Retrieval、`Parameter Extractor`、Python Code 动态日期/枚举校验与多轮槽位继承、IF 分支、原生 HTTP 工具、结果自检、LLM 表达与会话变量 Assigner，不依赖聊天代理接口；发布前检查清单已清零。
- 实现聊天内上传新交易文档：Dify 原生 HTTP multipart 上传 `.xlsx/.xlsm/.csv`，FastAPI 校验 8 个字段、按 SHA256 幂等隔离构建 SQLite 并重新计算质量闸门与规则 RFM；Assigner 将会话绑定到 `dataset_id` 和真实覆盖期，后续销售、排名、RFM 与报告自动切换；上传失败不改变原绑定，显式“切回内置数据”可恢复 `builtin_uci`。
- 将 5 份零售口径手册做成 Dify 原生知识库（47 chunks、Ollama `bge-m3` high-quality 索引、hybrid Top K=4）；口径问题只走知识检索，数据问题只调用 `/tools/*`，库存、成本、利润等不存在字段明确拒答。
- 自研并实际安装 Dify 插件 **`twinkle168/retailops 0.0.3`**：使用 Dify CLI 完成打包、项目专钥签名、公钥验签与本地 `plugin_daemon` 安装；6/6 工具经 Dify ToolManager 真实调用，英国 2011-10 净销售额返回 `£935,404.14 / 1,811 单`。
- 为 FastAPI 生成仅暴露 6 个 `/tools/*` 的专用 OpenAPI 规范并导入 Dify 自定义 Provider **`RetailOps OpenAPI`**；解析出 6 个稳定 `operationId`，实际调用 `query_sales_trend` 返回与原生工作流、插件一致的结果。
- 实现 MCP JSON-RPC `stdio` 服务，与 FastAPI 共用同一套 tools/analytics 层；用官方 **MCP Inspector 2.20.0** CLI/Web UI 验证 `initialize`、`tools/list`、`tools/call`，严格 schema 检查 **0 errors / 0 warnings across 6 tools**。
- 使用 Docker 实际构建并运行工具后端；Dify 1.17.0、插件守护进程与 26 节点应用均在本机实跑留证；当前自动化测试 **26 passed**，覆盖只读分析、多数据集上传隔离、API 工具路由、OpenAPI 工具规范、MCP schema 与协议调用。

## 面试时要说清楚的边界

- 项目当前主线是 Dify 原生编排；大模型分类、参数抽取、知识检索、表达和会话变量都在 Dify 中，FastAPI 只负责确定性计算，不保存模型 Key。
- 原生工作流支持口径、销售、对比、取消、RFM 与报告；重复行审计不在原生路由内，会明确提示不支持，不伪造结果。
- 上传的新文档只自动计算规则五分位六客群；旧项目冻结的 K-Means/Ward 标签只属于内置原始数据，上传会话明确拒绝对新客户套用旧标签。
- 原生数据分支的金额来自工具 JSON，LLM 不能重算金额；但 Dify 侧没有另写独立 Python 数字一致性重试器，不能把它写成已有能力。
- 自研插件使用本地第三方验签配置通过安装，只证明本机插件运行时、签名和工具调用链路，不代表已上架 Dify Marketplace。
- OpenAPI、插件与 MCP 是三条并列的工具接入方式，底层复用同一套 analytics 函数；它们不是三套独立业务实现。
- 所有服务均运行在本机，未做公网部署；本机 Docker 验证证据与可复现代码已归档。

## 30 秒口述版

我这个项目重点不是做一个聊天网页，而是把零售经营分析工具真正接入 Dify 和 MCP，并支持在聊天里上传新的交易数据。Dify 1.17 里我实际搭了 26 个原生节点，分类、知识库检索、参数抽取、Code 校验、上传分支、HTTP 工具、结果自检和会话变量写回都在 Dify 完成，金额由只读 SQL 工具计算。上传新 xlsx 后，后端自动隔离建库并重新计算规则 RFM；会话绑定 dataset_id 和真实覆盖期，后续查询自动分析新数据，切回内置数据后仍能查原 UCI 数据。再通过官方 MCP Inspector 2.20 用 stdio 验通六个工具，strict schema 是 0 errors、0 warnings，26 项测试全部通过。
