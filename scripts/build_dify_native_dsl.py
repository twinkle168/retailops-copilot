from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dify" / "RetailOps_Native_Orchestration_v1.yml"
DATASET_ID = "1478441b-b581-4440-8976-d7e3d897161e"
MODEL = {
    "provider": "langgenius/deepseek/deepseek",
    "name": "deepseek-v4-flash",
    "mode": "chat",
    "completion_params": {"temperature": 0.1},
}


def _id() -> str:
    return str(uuid.uuid4())


def _node(
    node_id: str,
    node_type: str,
    title: str,
    x: float,
    y: float,
    data: dict[str, Any],
    *,
    desc: str = "",
) -> dict[str, Any]:
    payload = {
        "desc": desc,
        "selected": False,
        "title": title,
        "type": node_type,
        **data,
    }
    return {
        "data": payload,
        "dragging": False,
        "height": 100,
        "id": node_id,
        "position": {"x": x, "y": y},
        "positionAbsolute": {"x": x, "y": y},
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "type": "custom",
        "width": 244,
        "zIndex": 0,
    }


def _edge(
    source: str,
    target: str,
    source_type: str,
    target_type: str,
    source_handle: str = "source",
) -> dict[str, Any]:
    return {
        "data": {
            "isInIteration": False,
            "isInLoop": False,
            "sourceType": source_type,
            "targetType": target_type,
        },
        "id": f"{source}-{source_handle}-{target}",
        "source": source,
        "sourceHandle": source_handle,
        "target": target,
        "targetHandle": "target",
        "type": "custom",
        "zIndex": 0,
    }


def _conversation_variable(name: str, description: str, value: str = "") -> dict[str, Any]:
    return {
        "description": description,
        "id": _id(),
        "name": name,
        "selector": ["conversation", name],
        "value": value,
        "value_type": "string",
    }


CONTEXT_CODE = r'''
import json


def main(
    query: str,
    uploaded_files: list,
    current_intent: str,
    current_start_date: str,
    current_end_date: str,
    current_country: str,
    current_group_by: str,
    current_exclude: str,
    current_top_k: str,
    last_subject: str,
    active_dataset_id: str,
    dataset_start_date: str,
    dataset_end_date: str,
    dataset_label: str,
) -> dict:
    files = uploaded_files or []
    has_upload = bool(files)
    uploaded_name = str(files[0].get("filename") or "交易数据文件") if files else ""
    history = {
        "current_intent": current_intent or "",
        "current_start_date": current_start_date or "",
        "current_end_date": current_end_date or "",
        "current_country": current_country or "",
        "current_group_by": current_group_by or "",
        "current_exclude": current_exclude or "true",
        "current_top_k": current_top_k or "",
        "last_subject": last_subject or "",
    }
    dataset_text = (
        "当前会话数据集："
        + (dataset_label or "内置 UCI Online Retail")
        + "（dataset_id="
        + (active_dataset_id or "builtin_uci")
        + "），数据覆盖期 "
        + (dataset_start_date or "2010-12-01")
        + " 至 "
        + (dataset_end_date or "2011-12-09")
        + "。只写月份未写年份时使用覆盖期结束年份；相对月份按该覆盖期解释。\n"
    )
    if has_upload:
        text = (
            "【本轮已上传新的交易数据文件："
            + uploaded_name
            + "。必须选择“上传新交易数据文件”分支。】\n"
            + dataset_text
            + "本轮用户附带文字："
            + (query or "")
        )
    else:
        text = (
            dataset_text
            + "本轮用户问题："
            + (query or "")
            + "\n上一轮已确认槽位（仅用于理解追问；本轮未明确说出的字段在抽取时留空，由后续代码继承）：\n"
            + json.dumps(history, ensure_ascii=False)
        )
    return {"extract_query": text, "has_upload": "true" if has_upload else "false"}
'''


ROUTER_CODE = r'''
import calendar
import json
import re
from datetime import date, timedelta


COUNTRIES = [
    "Australia", "Austria", "Bahrain", "Belgium", "Brazil", "Canada",
    "Channel Islands", "Cyprus", "Czech Republic", "Denmark", "EIRE",
    "European Community", "Finland", "France", "Germany", "Greece",
    "Hong Kong", "Iceland", "Israel", "Italy", "Japan", "Lebanon",
    "Lithuania", "Malta", "Netherlands", "Norway", "Poland", "Portugal",
    "RSA", "Saudi Arabia", "Singapore", "Spain", "Sweden", "Switzerland",
    "USA", "United Arab Emirates", "United Kingdom",
]
COUNTRY_MAP = {name.lower(): name for name in COUNTRIES}
COUNTRY_ALIASES = {
    "英国": "United Kingdom", "uk": "United Kingdom", "great britain": "United Kingdom",
    "法国": "France", "德国": "Germany", "荷兰": "Netherlands", "爱尔兰": "EIRE",
    "西班牙": "Spain", "瑞士": "Switzerland", "比利时": "Belgium", "瑞典": "Sweden",
    "澳大利亚": "Australia", "美国": "USA", "意大利": "Italy", "丹麦": "Denmark",
    "挪威": "Norway", "日本": "Japan", "葡萄牙": "Portugal", "芬兰": "Finland",
    "奥地利": "Austria", "新加坡": "Singapore", "波兰": "Poland", "加拿大": "Canada",
    "冰岛": "Iceland", "以色列": "Israel", "希腊": "Greece", "捷克": "Czech Republic",
    "巴西": "Brazil", "马耳他": "Malta", "塞浦路斯": "Cyprus", "中国": "Hong Kong",
    "香港": "Hong Kong",
}
ALL_COUNTRIES = {"all", "全店", "所有国家", "全部国家", "各国"}
FOLLOW_UP_CUES = ("再看", "换成", "改看", "那", "去掉", "算进去", "也算", "第一名", "第一的", "这个国家", "继续", "改成")
SEGMENTS = {
    "冠军客户", "忠诚客户", "高潜新客", "流失预警", "沉睡客户", "一般维系",
    "高价值核心客", "稳定成长中坚", "近期低频新客", "沉睡流失客",
    "沉睡低价值客", "稳定中价值客", "近期低频客",
}


def clean(value) -> str:
    return "" if value is None else str(value).strip()


def parse_date(value: str, is_end: bool, default_year: int) -> str:
    text = clean(value)
    if not text:
        return ""
    match = re.fullmatch(r"(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?", text)
    if not match:
        match = re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号])?", text)
    month_only = False
    if not match:
        match = re.fullmatch(r"(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号])?", text)
        month_only = bool(match)
    if not match:
        return ""
    if month_only:
        year, month = default_year, int(match.group(1))
        day_text = match.group(2)
    else:
        year, month = int(match.group(1)), int(match.group(2))
        day_text = match.group(3)
    day = int(day_text) if day_text else (calendar.monthrange(year, month)[1] if is_end else 1)
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def date_range_ok(start: str, end: str, data_min: date, data_max: date) -> bool:
    try:
        start_day = date.fromisoformat(start)
        end_day = date.fromisoformat(end)
        # Natural-month requests may start/end outside the exact first/last
        # transaction timestamp; they are valid as long as the ranges overlap.
        return start_day <= end_day and end_day >= data_min and start_day <= data_max
    except (TypeError, ValueError):
        return False


def normalize_country(raw: str) -> tuple[bool, str]:
    value = clean(raw)
    if not value or value.lower() in ALL_COUNTRIES:
        return True, ""
    lowered = value.lower()
    if lowered in COUNTRY_ALIASES:
        return True, COUNTRY_ALIASES[lowered]
    if lowered in COUNTRY_MAP:
        return True, COUNTRY_MAP[lowered]
    if value in COUNTRY_ALIASES:
        return True, COUNTRY_ALIASES[value]
    return False, value


def main(
    user_query: str,
    extracted_intent: str,
    extracted_start_date: str,
    extracted_end_date: str,
    extracted_previous_start_date: str,
    extracted_previous_end_date: str,
    extracted_country: str,
    extracted_group_by: str,
    extracted_top_k: float,
    extracted_exclude_cancellations: str,
    extracted_segment: str,
    extracted_rfm_model: str,
    extracted_data_quality_topic: str,
    extracted_wants_chart: bool,
    current_intent: str,
    current_start_date: str,
    current_end_date: str,
    current_country: str,
    current_group_by: str,
    current_exclude: str,
    current_top_k: str,
    last_subject: str,
    active_dataset_id: str,
    dataset_start_date: str,
    dataset_end_date: str,
) -> dict:
    query = clean(user_query)
    lowered = query.lower()
    follow_up = any(cue in query for cue in FOLLOW_UP_CUES)
    dataset_id = clean(active_dataset_id) or "builtin_uci"
    try:
        data_min = date.fromisoformat(clean(dataset_start_date) or "2010-12-01")
        data_max = date.fromisoformat(clean(dataset_end_date) or "2011-12-09")
    except ValueError:
        data_min = date(2010, 12, 1)
        data_max = date(2011, 12, 9)
        dataset_id = "builtin_uci"
    default_year = data_max.year
    intent = clean(extracted_intent).lower()
    if not intent:
        if "报告" in query or "周报" in query or "月报" in query:
            intent = "report"
        elif any(word in lowered for word in ("k-means", "kmeans", "ward", "rfm", "客群", "冠军客户", "高价值客户", "高价值核心客", "忠诚客户", "流失预警", "沉睡客户")):
            intent = "rfm"
        elif "取消" in query and not any(word in query for word in ("算进去", "也算", "去掉", "排除")):
            intent = "cancellations"
        elif re.search(r"比|对比|增长了吗|下降了吗|增长多少|下降多少|变动", query):
            intent = "compare"
        else:
            intent = "sales_query"
    if intent not in {"sales_query", "compare", "rfm", "cancellations", "report", "data_quality"}:
        intent = clean(current_intent).lower() if follow_up and current_intent else "sales_query"

    start = parse_date(extracted_start_date, False, default_year)
    end = parse_date(extracted_end_date, True, default_year)
    only_month_start = bool(re.fullmatch(r"\d{4}[-/.]\d{1,2}", clean(extracted_start_date)))
    if only_month_start and not clean(extracted_end_date):
        end = parse_date(extracted_start_date, True, default_year)
    # A bare year means year-to-date when records stop before December 31.
    if end == f"{default_year}-12-31" and re.search(fr"{default_year}\s*年", query) and not re.search(r"12\s*月", query):
        end = data_max.isoformat()
    if not (start and end) and follow_up and current_start_date and current_end_date:
        start, end = clean(current_start_date), clean(current_end_date)

    previous_start = parse_date(extracted_previous_start_date, False, default_year)
    previous_end = parse_date(extracted_previous_end_date, True, default_year)
    if re.fullmatch(r"\d{4}[-/.]\d{1,2}", clean(extracted_previous_start_date)) and not clean(extracted_previous_end_date):
        previous_end = parse_date(extracted_previous_start_date, True, default_year)

    country_ok, country = normalize_country(extracted_country)
    if not country_ok:
        return {
            "route": "error", "error_message": "无法识别国家或地区：" + clean(extracted_country),
            "intent": intent, "http_path": "", "request_body": "",
            "current_intent": current_intent or "", "start_date": "", "end_date": "",
            "country": country or "", "group_by": "", "exclude": "true", "top_k": "5",
            "segment": "", "rfm_model": "", "last_subject_hint": "",
        }
    if not country and follow_up:
        country = clean(current_country)
    if not country and ("第一名" in query or "第一的" in query) and clean(last_subject):
        country = clean(last_subject)

    raw_top_k = int(extracted_top_k or 0)
    top_k = raw_top_k if 1 <= raw_top_k <= 50 else 5
    exclude = clean(extracted_exclude_cancellations).lower()
    if exclude not in {"true", "false"}:
        if follow_up and current_exclude in {"true", "false"}:
            exclude = current_exclude
        else:
            exclude = "true"

    def fail(message: str) -> dict:
        return {
            "route": "error", "error_message": message,
            "intent": intent, "http_path": "", "request_body": "",
            "current_intent": intent, "start_date": start or "", "end_date": end or "",
            "country": country, "group_by": "", "exclude": exclude, "top_k": str(top_k),
            "segment": "", "rfm_model": "", "last_subject_hint": "",
        }

    if intent == "rfm":
        model = clean(extracted_rfm_model).lower()
        if model not in {"rules", "kmeans", "ward"}:
            model = "kmeans" if any(word in lowered for word in ("k-means", "kmeans", "高价值核心客", "稳定成长中坚", "近期低频新客", "沉睡流失客", "沉睡低价值客", "稳定中价值客", "近期低频客")) else "rules"
        if "ward" in lowered:
            model = "ward"
            if not clean(extracted_segment):
                match = re.search(r"(高价值核心客|稳定中价值客|近期低频客|沉睡低价值客)", query)
                segment = match.group(1) if match else ""
            else:
                segment = clean(extracted_segment)
        elif model == "kmeans" or "k-means" in lowered or "kmeans" in lowered or "高价值核心客" in query:
            model = "kmeans"
            segment = clean(extracted_segment)
            if segment in {"冠军客户", "高价值客户", "高价值"} or not segment and "高价值" in query:
                segment = "高价值核心客"
        else:
            model = "rules"
            segment = clean(extracted_segment)
            if not segment:
                for alias in ("冠军客户", "忠诚客户", "高潜新客", "流失预警客户", "流失预警", "沉睡客户", "一般维系"):
                    if alias in query:
                        segment = "流失预警" if alias == "流失预警客户" else alias
                        break
            if not segment and "高价值客户" in query:
                segment = "冠军客户"
        if dataset_id != "builtin_uci" and model != "rules":
            return fail("当前会话使用上传的新数据集，仅自动计算规则五分位六客群；冻结的 K-Means/Ward 标签只属于内置原始数据。")
        if segment and segment not in SEGMENTS:
            return fail("无法识别 RFM 客群：" + segment)
        payload = {
            "segment": segment or None, "country": country or None,
            "top_k": 10, "model": model, "dataset_id": dataset_id,
        }
        return {
            "route": "ok", "error_message": "", "intent": intent,
            "http_path": "/tools/run-rfm",
            "request_body": json.dumps(payload, ensure_ascii=False),
            "current_intent": intent, "start_date": "", "end_date": "",
            "country": country, "group_by": "segment" if not segment else "segment",
            "exclude": exclude, "top_k": "10", "segment": segment, "rfm_model": model,
            "last_subject_hint": country,
        }

    if intent == "data_quality":
        return fail("RetailOps Copilot - dddify完整版目前支持口径、销售、对比、取消、RFM 与报告；重复行审计不在当前支持范围内。")

    if not (start and end):
        return fail(f"还需要明确的统计周期，例如“{default_year} 年 10 月”或“{default_year}-10-01 至 {default_year}-10-31”。")
    if not date_range_ok(start, end, data_min, data_max):
        return fail(f"查询区间不在当前数据集覆盖期 {data_min.isoformat()} 至 {data_max.isoformat()} 内，请调整日期。")

    group_by = clean(extracted_group_by)
    if group_by not in {"total", "country", "product", "month", "day", "segment"}:
        group_by = ""
    if intent == "sales_query":
        if not group_by or group_by in {"total", "segment"}:
            if follow_up and current_group_by:
                group_by = current_group_by
            elif any(word in query for word in ("国家", "地区", "市场")):
                group_by = "country"
            elif any(word in query for word in ("商品", "产品", "货品")):
                group_by = "product"
            elif any(word in query for word in ("每天", "每日", "逐日")):
                group_by = "day"
            elif any(word in query for word in ("每月", "逐月", "月度趋势", "趋势")):
                group_by = "month"
            else:
                group_by = "month"
        if group_by == "total":
            group_by = "month"
        if not raw_top_k and follow_up and clean(current_top_k).isdigit():
            top_k = int(clean(current_top_k))
        elif not raw_top_k and group_by == "month" and not any(word in query for word in ("趋势", "每月", "逐月", "到", "至")):
            top_k = 1
        if extracted_wants_chart or (("画" in query or "图" in query) and any(word in query for word in ("柱状", "折线", "趋势图", "图表"))):
            chart_by = group_by if group_by in {"month", "country", "product", "day"} else ("country" if "国家" in query else "month")
            chart_payload = {
                "start_date": start, "end_date": end,
                "chart_type": "bar" if "柱状" in query else "line",
                "group_by": chart_by, "country": country or None,
                "exclude_cancellations": exclude == "true", "top_k": top_k,
                "dataset_id": dataset_id,
            }
            return {
                "route": "ok", "error_message": "", "intent": intent,
                "http_path": "/tools/generate-chart",
                "request_body": json.dumps(chart_payload, ensure_ascii=False),
                "current_intent": intent, "start_date": start, "end_date": end,
                "country": country, "group_by": chart_by, "exclude": exclude,
                "top_k": str(top_k), "segment": "", "rfm_model": "", "last_subject_hint": country,
            }
        payload = {
            "start_date": start, "end_date": end, "group_by": group_by,
            "country": country or None, "exclude_cancellations": exclude == "true", "top_k": top_k,
            "dataset_id": dataset_id,
        }
        return {
            "route": "ok", "error_message": "", "intent": intent,
            "http_path": "/tools/query-sales-trend",
            "request_body": json.dumps(payload, ensure_ascii=False),
            "current_intent": intent, "start_date": start, "end_date": end,
            "country": country, "group_by": group_by, "exclude": exclude,
            "top_k": str(top_k), "segment": "", "rfm_model": "", "last_subject_hint": country,
        }

    if intent == "compare":
        if not previous_start and not previous_end:
            previous_end = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
            previous_start = previous_end[:8] + "01"
        if not (previous_start and previous_end):
            return fail("周期对比需要本期和上期两组完整日期。")
        if not date_range_ok(previous_start, previous_end, data_min, data_max):
            return fail(f"对比基期不在当前数据集覆盖期 {data_min.isoformat()} 至 {data_max.isoformat()} 内。")
        by = group_by if group_by in {"country", "product"} else "country"
        payload = {
            "current_start": start, "current_end": end,
            "previous_start": previous_start, "previous_end": previous_end,
            "country": country or None, "exclude_cancellations": exclude == "true",
            "by": by, "top_k": top_k if top_k <= 50 else 5,
            "dataset_id": dataset_id,
        }
        return {
            "route": "ok", "error_message": "", "intent": intent,
            "http_path": "/tools/compare-periods",
            "request_body": json.dumps(payload, ensure_ascii=False),
            "current_intent": intent, "start_date": start, "end_date": end,
            "country": country, "group_by": by, "exclude": exclude,
            "top_k": str(payload["top_k"]), "segment": "", "rfm_model": "", "last_subject_hint": country,
        }

    if intent == "cancellations":
        group_by = group_by if group_by in {"country", "product"} else "country"
        payload = {
            "start_date": start, "end_date": end, "group_by": group_by,
            "country": country or None, "top_k": min(top_k, 50),
            "dataset_id": dataset_id,
        }
        return {
            "route": "ok", "error_message": "", "intent": intent,
            "http_path": "/tools/analyze-cancellations",
            "request_body": json.dumps(payload, ensure_ascii=False),
            "current_intent": intent, "start_date": start, "end_date": end,
            "country": country, "group_by": group_by, "exclude": "true",
            "top_k": str(min(top_k, 50)), "segment": "", "rfm_model": "", "last_subject_hint": country,
        }

    if intent == "report":
        title = "经营周报" if "周报" in query or "周" in query else ("经营月报" if "月报" in query or "月" in query else "经营报告")
        payload = {
            "start_date": start, "end_date": end,
            "country": country or None, "title": title, "dataset_id": dataset_id,
        }
        return {
            "route": "ok", "error_message": "", "intent": intent,
            "http_path": "/tools/compose-weekly-report",
            "request_body": json.dumps(payload, ensure_ascii=False),
            "current_intent": intent, "start_date": start, "end_date": end,
            "country": country, "group_by": "", "exclude": exclude,
            "top_k": "5", "segment": "", "rfm_model": "", "last_subject_hint": country,
        }

    return fail("暂不支持该查询意图。")
'''


RESULT_PARSE_CODE = r'''
import json


def main(status_code: float, body: str, selected_country: str, intent: str) -> dict:
    try:
        payload = json.loads(body or "{}")
    except Exception:
        return {
            "route": "error",
            "error_message": "工具返回了无法解析的响应。",
            "tool_json": "",
            "last_subject": selected_country or "",
        }
    if int(status_code or 0) >= 400 or "detail" in payload:
        return {
            "route": "error",
            "error_message": str(payload.get("detail") or "分析工具调用失败。")[:300],
            "tool_json": json.dumps(payload, ensure_ascii=False),
            "last_subject": selected_country or "",
        }
    subject = (selected_country or "").strip()
    if not subject and intent == "sales_query":
        rows = payload.get("rows") or []
        if rows and payload.get("group_by") == "country":
            subject = str(rows[0].get("country") or rows[0].get("label") or "")
    if not subject and intent == "cancellations":
        rows = payload.get("rows") or []
        if rows:
            subject = str(rows[0].get("label") or rows[0].get("country") or "")
    return {
        "route": "ok",
        "error_message": "",
        "tool_json": json.dumps(payload, ensure_ascii=False),
        "last_subject": subject,
    }
'''


UPLOAD_RESULT_CODE = r'''
import json


def main(status_code: float, body: str) -> dict:
    empty = {
        "route": "error",
        "error_message": "",
        "empty_text": "",
        "dataset_id": "",
        "dataset_label": "",
        "dataset_start_date": "",
        "dataset_end_date": "",
        "dataset_rows": "",
        "dataset_customers": "",
        "dataset_countries": "",
        "dataset_quality": "",
    }
    try:
        payload = json.loads(body or "{}")
    except Exception:
        return {**empty, "error_message": "上传接口返回了无法解析的响应。"}
    if int(status_code or 0) >= 400 or "detail" in payload:
        return {
            **empty,
            "error_message": str(payload.get("detail") or f"上传失败（HTTP {int(status_code or 0)}）")[:500],
        }
    dataset_id = str(payload.get("dataset_id") or "")
    if not dataset_id.startswith("ds_"):
        return {**empty, "error_message": "上传响应缺少合法的 dataset_id。"}
    return {
        "route": "ok",
        "error_message": "",
        "empty_text": "",
        "dataset_id": dataset_id,
        "dataset_label": str(payload.get("label") or dataset_id),
        "dataset_start_date": str(payload.get("date_min") or ""),
        "dataset_end_date": str(payload.get("date_max") or ""),
        "dataset_rows": str(payload.get("row_count") or ""),
        "dataset_customers": str(payload.get("customer_count") or ""),
        "dataset_countries": str(payload.get("country_count") or ""),
        "dataset_quality": f"{payload.get('quality_passed', 0)}/{payload.get('quality_total', 0)}",
    }
'''


BUILTIN_SWITCH_CODE = r'''
def main() -> dict:
    return {"empty_text": ""}
'''


def _llm_node(
    node_id: str,
    title: str,
    x: int,
    y: int,
    system: str,
    user: str,
    *,
    temperature: float = 0.1,
    max_tokens: int = 1200,
) -> dict[str, Any]:
    model = {**MODEL, "completion_params": {"temperature": temperature, "max_tokens": max_tokens}}
    return _node(
        node_id,
        "llm",
        title,
        x,
        y,
        {
            "context": {"enabled": False, "variable_selector": []},
            "memory": {
                "query_prompt_template": "{{#sys.query#}}",
                "role_prefix": {"assistant": "", "user": ""},
                "window": {"enabled": False, "size": 10},
            },
            "model": model,
            "prompt_template": [
                {"id": _id(), "role": "system", "text": system},
                {"id": _id(), "role": "user", "text": user},
            ],
            "reasoning_format": "separated",
            "vision": {"enabled": False},
        },
    )


def build_dsl(dataset_id: str) -> dict[str, Any]:
    start = "start"
    classify = "question_classifier"
    knowledge = "knowledge_retrieval"
    llm_definition = "llm_definition"
    answer_definition = "answer_definition"
    answer_scope = "answer_out_of_scope"
    answer_clarify = "answer_clarify"
    memory_context = "context_builder"
    parameter_extract = "parameter_extractor"
    router = "route_code"
    if_else = "route_branch"
    http_tool = "http_tool"
    result_parse = "result_parser"
    llm_answer = "llm_data_answer"
    assigner = "session_assigner"
    answer_data = "answer_data"
    answer_error = "answer_route_error"
    upload_http = "dataset_upload_http"
    upload_result = "dataset_upload_result"
    upload_branch = "dataset_upload_branch"
    upload_assigner = "dataset_upload_assigner"
    upload_answer_ok = "dataset_upload_answer_ok"
    upload_answer_error = "dataset_upload_answer_error"
    switch_code = "dataset_switch_builtin_code"
    switch_assigner = "dataset_switch_builtin_assigner"
    switch_answer = "dataset_switch_builtin_answer"

    nodes = [
        _node(start, "start", "开始 · 接收经营问题", 40, 360, {"variables": []}),
        _node(
            classify,
            "question-classifier",
            "问题分类 · DeepSeek",
            660,
            360,
            {
                "classes": [
                    {"id": "1", "name": "指标口径与定义", "label": "CLASS 1"},
                    {"id": "2", "name": "经营数据查询与报告", "label": "CLASS 2"},
                    {"id": "3", "name": "超出数据范围", "label": "CLASS 3"},
                    {"id": "4", "name": "信息不足或闲聊", "label": "CLASS 4"},
                    {"id": "5", "name": "上传新交易数据文件", "label": "CLASS 5"},
                    {"id": "6", "name": "切回内置数据", "label": "CLASS 6"},
                ],
                "instruction": (
                    "只做路由分类，不回答业务问题。"
                    "输入如果带有【本轮已上传新的交易数据文件】标记，必须选择“上传新交易数据文件”；"
                    "没有该标记时绝不能选择上传分支。"
                    "没有上传文件时，只有用户明确要求切回/恢复/重新使用内置原始数据才选择“切回内置数据”；普通业务问题不能选该类。"
                    "指标计算方法、字段含义、为什么排除取消单、RFM 分数原理属于“指标口径与定义”；"
                    "查询销售额、订单、客单价、排名、趋势、对比、RFM 客群、取消金额/取消率、经营报告属于“经营数据查询与报告”；"
                    "库存、利润、成本、供应商、投诉、退款原因、广告费用、预测销量属于“超出数据范围”；"
                    "含糊到无法判断对象的问题属于“信息不足或闲聊”。"
                    "必须结合输入中的上一轮槽位判断追问：“再看 11 月”“换成法国”属于经营数据；"
                    "“把取消订单也算进去再看”是修改经营数据口径，不是指标定义；只有问概念、公式、原理或边界时才属于指标定义。"
                ),
                "model": {**MODEL, "completion_params": {"temperature": 0.1}},
                "query_variable_selector": [memory_context, "extract_query"],
                "vision": {"enabled": False},
            },
        ),
        _node(
            knowledge,
            "knowledge-retrieval",
            "原生知识检索 · bge-m3 hybrid",
            1000,
            40,
            {
                "dataset_ids": [dataset_id],
                "query_attachment_selector": [],
                "query_variable_selector": ["sys", "query"],
                "retrieval_mode": "multiple",
                "multiple_retrieval_config": {
                    "top_k": 4,
                    "score_threshold": None,
                    "reranking_enable": False,
                    "reranking_mode": "weighted_score",
                    "reranking_model": {
                        "provider": "langgenius/cohere/cohere",
                        "model": "rerank-english-v3.0",
                    },
                    "weights": {
                        "weight_type": "customized",
                        "vector_setting": {
                            "vector_weight": 0.7,
                            "embedding_provider_name": "langgenius/ollama/ollama",
                            "embedding_model_name": "bge-m3",
                        },
                        "keyword_setting": {"keyword_weight": 0.3},
                    },
                },
            },
            desc="只检索五份口径手册，不包含任何交易行",
        ),
        _llm_node(
            llm_definition,
            "口径回答 LLM",
            1340,
            40,
            (
                "你是 RetailOps 的指标口径解释助手。只允许依据给定知识库片段回答；"
                "不得使用模型记忆补充事实。必须保留字段名、公式、否定条件、单位和边界。"
                "若片段不足以回答，明确说知识库没有检索到。不要输出虚构数字。"
            ),
            (
                "用户问题：{{#sys.query#}}\n\n"
                "Dify 原生知识库检索片段：\n{{#knowledge_retrieval.result#}}\n\n"
                "请用中文给出清晰回答，并在末尾列出引用的手册章节标题。"
            ),
        ),
        _node(answer_definition, "answer", "输出口径解释", 1680, 50, {"answer": "{{#llm_definition.text#}}", "variables": []}),
        _node(
            answer_scope,
            "answer",
            "拒答 · 数据边界",
            1000,
            270,
            {
                "answer": (
                    "当前会话的数据集只包含零售历史交易账本，不包含库存、成本、利润、供应商、交期、"
                    "投诉原因、广告费用或经过验证的未来销量，因此无法回答这个问题。"
                    "你可以改问历史净销售额、取消订单、RFM 客群或经营报告。"
                ),
                "variables": [],
            },
        ),
        _node(
            answer_clarify,
            "answer",
            "澄清所需条件",
            1000,
            420,
            {
                "answer": "我还不确定你要看的对象。请补充时间范围、国家或指标，例如“2024 年 1 月英国净销售额是多少？”；如果要换一份数据，请直接上传新的交易数据文件。",
                "variables": [],
            },
        ),
        _node(
            memory_context,
            "code",
            "原生 Code · 组装问题与历史槽位",
            320,
            360,
            {
                "code": CONTEXT_CODE,
                "code_language": "python3",
                "outputs": {
                    "extract_query": {"children": None, "type": "string"},
                    "has_upload": {"children": None, "type": "string"},
                },
                "variables": [
                    {"variable": "query", "value_selector": [start, "sys.query"], "value_type": "string"},
                    {"variable": "uploaded_files", "value_selector": [start, "sys.files"], "value_type": "array[file]"},
                    *[
                        {"variable": name, "value_selector": ["conversation", name], "value_type": "string"}
                        for name in (
                            "current_intent", "current_start_date", "current_end_date",
                            "current_country", "current_group_by", "current_exclude",
                            "current_top_k", "last_subject", "active_dataset_id",
                            "dataset_start_date", "dataset_end_date", "dataset_label",
                        )
                    ],
                ],
            },
            desc="检测 sys.files 上传文件，并读取当前会话绑定的数据集与查询槽位",
        ),
        _node(
            parameter_extract,
            "parameter-extractor",
            "原生参数抽取 · DeepSeek",
            1340,
            550,
            {
                "instruction": (
                    "抽取经营查询参数，不计算也不回答。只抽取本轮用户明确说出的内容；"
                    "没有提到的字段返回空字符串（top_k 返回 0），不要从历史机械复制。"
                    "intent 只能是 sales_query/compare/rfm/cancellations/report/data_quality；"
                    "sales_query 包括总额、趋势、国家/商品排行、订单数、客单价；"
                    "compare 是两周期比较；rfm 是客户分群；cancellations 是取消金额/取消率；"
                    "report 是经营报告；data_quality 是重复订单追问。"
                    "日期统一 YYYY-MM-DD；只写月份未写年份时，使用输入中“当前会话数据集”的覆盖期结束年份，按该年完整自然月补全；"
                    "“上个月/这个月”等相对时间按该数据集覆盖期解释。"
                    "compare 时按输入中的数据集年份补全本期与上期完整日期。"
                    "只能查询当前会话数据集覆盖期内的日期，不要擅自改问内置数据。"
                    "country 填英文国家名；全店/所有国家填 ALL；"
                    "若本轮说‘第一名/这个国家’则从历史 last_subject 取国家。"
                    "group_by 只能是 total/country/product/month/day/segment；"
                    "top_k 把前五/五个解析为 5，前三解析为 3，未提及时为 0。"
                    "exclude_cancellations 只填 'true'（明确排除）、'false'（明确把取消也算进去）"
                    "或空字符串（未表态，代码默认 true）。"
                    "rfm_model 只能规则 rules、kmeans、ward；没有明确模型留空。"
                    "高价值客户默认冠军客户；明确说高价值核心客/K-Means 才是高价值核心客。"
                    "wants_chart 只在明确要求画图时 true。"
                ),
                "model": {**MODEL, "completion_params": {"temperature": 0}},
                "parameters": [
                    {"name": "intent", "type": "string", "description": "本轮经营查询意图", "required": False},
                    {"name": "start_date", "type": "string", "description": "本轮明确起始日期 YYYY-MM-DD 或 YYYY-MM", "required": False},
                    {"name": "end_date", "type": "string", "description": "本轮明确结束日期 YYYY-MM-DD 或 YYYY-MM", "required": False},
                    {"name": "previous_start_date", "type": "string", "description": "对比基期开始 YYYY-MM-DD 或 YYYY-MM", "required": False},
                    {"name": "previous_end_date", "type": "string", "description": "对比基期结束 YYYY-MM-DD 或 YYYY-MM", "required": False},
                    {"name": "country", "type": "string", "description": "英文国家名；全店填 ALL；未提及留空", "required": False},
                    {"name": "group_by", "type": "string", "description": "total/country/product/month/day/segment；未提及留空", "required": False},
                    {"name": "top_k", "type": "number", "description": "Top K；未提及返回 0", "required": False},
                    {"name": "exclude_cancellations", "type": "string", "description": "true/false/空字符串", "required": False},
                    {"name": "segment", "type": "string", "description": "RFM 客群名；未提及留空", "required": False},
                    {"name": "rfm_model", "type": "string", "description": "rules/kmeans/ward；未明确留空", "required": False},
                    {"name": "data_quality_topic", "type": "string", "description": "duplicates/missing_customers/general；否则留空", "required": False},
                    {"name": "wants_chart", "type": "boolean", "description": "用户是否明确要求画图", "required": False},
                ],
                "query": [memory_context, "extract_query"],
                "reasoning_mode": "prompt",
                "vision": {"enabled": False},
            },
            desc="原生 Parameter Extractor，所有可选字段缺失有确定默认值",
        ),
        _node(
            router,
            "code",
            "原生 Code · 槽位继承 + 白名单 + 路由",
            1680,
            530,
            {
                "code": ROUTER_CODE,
                "code_language": "python3",
                "outputs": {
                    **{
                        name: {"children": None, "type": "string"}
                        for name in (
                            "route", "error_message", "intent", "http_path", "request_body",
                            "current_intent", "start_date", "end_date", "country",
                            "group_by", "exclude", "top_k", "segment", "rfm_model",
                            "last_subject_hint",
                        )
                    }
                },
                "variables": [
                    {"variable": "user_query", "value_selector": [start, "sys.query"], "value_type": "string"},
                    *[
                        {
                            "variable": "extracted_" + name,
                            "value_selector": [parameter_extract, name],
                            "value_type": value_type,
                        }
                        for name, value_type in (
                            ("intent", "string"), ("start_date", "string"), ("end_date", "string"),
                            ("previous_start_date", "string"), ("previous_end_date", "string"),
                            ("country", "string"), ("group_by", "string"), ("top_k", "number"),
                            ("exclude_cancellations", "string"), ("segment", "string"),
                            ("rfm_model", "string"), ("data_quality_topic", "string"),
                            ("wants_chart", "boolean"),
                        )
                    ],
                    *[
                        {"variable": name, "value_selector": ["conversation", name], "value_type": "string"}
                        for name in (
                            "current_intent", "current_start_date", "current_end_date",
                            "current_country", "current_group_by", "current_exclude",
                            "current_top_k", "last_subject", "active_dataset_id",
                            "dataset_start_date", "dataset_end_date",
                        )
                    ],
                ],
            },
            desc="Python 只做动态日期范围/国家/枚举校验、槽位继承、dataset_id 注入和工具 JSON 生成",
        ),
        _node(
            if_else,
            "if-else",
            "IF · 参数是否通过校验",
            2020,
            550,
            {
                "cases": [{
                    "case_id": "true",
                    "conditions": [{
                        "comparison_operator": "is",
                        "id": _id(),
                        "value": "ok",
                        "varType": "string",
                        "variable_selector": [router, "route"],
                    }],
                    "id": "true",
                    "logical_operator": "and",
                }],
                "isInIteration": False,
                "isInLoop": False,
            },
        ),
        _node(
            answer_error,
            "answer",
            "输出校验/工具错误",
            2360,
            820,
            {"answer": "**需要补充或调整条件**\n\n{{#route_code.error_message#}}", "variables": []},
        ),
        _node(
            http_tool,
            "http-request",
            "原生 HTTP 工具 · 动态白名单端点",
            2360,
            510,
            {
                "authorization": {"config": None, "type": "no-auth"},
                "body": {
                    "data": [{
                        "id": "native-route-body",
                        "key": "",
                        "type": "text",
                        "value": "{{#route_code.request_body#}}",
                    }],
                    "type": "raw-text",
                },
                "headers": "Content-Type: application/json\n",
                "method": "post",
                "params": "",
                "retry_config": {
                    "max_retries": 1,
                    "retry_enabled": True,
                    "retry_interval": 200,
                },
                "ssl_verify": True,
                "timeout": {
                    "connect": 10,
                    "max_connect_timeout": 0,
                    "max_read_timeout": 0,
                    "max_write_timeout": 0,
                    "read": 45,
                    "write": 0,
                },
                "url": "{{#env.RETAILOPS_API_BASE#}}{{#route_code.http_path#}}",
                "variables": [],
            },
            desc="URL 路径和 JSON 均由 Code 白名单节点生成，仅调用确定性 /tools/* 接口",
        ),
        _node(
            result_parse,
            "code",
            "原生 Code · 工具结果自检",
            2700,
            510,
            {
                "code": RESULT_PARSE_CODE,
                "code_language": "python3",
                "outputs": {
                    **{name: {"children": None, "type": "string"} for name in ("route", "error_message", "tool_json", "last_subject")}
                },
                "variables": [
                    {"variable": "status_code", "value_selector": [http_tool, "status_code"], "value_type": "number"},
                    {"variable": "body", "value_selector": [http_tool, "body"], "value_type": "string"},
                    {"variable": "selected_country", "value_selector": [router, "country"], "value_type": "string"},
                    {"variable": "intent", "value_selector": [router, "intent"], "value_type": "string"},
                ],
            },
            desc="解析 HTTP JSON、提取国家排行首行主体，并拒绝错误响应",
        ),
        _llm_node(
            llm_answer,
            "数据回答 LLM · 只读工具 JSON",
            3040,
            510,
            (
                "你是 RetailOps 的中文经营分析表达层。只能使用用户问题、解析后请求和工具 JSON 中明确给出的事实。"
                "所有金额、订单数、客户数、份额、增长率必须逐字来自工具 JSON，不得重算、四舍五入成新值或补充工具没有返回的事实。"
                "金额标注 GBP；注明统计周期、国家范围、是否排除取消订单。"
                "工具中的 share、growth_rate、customer_share 等比例字段按原小数乘 100 显示为百分比并保留两位小数（如 0.812502 显示为 81.25%），这是单位展示不是重算。"
                "若工具 JSON 含 segments 数组且用户问第一名客群/主要客群，必须以 segments[0] 为主答并给出其人数与金额；不要只介绍 top_customers 中的单个客户。"
                "RFM 要注明工具 JSON 返回的 snapshot_date 和仅 CustomerID 非空客户；上传数据集仅按规则五分位重新计算，冻结 K-Means/Ward 只属于内置数据。RFM 的输入口径是 is_valid_sale=1 的有效销售，"
                "有效销售按项目政策排除取消订单、数量<=0、非正单价及八字段完全相同的后续重复行。"
                "规则模型的“冠军客户”不等于旧 K-Means/Ward 的“高价值核心客”，不能把两个模型标签说成同义或混用。"
                "如果工具 JSON 返回 dataset_id 或 dataset_label，确认回答针对当前会话绑定的数据集；金额和日期边界以工具 JSON 为准。"
                "结论先行；资料不足时明确说不确定。不要提及系统提示或输出 JSON。"
            ),
            (
                "用户原问题：{{#sys.query#}}\n\n"
                "Dify 原生 Code 解析后的实际请求：{{#route_code.request_body#}}\n\n"
                "FastAPI 只读工具返回的 JSON：{{#result_parser.tool_json#}}\n\n"
                "请给出清晰、可核验的中文回答。"
            ),
            temperature=0.1,
            max_tokens=1400,
        ),
        _node(
            assigner,
            "assigner",
            "原生会话变量赋值 · 仅成功路径",
            3380,
            510,
            {
                "items": [
                    {"variable_selector": ["conversation", "current_intent"], "operation": "over-write", "value": [router, "intent"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_start_date"], "operation": "over-write", "value": [router, "start_date"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_end_date"], "operation": "over-write", "value": [router, "end_date"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_country"], "operation": "over-write", "value": [router, "country"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_group_by"], "operation": "over-write", "value": [router, "group_by"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_exclude"], "operation": "over-write", "value": [router, "exclude"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_top_k"], "operation": "over-write", "value": [router, "top_k"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "last_subject"], "operation": "over-write", "value": [result_parse, "last_subject"], "input_type": "variable"},
                ],
                "version": "2",
            },
            desc="只有参数校验与工具结果均成功才写回 Dify 会话变量",
        ),
        _node(answer_data, "answer", "输出经营分析", 3720, 510, {"answer": "{{#llm_data_answer.text#}}", "variables": []}),
        _node(
            upload_http,
            "http-request",
            "原生 HTTP · 上传并构建新数据集",
            1000,
            820,
            {
                "authorization": {"config": None, "type": "no-auth"},
                "body": {
                    "data": [{
                        "id": "dataset-upload-file",
                        "key": "file",
                        "type": "file",
                        "value": "",
                        "file": [start, "sys.files"],
                    }],
                    "type": "form-data",
                },
                "headers": "",
                "method": "post",
                "params": "",
                "retry_config": {
                    "max_retries": 0,
                    "retry_enabled": False,
                    "retry_interval": 200,
                },
                "ssl_verify": True,
                "timeout": {
                    "connect": 15,
                    "max_connect_timeout": 0,
                    "max_read_timeout": 0,
                    "max_write_timeout": 0,
                    "read": 180,
                    "write": 180,
                },
                "url": "{{#env.RETAILOPS_API_BASE#}}/datasets/upload",
                "variables": [],
            },
            desc="将用户上传的 xlsx/csv 作为 multipart/form-data 发送到确定性工具后端，隔离建库",
        ),
        _node(
            upload_result,
            "code",
            "原生 Code · 上传结果校验",
            1340,
            820,
            {
                "code": UPLOAD_RESULT_CODE,
                "code_language": "python3",
                "outputs": {
                    **{
                        name: {"children": None, "type": "string"}
                        for name in (
                            "route", "error_message", "empty_text", "dataset_id", "dataset_label",
                            "dataset_start_date", "dataset_end_date", "dataset_rows",
                            "dataset_customers", "dataset_countries", "dataset_quality",
                        )
                    }
                },
                "variables": [
                    {"variable": "status_code", "value_selector": [upload_http, "status_code"], "value_type": "number"},
                    {"variable": "body", "value_selector": [upload_http, "body"], "value_type": "string"},
                ],
            },
            desc="解析上传接口返回的 dataset_id、真实数据覆盖期与质量检查",
        ),
        _node(
            upload_branch,
            "if-else",
            "IF · 新数据集是否构建成功",
            1680,
            820,
            {
                "cases": [{
                    "case_id": "true",
                    "conditions": [{
                        "comparison_operator": "is",
                        "id": _id(),
                        "value": "ok",
                        "varType": "string",
                        "variable_selector": [upload_result, "route"],
                    }],
                    "id": "true",
                    "logical_operator": "and",
                }],
                "isInIteration": False,
                "isInLoop": False,
            },
        ),
        _node(
            upload_assigner,
            "assigner",
            "原生 Assigner · 绑定新数据集并清空旧槽位",
            2020,
            780,
            {
                "items": [
                    {"variable_selector": ["conversation", "active_dataset_id"], "operation": "over-write", "value": [upload_result, "dataset_id"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "dataset_start_date"], "operation": "over-write", "value": [upload_result, "dataset_start_date"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "dataset_end_date"], "operation": "over-write", "value": [upload_result, "dataset_end_date"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "dataset_label"], "operation": "over-write", "value": [upload_result, "dataset_label"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_intent"], "operation": "over-write", "value": [upload_result, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_start_date"], "operation": "over-write", "value": [upload_result, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_end_date"], "operation": "over-write", "value": [upload_result, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_country"], "operation": "over-write", "value": [upload_result, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_group_by"], "operation": "over-write", "value": [upload_result, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_exclude"], "operation": "over-write", "value": "true", "input_type": "constant"},
                    {"variable_selector": ["conversation", "current_top_k"], "operation": "over-write", "value": "5", "input_type": "constant"},
                    {"variable_selector": ["conversation", "last_subject"], "operation": "over-write", "value": [upload_result, "empty_text"], "input_type": "variable"},
                ],
                "version": "2",
            },
            desc="仅上传成功后激活新 dataset_id；清空旧数据集的时间/国家/口径槽位，防止串库",
        ),
        _node(
            upload_answer_ok,
            "answer",
            "输出 · 新数据集已激活",
            2360,
            760,
            {
                "answer": (
                    "**已上传并切换到新数据集**\n\n"
                    "- 数据集 ID：`{{#dataset_upload_result.dataset_id#}}`\n"
                    "- 名称：{{#dataset_upload_result.dataset_label#}}\n"
                    "- 交易行数：{{#dataset_upload_result.dataset_rows#}}\n"
                    "- 数据覆盖期：{{#dataset_upload_result.dataset_start_date#}} 至 {{#dataset_upload_result.dataset_end_date#}}\n"
                    "- 可识别客户：{{#dataset_upload_result.dataset_customers#}} 人\n"
                    "- 国家/地区：{{#dataset_upload_result.dataset_countries#}} 个\n"
                    "- 数据质量闸门：{{#dataset_upload_result.dataset_quality#}} 通过\n\n"
                    "后续本会话的销售、对比、取消订单、RFM 和经营报告都会使用这份新文档。"
                    "RFM 已按新数据重新计算规则五分位六客群；冻结的 K-Means/Ward 标签只属于内置原始数据。"
                    "现在可以直接问：“这份数据里英国销售额最高的是哪个月？”"
                ),
                "variables": [],
            },
        ),
        _node(
            upload_answer_error,
            "answer",
            "输出 · 上传失败",
            2020,
            980,
            {
                "answer": (
                    "**新交易数据上传失败**\n\n{{#dataset_upload_result.error_message#}}\n\n"
                    "当前会话仍保持原来的数据集，没有切换，也没有修改已有查询上下文。"
                ),
                "variables": [],
            },
        ),
        _node(
            switch_code,
            "code",
            "原生 Code · 生成空槽位值",
            1000,
            1130,
            {
                "code": BUILTIN_SWITCH_CODE,
                "code_language": "python3",
                "outputs": {"empty_text": {"children": None, "type": "string"}},
                "variables": [],
            },
            desc="显式输出空字符串，供 Assigner 清空旧槽位并通过 Dify 发布前检查",
        ),
        _node(
            switch_assigner,
            "assigner",
            "原生 Assigner · 切回内置数据集",
            1340,
            1130,
            {
                "items": [
                    {"variable_selector": ["conversation", "active_dataset_id"], "operation": "over-write", "value": "builtin_uci", "input_type": "constant"},
                    {"variable_selector": ["conversation", "dataset_start_date"], "operation": "over-write", "value": "2010-12-01", "input_type": "constant"},
                    {"variable_selector": ["conversation", "dataset_end_date"], "operation": "over-write", "value": "2011-12-09", "input_type": "constant"},
                    {"variable_selector": ["conversation", "dataset_label"], "operation": "over-write", "value": "内置 UCI Online Retail", "input_type": "constant"},
                    {"variable_selector": ["conversation", "current_intent"], "operation": "over-write", "value": [switch_code, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_start_date"], "operation": "over-write", "value": [switch_code, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_end_date"], "operation": "over-write", "value": [switch_code, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_country"], "operation": "over-write", "value": [switch_code, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_group_by"], "operation": "over-write", "value": [switch_code, "empty_text"], "input_type": "variable"},
                    {"variable_selector": ["conversation", "current_exclude"], "operation": "over-write", "value": "true", "input_type": "constant"},
                    {"variable_selector": ["conversation", "current_top_k"], "operation": "over-write", "value": "5", "input_type": "constant"},
                    {"variable_selector": ["conversation", "last_subject"], "operation": "over-write", "value": [switch_code, "empty_text"], "input_type": "variable"},
                ],
                "version": "2",
            },
            desc="显式切回内置数据，恢复内置覆盖期并清空上传数据集的旧槽位",
        ),
        _node(
            switch_answer,
            "answer",
            "输出 · 已切回内置数据",
            1680,
            1130,
            {
                "answer": (
                    "**已切回内置原始数据集**\n\n"
                    "- 数据集：内置 UCI Online Retail（`builtin_uci`）\n"
                    "- 数据覆盖期：2010-12-01 至 2011-12-09\n"
                    "- 可识别客户：4,338 人；国家/地区：38 个\n\n"
                    "此前的上传槽位已清空。现在可以直接问：“2011 年 10 月英国净销售额是多少？”"
                ),
                "variables": [],
            },
        ),
    ]

    edges = [
        _edge(start, memory_context, "start", "code"),
        _edge(memory_context, classify, "code", "question-classifier"),
        _edge(classify, knowledge, "question-classifier", "knowledge-retrieval", "1"),
        _edge(classify, parameter_extract, "question-classifier", "parameter-extractor", "2"),
        _edge(classify, answer_scope, "question-classifier", "answer", "3"),
        _edge(classify, answer_clarify, "question-classifier", "answer", "4"),
        _edge(classify, upload_http, "question-classifier", "http-request", "5"),
        _edge(classify, switch_code, "question-classifier", "code", "6"),
        _edge(knowledge, llm_definition, "knowledge-retrieval", "llm"),
        _edge(llm_definition, answer_definition, "llm", "answer"),
        _edge(parameter_extract, router, "parameter-extractor", "code"),
        _edge(router, if_else, "code", "if-else"),
        _edge(if_else, http_tool, "if-else", "http-request", "true"),
        _edge(if_else, answer_error, "if-else", "answer", "false"),
        _edge(http_tool, result_parse, "http-request", "code"),
        _edge(result_parse, llm_answer, "code", "llm"),
        _edge(llm_answer, assigner, "llm", "assigner"),
        _edge(assigner, answer_data, "assigner", "answer"),
        _edge(upload_http, upload_result, "http-request", "code"),
        _edge(upload_result, upload_branch, "code", "if-else"),
        _edge(upload_branch, upload_assigner, "if-else", "assigner", "true"),
        _edge(upload_branch, upload_answer_error, "if-else", "answer", "false"),
        _edge(upload_assigner, upload_answer_ok, "assigner", "answer"),
        _edge(switch_code, switch_assigner, "code", "assigner"),
        _edge(switch_assigner, switch_answer, "assigner", "answer"),
    ]
    conversation_variables = [
        _conversation_variable("current_intent", "最近成功查询的意图", ""),
        _conversation_variable("current_start_date", "最近成功查询起始日期", ""),
        _conversation_variable("current_end_date", "最近成功查询结束日期", ""),
        _conversation_variable("current_country", "最近成功查询国家（空为全店）", ""),
        _conversation_variable("current_group_by", "最近成功查询分组维度", ""),
        _conversation_variable("current_exclude", "最近成功查询是否排除取消单", "true"),
        _conversation_variable("current_top_k", "最近成功查询 Top K", "5"),
        _conversation_variable("last_subject", "国家排行首行主体，用于第一名/这个国家", ""),
        _conversation_variable("active_dataset_id", "当前会话绑定的数据集 ID", "builtin_uci"),
        _conversation_variable("dataset_start_date", "当前会话数据覆盖起始日", "2010-12-01"),
        _conversation_variable("dataset_end_date", "当前会话数据覆盖截止日", "2011-12-09"),
        _conversation_variable("dataset_label", "当前会话数据集的显示名称", "内置 UCI Online Retail"),
    ]
    return {
        "app": {
            "description": "RetailOps Copilot 原生节点编排版：支持上传同结构 xlsx/csv 新交易数据，自动隔离建库并绑定当前会话；26 个 Dify 原生节点完成分类、知识检索、参数抽取、动态日期校验、上传/切回分支、HTTP 工具、结果自检、表达与会话变量写回。",
            "icon": "🧩",
            "icon_background": "#E5F1ED",
            "icon_type": "emoji",
            "mode": "advanced-chat",
            "name": "RetailOps Copilot - dddify完整版",
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "version": "0.7.0",
        "workflow": {
            "conversation_variables": conversation_variables,
            "environment_variables": [{
                "description": "RetailOps FastAPI 工具地址",
                "id": _id(),
                "name": "RETAILOPS_API_BASE",
                "selector": ["env", "RETAILOPS_API_BASE"],
                "value": "http://host.docker.internal:8001",
                "value_type": "string",
            }],
            "features": {
                "file_upload": {
                    "allowed_file_extensions": [".XLSX", ".XLSM", ".CSV"],
                    "allowed_file_types": ["document"],
                    "allowed_file_upload_methods": ["local_file"],
                    "enabled": True,
                    "number_limits": 1,
                },
                "opening_statement": "你好，我是 RetailOps Copilot - dddify完整版经营分析助理。我已使用 Dify 原生分类、知识检索、参数抽取、Python 校验、HTTP 工具和 LLM 节点完成编排。",
                "retriever_resource": {"enabled": True},
                "sensitive_word_avoidance": {"enabled": False},
                "speech_to_text": {"enabled": False},
                "suggested_questions": [
                    "净销售额怎么算？",
                    "2011 年 10 月英国净销售额是多少？",
                    "2011 年 10 月各国家销售额前五名是谁？",
                    "把取消订单也算进去再看。",
                    "第一名的客户主要是哪类？",
                ],
                "suggested_questions_after_answer": {"enabled": True},
                "text_to_speech": {"enabled": False, "language": "", "voice": ""},
            },
            "graph": {
                "edges": edges,
                "nodes": nodes,
                "viewport": {"x": -20, "y": 80, "zoom": 0.38},
            },
            "rag_pipeline_variables": [],
        },
    }


def main() -> None:
    dsl = build_dsl(DATASET_ID)
    OUTPUT.write_text(
        yaml.safe_dump(dsl, allow_unicode=True, sort_keys=False, width=120),
        encoding="utf-8",
    )
    print(f"wrote {OUTPUT} nodes={len(dsl['workflow']['graph']['nodes'])}")


if __name__ == "__main__":
    main()
