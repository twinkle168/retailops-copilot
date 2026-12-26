# 未见问法保留测试报告

- 生成时间：2026-12-25T18:05:43Z
- 固定题库：26 道独立口语/省略/同义词/诊断盲测题。
- 这组题不参与固定 50 题、不用于逐题补关键词；用于比较规则规划器与 LLM 规划器。
- LLM 版本关闭回答润色，只启用结构化规划器，因此分数差异来自“理解与参数规划”，不是模型文风。

## 方案对比

| 方案 | 综合答对率 | 意图准确率 | 工具选择 | 数值准确率 | 口径/引用 | 拒答准确率 | P50 | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 规则规划器 | 61.5% | 69.2% | 94.7% | 66.7% | 100.0% | 100.0% | 310.9 ms | 2669.1 ms |
| DeepSeek LLM 规划器（无润色） | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 1779.6 ms | 5554.6 ms |

## 规划器运行信息

- 规则规划器：LLM 成功规划 0 题，回退 0 题，Tokens=0。
- DeepSeek LLM 规划器（无润色）：LLM 成功规划 26 题，回退 0 题，Tokens=40788。

## LLM 规划器逐题结果

| 题号 | 类别 | 问题 | 意图 | 工具 | 结果 | 规划来源 |
|---|---|---|---|---|---|---|
| V2-D01 | 指标口径盲测V2 | 进账、营业额这些词在本项目里都算哪个指标？ | metric_definition | — | 通过 | llm |
| V2-D02 | 指标口径盲测V2 | 为什么 R 的 5 分给的是最近买过的人？ | metric_definition | — | 通过 | llm |
| V2-D03 | 指标口径盲测V2 | 算 F 的时候会不会把取消单也数进去？ | metric_definition | — | 通过 | llm |
| V2-G01 | 边界拒答盲测V2 | 这批货现在还有没有剩余库存？ | out_of_scope | — | 通过 | llm |
| V2-G02 | 边界拒答盲测V2 | 把采购成本算进去，这个月净赚多少？ | out_of_scope | — | 通过 | llm |
| V2-G03 | 边界拒答盲测V2 | 能不能预测明年一月销量会到多少？ | out_of_scope | — | 通过 | llm |
| V2-S01 | 经营查询盲测V2 | 一月份澳大利亚一共做了多少生意？ | sales_query | query_sales_trend | 通过 | llm |
| V2-S02 | 经营查询盲测V2 | 2011 年二月瑞士的营业额是多少？ | sales_query | query_sales_trend | 通过 | llm |
| V2-S03 | 经营查询盲测V2 | 2010 年十二月所有市场加到一块儿是多少？ | sales_query | query_sales_trend | 通过 | llm |
| V2-R01 | 排行盲测V2 | 十一月销售额最高的前四名国家列出来 | sales_query | query_sales_trend | 通过 | llm |
| V2-R02 | 排行盲测V2 | 十月排前六的商品是哪些？ | sales_query | query_sales_trend | 通过 | llm |
| V2-R03 | 排行盲测V2 | 五月成交额最高的四个市场是哪几个？ | sales_query | query_sales_trend | 通过 | llm |
| V2-C01 | 周期对比盲测V2 | 从十月走到十一月，整体业绩是升了还是降了？ | compare | compare_periods | 通过 | llm |
| V2-C02 | 周期对比盲测V2 | 二月跟一月比，哪个月卖得更好？ | compare | compare_periods | 通过 | llm |
| V2-K01 | 国家对比盲测V2 | 五月德国、法国谁的市场更大？ | country_compare | query_sales_trend | 通过 | llm |
| V2-A01 | 相对时间盲测V2 | 上个月全店销售额是多少？ | sales_query | query_sales_trend | 通过 | llm |
| V2-A02 | 相对时间盲测V2 | 本月全店做到现在卖了多少？ | sales_query | query_sales_trend | 通过 | llm |
| V2-F01 | RFM盲测V2 | 最有价值的那批冠军客户有多少人？ | rfm | run_rfm_segmentation | 通过 | llm |
| V2-F02 | RFM盲测V2 | 英国客户按 RFM 看主要是哪些客群？ | rfm | run_rfm_segmentation | 通过 | llm |
| V2-X01 | 取消订单盲测V2 | 十月取消单造成的金额损失是多少？ | cancellations | analyze_cancellations | 通过 | llm |
| V2-X02 | 取消订单盲测V2 | 十一月取消金额排名前三的商品 | cancellations | analyze_cancellations | 通过 | llm |
| V2-P01 | 报告盲测V2 | 给我一份 2011 年 9 月的经营分析，像正式月报一样 | report | compose_weekly_report | 通过 | llm |
| V2-DG01 | 经营诊断盲测V2 | 十一月为什么能比十月多卖约 35 万？ | diagnose | compare_periods,compare_periods,analyze_cancellations | 通过 | llm |
| V2-DG02 | 经营诊断盲测V2 | 为什么十月销售额比九月高？ | diagnose | compare_periods,compare_periods,analyze_cancellations | 通过 | llm |
| V2-CD01 | 客户分布盲测V2 | 能识别出来的客户都分布在哪些市场？ | customer_distribution | run_rfm_segmentation | 通过 | llm |
| V2-CL01 | 澄清盲测V2 | 帮我分析一下 | clarify | — | 通过 | llm |

## LLM 规划器失败样本

本次盲测无失败样本。该结果只代表这 38 题与当前模型/提示词版本。
