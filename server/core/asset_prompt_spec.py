# -*- coding: utf-8 -*-
"""asset_prompt_spec.py — 中心预览与生成共用的资产图规格。

把「资产卡正文 / 图片形态 / video_ready」集中到一处：
- 中心预览不再硬编码「叶飞 / 玄铁长剑 / 四视图」；
- `/api/assets/generate-prompt` 的 `asset_desc` 取资产卡正文，不是资产名；
- 所有提示词都从 `prompt_registry` 的 v4 模版渲染。

资产卡正文与 video_ready 一律从 Registry v2 / `asset_media` 取；
本模块不读 `04-素材接线单.md`、`assets/*提示词.md` 或 `assets/ref`。
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional


def norm_name(s: str) -> str:
    return re.sub(r"[\s·、，,。.：:（）()\[\]【】]", "", (s or "").strip())


def _kind_of(code: str) -> str:
    return {"CHR": "character", "SCN": "scene", "PRP": "prop",
            "GRP": "group", "PROP": "prop"}.get(code.split("-", 1)[0].upper(), "character")


def _registry(project_dir: str):
    from studio_core import asset_store

    try:
        return asset_store.load_registry(project_dir, strict=False)
    except Exception:
        return None


def _find_identity(reg, code: str = "", name: str = ""):
    if reg is None:
        return None
    clean = str(code or "").strip().upper()
    target = norm_name(name)
    for ident in reg.identities.values():
        if (clean and ident.base_code == clean) or (target and norm_name(ident.canonical_name) == target):
            return ident
    return None


def _registry_entry(project_dir: str, code: str = "") -> Dict[str, str]:
    """按图号从 Registry v2 取 `{name, kind}`；未登记返回空。"""
    reg = _registry(project_dir)
    ident = _find_identity(reg, code)
    if ident is None:
        return {}
    return {"name": ident.canonical_name, "kind": ident.kind}


def _look_uid_for_code(project_dir: str, code: str) -> str:
    """图号 → 造型 look_uid（优先精确 look_id，再取该实体的 base look）。"""
    reg = _registry(project_dir)
    if reg is None:
        return ""
    clean = str(code or "").strip().upper()
    if not clean:
        return ""
    for lk in reg.looks.values():
        if lk.look_id == clean:
            return lk.uid
    for ident in reg.identities.values():
        if ident.base_code == clean:
            base = next(
                (lk for lk in reg.looks.values()
                 if lk.entity_id == ident.entity_id and lk.variant_type == "base"),
                None,
            )
            if base is not None:
                return base.uid
    return ""


def card_text(project_dir: str, code: str = "", name: str = "", kind: str = "character") -> str:
    from studio_core import asset_render

    reg = _registry(project_dir)
    ident = _find_identity(reg, code, name)
    if ident is not None:
        block = asset_render.render_asset_block(project_dir, ident, registry=reg).strip()
        if block:
            return block
    return name or code or "未命名资产"


def spec_for(kind: str) -> str:
    kind = (kind or "character").lower()
    if kind in ("character",):
        return ("R1 角色母图：3:4，1536×2048，半身，主体 55–65%，脸上 1/3，纯白 #FFFFFF，"
                "深景深，柔光，无手部遮挡，不持道具，不做 pose；一张图只有一个角色、一个视图。"
                "服装与资产卡逐字一致；不写文字、不写音色标签、不拼四格/三视图。")
    if kind in ("scene",):
        return ("S1 场景母版：16:9，2048×1152，绝对无人，深景深，边缘到边缘清晰，明亮均匀曝光；"
                "输出不少于 150 字的完整空间视觉构图，涵盖：空间走向与坐标系、地貌与地面铺装材质、"
                "写死至少 3 处核心固定陈设在画面中的明确相对位置、光线色温方向与空气介质；"
                "绝对无人、不出现任何人体或角色；零文字、零标签、零水印；严禁写浅景深、低角度或电影感。")
    if kind in ("prop", "property"):
        return ("道具母图：1:1，1024×1024，单件居中占 60%+，纯白 #FFFFFF；"
                "同一道具不要四视图；多件道具才允许 2×2 拼一板并算一张。")
    if kind in ("group",):
        return ("群像母图：16:9，2048×1152，单幅，不拼三格；统一制式、无个体五官；"
                "有台词/特写的个体必须先升 CHR-。")
    return spec_for("character")


def _safe(v: str) -> str:
    return (v or "").replace("{{", "{ {").replace("}}", "} }")


def render_asset_prompt(project_dir: str, code: str = "", name: str = "", kind: str = "",
                        prompt_id: str = "asset_image_prompt",
                        extra: Optional[Dict[str, str]] = None) -> str:
    from server.core.prompt_registry import prompt_registry, render_template
    info = _registry_entry(project_dir, code)
    kind = (kind or info.get("kind") or _kind_of(code)).lower()
    nm = name or info.get("name") or ""
    p = prompt_registry.get_prompt(prompt_id, project_dir) or {}
    variables = {
        "asset_code": code or "",
        "asset_name": nm,
        "asset_kind": kind,
        "asset_desc": card_text(project_dir, code, nm, kind),
        "asset_spec": spec_for(kind),
    }
    variables.update(extra or {})
    template = p.get("user_template") or ""
    text = render_template(template, {k: _safe(v) for k, v in variables.items()})
    # 未匹配变量必须显式暴露，不能把 {{...}} 当成成品交给用户
    return text.strip()


def sections_for(project_dir: str, code: str = "") -> List[Dict[str, Any]]:
    reg = _registry(project_dir)
    ident = _find_identity(reg, code)
    if ident is not None:
        code, kind, name = ident.base_code, ident.kind, ident.canonical_name
    else:
        code = code or "CHR-001"
        kind = _kind_of(code)
        name = code
    ready_uid = _look_uid_for_code(project_dir, code)
    from studio_core import asset_media

    ready = bool(ready_uid and asset_media.video_ready(project_dir, ready_uid))
    out = [
        {"title": "母图提示词（R1 / S1 / 道具单件 · 视频参考图）",
         "body": render_asset_prompt(project_dir, code, name, kind),
         "meta": {"code": code, "kind": kind, "video_ready": ready, "asset_only": False}},
    ]
    if kind == "character":
        out.append({"title": "R2 单图（只在全身/侧背/打戏镜头追加）",
                    "body": render_asset_prompt(project_dir, code, name, kind, "asset_r2_prompt",
                                                {"r2_view": "full_body / three_quarter / back"}),
                    "meta": {"code": code, "kind": kind, "video_ready": False, "asset_only": False}})
    elif kind == "scene":
        out.append({"title": "S2 反打单图（只在 180 度反打镜头追加）",
                    "body": render_asset_prompt(project_dir, code, name, kind, "asset_s2_prompt",
                                                {"s2_view": "reverse（180 度反打）"}),
                    "meta": {"code": code, "kind": kind, "video_ready": False, "asset_only": False}})
        out.append({"title": "S2 俯瞰单图（只在高机位镜头追加）",
                    "body": render_asset_prompt(project_dir, code, name, kind, "asset_s2_prompt",
                                                {"s2_view": "top（高位全景俯瞰）"}),
                    "meta": {"code": code, "kind": kind, "video_ready": False, "asset_only": False}})
    out.append({"title": "资产 QA 工具图（四格/三视图/九宫格 · asset_only，绝不进视频包）",
                "body": render_asset_prompt(project_dir, code, name, kind, "asset_qa_tool_prompt",
                                            {"tool_shape": "四格 2×2 / 三视图 / 九宫格"}),
                "meta": {"code": code, "kind": kind, "video_ready": False, "asset_only": True}})
    return out



# ─────────────── G2 D7：资产提示词校验 / 状态派生 ───────────────
_STYLE_SENTENCE_RE = re.compile(r"资产图画风句[：:]\s*(.+)")


def style_sentence(project_dir: str) -> str:
    """读 03-画风锁.md 的「资产图画风句」中文正文；没有中文返回空串。

    兼容标题 + 围栏、行内「资产图画风句：…」两种写法；STYLE 块是 H3 视频专用，
    绝不回退去读它，否则英文画风句会进入资产生图。
    """
    from studio_core import asset_prompt as ap

    style = ap.asset_style_reference(project_dir)
    if style:
        return style
    path = os.path.join(project_dir, "03-画风锁.md")
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = _STYLE_SENTENCE_RE.search(line.strip())
                if m:
                    value = m.group(1).strip().strip("`").strip()
                    if re.search(r"[\u4e00-\u9fff]", value):
                        return value
                    return ""
    except OSError:
        return ""
    return ""


def _strip_forbidden(text: str) -> tuple[str, list[str]]:
    fixed = []
    low = text.lower()
    for bad in ("8k", "ue5", "unreal engine 5"):
        if bad in low:
            text = re.sub(bad, "", text, flags=re.I)
            fixed.append("移除禁用词 %s" % bad)
    return re.sub(r"\s{2,}", " ", text).strip(), fixed


def validate_asset_prompt(project_dir: str, code: str, name: str, kind: str,
                          prompt: str) -> Dict[str, Any]:
    """确定性校验 + 可自动补的安全/画风句。

    `needs_input` 是必须来自原文/资产卡的字段（年龄锚、原文依据），缺失时调用方
    返回 422 字段清单，不许凭空生成。
    """
    from studio_core import asset_prompt as ap

    kind = (kind or "character").lower()
    text = (prompt or "").strip()
    missing, auto_fixed, needs_input = [], [], []

    block = ap.find_block(project_dir, kind, name, code)
    card = (block or {}).get("block") or ""
    if not block:
        needs_input.append("资产卡块")
    else:
        if "原文依据" not in card:
            needs_input.append("原文依据")
        if kind == "character" and "年龄锚" not in card:
            needs_input.append("年龄锚")

    text, fixed = _strip_forbidden(text)
    text = ap.strip_leading_english_style(text)
    auto_fixed.extend(fixed)
    if "浅景深" in text:
        text = text.replace("浅景深", "深景深")
        auto_fixed.append("浅景深替换为深景深")
    if "深景深" not in text:
        text += "\n深景深，边缘到边缘清晰。"
        auto_fixed.append("补深景深")
    if "曝光" not in text:
        text += "\n明亮均匀曝光。"
        auto_fixed.append("补曝光")
    if kind == "scene" and not any(x in text for x in ("无人", "no people", "No people")):
        text += "\n画面绝对无人，不出现任何角色或人体。"
        auto_fixed.append("补无人")
    if kind == "scene" and "16:9" not in text:
        text += "\n16:9，2048×1152。"
        auto_fixed.append("补母版规格")
    if not any(x in text.lower() for x in ("无文字", "零文字", "no text", "no labels", "no watermark")):
        text += "\n零文字、零标签、零水印。"
        auto_fixed.append("补无文字")
    style = style_sentence(project_dir)
    if style and style not in text:
        text += "\n" + style
        auto_fixed.append("补画风句")
    if kind == "character" and "3:4" not in text:
        text += "\n3:4，1536×2048，纯白 #FFFFFF。"
        auto_fixed.append("补母图规格")

    return {
        "ok": not needs_input,
        "missing": list(dict.fromkeys(missing + needs_input)),
        "auto_fixed": list(dict.fromkeys(auto_fixed)),
        "needs_input": list(dict.fromkeys(needs_input)),
        "text": text,
    }


def asset_state(project_dir: str, code: str, name: str = "", kind: str = "character") -> Dict[str, Any]:
    """资产状态单一派生：`video_ready = asset_media.video_ready(hero look)`。"""
    from studio_core import asset_media, asset_store
    from studio_core import asset_prompt as ap

    kind = (kind or "character").lower()
    state = ap.prompt_state(project_dir, code, name, kind)
    prompt_ready = state.get("state") == "ready"

    reg = _registry(project_dir)
    ident = _find_identity(reg, code, name)
    ref_registered = ident is not None
    look_uid = _look_uid_for_code(project_dir, code)

    has_image = False
    if look_uid:
        idx = asset_media.index(project_dir)
        has_image = any(
            bool(entries)
            for entries in (idx.get(look_uid) or {}).values()
        )
    ready = bool(look_uid and asset_media.video_ready(project_dir, look_uid))
    legacy = ready and not prompt_ready
    if ready:
        status = "video_ready"
    elif not prompt_ready:
        status = "needs_prompt"
    elif legacy:
        status = "legacy"
    else:
        status = "needs_input"
    return {
        "prompt_status": state.get("state", "missing"),
        "prompt_valid": prompt_ready,
        "image_exists": has_image,
        "ref_registered": ref_registered,
        "video_ready": ready,
        "legacy": legacy,
        "status": status,
    }