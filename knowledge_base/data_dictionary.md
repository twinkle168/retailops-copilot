# 数据字典

## 数据来源与适用范围

本项目使用 UCI Machine Learning Repository 的 Online Retail 数据集。交易时间覆盖 2010-12-01 至 2011-12-09，共 541,909 行商品明细，包含 38 个国家或地区。它是一家英国在线零售商的历史交易账本，不是实时业务库，也不能代表任何其他公司的经营情况。

## 交易明细字段

- `InvoiceNo`：订单号。通常为 6 位数字；以字母 `C` 开头表示取消交易。
- `StockCode`：商品编码，是商品级汇总的主键。
- `Description`：商品名称，存在缺失和同一编码多种描述的情况。
- `Quantity`：购买数量。正数通常表示销售，负数通常表示取消、退货或库存调整。
- `InvoiceDate`：交易发生时间，精确到分钟。
- `UnitPrice`：商品单价，单位为英镑 GBP。存在 0 或负数的财务调整行。
- `CustomerID`：客户编号。约 24.9% 的明细缺失该字段，不能强行补成匿名客户再计入 RFM。
- `Country`：客户所在国家或地区。

## 派生字段与分层

`sales` 表保留原始交易行，并增加以下可审计标志：

- `revenue = Quantity × UnitPrice`。
- `is_cancellation = 1`：`InvoiceNo` 以 `C` 开头的取消单。
- `is_valid_sale = 1`：非取消单、`Quantity > 0` 且 `UnitPrice > 0` 的有效销售明细。
- `is_revenue_line = 1`：有效销售明细或取消单，用于计算“含取消单调整后销售额”。

`customer_rfm` 表只由 `CustomerID` 非空的有效销售明细生成。每个客户一行，包含最近购买间隔、去重订单数、有效销售额、R/F/M 五分位得分、客群标签与参考日。

## 日期边界与口径提醒

首月 2010-12 和末月 2011-12 都是不完整月份，跨月趋势中应标注边界，不能把末月下降直接解释为经营恶化。查询区间两端均包含；月报应使用该月第一天到最后一天，并在结果中展示实际起止日期。

## 重复行与同一订单多明细

必须区分两种“重复”：

- 同一 `InvoiceNo` 下有多条不同 `StockCode`、数量或单价不同的明细，是正常的多商品订单。销售额按每条有效明细的 `Quantity × UnitPrice` 累加；有效订单数对 `InvoiceNo` 去重，只算一单。
- 八个原始字段 `InvoiceNo、StockCode、Description、Quantity、InvoiceDate、UnitPrice、CustomerID、Country` 完全相同的后续行，才叫“完全重复后续行”。当前统一采用旧 K-Means/Ward RFM 项目的数据质量规则：重复组保留首次出现，后续行标记 `is_duplicate_surplus=1`，不进入有效销售、取消订单、RFM 或任何金额指标。回答“是否包含重复行”时仍必须针对上一轮范围实际审计，说明重复组如何识别、被排除了多少行和多少金额，以及同一订单多条不同商品不是重复行。

