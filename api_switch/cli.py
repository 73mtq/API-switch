"""命令行入口：拉取、查看、写入模型列表。"""

from __future__ import annotations

import argparse
import getpass
import io
import json
import os
import sys
from pathlib import Path

from . import actions, endpoints, storage
from .cards import build_model_picker
from .process import cc_switch_running


def parse_pick(spec: str, total: int) -> list[int]:
    picked: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            picked.extend(range(int(start), int(end) + 1))
        else:
            picked.append(int(part))
    return sorted({index for index in picked if 1 <= index <= total})


def resolve_api_key(cli_key: str | None) -> str:
    if cli_key:
        return cli_key
    env = os.environ.get("CCS_API_KEY", "")
    if env:
        return env
    return getpass.getpass("API Key（不回显，不保存）: ")


def _selected_models(args: argparse.Namespace) -> list:
    models = storage.load_models(Path(args.file))
    if args.pick:
        indices = parse_pick(args.pick, len(models))
    elif args.pick_file:
        wanted = {
            line.strip()
            for line in Path(args.pick_file).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        indices = [index for index, model in enumerate(models, 1) if model.id in wanted]
    else:
        indices = list(range(1, len(models) + 1))
    return [models[index - 1] for index in indices]


def cmd_fetch(args: argparse.Namespace) -> int:
    key = resolve_api_key(args.key)
    models, _logs = endpoints.fetch_models(
        args.base_url,
        key,
        is_full_url=args.full_url,
        models_url=args.models_url,
        user_agent=args.ua,
        api_format=args.api_format,
        log=print,
    )
    model_json, model_text = storage.save_models(models)
    print(f"\n共 {len(models)} 个模型 → {model_json}")
    print(f"可直接编辑的选择清单 → {model_text}")
    for number, model in enumerate(models, 1):
        print(f"{number:4d}  {model.id}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    models = storage.load_models(Path(args.file))
    for number, model in enumerate(models, 1):
        print(f"{number:4d}  {model.id}")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    chosen = _selected_models(args)
    print(f"已选 {len(chosen)} 个模型")

    if args.dry_run:
        print(json.dumps(build_model_picker(chosen), ensure_ascii=False, indent=2))
        return 0

    if args.mode != "codex" and not args.force and cc_switch_running():
        raise RuntimeError("CC Switch 正在运行，请先完全退出后再写入（--force 可跳过检查）")

    if args.mode == "claude":
        result = actions.apply_claude(
            args.provider,
            chosen,
            replace_builtin=not args.append,
            gateway_discovery=args.discovery,
        )
    elif args.mode == "opencode":
        result = actions.apply_opencode(args.provider, chosen, merge=args.merge)
    elif args.mode == "codex":
        result = actions.apply_codex(chosen, args.provider, merge=args.merge)
    else:
        result = actions.apply_fanout(
            args.provider, chosen, app_type=args.app, fill_roles=not args.no_fill_roles
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_new_card(args: argparse.Namespace) -> int:
    result = actions.create_provider(args.app, args.name, args.base_url, args.key, model=args.model)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_del_card(args: argparse.Namespace) -> int:
    result = actions.delete_providers(args.app, args.ids.split(","), force=args.force)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CC Switch 模型批量导入（只读 /v1/models）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    fetch = sub.add_parser("fetch", help="拉取模型列表")
    fetch.add_argument("--base-url", required=True)
    fetch.add_argument("--key", default=None)
    fetch.add_argument("--models-url", default=None)
    fetch.add_argument("--ua", default=None)
    fetch.add_argument("--api-format", choices=["openai", "anthropic", "google"], default="openai")
    fetch.add_argument("--full-url", action="store_true")
    fetch.set_defaults(func=cmd_fetch)

    show = sub.add_parser("show", help="重新打印编号清单")
    show.add_argument("--file", default=str(storage.OUT_DIR / "models.json"))
    show.set_defaults(func=cmd_show)

    apply = sub.add_parser("apply", help="写入 CC Switch")
    apply.add_argument("--file", default=str(storage.OUT_DIR / "models.json"))
    apply.add_argument(
        "--mode", choices=["claude", "codex", "opencode", "fanout"], default="claude"
    )
    apply.add_argument("--app", choices=["claude", "codex", "opencode"], default="claude")
    apply.add_argument("--provider", required=True, help="模板/目标供应商卡 id")
    apply.add_argument("--pick", default=None)
    apply.add_argument("--pick-file", default=None)
    apply.add_argument("--append", action="store_true", help="保留内置模型行")
    apply.add_argument("--merge", action="store_true", help="OpenCode / Codex：合并到已有模型列表")
    apply.add_argument("--discovery", action="store_true", help="同时开启网关模型发现")
    apply.add_argument("--no-fill-roles", action="store_true")
    apply.add_argument(
        "--force", action="store_true", help="跳过 CC Switch 运行检查（Codex 模式本来就允许运行中写入）"
    )
    apply.add_argument("--dry-run", action="store_true")
    apply.set_defaults(func=cmd_apply)

    new_card = sub.add_parser("new-card", help="新建供应商卡")
    new_card.add_argument("--app", choices=["claude", "codex", "opencode"], required=True)
    new_card.add_argument("--name", required=True)
    new_card.add_argument("--base-url", required=True)
    new_card.add_argument("--key", default="")
    new_card.add_argument("--model", default="")
    new_card.set_defaults(func=cmd_new_card)

    delete_card = sub.add_parser("del-card", help="删除供应商卡（逗号分隔 id）")
    delete_card.add_argument("--app", choices=["claude", "codex", "opencode"], required=True)
    delete_card.add_argument("--ids", required=True)
    delete_card.add_argument("--force", action="store_true")
    delete_card.set_defaults(func=cmd_del_card)

    return parser


def main(argv: list[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)
