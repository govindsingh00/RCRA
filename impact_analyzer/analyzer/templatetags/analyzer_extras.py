from django import template

from ..services.impact_analyzer import classify_score

register = template.Library()

LEVEL_CLASSES = {
    "Very High": "bg-rose-500/15 text-rose-300 ring-rose-500/40",
    "High": "bg-orange-500/15 text-orange-300 ring-orange-500/40",
    "Medium": "bg-amber-500/15 text-amber-300 ring-amber-500/40",
    "Low": "bg-sky-500/15 text-sky-300 ring-sky-500/40",
    "Minimal": "bg-emerald-500/15 text-emerald-300 ring-emerald-500/40",
}
BAR_CLASSES = {"Very High": "bg-rose-500", "High": "bg-orange-500", "Medium": "bg-amber-400", "Low": "bg-sky-500", "Minimal": "bg-emerald-500"}
PRIORITY_CLASSES = {
    "high": "bg-rose-500/15 text-rose-300 ring-rose-500/40",
    "medium": "bg-amber-500/15 text-amber-300 ring-amber-500/40",
    "low": "bg-sky-500/15 text-sky-300 ring-sky-500/40",
}


@register.filter
def level_badge(level):
    return LEVEL_CLASSES.get(level, "bg-slate-500/15 text-slate-300 ring-slate-500/40")


@register.filter
def score_level(score):
    try:
        return classify_score(int(score))
    except (TypeError, ValueError):
        return "Minimal"


@register.filter
def level_bar(level):
    return BAR_CLASSES.get(level, "bg-slate-500")


@register.filter
def priority_badge(priority):
    return PRIORITY_CLASSES.get(priority, PRIORITY_CLASSES["medium"])


@register.filter
def get_item(mapping, key):
    if isinstance(mapping, dict):
        return mapping.get(key)
    return None


@register.filter
def filesize(num):
    try:
        num = float(num)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024:
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


@register.filter
def indent(depth):
    try:
        return "    " * int(depth)
    except (TypeError, ValueError):
        return ""
