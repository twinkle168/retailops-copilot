# 聊天上传新交易数据：Dify 原生端到端实跑报告

- 验证日期：2026-12-26（本机时区）
- Dify：`1.17.0`，应用 `RetailOps Copilot - dddify完整版`
- App ID：`aaa33416-b458-48af-a994-4bf358d392d8`
- Web App：`http://127.0.0.1/chat/LhPxuslRYEgFPnxG`
- 已发布版本：`version_number=13`，标记 `检查清单修复`
- 当前工作流 ID：`3c74a760-65df-4c3e-9238-dc3ca8ded989`
- 原生节点：26 个（原基础链路 17 + 数据集管理 9）
- Dify 画布检查清单：`所有问题均已解决`
- 工具后端：Docker 容器 `retailops-copilot`，启用 `RETAILOPS_UPLOADS_DIR=/app/data/uploads`

## 1. 上传格式与安全处理

支持 `.xlsx`、`.xlsm`、`.csv`，默认最大 100 MB，必须包含原数据 8 个字段：

```text
InvoiceNo, StockCode, Description, Quantity, InvoiceDate, UnitPrice, CustomerID, Country
```

后端处理：

1. 流式写入临时文件并限制大小；不把原始文件名直接当路径。
2. 按 SHA256 生成幂等 `dataset_id=ds_<sha256前16位>`；相同内容重复上传复用已有数据集。
3. 解析日期/数值，检查必要字段、具体交易行和可建模客户；缺字段或坏日期返回 HTTP 422。
4. 在 `.building-*` 临时目录构建独立 SQLite，写完后原子改名到 `data/uploads/ds_xxx/`。
5. 每个数据集独立保存 7 项质量检查、元数据和规则五分位 RFM；不修改内置 `data/retail.db`。
6. 所有工具通过请求级 `dataset_id` 绑定只读连接；匿名 SQL 仍不可用。

## 2. Dify 原生上传分支

`features.file_upload` 已开启：允许 `.XLSX/.XLSM/.CSV`、仅文档、最多 1 个文件。

```text
Start（sys.files）
  → Code：检测 uploaded_files，生成上传标记
  → Question Classifier CLASS 5：上传新交易数据文件
  → 原生 HTTP Request：multipart/form-data，字段 file ← sys.files
  → /datasets/upload
  → Code：校验响应并提取 dataset_id / 日期范围 / 行数 / 客户数 / 质量
  → IF route == ok
      ├─ true → Assigner：写 active_dataset_id/dataset_start_date/dataset_end_date/dataset_label，
      │         同时引用 Code 输出的 empty_text 清空旧 current_* 与 last_subject
      │       → Answer：显示新数据集信息
      └─ false → Answer：上传失败；原会话绑定与槽位保持不变
```

上传失败不会切换数据集。后续普通查询由 Router Code 将当前 `active_dataset_id` 注入 6 个工具 JSON；日期边界使用 `dataset_start_date`/`dataset_end_date` 动态判断，不再写死 UCI 日期。两个 Assigner 清空旧槽位时不再使用空字符串常量，而引用 Code 输出 `empty_text`，因此 Dify 前端检查清单无“变量不能为空”问题。

## 3. 真实端到端样例

测试文件：`new_sales_2024.xlsx`（与原数据同结构，2024 年 1–3 月模拟交易）

### 上传结果

| 字段 | 实际返回 |
|---|---|
| dataset_id | `ds_3d24cbc0d340ac26` |
| 标签 | `new_sales_2024` |
| 行数 | `64` |
| 覆盖期 | `2024-01-05` 至 `2024-03-25` |
| 可识别客户 | `20` |
| 国家/地区 | `3` |
| 数据质量闸门 | `7/7 passed` |
| RFM 模型 | `rules`（上传数据重新计算） |
| 冻结 K-Means/Ward | `false`（只允许内置数据） |

### 同一会话后续追问

| 用户问题 | 实际结果 | 数据集确认 |
|---|---|---|
| 2024 年 3 月英国净销售额是多少？ | `1027.0 GBP`，7 单，口径排除取消单 | `ds_3d24cbc0d340ac26 / new_sales_2024` |
| 2024 年 1 月到 3 月各国家销售额前五名是谁？ | 仅 3 个国家：France `3444.5`、United Kingdom `3029.0`、Germany `2589.0` | 同上传数据集 |
| 第一名的客户主要是哪类？ | 继承第一名 France；规则 RFM 冠军客户 2 人、金额 `2122.25 GBP`，快照日 `2024-03-26` | 同上传数据集 |
| 用 K-Means 高价值核心客再看一下 | 明确返回“仅自动计算规则五分位；冻结 K-Means/Ward 只属于内置原始数据” | 不伪造旧聚类标签 |
| 切回内置数据 | Assigner 恢复 `builtin_uci` 与 `2010-12-01`–`2011-12-09` | `内置 UCI Online Retail` |
| 2011 年 10 月英国净销售额是多少？ | `935,404.14 GBP`，1,811 单 | `builtin_uci` |

截图证据：

- `docs/screenshots/dify-upload-dataset.png`：Dify 聊天中上传文件并显示新数据集激活信息。
- `docs/screenshots/dify-upload-switch-builtin.png`：上传数据查询、“切回内置数据”及内置查询回归。

## 4. 新会话与失败隔离

- 新开 Dify 会话：`active_dataset_id` 默认 `builtin_uci`、覆盖期默认内置范围；实跑“2011 年 10 月英国净销售额是多少？”返回 `935,404.14`。
- 上传坏文件不会产生注册数据集：pytest 发送缺字段 CSV 返回 HTTP 422，`GET /datasets` 仍只有内置数据。
- 上传数据调用 K-Means/Ward：Router 与后端双重拒绝，不返回旧标签。

## 5. 自动化测试

`python -m pytest`：**26 passed**。新增 `tests/test_datasets.py` 覆盖：

- xlsx multipart 上传、隔离 SQLite 建库、真实覆盖期与 7/7 质量检查；
- `dataset_id` 路由到新库，省略 `dataset_id` 仍查内置库并拒绝 2024 日期；
- 新库销售结果与独立 pandas 口径计算一致；
- 上传数据规则 RFM 成功、K-Means 返回 422；
- 相同文件重复上传按 SHA256 幂等复用；
- 缺字段 CSV 返回 422 且不注册；
- MCP 工具 schema 与 `tools/call` 支持 `dataset_id`。

## 6. 复现命令

```powershell
docker compose up -d --build
python -m pytest
curl.exe http://127.0.0.1:8001/api/health
curl.exe http://127.0.0.1:8001/datasets
```

浏览器打开 `http://127.0.0.1/chat/LhPxuslRYEgFPnxG`，点击“从本地上传”，选择同结构 `.xlsx/.csv`，输入“上传并切换到这个数据集”，随后直接追问新数据内容。
