#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：判据由 build_assets.py --self-test 覆盖
"""派生图纪律的唯一写法：派生句 + 「接口没有 seed 参数」这条事实。

为什么单独一层：
  `prompt_rules` 是个两千行的提示词枢纽，顶层要拉起 check_h3 / quality_score /
  video_model / chapter_plan 等 10 个模块。而 `build_assets` / `cast_lock` / `ledger`
  只为了「用母图垫图重出」这一句话，就要把整个枢纽连同它的依赖一起 import 进来。
  这句话本身不依赖任何业务模块，因此下沉成叶子；`prompt_rules` 仍原样 re-export，
  既有调用点、文档与自检都不用改。

为什么这句话必须进代码：
  它原来在 `cast_lock.render_state`、`build_assets._stub_*`、`ledger` 的模板里各写一遍，
  其中两份还在承诺「同 seed」——文档抄哪份取决于作者当时打开了哪个文件。
"""

from __future__ import annotations

NO_SEED_FACT = "没有 seed 参数"          # 生图与 H3 视频请求体里都查不到这个字段
DERIVED_BASE_WORD = {"character": "母图", "scene": "母版", "prop": "原图", "upgrade": "主图"}


def derive_clause(base: str, kind: str = "character") -> str:
    """→ 「用 <base> 的<母图/母版/原图/主图>作参考图垫图重出（接口没有 seed 参数）」。

    `base` 是图号（`CHR-001` / `SCN-003`）或「主图」这类称呼；调用方只补各自的不变集条款。
    """
    if kind not in DERIVED_BASE_WORD:
        raise ValueError("未知派生类别：%r（只支持 %s）"
                         % (kind, "/".join(sorted(DERIVED_BASE_WORD))))
    if not str(base or "").strip():
        raise ValueError("派生图必须点名垫哪一张（图号或主图称呼），空着的纪律不可执行")
    return "用 %s 的**%s作参考图垫图**重出（接口%s）" % (base, DERIVED_BASE_WORD[kind],
                                                   NO_SEED_FACT)
