"""集中注册数据源。只加载本次选中的实现，不自动切换或回退。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..models import Source


def _online(config):
    from .bilibili import BilibiliSource
    online = BilibiliSource(config)
    if config.get("aggregate_path"):
        from .combined import CombinedSource
        return CombinedSource(online, config["aggregate_path"])
    return online


def _file(path):
    from .local import LocalSource
    return LocalSource(path)


@dataclass(frozen=True)
class SourceSpec:
    create: Callable[[dict | str], Source]
    preview: bool = False
    notice: str = ""


SOURCES = {
    "bilibili": SourceSpec(_online),
    "json": SourceSpec(_file, preview=True, notice="本地导入，仅统计文件声明的覆盖范围。"),
}


def select_source(import_path):
    return SOURCES["json" if import_path is not None else "bilibili"]
