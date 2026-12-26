from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any


CHINESE_NUMBERS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

CHINESE_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

COUNTRY_ALIASES = {
    "英国": "United Kingdom",
    "德国": "Germany",
    "法国": "France",
    "荷兰": "Netherlands",
    "爱尔兰": "Ireland",
    "西班牙": "Spain",
    "瑞士": "Switzerland",
    "比利时": "Belgium",
    "瑞典": "Sweden",
    "澳大利亚": "Australia",
    "美国": "USA",
    "意大利": "Italy",
    "丹麦": "Denmark",
    "挪威": "Norway",
    "日本": "Japan",
    "葡萄牙": "Portugal",
    "芬兰": "Finland",
    "奥地利": "Austria",
    "新加坡": "Singapore",
    "波兰": "Poland",
    "加拿大": "Canada",
    "冰岛": "Iceland",
    "以色列": "Israel",
    "希腊": "Greece",
    "捷克": "Czech Republic",
    "巴西": "Brazil",
    "马耳他": "Malta",
    "塞浦路斯": "Cyprus",
    "中国": "China",
    "香港": "Hong Kong",
}

SEGMENT_ALIASES = {
    "高价值客户": "冠军客户",
    "高价值": "冠军客户",
    "冠军客户": "冠军客户",
    "champions": "冠军客户",
    "忠诚客户": "忠诚客户",
    "高潜新客": "高潜新客",
    "新客": "高潜新客",
    "流失预警": "流失预警",
    "流失预警客户": "流失预警",
    "沉睡客户": "沉睡客户",
    "沉睡": "沉睡客户",
    "一般维系": "一般维系",
}


@dataclass
class ParsedQuestion:
    raw: str
    intent: str
    periods: list[tuple[str, str]] = field(default_factory=list)
    country: str | None = None
    countries: list[str] = field(default_factory=list)
    group_by: str | None = None
    segment: str | None = None
    top_k: int | None = None
    exclude_cancellations: bool | None = None
    wants_chart: bool = False
    is_follow_up: bool = False
    refers_to_previous_first: bool = False
    referential_country: bool = False
    period_note: str | None = None
    clarification: str | None = None
    rfm_model: str | None = None
    data_quality_topic: str | None = None


def _month_period(year: int, month: int) -> tuple[str, str]:
    last = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last:02d}"


def _parse_number_token(token: str) -> int | None:
    """Parse Arabic or common Chinese numbers used in years and months."""
    if token.isdigit():
        return int(token)
    if all(char in CHINESE_DIGITS for char in token):
        return int("".join(str(CHINESE_DIGITS[char]) for char in token))
    if "十" in token:
        tens_text, _, ones_text = token.partition("十")
        tens = CHINESE_DIGITS.get(tens_text, 1) if tens_text else 1
        ones = CHINESE_DIGITS.get(ones_text, 0) if ones_text else 0
        return tens * 10 + ones
    return None


def _relative_month(
    text: str, reference_date: date | None
) -> tuple[tuple[str, str], str] | None:
    if reference_date is None:
        return None
    relative_patterns = [
        (r"上上个?月", -2, "上上个月"),
        (r"上个?月", -1, "上个月"),
        (r"本月|这个月", 0, "本月"),
    ]
    for pattern, offset, label in relative_patterns:
        if re.search(pattern, text):
            month_index = reference_date.year * 12 + (reference_date.month - 1) + offset
            target_year, zero_based_month = divmod(month_index, 12)
            target_month = zero_based_month + 1
            period = _month_period(target_year, target_month)
            note = (
                f"按数据截止日 {reference_date.isoformat()} 理解，"
                f"“{label}”指 {target_year} 年 {target_month} 月"
            )
            if offset == 0:
                note += "；该月仅统计到数据截止日，为不完整月"
            return period, note
    return None


def extract_periods(
    text: str, default_year: int, reference_date: date | None = None
) -> list[tuple[str, str]]:
    normalized = text.replace("－", "-").replace("—", "-").replace("／", "/")
    found: list[tuple[int, int, tuple[str, str]]] = []
    occupied: list[tuple[int, int]] = []

    def add(start: int, end: int, period: tuple[str, str]) -> None:
        if any(not (end <= old_start or start >= old_end) for old_start, old_end in occupied):
            return
        occupied.append((start, end))
        found.append((start, end, period))

    # Relative months are interpreted against the dataset cutoff, never the PC clock.
    relative = _relative_month(normalized, reference_date)
    if relative:
        relative_period, _ = relative
        relative_match = re.search(r"上上个?月|上个?月|本月|这个月", normalized)
        if relative_match:
            add(relative_match.start(), relative_match.end(), relative_period)

    # Explicit dates: 2011-10-01 / 2011年10月1日
    for match in re.finditer(
        r"(?P<y>\d{4})\s*(?:年|[-/])\s*(?P<m>\d{1,2})\s*(?:月|[-/])\s*(?P<d>\d{1,2})\s*日?", normalized
    ):
        try:
            value = date(int(match["y"]), int(match["m"]), int(match["d"]))
            add(match.start(), match.end(), (value.isoformat(), value.isoformat()))
        except ValueError:
            continue
    # Explicit year-month
    for match in re.finditer(r"(?P<y>20\d{2})\s*(?:年|[-/])\s*(?P<m>\d{1,2})\s*月?", normalized):
        month = int(match["m"])
        if 1 <= month <= 12:
            add(match.start(), match.end(), _month_period(int(match["y"]), month))
    # Explicit year-month with Chinese numbers: 二〇一一年十月 / 2011年十一月份
    chinese_month_token = r"十[一二]?|[一二三四五六七八九]|1[0-2]|[1-9]"
    chinese_year_token = r"(?:\d{4}|[零〇一二三四五六七八九]{4})"
    for match in re.finditer(
        rf"(?P<y>{chinese_year_token})\s*年\s*(?P<m>{chinese_month_token})\s*月(?:份)?",
        normalized,
    ):
        year = _parse_number_token(match["y"])
        month = _parse_number_token(match["m"])
        if year is not None and month is not None and 1 <= month <= 12:
            add(match.start(), match.end(), _month_period(year, month))
    # Month only, after explicit year-month spans are protected.
    for match in re.finditer(r"(?<!\d)(?P<m>1[0-2]|[1-9])\s*月", normalized):
        add(match.start(), match.end(), _month_period(default_year, int(match["m"])))
    for match in re.finditer(
        r"(?<![零〇一二三四五六七八九十\d])(?P<m>十[一二]?|[一二三四五六七八九])\s*月(?:份)?",
        normalized,
    ):
        month = _parse_number_token(match["m"])
        if month is not None and 1 <= month <= 12:
            add(match.start(), match.end(), _month_period(default_year, month))
    # Full year only (not consumed by a month)
    for match in re.finditer(r"(?P<y>20\d{2})\s*年(?!\s*\d{1,2}\s*月)", normalized):
        year = int(match["y"])
        add(match.start(), match.end(), (f"{year:04d}-01-01", f"{year:04d}-12-31"))
    found.sort(key=lambda item: item[0])
    # “2011年6月到2011年8月” is one range, not two comparison periods.
    merged: list[tuple[int, int, tuple[str, str]]] = []
    index = 0
    while index < len(found):
        start, end, period = found[index]
        if index + 1 < len(found):
            next_start, next_end, next_period = found[index + 1]
            gap = normalized[end:next_start]
            if re.fullmatch(r"\s*(?:到|至|~|～|—)\s*", gap):
                merged.append((start, next_end, (period[0], next_period[1])))
                index += 2
                continue
        merged.append((start, end, period))
        index += 1
    periods: list[tuple[str, str]] = []
    for _, _, period in merged:
        if period not in periods:
            periods.append(period)
    return periods


def _extract_top_k(text: str) -> int | None:
    match = re.search(r"(?:前|top\s*)(\d+|[一二两三四五六七八九十])", text, re.I)
    if not match:
        return None
    value = match.group(1)
    return int(value) if value.isdigit() else CHINESE_NUMBERS.get(value)


def _extract_countries(text: str, known_countries: list[str]) -> list[str]:
    lowered = text.lower()
    hits: list[tuple[int, str]] = []
    aliases = sorted(COUNTRY_ALIASES.items(), key=lambda pair: -len(pair[0]))
    for alias, english in aliases:
        for match in re.finditer(re.escape(alias.lower()), lowered):
            hits.append((match.start(), english))
    for country in sorted(known_countries, key=len, reverse=True):
        for match in re.finditer(re.escape(country.lower()), lowered):
            hits.append((match.start(), country))
    result: list[str] = []
    for _, country in sorted(hits, key=lambda item: item[0]):
        if country not in result:
            result.append(country)
    return result


def _extract_country(text: str, known_countries: list[str]) -> str | None:
    countries = _extract_countries(text, known_countries)
    return countries[0] if countries else None


def _extract_segment(text: str) -> str | None:
    lowered = text.lower()
    for alias, canonical in sorted(SEGMENT_ALIASES.items(), key=lambda pair: -len(pair[0])):
        if alias.lower() in lowered:
            return canonical
    return None


def _is_out_of_scope(text: str) -> bool:
    patterns = [
        r"库存|存货|缺货|在途",
        r"利润|毛利|净利润|赚了多少|赚钱|赚得最多|最赚|盈利|成本|采购价|进货价",
        r"供应商|交期|物流|配送时效|快递",
        r"营销费用|广告费|广告投放|投放回报|roi",
        r"客户满意|投诉|退款|退货原因",
        r"预测|下个月.{0,6}(?:销量|销售|收入|营收|卖多少)|一定能卖|未来.{0,4}销量",
    ]
    return any(re.search(pattern, text, re.I) for pattern in patterns)


def _detect_exclude(text: str) -> bool | None:
    if re.search(r"(?:去掉|剔除|排除|不含|不包括|不算|不要算).{0,4}取消", text):
        return True
    if re.search(r"(?:包含|包括|算上|计入|把).{0,8}取消.{0,4}(?:也算|算进去|计入)?", text):
        return False
    if re.search(r"含取消|取消订单也算|调整后销售额", text):
        return False
    return None


def parse_question(
    question: str,
    known_countries: list[str] | None = None,
    default_year: int = 2011,
    session: dict[str, Any] | None = None,
    reference_date: date | None = None,
) -> ParsedQuestion:
    text = re.sub(r"\s+", " ", question.strip())
    lower = text.lower()
    context = session or {}
    periods = extract_periods(text, default_year, reference_date)
    relative = _relative_month(text, reference_date)
    period_note = relative[1] if relative else None
    countries = _extract_countries(text, known_countries or [])
    country = countries[0] if countries else None
    follow_up = bool(
        re.search(r"^(?:那|再|换|去掉|剔除|包含|把|如果|第一|这个|该国|它)|再看|再看下", text)
        or (not periods and not country and context.get("current_intent"))
    )
    refers_first = bool(
        re.search(r"第一名|排第一|榜首|冠军国家|最靠前的(?:国家|市场|商品)", text)
    )
    referential_country = bool(re.search(r"这个国家|该国|上述国家|第一名|第一名的客户|它家", text))
    top_k = _extract_top_k(text)
    exclude = _detect_exclude(text)
    wants_chart = bool(
        re.search(r"趋势|走势|折线|柱状|画图|画个图|图表|可视化|每月变化", text)
    )

    if _is_out_of_scope(text):
        return ParsedQuestion(
            raw=text,
            intent="out_of_scope",
            periods=periods,
            country=country,
            is_follow_up=follow_up,
        )

    if re.search(r"重复订单|重复行|重复记录|重复数据|重复明细|重复值", text):
        return ParsedQuestion(
            raw=text,
            intent="data_quality",
            periods=periods,
            country=country,
            is_follow_up=follow_up,
            data_quality_topic="duplicates",
        )

    explain_result = bool(
        re.search(
            r"这个(?:结论|结果|数字|指标)|刚才的?(?:结论|结果|数字)|上一轮的?(?:结论|结果)|"
            r"前面的(?:结论|结果)|为什么.{0,12}(?:排第一|排第|第一|最高|最低|增长|下降|得出)|"
            r"怎么得出(?:这个|上述|该)|如何得出(?:这个|上述|该)|计算过程|推导过程|"
            r"(?:结论|排名|结果).{0,6}依据是什么",
            text,
        )
    )
    if explain_result:
        return ParsedQuestion(
            raw=text,
            intent="explain_result",
            periods=periods,
            country=country,
            countries=countries,
            is_follow_up=True,
        )

    definition_signal = bool(
        re.search(
            r"怎么算|如何计算|怎么计算|定义|口径|什么意思|是什么意思|代表什么|指什么|"
            r"算不算|包括什么|包含哪些|分母|分子|区别|含义|怎么看|解释一下|"
            r"不计入|是否计入|计入哪些|纳入哪些|怎么得出来|怎么得出的|如何得出|"
            r"怎么统计|如何统计|怎么统计出来|计算方法|计算逻辑|统计逻辑|统计方法|"
            r"背后的逻辑|原理|依据|为什么.{0,24}(?:排除|不计入|不含|不把|不算|这样算|这么算)|"
            r"怎么判断|怎么划分|怎么分组|五等分|五分位|怎么切|怎么打.{0,4}分|"
            r"同分|并列值|每一档|每档|最近购买日|总消费额|[RFM]\s*分数|[RFM]\s*分值",
            text,
        )
    )
    if definition_signal and not re.search(r"是多少|多少钱|几名|有哪些|生成", text):
        return ParsedQuestion(raw=text, intent="metric_definition", is_follow_up=follow_up)

    customer_distribution = bool(
        re.search(
            r"客户.{0,12}(?:分布|来自|都在|集中在|哪些国家|哪些地区|各国)",
            text,
        )
    )
    if customer_distribution:
        return ParsedQuestion(
            raw=text,
            intent="customer_distribution",
            periods=periods,
            country=None,
            group_by="country",
            top_k=top_k or 10,
            is_follow_up=follow_up,
        )

    if re.search(r"经营.{0,4}(?:周报|月报|报告|复盘)|周报|月报|生成.{0,10}报告|经营报告", text):
        return ParsedQuestion(
            raw=text,
            intent="report",
            periods=periods,
            country=country,
            exclude_cancellations=True,
            is_follow_up=follow_up,
            wants_chart=False,
        )

    cancellation = bool(
        re.search(
            r"取消订单|取消单|取消金额|取消率|退单|"
            r"取消了?(?:多少|几)(?:单|笔|张|次|个)",
            text,
        )
    )
    asks_cancellation_metric = bool(
        re.search(
            r"取消金额|取消率|取消订单数|多少张取消|几张取消单|最.{0,3}取消|"
            r"取消.{0,8}(?:最多|最高|多少|是多少|趋势|分布|分析|排名|哪些)",
            text,
        )
    )
    if exclude is not None and not asks_cancellation_metric:
        # “把取消订单也算进去 / 去掉取消订单再看”是在修改销售额口径，不是查询取消指标。
        cancellation = False
    rfm_signal = bool(
        re.search(
            r"\brfm\b|客群|客户分层|客户画像|高价值客户|冠军客户|忠诚客户|高潜|流失预警|"
            r"沉睡客户|客户.{0,8}哪(?:几|一)?类|客户.{0,4}(?:分类|分群|贡献)|"
            r"哪些客群|客群.{0,4}贡献|k[\s-]?means|k均值|\bward\b|层次聚类|"
            r"高价值核心客|稳定成长中坚|近期低频新客|沉睡流失客|沉睡低价值客|"
            r"稳定中价值客|近期低频客",
            lower,
        )
    )
    if referential_country and re.search(r"客户.{0,5}(?:哪类|什么类|哪类人|构成|分群|画像)", text):
        rfm_signal = True
    if rfm_signal:
        rfm_model = None
        if re.search(r"k[\s-]?means|k均值", lower):
            rfm_model = "kmeans"
        elif re.search(r"\bward\b|层次聚类|谱系聚类", lower):
            rfm_model = "ward"
        segment = _extract_segment(text)
        if rfm_model in {"kmeans", "ward"} and segment == "冠军客户":
            segment = "高价值核心客"
        return ParsedQuestion(
            raw=text,
            intent="rfm",
            periods=periods,
            country=country,
            segment=segment,
            top_k=top_k,
            is_follow_up=follow_up,
            refers_to_previous_first=refers_first,
            referential_country=referential_country and not country,
            rfm_model=rfm_model,
        )
    if cancellation:
        if re.search(r"商品|产品|货品", text):
            group_by = "product"
        elif re.search(r"趋势|走势|每月|各月", text) and not re.search(r"国家|地区", text):
            group_by = "month"
        else:
            group_by = "country"
        return ParsedQuestion(
            raw=text,
            intent="cancellations",
            periods=periods,
            country=country,
            group_by=group_by,
            top_k=top_k,
            is_follow_up=follow_up,
        )

    diagnose_signal = bool(
        re.search(
            r"诊断|根因|拆解.{0,10}(?:变动|变化|下降|增长)|"
            r"(?:为什么|为啥).{0,32}(?:下降|增长|上涨|下跌|变化|波动)|"
            r"(?:下降|增长|上涨|下跌|变化|波动).{0,8}(?:原因|为什么)",
            text,
        )
    )
    if diagnose_signal:
        return ParsedQuestion(
            raw=text,
            intent="diagnose",
            periods=periods,
            country=country,
            countries=countries,
            group_by="product" if country else "country",
            top_k=top_k,
            exclude_cancellations=exclude,
            is_follow_up=follow_up,
        )

    country_comparison = (
        len(countries) >= 2
        and len(periods) < 2
        and (
            (
                bool(re.search(r"哪边|哪个国家|哪一国|哪国|谁更|哪一个", text))
                and bool(re.search(r"卖得|销售|收入|更好|更多|更高|更强|更大|表现", text))
            )
            or bool(re.search(r"比一下|对比|比较|相比", text))
        )
    )
    if country_comparison:
        return ParsedQuestion(
            raw=text,
            intent="country_compare",
            periods=periods,
            country=country,
            countries=countries,
            group_by="country",
            top_k=len(countries),
            exclude_cancellations=exclude,
            is_follow_up=follow_up,
            period_note=period_note,
        )

    comparison_choice = bool(
        re.search(
            r"(?:(?:和|与|跟).{0,20}(?:哪个|哪一个|谁).{0,8}(?:卖得|销售|收入|更高|更多|更好|更强|更大))"
            r"|(?:还是.{0,20}(?:卖得|销售|收入|更高|更多|更好|更强|更大))",
            text,
        )
    )
    compare_signal = comparison_choice or bool(
        re.search(r"相比|对比|比.{0,12}(?:增长|下降|多|少|高|低)|增长了吗|环比", text)
        or (
            follow_up
            and context.get("current_intent") == "compare"
            and not periods
            and bool(country or re.search(r"那|换成|再看", text))
        )
    )
    if compare_signal:
        group_by = "product" if re.search(r"商品|产品|货品", text) else "country"
        compare_periods = periods[:2]
        if comparison_choice and len(compare_periods) == 2:
            # “十月和十一月哪个卖得多”不是有方向性的“A 比 B”问法：
            # compare_periods 约定 periods[0] 为本期、periods[1] 为上期；
            # 并列选择问法按较晚时间在前排列，让增长方向符合自然理解。
            compare_periods = sorted(
                compare_periods, key=lambda period: period[0], reverse=True
            )
        return ParsedQuestion(
            raw=text,
            intent="compare",
            periods=compare_periods,
            country=country,
            group_by=group_by,
            top_k=top_k,
            exclude_cancellations=exclude,
            is_follow_up=follow_up,
        )

    if re.search(r"国家|地区|市场", text):
        group_by = "country"
    elif re.search(r"商品|产品|货品|卖得最好|卖得最多|热销", text):
        group_by = "product"
    elif re.search(r"每天|每日|按天|日趋势", text):
        group_by = "day"
    elif wants_chart or re.search(r"按月|每月|各月|分月|月度", text):
        group_by = "month"
    else:
        group_by = None
    if (
        top_k is None
        and group_by in {"country", "product"}
        and re.search(r"哪个|哪一个|哪一国|哪国|哪家|哪款", text)
        and not re.search(r"哪些|哪几个|哪几国", text)
    ):
        top_k = 1
    return ParsedQuestion(
        raw=text,
        intent="sales_query",
        periods=periods,
        country=country,
        group_by=group_by,
        top_k=top_k,
        exclude_cancellations=exclude,
        wants_chart=wants_chart,
        is_follow_up=follow_up,
        refers_to_previous_first=refers_first,
        period_note=period_note,
    )

