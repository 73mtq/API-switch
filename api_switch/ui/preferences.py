"""界面偏好：主题、窗口位置与日志展开状态。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

UI_DIR = Path(
    os.environ.get("CCS_UI_DIR")
    or (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "API-Switch")
)
DEFAULT_CONFIG_PATH = UI_DIR / "ui.json"


@dataclass
class UiPreferences:
    theme: str = "system"
    geometry: str = ""
    log_collapsed: bool = False

    @classmethod
    def load(cls, path: Path) -> UiPreferences:
        """读取失败或内容损坏时退回默认值，避免用户改坏文件后无法启动。"""
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        return cls(
            theme=str(raw.get("theme") or "system"),
            geometry=str(raw.get("geometry") or ""),
            log_collapsed=bool(raw.get("log_collapsed")),
        )

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
