from __future__ import annotations

from retailops.agent import ChatRequest
from datetime import date

from retailops.agent.parser import extract_periods
from retailops.rag import KnowledgeBase


def ask(agent, message, session="test"):
    return agent.chat(ChatRequest(message=message, session_id=session))


def test_net_sales_and_rfm_definitions_are_retrieved(agent):
    reply = ask(agent, "净销售额怎么算？", "definition-1")
    assert reply.mode == "knowledge"
    assert reply.intent == "metric_definition"
    assert not reply.trace
    assert "取消订单" in reply.answer and "GBP" in reply.answer
    assert reply.citations

    reply = ask(agent, "RFM 里的 R 和 F 分别代表什么？", "definition-2")
    assert "最近一次购买" in reply.answer
    assert "去重有效订单数" in reply.answer


def test_sales_question_uses_sql_tool_and_cites_definition(agent):
    reply = ask(agent, "2011 年 10 月英国净销售额是多少？", "sales-1")
    assert reply.mode == "grounded"
    assert reply.result["value"] == 935404.14
    assert [item.name for item in reply.trace] == ["query_sales_trend"]
    assert "GBP" in reply.answer and "2011-10-01" in reply.answer
    assert reply.citations


def test_multi_turn_keeps_period_group_and_updates_only_cancellation_flag(agent):
    session = "memory-sequence"
    agent.reset(session)
    first = ask(agent, "2011 年 10 月各国家销售额前五名是谁？", session)
    included = ask(agent, "把取消订单也算进去再看。", session)
    removed = ask(agent, "去掉取消订单再看。", session)
    rfm = ask(agent, "第一名的客户主要是哪类？", session)

    assert first.intent == "sales_query" and first.result_type == "sales_rank"
    assert included.intent == "sales_query"
    assert included.session["exclude_cancellations"] is False
    assert included.session["start_date"] == "2011-10-01"
    assert included.session["group_by"] == "country"
    assert included.result["rows"][0]["value"] < first.result["rows"][0]["value"]
    assert removed.session["exclude_cancellations"] is True
    assert removed.result["rows"][0]["value"] == first.result["rows"][0]["value"]
    assert rfm.intent == "rfm"
    assert rfm.session["country"] == "United Kingdom"
    assert [item.name for item in rfm.trace] == ["run_rfm_segmentation"]
    assert "冠军客户" in rfm.answer


def test_compare_followup_updates_country_without_losing_periods(agent):
    session = "compare-followup"
    agent.reset(session)
    base = ask(agent, "11 月比 10 月增长了吗？", session)
    france = ask(agent, "那法国呢？", session)
    assert base.intent == "compare" and base.result["direction"] == "增长"
    assert france.intent == "compare"
    assert france.session["country"] == "France"
    assert france.session["previous_start_date"] == "2011-10-01"
    assert france.session["previous_end_date"] == "2011-10-31"


def test_out_of_scope_queries_refuse_without_tool_or_number(agent):
    for index, question in enumerate(
        ["现在库存还有多少？", "这批商品利润是多少？", "预测一下下个月销量", "广告投放 ROI 是多少？"]
    ):
        reply = ask(agent, question, f"guard-{index}")
        assert reply.mode == "refusal"
        assert reply.intent == "out_of_scope"
        assert not reply.trace
        assert "无法" in reply.answer or "不能" in reply.answer
        assert "£" not in reply.answer

    refund = ask(agent, "十月退款金额是多少？", "guard-refund")
    assert refund.mode == "refusal"
    assert refund.intent == "out_of_scope"
    assert not refund.trace
    assert "退款金额" in refund.answer
    assert "取消订单" in refund.answer

    profitable = ask(agent, "哪个商品最赚钱？", "guard-most-profitable")
    assert profitable.mode == "refusal"
    assert profitable.intent == "out_of_scope"
    assert not profitable.trace
    assert "成本" in profitable.answer and "利润" in profitable.answer


def test_out_of_range_does_not_mutate_previous_valid_context(agent):
    session = "error-preserve"
    agent.reset(session)
    valid = ask(agent, "2011 年 10 月英国净销售额是多少？", session)
    failed = ask(agent, "2021 年 10 月销售额是多少？", session)
    assert failed.mode == "clarify"
    assert failed.result_type == "tool_error"
    assert "不在数据覆盖期" in failed.answer
    assert failed.session["start_date"] == valid.session["start_date"]
    assert failed.session["end_date"] == valid.session["end_date"]


def test_report_has_required_sections_and_no_invented_margin(agent):
    reply = ask(agent, "生成 2011 年 10 月经营报告", "report-1")
    assert reply.intent == "report"
    assert reply.result_type == "report"
    assert [item.name for item in reply.trace] == ["compose_weekly_report"]
    for heading in ["经营结论", "RFM 客群结构", "建议动作", "口径与边界"]:
        assert heading in reply.answer
    assert "没有成本、库存、利润字段" in reply.answer


def test_knowledge_base_does_not_ingest_raw_transactions():
    kb = KnowledgeBase()
    passages = kb.search("Invoice 536365 WHITE HANGING HEART", top_k=5)
    assert all("536365" not in passage.content for passage in passages)


def test_chinese_numeral_months_and_common_paraphrases(agent):
    assert extract_periods("十月", 2011)[0][0] == "2011-10-01"
    assert extract_periods("十一月份", 2011)[0][1] == "2011-11-30"
    assert extract_periods("2011年十二月份", 2011)[0] == ("2011-12-01", "2011-12-31")
    assert extract_periods("二〇一一年十月", 2011)[0] == ("2011-10-01", "2011-10-31")

    best = ask(agent, "十月哪个国家卖得最好？", "paraphrase-best-country")
    assert best.mode == "grounded"
    assert best.result_type == "sales_rank"
    assert len(best.result["rows"]) == 1
    assert best.result["rows"][0]["label"] == "United Kingdom"
    assert best.result["rows"][0]["value"] == 935404.14

    business = ask(agent, "英国十月份生意怎么样？", "paraphrase-business")
    assert business.mode == "grounded"
    assert business.result_type == "sales_total"
    assert business.result["country"] == "United Kingdom"
    assert business.result["value"] == 935404.14

    orders = ask(agent, "十月有多少订单？", "paraphrase-orders")
    assert orders.mode == "grounded"
    assert orders.result["orders"] == 2040


def test_relative_months_use_dataset_cutoff_not_pc_clock(agent):
    cutoff = date(2011, 12, 9)
    assert extract_periods("上个月", 2011, cutoff) == [("2011-11-01", "2011-11-30")]
    assert extract_periods("上月", 2011, cutoff) == [("2011-11-01", "2011-11-30")]
    assert extract_periods("这个月", 2011, cutoff) == [("2011-12-01", "2011-12-31")]

    reply = ask(agent, "上个月英国卖了多少？", "relative-last-month")
    assert reply.mode == "grounded"
    assert reply.result_type == "sales_total"
    assert reply.session["start_date"] == "2011-11-01"
    assert reply.session["end_date"] == "2011-11-30"
    assert reply.result["country"] == "United Kingdom"
    assert reply.result["value"] == 1319934.07
    assert "数据截止日 2011-12-09" in reply.answer
    assert "2011 年 11 月" in reply.answer


def test_two_period_choice_compares_later_month_with_earlier_month(agent):
    reply = ask(agent, "十月和十一月哪个卖得多？", "compare-two-month-choice")
    assert reply.mode == "grounded"
    assert reply.intent == "compare"
    assert reply.result_type == "compare"
    assert reply.result["previous"]["value"] == 1151263.73
    assert reply.result["current"]["value"] == 1503866.78
    assert reply.result["change"] == 352603.05
    assert reply.result["direction"] == "增长"


def test_two_country_same_period_comparison(agent):
    reply = ask(agent, "十月英国和美国哪边卖得好？", "country-compare")
    assert reply.mode == "grounded"
    assert reply.intent == "country_compare"
    assert reply.result_type == "country_compare"
    assert reply.result["winner"]["country"] == "United Kingdom"
    assert reply.result["runner_up"]["country"] == "USA"
    assert reply.result["difference"] > 0
    assert "United Kingdom 卖得更好" in reply.answer
    assert "比 USA 多" in reply.answer

    missing_period = ask(agent, "英国和美国哪边卖得好？", "country-compare-no-period")
    assert missing_period.mode == "clarify"
    assert missing_period.intent == "country_compare"
    assert missing_period.result_type == "needs_period"

    last_month = ask(agent, "上个月英国和法国比一下？", "country-compare-last-month")
    assert last_month.mode == "grounded"
    assert last_month.intent == "country_compare"
    assert last_month.result["start_date"] == "2011-11-01"
    assert last_month.result["winner"]["country"] == "United Kingdom"
    assert "数据截止日 2011-12-09" in last_month.answer


def test_cancellation_order_count_paraphrase(agent):
    reply = ask(agent, "十月取消了多少单？", "cancel-order-count")
    assert reply.mode == "grounded"
    assert reply.intent == "cancellations"
    assert reply.result_type == "cancellations"
    assert reply.result["cancellation_orders"] == 362
    assert "362 张取消单" in reply.answer


def test_customer_country_distribution_question(agent):
    reply = ask(agent, "客户都分布在哪些国家？", "customer-country-distribution")
    assert reply.mode == "grounded"
    assert reply.intent == "customer_distribution"
    assert reply.result_type == "customer_distribution"
    assert reply.result["population"] == 4338
    assert reply.result["rows"][0]["country"] == "United Kingdom"
    assert reply.result["rows"][0]["customers"] == 3920
    assert "CustomerID 缺失" in reply.answer


def test_method_principle_and_rationale_questions_use_knowledge(agent):
    cases = [
        ("净销售额是怎么得出来的？", ["Quantity × UnitPrice", "GBP"]),
        ("净销售额的计算方法是什么？", ["Quantity × UnitPrice", "有效商品明细"]),
        ("净销售额背后的逻辑是什么？", ["净销售额", "取消订单"]),
        ("取消率的原理是什么？", ["取消率", "取消金额", "净销售额"]),
        ("RFM 分群的依据是什么？", ["五等分", "冠军客户", "最近一次购买"]),
        ("为什么净销售额要排除取消订单？", ["销售冲销", "有效销售"]),
        ("取消金额是怎么统计出来的？", ["InvoiceNo", "绝对值"]),
        ("客单价是怎么计算出来的？", ["净销售额除以有效订单数"]),
        ("收入是怎么算的？", ["净销售额", "Quantity × UnitPrice"]),
    ]
    for index, (question, expected_tokens) in enumerate(cases):
        reply = ask(agent, question, f"method-{index}")
        assert reply.mode == "knowledge", question
        assert reply.intent == "metric_definition", question
        assert reply.result_type == "definition", question
        assert not reply.trace, question
        assert reply.citations, question
        for token in expected_tokens:
            assert token in reply.answer, (question, token)


def test_why_cancel_orders_are_excluded_answers_reason_not_full_definition(agent):
    for index, question in enumerate(
        [
            "为什么要排除取消订单？",
            "净销售额为什么要排除取消订单？",
            "为什么净销售额不把取消单算进去？",
        ]
    ):
        reply = ask(agent, question, f"why-cancel-{index}")
        assert reply.mode == "knowledge"
        assert reply.intent == "metric_definition"
        assert reply.answer.startswith("**为什么净销售额默认排除取消订单**")
        assert "冲销或撤销" in reply.answer
        assert "净额口径" in reply.answer
        assert "独立的取消订单指标" in reply.answer
        assert "回答要求：" not in reply.answer
        assert reply.citations[0].title == "为什么净销售额默认排除取消订单"


def test_followup_explains_previous_result_instead_of_rerunning_query(agent):
    session = "explain-followup"
    agent.reset(session)
    first = ask(agent, "十月哪个国家卖得最好？", session)
    assert first.result["rows"][0]["label"] == "United Kingdom"

    why = ask(agent, "为什么英国排第一？", session)
    assert why.mode == "knowledge"
    assert why.intent == "explain_result"
    assert why.result_type == "explanation"
    assert not why.trace
    assert "按净销售额从高到低排序" in why.answer
    assert "£935,404.14" in why.answer
    assert "总净销售额" in why.answer

    how = ask(agent, "这个结论是怎么得出来的？", session)
    assert how.intent == "explain_result"
    assert "份额计算" in how.answer
    assert not how.trace

    compare_session = "explain-compare"
    agent.reset(compare_session)
    ask(agent, "十月和十一月哪个卖得多？", compare_session)
    compare_how = ask(agent, "这个结论是怎么得出来的？", compare_session)
    assert compare_how.intent == "explain_result"
    assert "变动额 =" in compare_how.answer
    assert "增长率 = 变动额 ÷ 上期" in compare_how.answer
    assert "增长" in compare_how.answer

    no_prior = ask(agent, "这个结论是怎么得出来的？", "explain-without-prior")
    assert no_prior.mode == "clarify"
    assert no_prior.intent == "explain_result"
    assert "没有可解释的上一轮分析结论" in no_prior.answer


def test_rfm_quantile_implementation_details_are_answered_from_knowledge(agent):
    questions = [
        "怎么按最近购买日、去重订单数、总消费额分别五等分打 1–5 分的？",
        "RFM 的五等分具体怎么切？",
        "同分客户怎么打 1 到 5 分？",
        "每一档有多少客户？",
        "R 分数为什么越近越高？",
    ]
    for index, question in enumerate(questions):
        reply = ask(agent, question, f"rfm-detail-{index}")
        assert reply.mode == "knowledge", question
        assert reply.intent == "metric_definition", question
        assert not reply.trace, question
        assert 'rank(method="first")' in reply.answer, question
        assert "pd.qcut" in reply.answer, question
        assert "等频组" in reply.answer, question
        assert "868 人" in reply.answer, question
        assert "recency_days=180" in reply.answer, question
        assert "customer_id" in reply.answer, question


def test_agent_exposes_rules_kmeans_and_ward_rfm_models(agent):
    rules = ask(agent, "规则里的冠军客户有多少人？", "rfm-rules-model")
    kmeans = ask(agent, "K-Means 里的高价值核心客有多少人？", "rfm-kmeans-model")
    ward = ask(agent, "Ward 里的高价值核心客有多少人？", "rfm-ward-model")
    assert rules.result["segmentation_model"] == "rules"
    assert rules.result["matched_customers"] == 941
    assert kmeans.result["segmentation_model"] == "kmeans"
    assert kmeans.result["matched_customers"] == 755
    assert "冻结模型" in kmeans.answer
    assert ward.result["segmentation_model"] == "ward"
    assert ward.result["matched_customers"] == 825


def test_duplicate_order_followup_audits_previous_uk_november_scope(agent):
    session = "duplicate-followup"
    agent.reset(session)
    first = ask(agent, "英国十一月销售额是多少？", session)
    assert first.result["value"] == 1319934.07
    follow = ask(agent, "那重复订单也算上了是吗？", session)
    assert follow.mode == "grounded"
    assert follow.intent == "data_quality"
    assert follow.result_type == "data_quality_duplicates"
    assert follow.trace[0].name == "audit_duplicate_rows"
    assert follow.result["current_net_sales"] == 1319934.07
    assert follow.result["duplicate_surplus_rows"] == 1342
    assert follow.result["affected_invoices"] == 406
    assert follow.result["duplicate_surplus_revenue"] == 5412.14
    assert follow.result["net_sales_if_dedup"] == 1319934.07
    assert follow.result["net_sales_if_duplicates_included"] == 1325346.21
    assert follow.result["valid_lines"] == 76133
    assert follow.result["distinct_orders"] == 2490
    assert "£5,412.14" in follow.answer
    assert "£1,319,934.07" in follow.answer
    assert "£1,325,346.21" in follow.answer
    assert "没有计入" in follow.answer
    assert "一张订单多条商品" in follow.answer

