"""studio_core 私有样板 helper 的唯一实现源（合同 C-T6-SCOPE@1）。

收拢判据：副本与这里的实现逐字符等价才改指本模块；行为有差异的副本保留在
各模块（asset_list._now_iso 的 strftime 口径、asset_media._now_iso 的显式 UTC
锚定、continuity_ledger._read_text 不吞编码错误、_sha 两种摘要口径等）。
本模块只依赖标准库，是无回边的叶子。
"""

from __future__ import annotations

import datetime
import json
from typing import Any


def now_iso() -> str:
    """本地时区 ISO 秒级时间戳。"""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def canonical_json(obj: Any) -> str:
    """紧凑 canonical JSON：键排序、无空白分隔、保留非 ASCII（摘要/比对专用口径）。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))