from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def num(value, places=4):
    """Number without trailing zeros: 835.2, 0.25, 2500 (up to `places` decimals)."""
    if value is None or value == "":
        return ""
    try:
        d = Decimal(str(value)).quantize(Decimal(1).scaleb(-int(places)))
    except Exception:
        return value
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text
