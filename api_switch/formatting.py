"""token 数值解析、上下文格式化与模型列表的排序和过滤。"""

from __future__ import annotations

import re
from pathlib import Path

from .models import Model

_TOKENS_RE = re.compile(r"^(\d+(?:\.\d+)?)([km]?)$")


def parse_tokens(text: str, *, field: str) -> int:
    raw = (text or "").strip().lower().replace(",", "").replace("_", "")
    if not raw:
        raise ValueError(f"{field}不能为空")
    match = _TOKENS_RE.match(raw)
    if not match:
        raise ValueError(f"{field}请填写数字，或 256K / 1M 这样的写法")
    scale = {"": 1, "k": 1000, "m": 1_000_000}[match.group(2)]
    value = int(float(match.group(1)) * scale)
    if value <= 0:
        raise ValueError(f"{field}必须大于 0")
    return value


def fmt_ctx(number: int) -> str:
    number = int(number or 0)
    if not number:
        return ""
    if number >= 1_000_000:
        return f"{number / 1_000_000:g}M"
    if number >= 1000:
        return f"{number / 1000:g}K"
    return str(number)


def backup_label(path: object) -> str:
    return Path(str(path)).name


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = max(1, limit - 12)
    return text[:head] + "…" + text[-10:]


def model_sort_value(model: Model, column: str) -> str | int:
    if column == "id":
        return model.id.lower()
    if column == "name":
        return (model.display_name or "").lower()
    if column == "by":
        return (model.owned_by or "").lower()
    if column == "ctx":
        return model.context or 0
    return ""


def sort_indices(models: list[Model], column: str, descending: bool) -> list[int]:
    order = list(range(len(models)))
    order.sort(key=lambda index: (model_sort_value(models[index], column), index), reverse=descending)
    return order


def filter_indices(models: list[Model], order: list[int], query: str) -> list[int]:
    keyword = (query or "").strip().lower()
    if not keyword:
        return list(order)
    return [
        index
        for index in order
        if keyword in models[index].id.lower()
        or keyword in (models[index].display_name or "").lower()
    ]
