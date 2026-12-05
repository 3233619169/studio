#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""studio_core/asset_render.py — Registry v2 只读 Markdown 衍生投影器（MD / 04 非真源）。

只读 `AssetRegistry`、`project_meta`、`asset_media` 与 `ledger.json`；
- `render_asset_block`: 为 `check_assets_lock` A1–A11 生成单实体内存块（替代读提示词 MD）；
- `render_prompt_md`: 生成单类别只读提示词 MD 投影（仅 `write=True` 时写盘）；
- `render_wiring_projection`: 生成 `04-素材接线单.md` 只读投影（仅 `write=True` 时写盘）。
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence

from studio_core import asset_media, asset_store, fsio, project_meta
from studio_core.contracts import AssetRegistry, Identity, Look, PromptLocks

KIND_CN_MAP: Dict[str, str] = {
    "character": "角色",
    "scene": "场景",
    "prop": "道具",
    "group": "群像",
    "costume": "服饰",
    "voice": "音色",
}

PROMPT_FILENAME_BY_KIND: Dict[str, str] = {
    "character": "\u4eba\u7269\u63d0\u793a\u8bcd.md",
    "scene": "\u573a\u666f\u63d0\u793a\u8bcd.md",
    "prop": "\u9053\u5177\u63d0\u793a\u8bcd.md",
    "group": "\u7fa4\u50cf\u63d0\u793a\u8bcd.md",
    "costume": "\u670d\u9970\u63d0\u793a\u8bcd.md",
}

LEGACY_WIRING_FILE = "04-\u7d20\u6750\u63a5\u7ebf\u5355.md"

LEGACY_MD_FILES = (
    PROMPT_FILENAME_BY_KIND["character"],
    PROMPT_FILENAME_BY_KIND["scene"],
    PROMPT_FILENAME_BY_KIND["prop"],
    PROMPT_FILENAME_BY_KIND["group"],
)


def _identity_looks(reg: AssetRegistry, entity_id: str) -> List[Look]:
    looks = [lk for lk in reg.looks.values() if lk.entity_id == entity_id]
    looks.sort(
        key=lambda lk: (
            0 if lk.variant_type == "base" else 1,
            int(lk.from_point.chapter),
            int(lk.from_point.segment or 0),
            lk.look_id,
        )
    )
    return looks


def _render_traits_lines(ident: Identity) -> List[str]:
    """`### 持久特征与动作约束` 小节行；traits 为空时返回空列表（不改原渲染）。"""
    if not ident.traits:
        return []
    lines: List[str] = ["### 持久特征与动作约束"]
    for t in ident.traits:
        span = f"第{t.since.chapter}章"
        if t.clear is not None:
            span += f"-第{t.clear.chapter}章"
        else:
            span += "起"
        trig = "+".join(t.triggers)
        lines.append(f"- [{t.trait_id} | {t.category} | {span} | {trig}] {t.label_cn} — {t.visual_cue_cn}")
    lines.append("")
    return lines


def _compile_status_lines(pl: PromptLocks) -> List[str]:
    lines = [f"> compile_status={pl.compile_status}"]
    if pl.compile_error:
        lines.append(f"> compile_error={pl.compile_error}")
    if pl.issues:
        lines.append("> compile_issues=" + "；".join(pl.issues))
    if pl.needs_facts:
        lines.append("> needs_facts=" + "；".join(pl.needs_facts))
    return lines


def _render_character_block(project: str, ident: Identity, looks: Sequence[Look]) -> str:
    from studio_core import cast_lock

    pl = ident.prompt_locks or PromptLocks()
    base_look = next((lk for lk in looks if lk.variant_type == "base"), looks[0] if looks else None)
    design_text = str(base_look.design_text or "").strip() if base_look else ""
    cast_rec = cast_lock.record_from_ledger(project, ident.cast_ref or ident.canonical_name)
    has_cast_rec = bool(cast_rec and not cast_lock.is_empty(cast_rec))
    en_lock = cast_lock.render_lock(project, ident)

    lines: List[str] = [f"## 角色：{ident.canonical_name}", ""]
    lines.append(f"> 图号 {ident.base_code} ｜ entity_id={ident.entity_id} ｜ fact_status={pl.fact_status}")
    lines.extend(_compile_status_lines(pl))
    if ident.affiliation is not None:
        lines.append(f"> 所属势力：{ident.affiliation.org_name or '未知'} ｜ 阶层：{ident.affiliation.rank or '未定'} ｜ 状态：{ident.affiliation.membership_status}")
    lines.append("")

    # 未填充提示词时暴露明确 TODO 占位标记，便于 is_placeholder_block 识别
    has_any_lock_text = any(
        str(getattr(pl, k, "") or "").strip()
        for k in (
            "face", "hair", "body", "outfit_form", "outfit_detail", "silhouette",
            "voice", "master_prompt", "four_panel_prompt",
        )
    )
    if not has_any_lock_text and not has_cast_rec:
        lines.append("### 锚定三件套 + 发型锚")
        if design_text:
            lines.append(f"设计描述：{design_text}")
        lines.append("")
        lines.append("### 外观 10 项")
        lines.append(f"{{{{TODO_APPEARANCE_{ident.base_code}}}}}")
        lines.append("")
        lines.append("### 英文外观锁（Appearance Lock）")
        lines.append(f"{{{{TODO_APPEARANCE_{ident.base_code}}}}}")
        lines.append("")
        lines.append("### H3 音色句")
        lines.append(f"{{{{TODO_VOICE_{ident.base_code}}}}}")
        lines.append("")
        lines.extend(_render_traits_lines(ident))
        return "\n".join(lines)

    if pl.hair.strip() or pl.body.strip():
        lines.append("### 锚定三件套 + 发型锚")
        if pl.hair.strip():
            lines.append(pl.hair.strip())
        if pl.body.strip():
            lines.append(pl.body.strip())
        lines.append("")

    if pl.face.strip():
        lines.append("### 外观 10 项")
        lines.append(pl.face.strip())
        lines.append("")
    elif design_text:
        lines.append("### 外观 10 项")
        lines.append(design_text)
        lines.append("")

    if pl.outfit_form.strip():
        lines.append("### 服装 6 项")
        lines.append(pl.outfit_form.strip())
        lines.append("")

    if pl.four_panel_prompt.strip():
        lines.append("### 四格板提示词")
        lines.append(pl.four_panel_prompt.strip())
        lines.append("")

    if pl.master_prompt.strip():
        lines.append("### 母图提示词")
        lines.append(pl.master_prompt.strip())
        lines.append("")
    for role, title in (
        ("full_body_proportion", "全身比例提示词"),
        ("three_quarter", "3/4侧颜提示词"),
        ("side", "正侧提示词"),
        ("back", "背面提示词"),
        ("state_view", "状态图提示词"),
    ):
        if (pl.view_prompts or {}).get(role, "").strip():
            lines.append("### " + title)
            lines.append(pl.view_prompts[role].strip())
            lines.append("")

    lines.append("### 英文外观锁（Appearance Lock）")
    en_only = pl.outfit_detail.strip()
    if en_only and not any("\u4e00" <= ch <= "\u9fff" for ch in en_only):
        lines.append(en_only)
    elif en_lock and not any("\u4e00" <= ch <= "\u9fff" for ch in en_lock):
        lines.append(en_lock)
    else:
        lines.append(en_lock or en_only or f"{{{{TODO_APPEARANCE_{ident.base_code}}}}}")
    lines.append("")

    if pl.silhouette.strip():
        lines.append("### 短锁")
        lines.append(pl.silhouette.strip())
        lines.append("")

    if pl.voice.strip() or (cast_rec and cast_rec.get("voice")):
        lines.append("### H3 音色句")
        lines.append(pl.voice.strip() or str(cast_rec.get("voice") or "").strip())
        lines.append("")

    lines.extend(_render_traits_lines(ident))
    if pl.behavior_cn.strip() or pl.behavior_en.strip():
        lines.append("### 行为动作约束")
        if pl.behavior_cn.strip():
            lines.append(pl.behavior_cn.strip())
        if pl.behavior_en.strip():
            lines.append(pl.behavior_en.strip())
        lines.append("")

    for lk in looks:
        if lk.variant_type == "base":
            continue
        lines.append(f"### 造型变体：{lk.look_id}（{lk.label}）")
        lines.append(f"- variant={lk.variant_type} | from=第{lk.from_point.chapter}章 | parent_uid={lk.parent_uid or ''}")
        if lk.variation_text.strip():
            lines.append(f"- 变化：{lk.variation_text.strip()}")
        lines.append("")

    return "\n".join(lines)


def _render_scene_block(ident: Identity, looks: Sequence[Look]) -> str:
    pl = ident.prompt_locks or PromptLocks()
    base_look = next((lk for lk in looks if lk.variant_type == "base"), looks[0] if looks else None)
    design_text = str(base_look.design_text or "").strip() if base_look else ""
    lines: List[str] = [f"## 场景：{ident.canonical_name}", "", *_compile_status_lines(pl), ""]
    has_content = any(
        str(getattr(pl, k, "") or "").strip()
        for k in ("face", "outfit_form", "outfit_detail", "silhouette", "master_prompt")
    )
    if not has_content:
        if design_text:
            lines.append(f"原文依据：{design_text}")
        lines.append("### 母图提示词")
        lines.append(f"{{{{TODO_SCENE_MASTER_{ident.base_code}}}}}")
        lines.append("")
        lines.append("### H3 空间句")
        lines.append(f"{{{{TODO_SCENE_SPACE_{ident.base_code}}}}}")
        lines.append("")
        return "\n".join(lines)

    if pl.face.strip():
        lines.append(pl.face.strip())
        lines.append("")
    hero_prompt = (pl.view_prompts or {}).get("location") or pl.master_prompt or pl.outfit_form
    if hero_prompt.strip():
        lines.append("### 母图提示词（16:9 · 2048×1152）")
        lines.append("")
        lines.append("```text")
        lines.append(hero_prompt.strip())
        lines.append("```")
        lines.append("")
    if (pl.view_prompts or {}).get("location_reverse", "").strip():
        lines.append("### S2 反打提示词（180 度）")
        lines.append(pl.view_prompts["location_reverse"].strip())
        lines.append("")
    if (pl.view_prompts or {}).get("location_high", "").strip():
        lines.append("### S2 俯瞰提示词（高位全景）")
        lines.append(pl.view_prompts["location_high"].strip())
        lines.append("")
    if (pl.view_prompts or {}).get("master_sheet", "").strip():
        lines.append("### 四格设定板提示词（asset_only）")
        lines.append(pl.view_prompts["master_sheet"].strip())
        lines.append("")
    space_txt = pl.outfit_detail.strip() or pl.silhouette.strip()
    if space_txt:
        lines.append("### H3 空间句")
        lines.append(space_txt)
        lines.append("")
    return "\n".join(lines)


def _render_prop_block(ident: Identity, looks: Sequence[Look]) -> str:
    pl = ident.prompt_locks or PromptLocks()
    base_look = next((lk for lk in looks if lk.variant_type == "base"), looks[0] if looks else None)
    design_text = str(base_look.design_text or "").strip() if base_look else ""
    lines: List[str] = [f"## 道具：{ident.canonical_name}", "", *_compile_status_lines(pl), ""]
    has_content = any(
        str(getattr(pl, k, "") or "").strip()
        for k in ("face", "outfit_form", "outfit_detail", "silhouette")
    )
    if not has_content:
        if design_text:
            lines.append(f"原文依据：{design_text}")
        lines.append("### H3 形制句")
        lines.append(f"{{{{TODO_PROP_SHAPE_{ident.base_code}}}}}")
        lines.append("")
        return "\n".join(lines)

    if pl.face.strip():
        lines.append(pl.face.strip())
        lines.append("")
    if pl.outfit_detail.strip():
        lines.append("### 形态与材质")
        lines.append(pl.outfit_detail.strip())
        lines.append("")
    prop_prompt = (pl.view_prompts or {}).get("prop_form") or pl.outfit_form
    if prop_prompt.strip():
        lines.append("### 母图提示词（1:1 · 1024×1024 · 纯白）")
        lines.append("")
        lines.append("```text")
        lines.append(prop_prompt.strip())
        lines.append("```")
        lines.append("")
    if pl.silhouette.strip():
        lines.append("### H3 形制句")
        lines.append(pl.silhouette.strip())
        lines.append("")
    return "\n".join(lines)


def _render_group_block(ident: Identity, looks: Sequence[Look]) -> str:
    pl = ident.prompt_locks or PromptLocks()
    lines: List[str] = [f"## 群像：{ident.canonical_name}", "", *_compile_status_lines(pl), ""]
    has_content = bool(pl.face.strip() or pl.outfit_form.strip() or pl.silhouette.strip())
    if not has_content:
        lines.append(f"{{{{TODO_GROUP_{ident.base_code}}}}}")
        lines.append("")
        lines.append("### 群像板提示词（16:9 · 2048×1152）")
        lines.append(f"{{{{TODO_GROUP_PLATE_{ident.base_code}}}}}")
        lines.append("")
        return "\n".join(lines)

    if pl.face.strip():
        lines.append(pl.face.strip())
        lines.append("")
    group_hero = (pl.view_prompts or {}).get("crowd_uniform") or pl.outfit_form
    if group_hero.strip():
        lines.append("### 群像单幅提示词（16:9 · 2048×1152）")
        lines.append("")
        lines.append("```text")
        lines.append(group_hero.strip())
        lines.append("```")
        lines.append("")
    if pl.silhouette.strip():
        lines.append("### 群像单幅提示词（16:9 · 2048×1152）")
        lines.append("")
        lines.append("```text")
        lines.append(pl.silhouette.strip())
        lines.append("```")
        lines.append("")
    return "\n".join(lines)


def _render_costume_block(ident: Identity, looks: Sequence[Look]) -> str:
    pl = ident.prompt_locks or PromptLocks()
    base_look = next((lk for lk in looks if lk.variant_type == "base"), looks[0] if looks else None)
    design_text = str(base_look.design_text or "").strip() if base_look else ""
    lines: List[str] = [f"## 服饰：{ident.canonical_name}", "", *_compile_status_lines(pl), ""]
    if design_text:
        lines.append(f"制式规格：{design_text}")
        lines.append("")
    hero_prompt = (pl.view_prompts or {}).get("appearance") or pl.master_prompt or pl.outfit_form
    if not hero_prompt.strip():
        lines.append("### 母图提示词（3:4 · 1536×2048 · 幽灵人台白底）")
        lines.append(f"{{{{TODO_COSTUME_{ident.base_code}}}}}")
        lines.append("")
        return "\n".join(lines)
    lines.append("### 母图提示词（3:4 · 1536×2048 · 幽灵人台白底）")
    lines.append("")
    lines.append("```text")
    lines.append(hero_prompt.strip())
    lines.append("```")
    lines.append("")
    for role, title in (("back", "背面剪裁提示词（3:4）"), ("detail", "徽记材质特写提示词（1:1）")):
        val = (pl.view_prompts or {}).get(role, "").strip()
        if val:
            lines.append("### " + title)
            lines.append(val)
            lines.append("")
    return "\n".join(lines)


def render_asset_block(
    project: str,
    identity: Identity | str,
    looks: Optional[Sequence[Look]] = None,
    *,
    registry: Optional[AssetRegistry] = None,
) -> str:
    """只读渲染单个实体的内存 Markdown 块（供 `check_assets_lock` A1–A11 校验与投影导出）。"""
    reg = registry
    if isinstance(identity, str):
        if reg is None:
            reg = asset_store.load_registry(project, strict=False)
        ident = reg.identities.get(identity)
        if ident is None:
            return ""
    else:
        ident = identity

    if looks is None:
        if reg is None:
            reg = asset_store.load_registry(project, strict=False)
        resolved_looks = _identity_looks(reg, ident.entity_id)
    else:
        resolved_looks = list(looks)

    kind = ident.kind
    if kind == "character":
        return _render_character_block(project, ident, resolved_looks)
    if kind == "scene":
        return _render_scene_block(ident, resolved_looks)
    if kind == "prop":
        return _render_prop_block(ident, resolved_looks)
    if kind == "group":
        return _render_group_block(ident, resolved_looks)
    if kind == "costume":
        return _render_costume_block(ident, resolved_looks)
    if kind == "voice":
        pl = ident.prompt_locks or PromptLocks()
        return f"## 音色：{ident.canonical_name}\n\n### H3 音色句\n{pl.voice.strip()}\n"
    return ""


def render_prompt_md(
    project: str,
    kind: str,
    *,
    registry: Optional[AssetRegistry] = None,
    write: bool = False,
) -> str:
    """从 registry 投影生成整类资产只读 Markdown；默认只返回文本，仅 `write=True` 时写盘。"""
    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    kind_norm = str(kind or "character").strip().lower()
    kind_cn = KIND_CN_MAP.get(kind_norm, "角色")
    header = [
        f"# {kind_cn}提示词（Registry v2 只读投影，请勿手工修改）",
        "",
        f"<!-- projection-source: assets/.asset_list.json revision={reg.revision} -->",
        "",
    ]
    idents = [
        ident
        for ident in reg.identities.values()
        if ident.kind == kind_norm and not ident.merged_into and ident.status == "active"
    ]
    idents.sort(key=lambda x: x.base_code)
    blocks = [render_asset_block(project, ident, _identity_looks(reg, ident.entity_id), registry=reg) for ident in idents]
    content = "\n".join(header + blocks).rstrip() + "\n"
    if write:
        fn = PROMPT_FILENAME_BY_KIND.get(kind_norm)
        if fn:
            fsio.write_atomic(os.path.join(str(project or ""), "assets", fn), content)
    return content


def render_wiring_projection(
    project: str,
    *,
    registry: Optional[AssetRegistry] = None,
    media_index: Optional[Dict[str, Any]] = None,
    meta: Optional[Dict[str, Any]] = None,
    write: bool = False,
) -> str:
    """只读投影 `04-素材接线单.md`（真源仍在 registry + media_index + drama_meta）。"""
    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    idx = media_index if media_index is not None else asset_media.index(project)
    meta_dict = meta if meta is not None else project_meta.read(project)

    lines: List[str] = [
        "# 04-素材接线单（Registry v2 只读投影，请勿手工修改）",
        "",
        f"资产契约：v2（revision={reg.revision}）",
        f"素材形态：{meta_dict.get('asset_material_mode', 'M1')}",
        f"视频模型：{meta_dict.get('video_model', 'seedance25')}",
        f"画幅：{meta_dict.get('aspect_ratio', '16:9')}",
        "",
        "| 图号 / look_id | look_uid | 名称 | 类型 | 变体 | 起始章 | 状态 | 媒体就绪 |",
        "|---|---|---|---|---|---:|---|---|",
    ]

    rows: List[tuple[str, Look, Identity]] = []
    for lk in reg.looks.values():
        ident = reg.identities.get(lk.entity_id)
        if not ident or ident.merged_into:
            continue
        rows.append((lk.look_id, lk, ident))
    rows.sort(key=lambda r: (r[2].base_code, 0 if r[1].variant_type == "base" else 1, r[0]))

    for look_id, lk, ident in rows:
        ready = asset_media.video_ready(project, lk.uid, media_index=idx)
        lines.append(
            f"| {look_id} | {lk.uid} | {ident.canonical_name}·{lk.label} | {ident.kind} | "
            f"{lk.variant_type} | 第{lk.from_point.chapter}章 | {lk.status} | "
            f"{'✓ video_ready' if ready else '待审/文字降级'} |"
        )

    content = "\n".join(lines).rstrip() + "\n"
    if write:
        fsio.write_atomic(os.path.join(str(project or ""), LEGACY_WIRING_FILE), content)
    return content

