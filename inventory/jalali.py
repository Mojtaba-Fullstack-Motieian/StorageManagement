"""تبدیل و قالب‌بندی تاریخ شمسی."""
from __future__ import annotations

import datetime as _dt
import re

import jdatetime

JALALI_RE = re.compile(r"^\s*(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*$")


def to_jalali(value: _dt.date) -> jdatetime.date:
    if isinstance(value, _dt.datetime):
        value = value.date()
    return jdatetime.date.fromgregorian(date=value)


def format_jalali(value, fmt: str = "%Y/%m/%d") -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, _dt.datetime):
        try:
            from django.utils import timezone

            if timezone.is_aware(value):
                value = timezone.localtime(value)
        except Exception:
            pass
        return to_jalali(value.date()).strftime(fmt) + " " + value.strftime("%H:%M")
    return to_jalali(value).strftime(fmt)


def jalali_year(value: _dt.date) -> int:
    return to_jalali(value).year


def parse_jalali(text: str) -> _dt.date:
    """تبدیل رشته «۱۴۰۳/۰۵/۱۲» یا «1403/5/12» به تاریخ میلادی."""
    if isinstance(text, _dt.date):
        return text
    if not text:
        raise ValueError("تاریخ را وارد کنید.")
    normalized = _normalize_digits(str(text).strip())
    match = JALALI_RE.match(normalized)
    if not match:
        raise ValueError("قالب تاریخ درست نیست؛ نمونه صحیح: 1403/05/12")
    year, month, day = (int(g) for g in match.groups())
    try:
        jalali_date = jdatetime.date(year, month, day)
    except ValueError as exc:
        raise ValueError("تاریخ شمسی وارد‌شده معتبر نیست.") from exc
    return jalali_date.togregorian()


_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _normalize_digits(text: str) -> str:
    """ارقام فارسی/عربی را به لاتین تبدیل می‌کند."""
    return text.translate(_DIGIT_MAP)


def normalize_number(text: str) -> str:
    """ارقام را لاتین و جداکننده هزارگان را حذف می‌کند."""
    if text is None:
        return ""
    return _normalize_digits(str(text)).replace(",", "").replace("٬", "").strip()
