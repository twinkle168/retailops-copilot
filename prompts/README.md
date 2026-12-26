# Prompt 版本与消融说明

Prompt 不是越“会聊天”越好，而是要把职责边界写清楚：模型负责理解和表达，金额由工具计算，口径由知识库提供。

| 版本 | 文件 | 组成 | 用来验证什么 |
|---|---|---|---|
| V1 | `v1_llm_only.md` | 仅系统 Prompt | 反面对照；没有工具时不能作为经营数字的可信来源 |
| V2 | `v2_rag_only.md` | 系统 Prompt + 指标口径 | 定义题可以答，但实时数据题必须承认无工具 |
| V3 | `v3_rag_tools.md` | RAG + 工具结果 | 数值可计算，但还需要多轮、失败恢复和拒答边界 |
| V4 | `v4_full.md` | RAG + 工具 + 多轮 + 自检 + 拒答 | 本项目本地 Agent 与 Dify 编排采用的完整约束 |

本仓库的 `scripts/run_evaluation.py` 真实运行了三种可本地复现的架构消融：`RAG-only`、`Tools-only`、`RAG + Tools + Memory`。没有 API Key 时不会伪造“纯 LLM”或“LLM 回答质量”的分数。配置 OpenAI 兼容 API 并设置 `RETAILOPS_RUN_LLM_EVAL=1` 后，脚本才会追加完整链路 + LLM API 表达层的结果。

本地 Agent 默认是“确定性规划器 + 可选 LLM 表达层”：即使没有模型密钥，也能用真实 SQL 工具、BM25 口径检索和固定格式稳定演示；配置 API 后，模型只改写已经核验的草稿，不参与金额计算。

