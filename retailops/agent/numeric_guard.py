from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any


NUMBER_PATTERN = re.compile(
    r"(?P<sign1>[+-])?\s*"
    r"(?P<currency>£|\$|€|GBP)?\s*"
    r"(?P<sign2>[+-])?\s*"
    r"(?P<number>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<decimal>\d+))?\s*"
    r"(?P<percent>%|％)?",
    re.I,
)

DATE_PATTERN = re.compile(
    r"(?<!\d)(?:"
    r"(?P<iso_year>\d{4})\s*[-/.]\s*(?P<iso_month>\d{1,2})(?!\d)"
    r"(?:\s*[-/.]\s*(?P<iso_day>\d{1,2})(?!\d))?"
    r"|(?P<cn_year>\d{4})\s*年\s*(?P<cn_month>\d{1,2})\s*月"
    r"(?:\s*(?P<cn_day>\d{1,2})\s*[日号])?"
    r"|(?P<year_only>\d{4})\s*年"
    r"|(?P<month_only>\d{1,2})\s*月(?:\s*(?P<month_day>\d{1,2})\s*[日号])?"
    r")"
)

ORDERED_LIST_MARKER = re.compile(r"(?m)^[ \t]{0,3}\d{1,3}[.)、]\s+")


@dataclass(frozen=True)
class NumericMention:
    raw: str
    value: str
    kind: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class DateMention:
    raw: str
    value: str
    granularity: str


@dataclass
class NumericAuditResult:
    passed: bool
    unknown_numbers: list[str]
    missing_key_numbers: list[str]
    changed_units: list[str]
    unknown_dates: list[str]
    missing_dates: list[str]
    refined_numbers: list[str]
    allowed_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _canonical_number(number: str, decimal: str | None, sign: str) -> str:
    raw = number.replace(",", "") + (f".{decimal}" if decimal else "")
    try:
        value = Decimal(("-" if sign == "-" else "") + raw)
    except InvalidOperation:
        return raw
    if value == 0:
        return "0"
    normalized = value.normalize()
    text = format(normalized, "f")
    return text


def _date_value(year: int, month: int, day: int | None) -> str | None:
    try:
        if day is None:
            date(year, month, 1)
            return f"{year:04d}-{month:02d}"
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_date_mentions(text: str) -> list[DateMention]:
    """Extract calendar expressions separately from ordinary numeric facts."""
    mentions: list[DateMention] = []
    for match in DATE_PATTERN.finditer(text or ""):
        if match.group("year_only"):
            year = int(match.group("year_only"))
            value = f"{year:04d}" if 1000 <= year <= 9999 else None
            granularity = "year"
        elif match.group("iso_year"):
            day_text = match.group("iso_day")
            value = _date_value(
                int(match.group("iso_year")),
                int(match.group("iso_month")),
                int(day_text) if day_text else None,
            )
            granularity = "day" if day_text else "month"
        elif match.group("cn_year"):
            day_text = match.group("cn_day")
            value = _date_value(
                int(match.group("cn_year")),
                int(match.group("cn_month")),
                int(day_text) if day_text else None,
            )
            granularity = "day" if day_text else "month"
        else:
            day_text = match.group("month_day")
            month = int(match.group("month_only"))
            if day_text:
                value = _date_value(2000, month, int(day_text))
                # A yearless day/month cannot be pinned to a concrete year; keep
                # the month/day pattern so year transitions do not invent dates.
                value = f"--{month:02d}-{int(day_text):02d}" if value else None
                granularity = "month_day"
            else:
                value = f"--{month:02d}" if 1 <= month <= 12 else None
                granularity = "month_only"
        if value is not None:
            mentions.append(
                DateMention(
                    raw=match.group(0).strip(),
                    value=value,
                    granularity=granularity,
                )
            )
    return mentions


def _mask_dates(text: str) -> str:
    return DATE_PATTERN.sub(lambda match: " " * len(match.group(0)), text or "")


def _mask_ordered_list_markers(text: str) -> str:
    return ORDERED_LIST_MARKER.sub(lambda match: " " * len(match.group(0)), text or "")


def extract_numeric_mentions(text: str) -> list[NumericMention]:
    mentions: list[NumericMention] = []
    # Markdown list ordinals are document structure, not business facts.
    ordinary_text = _mask_dates(_mask_ordered_list_markers(text or ""))
    for match in NUMBER_PATTERN.finditer(ordinary_text):
        sign = match.group("sign1") or match.group("sign2") or ""
        value = _canonical_number(match.group("number"), match.group("decimal"), sign)
        currency = match.group("currency")
        percent = match.group("percent")
        kind = "percent" if percent else ("currency" if currency else "plain")
        mentions.append(NumericMention(raw=match.group(0).strip(), value=value, kind=kind))
    return mentions


def _collect_allowed_numbers(value: Any, output: set[str]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float, Decimal)):
        output.add(_canonical_number(str(value), None, ""))
        return
    if isinstance(value, str):
        output.update(item.value for item in extract_numeric_mentions(value))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _collect_allowed_numbers(key, output)
            _collect_allowed_numbers(item, output)
        return
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _collect_allowed_numbers(item, output)


def _collect_allowed_dates(value: Any, output: set[str]) -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, date):
        output.add(value.isoformat())
        return
    if isinstance(value, str):
        output.update(item.value for item in extract_date_mentions(value))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _collect_allowed_dates(key, output)
            _collect_allowed_dates(item, output)
        return
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _collect_allowed_dates(item, output)


def validate_numeric_consistency(
    draft: str, refined: str, structured_result: dict[str, Any]
) -> NumericAuditResult:
    """Ensure refinement neither invents numbers nor drops monetary/percent facts.

    A model may reformat dates and currency presentation, but every refined numeric
    value must already exist in the verified draft or structured tool result.
    Monetary amounts and percentages from the draft must remain present, and a
    percentage cannot silently lose its percent unit.
    """
    draft_mentions = extract_numeric_mentions(draft)
    refined_mentions = extract_numeric_mentions(refined)
    draft_dates = extract_date_mentions(draft)
    refined_dates = extract_date_mentions(refined)
    allowed: set[str] = {item.value for item in draft_mentions}
    _collect_allowed_numbers(structured_result, allowed)
    allowed_dates: set[str] = {item.value for item in draft_dates}
    _collect_allowed_dates(structured_result, allowed_dates)

    refined_values = {item.value for item in refined_mentions}
    unknown = sorted(refined_values - allowed)

    required: dict[str, str] = {}
    for item in draft_mentions:
        if item.kind in {"currency", "percent"}:
            required[item.value] = item.kind
    missing = sorted(value for value in required if value not in refined_values)

    changed_units: list[str] = []
    for value, required_kind in required.items():
        matching = [item for item in refined_mentions if item.value == value]
        if not matching:
            continue
        if required_kind == "percent" and not any(item.kind == "percent" for item in matching):
            changed_units.append(f"{value}: percent->non-percent")
        if required_kind == "currency" and any(item.kind == "percent" for item in matching):
            changed_units.append(f"{value}: currency->percent")

    refined_date_values = {item.value for item in refined_dates}
    allowed_months = {value[:7] for value in allowed_dates if len(value) >= 7}
    allowed_month_numbers = {
        value[5:7] if len(value) >= 7 else value[2:4]
        for value in allowed_dates
        if len(value) >= 7 or value.startswith("--")
    }
    allowed_years = {
        value[:4]
        for value in allowed_dates
        if re.fullmatch(r"\d{4}(?:-\d{2})?(?:-\d{2})?", value)
    }

    def compatible_date(value: str) -> bool:
        if value in allowed_dates:
            return True
        if len(value) == 7 and value in allowed_months:
            return True
        if len(value) == 4 and (value in allowed_years or value in allowed):
            return True
        if value.startswith("--"):
            month = value[2:4] if len(value) >= 4 else ""
            if month in allowed_month_numbers:
                return True
        return False

    # A full date range may be summarized as its natural month, but a month-only
    # draft must not silently acquire a previously unknown day.
    unknown_dates = sorted(
        value
        for value in refined_date_values
        if not compatible_date(value)
    )

    def covered_by_refined(value: str) -> bool:
        if value in refined_date_values:
            return True
        if len(value) == 10 and value[:7] in refined_date_values:
            return True
        if len(value) == 7 and any(
            refined.startswith(value + "-")
            or refined == "--" + value[5:7]
            for refined in refined_date_values
        ):
            return True
        if len(value) == 4 and any(
            refined.startswith(value) and len(refined) >= 4
            for refined in refined_date_values
        ):
            return True
        if value.startswith("--") and any(
            (
                len(refined) >= 7
                and refined[5:7] == value[2:4]
            )
            or refined.startswith("--" + value[2:4])
            for refined in refined_date_values
        ):
            return True
        return False

    missing_dates = sorted(
        value
        for value in {item.value for item in draft_dates}
        if not covered_by_refined(value)
    )

    return NumericAuditResult(
        passed=not unknown and not missing and not changed_units and not unknown_dates and not missing_dates,
        unknown_numbers=unknown,
        missing_key_numbers=missing,
        changed_units=changed_units,
        unknown_dates=unknown_dates,
        missing_dates=missing_dates,
        refined_numbers=sorted(refined_values),
        allowed_count=len(allowed),
    )


def correction_feedback(audit: NumericAuditResult) -> str:
    parts = []
    if audit.unknown_numbers:
        parts.append("出现了草稿和工具结果中不存在的数字：" + "、".join(audit.unknown_numbers))
    if audit.missing_key_numbers:
        parts.append("遗漏了草稿中的金额或百分比：" + "、".join(audit.missing_key_numbers))
    if audit.changed_units:
        parts.append("数字单位发生变化：" + "；".join(audit.changed_units))
    if audit.unknown_dates:
        parts.append("出现了草稿和工具结果中不存在的日期：" + "、".join(audit.unknown_dates))
    if audit.missing_dates:
        parts.append("遗漏了草稿中的日期：" + "、".join(audit.missing_dates))
    return "上一次改写未通过数字一致性校验：" + "；".join(parts) + "。请逐字保留草稿中的所有金额、百分比、计数和日期，只优化中文表达。"

