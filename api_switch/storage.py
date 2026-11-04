"""CC Switch 数据库、备份文件与本地模型缓存。

所有读写路径都在本模块解析：传入 None 时使用当前模块级默认值，
调用方（界面 / 命令行 / 测试）只需替换这里的路径即可。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from .models import Model

HOME = Path.home()
CC_DIR = HOME / ".cc-switch"
BACKUP_DIR = CC_DIR / "backups"
CODEX_DIR = HOME / ".codex"

if getattr(sys, "frozen", False):
    OUT_DIR = Path(sys.executable).resolve().parent / "out"
else:
    OUT_DIR = Path(__file__).resolve().parent.parent / "out"

DB_PATH = Path(os.environ.get("CCS_DB_PATH") or (CC_DIR / "cc-switch.db"))
CODEX_CATALOG = Path(os.environ.get("CCS_CATALOG_PATH") or (CODEX_DIR / "cc-switch-model-catalog.json"))


def resolve_db_path(path: Path | None = None) -> Path:
    return Path(path) if path else DB_PATH


def resolve_catalog_path(path: Path | None = None) -> Path:
    return Path(path) if path else CODEX_CATALOG


def open_ro(db_path: Path | None = None) -> sqlite3.Connection:
    uri = "file:" + str(resolve_db_path(db_path)).replace("\\", "/") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def open_rw(db_path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(resolve_db_path(db_path)))
    conn.row_factory = sqlite3.Row
    return conn


def list_providers(app_type: str, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = open_ro(db_path)
    try:
        rows = conn.execute(
            "SELECT id, name, is_current, app_type FROM providers WHERE app_type=? ORDER BY name",
            (app_type,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_provider(app_type: str, provider_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = open_ro(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM providers WHERE app_type=? AND id=?", (app_type, provider_id)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_endpoints(app_type: str, provider_id: str, db_path: Path | None = None) -> list[str]:
    conn = open_ro(db_path)
    try:
        rows = conn.execute(
            "SELECT url FROM provider_endpoints WHERE app_type=? AND provider_id=?",
            (app_type, provider_id),
        ).fetchall()
        return [row["url"] for row in rows]
    finally:
        conn.close()


def provider_settings(provider: dict[str, Any]) -> dict[str, Any]:
    """读取供应商卡里的 settings_config；损坏时给出可操作的错误。"""
    name = provider.get("name") or provider.get("id") or "?"
    try:
        config = json.loads(provider["settings_config"] or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"供应商卡「{name}」的配置不是有效 JSON：{exc}") from exc
    if not isinstance(config, dict):
        raise ValueError(f"供应商卡「{name}」的配置不是 JSON 对象")
    return config


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"


def _unique_path(target: Path) -> Path:
    if not target.exists():
        return target
    index = 1
    while True:
        candidate = target.with_name(f"{target.name}-{index}")
        if not candidate.exists():
            return candidate
        index += 1


def backup_file(path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    target = _unique_path(path.parent / f"{path.name}.bak-{_stamp()}")
    shutil.copy2(path, target)
    return target


def backup_db(db_path: Path | None = None) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = _unique_path(BACKUP_DIR / f"cc-switch.db.bak-{_stamp()}")
    source = open_ro(db_path)
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return target


def write_text_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def load_codex_catalog(catalog_path: Path | None = None) -> dict[str, Any]:
    """读取 Codex 模型目录；不存在或损坏时返回空对象，写入流程会重新生成。"""
    path = resolve_catalog_path(catalog_path)
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def save_models(models: list[Model], out_dir: Path | None = None) -> tuple[Path, Path]:
    directory = Path(out_dir) if out_dir else OUT_DIR
    model_json = directory / "models.json"
    model_text = directory / "models.txt"
    write_text_atomic(
        model_json, json.dumps([model.to_dict() for model in models], ensure_ascii=False, indent=2)
    )
    write_text_atomic(model_text, "\n".join(model.id for model in models) + "\n")
    return model_json, model_text


def load_models(path: Path) -> list[Model]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return [
        Model(**{key: value for key, value in item.items() if key in Model.__dataclass_fields__})
        for item in payload
    ]


def rollback(backup_path: str | None, target: str = "db") -> dict[str, Any]:
    """还原备份；还原前把当前状态另存一份，回滚本身也可以再回滚。"""
    if not backup_path:
        raise ValueError("没有可回滚的备份")
    source = Path(backup_path)
    if not source.exists():
        raise FileNotFoundError(f"备份不存在：{backup_path}")

    if target == "db":
        destination = resolve_db_path()
    else:
        destination = resolve_catalog_path()

    safety: Path | None = None
    if destination.exists():
        safety = backup_db(destination) if target == "db" else backup_file(destination)

    shutil.copy2(source, destination)
    return {
        "ok": True,
        "restored": str(destination),
        "from": str(source),
        "backup": str(safety) if safety else None,
    }
