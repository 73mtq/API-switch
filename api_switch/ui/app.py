"""API Switch —— CC Switch 模型导入桌面版（tkinter，零第三方依赖）。

双击运行：拉取 /v1/models 列表 → 勾选要接入的模型 → 写入 CC Switch。
"""

from __future__ import annotations

import os
import re
import sys
import time
import tkinter as tk
from functools import partial
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any, cast

from .. import endpoints, process, storage
from ..formatting import (
    backup_label,
    filter_indices,
    fmt_ctx,
    parse_tokens,
    shorten,
    sort_indices,
)
from ..models import DEFAULT_CONTEXT, DEFAULT_OUTPUT, Model
from ..workflows import ApplyRequest, AppType, Mode, apply_request, preview_summary
from . import dialogs, theme
from .jobs import BackgroundTasks
from .preferences import DEFAULT_CONFIG_PATH, UiPreferences
from .styles import configure_styles
from .theme import LEFT_WIDTH, PAGE_PAD, SPACE, THEME_LABELS, enable_dpi_awareness, palette_for
from .widgets import Card, FluentButton, ScrollColumn

if sys.platform == "win32":
    import ctypes

APP_NAME = "API Switch"

_SORTABLE = ("id", "name", "by", "ctx")
_HEADINGS = (
    ("sel", ""),
    ("no", "#"),
    ("id", "模型 ID"),
    ("name", "名称"),
    ("by", "提供方"),
    ("ctx", "上下文"),
)


# ---------------------------------------------------------------- 界面


class App(tk.Tk):
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self._config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        self._prefs = UiPreferences.load(self._config_path)
        self._theme_mode = self._prefs.theme or "system"
        self.pal = palette_for(self._theme_mode)

        self._setup_scaling()
        self._fonts()
        self._configure_styles()

        self.models: list[Model] = []
        self.picked: set[int] = set()
        self.visible: list[int] = []
        self.provider_ids: list[str] = []
        self.last_backups: list[tuple[str, str]] = []
        self.tasks = BackgroundTasks(self, on_log=self.logln)
        self._sort: tuple[str, bool] | None = None
        self._anchor: int | None = None
        self._hover_row: str | None = None
        self._search_after: str | None = None
        self._busy = False
        self._fetching = False
        self._suppress_click = False
        self._last_press = (0.0, "")
        self._cc_running: bool | None = None
        self._ctx_ok = True
        self._out_ok = True
        self._themed: list[tuple[tk.Widget, dict[str, str]]] = []
        self._cards: list[Card] = []
        self._buttons: list[FluentButton] = []

        self._build()
        self._apply_theme()
        self._restore_geometry()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.logln("就绪。填写端点后点「拉取模型列表」。")
        self.after(50, self._apply_title_bar)
        self.tasks.start()
        self.after(200, self._poll_status)
        self.after(4000, self._watch_system_theme)

    # ---------- 基础 ----------

    def _setup_scaling(self) -> None:
        if sys.platform != "win32":
            return
        dpi = ctypes.windll.user32.GetDpiForSystem()
        self.tk.call("tk", "scaling", max(1.0, dpi / 72.0))

    def _fonts(self) -> None:
        families = set(tkfont.families())
        name = next(
            (f for f in ("Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI") if f in families),
            "TkDefaultFont",
        )
        self.f_title = tkfont.Font(family=name, size=15, weight="bold")
        self.f_head = tkfont.Font(family=name, size=12, weight="bold")
        self.f_body = tkfont.Font(family=name, size=11)
        self.f_small = tkfont.Font(family=name, size=10)
        self.f_mono = tkfont.Font(family="Cascadia Mono", size=10)

    def _watch(self, widget: tk.Widget, **roles: str) -> None:
        self._themed.append((widget, roles))
        self._apply_widget(widget, roles)

    def _apply_widget(self, widget: tk.Widget, roles: dict[str, str]) -> None:
        widget.configure(**{option: self.pal[key] for option, key in roles.items()})

    def _frame(self, parent, role: str = "card", **kwargs) -> tk.Frame:
        frame = tk.Frame(parent, bg=self.pal[role], **kwargs)
        self._watch(frame, bg=role)
        return frame

    def _card(self, parent, *, expand: bool = False) -> Card:
        card = Card(parent, self.pal, expand=expand)
        self._cards.append(card)
        return card

    def _button(
        self, parent, text, command, *, kind="secondary", height=32, width=None, bg_role="card", padx=14,
    ) -> FluentButton:
        button = FluentButton(
            parent, text, command, self.pal, kind=kind, font=self.f_small,
            height=height, width=width, bg_role=bg_role, padx=padx,
        )
        self._buttons.append(button)
        return button

    def _configure_styles(self) -> None:
        configure_styles(
            self,
            self.pal,
            title_font=self.f_title,
            head_font=self.f_head,
            body_font=self.f_body,
            small_font=self.f_small,
        )

    def _apply_theme(self) -> None:
        self._prune_registry()
        self.pal = palette_for(self._theme_mode)
        self._configure_styles()
        for widget, roles in self._themed:
            self._apply_widget(widget, roles)
        for card in self._cards:
            card.refresh(self.pal)
        for button in self._buttons:
            button.set_palette(self.pal)
        self.left.refresh(self.pal)
        self.tree.tag_configure("picked", background=self.pal["accent_tint"])
        self.tree.tag_configure("hover", background=self.pal["row_hover"])
        self.log_text.configure(
            bg=self.pal["card"], fg=self.pal["text2"], insertbackground=self.pal["accent"],
        )
        self.log_text.tag_configure("ts", foreground=self.pal["text3"])
        self.log_text.tag_configure("info", foreground=self.pal["text2"])
        self.log_text.tag_configure("ok", foreground=self.pal["success"])
        self.log_text.tag_configure("err", foreground=self.pal["danger"])
        self._draw_status_dot()
        self._apply_title_bar()

    def _apply_title_bar(self) -> None:
        if sys.platform != "win32":
            return
        dark = 1 if self.pal["bg"] == theme.DARK["bg"] else 0
        hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(ctypes.c_int(dark)), ctypes.sizeof(ctypes.c_int),
        )

    def _prune_registry(self) -> None:
        self._themed = [(widget, roles) for widget, roles in self._themed if widget.winfo_exists()]
        self._cards = [card for card in self._cards if card.winfo_exists()]
        self._buttons = [button for button in self._buttons if button.winfo_exists()]

    def _watch_system_theme(self) -> None:
        if self._theme_mode == "system":
            current = palette_for("system")
            if current != self.pal:
                self._apply_theme()
        self.after(4000, self._watch_system_theme)

    # ---------- 布局 ----------

    def _build(self) -> None:
        self.title(APP_NAME)
        self.minsize(940, 620)
        self.configure(bg=self.pal["bg"])
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._build_header()

        main = self._frame(self, "bg")
        main.grid(row=1, column=0, sticky="nsew", padx=PAGE_PAD, pady=(PAGE_PAD, 0))
        main.grid_rowconfigure(0, weight=1)
        main.grid_columnconfigure(1, weight=1)

        self.left = ScrollColumn(main, self.pal, LEFT_WIDTH)
        self.left.grid(row=0, column=0, sticky="ns")
        self._build_conn()
        self._build_target()

        self._build_models(main)

        self._build_log()
        self.bind_all("<MouseWheel>", self._on_wheel)
        self.bind_all("<Control-Return>", lambda _e: self._guard_shortcut(self.do_apply))
        self.bind_all("<Control-f>", lambda _e: self._guard_shortcut(self.search.focus_set))
        self.bind_all("<Control-F>", lambda _e: self._guard_shortcut(self.search.focus_set))
        self.bind_all("<F5>", lambda _e: self._guard_shortcut(self._reload))
        self.sync_mode()

    def _modal_open(self) -> bool:
        return self.grab_current() is not None

    def _guard_shortcut(self, action) -> None:
        if not self._modal_open():
            action()

    def _reload(self) -> None:
        self.load_providers()
        self._refresh_status()
        self.logln("已刷新供应商卡与 CC Switch 状态")

    def _build_header(self) -> None:
        bar = self._frame(self, "card")
        bar.grid(row=0, column=0, sticky="ew")
        inner = self._frame(bar, "card")
        inner.pack(fill="x", padx=PAGE_PAD, pady=(10, 9))

        title = tk.Label(inner, text=APP_NAME, font=self.f_title, bg=self.pal["card"], fg=self.pal["text"])
        title.pack(side="left")
        self._watch(title, bg="card", fg="text")
        subtitle = tk.Label(
            inner, text="CC Switch 模型导入", font=self.f_small, bg=self.pal["card"], fg=self.pal["text2"],
        )
        subtitle.pack(side="left", padx=(10, 0), pady=(4, 0), anchor="s")
        self._watch(subtitle, bg="card", fg="text2")

        self.status = tk.Label(inner, text="● 检查中…", font=self.f_small, bg=self.pal["card"], fg=self.pal["text3"])
        self.status.pack(side="right", pady=(2, 0))
        self._watch(self.status, bg="card")

        self.theme_box = ttk.Combobox(
            inner, width=9, state="readonly", values=[label for label, _mode in THEME_LABELS],
        )
        self.theme_box.pack(side="right", padx=(0, 14), pady=(1, 0))
        self.theme_box.bind("<<ComboboxSelected>>", self._on_theme_selected)
        index = next((n for n, (_label, mode) in enumerate(THEME_LABELS) if mode == self._theme_mode), 0)
        self.theme_box.current(index)

        divider = tk.Frame(self, height=1, bg=self.pal["border"])
        divider.grid(row=0, column=0, sticky="sew")
        self._watch(divider, bg="border")

    def _build_conn(self) -> None:
        card = self._card(self.left.inner)
        card.pack(fill="x", pady=(0, SPACE["md"]))
        head = self._frame(card.body, "card")
        head.pack(fill="x", padx=PAGE_PAD, pady=(12, 2))
        ttk.Label(head, text="连接", style="CardTitle.TLabel").pack(side="left")

        body = self._frame(card.body, "card")
        body.pack(fill="x", padx=PAGE_PAD, pady=(4, 14))
        body.columnconfigure(1, weight=1)

        self.base_var = tk.StringVar()
        ttk.Label(body, text="端点", style="Form.TLabel").grid(row=0, column=0, sticky="w", pady=(6, 0))
        self.base = ttk.Entry(body, textvariable=self.base_var)
        self.base.grid(row=0, column=1, sticky="ew", pady=(6, 0))
        self.base_err = ttk.Label(body, text="", style="Error.TLabel")
        self.base_err.grid(row=1, column=1, sticky="w")
        self._set_error(self.base_err, "")

        self.full_url = tk.BooleanVar(value=False)
        full_row = self._frame(body, "card")
        full_row.grid(row=2, column=1, sticky="w", pady=(4, 0))
        ttk.Checkbutton(full_row, text="完整 URL 模式", variable=self.full_url).pack(side="left")
        ttk.Label(full_row, text="端点填的是完整对话地址时勾选", style="Hint.TLabel").pack(
            side="left", padx=(10, 0)
        )

        self.key_var = tk.StringVar()
        ttk.Label(body, text="API Key", style="Form.TLabel").grid(row=3, column=0, sticky="w", pady=(8, 0))
        key_row = self._frame(body, "card")
        key_row.grid(row=3, column=1, sticky="ew", pady=(8, 0))
        self.key = ttk.Entry(key_row, textvariable=self.key_var, show="•")
        self.key.pack(side="left", fill="x", expand=True)
        self.key_btn = self._button(key_row, "显示", self._toggle_key, kind="subtle", height=26, padx=8, bg_role="card")
        self.key_btn.pack(side="left", padx=(6, 0))

        self.fmt = ttk.Combobox(
            body, state="readonly",
            values=["Bearer（OpenAI 兼容）", "x-api-key（Anthropic）", "x-goog-api-key（Google）"],
        )
        self.fmt.current(0)
        ttk.Label(body, text="鉴权", style="Form.TLabel").grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.fmt.grid(row=4, column=1, sticky="ew", pady=(8, 0))

        self.ua_var = tk.StringVar()
        ttk.Label(body, text="UA", style="Form.TLabel").grid(row=5, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(body, textvariable=self.ua_var).grid(row=5, column=1, sticky="ew", pady=(8, 0))

        self.murl_var = tk.StringVar()
        ttk.Label(body, text="models 地址", style="Form.TLabel").grid(row=6, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(body, textvariable=self.murl_var).grid(row=6, column=1, sticky="ew", pady=(8, 0))

        self.fetch_btn = self._button(body, "拉取模型列表", self.do_fetch, kind="primary", height=34)
        self.fetch_btn.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Label(body, text="只发送 GET /v1/models，不产生推理费用", style="Hint.TLabel").grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

    def _build_target(self) -> None:
        card = self._card(self.left.inner)
        card.pack(fill="x")
        head = self._frame(card.body, "card")
        head.pack(fill="x", padx=PAGE_PAD, pady=(12, 2))
        ttk.Label(head, text="写入目标", style="CardTitle.TLabel").pack(side="left")

        body = self._frame(card.body, "card")
        body.pack(fill="x", padx=PAGE_PAD, pady=(4, 14))
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="模式", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(6, 2)
        )
        self.mode = tk.StringVar(value="list")
        mode_row = self._frame(body, "card")
        mode_row.grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(mode_row, text="一张卡 + 模型列表", value="list", variable=self.mode,
                        command=self.sync_mode).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(mode_row, text="每个模型一张卡", value="fanout", variable=self.mode,
                        command=self.sync_mode).pack(side="left")

        ttk.Label(body, text="目标", style="Section.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(12, 2)
        )
        self.app = ttk.Combobox(body, state="readonly", values=["claude", "codex", "opencode"])
        self.app.set("claude")
        self.app.bind("<<ComboboxSelected>>", lambda _e: self.sync_mode())
        ttk.Label(body, text="应用", style="Form.TLabel").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.app.grid(row=3, column=1, sticky="ew", pady=(6, 0))

        provider_row = self._frame(body, "card")
        provider_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        provider_row.columnconfigure(1, weight=1)
        ttk.Label(provider_row, text="供应商卡", style="Form.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, SPACE["sm"])
        )
        self.provider = ttk.Combobox(provider_row, state="readonly")
        self.provider.grid(row=0, column=1, sticky="ew")
        self.provider.bind("<<ComboboxSelected>>", lambda _e: self._update_action_state())
        self.new_btn = self._button(
            provider_row,
            "新建",
            partial(dialogs.show_new_card_dialog, self),
            kind="subtle",
            height=26,
            padx=8,
            bg_role="card",
        )
        self.new_btn.grid(row=0, column=2, padx=(6, 0))
        self.del_btn = self._button(
            provider_row,
            "删除",
            partial(dialogs.show_delete_cards_dialog, self),
            kind="subtle",
            height=26,
            padx=8,
            bg_role="card",
        )
        self.del_btn.grid(row=0, column=3, padx=(4, 0))

        self.prefix_var = tk.StringVar()
        ttk.Label(body, text="卡名前缀", style="Form.TLabel").grid(row=5, column=0, sticky="w", pady=(8, 0))
        prefix_row = self._frame(body, "card")
        prefix_row.grid(row=5, column=1, sticky="ew", pady=(8, 0))
        prefix_row.columnconfigure(0, weight=1, minsize=100)
        self.prefix = ttk.Entry(prefix_row, textvariable=self.prefix_var)
        self.prefix.grid(row=0, column=0, sticky="ew")
        self.prefix_hint = ttk.Label(prefix_row, text="仅「每个模型一张卡」生效", style="Hint.TLabel")
        self.prefix_hint.grid(row=0, column=1, sticky="w", padx=(SPACE["sm"], 0))

        ttk.Label(body, text="选项", style="Section.TLabel").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(12, 2)
        )
        self.replace = tk.BooleanVar(value=True)
        self.disc = tk.BooleanVar(value=False)
        self.merge = tk.BooleanVar(value=False)
        self.roles = tk.BooleanVar(value=True)
        self.opt_replace, self.hint_replace = self._option_row(
            body, 7, "只显示我选的模型", self.replace, "仅 claude + 一张卡"
        )
        self.opt_disc, self.hint_disc = self._option_row(
            body, 8, "同时开启网关模型发现", self.disc, "仅 claude + 一张卡"
        )
        self.opt_merge, self.hint_merge = self._option_row(
            body, 9, "合并到已有模型列表", self.merge, "仅 codex / opencode + 一张卡"
        )
        self.opt_roles, self.hint_roles = self._option_row(
            body, 10, "同时填 Sonnet / Opus / Haiku 槽位", self.roles, "仅「每个模型一张卡」"
        )

        ttk.Label(body, text="参数", style="Section.TLabel").grid(
            row=11, column=0, columnspan=2, sticky="w", pady=(12, 2)
        )
        self.ctx_var = tk.StringVar(value=str(DEFAULT_CONTEXT))
        self.ctx_var.trace_add("write", lambda *_: self._validate_params())
        self.ctx_entry = ttk.Entry(body, textvariable=self.ctx_var, width=12)
        ttk.Label(body, text="上下文", style="Form.TLabel").grid(row=12, column=0, sticky="w", pady=(6, 0))
        ctx_row = self._frame(body, "card")
        ctx_row.grid(row=12, column=1, sticky="ew", pady=(6, 0))
        self.ctx_entry.pack(in_=ctx_row, side="left")
        self.max_btn = self._button(
            ctx_row, "取接口最大值", self._fill_max_ctx, kind="subtle", height=26, padx=8, bg_role="card",
        )
        self.max_btn.pack(side="left", padx=(SPACE["sm"], 0))
        self.ctx_err = ttk.Label(body, text="", style="Error.TLabel")
        self.ctx_err.grid(row=13, column=1, sticky="w")

        self.out_var = tk.StringVar(value=str(DEFAULT_OUTPUT))
        self.out_var.trace_add("write", lambda *_: self._validate_params())
        self.out_entry = ttk.Entry(body, textvariable=self.out_var, width=12)
        ttk.Label(body, text="最大输出", style="Form.TLabel").grid(row=14, column=0, sticky="w", pady=(8, 0))
        out_row = self._frame(body, "card")
        out_row.grid(row=14, column=1, sticky="ew", pady=(8, 0))
        self.out_entry.pack(in_=out_row, side="left")
        ttk.Label(out_row, text="token，支持 256K / 1M", style="Hint.TLabel").pack(side="left", padx=(SPACE["sm"], 0))
        self.out_err = ttk.Label(body, text="", style="Error.TLabel")
        self.out_err.grid(row=15, column=1, sticky="w")
        self._set_error(self.ctx_err, "")
        self._set_error(self.out_err, "")

        divider = self._frame(body, "card", height=1)
        divider.grid(row=16, column=0, columnspan=2, sticky="ew", pady=(12, 0))

        self.reason = ttk.Label(body, text="", style="Hint.TLabel")
        self.reason.grid(row=17, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self.apply_btn = self._button(body, "写入并备份", self.do_apply, kind="primary", height=34)
        self.apply_btn.grid(row=18, column=0, columnspan=2, sticky="ew", pady=(SPACE["sm"], 0))

        row19 = self._frame(body, "card")
        row19.grid(row=19, column=0, columnspan=2, sticky="ew", pady=(SPACE["sm"], 0))
        row19.columnconfigure(0, weight=1)
        row19.columnconfigure(1, weight=1)
        self.preview_btn = self._button(row19, "预览变更", self.do_preview, kind="secondary", height=30)
        self.preview_btn.grid(row=0, column=0, sticky="ew", padx=(0, SPACE["xs"]))
        self.undo_btn = self._button(row19, "回滚到备份", self.do_rollback, kind="danger", height=30)
        self.undo_btn.grid(row=0, column=1, sticky="ew", padx=(SPACE["xs"], 0))

        backup_row = self._frame(body, "card")
        backup_row.grid(row=20, column=0, columnspan=2, sticky="ew", pady=(SPACE["sm"], 0))
        self.backup_lbl = ttk.Label(backup_row, text="", style="Hint.TLabel")
        self.backup_lbl.pack(side="left")
        self.open_backup_btn = self._button(
            backup_row, "打开备份目录", self._open_backup_dir, kind="subtle", height=24, padx=6, bg_role="card",
        )
        self.open_backup_btn.pack(side="right")

    def _option_row(self, parent, row: int, text: str, var: tk.BooleanVar, hint: str):
        holder = self._frame(parent, "card")
        holder.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        check = ttk.Checkbutton(holder, text=text, variable=var)
        check.pack(side="left")
        label = ttk.Label(holder, text=hint, style="Hint.TLabel")
        label.pack(side="right")
        return check, label

    def _build_models(self, parent) -> None:
        card = self._card(parent, expand=True)
        card.grid(row=0, column=1, sticky="nsew", padx=(SPACE["md"], 0))

        head = self._frame(card.body, "card")
        head.pack(fill="x", padx=PAGE_PAD, pady=(12, 0))
        ttk.Label(head, text="模型", style="CardTitle.TLabel").pack(side="left")

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", self._on_search_changed)
        self.search = ttk.Entry(head, textvariable=self.search_var, width=24)
        self.search_clear = self._button(
            head, "清除", self._clear_search, kind="subtle", height=26, padx=8, bg_role="card",
        )
        self.search_clear.pack(side="right")
        self.search.pack(side="right", padx=(0, SPACE["sm"]))
        self._attach_placeholder(self.search, self.search_var, "搜索模型 ID 或名称")

        toolbar = self._frame(card.body, "card")
        toolbar.pack(fill="x", padx=PAGE_PAD, pady=(SPACE["sm"], 0))
        for text, kind in (("全选", "all"), ("全不选", "none"), ("反选", "inv"), ("仅 Claude / Anthropic", "gw")):
            self._button(
                toolbar, text, lambda k=kind: self.sel(k), kind="subtle", height=28, padx=10, bg_role="card",
            ).pack(side="left", padx=(0, SPACE["xs"]))

        info = self._frame(card.body, "card")
        info.pack(fill="x", padx=PAGE_PAD, pady=(SPACE["sm"], 0))
        self.count = ttk.Label(info, text="共 0 个模型", style="Chip.TLabel")
        self.count.pack(side="left")
        self.fetch_info = ttk.Label(
            info, text="单击勾选 · 空格切换 · Ctrl+C 复制已选 ID · Ctrl+Enter 写入", style="Hint.TLabel",
        )
        self.fetch_info.pack(side="right")

        holder = self._frame(card.body, "card", highlightthickness=1, highlightbackground=self.pal["border"])
        self._watch(holder, highlightbackground="border")
        holder.pack(fill="both", expand=True, padx=PAGE_PAD, pady=(SPACE["sm"], 14))

        self.tree = ttk.Treeview(holder, columns=[c for c, _t in _HEADINGS], show="headings", selectmode="extended")
        for column, title in _HEADINGS:
            self.tree.heading(column, text=title)
            if column in _SORTABLE:
                self.tree.heading(column, command=partial(self._sort_by, column))
        self.tree.column("sel", width=40, anchor="center", stretch=False)
        self.tree.column("no", width=52, anchor="center", stretch=False)
        self.tree.column("id", width=360, minwidth=180)
        self.tree.column("name", width=200, minwidth=120)
        self.tree.column("by", width=120, minwidth=80)
        self.tree.column("ctx", width=90, anchor="e", stretch=False)
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<ButtonPress-1>", self._on_tree_press)
        self.tree.bind("<ButtonRelease-1>", self._on_tree_click)
        self.tree.bind("<Motion>", self._on_tree_motion)
        self.tree.bind("<Leave>", self._on_tree_leave)
        self.tree.bind("<space>", self._on_space)
        self.tree.bind("<Control-a>", self._on_ctrl_a)
        self.tree.bind("<Control-c>", self._on_copy_ids)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        self.prog = ttk.Progressbar(holder, mode="indeterminate", style="TProgressbar")

        self.empty = self._frame(holder, "card")
        empty_label = ttk.Label(self.empty, text="还没有模型", style="CardTitle.TLabel")
        empty_label.pack()
        ttk.Label(self.empty, text="填写端点后拉取模型列表，再勾选要写入的模型", style="Hint.TLabel").pack(pady=(4, 10))
        self._button(self.empty, "拉取模型列表", self.do_fetch, kind="primary", height=30).pack()
        self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def _build_log(self) -> None:
        card = self._card(self)
        card.grid(row=2, column=0, sticky="ew", padx=PAGE_PAD, pady=(SPACE["md"], PAGE_PAD))

        head = self._frame(card.body, "card")
        head.pack(fill="x", padx=PAGE_PAD, pady=(10, 6))
        ttk.Label(head, text="日志", style="CardTitle.TLabel").pack(side="left")
        self.log_toggle_btn = self._button(
            head, "收起", self._toggle_log, kind="subtle", height=26, padx=8, bg_role="card",
        )
        self.log_toggle_btn.pack(side="right")
        self._button(head, "清空", self._clear_log, kind="subtle", height=26, padx=8, bg_role="card").pack(
            side="right", padx=(0, SPACE["xs"])
        )
        self._button(head, "复制全部", self._copy_log, kind="subtle", height=26, padx=8, bg_role="card").pack(
            side="right", padx=(0, SPACE["xs"])
        )
        self.autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(head, text="自动滚动", variable=self.autoscroll).pack(side="right", padx=(0, SPACE["md"]))

        self.log_body = self._frame(card.body, "card")
        self.log_body.pack(fill="x", padx=PAGE_PAD, pady=(0, 12))
        self.log_text = tk.Text(
            self.log_body, height=6, relief="flat", wrap="word", font=self.f_small,
            padx=10, pady=8, spacing1=2, spacing3=2, highlightthickness=1,
            highlightbackground=self.pal["border"], highlightcolor=self.pal["border"],
            bg=self.pal["card"], fg=self.pal["text2"], insertbackground=self.pal["accent"],
        )
        self._watch(self.log_text, highlightbackground="border", highlightcolor="border")
        scroll = ttk.Scrollbar(self.log_body, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="x", expand=True)
        scroll.pack(side="right", fill="y")
        self.log_text.configure(state="disabled")
        if self._prefs.log_collapsed:
            self._toggle_log()

    def _restore_geometry(self) -> None:
        geometry = self._prefs.geometry
        match = re.match(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$", geometry)
        if not match:
            width = min(1200, max(940, self.winfo_screenwidth() - 160))
            height = min(830, max(620, self.winfo_screenheight() - 140))
            x = (self.winfo_screenwidth() - width) // 2
            y = max(0, (self.winfo_screenheight() - height) // 3)
            self.geometry(f"{width}x{height}+{x}+{y}")
            return
        width, height, x, y = (int(match.group(i)) for i in range(1, 5))
        width = max(940, min(width, self.winfo_screenwidth()))
        height = max(620, min(height, self.winfo_screenheight()))
        x = max(-40, min(x, self.winfo_screenwidth() - 200))
        y = max(0, min(y, self.winfo_screenheight() - 120))
        self.geometry(f"{width}x{height}+{x}+{y}")

    # ---------- 主题 ----------

    def _on_theme_selected(self, _event=None) -> None:
        mode = THEME_LABELS[self.theme_box.current()][1]
        if mode != self._theme_mode:
            self._theme_mode = mode
            self._apply_theme()
            self._prefs.theme = mode

    def _draw_status_dot(self) -> None:
        self._set_status(self._cc_running)

    # ---------- 通用交互 ----------

    def _attach_placeholder(self, entry: ttk.Entry, var: tk.StringVar, text: str) -> None:
        label = tk.Label(entry, text=text, bg=self.pal["card"], fg=self.pal["text3"], font=self.f_small, cursor="xterm")
        self._watch(label, bg="card", fg="text3")

        def sync(*_args) -> None:
            if var.get() or self.focus_get() is entry:
                label.place_forget()
            else:
                label.place(x=9, rely=0.5, anchor="w")

        var.trace_add("write", sync)
        entry.bind("<FocusIn>", sync, add="+")
        entry.bind("<FocusOut>", sync, add="+")
        label.bind("<Button-1>", lambda _e: entry.focus_set())
        sync()

    def _set_error(self, label: ttk.Label, text: str) -> None:
        if text:
            label.configure(text=text)
            label.grid()
        else:
            label.configure(text="")
            label.grid_remove()

    def _toggle_key(self) -> None:
        showing = self.key.cget("show") == ""
        self.key.configure(show="•" if showing else "")
        self.key_btn.set_text("显示" if showing else "隐藏")

    def _on_wheel(self, event) -> None:
        step = int(-1 * (event.delta / 120)) or (-1 if event.delta > 0 else 1)
        widget = self.winfo_containing(event.x_root, event.y_root)
        while widget is not None:
            if widget is self.tree:
                if self._scrollable(self.tree):
                    self.tree.yview_scroll(step, "units")
                return
            if widget is self.log_text:
                if self._scrollable(self.log_text):
                    self.log_text.yview_scroll(step, "units")
                return
            if widget is self.left.canvas:
                if self.left.can_scroll():
                    self.left.canvas.yview_scroll(step, "units")
                return
            widget = getattr(widget, "master", None)

    @staticmethod
    def _scrollable(widget) -> bool:
        first, last = widget.yview()
        return first > 0.0 or last < 1.0

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_action_state()

    def _poll_status(self) -> None:
        self._refresh_status()
        self.after(8000, self._poll_status)

    def _refresh_status(self) -> None:
        self.tasks.submit(process.cc_switch_running, on_done=self._set_status)

    def _set_status(self, running: bool | None) -> None:
        self._cc_running = running
        if running is None:
            self.status.configure(text="● 检查中…", fg=self.pal["text3"])
        else:
            mode, app = self.mode.get(), self.app.get()
            hot_codex = mode == "list" and app == "codex"
            if running and hot_codex:
                self.status.configure(text="● CC Switch 正在运行 · Codex 可热更新", fg=self.pal["success"])
            elif running:
                self.status.configure(text="● CC Switch 正在运行 · 请先退出再写入", fg=self.pal["danger"])
            else:
                self.status.configure(text="● CC Switch 未运行 · 可以写入", fg=self.pal["success"])
        self._update_action_state()

    # ---------- 日志 ----------

    def logln(self, message: str, level: str = "info") -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] ", ("ts",))
        self.log_text.insert("end", message + "\n", (level,))
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 2000:
            self.log_text.delete("1.0", f"{lines - 2000}.0")
        self.log_text.configure(state="disabled")
        if self.autoscroll.get():
            self.log_text.see("end")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _copy_log(self) -> None:
        text = self.log_text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        self.logln("日志已复制到剪贴板", "ok")

    def _toggle_log(self) -> None:
        if self.log_body.winfo_ismapped():
            self.log_body.pack_forget()
            self.log_toggle_btn.set_text("展开")
            collapsed = True
        else:
            self.log_body.pack(fill="x", padx=PAGE_PAD, pady=(0, 12))
            self.log_toggle_btn.set_text("收起")
            collapsed = False
        self._prefs.log_collapsed = collapsed

    # ---------- 连接 ----------

    def do_fetch(self) -> None:
        base = self.base_var.get().strip()
        if not base:
            self._set_error(self.base_err, "请填写端点地址")
            self.base.configure(style="Error.TEntry")
            self.base.focus_set()
            return
        self._set_error(self.base_err, "")
        self.base.configure(style="TEntry")
        key = self.key_var.get()
        fmt = ["openai", "anthropic", "google"][self.fmt.current()]
        ua = self.ua_var.get().strip() or None
        murl = self.murl_var.get().strip() or None
        full = self.full_url.get()

        self._fetching = True
        self.fetch_btn.set_enabled(False)
        self.fetch_btn.set_text("拉取中…")
        self.fetch_info.configure(text="正在拉取…")
        self.prog.place(in_=self.tree.master, x=1, y=1, relwidth=1.0, height=3)
        self.prog.start(14)
        lines: list[str] = []

        def log_line(message: str) -> None:
            lines.append(message)
            self.tasks.post_log(message)

        def job() -> list[Model]:
            models, _logs = endpoints.fetch_models(
                base, key, is_full_url=full, models_url=murl, user_agent=ua, api_format=fmt,
                log=log_line,
            )
            storage.save_models(models)
            return models

        def done(models: list[Model]) -> None:
            self._fetch_finished()
            self.models = models
            self.picked.clear()
            self._sort = None
            self._anchor = None
            self.render()
            hit = next((line[4:] for line in reversed(lines) if line.startswith("GET ")), "")
            self.fetch_info.configure(
                text=f"命中 {shorten(hit, 56)} · {len(models)} 个模型" if hit else f"{len(models)} 个模型"
            )
            self.logln(f"拉取完成：共 {len(models)} 个模型", "ok")
            known = [int(getattr(m, "context", 0) or 0) for m in models]
            known = [n for n in known if n > 0]
            if known:
                top = max(known)
                self.ctx_var.set(str(top))
                self.logln(f"接口返回了 {len(known)} 个模型的上下文，已按最大值 {top}（{fmt_ctx(top)}）填入")
            else:
                self.logln("接口没返回上下文长度，可在「写入目标」里手动填（默认 1M / 128K）")
            self._update_action_state()

        def failed() -> None:
            self._fetch_finished()
            self.fetch_info.configure(text="拉取失败")

        self.tasks.submit(job, done, failed)

    def _fetch_finished(self) -> None:
        self._fetching = False
        self.prog.stop()
        self.prog.place_forget()
        self.fetch_btn.set_enabled(True)
        self.fetch_btn.set_text("拉取模型列表")
        self._update_action_state()

    # ---------- 模型列表 ----------

    def render(self) -> None:
        if not hasattr(self, "tree"):
            return
        order = sort_indices(self.models, *self._sort) if self._sort else list(range(len(self.models)))
        self.visible = filter_indices(self.models, order, self.search_var.get())
        self.tree.delete(*self.tree.get_children())
        for index in self.visible:
            model = self.models[index]
            self.tree.insert(
                "", "end", iid=str(index), tags=self._row_tags(index),
                values=(
                    "☑" if index in self.picked else "☐",
                    index + 1,
                    model.id,
                    model.display_name,
                    model.owned_by,
                    fmt_ctx(model.context),
                ),
            )
        self._refresh_headings()
        self._refresh_count()
        self._sync_empty()

    def _row_tags(self, index: int) -> tuple[str, ...]:
        tags = []
        if self._hover_row == str(index):
            tags.append("hover")
        if index in self.picked:
            tags.append("picked")
        return tuple(tags)

    def _refresh_row(self, index: int) -> None:
        iid = str(index)
        if not self.tree.exists(iid):
            return
        model = self.models[index]
        self.tree.item(
            iid, tags=self._row_tags(index),
            values=(
                "☑" if index in self.picked else "☐",
                index + 1,
                model.id,
                model.display_name,
                model.owned_by,
                fmt_ctx(model.context),
            ),
        )

    def _refresh_headings(self) -> None:
        for column, title in _HEADINGS:
            if self._sort and self._sort[0] == column:
                title = title + (" ▼" if self._sort[1] else " ▲")
            self.tree.heading(column, text=title)

    def _refresh_count(self) -> None:
        total = len(self.models)
        shown = len(self.visible)
        known = sum(1 for m in self.models if getattr(m, "context", 0))
        if shown != total:
            text = f"已选 {len(self.picked)} · 显示 {shown} / {total} 个模型"
        else:
            text = f"已选 {len(self.picked)} · 共 {total} 个模型"
        if known:
            text += f" · 接口给出 {known} 个上下文"
        focus = self.tree.focus()
        if focus and self.tree.exists(focus):
            text += f" · 当前 {shorten(self.models[int(focus)].id, 46)}"
        self.count.configure(text=text)

    def _sync_empty(self) -> None:
        if self.models:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
            self.empty.lift()

    def _sort_by(self, column: str) -> None:
        if self._sort and self._sort[0] == column:
            self._sort = None if self._sort[1] else (column, True)
        else:
            self._sort = (column, False)
        self.render()

    def _on_search_changed(self, *_args) -> None:
        if self._search_after:
            self.after_cancel(self._search_after)
        self._search_after = self.after(120, self.render)

    def _clear_search(self) -> None:
        self.search_var.set("")
        self.search.focus_set()

    def _on_tree_press(self, event) -> None:
        row = self.tree.identify_row(event.y)
        now = time.monotonic()
        previous_time, previous_row = self._last_press
        self._suppress_click = bool(row) and row == previous_row and (now - previous_time) < 0.4
        self._last_press = (now, row)

    def _on_tree_click(self, event) -> None:
        if self._suppress_click:
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        index = int(row)
        shift = bool(event.state & 0x0001)
        control = bool(event.state & 0x0004)
        if shift and self._anchor is not None:
            low, high = sorted((self._anchor, index))
            target = index not in self.picked
            visible = set(self.visible)
            for other in self.visible:
                if low <= other <= high:
                    if target:
                        self.picked.add(other)
                    else:
                        self.picked.discard(other)
            for other in range(low, high + 1):
                if other in visible:
                    self._refresh_row(other)
        else:
            if index in self.picked:
                self.picked.discard(index)
            else:
                self.picked.add(index)
            self._anchor = index
            self._refresh_row(index)
            if not control:
                self.tree.selection_set(row)
        self._refresh_count()
        self._update_action_state()

    def _on_tree_motion(self, event) -> None:
        row = self.tree.identify_row(event.y) or None
        if row == self._hover_row:
            return
        previous = self._hover_row
        self._hover_row = row
        if previous and previous.isdigit():
            self._refresh_row(int(previous))
        if row is not None:
            self._refresh_row(int(row))

    def _on_tree_leave(self, _event) -> None:
        previous = self._hover_row
        self._hover_row = None
        if previous and previous.isdigit():
            self._refresh_row(int(previous))

    def _on_tree_select(self, _event) -> None:
        self._refresh_count()

    def _on_space(self, _event=None) -> str:
        for row in self.tree.selection():
            index = int(row)
            if index in self.picked:
                self.picked.discard(index)
            else:
                self.picked.add(index)
            self._refresh_row(index)
        self._refresh_count()
        self._update_action_state()
        return "break"

    def _on_ctrl_a(self, _event=None) -> str:
        self.sel("all")
        return "break"

    def _on_copy_ids(self, _event=None) -> str:
        if self.picked:
            ids = [self.models[i].id for i in sorted(self.picked)]
        else:
            selection = sorted(int(row) for row in self.tree.selection())
            ids = [self.models[i].id for i in selection]
        if not ids:
            self.logln("没有可复制的模型 ID", "err")
            return "break"
        self.clipboard_clear()
        self.clipboard_append("\n".join(ids))
        self.logln(f"已复制 {len(ids)} 个模型 ID 到剪贴板", "ok")
        return "break"

    def sel(self, kind: str) -> None:
        visible = self.visible
        if kind == "all":
            self.picked.update(visible)
        elif kind == "none":
            self.picked.difference_update(visible)
        elif kind == "inv":
            for index in visible:
                if index in self.picked:
                    self.picked.discard(index)
                else:
                    self.picked.add(index)
        elif kind == "gw":
            for index in visible:
                model_id = self.models[index].id.lower()
                if "claude" in model_id or "anthropic" in model_id:
                    self.picked.add(index)
                else:
                    self.picked.discard(index)
        self.render()
        self._update_action_state()

    # ---------- 写入目标 ----------

    def _current_provider_id(self) -> str | None:
        index = self.provider.current()
        if 0 <= index < len(self.provider_ids):
            return self.provider_ids[index]
        return None

    def _provider_label(self) -> str:
        index = self.provider.current()
        if 0 <= index < len(self.provider_ids):
            return self.provider.get().split("（")[0]
        return "（未选择）"

    def sync_mode(self, select_provider: str | None = None) -> None:
        mode, app = self.mode.get(), self.app.get()
        if mode == "fanout" and app == "opencode":
            self.app.set("claude")
            app = "claude"
            self.logln("OpenCode 卡自带模型列表，「每个模型一张卡」模式不支持，已切换为 claude", "err")
        list_mode = mode == "list"
        self._set_enabled(self.opt_replace, list_mode and app == "claude")
        self._set_enabled(self.opt_disc, list_mode and app == "claude")
        self._set_enabled(self.opt_merge, list_mode and app in ("opencode", "codex"))
        self._set_enabled(self.opt_roles, mode == "fanout")
        self._set_enabled(self.ctx_entry, list_mode and app in ("opencode", "codex"))
        self._set_enabled(self.out_entry, list_mode and app == "opencode")
        self.max_btn.set_enabled(list_mode and app in ("opencode", "codex"))
        self._set_enabled(self.prefix, mode == "fanout")
        self._validate_params()
        self.load_providers(select_provider)
        self._set_status(self._cc_running)

    def _set_enabled(self, widget: Any, enabled: bool) -> None:
        widget.configure(state="normal" if enabled else "disabled")

    def load_providers(self, select_id: str | None = None) -> None:
        app = self.app.get()
        previous = self._current_provider_id()

        def job() -> list[dict]:
            try:
                return storage.list_providers(app)
            except Exception as exc:
                self.tasks.post_log(f"读取供应商卡失败：{exc}")
                return []

        def done(rows: list[dict]) -> None:
            self.provider_ids = [row["id"] for row in rows]
            self.provider.configure(values=[f"{row['name']}（{row['id']}）" for row in rows])
            target = select_id or previous
            if target in self.provider_ids:
                self.provider.current(self.provider_ids.index(target))
            elif self.provider_ids:
                self.provider.current(0)
            else:
                self.provider.set("")
            self._update_action_state()

        self.tasks.submit(job, done)

    def _validate_params(self) -> None:
        mode, app = self.mode.get(), self.app.get()
        ctx_active = mode == "list" and app in ("opencode", "codex")
        out_active = mode == "list" and app == "opencode"

        self._ctx_ok, self._out_ok = True, True
        self.ctx_entry.configure(style="TEntry")
        self.out_entry.configure(style="TEntry")
        self._set_error(self.ctx_err, "")
        self._set_error(self.out_err, "")

        if ctx_active:
            try:
                parse_tokens(self.ctx_var.get(), field="上下文长度")
            except ValueError as exc:
                self._ctx_ok = False
                self.ctx_entry.configure(style="Error.TEntry")
                self._set_error(self.ctx_err, str(exc))
        if out_active:
            try:
                parse_tokens(self.out_var.get(), field="最大输出")
            except ValueError as exc:
                self._out_ok = False
                self.out_entry.configure(style="Error.TEntry")
                self._set_error(self.out_err, str(exc))
        self._update_action_state()

    def _fill_max_ctx(self) -> None:
        known = [int(getattr(m, "context", 0) or 0) for m in self.models]
        known = [n for n in known if n > 0]
        if not known:
            messagebox.showinfo("上下文", "接口没有返回任何上下文长度，已填入默认值，可手动修改。", parent=self)
            self.ctx_var.set(str(DEFAULT_CONTEXT))
            return
        top = max(known)
        self.ctx_var.set(str(top))
        self.logln(f"已取接口返回的最大上下文：{top}（{fmt_ctx(top)}）")

    def _action_reason(self) -> str:
        if self._busy:
            return "正在处理，请稍候"
        if not self.picked:
            return "先勾选要写入的模型"
        mode, app = self.mode.get(), self.app.get()
        provider = self._current_provider_id()
        if mode == "fanout" and not provider:
            return "先选择模板卡，或点「新建」创建一张"
        if mode == "list" and app in ("claude", "opencode") and not provider:
            return "先选择目标供应商卡，或点「新建」创建一张"
        if self._cc_running and not (mode == "list" and app == "codex"):
            return "请先完全退出 CC Switch（含托盘图标）"
        if not self._ctx_ok or not self._out_ok:
            return "请修正「参数」里的输入"
        return ""

    def _update_action_state(self) -> None:
        if not hasattr(self, "apply_btn"):
            return
        reason = self._action_reason()
        self.reason.configure(text=reason)
        self.apply_btn.set_enabled(not reason)
        self.preview_btn.set_enabled(bool(self.picked) and not self._busy)
        self.undo_btn.set_enabled(bool(self.last_backups) and not self._busy and not self._cc_running)
        self.new_btn.set_enabled(not self._busy)
        self.del_btn.set_enabled(not self._busy)
        self.fetch_btn.set_enabled(not self._busy and not self._fetching)

    def chosen(self) -> list[Model]:
        return [self.models[i] for i in sorted(self.picked)]

    def payload(self) -> ApplyRequest:
        mode = cast(Mode, self.mode.get())
        app = cast(AppType, self.app.get())
        ctx_active = mode == "list" and app in ("opencode", "codex")
        out_active = mode == "list" and app == "opencode"
        return ApplyRequest(
            models=tuple(self.chosen()),
            mode=mode,
            app=app,
            provider_id=self._current_provider_id(),
            replace_builtin=self.replace.get(),
            gateway_discovery=self.disc.get(),
            merge=self.merge.get(),
            fill_roles=self.roles.get(),
            name_prefix=self.prefix_var.get().strip(),
            context=parse_tokens(self.ctx_var.get(), field="上下文长度") if ctx_active else DEFAULT_CONTEXT,
            output=parse_tokens(self.out_var.get(), field="最大输出") if out_active else DEFAULT_OUTPUT,
        )

    # ---------- 预览与写入 ----------

    def do_preview(self) -> None:
        if not self.picked:
            messagebox.showwarning("未选择", "请先勾选模型", parent=self)
            return
        if not self._ctx_ok or not self._out_ok:
            messagebox.showwarning("参数有误", "请先修正「参数」里的输入", parent=self)
            return
        request = self.payload()
        self.tasks.submit(
            lambda: preview_summary(request),
            partial(dialogs.show_preview, self),
        )

    def _copy_text(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.logln("已复制到剪贴板", "ok")

    def _confirm_text(self, request: ApplyRequest) -> str:
        mode_name = "一张卡 + 模型列表" if request.mode == "list" else "每个模型一张卡"
        lines = [f"应用：{request.app}", f"模式：{mode_name}"]
        if request.mode == "list" and request.app == "codex" and not request.provider_id:
            lines.append("目标：只更新 ~/.codex 模型目录（未选择供应商卡）")
        else:
            lines.append(f"目标卡：{self._provider_label()}")
        lines.append(f"模型：{len(request.models)} 个")
        if request.mode == "list" and request.app in ("opencode", "codex"):
            lines.append(f"上下文：{fmt_ctx(request.context)}")
        if request.mode == "list" and request.app == "opencode":
            lines.append(f"最大输出：{fmt_ctx(request.output)}")
        lines.append("")
        lines.append("写入前会自动备份，可用「回滚到备份」还原。")
        return "\n".join(lines)

    def do_apply(self) -> None:
        reason = self._action_reason()
        if reason:
            messagebox.showwarning("还不能写入", reason, parent=self)
            return
        request = self.payload()
        if not messagebox.askyesno("确认写入", self._confirm_text(request), parent=self):
            return
        self._set_busy(True)
        self.apply_btn.set_text("写入中…")

        def done(result: dict) -> None:
            self._set_busy(False)
            self.apply_btn.set_text("写入并备份")
            self._after_apply(result)

        def failed() -> None:
            self._set_busy(False)
            self.apply_btn.set_text("写入并备份")

        self.tasks.submit(lambda: apply_request(request), done, failed)

    def _after_apply(self, result: dict) -> None:
        self.logln("写入成功：" + result.get("summary", ""), "ok")
        backups: list[tuple[str, str]] = []
        if result.get("dbBackup"):
            backups.append((str(result["dbBackup"]), "db"))
        if result.get("catalogBackup"):
            backups.append((str(result["catalogBackup"]), "catalog"))
        if not backups and result.get("backup"):
            target = "catalog" if result.get("mode") == "codex" else "db"
            backups.append((str(result["backup"]), target))
        if backups:
            self.last_backups = backups
            labels = [backup_label(path) for path, _t in backups]
            self.backup_lbl.configure(text="上次备份：" + "；".join(labels))
        self._update_action_state()
        self._refresh_status()

    def _open_backup_dir(self) -> None:
        if not self.last_backups:
            return
        folder = Path(self.last_backups[0][0]).parent
        os.startfile(str(folder))

    def do_rollback(self) -> None:
        if not self.last_backups:
            return
        if self._cc_running:
            messagebox.showwarning("回滚", "请先完全退出 CC Switch 再回滚", parent=self)
            return
        if not messagebox.askyesno("回滚", "回滚到上一次写入前的备份？\n当前状态会先另存一份备份。", parent=self):
            return
        backups = list(self.last_backups)

        def job() -> list[dict]:
            return [storage.rollback(path, target) for path, target in backups]

        def done(result: list[dict]) -> None:
            message = "已回滚：" + "；".join(item["restored"] for item in result)
            if any(item.get("backup") for item in result):
                message += "；回滚前状态已另存备份"
            self.logln(message, "ok")
            self.last_backups = []
            self.backup_lbl.configure(text="")
            self._update_action_state()

        self.tasks.submit(job, done)

    # ---------- 对话框 ----------

    def _dialog(self, title: str, width: int, height: int) -> tuple[tk.Toplevel, tk.Frame]:
        self._prune_registry()
        win = tk.Toplevel(self)
        win.title(title)
        win.configure(bg=self.pal["bg"])
        win.transient(self)
        win.resizable(False, False)
        outer = self._frame(win, "bg")
        outer.pack(fill="both", expand=True, padx=PAGE_PAD, pady=PAGE_PAD)
        self._center(win, width, height)
        win.grab_set()
        win.bind("<Escape>", lambda _e: win.destroy())
        return win, outer

    def _center(self, win: tk.Toplevel, width: int, height: int) -> None:
        win.update_idletasks()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        x = max(0, min(x, self.winfo_screenwidth() - width - 8))
        y = max(0, min(y, self.winfo_screenheight() - height - 40))
        win.geometry(f"{width}x{height}+{x}+{y}")

    def _on_close(self) -> None:
        self._prefs.theme = self._theme_mode
        self._prefs.geometry = self.geometry()
        self._prefs.save(self._config_path)
        self.destroy()


def main() -> None:
    enable_dpi_awareness()
    App().mainloop()


if __name__ == "__main__":
    main()
