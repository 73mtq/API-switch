"""ttk 控件的配色与字体样式。"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


def configure_styles(
    root: tk.Misc,
    pal: dict[str, str],
    *,
    title_font: tkfont.Font,
    head_font: tkfont.Font,
    body_font: tkfont.Font,
    small_font: tkfont.Font,
) -> None:
    """按当前配色配置 ttk 样式；切换主题时重新调用即可。"""
    p = pal
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except tk.TclError:
        pass

    root.option_add("*TCombobox*Listbox.background", p["card"])
    root.option_add("*TCombobox*Listbox.foreground", p["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["accent_text"])
    root.option_add("*TCombobox*Listbox.font", body_font)

    s.configure(
        ".", background=p["card"], foreground=p["text"], fieldbackground=p["card"],
        bordercolor=p["control_border"], lightcolor=p["card"], darkcolor=p["card"],
        troughcolor=p["bg"],
    )
    s.configure("TFrame", background=p["card"])
    s.configure("TLabel", background=p["card"], foreground=p["text"], font=body_font)
    s.configure("Title.TLabel", font=title_font, foreground=p["text"])
    s.configure("Sub.TLabel", font=small_font, foreground=p["text2"])
    s.configure("CardTitle.TLabel", font=head_font, foreground=p["text"])
    s.configure("Section.TLabel", font=small_font, foreground=p["text2"])
    s.configure("Form.TLabel", font=small_font, foreground=p["text2"])
    s.configure("Hint.TLabel", font=small_font, foreground=p["text3"])
    s.configure("Chip.TLabel", font=small_font, foreground=p["text2"])
    s.configure("Error.TLabel", font=small_font, foreground=p["danger"])
    s.configure("Success.TLabel", font=small_font, foreground=p["success"])

    s.configure(
        "TEntry", fieldbackground=p["card"], foreground=p["text"],
        bordercolor=p["control_border"], lightcolor=p["control_border"],
        darkcolor=p["control_border"], borderwidth=1, relief="flat",
        padding=(8, 5), insertcolor=p["text"],
    )
    s.map(
        "TEntry",
        bordercolor=[("focus", p["accent"]), ("disabled", p["disabled_border"])],
        lightcolor=[("focus", p["accent"]), ("disabled", p["disabled_border"])],
        darkcolor=[("focus", p["accent"]), ("disabled", p["disabled_border"])],
        fieldbackground=[("disabled", p["disabled_bg"])],
        foreground=[("disabled", p["disabled_text"])],
    )
    s.configure(
        "Error.TEntry", fieldbackground=p["card"], foreground=p["text"],
        bordercolor=p["danger"], lightcolor=p["danger"], darkcolor=p["danger"],
        borderwidth=1, relief="flat", padding=(8, 5), insertcolor=p["text"],
    )
    s.map(
        "Error.TEntry",
        bordercolor=[("focus", p["danger"])],
        lightcolor=[("focus", p["danger"])],
        darkcolor=[("focus", p["danger"])],
    )

    s.configure(
        "TCombobox", fieldbackground=p["card"], background=p["card"], foreground=p["text"],
        bordercolor=p["control_border"], lightcolor=p["control_border"],
        darkcolor=p["control_border"], arrowcolor=p["text2"], padding=(8, 5),
    )
    s.map(
        "TCombobox",
        bordercolor=[("focus", p["accent"]), ("disabled", p["disabled_border"])],
        lightcolor=[("focus", p["accent"]), ("disabled", p["disabled_border"])],
        darkcolor=[("focus", p["accent"]), ("disabled", p["disabled_border"])],
        fieldbackground=[("disabled", p["disabled_bg"])],
        foreground=[("disabled", p["disabled_text"])],
        arrowcolor=[("disabled", p["disabled_text"])],
    )

    for name in ("TCheckbutton", "TRadiobutton"):
        s.configure(
            name, background=p["card"], foreground=p["text"], font=small_font,
            indicatorbackground=p["card"], indicatorforeground=p["accent_text"],
            upperbordercolor=p["control_border"], lowerbordercolor=p["control_border"],
            focuscolor=p["accent"], focusthickness=1, padding=(2, 4),
        )
        s.map(
            name,
            background=[("active", p["card"])],
            foreground=[("disabled", p["disabled_text"])],
            indicatorbackground=[
                ("pressed", p["accent_press"]),
                ("!disabled", "alternate", p["accent"]),
                ("disabled", "alternate", p["disabled_border"]),
                ("disabled", p["disabled_bg"]),
            ],
            upperbordercolor=[("disabled", p["disabled_border"])],
            lowerbordercolor=[("disabled", p["disabled_border"])],
        )

    s.configure(
        "Treeview", background=p["card"], fieldbackground=p["card"],
        foreground=p["text"], borderwidth=0, relief="flat",
        rowheight=34, font=body_font,
    )
    s.map("Treeview", background=[("selected", p["select"])], foreground=[("selected", p["text"])])
    s.configure(
        "Treeview.Heading", background=p["subtle"], foreground=p["text2"],
        font=small_font, relief="flat", padding=(8, 6), borderwidth=0,
        lightcolor=p["subtle"], darkcolor=p["subtle"], bordercolor=p["divider"],
    )
    s.map(
        "Treeview.Heading",
        background=[("active", p["hover"])],
        lightcolor=[("active", p["hover"])],
        darkcolor=[("active", p["hover"])],
    )

    s.configure(
        "TScrollbar", background=p["scroll"], troughcolor=p["card"], bordercolor=p["card"],
        lightcolor=p["card"], darkcolor=p["card"], arrowcolor=p["text2"],
        relief="flat", borderwidth=0, arrowsize=11, width=12,
    )
    s.map("TScrollbar", background=[("active", p["scroll_hover"])])
    s.configure(
        "TProgressbar", background=p["accent"], troughcolor=p["divider"],
        bordercolor=p["divider"], lightcolor=p["accent"], darkcolor=p["accent"],
        thickness=3,
    )
