"""预览摘要与写入编排：界面只负责收集参数，这里决定要写什么。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from . import actions, cards, process, storage
from .formatting import fmt_ctx
from .models import DEFAULT_CONTEXT, DEFAULT_OUTPUT, Model

Mode = Literal["list", "fanout"]
AppType = Literal["claude", "codex", "opencode"]


@dataclass(frozen=True)
class ApplyRequest:
    """一次写入所需的全部参数，跨线程传递时不再依赖字符串键。"""

    models: tuple[Model, ...]
    mode: Mode = "list"
    app: AppType = "claude"
    provider_id: str | None = None
    replace_builtin: bool = True
    gateway_discovery: bool = False
    merge: bool = False
    fill_roles: bool = True
    name_prefix: str = ""
    context: int = DEFAULT_CONTEXT
    output: int = DEFAULT_OUTPUT


def _model_lines(models: list[Model], limit: int = 12) -> list[str]:
    lines = [f"  {number}. {model.id}" for number, model in enumerate(models[:limit], 1)]
    if len(models) > limit:
        lines.append(f"  … 其余 {len(models) - limit} 个")
    return lines


def _selected_provider(app_type: str, provider_id: str | None, message: str) -> dict:
    if not provider_id:
        raise ValueError(message)
    provider = storage.get_provider(app_type, provider_id)
    if not provider:
        raise ValueError(message)
    return provider


def preview_summary(request: ApplyRequest) -> str:
    models = list(request.models)
    if not models:
        raise ValueError("没有选择任何模型")
    known = sum(1 for model in models if model.context)
    app = request.app

    if request.mode == "fanout":
        template = _selected_provider(app, request.provider_id, "找不到模板卡")
        config = storage.provider_settings(template)
        new_cards = cards.build_fanout_cards(
            template,
            config,
            models,
            app_type=app,
            endpoints=storage.get_endpoints(app, request.provider_id or ""),
            fill_roles=request.fill_roles,
            name_prefix=request.name_prefix,
        )
        names = [card["name"] for card in new_cards]
        lines = [
            f"目标：以「{template['name']}」为模板，在 {app} 下新建 {len(names)} 张卡",
            f"卡名前缀：{request.name_prefix or '（无）'}",
            f"角色槽位：{'同时填写 Sonnet / Opus / Haiku' if request.fill_roles else '不填写'}",
            "",
            f"将新建的卡（{len(names)} 张）：",
        ]
        lines.extend(f"  {number}. {name}" for number, name in enumerate(names[:12], 1))
        if len(names) > 12:
            lines.append(f"  … 其余 {len(names) - 12} 张")
        lines.extend(["", "写入前会自动备份数据库，可用「回滚到备份」还原。"])
        return "\n".join(lines)

    if app == "opencode":
        provider = _selected_provider("opencode", request.provider_id, "找不到 OpenCode 供应商卡")
        config = storage.provider_settings(provider)
        existing_raw = config.get("models")
        existing = existing_raw if isinstance(existing_raw, dict) else None
        built = cards.build_opencode_models(
            models,
            existing=existing,
            merge=request.merge,
            context=request.context,
            output=request.output,
        )
        action = "合并进" if request.merge else "覆盖为"
        note = f"接口返回值用于 {known} 个模型，其余使用手动值" if known else "接口未返回，全部使用手动值"
        lines = [
            f"目标：OpenCode 卡「{provider['name']}」的模型列表",
            f"操作：{action} {len(built)} 个模型",
            f"上下文：{fmt_ctx(request.context)}（{note}）",
            f"最大输出：{fmt_ctx(request.output)}",
            "",
            f"模型列表（{len(built)} 个，显示前 12 个）：",
        ]
        lines.extend(f"  {number}. {model_id}" for number, model_id in enumerate(list(built)[:12], 1))
        if len(built) > 12:
            lines.append(f"  … 其余 {len(built) - 12} 个")
        lines.extend(["", "写入前会自动备份数据库，可用「回滚到备份」还原。"])
        return "\n".join(lines)

    if app == "codex":
        plan = actions.plan_codex(
            models,
            request.provider_id,
            context=request.context,
            merge=request.merge,
        )
        action = "合并新增" if request.merge else "覆盖写入"
        target = "Codex 卡「" + plan.provider["name"] + "」和 " if plan.provider else ""
        lines = [
            f"目标：{target}模型目录 {plan.catalog_path}",
            f"操作：{action} {plan.added} 个模型，保留 {plan.preserved} 个",
            f"上下文：{fmt_ctx(request.context) or request.context}（接口给出 {known} 个）",
            f"卡内模型：{plan.card_rows} 个 · 目录模型：{plan.catalog_rows} 个",
            "",
            f"模型列表（{len(models)} 个，显示前 12 个）：",
        ]
        lines.extend(_model_lines(models))
        lines.extend(["", "写入前会自动备份数据库与模型目录，可用「回滚到备份」还原。"])
        return "\n".join(lines)

    provider = _selected_provider("claude", request.provider_id, "找不到 Claude 供应商卡")
    picker = cards.build_model_picker(models, request.replace_builtin)
    lines = [
        f"目标：Claude 卡「{provider['name']}」的 modelPicker",
        f"操作：写入 {len(picker['options'])} 行"
        + ("，并覆盖内置模型列表" if request.replace_builtin else "，保留内置模型列表"),
    ]
    if request.gateway_discovery:
        lines.append("附加：开启 CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1")
    lines.extend(["", f"模型列表（{len(models)} 个，显示前 12 个）："])
    lines.extend(_model_lines(models))
    lines.extend(["", "写入前会自动备份数据库，可用「回滚到备份」还原。"])
    return "\n".join(lines)


def apply_request(request: ApplyRequest) -> dict:
    models = list(request.models)
    if not models:
        raise ValueError("没有选择任何模型")
    hot_codex = request.mode == "list" and request.app == "codex"
    if process.cc_switch_running() and not hot_codex:
        raise RuntimeError("CC Switch 正在运行，请先完全退出后再写入")

    provider_id = request.provider_id

    if request.mode == "fanout":
        if not provider_id:
            raise ValueError("请先选择模板卡")
        result = actions.apply_fanout(
            provider_id,
            models,
            app_type=request.app,
            fill_roles=request.fill_roles,
            name_prefix=request.name_prefix,
        )
        result["summary"] = f"已在 {result['app']} 下新建 {result['rows']} 张供应商卡"
        return result

    if request.app == "opencode":
        if not provider_id:
            raise ValueError("请先选择目标供应商卡")
        result = actions.apply_opencode(
            provider_id,
            models,
            merge=request.merge,
            context=request.context,
            output=request.output,
        )
        result["summary"] = (
            f"已把 {result['rows']} 个模型写入 OpenCode 卡「{result['provider']}」的模型列表"
        )
        return result

    if request.app == "codex":
        result = actions.apply_codex(
            models,
            provider_id,
            context=request.context,
            merge=request.merge,
        )
        action = "合并新增" if result["merged"] else "覆盖写入"
        target = (
            f"Codex 卡「{result['provider']}」和模型目录" if result.get("provider") else "Codex 模型目录"
        )
        result["summary"] = (
            f"已{action} {result['added']} 个模型到{target}，保留 {result['preserved']} 个；"
            f"共 {result['cardRows'] or result['catalogRows']} 个模型"
        )
        return result

    if not provider_id:
        raise ValueError("请先选择目标供应商卡")
    result = actions.apply_claude(
        provider_id,
        models,
        replace_builtin=request.replace_builtin,
        gateway_discovery=request.gateway_discovery,
    )
    result["summary"] = (
        f"已把 {result['rows']} 个模型写入 Claude 卡「{result['provider']}」的 modelPicker"
    )
    return result
