# RetailOps Copilot：零售经营分析 Agent

> 给电商老板配一个会查口径、会查账、会看指标、会写经营报告，同时知道自己“不知道什么”的 AI 分析助理。

这是一个面向 AI 应用开发 / Agent / RAG 岗位的垂直个人项目。它复用 UCI Online Retail 的 **541,909 条真实交易**与已有 RFM 分群成果，把“中文提问 → 口径检索 → 参数规划 → 只读计算 → 多轮追问 → 经营报告 → 真实评测”做成了一条可运行、可复现的闭环。

核心原则只有一句：**LLM 只负责理解和表达，Python / SQL 负责算数，RAG 负责查规则，协议适配层负责把同一套工具接给不同客户端。**

![经营分析台首页](docs/screenshots/dashboard.png)

## 它解决什么问题

业务人员问“10 月英国销售额”时，一个只会聊天的模型很容易答错三件事：净销售额有没有排除取消单、金额单位是什么、去年同期不存在的日期会不会继续编。RetailOps Copilot 的处理方式是：

1. 先确定用户问的是指标定义、经营数据、RFM、取消订单、报告还是超范围问题。
2. 从知识库检索“净销售额 / 取消率 / RFM”的口径，而不是把 54 万行交易塞进向量库。
3. 把日期、国家、分组维度、Top K 与取消订单规则转成受控参数，调用只读 SQL 工具。
4. 记住上一轮的时间、国家、维度和口径；例如“第一名客户主要是哪类”会自动把第一名解析成 United Kingdom。
5. 回答时给出金额、周期、GBP、口径与来源；库存、利润、供应商、未来确定销量等问题明确拒答。

## 已经真实验证的能力

| 能力 | 当前实现 |
|---|---|
| 数据底座 | 真实导入 541,909 行；38 个国家/地区；4,338 个可识别 RFM 客户；SQLite 约 106 MB |
| 安全查询 | 只读 URI + `query_only=ON`；日期与分组白名单；全部参数化 SQL；无任意 SQL 工具 |
| 分析工具 | 6 个：销售趋势/排行、周期对比、RFM、取消订单、图表规约、经营报告 |
| RAG | 5 份手册切成 25 个章节；BM25 + Ollama `bge-m3` dense + RRF hybrid 三模式；Ollama 故障自动回退 BM25；回答附文档/段落引用 |
| Agent | DeepSeek `deepseek-v4-flash` 输出受限 JSON 做 LLM-first 规划；Python 白名单校验，失败回退规则；支持多轮、经营诊断证据链、拒答 |
| 表达层护栏 | 改写后自动校验数字与日期：金额、百分比、计数只能来自已核验草稿/工具 JSON；失败带差异重试一次，再失败丢弃改写并回退草稿 |
| 客户模型 | 六类规则五分位 RFM + 旧项目冻结的 K-Means k=4（755 高价值核心客）与 Ward k=4（825 高价值核心客） |
| 接口 | FastAPI 前端与 Swagger；MCP JSON-RPC `initialize / tools/list / tools/call`，与 API 共用 analytics |
| 评测 | 固定 50 题本地消融 + 50 题真实 LLM 表达层 + 38 题开发盲测 + 26 题 V2 盲测 + 38 题检索召回对照；Token、延迟、回退均有记录 |
| 自动化测试 | **70 项 pytest 全部通过**（当前 Python 3.12 / Windows 环境） |
| Dify | 两个 Chatflow 已发布（原版 HTTP v1 + 17 节点原生版）；**自研插件 0.0.3 已签名安装并通过 Dify ToolManager 实跑 6 个工具**；**OpenAPI 自定义工具 `RetailOps OpenAPI` 已导入并真实调用** |

## 先看真实结果

以下数字来自 `python scripts/run_evaluation.py` 的实际运行，不是先写好的宣传数字。固定题库 50 题，标准值由 pandas 从只读交易表按独立筛选/分组代码计算，不调用被测 `analytics` 函数。

| 本地可复现方案 | 综合答对率 | 意图准确率 | 工具选择 | 数值准确率 | 口径/引用 | 多轮继承 | 拒答准确率 | P50 | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| RAG-only | 26.0% | 98.0% | 0.0% | 0.0% | 100.0% | 0.0% | 100.0% | 0.9 ms | 1.3 ms |
| Tools-only（关闭知识引用与边界） | 2.0% | 100.0% | 100.0% | 100.0% | 0.0% | 0.0% | 0.0% | 285.1 ms | 2965.7 ms |
| **RAG + Tools + Memory（确定性本地链路）** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **311.0 ms** | **2975.3 ms** |

如何理解这张表：

- **100% 只代表这 50 道固定题与当前数据版本**。生产容器默认启用 LLM-first；关闭 API Key 时，同一套服务会降级为确定性规则规划器。
- RAG-only 能把定义题和边界题答对，但没有工具时不能给出真实经营数字。
- Tools-only 数字算得对，但没有知识引用与拒答边界时，口径、边界和报告类任务不能通过。
- 完整链路把两边的优点合起来，并真实跑通 7 个多轮追问。
- 固定 50 题主要衡量旧有确定性链路是否回归；新增的未见问法泛化成绩见下方两组保留测试。

### 未见问法真实对照

这组评测专门使用固定 50 题里没有的口语、省略、同义词、相对时间、复杂对比和经营诊断。LLM 版本**关闭回答润色**，只启用 DeepSeek 结构化规划，因此提升来自理解与参数规划，不是文风。

| 数据集 | 规则规划器综合 | DeepSeek 规划器综合 | LLM 意图 | LLM 工具 | LLM 数值 | LLM P95 | Tokens / 回退 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 38 题开发盲测（首轮后修通用缺陷） | 63.2% | **100.0%** | 100.0% | 100.0% | 100.0% | 5.63 s | 56,230 / 1 |
| **26 题全新 V2 盲测（独立冻结）** | **61.5%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **5.55 s** | **40,788 / 0** |

报告：`reports/holdout_report.md`、`reports/holdout_v2_blind_report.md`。100% 只代表这两套有限盲测，不宣称开放世界无限问法永不失败；但相较旧规则规划器 61.5%，根因差距已有可复现量化证据。

### LLM 表达层、数字一致性与真实成本

为隔离表达层变量，下面固定 BM25，真实调用 DeepSeek 跑 50 题及 9 个上下文轮次，覆盖规划、SQL 工具、回答改写、数字校验全链路：

| 方案 | 综合答对率 | 意图 | 工具 | 参数 | 数值 | 引用 | 多轮 | 拒答 | 末轮 P50 | 末轮 P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 本地模板基线 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 279.5 ms | 2753.4 ms |
| LLM 规划 + LLM 表达 + 数字校验 | 98.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 5414.5 ms | 12813.6 ms |

- 49/50 通过。唯一计入失败的是 D08“哪些记录不计入净销售额”：模型把草稿改成了“订单号以 C 开头的记录不计入 / 数量≤0 / 单价≤0”，业务含义正确，但自动化验收要求原句“不以 C 开头”，因此仍如实记 1 题失败，不改成 100%。
- 真实调用共 59 个 chat 轮次：规划器成功 57 次、规则回退 1 次；规划 Tokens **94,419**，表达 Tokens **147,658**，合计 **242,077**。
- 52 个进入表达层的轮次中，数字/日期一致性校验首轮通过 **47 次（90.4%）**；拦截 5 次（补造刻度/派生数字、日期改法不一致等），带差异纠错重写后 **5 次全部通过**，最终回退草稿 0 次，表达 API 异常 0 次。单元测试另外验证两次都失败时会丢弃改写并回退草稿。
- 这组数字说明表达层不是“零成本、零风险”：延迟和 Token 显著增加，而且固定字面验收会把语义正确的改写记错。数字一致性护栏只能约束数字/日期，不能证明语义或因果正确。

完整证据见 [reports/expression_evaluation_report.md](reports/expression_evaluation_report.md) 与 `reports/expression_evaluation_results.csv`。

完整报告见 [reports/evaluation_report.md](reports/evaluation_report.md)，逐题证据见 [reports/evaluation_results.csv](reports/evaluation_results.csv)。

对话页会把当前时间、国家、分组、取消口径、工具调用和延迟同时展示出来；评测页直接读取真实评测 JSON：

![多轮对话与工具轨迹](docs/screenshots/dashboard-chat.png)

![固定题库真实评测](docs/screenshots/evaluation.png)

## 架构

![RetailOps Copilot 架构](docs/architecture.svg)

```text
中文用户问题
   ↓
RetailOps Agent（FastAPI / Web）
   ├─ 1. 识别意图与多轮槽位
   ├─ 2. BM25 + bge-m3 dense + RRF 混合检索指标口径与边界
   ├─ 3. 调用 6 个白名单工具
   └─ 4. 生成带周期、GBP、口径与引用的回答
          ↓                         ↓
   FastAPI Tool Gateway         MCP stdio Server
          └──────────┬──────────────┘
                 同一套 analytics
                     ↓
        只读 SQLite + customer_rfm
```

原始交易流水只进入 SQLite；知识库只有口径、数据字典、RFM 方法、分析手册和 guardrails。FastAPI、MCP、Dify 包装都只调用 `retailops.analytics`，没有两份业务计算逻辑。

## 三分钟演示路径

```text
用户：净销售额怎么算？
助理：从知识库解释定义、排除规则、单位与回答要求，不调用交易工具。

用户：2011 年 10 月英国净销售额是多少？
助理：调用 query_sales_trend，返回 £935,404.14、1,811 个有效订单，并注明周期、重复行排除规则和 GBP。

用户：2011 年 10 月各国家销售额前五名是谁？
用户：把取消订单也算进去再看。
用户：去掉取消订单再看。
用户：第一名的客户主要是哪类？
助理：继承 10 月和国家分组，只更新取消单口径；最后自动定位 United Kingdom 并调用 RFM。

用户：现在库存还有多少？
助理：当前数据没有库存字段，无法回答；不猜测一个数字。
```

更详细的录屏分镜见 [docs/demo_script.md](docs/demo_script.md)。

## 一键启动

### 环境

- Python 3.11+（本项目实测 Python 3.12）
- 原始数据：`Online Retail(1).xlsx`（UCI Online Retail）
- 运行本项目不必配置 LLM Key
- 可选混合检索：Ollama + `bge-m3`；未启动 Ollama 时自动回退 BM25

把原始 Excel 放到 `data/raw/Online Retail.xlsx`。当前工作区已经生成 `data/retail.db`，可直接启动；Git 不提交 26 MB 原始表与 106 MB 数据库，只保留导入脚本和可复现说明。

### Windows PowerShell

```powershell
cd C:\Users\17678\Desktop\AI应用\retailops-copilot
python -m pip install -r requirements.txt
.\start.ps1
```

首次运行或换电脑后，如数据库不存在：

```powershell
.\start.ps1 -Source "..\outputs\Online Retail(1).xlsx"
```

打开：

- 演示台：http://127.0.0.1:8001
- Swagger：http://127.0.0.1:8001/docs
- 健康检查：http://127.0.0.1:8001/api/health

> 当前电脑的 `8000` 端口已被旧骨架服务占用，因此本项目默认用 `8001`，不修改或终止旧进程。换机器可用 `-Port 8000`。

### 手动构建数据库

```powershell
python scripts\build_db.py --source "..\outputs\Online Retail(1).xlsx"
```

实测读取 Excel、清洗、计算 RFM、写入 106.1 MB SQLite 并建索引约 46 秒。

若要从旧项目冻结成果恢复 K-Means/Ward 标签：

```powershell
python scripts\attach_cluster_labels.py --labels "C:\Users\17678\Desktop\data_mining\给A_Ward与主k会签包\formal_cluster_labels_k4.csv"
```

脚本会校验 4,338 个 CustomerID、R、F 全量对齐，并把 Monetary 政策差异写入 `dataset_meta`；不会修改销售额口径。

### Docker

```powershell
New-Item -ItemType Directory -Force .\data\raw
Copy-Item "..\outputs\Online Retail(1).xlsx" ".\data\raw\Online Retail.xlsx"
docker compose up --build
```

本机 Docker Desktop 已实际构建并运行：`retailops-copilot` 为 `healthy`。镜像内保留 106.7 MB 种子库，首次启动复制到 Docker 命名卷 `retailops_data`，SQLite 在 Linux VM 原生文件系统执行；这修复了 Windows 绑定挂载导致诊断 SQL 超过 60 秒的 I/O 长尾。若构建上下文中没有 `retail.db`，则需按上面步骤提供 `data/raw/Online Retail.xlsx`，启动时会自动重建。

Compose 默认在容器里启用 `hybrid` 检索、`bge-m3`、`host.docker.internal:11434`、LLM-first 规划与 LLM 表达。最终容器实测：

- 容器内 `KnowledgeBase.search()` 返回 `('bm25', 'dense')` 双路命中；把 Ollama 地址指向不可达端口时返回 `('bm25',)`，证明自动降级生效。
- `/api/chat` 询问“英国十一月销售额是多少？”返回 `1319934.07`，`planner.source=llm`、`llm.used=true`、`numeric_validation.passed=true`，回答包含 `£1,319,934.07`。

## 关键技术实现

### 1. 数据与口径

原表 541,909 行中的关键质量事实：

- 2010-12-01 08:26 至 2011-12-09 12:50，共 13 个自然月；首尾月不完整，报告中明确提醒。
- `InvoiceNo` 以 `C` 开头的是 9,288 行取消交易。
- 135,080 条明细缺失 `CustomerID`（24.92%）；它们计入全店销售额，但不进入客户级 RFM。
- 1,336 行数量为负但订单号不以 C 开头，作为退货/坏账/库存调整单独识别，不计入默认净销售额与取消订单。
- 2,517 行非正单价、1,454 条缺失描述保留为数据质量信息。

`sales` 表保留原始字段并增加可审计标志：

```text
is_cancellation  = InvoiceNo 以 C 开头
is_valid_sale    = 非取消 且 Quantity > 0 且 UnitPrice > 0
is_revenue_line  = is_valid_sale 或 is_cancellation
revenue          = Quantity × UnitPrice
```

- **净销售额（默认）**：`is_valid_sale=1` 的 `revenue` 汇总，GBP。
- **含取消单调整后销售额**：`is_revenue_line=1` 的 `revenue` 汇总，即净销售额加取消单负数冲减。
- **取消金额**：C 开头取消明细的 `abs(revenue)`；取消率 = 取消金额 /（取消金额 + 非取消有效净销售额）。
- **RFM**：有效销售且 CustomerID 非空；快照日 2011-12-10；R/F/M 分别五等分 1–5 分；按互斥规则分成冠军、忠诚、高潜新客、流失预警、沉睡、一般维系六类。

全部口径见 `knowledge_base/` 的五份 Markdown，它们既喂给 RAG，也是 pytest 的依据。

### 2. RAG：BM25 + `bge-m3` dense + RRF 混合检索

本项目把 5 份中文运行手册按二级标题切成 25 个片段，保留“文档标题 / 段落标题 / 路径 / anchor”，原始 54 万行交易不进入向量库。

- **BM25 路**：`jieba` 中文分词 + ASCII token + 中文二元组 + 领域同义词扩展，`k1=1.5, b=0.75`，标题同义短语加权。擅长精确指标名、字段名和错误码。
- **Dense 路**：调用本机 Ollama `bge-m3`，1024 维向量、L2 归一化、点积即余弦相似度。章节向量按“模型名 + 语料内容哈希”缓存在 `data/cache/embeddings/`（Git 忽略），查询向量每次实时取。
- **Hybrid 路**：两路各自排序后使用 Reciprocal Rank Fusion，`score = Σ 1/(60 + rank)`；返回对象标记该片段来自 `bm25`、`dense` 还是两路共同命中。
- **降级**：`RETAILOPS_RETRIEVAL_MODE=bm25|dense|hybrid`。Dense 请求超时、Ollama 未启动、向量异常时自动改用 BM25，知识检索和问答不会因向量服务挂掉而中断。

本地运行：

```powershell
ollama pull bge-m3
ollama serve
$env:RETAILOPS_RETRIEVAL_MODE="hybrid"
$env:RETAILOPS_OLLAMA_URL="http://127.0.0.1:11434"
$env:RETAILOPS_EMBED_MODEL="bge-m3"
```

真实 38 题召回对照（Top 5、模型与章节向量预热后测单次查询；报告见 `reports/retrieval_evaluation_report.md`）：

| 方法 | Recall@3 | Recall@5 | MRR@5 | Top-1 命中率 | P50 | P95 |
|---|---:|---:|---:|---:|---:|---:|
| BM25 | 94.7% | 97.4% | 0.8868 | 81.6% | 0.54 ms | 0.73 ms |
| Dense `bge-m3` | **100.0%** | **100.0%** | **0.9868** | **97.4%** | 77.25 ms | 223.84 ms |
| Hybrid（RRF） | 97.4% | 97.4% | 0.9605 | 94.7% | 63.70 ms | 91.41 ms |

结论要照实说：在这个只有 25 个片段、问题偏指标口径的小语料上，`bge-m3` 对同义改写最好；Hybrid 的 MRR 高于 BM25，但本题集召回没有超过单路 Dense，因为 RRF 只使用排名、且 `k=60` 会压缩“某一路排第一”的优势。保留三路可独立比较，不能预设 Hybrid 必然赢。召回也不等于最终答对率。

### 3. 多轮状态不是“保存聊天记录”这么简单

会话只保存与数据查询有关的结构化槽位：

```text
current_intent, current_metric, start_date, end_date,
group_by, country, exclude_cancellations, top_k,
last_result_type, last_results, last_subject, turn_count
```

几个真实行为：

- “把取消订单也算进去再看”识别为**修改销售额口径**，不是切换到取消订单指标，保持前一轮 10 月、按国家、Top 5。
- “去掉取消订单再看”只把 `exclude_cancellations` 改回 `true`。
- “第一名的客户主要是哪类”从上一轮成功国家排行的首行取 `United Kingdom`，再调用 RFM。
- “那法国呢”在周期对比后只改国家，仍使用 11 月 vs 10 月。
- 日期越界或工具异常时不更新有效上下文，下一轮仍保留上一轮正确条件。

### 4. LLM-first 结构化规划器与安全校验

根因修复后，默认生产链路不再只靠关键词：

```text
用户中文问题 + 会话槽位 + 数据截止日
  → DeepSeek deepseek-v4-flash 输出受限 JSON
  → Python 校验 intent/日期/国家/分组/TopK/客群/模型
  → 合法则直接路由工具
  → API 异常、JSON 非法或参数越界则回退规则规划器
```

规划器输出 `intent`、当前/上期日期、国家数组、分组维度、Top K、取消订单布尔值、RFM 模型与客群、是否需要澄清、相对时间说明等；它**不能输出金额，也不能调用任意 SQL**。支持 `sales_query / compare / country_compare / rfm / cancellations / report / customer_distribution / metric_definition / explain_result / diagnose / out_of_scope / clarify`。

DeepSeek 只负责两件事：

1. 把口语变成受约束的结构化计划；
2. 可选地把已核验草稿改写成自然回答。

所有数字仍由参数化 SQL 工具计算。当前代码支持：

- `RETAILOPS_PLANNER_MODE=llm_first`：有 Key 时的默认模式；
- `RETAILOPS_PLANNER_MODE=rules`：离线/故障降级；
- `RETAILOPS_LLM_REFINE=0|1`：关闭或开启回答润色。

密钥只写本机 `.env`（已被 `.gitignore` 忽略），不提交、不回显。当前 `.env` 复用 Dify 已授权的 DeepSeek 配置；入口示例：

```dotenv
RETAILOPS_LLM_API_KEY=...
RETAILOPS_LLM_BASE_URL=https://api.deepseek.com
RETAILOPS_LLM_MODEL=deepseek-v4-flash
RETAILOPS_PLANNER_MODE=llm_first
RETAILOPS_LLM_REFINE=1
```

### 4.1 LLM 表达层的数字一致性自动校验

LLM 润色不是“把草稿交给模型就相信”。`_finish()` 里执行以下闭环：

```text
已核验本地草稿 + 工具 JSON + 引用
  → LLM 第一次改写
  → 校验金额/百分比/计数/日期
      ├─ 通过：采用改写
      └─ 不通过：把具体差异反馈给 LLM，再改写一次
            ├─ 通过：采用第二次改写
            └─ 仍不通过：丢弃两次改写，返回原已核验草稿
```

`retailops/agent/numeric_guard.py` 先把日期表达式单独识别并规范化，再从剩余文本提取金额、百分比和普通数字。校验做三件事：

1. **不能凭空造数**：改写中出现的每个数字都必须存在于草稿或工具结构化 JSON；
2. **不能改数或丢关键事实**：草稿里的金额与百分比必须保留，百分号不能被悄悄去掉；
3. **日期不能编造或遗漏**：允许把同一自然月内的完整日期范围概括成“2011 年 11 月”，不允许把 11 月改成 12 月。

每次尝试的审计结果、Token 和最终采用来源写入 `reply.llm` / `reply.trace`。这是确定性事实护栏，不替代语义评测；是否把因果说错、是否漏掉业务解释，要靠评测集和人工审阅。

### 4.2 经营诊断证据链

“十一月为什么比十月增长这么多？”会进入 `diagnose`：

1. 同口径计算本期、上期净销售额、差额和增长率；
2. 在完整变动驱动集合中找最大正向或负向贡献者；
3. 对国家驱动继续下钻到商品；
4. 比较两期取消金额率变化；
5. 输出“工具事实 → 分层证据 → 待验证业务假设 → 边界”，明确不是因果证明。

### 4.3 旧 K-Means / Ward 成果已接入

`customer_rfm` 已附加旧仓库冻结 k=4 标签，`run_rfm_segmentation` 支持：

```text
model = rules | kmeans | ward
```

- K-Means：沉睡流失客 1,519、稳定成长中坚 1,172、近期低频新客 892、高价值核心客 755；轮廓系数 0.3366；
- Ward：高价值核心客 825、沉睡低价值客 1,509、近期低频客 716、稳定中价值客 1,288；轮廓系数 0.2842；
- 4,338 个 CustomerID、R、F、Monetary 全量对齐（Monetary 仅余 0.004 GBP 浮点舍入差）；当前主口径统一为先排除八字段完全相同的后续重复行，来源与处理已在知识库和 `data/reference/cluster_model_metadata_k4.json` 留痕。

### 4.4 数据质量追问会真实审计

“那重复订单也算上了是吗？”不会重复解释上一轮公式，而是继承上一轮时间和国家，读取 `is_duplicate_surplus` 并区分：

- 同一 InvoiceNo 下多条不同商品明细：销售额逐条累加，订单数按 InvoiceNo 去重；
- 八个字段完全相同的后续重复行：重复组保留首次出现，后续行不进入有效销售、取消订单、RFM 和任何金额指标。

英国 2011-11 实际审计：1,342 条完全重复后续行、涉及 406 张订单、本可贡献 £5,412.14，但按方案 A 已全部排除；当前净销售额 £1,319,934.07，若错误计入则为 £1,325,346.21。

### 5. 六个工具，两个协议入口，一套实现

| 工具名（MCP / Python） | FastAPI 路径 | 核心输出 |
|---|---|---|
| `query_sales_trend` | `POST /tools/query-sales-trend` | 销售总额/趋势/排行、订单、份额 |
| `compare_periods` | `POST /tools/compare-periods` | 本期/上期、差额、增长率、变动驱动 |
| `run_rfm_segmentation` | `POST /tools/run-rfm` | 客群人数、金额贡献、平均 RFM、客户 |
| `analyze_cancellations` | `POST /tools/analyze-cancellations` | 取消金额、取消率、国家/商品分布 |
| `generate_chart` | `POST /tools/generate-chart` | 折线/柱状图数据规约与来源 |
| `compose_weekly_report` | `POST /tools/compose-weekly-report` | Markdown 报告 + 各节结构化证据 |

所有接口返回结构化 JSON。`generate_chart` 返回数据规约，不让模型随便生成不可核对图片；报告中的数字来自同一批工具结果。

Swagger 示例请求：

```json
POST /tools/query-sales-trend
{
  "start_date": "2011-10-01",
  "end_date": "2011-10-31",
  "group_by": "country",
  "exclude_cancellations": true,
  "top_k": 5
}
```

安全边界：只允许 `month/country/product/day` 等枚举分组；`top_k` 范围校验；日期解析和倒置检查；SQL 全部使用参数占位符；只读数据库连接在 `PRAGMA query_only=ON` 下运行；没有“执行任意 SQL”工具。

### 6. MCP 与 Dify

**MCP** 已本机实测：

```powershell
python mcp_server\server.py --self-test
```

自测执行 `initialize`、`tools/list`（6 个工具）和 `tools/call`（销售排行），输出协议版本、工具名和真实 Top 国家。正常无参数启动时作为 stdio Server 读取一行 JSON-RPC、写回一行 JSON-RPC；没有密钥和写操作。实现的是 MCP 2024-11-05 的核心 tools 能力，未依赖额外 SDK，便于任何客户端直接启动。

官方 `@modelcontextprotocol/inspector@2.20.0` 也已实跑并留证：CLI `initialize` 协商 MCP `2025-11-25`；`tools/list --strict` 为 **0 errors / 0 warnings**；真实 `tools/call query_sales_trend` 返回 `935404.14` / `United Kingdom` / `1811` 单，`analyze_cancellations` 返回 `81895.5` / `0.066411` / `362` 单。Web UI 显示 Connected、Tools(6) 与 `TOOLS/CALL ... OK`。原始 JSON、stdout/stderr 与三张截图见 [reports/mcp_inspector/README.md](reports/mcp_inspector/README.md)。

**Dify**：

- `dify/RetailOps_Chatflow_v1.yml`：已在 Dify 1.17.0 实际导入、运行并发布 v1 的 Chatflow DSL。HTTP 节点用 raw JSON 请求 `/api/chat/plain`，Answer 直接输出纯文本 `body`。
- `dify/RetailOps_Native_Orchestration_v1.yml` / `RetailOps_Native_Orchestration_dify_1.17_export.yml`：**已实际落地并发布的 17 节点原生版**可导入模板与实机导出 DSL。
- `dify/RetailOps_Native_Orchestration.md`：原生节点的职责、会话变量、调试修正和实装状态说明。
- `dify/plugin/`：Dify Plugin SDK 源码、Provider 与 6 个工具清单/实现；最终安装产物为 `dist/retailops-plugin-signed.difypkg`（Dify CLI 打包 + 项目公钥签名验签）。
- `/openapi.json` 与专用 `/openapi-tools.json` 提供带 `servers` 的 OpenAPI；后者只含 6 个 `/tools/*` 和稳定 `operationId`。

真实状态：Dify 1.17.0 已运行。原版 `RetailOps Copilot` 已发布 v1；新的 `RetailOps Copilot - dddify完整版`（App `aaa33416-b458-48af-a994-4bf358d392d8`，Web `http://127.0.0.1/chat/LhPxuslRYEgFPnxG`）已发布 `dddify完整版` version 10 并实跑。该版本不调用 `/api/chat/plain`，而是在 Dify 内用 17 个节点完成：

- `Question Classifier` 四分类与 `Knowledge Retrieval` 原生知识库（5 份文档、47 chunks、bge-m3 high-quality、hybrid Top 4）；
- `Parameter Extractor` 抽取经营参数，Python Code 做日期/国家/枚举校验、槽位继承和白名单工具路由；
- `IF/ELSE` 成功后调用 `/tools/*`，Code 自检 JSON，LLM 只据工具结果回答，`Assigner` 仅在成功路径写回 8 个会话变量；
- 真实多轮“再看 11 月”“把取消订单也算进去再看”、对比、RFM、取消、报告、图表、越界拒答全部跑通；详见 [reports/dify_native_orchestration_report.md](reports/dify_native_orchestration_report.md)。

截图：`docs/screenshots/dify-native-workflow.png`、`docs/screenshots/dify-native-chat.png`。

**Dify 插件与 OpenAPI 工具均已实际落地**：

- `twinkle168/retailops:0.0.3@17484366...` 已通过 Dify 内置 CLI 打包、项目专钥 `community` 签名、Dify 验签并安装；插件守护进程日志为 `Installed tool: retailops` + `local runtime ready`。
- Dify 已注册 6 个插件工具，并通过 `ToolManager` 逐一真实调用：销售返回 `£935,404.14`、对比增长 `41.1084%`、冠军客户 941 人、取消金额 `£81,895.50`、图表/报告均成功。
- `RetailOps OpenAPI` 自定义 Provider 已导入 Dify，识别 6 个工具并使用清晰 `operationId`；Dify 的 OpenAPI 测试接口真实调用 `query_sales_trend` 返回 `935404.14`。
- 证据与安全配置见 [reports/dify_plugin_openapi_report.md](reports/dify_plugin_openapi_report.md)、`docs/screenshots/dify-tools-plugin.png`、`docs/screenshots/dify-tools-openapi.png`。本地自签私钥只在 Git 忽略的 `.secrets/`，生产发布仍应使用 Marketplace 官方签名流程。

![Dify Chatflow 调用 LLM 规划实跑](docs/screenshots/dify-chatflow-llm.png)

## 评测是怎么做的

题库：`eval/questions.jsonl`，共 50 题：

| 类别 | 题数 | 例子 |
|---|---:|---|
| 指标定义 | 8 | 净销售额怎么算、冠军客户怎么定义 |
| 拒答边界 | 6 | 库存、利润、供应商、未来销量、广告 ROI、投诉 |
| 单指标查询 | 6 | 2011 年 10 月英国净销售额 |
| 国家/商品排行 | 6 | 10 月国家 Top 5、商品 Top 5 |
| 趋势与图表 | 4 | 月度/日趋势、柱状图数据 |
| 多轮上下文 | 8 | 算进去/去掉取消单、第一名客户、换成法国 |
| RFM 客群 | 5 | 高价值人数、冠军贡献、法国客群 |
| 取消订单 | 4 | 取消金额、取消率、国家/商品分布 |
| 报告生成 | 2 | 10 月经营报告、指定周区间周报 |
| 异常处理 | 1 | 2021 年日期越界 |

标准答案：`retailops/evaluation.py` 用 pandas 从 SQLite 只读表按另一套独立筛选与分组代码计算 `eval/gold.json`；被测 Agent 走参数化 SQL 工具，二者不是同一段实现。

每题记录：意图是否正确、工具是否选对、参数与结果是否匹配、数值是否等于独立标准、有无口径引用、是否多轮追问、是否应拒答、P50/P95 延迟、回答摘要。运行方式：

```powershell
python scripts\run_evaluation.py
```

完整运行约 75 秒，会覆盖：

- `reports/evaluation_report.md`
- `reports/evaluation_results.json`
- `reports/evaluation_results.csv`
- `eval/gold.json`

## 仓库结构

```text
retailops-copilot/
├─ retailops/
│  ├─ analytics/          # sales / rfm / cancellations / reports / 口径
│  ├─ agent/              # parser / LLM planner / orchestrator / LLM 润色 / schemas
│  ├─ rag/                # Markdown 切段 / 中文 BM25
│  ├─ api.py              # FastAPI 与前端静态服务
│  ├─ tools.py            # API 与 MCP 共用的工具注册
│  ├─ evaluation.py       # 题库、独立 gold、消融与指标
│  └─ db.py               # 只读 SQLite 连接
├─ mcp_server/server.py   # MCP stdio JSON-RPC
├─ knowledge_base/        # 5 份口径与边界手册（RAG 唯一语料）
├─ prompts/               # V1–V4 Prompt 与版本说明
├─ dify/                  # 原版与 17 节点原生版 DSL、实跑说明、Plugin SDK 源码
├─ web/                   # 原生 HTML/CSS/JS 演示台（无前端构建依赖）
├─ scripts/               # build_db.py / run_evaluation.py
├─ eval/                  # 50 固定题 + 38 开发盲测 + 26 独立 V2 盲测
├─ reports/               # 实际评测报告与截图
├─ tests/                 # 70 项 pytest
├─ docs/                  # 架构图、Demo 脚本、简历表述
├─ Dockerfile / docker-compose.yml / start.ps1
└─ requirements.txt
```

## 当前完成边界

| 模块 | 状态 | 证据 / 说明 |
|---|---|---|
| SQLite 导入与质量检查 | 已实跑 | 原始 541,909 行；有效销售 524,878 行；106.7 MB；7 项质量检查通过 |
| 6 个 analytics 工具 | 已实跑 | pytest + 50 题评测 |
| FastAPI + Swagger + 演示台 | 已实跑 | TestClient、pytest、本机浏览器渲染 |
| RAG 与多轮 Agent | 已实跑 | 固定 50 题 + 两套未见问法盲测、多轮序列测试 |
| LLM 规划器 | 已真实调用 | DeepSeek `deepseek-v4-flash`；V2 26 题全由 LLM 规划、0 回退、规则 61.5%→LLM 100% |
| 经营诊断 | 已实跑 | 增长/下降拆解、商品下钻、取消率变化、非因果边界 |
| K-Means / Ward | 已接入并实跑 | 旧冻结 k=4 标签；755/825 高价值核心客；与当前 RFM 特征全量对齐 |
| MCP stdio | **已用官方 Inspector 2.20.0 验证** | CLI initialize / `tools/list --strict` 0 errors 0 warnings / 真实 `tools/call`；Web UI 连接与调用截图已保存 |
| 评测与报告 | 已实跑 | 50 题、3 套本地消融、无虚构 LLM 分数 |
| 70 项 pytest | 已实跑 | `70 passed`；含数字/日期校验、RRF、Ollama 回退、OpenAPI 与 MCP schema 可移植性 |
| LLM 规划与表达层 | 已真实调用 | DeepSeek 规划 + 表达 + 数字校验；50 题全链路 49/50、242,077 Tokens；两轮盲测共 97,018 Tokens |
| Dify 原版 Chatflow | 已发布 v1 | 3 节点 HTTP 包装，真实查询与 LLM 规划链路成功 |
| Dify `dddify完整版` | **已发布 version 10 并实跑** | 17 节点；47 chunks 原生知识库；多轮/对比/RFM/取消/报告/图表/错误分支全通过，截图与导出 DSL 已保存 |
| Dify 插件 | **已实际打包、签名、安装并调用** | `twinkle168/retailops 0.0.3`；`.difypkg` 24,136 bytes；ToolManager 六个工具全部成功 |
| OpenAPI 自定义工具 | **已实际导入并调用** | Provider `RetailOps OpenAPI`；解析 6 个 operationId；真实查询返回 £935,404.14 |
| Docker | 已实际构建并运行 | `retailops-copilot` 容器 `healthy`，8001 端到端验证通过 |

## 已知限制与下一步

1. LLM 规划依赖外部 API；无 Key/超时/限流时会回退规则，而规则在盲测仅约 61%–63%。生产应加配额、缓存、重试和告警。
2. 26 题 V2 盲测取得 100%，但样本仍有限；应持续扩充错别字、方言、多意图、多筛选和恶意输入集，不能把 100% 写成开放世界保证。
3. 混合检索已在 25 个片段、38 条标注问题上真实对照；语料仍小，不能外推到大型企业知识库。当前 RRF 未超过单路 `bge-m3` 的 Recall@5，扩大语料后可继续比较 reranker 与融合参数。
4. 经营诊断能给出分层证据和假设，但不是因果推断；RFM 只有单时点快照，无法做客户层期间变化归因。
5. 本地会话仍在进程内存，重启清空；生产应换 Redis/SQLite，并加用户隔离与 TTL。
6. 数据只覆盖 2010-12 至 2011-12 的历史零售商，不能代表实时经营。
7. Dify 自研插件与 OpenAPI 自定义工具已在本地实装实跑；官方 MCP Inspector 2.20.0 的 CLI 与 Web UI 证据已保存；本地第三方验签配置与自签私钥仅用于开发，正式发布插件仍需 Marketplace 官方签名流程。
8. LLM 表达层提高自然度，但本机实测末轮 P50 从模板 279.5 ms 增至 5414.5 ms，50 题共消耗 242,077 Tokens；固定字面验收还会把语义正确的同义改写（D08）记为失败。后续应按问题类型控制是否润色，并补语义评测。

## 可以怎么写进简历

完整版本见 [docs/resume_bullets.md](docs/resume_bullets.md)。最核心的三条：

- 基于 541,909 条真实交易构建只读 SQLite + 6 个 Python/FastAPI 分析工具，覆盖销售趋势、周期对比、RFM、取消订单、图表与经营报告；模型和客户端不接触任意写 SQL。
- 设计 5 份口径知识库（25 个章节）并实现 BM25 + Ollama `bge-m3` dense + RRF 混合检索与 BM25 自动降级；38 题标注集实测 BGE-M3 Recall@5 100%、BM25 97.4%、Hybrid 97.4%，Hybrid MRR 0.9605 高于 BM25 0.8868；并支持会话槽位继承、指代解析、拒答与经营诊断证据链。
- 用 DeepSeek 将自然语言规划为受限 JSON，并由 Python 做日期/国家/分组/客群校验；V2 盲测把综合答对率从规则 61.5% 提升到 100%。表达层改写后做数字/日期白名单校验，50 题真实全链路首轮拦截 5 次、纠错重试救回 5 次，最终 49/50（98%）、结构化数值 100%、242,077 Tokens。
- 接入旧项目冻结 K-Means/Ward k=4 聚类标签与经营诊断证据链；建立 50 固定题、38 开发盲测、26 独立盲测及 70 项 pytest，覆盖数值、口径、多轮、拒答、规划、诊断、重复行审计和模型切换。

这个项目证明的不是“我会调用某个平台”，而是我能把 AI 应用里最容易出错的几段——**数据口径、真实计算、状态继承、失败处理、协议接入和可复现评测**——连成一条可以交付的工程链路。

