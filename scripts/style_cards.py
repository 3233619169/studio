#!/usr/bin/env python3
"""style_cards.py — `references/style-cards.md` 的唯一解析器

5 张原型卡、14 个参数组、基底→卡映射与旧卡迁移表都只从这一份文档读。
`pipeline_spec`（manifest / 锁状态）与 `check_delivery`（交付门）共用本模块，
避免各自手抄一份卡名表——两份表一旦分叉，门禁放过的画风在 manifest 里会是另一种。
"""

import argparse
import os
import re
import sys

# Windows GBK 控制台/管道没有 ✓✗⚠，重定向输出会 UnicodeEncodeError——统一转 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SOURCE = "references/style-cards.md"

_CARD_ROW = re.compile(
    r"^\|\s*([^|]+?)\s*\|\s*\*\*(K\d{2})\s+([^*]+?)\*\*\s*"
    r"\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|"
)
_GROUP_ROW = re.compile(
    r"^\|\s*([^|]+?)\s*\|\s*(K\d{2})\s*\|\s*\*\*(P\d{2})\*\*\s*([^|]+?)\s*"
    r"\|\s*([^|]+?)\s*\|"
)
_MIGRATE_ROW = re.compile(
    r"^\|\s*K(\d{2})\s*\|[^|]*\|\s*`?(K\d{2})[^`|]*?（参数组\s*(P\d{2})）`?\s*\|"
)

_CACHE = {}

_ASSET_MATERIALS_ZH = {
    "character": "服饰与人物细节贴合原文和已锁定的外观锚点，保留与画风一致的材质纹理",
    "scene": "建筑、地面、门窗和固定陈设呈现与画风一致的材质纹理",
    "prop": "清楚呈现道具的主体形制、表面材质、纹理与边缘细节",
}
_ASSET_LAYOUT_ZH = {
    "character": "角色资产采用干净的主体展示画面，深景深，边缘到边缘清晰，明亮均匀曝光，柔和正面主光与弱补光，光比 1:2.5；纯白无缝背景（#FFFFFF）",
    "scene": "以完整环境空间作为背景，建筑结构、地面、出入口、纵深和固定陈设清晰可辨；深景深，空间边缘到边缘清晰，明亮均匀曝光，光位与色温符合场景设定",
    "prop": "单件道具主体清晰完整，深景深，边缘到边缘清晰，明亮均匀曝光，柔和正面光，光比 1:2.5；纯白无缝背景（#FFFFFF）",
}


def _positive_palette(value, kind):
    """色板只保留可执行的正向颜色描述，移除槽位里的禁项。"""
    value = re.sub(r"(?:[，；]\s*)?禁[^，；。]*", "", value)
    value = re.sub(r"\s*[，；]\s*[，；]", "；", value)
    if kind != "character":
        value = value.replace("暖肤色", "暖色调")
    return value.strip(" ；，")


def _asset_materials(value, kind):
    value = re.sub(r"(?:[，；]\s*)?禁[^，；。]*", "", value)
    if kind == "character":
        return value.strip(" ；，")
    # Human-only rendering details do not belong in scene or prop prompts.
    human_detail = re.compile(
        r"皮肤|肤色|发丝|发束|湿发|头发|毛发|五官|妆面|骨相|人物|服饰|面部|"
        r"西装|校服|旗袍|衣料|衣物|服装|袍服|甲胄|首饰|法器")
    fragments = [fragment.strip(" 、，；") for fragment in re.split(r"[、，；]", value)]
    return "、".join(fragment for fragment in fragments
                      if fragment and not human_detail.search(fragment))


def asset_style_prompts(core, slots):
    """将一张卡与参数组的合并槽位编译为按资产类别区分的中文风格片段。"""
    if not core:
        raise ValueError("风格卡缺少中文资产风格核心")
    raw_materials = str(slots.get(7, ""))
    prompts = {}
    for kind in ("character", "scene", "prop"):
        palette = _positive_palette(str(slots.get(4, "")), kind)
        materials = _asset_materials(raw_materials, kind)
        pieces = [core]
        if palette:
            pieces.append("色彩：" + palette)
        if materials:
            pieces.append("材质表现：" + materials)
        pieces.extend((_ASSET_MATERIALS_ZH[kind], _ASSET_LAYOUT_ZH[kind]))
        prompts[kind] = "；".join(pieces) + "。"
    return prompts


# ---------------------------------------------------------------- 视频画风句（中文）

# 视频句只取「看得见的美术」五槽：色彩 / 影调 / 空气 / 镜头 / 材质。
# 槽 2（骨相）归角色资产锁，槽 8/9（运动节奏/特效语言）由镜头动作自己承担，
# 槽 10/11 是参考图声明与禁项，都不进段首画风句——避免和镜头正文互相拉扯。
_VIDEO_STYLE_SLOTS = (4, 3, 5, 6, 7)


def _video_slot_text(value):
    """裁掉槽位里只服务资产图/母图的分支与负向禁项，保留视频可执行部分。"""
    text = str(value or "").strip()
    if not text:
        return ""
    # 「；母图 1:2.5…」「。资产图 85mm 压缩…」是白底资产句参数，视频镜头不取
    text = re.split(r"(?:^|[；。])\s*(?:资产图|母图|白底)", text)[0]
    text = re.sub(r"（[^）]*(?:资产图|母图|白底)[^）]*）", "", text)
    text = re.sub(r"^\s*H3\s*", "", text)
    text = re.sub(r"(?:[，；。]\s*)?禁[^，；。]*", "", text)
    text = re.sub(r"[；，]\s*[；，]", "；", text)
    return text.strip(" ；，。")


def _color_items(segment):
    segment = re.sub(r"^(?:基础|点缀)\s*[:：]\s*", "", segment)
    items = [i.strip(" ；，") for i in re.split(r"[+、]", segment) if i.strip(" ；，")]
    return [i for i in items if re.search(r"[\u4e00-\u9fff]", i)]


def _compact_palette(value):
    raw = re.sub(r"(?:[，；]\s*)?禁[^，；。]*", "", str(value or ""))
    raw = re.sub(r"#[0-9A-Fa-f]{3,8}", "", raw)
    segments = [s.strip(" ；，") for s in re.split(r"；", raw) if s.strip(" ；，")]
    base = next((s for s in segments if s.startswith("基础")), "")
    accent = next((s for s in segments if s.startswith("点缀")), "")
    mods = [s for s in segments if any(k in s for k in ("饱和", "对比", "金箔", "暗调", "亮调"))]
    base_colors = _color_items(base)[:3]
    accent_colors = _color_items(accent)[:3]
    if base_colors and accent_colors:
        out = ["%s为底，%s点缀" % ("、".join(base_colors), "、".join(accent_colors))]
    elif base_colors:
        out = ["、".join(base_colors)]
    elif accent_colors:
        out = ["、".join(accent_colors) + "点缀"]
    elif segments:
        out = ["、".join(_color_items(segments[0])[:4])]
    else:
        out = []
    if mods:
        out.append(mods[0])
    return "，".join(out)


def _compact_light(value):
    text = _video_slot_text(value)
    m = (re.search(r"光比\s*(1:\d+(?:[~～]1:\d+)?)", text)
         or re.search(r"(1:\d+(?:[~～]1:\d+)?)", text))
    if m:
        return "光比 " + m.group(1).replace("～", "~")
    return text.split("；")[0]


def _compact_air(value):
    items = [i.strip() for i in re.split(r"[、，]", _video_slot_text(value)) if i.strip()]
    return "、".join(items[:3])


def _compact_lens(value):
    text = _video_slot_text(value)
    text = re.sub(r"（[^）]*）", "", text)
    text = re.sub(r"\d+mm\s*特写可用", "特写", text)
    text = re.sub(r"\d+mm\s*压缩\s*\+?\s*", "", text)
    text = text.replace("～", "~")
    parts = [p.strip(" ；，") for p in re.split(r"；", text) if p.strip(" ；，")]
    return "；".join(parts[:2])


def _compact_material(value):
    text = _video_slot_text(value)
    parts = [p.strip(" ；，") for p in re.split(r"；", text) if p.strip(" ；，")]
    keep = []
    if parts:
        keep.append(parts[0])
    highlight = next((p for p in parts if "高光只落在" in p), "")
    if highlight:
        keep.append(highlight)
    return "；".join(keep)


def _compact_core(core):
    """资产核心句只留前两个分句，剔掉白底资产图才需要的雕塑感/物理材质解释。"""
    pieces = [p.strip(" ；，。") for p in re.split(r"[，；]", str(core or ""))]
    keep = []
    for piece in pieces:
        if not piece or "雕塑感造型" in piece or "物理材质（PBR）" in piece:
            continue
        keep.append(piece)
        if len(keep) == 2:
            break
    return "，".join(keep)


def video_style_zh(core, slots):
    """卡+参数组 → 一段可直接进 Seedance 2.0 中文正文的视频画风句。

    与资产画风句同源同卡，但只保留视频镜头可执行的美术项：不含纯白背景、
    深景深、均匀曝光、母图光比等白底资产参数（贴进视频会把场景压成棚拍白底）。
    """
    pieces = []
    core_text = _compact_core(core)
    if core_text:
        pieces.append(core_text)
    compactors = {
        3: _compact_light,
        4: _compact_palette,
        5: _compact_air,
        6: _compact_lens,
        7: _compact_material,
    }
    for slot in _VIDEO_STYLE_SLOTS:
        text = compactors[slot](slots.get(slot, ""))
        if text:
            pieces.append(text)
    return "；".join(pieces).strip("；") + "。"


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _table_cells(line):
    if not line.lstrip().startswith("|"):
        return []
    return [c.strip() for c in line.strip().strip("|").split("|")]


def style_model():
    """解析 references/style-cards.md 的三张表与卡/组正文。

    返回每张卡的 11 槽、H3 段首句与中文角色风格基线，以及每组的覆盖槽、H3 句和三类资产提示词。
    解析失败直接抛错：宁可让 manifest 红，也不让前端拿到一份猜出来的画风表。

    三张表各管一件事：§1.1 定「基底 → 卡」唯一映射，§1.2 定 14 组参数组的
    卡与基线，正文区只补槽位与风格句。组只从 §1.2 建一次，`#### Pxx` 正文
    挂在已有组上——否则同一组会被建两遍，数量对不上。
    """
    if "model" in _CACHE:
        return _CACHE["model"]
    text = _read(os.path.join(ROOT, SOURCE))
    lines = text.splitlines()

    base_rows = {}
    for line in lines:
        m = _CARD_ROW.match(line)
        if m:
            base_rows[m.group(2)] = {
                "base": m.group(1).strip(),
                "name": m.group(3).strip(),
                "prototype": m.group(4).strip(),
                "combat": m.group(5).strip(),
                "vfx": m.group(6).strip(),
            }

    groups, group_by_code = [], {}
    for line in lines:
        m = _GROUP_ROW.match(line)
        if not m:
            continue
        label = m.group(4).strip()
        baseline = "本卡基线" in label
        label = re.sub(r"[（(]本卡基线[）)]", "", label).strip()
        item = {
            "code": m.group(3), "card": m.group(2), "label": label,
            "genre": m.group(1).strip(), "combat": m.group(5).strip(),
            "baseline": baseline, "slots": {}, "h3_opening": "",
        }
        groups.append(item)
        group_by_code[item["code"]] = item

    cards, card_by_code = [], {}
    migrate = {}
    cur_card, cur_group = None, None
    for line in lines:
        m_card = re.match(r"^###\s+(K\d{2})\s+(.+)$", line)
        if m_card:
            code = m_card.group(1)
            row = base_rows.get(code) or {}
            cur_card = {
                "code": code, "name": m_card.group(2).strip(),
                "base": row.get("base", ""),
                "prototype": row.get("prototype", ""),
                "combat": row.get("combat", ""),
                "vfx": row.get("vfx", ""),
                "slots": {}, "h3_opening": "", "asset_core_zh": "",
                "asset_sentence": "", "asset_template": "",
            }
            cards.append(cur_card)
            card_by_code[code] = cur_card
            cur_group = None
            continue
        m_group = re.match(r"^####\s+(P\d{2})\s+(.+)$", line)
        if m_group:
            cur_group = group_by_code.get(m_group.group(1))
            cur_card = None
            continue
        m = _MIGRATE_ROW.match(line)
        if m:
            migrate["K%s" % m.group(1)] = {
                "card": m.group(2), "group": m.group(3),
            }
            continue
        m_h3 = re.match(
            r"^\s*(?:[-*]\s*)?\*\*H3 段首句(?:（(P\d{2})）)?\*\*[：:]\s*`([^`]+)`",
            line)
        if m_h3:
            pcode, sentence = m_h3.group(1), m_h3.group(2).strip()
            if cur_group is not None:
                cur_group["h3_opening"] = sentence
            elif cur_card is not None:
                cur_card["h3_opening"] = sentence
                # K01/K04 把基线组的 H3 句写在卡正文里（标了 P01/P06）
                if pcode:
                    g = group_by_code.get(pcode)
                    if g and not g["h3_opening"]:
                        g["h3_opening"] = sentence
            continue
        m_asset_core = re.match(
            r"^\s*(?:[-*]\s*)?\*\*资产风格核心（中文）\*\*[：:]\s*`([^`]+)`",
            line)
        if m_asset_core and cur_card is not None:
            cur_card["asset_core_zh"] = m_asset_core.group(1).strip()
            continue
        m_asset = re.match(
            r"^\s*(?:[-*]\s*)?\*\*资产图句(模板)?(?:（[^）]*）)?\*\*[：:]\s*`([^`]+)`",
            line)
        if m_asset:
            if cur_card is not None:
                key = "asset_template" if m_asset.group(1) else "asset_sentence"
                cur_card[key] = m_asset.group(2).strip()
            continue
        cells = _table_cells(line)
        if len(cells) >= 2 and re.fullmatch(r"\d{1,2}", cells[0]):
            no = int(cells[0])
            if cur_group is not None and len(cells) == 2:
                cur_group["slots"][no] = cells[1]
            elif cur_card is not None and len(cells) >= 3:
                cur_card["slots"][no] = cells[2]
            continue
        if line.startswith("## "):
            cur_card, cur_group = None, None
        elif line.startswith("### "):
            cur_card, cur_group = None, None

    base_to_card = {}
    for c in cards:
        base_to_card.setdefault(c["base"], []).append(c["code"])
    problems = []
    if len(cards) != 5:
        problems.append("style-cards 解析出 %d 张卡（应为 5）" % len(cards))
    if len(groups) not in (14, 16):
        problems.append("style-cards 解析出 %d 组参数（应为 14 或 16）" % len(groups))
    for base, codes in base_to_card.items():
        if not base:
            problems.append("有卡没解析到基底：%s" % codes)
        elif len(codes) != 1:
            problems.append("基底 %s 映射到 %s（必须唯一）" % (base, codes))
    card_codes = {c["code"] for c in cards}
    for g in groups:
        if g.get("card") not in card_codes:
            problems.append("%s 指向不存在的卡 %s" % (g["code"], g.get("card")))
        mv = migrate.get("K" + g["code"][1:])
        if mv and (mv["card"] != g.get("card") or mv["group"] != g["code"]):
            problems.append("%s 与迁移表不一致：%s" % (g["code"], mv))
    for c in cards:
        c["asset_sentence"] = c["asset_sentence"] or c["asset_template"]
        if len(c["slots"]) != 11:
            problems.append("%s 解析出 %d 个槽（应为 11）" % (c["code"], len(c["slots"])))
        if not c["h3_opening"] or not c["asset_sentence"] or not c["asset_core_zh"]:
            problems.append("%s 缺 H3 段首句、中文资产风格核心或资产图句" % c["code"])
        if sum(1 for g in groups if g.get("card") == c["code"] and g["baseline"]) != 1:
            problems.append("%s 的基线参数组不是恰好一个" % c["code"])
    for g in groups:
        if not g["h3_opening"]:
            card = card_by_code.get(g.get("card"))
            g["h3_opening"] = card["h3_opening"] if card else ""
        if not g["h3_opening"]:
            problems.append("%s 缺 H3 段首句" % g["code"])
        card = card_by_code.get(g.get("card"))
        if card:
            merged_slots = dict(card["slots"])
            merged_slots.update(g.get("slots") or {})
            g["asset_prompts"] = asset_style_prompts(card["asset_core_zh"], merged_slots)
    for c in cards:
        baseline = next((g for g in groups
                         if g.get("card") == c["code"] and g.get("baseline")), None)
        if baseline:
            c["asset_sentence"] = baseline["asset_prompts"]["character"]
            c["asset_template"] = c["asset_sentence"]
    if problems:
        raise ValueError("style-cards.md 解析失败：" + "；".join(problems))
    model = {
        "source": SOURCE,
        "cards": cards,
        "groups": groups,
        "base_to_card": {b: v[0] for b, v in base_to_card.items()},
        "migration": migrate,
    }
    _CACHE["model"] = model
    return model


def resolve_style(base, card_code, group_code):
    """基底 + 卡 + 参数组 → 合并后的 11 槽、H3 风格句与分类中文资产提示词。"""
    model = style_model()
    card = next((c for c in model["cards"] if c["code"] == card_code), None)
    group = next((g for g in model["groups"] if g["code"] == group_code), None)
    if not card:
        raise ValueError("画风卡 %s 不存在" % card_code)
    if not group:
        raise ValueError("参数组 %s 不存在" % group_code)
    if group.get("card") != card_code:
        raise ValueError("%s 不属于 %s" % (group_code, card_code))
    if card["base"] != base:
        raise ValueError("基底 %s 只能配 %s，不能配 %s"
                         % (base, model["base_to_card"].get(base), card_code))
    slots = dict(card["slots"])
    slots.update(group.get("slots") or {})
    return {
        "base": base,
        "card": card_code,
        "card_name": card["name"],
        "group": group_code,
        "group_label": group["label"],
        "slots": {str(k): v for k, v in sorted(slots.items())},
        "h3_opening": group.get("h3_opening") or card["h3_opening"],
        "video_style_zh": video_style_zh(card["asset_core_zh"], slots),
        "asset_sentence": card["asset_sentence"],
        "asset_prompts": dict(group["asset_prompts"]),
        "label": "%s %s（参数组 %s）" % (card_code, card["name"], group_code),
    }


def _selftest():
    model = style_model()
    assert len(model["cards"]) == 5, model["cards"]
    assert len(model["groups"]) == 16, model["groups"]
    assert set(model["base_to_card"].values()) == {c["code"] for c in model["cards"]}, \
        "基底映射必须覆盖全部 5 张卡"
    got = resolve_style("3D CG", "K01", "P01")
    assert got["card"] == "K01" and got["group"] == "P01"
    assert len(got["slots"]) == 11 and got["h3_opening"] and got["asset_sentence"]
    assert got["video_style_zh"] and "纯白" not in got["video_style_zh"]
    assert "资产图" not in got["video_style_zh"] and "禁" not in got["video_style_zh"]
    assert "光比" in got["video_style_zh"] and "mm" in got["video_style_zh"]
    assert set(got["asset_prompts"]) == {"character", "scene", "prop"}

    got_p15 = resolve_style("3D CG", "K01", "P15")
    assert got_p15["card"] == "K01" and got_p15["group"] == "P15"
    assert len(got_p15["slots"]) == 11 and got_p15["h3_opening"] and "dark fantasy" in got_p15["h3_opening"]

    got_p16 = resolve_style("3D CG", "K01", "P16")
    assert got_p16["card"] == "K01" and got_p16["group"] == "P16"
    assert len(got_p16["slots"]) == 11 and got_p16["h3_opening"] and "epic mythic" in got_p16["h3_opening"]

    assert "纯白" not in got["asset_prompts"]["scene"]
    assert "皮肤" not in got["asset_prompts"]["scene"]
    assert "发丝" not in got["asset_prompts"]["scene"]
    assert "纯白" in got["asset_prompts"]["character"]
    assert "纯白" in got["asset_prompts"]["prop"]
    for group in model["groups"]:
        prompts = group["asset_prompts"]
        assert "纯白" not in prompts["scene"], group["code"]
        assert not any(word in prompts["scene"] for word in ("皮肤", "肤色", "发丝", "湿发")), group["code"]
        assert "纯白" in prompts["character"] and "纯白" in prompts["prop"], group["code"]
        assert all("禁" not in prompt for prompt in prompts.values()), group["code"]
        assert "next-gen" not in prompts["character"] and "photorealistic" not in prompts["character"], group["code"]
    for bad in (("3D CG", "K02", "P12"), ("3D CG", "K01", "P12"), ("3D CG", "K99", "P01")):
        try:
            resolve_style(*bad)
            raise AssertionError("%s 该被拒绝却返回了" % (bad,))
        except ValueError:
            pass
    print("✓ style_cards.py 自检通过（5 卡 / 16 组 / 基底唯一映射 / 跨卡参数组拒绝）")
    return 0


def main():
    ap = argparse.ArgumentParser(description="style-cards.md 唯一解析器")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    return _selftest() if a.self_test else (print(__doc__) or 0)


if __name__ == "__main__":
    sys.exit(main())
