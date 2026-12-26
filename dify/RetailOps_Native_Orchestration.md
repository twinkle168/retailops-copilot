# Dify 原生 Chatflow 编排：设计与实装说明

**状态：已在 Dify 1.17.0 实际导入、发布并运行，不再只是蓝图。**

- 应用：`RetailOps Copilot - dddify完整版`
- App ID：`aaa33416-b458-48af-a994-4bf358d392d8`
- 发布版本：`支持上传新数据集`，`version_number=12`
- Web App：`http://127.0.0.1/chat/LhPxuslRYEgFPnxG`
- 可从运行实例导出：`dify/RetailOps_Native_Orchestration_dify_1.17_export.yml`
- 完整实跑矩阵：`reports/dify_native_orchestration_report.md`

这一版把职责显式拆在 Dify 里。“工具只负责算数，LLM 只负责理解与表达”，关键节点用 Code 或条件分支校验。实际图比最初蓝图多了“会话上下文前置 Code”“工具结果自检 Code”，并增加“上传新交易数据文件”“切回内置数据”两条数据集管理分支，共 25 个真实节点。

```text
开始
  ↓
问题分类（定义 / 销售 / 对比 / RFM / 取消 / 报告 / 超范围）
  ├─ 定义 → 知识检索 → 回答（附来源）
  ├─ 超范围 → 拒答模板（知识库 guardrails）
  └─ 数据类
       ↓
     参数提取 LLM（JSON）
       ↓
     参数校验（日期、白名单、Top K、国家枚举）
       ├─ 缺少日期 → 填入会话变量 current_start_date/current_end_date
       ├─ 本轮改口径 → 只改 exclude_cancellations
       └─ 指代“第一名”→ 读取 last_subject
       ↓
     HTTP 工具节点（FastAPI）
       ├─ query_sales_trend
       ├─ compare_periods
       ├─ run_rfm_segmentation
       ├─ analyze_cancellations
       └─ compose_weekly_report
       ↓
     结果自检（是否成功 / 空结果 / 数值字段存在）
       ├─ 失败 → 错误模板，不更新会话变量
       └─ 成功 → 更新 current_metric / 日期 / 筛选 / last_result_ref
       ↓
     回答生成 LLM（只拿工具 JSON + 检索口径）
       ↓
     结束
```

## 会话变量

说明：上图为基础查询蓝图。实际落地时 Code 还会读取 `sys.files` 与当前数据集会话变量；Question Classifier 共六类，除基础查询外还路由文件上传与切回内置数据。上传分支执行 `原生 HTTP multipart → Code 上传结果校验 → IF → Assigner`，成功后写入 `active_dataset_id / dataset_start_date / dataset_end_date / dataset_label` 并清空旧槽位；查询路由器再把 `dataset_id` 注入每个 `/tools/*` 请求。实际共 25 个节点，以 `RetailOps_Native_Orchestration_dify_1.17_export.yml` 为准。

| 变量 | 示例 | 更新规则 |
|---|---|---|
| `current_metric` | `net_sales_gbp` | 成功调用后写回 |
| `current_start_date` | `2011-10-01` | 本轮明确月份才更新 |
| `current_end_date` | `2011-10-31` | 本轮明确范围才更新 |
| `current_filter` | `exclude_cancellations=true` | “去掉/算进去取消订单”只改此槽位 |
| `current_segment` | `冠军客户` | RFM 题成功时更新 |
| `last_result_ref` | 上一轮工具输出 | 只保存成功结果 |
| `last_subject` | `United Kingdom` | 国家排行或取消国家排行的首行 |

## 参数提取 JSON

```json
{
  "intent": "sales_query",
  "metric": "net_sales_gbp",
  "start_date": "2011-10-01",
  "end_date": "2011-10-31",
  "group_by": "country",
  "country": null,
  "exclude_cancellations": true,
  "top_k": 5,
  "needs_clarification": false
}
```

提示模型：本轮未出现的字段返回 `null`，由后续代码继承会话变量；不要把未说明的字段猜成新值。“把取消订单也算进去”对应 `exclude_cancellations=false`，不是 `intent=cancellations`。

## 原生知识库

只上传 `knowledge_base/*.md`。不要上传原始交易 Excel，不要把 54 万行流水塞进向量库。分段建议按二级标题切分，Top K=3–5；本仓库实测最重要的冲突是“取消金额”与“净销售额”都会出现“取消订单”，所以检索时应在查询中保留完整指标名，并优先选择标题精确匹配的段落。

## 原生工具节点注意

1. 日期统一用 `YYYY-MM-DD`，区间两端包含。
2. `exclude_cancellations` 默认 `true`；只有用户明确说“算进去”才传 `false`。
3. 工具返回 `detail` 错误时走失败分支，不把错误文本交给回答模型“润色”。
4. 国家排行成功后，把首行 `country` 写入 `last_subject`。
5. RFM 没有时间参数，不要为了填槽位伪造日期。

