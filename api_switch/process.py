"""检测 CC Switch 桌面进程是否正在运行。"""

from __future__ import annotations

import subprocess
import sys
from typing import Any

PROCESS_NAMES = ["CC Switch.exe", "cc-switch.exe", "CC-Switch.exe", "cc-switch"]


def _run_hidden(command: list[str], timeout: float = 10.0) -> str:
    options: dict[str, Any] = {}
    if sys.platform.startswith("win"):
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        options["startupinfo"] = info
        options["creationflags"] = 0x08000000
    result = subprocess.run(
        command,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **options,
    )
    return result.stdout or ""


def cc_switch_running() -> bool:
    try:
        if sys.platform.startswith("win"):
            output = _run_hidden(["tasklist"]).lower()
            return any(name.lower() in output for name in PROCESS_NAMES)
        return bool(_run_hidden(["pgrep", "-f", "cc-switch"]).strip())
    except Exception:
        return False
