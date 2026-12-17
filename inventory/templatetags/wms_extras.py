"""فیلترهای کمکی قالب‌ها."""
from decimal import Decimal

from django import template

from inventory.jalali import format_jalali

register = template.Library()
_PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


@register.filter
def jalali(value):
    return format_jalali(value)


@register.filter
def jalali_fa(value):
    return format_jalali(value).translate(_PERSIAN_DIGITS)


@register.filter
def jalali_datetime(value):
    return format_jalali(value, "%Y/%m/%d")


@register.filter
def qty(value):
    """نمایش مقدار بدون صفرهای اضافه."""
    if value in (None, ""):
        return "0"
    try:
        number = Decimal(str(value)).normalize()
    except Exception:
        return value
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


@register.filter
def signed(value):
    """نمایش مقدار با علامت (+/-)."""
    try:
        number = Decimal(str(value))
    except Exception:
        return value
    text = qty(abs(number))
    if number > 0:
        return f"+{text}"
    if number < 0:
        return f"−{text}"
    return "0"


@register.filter
def status_class(document):
    return "is-posted" if getattr(document, "is_posted", False) else "is-draft"


@register.filter
def doc_type_slug(document):
    return getattr(document, "doc_type", "")
