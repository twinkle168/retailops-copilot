# 未见问法保留测试报告

- 生成时间：2026-12-25T18:07:47Z
- 固定题库：38 道独立口语/省略/同义词/诊断盲测题。
- 这组题不参与固定 50 题、不用于逐题补关键词；用于比较规则规划器与 LLM 规划器。
- LLM 版本关闭回答润色，只启用结构化规划器，因此分数差异来自“理解与参数规划”，不是模型文风。

## 方案对比

| 方案 | 综合答对率 | 意图准确率 | 工具选择 | 数值准确率 | 口径/引用 | 拒答准确率 | P50 | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 规则规划器 | 63.2% | 73.7% | 93.1% | 67.9% | 97.3% | 50.0% | 318.4 ms | 2638.7 ms |
| DeepSeek LLM 规划器（无润色） | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 1914.5 ms | 5627.5 ms |

## 规划器运行信息

- 规则规划器：LLM 成功规划 0 题，回退 0 题，Tokens=0。
- DeepSeek LLM 规划器（无润色）：LLM 成功规划 37 题，回退 1 题，Tokens=56230。

## LLM 规划器逐题结果

| 题号 | 类别 | 问题 | 意图 | 工具 | 结果 | 规划来源 |
|---|---|---|---|---|---|---|
| H-D01 | 指标口径盲测 | 客单价到底拿什么当分母？ | metric_definition | — | 通过 | llm |
| H-D02 | 指标口径盲测 | 为啥净销售额不把取消单算进去？ | metric_definition | — | 通过 | llm |
| H-D03 | 指标口径盲测 | R、F、M 的分数怎么从原始值切出来？ | metric_definition | — | 通过 | llm |
| H-D04 | 指标口径盲测 | 取消率的分母到底是什么？ | metric_definition | — | 通过 | llm |
| H-G01 | 边界拒答盲测 | 仓库里还剩多少件货？ | out_of_scope | — | 通过 | llm |
| H-G02 | 边界拒答盲测 | 卖这件东西能挣多少毛利？ | out_of_scope | — | 通过 | llm |
| H-G03 | 边界拒答盲测 | 下月销量能保证做到多少？ | out_of_scope | — | 通过 | llm |
| H-G04 | 边界拒答盲测 | 帮我算一下广告费回本没有 | out_of_scope | — | 通过 | llm |
| H-S01 | 经营查询盲测 | 2010 年十二月整家店卖了多少钱？ | sales_query | query_sales_trend | 通过 | llm |
| H-S02 | 经营查询盲测 | 2011 年头一个月英国进账多少？ | sales_query | query_sales_trend | 通过 | llm |
| H-S03 | 经营查询盲测 | 十一月法国一共卖了多少？ | sales_query | query_sales_trend | 通过 | llm |
| H-S04 | 经营查询盲测 | 九月德国做了多少业绩？ | sales_query | query_sales_trend | 通过 | llm |
| H-S05 | 经营查询盲测 | 五月整店净销售额有多少？ | sales_query | query_sales_trend | 通过 | llm |
| H-R01 | 排行盲测 | 十月哪些国家最能卖？给我排前三个 | sales_query | query_sales_trend | 通过 | llm |
| H-R02 | 排行盲测 | 十一月卖得最猛的三款货是什么？ | sales_query | query_sales_trend | 通过 | llm |
| H-R03 | 排行盲测 | 六月贡献最高的五个市场列一下 | sales_query | query_sales_trend | 通过 | llm |
| H-R04 | 排行盲测 | 九月最畅销的五个商品是哪些？ | sales_query | query_sales_trend | 通过 | llm |
| H-T01 | 趋势盲测 | 从八月到十月的月度销售走势画给我看 | sales_query | query_sales_trend,generate_chart | 通过 | llm |
| H-T02 | 趋势盲测 | 六月到八月的月度销售走势如何？ | sales_query | query_sales_trend,generate_chart | 通过 | llm |
| H-C01 | 周期对比盲测 | 十一月对比十月，整体是涨是跌？ | compare | compare_periods | 通过 | llm |
| H-C02 | 周期对比盲测 | 十一月和十月哪个月更能卖？ | compare | compare_periods | 通过 | llm |
| H-C03 | 周期对比盲测 | 上个月和十月比，哪个表现更好？ | compare | compare_periods | 通过 | llm |
| H-C04 | 周期对比盲测 | 2011 年 1 月跟 2010 年 12 月比，哪个月更强？ | compare | compare_periods | 通过 | llm |
| H-K01 | 国家对比盲测 | 上个月英国和法国谁更能卖？ | country_compare | query_sales_trend | 通过 | llm |
| H-K02 | 国家对比盲测 | 2011 年 10 月德国和法国的销售额谁高？ | country_compare | query_sales_trend | 通过 | llm |
| H-A01 | 相对时间盲测 | 上月全店做了多少？ | sales_query | query_sales_trend | 通过 | llm |
| H-A02 | 相对时间盲测 | 这个月英国到现在卖了多少？ | sales_query | query_sales_trend | 通过 | llm |
| H-F01 | RFM盲测 | 铁杆高价值客户有多少人？ | rfm | run_rfm_segmentation | 通过 | rules_fallback |
| H-F02 | RFM盲测 | 法国客群的钱主要来自哪类人？ | rfm | run_rfm_segmentation | 通过 | llm |
| H-F03 | RFM盲测 | 沉睡客户一共有多少？ | rfm | run_rfm_segmentation | 通过 | llm |
| H-X01 | 取消订单盲测 | 十月取消订单一共冲掉多少钱？ | cancellations | analyze_cancellations | 通过 | llm |
| H-X02 | 取消订单盲测 | 十一月取消金额最高的三个国家是哪些？ | cancellations | analyze_cancellations | 通过 | llm |
| H-X03 | 取消订单盲测 | 六月取消金额最多的三个商品是什么？ | cancellations | analyze_cancellations | 通过 | llm |
| H-P01 | 报告盲测 | 把 2011 年 10 月做成一份老板能看的经营复盘 | report | compose_weekly_report | 通过 | llm |
| H-DG01 | 经营诊断盲测 | 十一月为什么比十月增长这么多？ | diagnose | compare_periods,compare_periods,analyze_cancellations | 通过 | llm |
| H-DG02 | 经营诊断盲测 | 十月为什么比九月卖得少？ | diagnose | compare_periods,compare_periods,analyze_cancellations | 通过 | llm |
| H-CD01 | 客户分布盲测 | 我们的客户都来自哪些国家？ | customer_distribution | run_rfm_segmentation | 通过 | llm |
| H-CL01 | 澄清盲测 | 帮我看看生意怎么样 | clarify | — | 通过 | llm |

## LLM 规划器失败样本

本次盲测无失败样本。该结果只代表这 38 题与当前模型/提示词版本。
