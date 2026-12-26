# Dify 原生节点编排版实跑报告

- 验证日期：2026-12-26（本机时区）
- Dify：`1.17.0`，本机 `http://127.0.0.1/`
- 应用：`RetailOps Copilot - dddify完整版`（advanced-chat）
- App ID：`aaa33416-b458-48af-a994-4bf358d392d8`
- Web App：`http://127.0.0.1/chat/LhPxuslRYEgFPnxG`
- 已发布版本：`version_number=13`，标记 `检查清单修复`
- 当前工作流 ID：`3c74a760-65df-4c3e-9238-dc3ca8ded989`
- Draft workflow ID：`4f2f109f-e958-46f7-be62-60978a6839af`
- Dify 数据库实存记录（含调试期）：23 次 workflow runs、191 次 node executions
- DSL：`dify/RetailOps_Native_Orchestration_v1.yml`（可导入模板）、`dify/RetailOps_Native_Orchestration_dify_1.17_export.yml`（从运行实例导出）
- 截图：`docs/screenshots/dify-upload-dataset.png`、`docs/screenshots/dify-upload-switch-builtin.png`

## 1. 这版如何落地

应用有 **26 个真实 Dify 节点**：17 个负责基础口径/数据查询链路，9 个负责上传新交易文档、校验上传响应、生成空槽位值、切换/恢复数据集和写回会话变量。Dify 画布发布前检查清单显示“所有问题均已解决”。它没有调用任何聊天代理接口；数据查询只调用 `/tools/*`，上传只调用 `/datasets/upload`。

## 2. 实际节点图

```text
开始
  ↓
原生 Code：读取会话变量，组装“本轮问题 + 历史槽位”
  ↓
原生 Question Classifier（DeepSeek deepseek-v4-flash）
  ├─ 指标口径与定义
  │    → 原生 Knowledge Retrieval（Dify 知识库，bge-m3）
  │    → LLM 口径回答（reasoning separated）
  │    → Answer
  ├─ 超出数据范围 → Answer（数据边界拒答）
  ├─ 信息不足或闲聊 → Answer（澄清模板）
  └─ 经营数据查询与报告
       → 原生 Parameter Extractor（DeepSeek）
       → 原生 Code：日期/国家/RFM 枚举校验、槽位继承、白名单路由
       → 原生 IF/ELSE（route == ok）
            ├─ false → Answer（参数/边界错误，不写会话变量）
            └─ true
                 → 原生 HTTP Request（POST {{path}}，仅 /tools/*）
                 → 原生 Code：解析 JSON、非 2xx 自检、提取排行首行主体
                 → 原生 LLM：只读工具 JSON 的中文回答
                 → 原生 Assigner：写回 8 个 Dify 会话变量
                 → Answer
```

### 基础查询 17 个节点

| # | Dify 节点类型 | 节点标题 | 职责 |
|---:|---|---|---|
| 1 | start | 开始 · 接收经营问题 | 接收 `sys.query` |
| 2 | code | 原生 Code · 组装问题与历史槽位 | 把 8 个会话变量注入本轮输入 |
| 3 | question-classifier | 问题分类 · DeepSeek | 四分类；带历史时能识别“再看 11 月” |
| 4 | knowledge-retrieval | 原生知识检索 · bge-m3 hybrid | 从 Dify 口径知识库检索 Top 4 |
| 5 | llm | 口径回答 LLM | 只依据检索片段回答 |
| 6 | answer | 输出口径解释 | 输出定义回答 |
| 7 | answer | 拒答 · 数据边界 | 库存/成本/利润等边界 |
| 8 | answer | 澄清所需条件 | 信息不足时反问 |
| 9 | parameter-extractor | 原生参数抽取 · DeepSeek | 抽取 intent/日期/国家/分组/TopK/客群 |
| 10 | code | 原生 Code · 槽位继承 + 白名单 + 路由 | 合并历史、校验、生成工具路径与 JSON |
| 11 | if-else | IF · 参数是否通过校验 | 成功路径与错误路径分流 |
| 12 | http-request | 原生 HTTP 工具 · 动态白名单端点 | 只访问 `/tools/*` |
| 13 | code | 原生 Code · 工具结果自检 | 解析工具 JSON、错误检查、提取 `last_subject` |
| 14 | llm | 数据回答 LLM · 只读工具 JSON | 基于工具事实生成中文结论 |
| 15 | assigner | 原生会话变量赋值 · 仅成功路径 | 更新 `current_*` / `last_subject` |
| 16 | answer | 输出经营分析 | 输出数据类回答 |
| 17 | answer | 输出校验/工具错误 | 输出参数或日期错误 |

### 数据集管理 9 个节点

| # | Dify 节点类型 | 节点标题 | 职责 |
|---:|---|---|---|
| 18 | http-request | 原生 HTTP · 上传并构建新数据集 | `form-data` 将 `sys.files` multipart 发到 `/datasets/upload` |
| 19 | code | 原生 Code · 上传结果校验 | 检查 HTTP 状态，解析 `dataset_id`、标签、行数、客户数、覆盖期与质量闸门 |
| 20 | if-else | IF · 新数据集是否构建成功 | 成功才进入绑定，失败只输出错误 |
| 21 | assigner | 原生 Assigner · 绑定新数据集并清空旧槽位 | 写 `active_dataset_id` 与动态覆盖期；清空旧查询槽位防串库 |
| 22 | answer | 输出 · 新数据集已激活 | 返回新数据集信息与后续提问示例 |
| 23 | answer | 输出 · 上传失败 | 说明失败原因并保持原绑定不变 |
| 24 | code | 原生 Code · 生成空槽位值 | 显式输出空字符串，避免 Assigner 使用空常量触发检查清单 |
| 25 | assigner | 原生 Assigner · 切回内置数据集 | 恢复 `builtin_uci` 与内置覆盖期并清空旧槽位 |
| 26 | answer | 输出 · 已切回内置数据 | 确认已恢复内置原始数据 |

## 3. 原生知识库

- Dataset ID：`1478441b-b581-4440-8976-d7e3d897161e`
- 名称：`RetailOps 经营口径知识库`
- 文件：`knowledge_base/` 的 5 份 Markdown 手册
- 规模：5 个文档、6,038 words、索引完成 47 个 chunks
- Embedding：`bge-m3`，provider `langgenius/ollama/ollama`
- Indexing：`high_quality`
- Retrieval：`hybrid_search`，向量权重 0.7、关键词权重 0.3，Top K=4
- 交易流水**不在** Dify 知识库中，仍由只读 SQL 工具实时计算

## 4. 会话变量

| 变量 | 用途 |
|---|---|
| `current_intent` | 上一轮成功查询意图 |
| `current_start_date` | 起始日期 |
| `current_end_date` | 结束日期 |
| `current_country` | 国家，空为全店 |
| `current_group_by` | 分组维度 |
| `current_exclude` | 是否排除取消单（字符串 true/false） |
| `current_top_k` | Top K |
| `last_subject` | 国家排行首行主体，用于“第一名/这个国家” |
| `active_dataset_id` | 当前绑定的数据集：`builtin_uci` 或上传返回的 `ds_xxx` |
| `dataset_start_date` | 当前数据集真实覆盖起始日 |
| `dataset_end_date` | 当前数据集真实覆盖截止日 |
| `dataset_label` | 当前数据集显示名 |

只有校验成功且 HTTP 工具正常返回的路径才进入 Assigner；错误路径不覆盖上一轮有效槽位。

## 5. 真实运行结果

以下结果来自 Dify Console 的 `advanced-chat/workflows/draft/run` 实际执行，以及已发布 Web App 的浏览器实测；不是只导入 DSL 未运行。

| 场景 | 实际路由 | 实跑结果 |
|---|---|---|
| 现在库存还有多少？ | out_of_scope → 拒答 Answer | 正确说明数据不含库存，无金额 |
| 净销售额怎么算？ | Knowledge Retrieval → LLM | 返回公式、有效销售四条件、GBP、排除边界；无 `[think]` 泄漏 |
| 2011 年 10 月英国净销售额是多少？ | `/tools/query-sales-trend` | **£935,404.14**；1,811 单；已排除取消单 |
| 再看 11 月。（同一 conversation） | 继承英国、月分组、排除取消单 | **£1,319,934.07** |
| 把取消订单也算进去再看。（同一 conversation） | 继承英国和 11 月，仅改 `exclude=false` | 含取消单调整后销售额 **£1,277,409.79** |
| 2011 年 10 月各国家销售额前五名是谁？ | `/tools/query-sales-trend`，country Top 5 | 前五：UK、Netherlands、France、Germany、EIRE；`last_subject=United Kingdom` |
| 第一名的客户主要是哪类？（排名追问） | `/tools/run-rfm`，rules，United Kingdom | 成功继承 `last_subject=United Kingdom` 并调用 RFM |
| 高价值客户有多少人？ | `/tools/run-rfm`，segment=冠军客户 | **941 人**，£5,741,913.58 |
| 11 月比 10 月增长了吗？ | `/tools/compare-periods` | 本期 £1,503,866.78；上期 £1,151,263.73；增长额 £352,603.05；增长率 30.6275% |
| 2011 年 10 月取消金额是多少？ | `/tools/analyze-cancellations` | 取消金额 **£81,895.50**；362 张取消单；取消率 6.6411% |
| 生成 2011 年 10 月经营报告 | `/tools/compose-weekly-report` | 成功生成含结论、国家/商品 Top、取消、RFM、边界的报告 |
| 查询 2021 年 10 月英国销售额 | Code 校验 `route=error` | 未发 HTTP；返回“不在数据覆盖期 2010-12-01 至 2011-12-09” |
| 画出 2011 年销售额最高的五个国家柱状图。 | `/tools/generate-chart` | 年范围截到 2011-12-09；返回 bar 数据并在回答中生成 Mermaid 图 |
| 已发布 Web App 真实提问 | 浏览器输入建议问题 | 页面显示“工作流运行成功 输出经营分析”和 £935,404.14；截图已保存 |

## 6. 调试中修掉的真实问题

1. Parameter Extractor 缺失字符串默认是空串、数字默认 0；所有可选字段改为有序的缺失值，才能区分“未说”与“显式 false”。
2. Code 节点输入变量名必须与函数形参完全一致，否则 Dify sandbox 报 unexpected keyword argument。
3. IF/ELSE 对字符串应使用 `is`，不是数值/布尔比较符 `=`。
4. Dify `query_sales_trend` API 的 `group_by` 白名单只有 `month/country/product/day`，不能传 `total`；Code 路由改用 `month` 且单指标 `top_k=1`。
5. “再看 11 月”等短追问必须在分类器之前注入会话变量，否则原生分类器只看短句会误判为澄清或指标定义。
6. DeepSeek 推理内容通过 LLM 节点 `reasoning_format=separated` 分离，最终 Answer 不再泄漏 `[think]` 标签。
7. “2011 年全年”要按数据截止日映射到 2011-12-09，不能请求 12-31 后被边界校验拒绝。

## 7. 当前边界

- 原生版已支持：指标定义、销售总额/排行/趋势/图表、周期对比、RFM、取消订单、经营报告、边界拒答、短追问的月份/国家/取消口径继承、越界日期报错。
- “重复行审计”数据质量专用意图目前不在原生 Parameter Extractor 路由内，会明确提示不在当前支持范围，不伪造结果。
- 原生数据分支的数字来自只读工具 JSON，LLM 被约束不得重算；Dify 侧没有额外实现独立 Python 改写重试/回退器，不把未实现能力写成已有。
- 本报告只代表当前 Dify 1.17、模型 `deepseek-v4-flash`、当前 5 份口径文档与上述实跑问题。
