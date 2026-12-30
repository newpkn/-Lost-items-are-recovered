from datetime import datetime

from django import template
from django.utils import timezone
from django.utils.html import format_html

register = template.Library()
MONTHS = "ม.ค. ก.พ. มี.ค. เม.ย. พ.ค. มิ.ย. ก.ค. ส.ค. ก.ย. ต.ค. พ.ย. ธ.ค.".split()


@register.simple_tag
def icon(name):
    return format_html(
        '<svg class="ico" aria-hidden="true"><use href="/static/icons.svg#{}"></use></svg>', name
    )


@register.filter
def thai(value):
    if not value:
        return "—"
    stamp = isinstance(value, datetime)
    if stamp and timezone.is_aware(value):
        value = timezone.localtime(value)
    day = f"{value.day} {MONTHS[value.month-1]} {value.year+543}"
    return day + (value.strftime(" · %H.%M น.") if stamp else "")


@register.filter
def day(value):
    return thai(timezone.localtime(value).date())


@register.filter
def ref(obj):
    names = dict(Account="U", Staff="S", Post="P", FoundReport="R", Claim="C", Handover="H")
    return f"{names[type(obj).__name__]}{obj.pk:03d}"


@register.filter
def tone(status):
    if status in ("เผยแพร่แล้ว", "รับฝากแล้ว", "อนุมัติ", "เก็บของได้", "ใช้งาน"):
        return "green"
    if status in ("ไม่ผ่าน", "ขอให้แก้ไข", "ของหาย", "ระงับ"):
        return "red"
    return "blue" if status in ("คืนแล้ว", "เจอของเองแล้ว") else "yellow"
