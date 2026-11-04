"""模型数据结构与 /v1/models 响应解析。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

DEFAULT_CONTEXT = 1_000_000
DEFAULT_OUTPUT = 131_072


@dataclass
class Model:
    """接口返回的一个模型；context / output 为 0 表示接口没有给出。"""

    id: str
    display_name: str = ""
    description: str = ""
    owned_by: str = ""
    context: int = 0
    output: int = 0
    input_modalities: list[str] = field(default_factory=list)
    reasoning_levels: list[str] = field(default_factory=list)
    default_reasoning_level: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


LogFn = Callable[[str], None]

CONTEXT_KEYS = (
    "context_window", "contextWindow", "context_length", "contextLength",
    "max_context_tokens", "maxContextTokens", "max_context_window", "maxContextWindow",
    "context_tokens", "contextTokens", "context_size", "max_input_tokens",
    "maxInputTokens", "input_token_limit", "inputTokenLimit", "context",
)
OUTPUT_KEYS = (
    "max_output_tokens", "maxOutputTokens", "output_token_limit", "outputTokenLimit",
    "max_tokens", "maxTokens", "output_tokens", "outputTokens", "output",
)


def redact(text: str, secrets: list[str]) -> str:
    """把日志里出现的密钥替换成 ***；过短的字符串不当作密钥。"""
    out = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "***")
    return out


def _as_int(value: Any) -> int:
    raw = str(value).strip().lower().replace(",", "").replace("_", "").replace(" ", "")
    if not raw:
        return 0
    try:
        multiplier = 1
        if raw.endswith("k"):
            raw, multiplier = raw[:-1], 1_000
        elif raw.endswith("m"):
            raw, multiplier = raw[:-1], 1_000_000
        number = int(float(raw) * multiplier)
    except Exception:
        return 0
    return number if number > 0 else 0


def _pick_int(item: dict[str, Any], keys: tuple[str, ...]) -> int:
    """从平铺字段或 limits / capabilities 等嵌套结构里读一个正整数。"""
    nested = []
    for key in ("limits", "capabilities", "model_limits", "context"):
        value = item.get(key)
        if isinstance(value, dict):
            nested.append(value)
    for source in [item, *nested]:
        for key in keys:
            if key in source:
                number = _as_int(source[key])
                if number:
                    return number
    return 0


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, dict):
        return [str(key) for key, enabled in value.items() if enabled]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item]
    return []


def parse_models_response(payload: Any) -> list[Model]:
    """解析 OpenAI / 智谱风格的模型列表，保持接口返回顺序并去重。"""
    if not isinstance(payload, dict):
        return []

    raw: list[Any] = []
    zhipu_style = False
    data = payload.get("data")
    if isinstance(data, list):
        raw = data
    elif isinstance(payload.get("models"), list):
        raw = payload["models"]
        zhipu_style = True

    models: list[Model] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        if zhipu_style:
            model_id = str(item.get("slug") or item.get("id") or "")
        else:
            model_id = str(item.get("id") or item.get("name") or item.get("slug") or "")
        model_id = model_id.strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        capabilities = item.get("capabilities")
        capabilities = capabilities if isinstance(capabilities, dict) else {}
        input_caps = capabilities.get("input")
        variants = item.get("variants")
        reasoning_levels = _string_list(item.get("reasoning_levels"))
        if not reasoning_levels and isinstance(variants, dict):
            reasoning_levels = list(variants)
        models.append(
            Model(
                id=model_id,
                display_name=str(item.get("display_name") or item.get("displayName") or ""),
                description=str(item.get("description") or ""),
                owned_by=str(item.get("owned_by") or item.get("ownedBy") or ""),
                context=_pick_int(item, CONTEXT_KEYS),
                output=_pick_int(item, OUTPUT_KEYS),
                input_modalities=_string_list(item.get("input_modalities") or input_caps),
                reasoning_levels=reasoning_levels,
                default_reasoning_level=str(
                    item.get("default_reasoning_level") or item.get("defaultReasoningLevel") or ""
                ),
            )
        )
    return models
