"""后台任务与线程到 Tk 主线程的消息泵。"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import messagebox
from typing import Any

POLL_MS = 120


@dataclass(frozen=True)
class _LogMessage:
    message: str


@dataclass(frozen=True)
class _ErrorMessage:
    message: str
    callback: Callable[[], None] | None


@dataclass(frozen=True)
class _DoneMessage:
    result: Any
    callback: Callable[[Any], None] | None


class BackgroundTasks:
    """在后台线程执行耗时操作，回调统一回到 Tk 主线程。"""

    def __init__(self, root: tk.Misc, *, on_log: Callable[[str, str], None]) -> None:
        self._root = root
        self._on_log = on_log
        self._queue: queue.Queue[object] = queue.Queue()

    def start(self, delay_ms: int = POLL_MS) -> None:
        self._root.after(delay_ms, self._drain)

    def submit(
        self,
        work: Callable[[], Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[], None] | None = None,
    ) -> None:
        def target() -> None:
            try:
                result = work()
            except Exception as exc:
                self._queue.put(_ErrorMessage(str(exc), on_error))
            else:
                self._queue.put(_DoneMessage(result, on_done))

        threading.Thread(target=target, daemon=True).start()

    def post_log(self, message: str) -> None:
        self._queue.put(_LogMessage(message))

    def _drain(self) -> None:
        while True:
            try:
                message = self._queue.get_nowait()
            except queue.Empty:
                break
            self._handle(message)
        self._root.after(POLL_MS, self._drain)

    def _handle(self, message: object) -> None:
        if isinstance(message, _LogMessage):
            self._on_log(message.message, "info")
        elif isinstance(message, _ErrorMessage):
            self._on_log("错误：" + message.message, "err")
            messagebox.showerror("出错", message.message, parent=self._root)
            if message.callback:
                message.callback()
        elif isinstance(message, _DoneMessage):
            if message.callback:
                message.callback(message.result)
            else:
                self._on_log(str(message.result), "info")
