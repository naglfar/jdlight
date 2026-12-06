"""Persistent settings (JSON in the XDG config directory)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "jdlite"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "jdlite"


def _default_download_dir() -> str:
    for candidate in ("~/Downloads", "~/Download"):
        path = os.path.expanduser(candidate)
        if os.path.isdir(path):
            return path
    return os.path.expanduser("~")


@dataclass
class Settings:
    download_dir: str = ""
    max_parallel: int = 3
    chunks: int = 2
    speed_limit_kib: int = 0
    autostart: bool = True
    clipboard_monitor: bool = False
    linkcheck_threads: int = 4

    def __post_init__(self) -> None:
        if not self.download_dir:
            self.download_dir = _default_download_dir()

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or config_dir() / "settings.json"
        if not path.exists():
            return cls()
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self, path: Path | None = None) -> None:
        path = path or config_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)
