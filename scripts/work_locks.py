#!/usr/bin/env python3
"""work_locks.py — 六把锁的唯一取值与判定

`pipeline_spec`（manifest / 前端锁面板）与 `drama_core`（preflight 门）共用本模块：
锁的状态只有一个算法，谁都不能在自己的门里另判一遍。
"""

import json
import os
import re

import style_cards


# 六把锁：任一项 required 且未定，preflight/contract 必须报 FAIL。
LOCKS = (
    {"key": "track", "label": "赛道", "required": True, "fixed": "红果横屏 16:9",
     "ask": "本仓固定，无需询问"},
    {"key": "aspect", "label": "画幅", "required": True, "fixed": "16:9",
     "ask": "本仓固定，无需询问"},
    {"key": "style_base", "label": "影像基底", "required": True,
     "choices": ["3D CG", "2D 手绘（厚涂）", "水墨二维", "真人实拍",
                 "2D 手绘（赛璐璐）"],
     "ask": "先定基底，再按唯一映射拿卡"},
    {"key": "style_card", "label": "画风卡", "required": True,
     "choices": ["K01–K05 之一 + 参数组 P01–P14"],
     "ask": "写成「K0x 原型名（参数组 Pxx）」；基底与卡不配对直接 FAIL"},
    {"key": "seam", "label": "段缝策略", "required": True,
     "choices": ["末帧回流", "硬切", "叠化"],
     "ask": "末帧回流 / 硬切 / 叠化（叠化需 --allow-dissolve），选一个"},
    {"key": "style_lock", "label": "画风锁", "required": True,
     "choices": ["03-画风锁.md 的 STYLE 块非空"],
     "ask": "STYLE 块还是「待填」时不许编译提示词"},
)

def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _meta(project):
    path = os.path.join(project, "drama_meta.json")
    if not os.path.isfile(path):
        return {}
    try:
        data = json.loads(_read(path))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _field(text, label):
    m = re.search(
        r"(?m)^\s*(?:[-*]\s*)?%s\s*[:：]\s*(.+?)\s*$" % re.escape(label), text)
    return m.group(1).strip() if m else ""


def _is_todo(value):
    return not value or re.search(r"待定|待填|未定|TODO|TBD", value) is not None


def style_lock_state(project):
    path = os.path.join(project, "03-画风锁.md")
    if not os.path.isfile(path):
        return {"base": "", "card": "", "style_block": "", "asset_sentence": "",
                "ok": False}
    text = _read(path)
    base = _field(text, "影像基底")
    card = _field(text, "画风卡")
    m = re.search(r"##\s*STYLE 块.*?```(.*?)```", text, re.S)
    block = (m.group(1).strip() if m else "")
    ma = re.search(r"##\s*资产图画风句[^\n]*\n+```(.*?)```", text, re.S)
    asset = (ma.group(1).strip() if ma else "")
    return {
        "base": base,
        "card": card,
        "style_block": block,
        "asset_sentence": asset,
        "ok": (not _is_todo(base) and not _is_todo(card)
               and not _is_todo(block) and not _is_todo(asset)),
    }


def lock_values(project=None):
    """返回六把锁的当前取值与状态：ok / unset / invalid。"""
    if not project:
        return [dict(item, value="", status="unset", reason="未指定项目")
                for item in LOCKS]
    meta = _meta(project)
    style = style_lock_state(project)
    values = {
        "track": ("红果横屏 16:9", "ok", ""),
        "aspect": ("16:9", "ok", ""),
        "style_base": (style["base"], "", ""),
        "style_card": (style["card"], "", ""),
        "seam": (str(meta.get("seam_strategy") or ""), "", ""),
        "style_lock": (style["style_block"], "ok" if style["ok"] else "unset", ""),
    }
    model = style_cards.style_model()
    base, base_status, base_reason = values["style_base"]
    if base_status != "ok":
        if _is_todo(base):
            base_status, base_reason = "unset", "影像基底未定"
        elif base not in model["base_to_card"]:
            base_status, base_reason = "invalid", "影像基底不在 5 种原型内"
        else:
            base_status = "ok"
    card, card_status, card_reason = values["style_card"]
    if style["ok"] or not _is_todo(card):
        m = re.match(r"^(K\d{2})", card)
        g = re.search(r"P\d{2}", card)
        if not m or not g:
            card_status, card_reason = "invalid", "画风卡须写成「K0x 原型名（参数组 Pxx）」"
        else:
            expect = model["base_to_card"].get(base)
            if expect and m.group(1) != expect:
                card_status = "invalid"
                card_reason = "基底 %s 只能配 %s" % (base, expect)
            elif not any(x["code"] == g.group(0) and x["card"] == m.group(1)
                         for x in model["groups"]):
                card_status, card_reason = "invalid", "%s 不属于 %s" % (
                    g.group(0), m.group(1))
            else:
                card_status = "ok"
    if base_status != "ok":
        card_status, card_reason = "unset", "先定影像基底"
    elif card_status != "invalid" and _is_todo(card):
        card_status, card_reason = "unset", "画风卡未定"
    for key in ("seam",):
        value = values[key][0]
        values[key] = (value, "ok" if value else "unset",
                       "" if value else "未填写")
    values["style_base"] = (base, base_status, base_reason)
    values["style_card"] = (card, card_status, card_reason)
    out = []
    for item in LOCKS:
        value, status, reason = values[item["key"]]
        if item.get("fixed"):
            value, status, reason = item["fixed"], "ok", ""
        out.append(dict(item, value=value, status=status,
                        reason=reason or ("" if status == "ok" else "未定")))
    return out


def blocking_locks(project=None):
    return [x for x in lock_values(project) if x["required"] and x["status"] != "ok"]




def _selftest():
    import tempfile
    assert len(LOCKS) == 6, "锁清单应是 6 把，实为 %d" % len(LOCKS)
    fixed = {x["key"] for x in LOCKS if x.get("fixed")}
    assert {"track", "aspect"} <= fixed, "赛道与画幅必须固定，不许交给用户选"
    with tempfile.TemporaryDirectory() as td:
        values = {x["key"]: x for x in lock_values(td)}
        assert values["track"]["status"] == "ok" and values["aspect"]["status"] == "ok"
        # 空项目：可变锁一律 unset，且全部进 blocking
        for key in ("style_base", "style_card", "seam",
                    "style_lock"):
            assert values[key]["status"] == "unset", (key, values[key])
        assert {x["key"] for x in blocking_locks(td)} >= {
            "style_base", "style_card", "seam", "style_lock"}
        # 基底与卡不配对 → invalid（不是 unset）：认得出写了，但写错了
        with open(os.path.join(td, "03-画风锁.md"), "w", encoding="utf-8") as f:
            f.write("# 画风锁\n\n影像基底：真人实拍\n\n画风卡：K01 3D 国漫半写实（参数组 P01）\n\n"
                    "## 资产图画风句\n\n```\n纯白无缝背景。\n```\n\n"
                    "## STYLE 块\n\n```\n3D CG stylized.\n```\n")
        values = {x["key"]: x for x in lock_values(td)}
        assert values["style_card"]["status"] == "invalid", values["style_card"]
        assert values["style_base"]["status"] == "ok", values["style_base"]
        with open(os.path.join(td, "drama_meta.json"), "w", encoding="utf-8") as f:
            json.dump({"seam_strategy": "末帧回流"}, f, ensure_ascii=False)
        values = {x["key"]: x for x in lock_values(td)}
        assert values["seam"]["status"] == "ok", values["seam"]
        assert [x["key"] for x in blocking_locks(td)] == ["style_card"], blocking_locks(td)
    print("✓ work_locks.py 自检通过（6 锁 / 固定项不询问 / 未定进 blocking / 错配判 invalid）")
    return 0


def main():
    import argparse
    ap = argparse.ArgumentParser(description="六把锁的唯一取值与判定")
    ap.add_argument("--project", default="", help="读取该项目的锁状态")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return _selftest()
    print(json.dumps(lock_values(a.project or None), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
