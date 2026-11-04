"""把模型列表转换成 CC Switch 各应用的配置片段（纯函数，不读写磁盘）。"""

from __future__ import annotations

import copy
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from .models import DEFAULT_CONTEXT, DEFAULT_OUTPUT, Model


@dataclass(frozen=True)
class BuiltCatalog:
    """Codex 模型目录的构建结果，附带合并统计。"""

    models: list[dict[str, Any]]
    added: int
    preserved: int

    def payload(self) -> dict[str, Any]:
        return {"models": self.models}


def build_model_picker(models: list[Model], replace_builtin: bool = True) -> dict[str, Any]:
    options = []
    for model in models:
        row: dict[str, str] = {"model": model.id}
        if model.display_name and model.display_name != model.id:
            row["label"] = model.display_name
        if model.description:
            row["description"] = model.description.splitlines()[0][:120]
        options.append(row)
    return {"options": options, "replaceBuiltInOptions": bool(replace_builtin)}


def build_opencode_models(
    models: list[Model],
    *,
    context: int = DEFAULT_CONTEXT,
    output: int = DEFAULT_OUTPUT,
    existing: dict[str, Any] | None = None,
    merge: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = dict(existing or {}) if merge else {}
    for model in models:
        if merge and model.id in out:
            continue
        ctx = int(getattr(model, "context", 0)) or int(context)
        max_output = int(getattr(model, "output", 0)) or int(output)
        out[model.id] = {
            "name": model.display_name or model.id,
            "limit": {"context": ctx, "output": max_output},
        }
    return out


def _catalog_entries(catalog: Any) -> list[dict[str, Any]]:
    if isinstance(catalog, dict):
        catalog = catalog.get("models")
    if not isinstance(catalog, list):
        return []
    return [copy.deepcopy(item) for item in catalog if isinstance(item, dict)]


def merge_json_entries(
    existing: Any,
    incoming: Any,
    *,
    key: str,
    merge: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    existing_entries = _catalog_entries(existing)
    incoming_entries = _catalog_entries(incoming)
    existing_ids = {str(item.get(key) or "") for item in existing_entries}
    existing_ids.discard("")
    incoming_ids = {str(item.get(key) or "") for item in incoming_entries}
    incoming_ids.discard("")

    if not merge:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in incoming_entries:
            identifier = str(item.get(key) or "")
            if not identifier or identifier in seen:
                continue
            out.append(copy.deepcopy(item))
            seen.add(identifier)
        return out, {"added": len(seen), "preserved": 0}

    out = existing_entries
    seen = set(existing_ids)
    added = 0
    for item in incoming_entries:
        identifier = str(item.get(key) or "")
        if not identifier or identifier in seen:
            continue
        out.append(copy.deepcopy(item))
        seen.add(identifier)
        added += 1
    preserved = len(incoming_ids & existing_ids)
    return out, {"added": added, "preserved": preserved}


def build_codex_catalog(
    models: list[Model],
    template: dict[str, Any] | None = None,
    context: int = 0,
    *,
    existing: Any = None,
    merge: bool = False,
) -> BuiltCatalog:
    base = template or {
        "context_window": 200000,
        "max_context_window": 200000,
        "effective_context_window_percent": 95,
        "input_modalities": ["text"],
        "supported_in_api": True,
        "supports_parallel_tool_calls": False,
        "supported_reasoning_levels": [
            {"effort": "none", "description": "Disable Thinking"},
            {"effort": "high", "description": "Enabled Thinking"},
        ],
    }
    entries = []
    for model in models:
        entry = json.loads(json.dumps(base))
        entry["slug"] = model.id
        entry["display_name"] = model.display_name or model.id
        entry["description"] = model.display_name or model.id
        ctx = int(getattr(model, "context", 0)) or int(context or 0)
        if ctx:
            entry["context_window"] = ctx
            entry["max_context_window"] = ctx
        entries.append(entry)
    merged, stats = merge_json_entries(existing, entries, key="slug", merge=merge)
    return BuiltCatalog(merged, stats["added"], stats["preserved"])


def build_codex_model_catalog(
    models: list[Model],
    *,
    existing: Any = None,
    merge: bool = False,
) -> BuiltCatalog:
    entries: list[dict[str, Any]] = []
    for model in models:
        entry: dict[str, Any] = {
            "model": model.id,
            "displayName": model.display_name or model.id,
        }
        if model.context:
            entry["contextWindow"] = int(model.context)
        if model.input_modalities:
            entry["inputModalities"] = list(model.input_modalities)
        if model.reasoning_levels:
            entry["reasoningLevels"] = list(model.reasoning_levels)
        if model.default_reasoning_level:
            entry["defaultReasoningLevel"] = model.default_reasoning_level
        entries.append(entry)
    merged, stats = merge_json_entries(existing, entries, key="model", merge=merge)
    return BuiltCatalog(merged, stats["added"], stats["preserved"])


def set_toml_top_level(config: str, key: str, value: str) -> str:
    """替换或插入 TOML 顶层键，不改动其他行与分节。"""
    line = f'{key} = "{value}"'
    lines = config.splitlines()
    for index, text in enumerate(lines):
        stripped = text.strip()
        if re.match(rf"^{re.escape(key)}\s*=", stripped):
            lines[index] = line
            return "\n".join(lines)
        if stripped.startswith("["):
            lines.insert(index, line)
            return "\n".join(lines)
    lines.append(line)
    return "\n".join(lines)


def build_codex_config(base_url: str, model: str = "") -> str:
    url = (base_url or "").rstrip("/")
    return (
        'model_provider = "custom"\n'
        f'model = "{model or "gpt-5.2"}"\n'
        "disable_response_storage = true\n\n"
        "[model_providers.custom]\n"
        'name = "custom"\n'
        f'base_url = "{url}"\n'
        'wire_api = "responses"\n'
        "requires_openai_auth = true\n"
    )


def build_provider_settings(
    app_type: str,
    name: str,
    base_url: str,
    api_key: str,
    *,
    model: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """新建供应商卡时写入的 settings_config 与 meta。"""
    url = (base_url or "").strip().rstrip("/")
    if app_type == "claude":
        env: dict[str, str] = {"ANTHROPIC_BASE_URL": url}
        if api_key:
            env["ANTHROPIC_AUTH_TOKEN"] = api_key
        if model:
            env["ANTHROPIC_MODEL"] = model
        settings: dict[str, Any] = {"env": env}
        if model:
            settings["model"] = model
        meta: dict[str, Any] = {"endpointAutoSelect": True, "apiFormat": "anthropic"}
    elif app_type == "opencode":
        settings = {
            "npm": "@ai-sdk/openai-compatible",
            "name": name,
            "options": {"baseURL": url, "apiKey": api_key},
            "models": {},
        }
        meta = {}
    else:
        settings = {
            "auth": {"OPENAI_API_KEY": api_key},
            "config": build_codex_config(url, model),
        }
        meta = {}
    return settings, meta


def build_fanout_cards(
    template: dict[str, Any],
    config: dict[str, Any],
    models: list[Model],
    *,
    app_type: str,
    endpoints: list[str],
    fill_roles: bool = True,
    name_prefix: str = "",
) -> list[dict[str, Any]]:
    """以 template 卡为模板，给每个模型复制出一张卡。"""
    now = int(time.time() * 1000)
    cards: list[dict[str, Any]] = []

    for index, model in enumerate(models):
        card_config = json.loads(json.dumps(config))
        name = f"{name_prefix}{model.id}"
        if app_type == "claude":
            env = card_config.setdefault("env", {})
            env["ANTHROPIC_MODEL"] = model.id
            if fill_roles:
                env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = model.id
                env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = model.id
                env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = model.id
            card_config["model"] = model.id
        else:
            text = str(card_config.get("config") or "")
            card_config["config"] = set_toml_top_level(text, "model", model.id)

        cards.append(
            {
                "id": f"{re.sub(r'[^0-9A-Za-z]+', '-', model.id).strip('-').lower()}-{now}-{index}",
                "app_type": app_type,
                "name": name,
                "settings_config": json.dumps(card_config, ensure_ascii=False),
                "meta": template.get("meta") or "{}",
                "category": "custom",
                "created_at": now + index,
                "is_current": 0,
                "endpoints": endpoints,
            }
        )
    return cards
