# -*- coding: utf-8 -*-
"""studio_core — 单核短剧制作确定性领域内核、编译器与规则校验包。

本包收口原散落在 `scripts/` 与 `server/core/` 的确定性域规则、分镜/参考槽编译、
资产注册解析、门禁核验与多平台导出实现；FastAPI (`server/`) 与异步 Worker
(`server.worker`) 共同 import 本包。产品入口只有 Web，不再有 CLI 壳；
模块级命令行入口守卫已清零，八道门禁只暴露可复用的纯函数。
"""

from __future__ import annotations

__all__ = [
    "asset_wiring",
    "contracts",
    "shot_planner",
]
