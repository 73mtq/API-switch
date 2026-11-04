"""变更预览、新建卡与删除卡对话框。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

from .. import actions, storage
from ..formatting import backup_label
from .theme import PAGE_PAD, SPACE

if TYPE_CHECKING:
    from .app import App


def show_preview(app: App, text: str) -> None:
    win, outer = app._dialog("变更预览", 720, 580)
    body = app._frame(outer, "card")
    body.pack(fill="both", expand=True)

    view = tk.Text(
        body, relief="flat", wrap="word", font=app.f_small, padx=10, pady=8,
        highlightthickness=1, highlightbackground=app.pal["border"],
        bg=app.pal["card"], fg=app.pal["text"], insertbackground=app.pal["accent"],
    )
    app._watch(view, highlightbackground="border", bg="card", fg="text")
    scroll = ttk.Scrollbar(body, orient="vertical", command=view.yview)
    view.configure(yscrollcommand=scroll.set)
    view.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    view.insert("end", text)
    view.configure(state="disabled")

    bar = app._frame(outer, "card")
    bar.pack(fill="x", pady=(SPACE["md"], 0))
    app._button(bar, "关闭", win.destroy, kind="secondary", height=30).pack(side="right")
    app._button(
        bar, "复制内容", lambda: app._copy_text(text), kind="subtle", height=30
    ).pack(side="right", padx=(0, SPACE["sm"]))

    def apply_now() -> None:
        win.destroy()
        app.do_apply()

    app._button(bar, "写入并备份", apply_now, kind="primary", height=30).pack(
        side="right", padx=(0, SPACE["sm"])
    )


def show_new_card_dialog(app: App) -> None:
    win, outer = app._dialog("新建供应商卡", 520, 430)
    card = app._card(outer)
    card.pack(fill="both", expand=True)
    head = app._frame(card.body, "card")
    head.pack(fill="x", padx=PAGE_PAD, pady=(12, 2))
    ttk.Label(head, text="新建供应商卡", style="CardTitle.TLabel").pack(side="left")

    body = app._frame(card.body, "card")
    body.pack(fill="both", expand=True, padx=PAGE_PAD, pady=(6, 14))
    body.columnconfigure(1, weight=1)

    app_var = tk.StringVar(value=app.app.get() if app.app.get() != "opencode" else "claude")
    name_var = tk.StringVar()
    url_var = tk.StringVar(value=app.base_var.get().strip())
    key_var = tk.StringVar(value=app.key_var.get())
    model_var = tk.StringVar()

    ttk.Label(body, text="应用", style="Form.TLabel").grid(row=0, column=0, sticky="w", pady=(6, 0))
    ttk.Combobox(
        body,
        width=14,
        state="readonly",
        textvariable=app_var,
        values=["claude", "codex", "opencode"],
    ).grid(row=0, column=1, sticky="w", pady=(6, 0))
    ttk.Label(body, text="名称", style="Form.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 0))
    ttk.Entry(body, textvariable=name_var).grid(row=1, column=1, sticky="ew", pady=(8, 0))
    ttk.Label(body, text="端点", style="Form.TLabel").grid(row=2, column=0, sticky="w", pady=(8, 0))
    ttk.Entry(body, textvariable=url_var).grid(row=2, column=1, sticky="ew", pady=(8, 0))
    ttk.Label(body, text="Key", style="Form.TLabel").grid(row=3, column=0, sticky="w", pady=(8, 0))
    ttk.Entry(body, textvariable=key_var, show="•").grid(row=3, column=1, sticky="ew", pady=(8, 0))
    ttk.Label(body, text="默认模型", style="Form.TLabel").grid(
        row=4, column=0, sticky="w", pady=(8, 0)
    )
    ttk.Entry(body, textvariable=model_var).grid(row=4, column=1, sticky="ew", pady=(8, 0))
    ttk.Label(
        body, text="留空则先建卡，再回到主界面用模型列表写入", style="Hint.TLabel"
    ).grid(row=5, column=1, sticky="w", pady=(6, 0))
    error = ttk.Label(body, text="", style="Error.TLabel")
    error.grid(row=6, column=1, sticky="w", pady=(6, 0))
    app._set_error(error, "")

    bar = app._frame(body, "card")
    bar.grid(row=7, column=0, columnspan=2, sticky="e", pady=(16, 0))
    app._button(bar, "取消", win.destroy, kind="secondary", height=30).pack(side="right")
    create_btn = app._button(bar, "创建", None, kind="primary", height=30)
    create_btn.pack(side="right", padx=(0, SPACE["sm"]))

    def submit() -> None:
        name = name_var.get().strip()
        url = url_var.get().strip()
        if not name:
            app._set_error(error, "请填写卡片名称")
            return
        if not url:
            app._set_error(error, "请填写端点地址")
            return
        app._set_error(error, "")
        create_btn.set_enabled(False)

        def job() -> dict:
            result = actions.create_provider(
                app_var.get(),
                name,
                url,
                key_var.get().strip(),
                model=model_var.get().strip(),
            )
            result["summary"] = f"已新建 {result['app']} 卡「{result['name']}」"
            return result

        def done(result: dict) -> None:
            app.logln("新建成功：" + result["summary"], "ok")
            if result.get("backup"):
                app.last_backups = [(str(result["backup"]), "db")]
                app.backup_lbl.configure(text="上次备份：" + backup_label(result["backup"]))
            app.app.set(result["app"])
            app.sync_mode(select_provider=result["id"])
            win.destroy()
            app._update_action_state()

        def failed() -> None:
            create_btn.set_enabled(True)

        app.tasks.submit(job, done, failed)

    create_btn.command = submit


def show_delete_cards_dialog(app: App) -> None:
    app_type = app.app.get()
    try:
        rows = storage.list_providers(app_type)
    except Exception as exc:
        messagebox.showwarning("读取失败", f"读取供应商卡失败：{exc}", parent=app)
        return

    win, outer = app._dialog(f"删除 {app_type} 卡", 560, 480)
    card = app._card(outer, expand=True)
    card.pack(fill="both", expand=True)
    head = app._frame(card.body, "card")
    head.pack(fill="x", padx=PAGE_PAD, pady=(12, 2))
    ttk.Label(head, text=f"删除 {app_type} 卡", style="CardTitle.TLabel").pack(side="left")
    ttk.Label(head, text="可多选", style="Hint.TLabel").pack(side="left", padx=(10, 0))

    body = app._frame(card.body, "card")
    body.pack(fill="both", expand=True, padx=PAGE_PAD, pady=(6, 14))

    query = tk.StringVar()
    search = ttk.Entry(body, textvariable=query)
    search.pack(fill="x")
    app._attach_placeholder(search, query, "搜索名称或 ID")

    holder = app._frame(body, "card", highlightthickness=1, highlightbackground=app.pal["border"])
    app._watch(holder, highlightbackground="border")
    holder.pack(fill="both", expand=True, pady=(SPACE["sm"], 0))
    tree = ttk.Treeview(
        holder, columns=("name", "id", "current"), show="headings", selectmode="extended"
    )
    tree.heading("name", text="名称")
    tree.heading("id", text="ID")
    tree.heading("current", text="状态")
    tree.column("name", width=180)
    tree.column("id", width=260)
    tree.column("current", width=80, anchor="center", stretch=False)
    scroll = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")

    force = tk.BooleanVar(value=False)
    ttk.Checkbutton(body, text="强制删除（含正在使用的卡）", variable=force).pack(
        anchor="w", pady=(SPACE["sm"], 0)
    )
    error = ttk.Label(body, text="", style="Error.TLabel")
    error.pack(anchor="w", pady=(SPACE["xs"], 0))
    app._set_error(error, "")

    bar = app._frame(body, "card")
    bar.pack(fill="x", pady=(SPACE["md"], 0))
    app._button(bar, "取消", win.destroy, kind="secondary", height=30).pack(side="right")
    delete_btn = app._button(bar, "删除选中的卡", None, kind="danger", height=30)
    delete_btn.pack(side="right", padx=(0, SPACE["sm"]))
    delete_btn.set_enabled(False)

    def refresh_tree(*_args) -> None:
        keyword = query.get().strip().lower()
        tree.delete(*tree.get_children())
        for index, row in enumerate(rows):
            if (
                keyword
                and keyword not in row["name"].lower()
                and keyword not in str(row["id"]).lower()
            ):
                continue
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    row["name"],
                    row["id"],
                    "当前使用" if int(row["is_current"] or 0) else "",
                ),
            )
        update_state()

    def selected_rows() -> list[dict]:
        return [rows[int(iid)] for iid in tree.selection()]

    def update_state(*_args) -> None:
        picked = selected_rows()
        blocked = [row for row in picked if int(row["is_current"] or 0) and not force.get()]
        if blocked:
            app._set_error(error, "选中的卡正在使用，需要勾选「强制删除」")
        else:
            app._set_error(error, "")
        delete_btn.set_text(f"删除 {len(picked)} 张卡" if picked else "删除选中的卡")
        delete_btn.set_enabled(bool(picked) and not blocked)

    def submit() -> None:
        picked = selected_rows()
        if not picked:
            return
        ids = [str(row["id"]) for row in picked]
        delete_btn.set_enabled(False)
        delete_btn.set_text("删除中…")

        def job() -> dict:
            result = actions.delete_providers(app_type, ids, force=force.get())
            result["summary"] = f"已删除 {result['deleted']} 张卡：" + "、".join(result["names"])
            return result

        def done(result: dict) -> None:
            app.logln(result["summary"], "ok")
            if result.get("backup"):
                app.last_backups = [(str(result["backup"]), "db")]
                app.backup_lbl.configure(text="上次备份：" + backup_label(result["backup"]))
            app.load_providers()
            win.destroy()

        def failed() -> None:
            update_state()

        app.tasks.submit(job, done, failed)

    query.trace_add("write", refresh_tree)
    tree.bind("<<TreeviewSelect>>", update_state)
    force.trace_add("write", update_state)
    delete_btn.command = submit
    refresh_tree()
