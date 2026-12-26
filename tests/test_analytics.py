from __future__ import annotations

import pytest

from retailops.analytics import (
    analyze_cancellations,
    compare_periods,
    compose_report,
    generate_chart,
    query_sales_trend,
    run_rfm,
    sales_total,
)
from retailops.analytics.common import AnalyticsError
from retailops.db import database_status, read_connection


def test_database_is_complete_and_quality_checks_pass():
    status = database_status()
    assert status["meta"]["row_count"] == "541909"
    assert status["meta"]["country_count"] == "38"
    assert status["meta"]["customer_count"] == "4338"
    assert status["meta"]["date_min"].startswith("2010-12-01")
    assert status["meta"]["date_max"].startswith("2011-12-09")
    assert all(item["passed"] for item in status["quality_checks"])


def test_uk_october_net_sales_matches_known_gold():
    result = sales_total("2011-10-01", "2011-10-31", "United Kingdom")
    assert result["value"] == pytest.approx(935404.14, abs=0.011)
    assert result["orders"] == 1811
    assert result["customers"] == 1230
    assert result["metric"] == "net_sales_gbp"


def test_adjusted_sales_includes_cancellation_offset_and_is_smaller():
    net_result = sales_total("2011-10-01", "2011-10-31", "United Kingdom", True)
    adjusted_result = sales_total("2011-10-01", "2011-10-31", "United Kingdom", False)
    net = net_result["value"]
    adjusted = adjusted_result["value"]
    cancel = analyze_cancellations("2011-10-01", "2011-10-31", country="United Kingdom")
    assert adjusted < net
    assert adjusted_result["definition"]["label"] == "含取消单调整后销售额"
    assert "取消单负数冲减" in adjusted_result["definition"]["calculation"]
    assert net - adjusted == pytest.approx(
        cancel["total_cancellation_value"], abs=0.011
    )


def test_country_ranking_and_shares_are_consistent():
    result = query_sales_trend(
        "2011-10-01", "2011-10-31", "country", top_k=5
    )
    assert len(result["rows"]) == 5
    assert result["rows"][0]["label"] == "United Kingdom"
    assert result["rows"][0]["value"] == pytest.approx(935404.14, abs=0.011)
    assert result["rows"][0]["share"] > 0.8
    assert [row["value"] for row in result["rows"]] == sorted(
        [row["value"] for row in result["rows"]], reverse=True
    )
    assert sum(row["value"] for row in result["rows"]) <= result["total_value"]


def test_product_ranking_uses_most_frequent_description_as_label(gold):
    expected = gold["R03"]["rows"]
    result = query_sales_trend(
        "2011-10-01", "2011-10-31", "product", top_k=5
    )
    assert [(row["label"], row["value"]) for row in result["rows"]] == [
        (row["label"], row["value"]) for row in expected
    ]


def test_compare_periods_matches_independent_gold(gold):
    result = compare_periods(
        "2011-11-01", "2011-11-30", "2011-10-01", "2011-10-31", top_k=3
    )
    assert result["current"]["value"] == pytest.approx(1503866.78, abs=0.011)
    assert result["previous"]["value"] == pytest.approx(1151263.73, abs=0.011)
    assert result["change"] == pytest.approx(352603.05, abs=0.011)
    assert result["growth_rate"] == pytest.approx(0.306275, abs=0.000002)
    assert result["direction"] == "增长"


def test_cancellation_metrics_match_independent_gold(gold):
    result = analyze_cancellations("2011-10-01", "2011-10-31", top_k=5)
    expected = gold["C01"]
    assert result["total_cancellation_value"] == pytest.approx(
        expected["total_cancellation_value"], abs=0.011
    )
    assert result["cancellation_rate"] == pytest.approx(
        expected["cancellation_rate"], abs=0.0000015
    )
    assert result["rows"][0]["label"] == expected["rows"][0]["label"]
    assert result["rows"][0]["cancellation_value"] == expected["rows"][0]["value"]


def test_rfm_population_segments_and_gold_are_consistent(gold):
    result = run_rfm(top_k=3)
    assert result["population"] == 4338
    assert sum(row["customers"] for row in result["segments"]) == 4338
    assert result["snapshot_date"] == "2011-12-10"
    champions = run_rfm(segment="冠军客户")
    assert champions["matched_customers"] == gold["F01"]["customers"] == 941
    assert champions["matched_monetary"] == pytest.approx(
        gold["F02"]["monetary"], abs=0.011
    )


def test_legacy_kmeans_and_ward_frozen_labels_are_attached():
    kmeans = run_rfm(segment="高价值核心客", model="kmeans", top_k=2)
    ward = run_rfm(segment="高价值核心客", model="ward", top_k=2)
    assert kmeans["segmentation_model"] == "kmeans"
    assert kmeans["matched_customers"] == 755
    assert kmeans["segmentation_model_label"].endswith("K-Means k=4（冻结标签）")
    assert ward["segmentation_model"] == "ward"
    assert ward["matched_customers"] == 825
    assert ward["segmentation_model_label"].endswith("Ward k=4（冻结标签）")


def test_chart_spec_has_single_source_of_truth():
    result = generate_chart(
        "2011-08-01", "2011-10-31", "line", "month"
    )
    assert result["chart_type"] == "line"
    assert result["x"] == ["2011-08", "2011-09", "2011-10"]
    assert len(result["series"][0]["data"]) == 3
    assert result["source"]["group_by"] == "month"


def test_report_combines_tools_with_boundaries():
    result = compose_report("2011-10-01", "2011-10-31")
    markdown = result["markdown"]
    for heading in [
        "经营结论", "国家 / 地区 Top 5", "商品 Top 5",
        "取消订单观察", "RFM 客群结构", "建议动作", "口径与边界",
    ]:
        assert heading in markdown
    assert "£1,151,263.73" in markdown
    assert "没有成本、库存、利润字段" in markdown


@pytest.mark.parametrize(
    "kwargs,message",
    [
        ({"start_date": "2011-10-31", "end_date": "2011-10-01"}, "不能晚于"),
        ({"start_date": "2021-10-01", "end_date": "2021-10-31"}, "不在数据覆盖期"),
        ({"start_date": "2011-10-01", "end_date": "2011-10-31", "group_by": "DROP TABLE"}, "只允许"),
        ({"start_date": "2011-10-01", "end_date": "2011-10-31", "top_k": 0}, "1 到 100"),
    ],
)
def test_invalid_inputs_are_rejected(kwargs, message):
    with pytest.raises(AnalyticsError, match=message):
        query_sales_trend(**kwargs)


def test_database_connection_is_read_only():
    with read_connection() as conn:
        with pytest.raises(Exception, match="readonly|read-only|attempt to write"):
            conn.execute("UPDATE sales SET revenue = 0 WHERE id = 1")

