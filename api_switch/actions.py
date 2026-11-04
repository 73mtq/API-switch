"""写入 CC Switch 的操作：读取现有配置、构造新配置、备份并落盘。"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import cards, storage
from .models import Model

INSERT_PROVIDER_SQL = (
    "INSERT INTO providers "
    "(id, app_type, name, settings_config, category, created_at, sort_index, meta, is_current, in_failover_queue) "
    "VALUES (?,?,?,?,?,?,?,?,0,0)"
)


@dataclass(frozen=True)
class CodexPlan:
    """Codex 写入与预览共用的计算结果，保证两处统计一致。"""

    catalog_path: Path
    provider: dict[str, Any] | None
    card_config: dict[str, Any] | None
    catalog: cards.BuiltCatalog
    card_catalog: cards.BuiltCatalog | None

    @property
    def added(self) -> int:
        return (self.card_catalog or self.catalog).added

    @property
    def preserved(self) -> int:
        return (self.card_catalog or self.catalog).preserved

    @property
    def catalog_rows(self) -> int:
        return len(self.catalog.models)

    @property
    def card_rows(self) -> int:
        return len(self.card_catalog.models) if self.card_catalog else 0


def plan_codex(
    models: list[Model],
    provider_id: str | None = None,
    *,
    context: int = 0,
    merge: bool = False,
    catalog_path: Path | None = None,
    db_path: Path | None = None,
) -> CodexPlan:
    path = storage.resolve_catalog_path(catalog_path)
    existing_catalog = storage.load_codex_catalog(path)
    template = None
    existing_models = existing_catalog.get("models")
    if isinstance(existing_models, list) and existing_models and isinstance(existing_models[0], dict):
        template = existing_models[0]

    provider: dict[str, Any] | None = None
    card_config: dict[str, Any] | None = None
    existing_card: Any = None
    if provider_id:
        provider = storage.get_provider("codex", provider_id, db_path)
        if not provider:
            raise ValueError(f"找不到 Codex 供应商卡：{provider_id}")
        card_config = storage.provider_settings(provider)
        existing_card = card_config.get("modelCatalog")

    catalog = cards.build_codex_catalog(
        models, template, context=context, existing=existing_catalog, merge=merge
    )
    card_catalog = (
        cards.build_codex_model_catalog(models, existing=existing_card, merge=merge)
        if provider_id
        else None
    )
    return CodexPlan(path, provider, card_config, catalog, card_catalog)


def apply_codex(
    models: list[Model],
    provider_id: str | None = None,
    *,
    context: int = 0,
    merge: bool = False,
    catalog_path: Path | None = None,
    db_path: Path | None = None,
    do_backup: bool = True,
) -> dict[str, Any]:
    plan = plan_codex(
        models,
        provider_id,
        context=context,
        merge=merge,
        catalog_path=catalog_path,
        db_path=db_path,
    )

    catalog_backup: Path | None = None
    if do_backup and plan.catalog_path.exists():
        catalog_backup = storage.backup_file(plan.catalog_path)

    db_backup: Path | None = None
    if plan.provider is not None and plan.card_config is not None:
        config = plan.card_config
        text = str(config.get("config") or "")
        config["config"] = cards.set_toml_top_level(text, "model_catalog_json", plan.catalog_path.name)
        if plan.card_catalog is not None:
            config["modelCatalog"] = plan.card_catalog.payload()
        if do_backup:
            db_backup = storage.backup_db(db_path)
        conn = storage.open_rw(db_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE providers SET settings_config=? WHERE app_type=? AND id=?",
                    (json.dumps(config, ensure_ascii=False), "codex", provider_id),
                )
        finally:
            conn.close()

    storage.write_text_atomic(
        plan.catalog_path,
        json.dumps(plan.catalog.payload(), ensure_ascii=False, indent=2),
    )

    provider_name = plan.provider["name"] if plan.provider else None
    return {
        "ok": True,
        "mode": "codex",
        "providerId": provider_id,
        "provider": provider_name,
        "catalog": str(plan.catalog_path),
        "backup": str(db_backup) if db_backup else (str(catalog_backup) if catalog_backup else None),
        "dbBackup": str(db_backup) if db_backup else None,
        "catalogBackup": str(catalog_backup) if catalog_backup else None,
        "rows": plan.catalog_rows,
        "catalogRows": plan.catalog_rows,
        "cardRows": plan.card_rows,
        "added": plan.added,
        "preserved": plan.preserved,
        "merged": merge,
    }


def apply_claude(
    provider_id: str,
    models: list[Model],
    *,
    replace_builtin: bool = True,
    gateway_discovery: bool = False,
    db_path: Path | None = None,
    do_backup: bool = True,
) -> dict[str, Any]:
    provider = storage.get_provider("claude", provider_id, db_path)
    if not provider:
        raise ValueError(f"找不到 Claude 供应商卡：{provider_id}")

    config = storage.provider_settings(provider)
    picker = cards.build_model_picker(models, replace_builtin)
    before = config.get("modelPicker")
    config["modelPicker"] = picker

    env = config.setdefault("env", {})
    if gateway_discovery:
        env["CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY"] = "1"

    backup = storage.backup_db(db_path) if do_backup else None
    conn = storage.open_rw(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE providers SET settings_config=? WHERE app_type=? AND id=?",
                (json.dumps(config, ensure_ascii=False), "claude", provider_id),
            )
    finally:
        conn.close()

    return {
        "ok": True,
        "mode": "claude",
        "provider": provider["name"],
        "providerId": provider_id,
        "backup": str(backup) if backup else None,
        "rows": len(picker["options"]),
        "replaced": before is not None,
        "gatewayDiscovery": gateway_discovery,
    }


def apply_opencode(
    provider_id: str,
    models: list[Model],
    *,
    context: int = 1000000,
    output: int = 131072,
    merge: bool = False,
    db_path: Path | None = None,
    do_backup: bool = True,
) -> dict[str, Any]:
    provider = storage.get_provider("opencode", provider_id, db_path)
    if not provider:
        raise ValueError(f"找不到 OpenCode 供应商卡：{provider_id}")

    config = storage.provider_settings(provider)
    existing = config.get("models") if isinstance(config.get("models"), dict) else {}
    built = cards.build_opencode_models(
        models, context=context, output=output, existing=existing, merge=merge
    )
    config["models"] = built

    backup = storage.backup_db(db_path) if do_backup else None
    conn = storage.open_rw(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE providers SET settings_config=? WHERE app_type=? AND id=?",
                (json.dumps(config, ensure_ascii=False), "opencode", provider_id),
            )
    finally:
        conn.close()

    return {
        "ok": True,
        "mode": "opencode",
        "provider": provider["name"],
        "providerId": provider_id,
        "backup": str(backup) if backup else None,
        "rows": len(built),
        "merged": merge,
    }


def apply_fanout(
    provider_id: str,
    models: list[Model],
    *,
    app_type: str = "claude",
    fill_roles: bool = True,
    name_prefix: str = "",
    db_path: Path | None = None,
    do_backup: bool = True,
) -> dict[str, Any]:
    if app_type == "opencode":
        raise ValueError("OpenCode 卡自带模型列表，请用「一张卡 + 模型列表」模式")
    template = storage.get_provider(app_type, provider_id, db_path)
    if not template:
        raise ValueError(f"找不到模板卡：{provider_id}")

    config = storage.provider_settings(template)
    endpoints = storage.get_endpoints(app_type, provider_id, db_path)
    new_cards = cards.build_fanout_cards(
        template,
        config,
        models,
        app_type=app_type,
        endpoints=endpoints,
        fill_roles=fill_roles,
        name_prefix=name_prefix,
    )

    backup = storage.backup_db(db_path) if do_backup else None
    conn = storage.open_rw(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sort_index), 0) AS m FROM providers WHERE app_type=?", (app_type,)
            ).fetchone()
            sort_base = int(row["m"] or 0)
            for index, card in enumerate(new_cards):
                conn.execute(
                    INSERT_PROVIDER_SQL,
                    (
                        card["id"],
                        card["app_type"],
                        card["name"],
                        card["settings_config"],
                        card["category"],
                        card["created_at"],
                        sort_base + index + 1,
                        card["meta"],
                    ),
                )
                for url in card["endpoints"]:
                    conn.execute(
                        "INSERT INTO provider_endpoints (provider_id, app_type, url, added_at) VALUES (?,?,?,?)",
                        (card["id"], card["app_type"], url, card["created_at"]),
                    )
    finally:
        conn.close()

    return {
        "ok": True,
        "mode": "fanout",
        "app": app_type,
        "template": template["name"],
        "backup": str(backup) if backup else None,
        "rows": len(new_cards),
        "cards": [{"id": card["id"], "name": card["name"]} for card in new_cards[:20]],
    }


def create_provider(
    app_type: str,
    name: str,
    base_url: str,
    api_key: str,
    *,
    model: str = "",
    db_path: Path | None = None,
    do_backup: bool = True,
) -> dict[str, Any]:
    if app_type not in ("claude", "codex", "opencode"):
        raise ValueError(f"暂不支持新建 {app_type} 卡（支持 claude / codex / opencode）")
    if not name.strip():
        raise ValueError("请填写卡片名称")
    if not base_url.strip():
        raise ValueError("请填写端点地址")

    now = int(time.time() * 1000)
    provider_id = f"{re.sub(r'[^0-9A-Za-z]+', '-', name).strip('-').lower()}-{now}"
    url = base_url.strip().rstrip("/")
    settings, meta = cards.build_provider_settings(
        app_type, name, url, api_key, model=model
    )

    backup = storage.backup_db(db_path) if do_backup else None
    conn = storage.open_rw(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sort_index), 0) AS m FROM providers WHERE app_type=?",
                (app_type,),
            ).fetchone()
            conn.execute(
                INSERT_PROVIDER_SQL,
                (
                    provider_id,
                    app_type,
                    name,
                    json.dumps(settings, ensure_ascii=False),
                    "custom",
                    now,
                    int(row["m"] or 0) + 1,
                    json.dumps(meta, ensure_ascii=False),
                ),
            )
            conn.execute(
                "INSERT INTO provider_endpoints (provider_id, app_type, url, added_at) VALUES (?,?,?,?)",
                (provider_id, app_type, url, now),
            )
    finally:
        conn.close()

    return {
        "ok": True,
        "app": app_type,
        "id": provider_id,
        "name": name,
        "backup": str(backup) if backup else None,
    }


def delete_providers(
    app_type: str,
    provider_ids: list[str],
    *,
    force: bool = False,
    db_path: Path | None = None,
    do_backup: bool = True,
) -> dict[str, Any]:
    if not provider_ids:
        raise ValueError("没有选择要删除的卡")
    if "default" in provider_ids:
        raise ValueError("不能删除 default 卡")

    conn = storage.open_rw(db_path)
    try:
        rows = conn.execute(
            "SELECT id, name, is_current FROM providers WHERE app_type=?", (app_type,)
        ).fetchall()
    finally:
        conn.close()

    by_id = {row["id"]: row for row in rows}
    missing = [provider_id for provider_id in provider_ids if provider_id not in by_id]
    if missing:
        raise ValueError(f"找不到卡片：{', '.join(missing)}")

    if not force:
        current = [
            provider_id
            for provider_id in provider_ids
            if int(by_id[provider_id]["is_current"] or 0) == 1
        ]
        if current:
            raise ValueError("选中的卡里有当前正在使用的卡，请先在 CC Switch 里切到别的卡")

    backup = storage.backup_db(db_path) if do_backup else None
    conn = storage.open_rw(db_path)
    try:
        with conn:
            for provider_id in provider_ids:
                conn.execute(
                    "DELETE FROM provider_endpoints WHERE app_type=? AND provider_id=?",
                    (app_type, provider_id),
                )
                conn.execute(
                    "DELETE FROM provider_health WHERE app_type=? AND provider_id=?",
                    (app_type, provider_id),
                )
                conn.execute(
                    "DELETE FROM providers WHERE app_type=? AND id=?", (app_type, provider_id)
                )
    finally:
        conn.close()

    return {
        "ok": True,
        "app": app_type,
        "deleted": len(provider_ids),
        "names": [by_id[provider_id]["name"] for provider_id in provider_ids],
        "backup": str(backup) if backup else None,
    }
