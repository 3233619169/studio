#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：指纹库，判据由 gate_engine.py / media_provenance.py --self-test 覆盖
"""内容指纹的唯一实现。

同一件事此前有三套写法：
  · `gate_engine.sha256_text/sha256_file` → 裸 hex；
  · `media_provenance.sha256_bytes/text/file` → 带 `sha256:` 前缀，文件缺失返回 None；
  · `producer._sha256_text` → 带前缀，只算文本。
三套都必须算出同一个摘要，否则「清单里的哈希」和「验收时的哈希」对不上。
本模块只依赖标准库，谁都可以 import。
"""

from __future__ import annotations

import hashlib
import os
from typing import Any, Optional

PREFIX = "sha256:"
CHUNK = 1024 * 1024


def sha256_bytes(data: bytes) -> str:
    """字节摘要（裸 hex，不带前缀）。"""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: Any) -> str:
    """文本摘要（裸 hex）。`None` 与空串同口径，与其他模块的 `str(text or "")` 一致。"""
    return sha256_bytes(str(text or "").encode("utf-8"))


def sha256_file(path: str) -> Optional[str]:
    """文件字节摘要（裸 hex）；文件不存在返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def label(digest: Optional[str]) -> Optional[str]:
    """裸 hex → 带 `sha256:` 前缀的清单写法；None 原样返回。"""
    return PREFIX + digest if digest else None
