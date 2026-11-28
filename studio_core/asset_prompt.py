#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_prompt.py — 提取顺带生成资产提示词正文（`C-ASSET-PROMPT@1`）。

为什么是「模板渲染 + 模型只产语义字段」：
- 骨架块里已经写死了锚定三件套、四格板提示词、母图提示词等长静态正文；
  模型整块重写既费 token，又会改坏既有静态约束。
- `check_assets_lock` 的 A1~A6 是对**固定小节**的可执行判定，所以「补齐小节结构」
  必须是后端确定性工作；模型只负责语义内容（服装 6 条、英文锁、短锁、音色句、
  体型数字、场景空间句、道具形制与提示词）。
- 落盘单位是**整块**：要么全部占位被替换且预校验没有新增 FAIL，要么保持原占位。
  A7 对占位块只 WARN，因此没填完的块继续被 `is_placeholder_block` 跳过，
  不会把占位块变成一堆新 FAIL。

本模块只做三件事，不碰清单数据结构、不发号、不改接线单：
1. 挑出「本章出现且块里还有 `{{TODO_`」的资产；
2. 渲染整块 + `check_assets_lock.check_block` 预校验；
3. 原子写回（块外一个字不动）。

模型调用由编排层注入（`call_model`），本模块零网络、零图片、零付费。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


# A1-A6 判定与块切分（唯一一把尺）
from studio_core import check_assets_lock # noqa: E402
from studio_core import fsio # noqa: E402  文件读写唯一实现（叶子模块）
from studio_core.drama_format import (  # noqa: E402
    ASSET_FILE_FOR_KIND,
    ASSET_KIND_CN,
    entity_core,
    norm_name,
)

PROMPT_PHASE = "prompt"
PROMPT_BATCH_CHARACTER = "character"
PROMPT_BATCH_SCENE_PROP = "scene_prop"
PROMPT_BATCH_CHUNK_SIZE = 4

GROUP_KIND = "group"
GROUP_CN = "群像"
GROUP_FILE = "群像提示词.md"

# 资产类别 → 展示用中文（note 与 block 标题共用）。
# 群像卡不在 `drama_format.ASSET_KIND_CN` 里（那个表还喂着 `build_h3` / `check_delivery`
# 的块标题正则），所以本模块另拼一份带 group 的本地表——只影响提示词写回，不外溢。
KIND_CN_ITEM = dict(ASSET_KIND_CN)
KIND_CN_ITEM[GROUP_KIND] = GROUP_CN
FILE_FOR_KIND = dict(ASSET_FILE_FOR_KIND)
FILE_FOR_KIND[GROUP_KIND] = GROUP_FILE

GROUP_PLATE = (
    "群像定妆板，3 格横向并排：左格制式细节特写、中格 3~5 人合影、右格远景群像；\n"
    "16:9 横构图，2048×1152，50mm 无畸变，深景深、边缘到边缘清晰、明亮均匀曝光；\n"
    "%s；画面里禁止出现主角（主角走自己的 CHR-）；\n"
    "零文字、零标签、零水印。"
)
GROUP_NO_FACE_LINE = "合影与远景格不刻画个体五官，只保留统一制式、体态与配色"
GROUP_BAND_RE = re.compile(r"\d+\s*(?:[~～]|[-–—]|至)\s*\d+\s*人")
# v4：三格横拼只做资产 QA，视频默认投这一张单幅。两者同卡并列，别再拿三格去投 H3。
GROUP_SINGLE_PLATE = (
    "群像单幅母图，同一群人在同一空间内的 16:9 横构图；\n"
    "2048×1152，50mm 无畸变，深景深、边缘到边缘清晰、明亮均匀曝光；\n"
    "%s；画面里禁止出现主角（主角走自己的 CHR-）；\n"
    "零文字、零标签、零水印。"
)

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
PENDING_SUFFIX_RE = re.compile(r"[（(]\s*待填\s*[)）]\s*$")
TODO_MARK = "{{TODO_"

# 画风锁 / 原著的位置约定（与 studio、build_assets 同一口径）。
STYLE_BLOCK_FILE = "03-画风锁.md"
SOURCE_FILES = ("00-原著全文.txt", "00-原著章节.md")
# 分段拼接的标点粘连（「。，」「，。」「。。」「，，」）：只清同一行内的粘连，
# 换行本身是段边界，跨行清洗会把两个段落并成一团。
GLUE_RE = re.compile(r"[。，,；;、。][ \t]*[。，,；;、。]+")

# 账户级错误（SiliconFlow HTTP 402 余额不足）：充值前重试只会继续失败，
# fill_prompts 必须立即中止剩余批次，把「请充值」说给人听，而不是逐批重试。
ACCOUNT_BALANCE_RE = re.compile(
    r"API\s+HTTP\s*402\b|balance\s+is\s+insufficient|insufficient\s+balance|余额不足",
    re.I)
BALANCE_NOTE = "SiliconFlow 账户余额不足，请充值后重新提取"

# 题材设计语言（F1）：从 03-画风锁.md 推导题材，占位推导时给题材默认。
GENRE_PERIOD_RE = re.compile(r"玄幻|仙侠|武侠|古风|国风|古代|历史|宫廷|架空")
GENRE_MODERN_RE = re.compile(r"都市|现代|校园|科幻|未来|末日|赛博|机甲|职场")

# 提示词生成记录（Part D）：fill_prompts 成功写回后刷新 recorded_at，
# 失败路径不动，避免伪造「已更新」假象。
PROVENANCE_FILE = "asset_provenance.json"


def is_account_balance_error(exc: BaseException) -> bool:
    """HTTP 402 / 「account balance is insufficient」类账户级错误识别。

    SiliconFlowClient 对 HTTPError 的口径是 `RuntimeError("API HTTP 402: {body}")`，
    没有专用异常类型，这里按文案识别；body 里的 message 也兜进同一判定。
    """
    return bool(ACCOUNT_BALANCE_RE.search(str(exc)))


def _genre_of_project(project: str) -> str:
    """03-画风锁.md 里命中的题材词（最多取前两个，如「国风玄幻」）；没有返回空串。

    题材词从画风锁全文找（资产图画风句开头通常是「国风玄幻游戏美术…」）；
    周期题材优先于现代题材——两者同时出现按周期题材算（画风锁里写「现代」
    的说明文字不影响玄幻基调的判定优先级）。
    """
    text = _read_text(os.path.join(str(project or ""), STYLE_BLOCK_FILE))
    if not text:
        return ""
    for pattern in (GENRE_PERIOD_RE, GENRE_MODERN_RE):
        hits: List[str] = []
        for match in pattern.finditer(text):
            word = match.group(0)
            if word not in hits:
                hits.append(word)
            if len(hits) >= 2:
                break
        if hits:
            return "".join(hits)
    return ""


# 处境表达原则（T8 审美裁定固化；T9 补反派句；T10 补多样性/制服两句）：贫苦/落魄/劳作
# 只许进服装磨损、尘土、手部茧痕与神态，不许进五官骨相——五官按题材审美基线俊逸有
# 辨识度，禁怪异化；反派凶悍倨傲同样走神态与目光，不走横肉骨相。
CONDITION_PRINCIPLE = ("处境表达原则：贫苦/落魄/劳作等处境只用服装磨损、尘土、手部茧痕与"
                       "神态表达，不得丑化五官骨相；五官按题材审美基线保持俊逸有辨识度，"
                       "禁止怪异化描述（外翻耳、凸眼、病态肤色、苦相固化）；"
                       "反派角色同样适用：凶悍倨傲用神态与目光表达（倨傲/凌厉/讥诮/嚣张），"
                       "不由横肉骨相与怪异五官承担；反派也要五官端正俊朗，"
                       "特点允许来自骨架、疤痕与配饰；"
                       "人物多样性：骨相、五官、服饰三档在兄弟角色间必须互异，一眼可辨；"
                       "组织统一性：同宗门/家族成员共享制服元素，归属感能一眼看出")


def _genre_constraint_line(genre: str) -> str:
    """题材约束行（三路上下文 ① 路「无原文描写」分支的追加）：题材默认推导规则。

    任一题材分支统一追加处境表达原则（T8）：五官不丑化、不怪异化，
    落魄感只落在服装磨损/尘土/手部茧痕/神态上。
    """
    if not genre:
        return ""
    if GENRE_PERIOD_RE.search(genre):
        line = ("  - 题材默认（%s）：男性角色默认长发（束发/高马尾/散发按年龄与气质派生），"
                "短发仅限现代题材或原文写明；服装走题材内形制，"
                "禁现代便服（T恤/牛仔裤/西装）" % genre)
    elif GENRE_MODERN_RE.search(genre):
        line = ("  - 题材默认（%s）：发型与服装按当代/题材设定推导，"
                "禁古装形制（宽袍/束发冠/朝服玉带）" % genre)
    else:
        line = ("  - 题材默认（%s）：外观与服装按题材语境推导，不得混入其它题材的形制"
                % genre)
    return line + "；" + CONDITION_PRINCIPLE


def _extract_locks_from_row_and_block(kind: str, rendered_block: str, row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """从渲染后的内存块与模型行提取 `PromptLocks` 字段（只写 registry，不写 MD）。"""
    row = row or {}
    if kind == "character":
        face_sec = check_assets_lock.section(rendered_block, "外观")
        costume_sec = check_assets_lock.section(rendered_block, "服装")
        lock_sec = check_assets_lock.section(rendered_block, "英文外观锁")
        short_sec = check_assets_lock.section(rendered_block, "短锁")
        voice_sec = check_assets_lock.section(rendered_block, "音色句")
        master_sec = plain_prompt_text(check_assets_lock.section(rendered_block, "母图"))
        four_panel_sec = plain_prompt_text(check_assets_lock.section(rendered_block, "四格板"))
        anchor_sec = check_assets_lock.section(rendered_block, "锚定三件套")
        age_line = _anchor_value(anchor_sec, "年龄锚")
        body_line = _anchor_value(anchor_sec, "体型锚")
        hair_line = _anchor_value(anchor_sec, "发型锚")
        hair_combined = "\n".join(x for x in (
            f"年龄锚：{age_line}" if age_line else "",
            f"体型锚：{body_line}" if body_line else "",
            f"发型锚：{hair_line}" if hair_line else "",
        ) if x)
        return {
            "face": face_sec,
            "hair": hair_combined,
            "body": body_line,
            "outfit_form": costume_sec,
            "master_prompt": master_sec,
            "four_panel_prompt": four_panel_sec,
            "outfit_detail": lock_sec,
            "silhouette": short_sec,
            "voice": voice_sec,
            "behavior_cn": str(row.get("behavior_cn") or "").strip(),
            "behavior_en": str(row.get("behavior_en") or "").strip(),
            "fact_status": "confirmed",
        }
    if kind == "scene":
        master_sec = plain_prompt_text(check_assets_lock.section(rendered_block, "母图"))
        space_sec = check_assets_lock.section(rendered_block, "空间句")
        first_h3 = rendered_block.find("\n### ")
        header_part = "\n".join(rendered_block[:first_h3].splitlines()[1:]).strip() if first_h3 != -1 else _preamble(rendered_block)
        preamble_lines = [header_part] if header_part else []
        five = check_assets_lock.section(rendered_block, "母版五件事")
        if five:
            preamble_lines.append("### 母版五件事\n" + five)
        return {
            "face": "\n\n".join(preamble_lines),
            "outfit_form": master_sec,
            "outfit_detail": space_sec,
            "fact_status": "confirmed",
        }
    if kind == "prop":
        form_mat = check_assets_lock.section(rendered_block, "形态与材质")
        master_sec = plain_prompt_text(check_assets_lock.section(rendered_block, "提示词"))
        shape_sec = check_assets_lock.section(rendered_block, "形制句")
        first_h3 = rendered_block.find("\n### ")
        header_part = "\n".join(rendered_block[:first_h3].splitlines()[1:]).strip() if first_h3 != -1 else _preamble(rendered_block)
        return {
            "face": header_part,
            "outfit_detail": form_mat,
            "outfit_form": master_sec,
            "silhouette": shape_sec,
            "fact_status": "confirmed",
        }
    if kind == GROUP_KIND:
        body_part = check_assets_lock._group_body(rendered_block)
        plate_sec = plain_prompt_text(check_assets_lock.section(rendered_block, "群像板"))
        single_sec = plain_prompt_text(check_assets_lock.section(rendered_block, "群像单幅"))
        return {
            "face": body_part,
            "outfit_form": plate_sec,
            "silhouette": single_sec,
            "fact_status": "confirmed",
        }
    return {"outfit_form": plain_prompt_text(rendered_block), "fact_status": "confirmed"}


def _persist_prompt_locks(
    project: str,
    kind: str,
    name: str,
    code: str,
    locks_patch: Dict[str, Any],
) -> int:
    """将提示词锁写入 `assets/.asset_list.json` v2（单一真源）；不写 `.md` 文件。"""
    from studio_core import asset_codes, asset_store
    from studio_core.contracts import PromptLocks

    # 生图母图只收中文：即使模型把英文 STYLE 句抄进 master_prompt，
    # 也在写回前确定性剥掉，避免英文进入资产档案和后续出图。
    locks_patch = dict(locks_patch or {})
    if str(locks_patch.get("outfit_form") or "").strip():
        locks_patch["outfit_form"] = strip_leading_english_style(locks_patch["outfit_form"])
    if str(locks_patch.get("master_prompt") or "").strip():
        locks_patch["master_prompt"] = strip_leading_english_style(locks_patch["master_prompt"])
    locks_patch["updated_at"] = asset_store._now_iso()

    reg = asset_store.load_registry(project, strict=False)
    target_ident = None
    clean_code = str(code or "").strip().upper()
    if clean_code:
        for ident in reg.identities.values():
            if ident.base_code == clean_code:
                target_ident = ident
                break
    if target_ident is None and name:
        for ident in reg.identities.values():
            if _same_entity(ident.canonical_name, name):
                target_ident = ident
                break

    ops: List[Dict[str, Any]] = []
    if target_ident is not None:
        existing = target_ident.prompt_locks.model_dump() if target_ident.prompt_locks else {}
        merged = {**existing, **locks_patch}
        # 模型未提供行为锁时，从持久 traits 确定性回填（已定稿值不覆盖）
        if str(kind or "") == "character" and target_ident.traits:
            synth = compile_behavior_locks(target_ident)
            if not str(merged.get("behavior_cn") or "").strip() and synth["behavior_cn"]:
                merged["behavior_cn"] = synth["behavior_cn"]
            if not str(merged.get("behavior_en") or "").strip() and synth["behavior_en"]:
                merged["behavior_en"] = synth["behavior_en"]
        PromptLocks.model_validate(merged)
        ops.append({
            "op": "update_identity",
            "entity_id": target_ident.entity_id,
            "patch": {"prompt_locks": merged},
        })
    else:
        try:
            _eid_hint, base_code, _vt, _n = asset_codes.normalize(clean_code or name)
        except Exception:
            prefix = {"character": "CHR", "scene": "SCN", "prop": "PRP", "group": "GRP"}.get(kind, "CHR")
            seq = sum(1 for i in reg.identities.values() if i.base_code.startswith(prefix)) + 1
            base_code = f"{prefix}-{seq:03d}"
        eid = asset_codes.entity_id_for(base_code)
        if eid in reg.identities:
            existing = reg.identities[eid].prompt_locks.model_dump() if reg.identities[eid].prompt_locks else {}
            merged = {**existing, **locks_patch}
            ops.append({"op": "update_identity", "entity_id": eid, "patch": {"prompt_locks": merged}})
        else:
            PromptLocks.model_validate(locks_patch)
            ops.append({
                "op": "add_identity",
                "entity_id": eid,
                "base_code": base_code,
                "kind": kind if kind in ("character", "scene", "prop", "group", "voice") else "character",
                "canonical_name": name or base_code,
                "no_portrait": (kind == "voice"),
                "prompt_locks": locks_patch,
            })
            if kind != "voice":
                ops.append({
                    "op": "add_look",
                    "entity_id": eid,
                    "variant_type": "base",
                    "label": "常服" if kind == "character" else ("主景" if kind == "scene" else "默认"),
                    "from": {"chapter": 1},
                    "design_text": str(locks_patch.get("outfit_form") or locks_patch.get("face") or "")[:300],
                })
    resp = asset_store.mutate_batch(project, expected_revision=reg.revision, ops=ops, actor="asset_prompt")
    return int(resp.revision)


# ─────────────── 块定位 ───────────────
def _strip_pending(name: Any) -> str:
    """`林晚（待填）` → `林晚`。补块用 pending=True 建标题，匹配时必须剥掉。"""
    return PENDING_SUFFIX_RE.sub("", str(name or "").strip()).strip()


def _same_entity(left: Any, right: Any) -> bool:
    """块标题与清单名是否指向同一实体：归一全等，或实体核心名相等。"""
    a, b = _strip_pending(left), _strip_pending(right)
    na, nb = norm_name(a), norm_name(b)
    if na and na == nb:
        return True
    ca, cb = entity_core(a), entity_core(b)
    return bool(ca and cb and ca == cb)


def _blocks(text: str) -> List[Dict[str, Any]]:
    """按 `## 角色/场景/道具：` 切块，带起止位置（替换整块用）。"""
    out: List[Dict[str, Any]] = []
    heads = list(check_assets_lock.NAME_H2.finditer(text))
    for i, match in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        kind = match.group(0).lstrip("#").split("：")[0].split(":")[0].strip()
        out.append({
            "kind": kind,
            "name": match.group(1),
            "start": match.start(),
            "end": end,
            "block": text[match.start():end],
        })
    return out


def _find_block(text: str, kind_zh: str, name: Any) -> Optional[Dict[str, Any]]:
    for entry in _blocks(text):
        if entry["kind"] == kind_zh and _same_entity(entry["name"], name):
            return entry
    return None


def _read_text(path: str) -> str:
    return fsio.read_text(path, swallow_decode=True)



# ─────────────── 目标筛选 ───────────────
def _as_positive_int(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 1 else None


def _parse_positive_int_like(value: Any) -> Optional[int]:
    parsed = _as_positive_int(value)
    if parsed is not None:
        return parsed
    raw = str(value or "").strip()
    if re.match(r"^-\d", raw):
        return None
    match = re.search(r"\d+(?:\.\d+)?", raw)
    if not match:
        return None
    parsed = int(round(float(match.group(0))))
    return parsed if parsed > 0 else None


def _parse_positive_float_like(value: Any) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = 0.0
    if parsed <= 0:
        raw = str(value or "").strip()
        if re.match(r"^-\d", raw):
            return 0.0
        match = re.search(r"\d+(?:\.\d+)?", raw)
        if not match:
            return 0.0
        parsed = float(match.group(0))
    return parsed if parsed > 0 else 0.0


def _appears_in_chapter(item: Dict[str, Any], chapter: int) -> bool:
    """本章出现：`chapters` 含 chapter，或 `first_chapter == chapter`（await 首次出现那条）。"""
    first = _as_positive_int(item.get("first_chapter"))
    if first == chapter:
        return True
    for value in item.get("chapters") or []:
        if _as_positive_int(value) == chapter:
            return True
    return False


def _sorted_items(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = [it for it in (data or {}).get("items") or [] if isinstance(it, dict)]
    return sorted(items, key=lambda it: str(it.get("code") or ""))


def _targets_detail(project: str, data: Dict[str, Any], chapter: int,
                    force: bool = False
                    ) -> Tuple[List[Dict[str, str]], List[str]]:
    """从 registry (+ `asset_render.render_asset_block`) 或遗留上下文筛选待填提示词的资产。"""
    from studio_core import asset_render, asset_store

    target_chapter = _as_positive_int(chapter)
    if target_chapter is None:
        return [], []

    reg = asset_store.load_registry(project, strict=False)
    if reg.identities:
        targets: List[Dict[str, str]] = []
        seen: set[str] = set()
        for ident in sorted(reg.identities.values(), key=lambda x: x.base_code):
            if ident.merged_into or ident.status != "active" or ident.kind == "voice" or ident.no_portrait:
                continue
            code = ident.base_code
            if code in seen:
                continue
            looks = [lk for lk in reg.looks.values() if lk.entity_id == ident.entity_id]
            in_chap = (not looks) or any(int(lk.from_point.chapter) <= target_chapter for lk in looks)
            if not in_chap:
                continue
            rendered = asset_render.render_asset_block(project, ident, looks, registry=reg)
            is_pending = TODO_MARK in rendered or (ident.kind == "scene" and "### 母版五件事" not in rendered)
            if not force and not is_pending:
                continue
            seen.add(code)
            targets.append({"code": code, "kind": ident.kind, "name": ident.canonical_name})
        return targets, []

    return [], []


def prompt_targets(project: str, data: Dict[str, Any], chapter: int,
                   force: bool = False) -> List[Dict[str, str]]:
    """本章出现、且对应块仍含 `{{TODO_` 的资产 → `[{code, kind, name}]`（按 code 升序）。"""
    targets, _missing = _targets_detail(project, data, chapter, force=force)
    return targets


def plain_prompt_text(text: Any) -> str:
    """把提示词块里的 Markdown 代码围栏剥成纯文本。

    `.assets/*.md` 保留围栏是给人和编辑器看的格式；API / 剪贴板 / 任务详情
    只能拿到正文。历史数据里 ` ```text ` 与正文同块很常见，读侧统一归一化，
    不依赖调用方各自再写一遍清洗逻辑。
    """
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""
    # 只删「整行就是围栏」的行，保留围栏前后的正文；不假设提示词只有一个代码块。
    raw = re.sub(r"(?m)^\s*```[^\n]*\n?", "", raw)
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def prompt_state(project: str, code: str, name: str, kind: str) -> Dict[str, str]:
    """资产块提示词状态：优先从 registry + `asset_render` 派生，不再依赖 MD 写回。"""
    from studio_core import asset_render, asset_store

    kind = str(kind or "").strip()
    if kind not in FILE_FOR_KIND:
        return {"state": "missing", "master_prompt": "", "block_title": ""}

    reg = asset_store.load_registry(project, strict=False)
    if reg.identities:
        # 先按 kind + 图号精确取，再按同 kind 同名取；不能只按名字，
        # 否则退役的 CHR-006「古神塔」会遮蔽 SCN-003「古神塔」的提示词。
        ident = next(
            (
                i
                for i in reg.identities.values()
                if i.kind == kind and code and i.base_code == str(code).upper()
            ),
            None,
        )
        if ident is None:
            clean_code = str(code or "").strip().upper()
            matched_look = (
                next(
                    (
                        lk
                        for lk in reg.looks.values()
                        if clean_code and lk.look_id.upper() == clean_code and lk.status != "retired"
                    ),
                    None,
                )
                if clean_code
                else None
            )
            if matched_look is not None and matched_look.variant_type != "base":
                parent_ident = reg.identities.get(matched_look.entity_id)
                if parent_ident is None or parent_ident.kind != kind:
                    return {"state": "missing", "master_prompt": "", "block_title": ""}
                parent_master = ""
                if parent_ident.prompt_locks:
                    parent_master = plain_prompt_text(parent_ident.prompt_locks.master_prompt) or plain_prompt_text(
                        parent_ident.prompt_locks.outfit_form
                    )
                composed = _compose_variant_look_prompt(
                    parent_master,
                    matched_look.label,
                    matched_look.variation_text,
                    matched_look.design_text,
                    str(getattr(matched_look, "master_prompt", "") or ""),
                )
                return {
                    "state": "ready" if composed else "pending",
                    "master_prompt": composed,
                    "block_title": (f"{parent_ident.canonical_name}·{matched_look.label}" if matched_look.label else matched_look.look_id),
                }
            ident = next(
                (
                    i
                    for i in reg.identities.values()
                    if i.kind == kind
                    and i.status == "active"
                    and not i.merged_into
                    and name
                    and _same_entity(i.canonical_name, name)
                ),
                None,
            )
        if ident is None:
            return {"state": "missing", "master_prompt": "", "block_title": ""}
        block = asset_render.render_asset_block(project, ident, registry=reg)
        state = "pending" if TODO_MARK in block else "ready"
        master = ""
        if ident.prompt_locks:
            master = plain_prompt_text(ident.prompt_locks.master_prompt) or plain_prompt_text(
                ident.prompt_locks.outfit_form
            )
        master = strip_leading_english_style(master)
        return {
            "state": state,
            "master_prompt": master,
            "block_title": ident.canonical_name,
        }

    return {"state": "missing", "master_prompt": "", "block_title": ""}


# ─────────────── 渲染工具 ───────────────
def _preamble(block: str) -> str:
    """块标题行之后紧接的引用块（`>` 行）。

    丢弃含「待填」「占位」的说明行：骨架补块会写「补块占位，待填」，
    提示词已经生成后不该再留着这句话误导用户。
    """
    lines = block.splitlines()
    body: List[str] = []
    for line in lines[1:]:
        stripped = line.strip()
        if stripped.startswith("### "):
            break
        if stripped.startswith(">"):
            body.append(line)
        elif body and stripped:
            break
    kept = [line for line in body if "待填" not in line and "占位" not in line and TODO_MARK not in line]
    text = "\n".join(kept).strip()
    return text


def _anchor_value(section_text: str, key: str) -> str:
    match = re.search(r"(?m)^\s*" + re.escape(key) + r"\s*[：:]\s*(.+?)\s*$", section_text or "")
    return match.group(1).strip() if match else ""


def _strip_measure(text: str) -> str:
    """去掉体型句里的身高/头身比数字：比例只保留「体型锚：身高约 Ncm，头身比 M」这一处。"""
    out = re.sub(r"[，,、]?\s*约?\s*\d{2,3}\s*cm", "", str(text or ""))
    out = re.sub(r"[，,、]?\s*头身比\s*[\d.]+", "", out)
    return out.strip(" ，,、。；;")


def _circled_lines(values: Any, expected: int = 0) -> List[str]:
    """模型给的列表 → 「① 内容」逐行；不足 `expected` 条返回空列表（放弃该块）。"""
    if not isinstance(values, list):
        return []
    lines: List[str] = []
    for index, raw in enumerate(values[:len(CIRCLED)]):
        text = str(raw or "").strip()
        if not text:
            return []
        text = re.sub("^[%s]\\s*" % CIRCLED, "", text)
        lines.append("%s %s" % (CIRCLED[index], text))
    if expected and len(lines) != expected:
        return []
    return lines if lines else []


def _normalize_grid(values: Any) -> List[str]:
    """九宫格要素逐行；不足 9 条只写现有条目（不编造缺的格子）。"""
    return _circled_lines(values)[:9]


def _text_field(row: Dict[str, Any], key: str) -> str:
    return str(row.get(key) or "").strip()


def _is_finalized_face(face_text: str) -> bool:
    """外观小节是否已是定稿 10 项（占位待填行没有 ①~⑩ 圈号条目，与 A1 同一把尺）。"""
    text = (face_text or "").strip()
    return bool(text) and len(check_assets_lock._items(text)) == check_assets_lock.FACE_ITEMS


def _strip_punct_glue(text: str) -> str:
    """清理分段拼接产生的标点粘连：「。，」「，。」「。。」「，，」归一为一个标点。

    归一方向：粘连序列里含句号则收束为句号，否则保留首标点。
    """
    def _norm(match: "re.Match") -> str:
        seq = match.group(0)
        return "。" if "。" in seq else seq[0]

    return GLUE_RE.sub(_norm, str(text or ""))


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASSET_STYLE_HEADING_RE = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]*[^\n]*资产图画风句[^\n]*"
    r"|\*\*[^\n]*资产图画风句[^\n]*\*\*)[^\n]*$")


def _cjk_count(text: str) -> int:
    return len(_CJK_RE.findall(text or ""))


def strip_leading_english_style(text: str) -> str:
    """删掉生图提示词开头的英文 STYLE 句，只留中文正文。

    历史上的资产母图提示词把 H3 的英文 STYLE 块抄到了开头
    （`Stylized next-gen game CG, ...`），后面才是中文正文。生图块必须只产中文，
    英文只能留在 H3 的英文外观锁 / 空间句 / 形制句里。

    只在前缀至少 20 个 ASCII 字符、且后面确实出现汉字时裁剪，
    避免把 `PBR 材质`、`16:9 横构图`、`1:1 纯白背景` 这类短前缀误删。
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    first_cjk = _CJK_RE.search(raw)
    if first_cjk is None or first_cjk.start() < 20:
        return raw
    prefix = raw[: first_cjk.start()]
    if not re.match(r"^[A-Za-z]", prefix):
        return raw
    if not re.fullmatch(r"[A-Za-z0-9 \t\r\n,.;:%+\-–—/()'’×]*", prefix):
        return raw
    # `Stylized ... . 1:1 纯白背景`：英文句后紧跟的比例/技术短词属于中文正文，
    # 不能跟着英文前缀一起删掉。
    spec_tail = re.search(r"((?:\d+:\d+|PBR|CG|3D|8K|4K)\s*)$", prefix, re.I)
    keep = spec_tail.group(1) if spec_tail else ""
    return (keep + raw[first_cjk.start():]).lstrip(" \t\r\n,.;:，。；：、")


def _compose_variant_look_prompt(
    parent_master: str,
    label: str,
    variation_text: str = "",
    design_text: str = "",
    explicit_master: str = "",
) -> str:
    """非 base 造型/子空间提示词统一派生：优先自定义正文，其次在父身份母图基础上追加子造型限定。"""
    explicit = strip_leading_english_style(plain_prompt_text(explicit_master))
    if explicit:
        return explicit
    base = strip_leading_english_style(plain_prompt_text(parent_master))
    if not base:
        return ""
    clean_label = str(label or "").strip()
    detail = str(variation_text or design_text or "").strip()
    if not clean_label and not detail:
        return base
    if detail and clean_label and detail != clean_label:
        clause = f"子造型/子空间限定：{clean_label}，{detail}"
    else:
        clause = f"子造型/子空间限定：{clean_label or detail}"
    return f"{base.rstrip('；;。.')}；{clause}。"


def asset_style_reference(project: str) -> str:
    """03-画风锁.md 的「资产图画风句」正文（中文，压成一行）；缺失返回空串。

    资产图与 H3 是两套画风参数：资产句只给白底图（深景深/明亮均匀/无雾），
    STYLE 块只给 H3 镜头（可浅景深/侧逆光/体积光）。资产生图**绝不注入 STYLE 块**，
    否则模型会把 `Stylized next-gen game CG / low-angle / shallow depth` 原样抄进母图。

    兼容「资产图画风句」写两段的情况（英文段 + 含汉字段）：取汉字最多的那段；
    只有英文段时返回空串，宁可不给画风参考，也不把英文喂进生图提示词。
    """
    text = _read_text(os.path.join(str(project or ""), STYLE_BLOCK_FILE))
    if not text:
        return ""
    head = _ASSET_STYLE_HEADING_RE.search(text)
    if not head:
        return ""
    fence = re.search(r"```[^\n]*\n([\s\S]*?)```", text[head.end():])
    if not fence:
        return ""
    body = fence.group(1).strip()
    if "待填" in body:
        return ""
    paragraphs = [re.sub(r"\s+", " ", part).strip()
                  for part in re.split(r"\n\s*\n", body) if part.strip()]
    if not paragraphs:
        return ""
    chinese = [part for part in paragraphs if _CJK_RE.search(part)]
    if not chinese:
        return ""
    return max(chinese, key=_cjk_count)


def _style_reference(project: str) -> str:
    """兼容旧调用名：资产生图只取「资产图画风句」，不再回退英文 STYLE 块。"""
    return asset_style_reference(project)


def _load_source_text(project: str) -> str:
    """项目原著全文（00-原著全文.txt / 00-原著章节.md 先命中先用）；没有返回空串。"""
    for filename in SOURCE_FILES:
        text = _read_text(os.path.join(str(project or ""), filename))
        if text.strip():
            return text
    return ""


def _source_excerpt(source_text: str, name: str, limit: int = 160) -> str:
    """原著里含该角色名的第一段（截断）；没有原文依据返回空串。"""
    key = norm_name(name)
    core = entity_core(name)
    for para in re.split(r"\n\s*\n", str(source_text or "")):
        para = para.strip()
        if not para:
            continue
        normalized = norm_name(para)
        if (key and key in normalized) or (core and core in normalized):
            return para[:limit]
    return ""


def _scene_source_excerpt(source_text: str, name: str, limit: int = 240) -> str:
    """原著里含该场景名或地标词的环境描写段落（截断）；没有返回空串。"""
    if not source_text or not name:
        return ""
    candidates = [name, entity_core(name)]
    for part in re.split(r"[·\s/、_-]+", name):
        part = part.strip()
        if len(part) >= 2 and part not in candidates:
            candidates.append(part)
    for para in re.split(r"\n\s*\n", str(source_text or "")):
        para = para.strip()
        if not para:
            continue
        if para.startswith(("“", '"', "「")):
            continue
        normalized = norm_name(para)
        for cand in candidates:
            if cand and norm_name(cand) in normalized:
                return para[:limit]
    return ""



def _occupied_signature_features(char_text: str) -> List[Tuple[str, str]]:
    """全项目角色块的标志性特征 → [(块名, 特征)]；占位块（无 ⑨ 行）自然缺席。"""
    out: List[Tuple[str, str]] = []
    for entry in _blocks(str(char_text or "")):
        if entry["kind"] != "角色":
            continue
        items = check_assets_lock._items(check_assets_lock.section(entry["block"], "外观"))
        signature = next((val for _ch, label, val in items if "标志性特征" in label), "")
        if signature:
            out.append((entry["name"].strip(), signature))
    return out


# R1 静态白底定妆上下文的体征过滤：静态可观测道具/体表标记可进，
# 动态运动词（走路/一瘸一拐/挥舞）严禁进 R1——运动学锚只走分镜与视频编译阶段。
_R1_PROP_NOUN_RE = re.compile(r"木拐|拐杖|单拐|双拐|轮椅|义肢|假肢|导盲杖|盲杖|墨镜|眼罩|氧气瓶|助行器")
_R1_MOTION_RE = re.compile(r"走|步|行|跑|奔|迈|踏|冲|退|拖|挥|举|起立|起身|移动|步态|步幅|发力|重心|拖拽")
_R1_VOCAL_STATIC_RE = re.compile(r"哑|失声|失语|闭口|无声|口型")


def _trait_static_cues(traits: Any) -> List[str]:
    """活跃 traits → R1 静态可观测线索（只留静态项，剥掉动态运动描写）。"""
    out: List[str] = []
    seen: set = set()
    for t in traits or ():
        label = str(getattr(t, "label_cn", "") or "").strip()
        if not label:
            continue
        visual = str(getattr(t, "visual_cue_cn", "") or "").strip()
        category = str(getattr(t, "category", "") or "")
        if category == "prop_dependency":
            nouns = _R1_PROP_NOUN_RE.findall(label) or _R1_PROP_NOUN_RE.findall(visual)
            cue = ("随身%s" % nouns[0]) if nouns else ("随身" + label)
        elif category == "gait_disability":
            nouns = _R1_PROP_NOUN_RE.findall(label) or _R1_PROP_NOUN_RE.findall(visual)
            cue = ("手握%s上端" % nouns[0]) if nouns else ""
        elif category == "vocal_speech":
            cue = "闭口神态（不张口说话）" if _R1_VOCAL_STATIC_RE.search(label) else ""
        else:
            cue = label if not _R1_MOTION_RE.search(label) else ""
        if not cue or cue in seen:
            continue
        seen.add(cue)
        out.append(cue)
    return out


def compile_behavior_locks(ident: Any, chapter: Optional[int] = None) -> Dict[str, str]:
    """从持久 traits 确定性合成 `behavior_cn` / `behavior_en`（无 traits 返回空值）。

    定妆行为锁是全周期状态：默认取 `clear is None` 的持久特征；显式传 `chapter`
    时按 `[since, clear)` 区间取当章活跃 traits。短语截前 3 条防膨胀。
    """
    from studio_core import asset_timeline

    traits = list(getattr(ident, "traits", None) or [])
    if chapter is not None:
        traits = asset_timeline.resolve_active_traits_for_entity(ident, int(chapter))
    else:
        traits = [t for t in traits if t.clear is None]
    cue_cn: List[str] = []
    kin_en: List[str] = []
    for t in traits:
        cue = str(getattr(t, "visual_cue_cn", "") or "").strip() or str(getattr(t, "label_cn", "") or "").strip()
        if cue and cue not in cue_cn:
            cue_cn.append(cue)
        en = str(getattr(t, "kinematic_en", "") or "").strip()
        if en and en not in kin_en:
            kin_en.append(en)
    return {"behavior_cn": "；".join(cue_cn[:3]), "behavior_en": "; ".join(kin_en[:3])}


def _identity_context_line(reg: Any, code: str, name: str, limit: int = 200, chapter: int = 1) -> str:
    """registry 身份设定行（base 造型 design_text + 活跃 marks + 静态体征线索）。

    只有名字的身份不构成设定信息，交回「无原文描写」分支由模型按题材推导。
    R1 静态白底上下文只放静态可观测项（助行器/体表标记/闭口神态）；
    涉及 `requires_full_body` 的 traits 追加 R2 全身图静态部位提示。
    """
    from studio_core import asset_timeline

    ident = next((it for it in getattr(reg, "identities", {}).values()
                  if str(it.base_code) == str(code or "")
                  or _same_entity(it.canonical_name, name)), None)
    if ident is None:
        return ""
    look = next((lk for lk in getattr(reg, "looks", {}).values()
                 if lk.entity_id == ident.entity_id and lk.variant_type == "base"
                 and lk.status == "active"), None)
    chapter_no = _as_positive_int(chapter) or 1
    parts: List[str] = []
    design = str(getattr(look, "design_text", "") or "").strip()
    if design and not _same_entity(design, ident.canonical_name):
        parts.append(design)
    active_mark_rows = asset_timeline.active_marks(reg, ident.entity_id, look, chapter_no)
    marks = "、".join(str(m.label).strip() for m in active_mark_rows if str(m.label).strip())
    if marks:
        parts.append("痕迹：" + marks)
    traits = asset_timeline.resolve_active_traits_for_entity(ident, chapter_no)
    static_cues = _trait_static_cues(traits)
    if static_cues:
        parts.append("静态体征（必须体现在外观与随身器上）：" + "、".join(static_cues))
    if any(getattr(t, "requires_full_body", False) for t in traits):
        parts.append(
            "全身比例图（R2）必须呈现相关静态部位与助行器结构"
            "（如拐杖拄地受力、裤管空荡或轮椅座架），不得补全健康双腿")
    voice = ""
    pl = getattr(ident, "prompt_locks", None)
    if pl is not None:
        voice = str(getattr(pl, "voice", "") or "").strip()
    if voice:
        parts.append("音色：" + voice)
    if not parts:
        return ""
    return ("%s（%s）" % (ident.canonical_name, "；".join(parts)))[:limit]


def _character_context_lines(face: str, siblings: List[Tuple[str, str]],
                             identity_line: str, excerpt: str,
                             genre: str = "") -> List[str]:
    """角色条目的三路填槽上下文（契约 C-ASSET-CTX@1）。

    ① 身份/行为依据（registry 身份设定 + 原著片段，两者皆无时给差异化推导指令）；
    ② 兄弟角色已占用特征 + 禁重复指令（单角色项目整段跳过）；
    ③ 外观指令：占位块不再表述为「已定稿」，改为推导独有外观 10 项；
       已定稿块（旧项目）保持原回喂行为，英文锁覆盖口径不变。
    `genre` 非空且无原文描写时追加题材约束段：玄幻/古风男性默认长发，
    短发仅限现代题材或原文写明（原文 > 题材默认，有原文时不追加）。
    """
    lines: List[str] = []
    lines.append("  ① 身份/行为依据：")
    if identity_line:
        lines.append("  - 身份设定：%s" % identity_line)
    if excerpt:
        lines.append("  - 原著片段：%s" % excerpt)
    if not identity_line and not excerpt:
        lines.append("  - 无原文描写：按角色身份/年龄/剧本行为推导该角色独有的外观与气质，"
                     "不得套用任何通用脸")
        genre_line = _genre_constraint_line(genre)
        if genre_line:
            lines.append(genre_line)
    if siblings:
        lines.append("  ② 兄弟角色已占用特征（角色间多样性三档："
                     "①骨相+五官组合必须互异——脸型×眉×眼×唇的整体搭配"
                     "不得沿用任何兄弟角色的组合；"
                     "②服饰形制与主色必须互异（同组织制式成员除外，见下条制服规则）；"
                     "③标志性特征必须因人而异，禁用与任何兄弟角色相同的表述）：")
        lines.extend("  - %s：%s" % (sib_name, sig) for sib_name, sig in siblings)
        lines.append("  组织制服统一：若原著有该组织/门派的制服描写，照原文执行且成员共享；"
                     "若兄弟角色已定稿服饰属同一组织制式（依据角色身份词或原文判定，"
                     "如同宗门弟子/同家族），新角色的制服形制、主色与标识配饰"
                     "须与组织制式一致，不得另起炉灶；同组织内的个性差异只用发型、"
                     "识别特征与非制服配饰表达；不同阶层（如杂役/外门/内门）允许形制与材质差异，"
                     "但应保持同一组织的主色系与标识元素")
    if _is_finalized_face(face):
        lines.append("  已定稿外观 10 项（英文锁必须覆盖这些特征）：")
        lines.extend("  " + line.strip() for line in face.strip().splitlines() if line.strip())
    else:
        lines.append("  ③ 外观 10 项尚无定稿：推导并给出该角色独有的外观 10 项"
                     "（appearance 字段恰好 10 条、编号 ①~⑩），"
                     "标志性特征不得与②里任何一人相同")
    return lines


# ─────────────── 块模板（契约 C-ASSET-PROMPT@1 的写回形状） ───────────────
def _master_prompt_piece(text: Any) -> str:
    value = re.sub(r"^[①②③④⑤⑥⑦⑧⑨⑩]\s*", "", str(text or "").strip())
    value = re.sub(r"\{\{TODO_[^}]*\}\}", "", value)
    value = re.sub(r"8k|ue5", "", value, flags=re.I)
    value = value.replace("浅景深", "深景深").replace("待填槽", "")
    return re.sub(r"\s+", " ", value).strip(" ；;，,。")


def _compose_character_master_prompt(
    project: str,
    code: str,
    name: str,
    age: int,
    gender: str,
    body_sentence: str,
    hair: str,
    appearance_lines_or_text: Any,
    costume_lines: Any,
    static_traits: Optional[Sequence[str]] = None,
) -> str:
    appearance = (
        str(appearance_lines_or_text or "").splitlines()
        if isinstance(appearance_lines_or_text, str)
        else list(appearance_lines_or_text or [])
    )
    costume = str(costume_lines or "").splitlines() if isinstance(costume_lines, str) else list(costume_lines or [])
    face_parts: List[str] = []
    for marker in ("⑩", "⑨", "①", "③"):
        line = next((str(item or "") for item in appearance if str(item or "").lstrip().startswith(marker)), "")
        cleaned = _master_prompt_piece(line)
        if cleaned and cleaned not in face_parts:
            face_parts.append(cleaned)
    details = face_parts + [
        cleaned for item in costume
        if (cleaned := _master_prompt_piece(item))
    ]
    details.extend(
        cleaned for item in static_traits or []
        if (cleaned := _master_prompt_piece(item))
    )
    style = _master_prompt_piece(asset_style_reference(project))
    lead = "，".join(
        _master_prompt_piece(part)
        for part in (name, f"{age}岁", gender, body_sentence, hair)
        if _master_prompt_piece(part)
    )
    middle = ("；" + "；".join(dict.fromkeys(details))) if details else ""
    prefix = f"{style}；" if style else ""
    return _strip_punct_glue(
        f"{prefix}{lead}{middle}。3:4 正面半身定妆照，姿态中性居中站姿，脸部占画面上三分之一，"
        "柔和正面主光，光比 1:2，85mm 中长焦，深景深，纯白背景（#FFFFFF），"
        "背景无渐变、无投影、无多余人物、无道具、无文字、无水印。"
    )


def _render_character(code: str, name: str, block: str, row: Dict[str, Any],
                      project: str = "", static_traits: Optional[Sequence[str]] = None
                      ) -> Tuple[Optional[str], str]:
    """角色块：静态正文取自骨架原文，语义字段取自模型行。

    外观 10 项两路来源（克隆根治，R4）：块里是定稿 10 项 → 照抄（兼容旧块与
    人工定稿）；块里是占位待填槽（`build_assets._stub_char` 产出）→ 必须用模型
    推导的 `appearance` 10 条，绝不把占位文字当「已定稿」抄进成品。
    """
    face = check_assets_lock.section(block, "外观")
    four_panel = check_assets_lock.section(block, "四格板")
    master = check_assets_lock.section(block, "母图")
    anti_drift = check_assets_lock.section(block, "反漂移")
    anchor = check_assets_lock.section(block, "锚定三件套")
    if not four_panel.strip() or not master.strip():
        return None, "块里缺静态小节（四格板 / 母图），保留占位等人工补写"

    if _is_finalized_face(face):
        face_text = face.strip()
    else:
        appearance = _circled_lines(row.get("appearance"),
                                    expected=check_assets_lock.FACE_ITEMS)
        if not appearance:
            return None, ("外观 10 项仍是占位待填，模型行缺 appearance 10 条"
                          "（按角色身份推导的独有外观）")
        face_text = "\n".join(appearance)

    costume = _circled_lines(row.get("costume"), expected=6)
    if not costume:
        return None, "服装 6 项不齐"

    appearance_lock = _text_field(row, "appearance_lock")
    short_lock = _text_field(row, "short_lock")
    voice = _text_field(row, "voice")
    if not appearance_lock or not short_lock or not voice:
        return None, "英文外观锁 / 短锁 / 音色句有空项"

    height = _parse_positive_int_like(row.get("height_cm"))
    age = _parse_positive_int_like(row.get("age"))
    head_ratio = _parse_positive_float_like(row.get("head_ratio"))
    if height is None or age is None or head_ratio <= 0:
        return None, "身高 / 头身比 / 年龄缺失或不是正数"

    gender = _anchor_value(anchor, "性别锚") or "面部线条清晰"
    gender = gender.replace("待定", "").strip("（）() ") or "面部线条清晰"
    hair = _anchor_value(anchor, "发型锚") or "发型整洁利落"
    hair = hair.replace("待定", "").strip("（）() ") or "发型整洁利落"
    body = _strip_measure(_anchor_value(anchor, "体型锚"))

    preamble = _preamble(block) or (
        "> 图号 %s ｜ 分级 B ｜ 画风：同 `03-画风锁.md` STYLE 块" % code)
    body_sentence = "身高约 %dcm，头身比 %s" % (height, _format_number(head_ratio))
    if body:
        body_sentence += "，" + body
    if (
        not master.strip()
        or TODO_MARK in master
        or "按块内内容落进画面" in master
        or "按锚定三件套与设定" in master
    ):
        master = _compose_character_master_prompt(
            project, code, name, age, gender, body_sentence, hair,
            face_text, costume, static_traits,
        )
    short_lock = short_lock.strip()
    r2_prompt = ("3:4 角色单图，同一角色，3/4 侧脸或全身单图二选一；"
                 "1536×2048，纯白背景 #FFFFFF、深景深、柔光、无手部遮挡、无文字水印；"
                 "只锁身形/侧面/背面，不重画脸，不改服装、发型与标志性特征。%s"
                 % ((" 短锁：" + short_lock) if short_lock else ""))

    rendered = (
        "## 角色：%s\n\n%s\n\n"
        "### 锚定三件套 + 发型锚\n"
        "年龄锚：%d 岁\n"
        "性别锚：%s\n"
        "体型锚：%s\n"
        "发型锚：%s\n\n"
        "### 反漂移清单（每章对照，逐字核）\n%s\n\n"
        "### 外观 10 项\n%s\n\n"
        "### 服装 6 项\n%s\n\n"
        "### 四格板提示词（1:1 · 2048×2048 · 纯白 · asset_only：只做资产 QA，不投视频）\n%s\n\n"
        "### 母图提示词（3:4 · 1536×2048 · 纯白 · 柔和正面光 · 无手部遮挡）\n%s\n\n"
        "### R2 单图提示词（3:4 · 1536×2048 · 纯白 · 有全身/侧面/背面镜头才加）\n%s\n\n"
        "### 英文外观锁（Appearance Lock）\n%s\n\n"
        "### 短锁\n%s\n\n"
        "### H3 音色句（英文，一句：音色、语速、气质）\n%s\n"
        % (name, preamble, age, gender, body_sentence, hair,
           anti_drift.strip() or "绝不动：发色、脸型骨相、标志性特征、主要服饰形制。",
           face_text, "\n".join(costume), four_panel.strip(), master.strip(), r2_prompt,
           appearance_lock, short_lock, voice)
    )
    return rendered, ""


def _format_number(value: float) -> str:
    """7.0 → 7；6.5 → 6.5。"""
    if float(value).is_integer():
        return str(int(value))
    return ("%g" % value)


def _final_section(block: str, kw: str) -> str:
    """小节正文；整节只是 `{{TODO_` 占位（可带围栏）时返回空串。

    场景骨架块的 `### 母图提示词` 未填充时整节就是 `{{TODO_SCENE_MASTER_…}}`，
    直接 `section()` 会把占位文本当真实母图提示词渲染进成品块（随后只能靠
    `_validate_block` 事后拦截）。渲染层就应该视其为缺失。
    """
    text = check_assets_lock.section(block, kw)
    if not text or TODO_MARK in text:
        return ""
    return text


def _render_scene(code: str, name: str, block: str, row: Dict[str, Any]
                  ) -> Tuple[Optional[str], str]:
    """场景块：母版五件事表格 + 母版成品块 + H3 空间句。

    支持结构化字段：source_basis、coordinate、scale、ground、air、fixed_objects、master_prompt、space。
    """
    master_prompt = _text_field(row, "master_prompt") or _final_section(block, "母图")
    space = _text_field(row, "space")
    if not master_prompt:
        return None, "缺场景母图提示词"
    if not space:
        return None, "缺英文空间句"

    # 清洗禁用词与虚化词，确保母版为深景深、绝对无人
    master_clean = master_prompt
    for bad in ("8k", "ue5", "unreal engine 5"):
        master_clean = re.sub(bad, "", master_clean, flags=re.I)
    master_clean = master_clean.replace("浅景深", "深景深")
    if "深景深" not in master_clean:
        master_clean = master_clean.rstrip("；。") + "；深景深，边缘到边缘清晰，明亮均匀曝光。"
    if not any(x in master_clean for x in ("无人", "no people", "No people")):
        master_clean = master_clean.rstrip("；。") + "；画面绝对无人，不出现任何角色或人体。"
    if not any(x in master_clean for x in ("无文字", "零文字", "no text", "no labels", "no watermark")):
        master_clean = master_clean.rstrip("；。") + "；零文字、零标签、零水印。"
    master_clean = re.sub(r"[ \t]+", " ", master_clean).strip()

    source_basis = _text_field(row, "source_basis")
    if not source_basis:
        m = re.search(r"^原文依据[：:]\s*(.+)$", block, re.M)
        source_basis = m.group(1).strip() if m else "原著无空间描写，五件事按剧情调度定死"

    coord = _text_field(row, "coordinate")
    scale = _text_field(row, "scale")
    ground = _text_field(row, "ground")
    air = _text_field(row, "air")
    fixed_obj = _text_field(row, "fixed_objects")

    has_five = bool(coord or scale or ground or air or fixed_obj)
    if not has_five and "### 母版五件事" in block:
        five_match = re.search(r"### 母版五件事\s*\n\s*(\|[\s\S]*?\n\n|\|[\s\S]*?$)", block)
        five_table_str = five_match.group(0).strip() if five_match else ""
    elif has_five or not block:
        coord = coord or "定死基准方位与动线走向"
        scale = scale or "建筑与环境尺度正常，人在场景中约占 1/5 画面"
        ground = ground or "固定地表铺装与材质风化纹理"
        air = air or "微尘光束，逆光可见光柱"
        fixed_obj = fixed_obj or "固定建筑主体、中心地貌与主要陈设位置定死"
        five_table_str = (
            "### 母版五件事\n\n"
            "| 项 | 内容 |\n"
            "|---|---|\n"
            "| 坐标系 | %s |\n"
            "| 尺度参照 | %s |\n"
            "| 地面 | %s |\n"
            "| 空气介质 | %s |\n"
            "| 固定物件 | %s |" % (coord, scale, ground, air, fixed_obj)
        )
    else:
        five_table_str = ""

    preamble = _preamble(block) or (
        "> 图号 %s ｜ 画风：同 `03-画风锁.md`「资产图画风句」" % code)
    if "STYLE 块" in preamble:
        preamble = preamble.replace("STYLE 块", "「资产图画风句」")

    s2_prompt = ("16:9 场景单图，同一空间的反打或俯瞰视角二选一；2048×1152，无人、深景深、"
                 "固定陈设位置与母版逐字一致，只换机位不换空间；零文字、零水印。")

    parts = [
        f"## 场景：{name}",
        preamble,
        f"原文依据：{source_basis}",
    ]
    if five_table_str:
        parts.append(five_table_str)
    parts.append("### 母图提示词（16:9 · 2048×1152 · 场景母版 · 无人）\n\n```text\n%s\n```" % master_clean)
    parts.append("### S2 单图提示词（16:9 · 2048×1152 · 反打/俯瞰 · 有该机位镜头才加）\n\n```text\n%s\n```" % s2_prompt)
    parts.append("### H3 空间句（英文，一句：空间结构与固定物件）\n%s" % space)

    rendered = "\n\n".join(parts) + "\n"
    return rendered, ""


def _render_prop(code: str, name: str, block: str, row: Dict[str, Any]
                 ) -> Tuple[Optional[str], str]:
    material = _text_field(row, "material")
    size_ref = _text_field(row, "size_ref")
    wear = _text_field(row, "wear")
    unique = _text_field(row, "unique")
    prompt = _text_field(row, "prompt")
    form = _text_field(row, "form")
    missing = [label for label, value in (
        ("材质/颜色", material), ("尺寸参照", size_ref), ("磨损状态", wear),
        ("唯一识别点", unique), ("提示词", prompt), ("形制句", form)) if not value]
    if missing:
        return None, "缺 %s" % "、".join(missing)

    preamble = _preamble(block) or (
        "> 图号 %s ｜ 单件道具 ｜ 画风：同 `03-画风锁.md` STYLE 块" % code)
    rendered = (
        "## 道具：%s\n\n%s\n\n"
        "### 形态与材质\n"
        "- 材质/颜色：%s\n"
        "- 尺寸参照：%s\n"
        "- 磨损状态：%s\n"
        "- 唯一识别点（必填）：%s\n\n"
        "### 提示词（1:1 · 1024×1024 · 纯白）\n\n"
        "```text\n%s\n```\n\n"
        "### H3 形制句（英文，一句：形制与材质）\n%s\n"
        % (name, preamble, material, size_ref, wear, unique, prompt, form)
    )
    return rendered, ""


def _quote_only(block: str) -> str:
    """块标题行之后**紧接的引用块**（`>` 行）——群像卡专用。

    `_preamble` 会一路取到第一个 `### ` 为止；群像卡的 ①~⑦ 不是 `###` 小节，
    用 `_preamble` 会把整段正文当引文，渲染出来就是 ①~⑦ 重复两遍。
    """
    kept: List[str] = []
    for line in block.splitlines()[1:]:
        stripped = line.strip()
        if stripped.startswith(">"):
            if "待填" not in line and "占位" not in line:
                kept.append(line)
            continue
        if not stripped and kept:
            kept.append("")
            continue
        if kept:
            break
    return "\n".join(kept).strip()


def _render_group(code: str, name: str, block: str, row: Dict[str, Any]
                  ) -> Tuple[Optional[str], str]:
    """群像卡：7 字段（锁「这群人长得一样」）+ 一张 16:9 · 3 格横拼的群像板。

    与角色四格板的区别（`references/asset-prompts.md` §四之二）：
    - 四格板是**同一个人**的四个角度；群像板是**同一群人**的三档景别
      （制式特写 / 3~5 人合影 / 远景群像），合影与远景**不刻个体五官**——
      照角色那套写会逼模型给群演发明个体脸，下一段必换脸。
    - 群像卡没有外观 10 项、没有英文外观锁、没有音色句：它不是 H3 主体，
      只当参考图绑 `<Subject N>`，正文靠「人群密度句」落地（props-and-crowd.md §二）。
    """
    uniform = _text_field(row, "uniform")
    demographics = _text_field(row, "demographics")
    height_band = _text_field(row, "height_band")
    grade = _text_field(row, "grade") or "B 级（无个体脸；有台词或特写者先升 CHR- 走母图流程）"
    headcount = _text_field(row, "headcount")
    scene_bind = _text_field(row, "scene_bind")
    state_path = _text_field(row, "state_path") or "无状态变化"

    missing = [label for label, value in (
        ("统一制式", uniform), ("年龄性别构成", demographics), ("体态身高带", height_band),
        ("数量与密度基准", headcount), ("场景绑定", scene_bind)) if not value]
    if missing:
        return None, "缺 %s" % "、".join(missing)
    if not GROUP_BAND_RE.search(headcount):
        # 只写「若干人 / 一群」等于没锁人数：出图时模型按心情给 3 人或 30 人
        return None, "人数带要写成区间（如「同框 3~5 人，最多 10 人」）"

    preamble = _quote_only(block) or (
        "> 图号 %s ｜ 群像卡 B 级 ｜ 画风：同 `03-画风锁.md` STYLE 块" % code)
    plate = GROUP_PLATE % GROUP_NO_FACE_LINE
    single = GROUP_SINGLE_PLATE % GROUP_NO_FACE_LINE
    rendered = (
        "## 群像：%s\n\n%s\n\n"
        "【群像资产 %s】%s\n\n"
        "① 统一制式：%s\n"
        "② 年龄性别构成：%s\n"
        "③ 体态身高带：%s\n"
        "④ 可辨识度分级：%s\n"
        "⑤ 数量与密度基准：%s\n"
        "⑥ 场景绑定：%s\n"
        "⑦ 状态轨迹：%s\n\n"
        "### 群像板提示词（16:9 · 2048×1152 · 3 格横拼 · asset_only：只做资产 QA，不投视频）\n\n"
        "```text\n%s\n```\n\n"
        "### 群像单幅提示词（16:9 · 2048×1152 · 视频默认投这张）\n\n"
        "```text\n%s\n```\n"
        % (name, preamble, code, name, uniform, demographics, height_band, grade,
           headcount, scene_bind, state_path, plate, single)
    )
    return rendered, ""


_RENDERERS: Dict[str, Callable[[str, str, str, Dict[str, Any]], Tuple[Optional[str], str]]] = {
    "character": _render_character,
    "scene": _render_scene,
    "prop": _render_prop,
    GROUP_KIND: _render_group,
}


def render_block(kind: str, code: str, name: str, block: str, row: Dict[str, Any]
                 ) -> Tuple[Optional[str], str]:
    """→ (整块文本 | None, 失败原因)。None 表示该块保持原占位。"""
    renderer = _RENDERERS.get(str(kind or ""))
    if renderer is None:
        return None, "未知资产类型 %s" % kind
    try:
        return renderer(code, name, block, row)
    except Exception as exc:                       # 渲染单块失败不影响其它块
        return None, "渲染失败：%s" % str(exc)[:120]


def _replace_block(text: str, kind_zh: str, name: Any, new_block: str) -> Optional[str]:
    """把 `## {kind_zh}：{name}` 起始行到下一个 `## ` 之间整块替换；其余逐字不动。"""
    entry = _find_block(text, kind_zh, name)
    if entry is None:
        return None
    replacement = new_block.rstrip("\n") + "\n\n"
    tail = text[entry["end"]:]
    if not tail.strip():
        replacement = new_block.rstrip("\n") + "\n"
    return text[:entry["start"]] + replacement + tail



def find_block(project: str, kind: str, name: str = "", code: str = "") -> Optional[Dict[str, Any]]:
    """按资产类型 + 名字（或 code）定位内存渲染块或已有投影块（不写盘）。"""
    from studio_core import asset_render, asset_store

    reg = asset_store.load_registry(project, strict=False)
    if reg.identities:
        ident = next(
            (
                i
                for i in reg.identities.values()
                if (code and i.base_code == str(code).upper()) or (name and _same_entity(i.canonical_name, name))
            ),
            None,
        )
        if ident is not None:
            rendered = asset_render.render_asset_block(project, ident, registry=reg)
            return {
                "kind": KIND_CN_ITEM.get(ident.kind, "角色"),
                "name": ident.canonical_name,
                "start": 0,
                "end": len(rendered),
                "block": rendered,
                "path": asset_store.registry_path(project),
                "text": rendered,
            }

    return None



def write_prompt_section(project: str, kind: str, name: str, code: str, body: str) -> Dict[str, Any]:
    """把提示词写入 registry `prompt_locks`（单一真源）；不再写 MD 文件。"""
    from studio_core import asset_store

    clean_body = plain_prompt_text(body)
    if not clean_body:
        raise ValueError("提示词正文为空")
    reg = asset_store.load_registry(project, strict=False)
    clean_code = str(code or "").strip().upper()
    matched_look = next(
        (
            lk
            for lk in reg.looks.values()
            if clean_code and lk.look_id.upper() == clean_code and lk.variant_type != "base"
        ),
        None,
    )
    if matched_look is not None:
        old_body = plain_prompt_text(getattr(matched_look, "master_prompt", "") or "")
        stored_body = strip_leading_english_style(clean_body)
        asset_store.mutate_batch(
            project,
            expected_revision=reg.revision,
            ops=[{
                "op": "update_look",
                "look_uid": matched_look.uid,
                "patch": {"master_prompt": stored_body, "fact_status": "confirmed"},
            }],
        )
        return {
            "path": asset_store.registry_path(project),
            "created_block": False,
            "created_section": not bool(old_body),
            "replaced_section": True,
            "before_hash": "sha256:" + __import__("hashlib").sha256(old_body.encode("utf-8")).hexdigest(),
            "after_hash": "sha256:" + __import__("hashlib").sha256(clean_body.encode("utf-8")).hexdigest(),
        }
    existing_ident = next(
        (
            i
            for i in reg.identities.values()
            if (code and i.base_code == str(code).upper()) or (name and _same_entity(i.canonical_name, name))
        ),
        None,
    )
    old_body = (
        (existing_ident.prompt_locks.master_prompt or existing_ident.prompt_locks.outfit_form)
        if (existing_ident and existing_ident.prompt_locks)
        else ""
    )
    before_hash = "sha256:" + __import__("hashlib").sha256(old_body.encode("utf-8")).hexdigest()
    after_hash = "sha256:" + __import__("hashlib").sha256(clean_body.encode("utf-8")).hexdigest()

    prompt_field = "master_prompt" if kind == "character" else "outfit_form"
    patch = {prompt_field: clean_body, "fact_status": "confirmed"}
    _persist_prompt_locks(project, kind, name, code, patch)
    return {
        "path": asset_store.registry_path(project),
        "created_block": existing_ident is None,
        "created_section": not bool(old_body),
        "replaced_section": bool(old_body or existing_ident is not None),
        "before_hash": before_hash,
        "after_hash": after_hash,
    }



def _validate_block(kind: str, name: str, new_block: str) -> Optional[str]:
    """硬检查 + 资产锁预校验；返回首条 FAIL 原因（None 表示可写回）。"""
    if TODO_MARK in new_block:
        return "块里还有占位"
    issues = check_assets_lock.check_block(KIND_CN_ITEM.get(kind, "角色"), name, new_block)
    fails = [message for _code, level, message in issues if level == "FAIL"]
    return fails[0] if fails else None


# ─────────────── JSONL 解析 ───────────────
def parse_jsonl(raw: str) -> List[Dict[str, Any]]:
    """逐行解析：一行一个 JSON 对象；截断/不合法只丢那一行，前面的照常可用。"""
    rows: List[Dict[str, Any]] = []
    for line in str(raw or "").splitlines():
        text = line.strip()
        if not text or text.startswith("```"):
            continue
        try:
            row = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# ─────────────── 模型消息 ───────────────
_CHARACTER_FIELDS = (
    '{"code":"CHR-001","kind":"character",'
    '"appearance":["① 脸型骨相：…","② 眉形：…","③ 眼型眼窝：…","④ 瞳色反光：…",'
    '"⑤ 鼻梁山根：…","⑥ 唇形唇色：…","⑦ 下颌线：…","⑧ 耳廓：…",'
    '"⑨ 标志性特征：…","⑩ 面部肌肉与肤色：…"],'
    '"costume":["① 主色：…","② 材质：…","③ 层次：…","④ 纹样：…","⑤ 配饰：…","⑥ 磨损：…"],'
    '"height_cm":165,"head_ratio":7,"age":26,'
    '"appearance_lock":"Pin Yin: a 26-year-old Chinese woman, <16 categories in English>...",'
    '"short_lock":"Pin Yin: hair; face; main costume.",'
    '"voice":"Voice: timbre; pace; temperament."}'
)
_SCENE_FIELDS = (
    '{"code":"SCN-001","kind":"scene",'
    '"source_basis":"第 1 章「浓雾弥漫的紫竹林」；方位、地面、固定物件为剧情调度定死。",'
    '"coordinate":"东西向竹坡，西侧上坡，东侧下坡；窄径自南向北",'
    '"scale":"竹高 8~12 米，人在林中占画面 1/5",'
    '"ground":"湿青苔与落叶铺底，踩出的一米宽石板窄径",'
    '"air":"贴地薄雾 1.5 米以下，逆光可见晨曦光柱",'
    '"fixed_objects":"径边青石（东侧径边）/ 枯倒断竹（中段北侧）/ 西坡歪颈老竹（西坡顶）",'
    '"master_prompt":"次世代国风玄幻游戏场景渲染，PBR 材质；紫竹林，清晨，空场，画面只保留竹坡、窄径与固定陈设；东西向竹坡，西高东低；窄径宽约 1 米，两侧湿青苔与落叶；径边一块青石、一截枯倒断竹、西坡一株歪颈老竹，三者相对位置固定；贴地薄雾 1.5 米以下，逆光可见晨曦光柱；16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；画面绝对无人，不出现任何角色或人体；零文字、零标签、零水印。",'
    '"space":"A mist-shrouded purple bamboo grove on a west-to-east slope: dense purple bamboo rows on both sides, a narrow mossy stone path winding center, a weathered bluestone at the east edge, a fallen broken bamboo at mid-path, and a crooked old bamboo at the west crest."}'
)
_PROP_FIELDS = (
    '{"code":"PRP-001","kind":"prop","material":"牛皮纸，浅棕","size_ref":"A4 大小",'
    '"wear":"折角、边沿起毛","unique":"正面盖红色民政局章",'
    '"prompt":"1:1 纯白背景单件道具，……","form":"A worn brown kraft-paper envelope, A4 size, ..."}'
)
_GROUP_FIELDS = (
    '{"code":"GRP-001","kind":"group","uniform":"灰布短打+黑腰带+同色布帽",'
    '"demographics":"25~40 岁男性为主，混 1~2 名中年女性",'
    '"height_band":"170~180cm，体格偏壮","grade":"B 级（无个体脸）",'
    '"headcount":"同框 3~5 人，最多 10 人","scene_bind":"SCN-002 宋府正厅",'
    '"state_path":"无状态变化"}'
)

_BATCH_LABEL = {PROMPT_BATCH_CHARACTER: "人物与群像", PROMPT_BATCH_SCENE_PROP: "场景与道具"}

# 批次归属：群像卡归 `character` 批（不单列 group 批）。
# 理由：① 群像卡与角色卡同属人物类资产——语义字段都是中文短描述（制式/构成/人数带），
# 与角色 costume 的写法同源；② 场景/道具批的硬性要求（space 英文一句、形制句）对群像毫无约束，
# 混进去只会让模型按场景思路去写空间句；③ 每章 GRP 通常 0~1 张，单开一批等于多一次
# 模型调用、多一次失败面，而用户看到的「一次提取」批次数会从 2 变 3。
PROMPT_BATCH_OF_KIND = {"character": PROMPT_BATCH_CHARACTER, GROUP_KIND: PROMPT_BATCH_CHARACTER,
                        "scene": PROMPT_BATCH_SCENE_PROP, "prop": PROMPT_BATCH_SCENE_PROP}


def _contract_suffix() -> str:
    """资产提示词的硬契约层：读规则主表，和 server/studio_rules 同源同 hash。"""
    try:
        from studio_core import rule_registry
        frags = [f for f in rule_registry.fragments(target="asset_prompt")
                 if f.get("trigger") == "always"]
    except Exception:
        return ""
    if not frags:
        return ""
    body = "\n".join("- %s" % f.get("text", "") for f in frags if f.get("text"))
    return "\n\n【硬契约层 · 不可覆盖】\n" + body


def _batch_system_prompt(batch: str) -> str:
    shape = ("%s\n%s" % (_CHARACTER_FIELDS, _GROUP_FIELDS) if batch == PROMPT_BATCH_CHARACTER
             else "%s\n%s" % (_SCENE_FIELDS, _PROP_FIELDS))
    return (
        (
        "你是影视美术设定师，为资产块补齐语义字段：已定稿字段照抄，占位字段按输入依据推导。"
        "只输出 JSONL：一行一个 JSON 对象，禁止外层数组、禁止解释文字、禁止 Markdown 代码块。"
        "一行对应一条资产，code 必须原样照抄输入里给出的图号。\n"
        "字段形状示例（示例值不要照抄）：\n%s\n"
        "硬性要求：\n"
        "1. 角色 appearance 必须恰好 10 条，编号 ①~⑩（脸型骨相/眉形/眼型眼窝/瞳色反光/鼻梁山根/"
        "唇形唇色/下颌线/耳廓/标志性特征/面部肌肉与肤色）；输入说明「外观 10 项尚无定稿」时，"
        "按该角色的身份/年龄/行为依据推导**该角色独有**的外观，三档口径均须独有："
        "骨相+五官组合不得沿用任何兄弟角色的组合，服饰形制与主色不得与兄弟角色相同"
        "（同组织制式成员共享制服元素的除外），标志性特征必须因人而异"
        "（对照输入里的兄弟角色已占用特征清单）；输入已给「已定稿外观 10 项」时逐条照抄，不得改写；\n"
        "2. 角色 costume 必须恰好 6 条，编号 ①~⑥，分别为主色/材质/层次/纹样/配饰/磨损；\n"
        "3. appearance_lock 必须是英文，覆盖脸型骨相、眉形、眼型、瞳色、鼻梁、唇形、下颌线、"
        "耳廓、标志性特征、肤色、服装主色、材质、层次、纹样、配饰、磨损 16 类；"
        "必须显式写出清晰可读的类别英文词（如 brows/eyebrows、ear/ears、accessories/belt/hairpin、wear/frayed/clean 等）；"
        "不得出现任何汉字，人名写拼音；数字必须与 height_cm/age 一致；\n"
        "4. short_lock 是英文三段式（发型；骨相；服制主色），不超过 20 词；\n"
        "5. voice 是英文一句，必须同时含音色词（low/rough/clear…）与语速词（pace/measured…）；\n"
        "6. 场景（kind=scene）严禁只写单句空泛套话，必须输出完整空间与视觉结构：\n"
        "   - source_basis: 原文依据（摘录原著相关环境描写语句；原著无描写则明确写「原著无空间描写，五件事按剧情调度定死」）；\n"
        "   - coordinate: 空间坐标系与地势走向（如「东西向竹坡，西高东低」）；\n"
        "   - scale: 尺度参照（如建筑/植物相对高度、人在场景中的比例）；\n"
        "   - ground: 地面铺装、地貌与材质（如「湿青苔与落叶，一米宽石径」）；\n"
        "   - air: 空气介质与环境光散射（薄雾、光尘、逆光光柱等）；\n"
        "   - fixed_objects: 必须写死至少 3 处固定物件及其明确相对位置（如「东侧青石 / 中段断木 / 西侧古树」，用作分镜机位锁）；\n"
        "   - master_prompt: 16:9 场景母版生图词，融合上述五件事与固定陈设，必须声明「深景深，边缘到边缘清晰，明亮均匀曝光」，必须声明「画面绝对无人，不出现任何角色或人体」，严禁写「浅景深/电影感/氛围感」；\n"
        "   - space: 英文空间句，写清空间结构、方位布局与固定物件（A ... on the left, ... center, ... right）；\n"
        "7. 道具 form 都是英文一句，写清形制与材质；\n"
        "8. 群像（kind=group）是「一群长得一样的人」，不是一个人：uniform 逐项写颜色/版型/配饰，"
        "禁「统一着装」空话；demographics 写年龄性别构成；height_band 写身高区间与体格；"
        "headcount 必须**含人数带**（如「同框 3~5 人，最多 10 人」）；scene_bind 绑 SCN- 图号；"
        "grade 默认 B 级；**不许写任何个体五官、名字、台词**——有台词或特写者先升 CHR-。"
        + (
            "9. 角色 height_cm 必须为 140~210 的正整数，head_ratio 必须为 5~9 的正数"
            "（成年/少年默认 7 或 7.5），age 必须为正整数；原著或设定卡未写明具体岁数时，"
            "必须依据身份与年龄词推定合理正整数——儿童 8~12、少年/杂役或年轻弟子 15~18、"
            "青年 20~30、中年 35~50、老年 55~75；严禁输出 null、0、负数或「待定」；"
            "appearance_lock 中的年龄与身高数字必须与 age/height_cm 一致。\n"
            if batch == PROMPT_BATCH_CHARACTER else ""
        )
        )
        % shape
    ) + _contract_suffix()


def _batch_user_prompt(project: str, chapter: int, batch: str,
                       items: List[Dict[str, str]], data: Dict[str, Any]) -> str:
    from studio_core import asset_render, asset_store

    by_code = {str(it.get("code") or ""): it for it in _sorted_items(data)}
    reg = asset_store.load_registry(project, strict=False)
    if reg.identities:
        char_text = asset_render.render_prompt_md(project, "character", registry=reg, write=False)
        group_text = asset_render.render_prompt_md(project, "group", registry=reg, write=False)
    else:
        char_text = ""
        group_text = ""
    features = _occupied_signature_features(char_text)

    source_text = _load_source_text(project)
    style = _style_reference(project)
    genre = _genre_of_project(project)

    lines = ["【章号】第 %d 章" % chapter]
    if style:
        lines.append("【资产图画风句｜只用于把握色彩/材质/渲染质感，"
                     "禁止整句抄进 appearance/costume/master_prompt；"
                     "场景母图必须是深景深、明亮曝光、画面绝对无人，严禁写入浅景深、低角度或电影感】")
        lines.append(style)
    lines.append("【资产】")
    for item in items:
        entry = by_code.get(item["code"]) or {}
        lines.append("- code=%s | kind=%s | name=%s | 用途=%s | 首次出现=第 %s 章"
                     % (item["code"], item["kind"], item["name"],
                        str(entry.get("purpose") or "").strip() or "未填",
                        entry.get("first_chapter") or chapter))
        description = str(entry.get("description") or "").strip()
        if description:
            lines.append("  剧情描述：%s" % description[:400])
        if item["kind"] == "character":
            block = _find_block(char_text, "角色", item["name"])
            face = check_assets_lock.section(block["block"], "外观") if block else ""
            siblings = [(sib_name, sig) for sib_name, sig in features
                        if not _same_entity(sib_name, item["name"])]
            lines.extend(_character_context_lines(
                face, siblings,
                _identity_context_line(reg, item["code"], item["name"], chapter=chapter),
                _source_excerpt(source_text, item["name"]), genre))
        elif item["kind"] == "scene":
            excerpt = _scene_source_excerpt(source_text, item["name"])
            if excerpt:
                lines.append("  原著环境描写参考：%s" % excerpt)
            else:
                lines.append("  原著环境描写：无直接描写，五件事按剧情调度定死并写清 3 处固定物件相对位置")
        elif item["kind"] == GROUP_KIND:
            block = _find_block(group_text, GROUP_CN, item["name"])
            body = check_assets_lock._group_body(block["block"]) if block else ""
            picked = [line.strip() for line in body.splitlines()
                      if line.strip().startswith(("①", "②", "③", "⑤", "⑥"))]
            if picked:
                lines.append("  已定稿群像字段（照这些写，不要发明个体五官）：")
                lines.extend("  " + line for line in picked)
    lines.append("【输出】只输出 JSONL，一行一条，共 %d 行。" % len(items))
    return _strip_punct_glue("\n".join(lines))


def build_messages(project: str, chapter: int, batch: str,
                   items: List[Dict[str, str]], data: Dict[str, Any]
                   ) -> List[Dict[str, str]]:
    return [{"role": "system", "content": _batch_system_prompt(batch)},
            {"role": "user", "content": _batch_user_prompt(project, chapter, batch, items, data)}]


# ─────────────── 主流程 ───────────────
def fill_prompts(
    project: str,
    chapter: int,
    data: Dict[str, Any],
    call_model: Callable[[Dict[str, Any], List[Dict[str, str]]], str],
    on_batch_start: Optional[Callable[[Dict[str, Any]], None]] = None,
    on_batch_finish: Optional[Callable[[Dict[str, Any], bool, int], None]] = None,
    force: bool = False,
) -> Tuple[Dict[str, int], List[str]]:
    """把本章资产的提示词正文写入 registry `prompt_locks`（单一真源）；不再写 MD 或生成 `regeneration`  provenance。"""
    counts = {"ok": 0, "failed": 0}
    notes: List[str] = []
    target_chapter = _as_positive_int(chapter) or 1
    targets, missing = _targets_detail(project, data, target_chapter, force=force)

    if not targets and not missing:
        notes.append("本章没有待填的提示词字段：清单里的资产块都已有内容，这一步跳过，不是失败")

    for kind in missing:
        filename = FILE_FOR_KIND.get(kind, "")
        notes.append("assets/%s 不存在，提示词未生成" % filename)

    batches = ((PROMPT_BATCH_CHARACTER, ("character", GROUP_KIND)),
               (PROMPT_BATCH_SCENE_PROP, ("scene", "prop")))
    kind_stats = {kind: {"ok": 0, "failed": 0} for kind in KIND_CN_ITEM}

    for batch_key, kinds in batches:
        all_items = [t for t in targets if t["kind"] in kinds]
        if not all_items:
            continue
        for chunk_start in range(0, len(all_items), PROMPT_BATCH_CHUNK_SIZE):
            items = all_items[chunk_start:chunk_start + PROMPT_BATCH_CHUNK_SIZE]
            info = {"batch": batch_key, "phase": PROMPT_PHASE,
                    "items": [{"code": t["code"], "name": t["name"]} for t in items]}
            if on_batch_start is not None:
                _safe_call(on_batch_start, info)
            raw = ""
            batch_ok = False
            written = 0
            try:
                try:
                    raw = call_model(info, build_messages(project, target_chapter, batch_key, items, data))
                    batch_ok = True
                except InterruptedError:
                    notes.append("提示词生成已停止，已写回的条目保留；可重新提取补全")
                    return counts, notes
                except Exception as exc:
                    if is_account_balance_error(exc):
                        notes.append(BALANCE_NOTE)
                        return counts, notes
                    notes.append("本批提示词生成失败：%s；可重新提取补全" % str(exc)[:120])

                rows = parse_jsonl(raw) if batch_ok else []
                by_code: Dict[str, Dict[str, Any]] = {}
                for row in rows:
                    code = str(row.get("code") or "").strip().upper()
                    if code:
                        by_code[code] = row

                parsed = [t for t in items if t["code"] in by_code]
                for index, target in enumerate(items):
                    kind = target["kind"]
                    row = by_code.get(target["code"])
                    if row is None:
                        counts["failed"] += 1
                        kind_stats[kind]["failed"] += 1
                        notes.append("第 %s 条提示词没生成：模型输出里没有这一条；可重新提取补全"
                                     % target["code"])
                        continue
                    ok, reason = _write_one(project, target, row)
                    if ok:
                        counts["ok"] += 1
                        kind_stats[kind]["ok"] += 1
                        written += 1
                    else:
                        counts["failed"] += 1
                        kind_stats[kind]["failed"] += 1
                        notes.append("第 %s 条提示词没生成：%s；可重新提取补全"
                                     % (target["code"], reason))

                if batch_ok and len(parsed) < len(items):
                    notes.append("本章%s提示词只生成了前 %d 条，其余保持占位，可重新提取补全"
                                 % (_BATCH_LABEL[batch_key], len(parsed)))
            finally:
                if on_batch_finish is not None:
                    _safe_call(on_batch_finish, info, bool(batch_ok and written), written)

    if counts["ok"]:
        notes.append("✓ 已生成 %d 条提示词并写入 registry（人物 %d / 群像 %d / 场景 %d / 道具 %d）"
                     % (counts["ok"], kind_stats["character"]["ok"],
                        kind_stats[GROUP_KIND]["ok"],
                        kind_stats["scene"]["ok"], kind_stats["prop"]["ok"]))
    return counts, notes


def _safe_call(callback: Callable[..., Any], *args: Any) -> None:
    """观测回调（发 SSE 事件）失败不能打断生成。"""
    try:
        callback(*args)
    except Exception:
        pass


def _memory_skeleton_block(project: str, kind: str, code: str, name: str,
                           registry: Any = None) -> str:
    """当 registry 字符尚未填充四格板/母图小节时，构造内存骨架块供 `_render_character` 校验。"""
    from studio_core import asset_render, asset_store, build_assets

    reg = registry if registry is not None else asset_store.load_registry(project, strict=False)
    ident = next(
        (
            i
            for i in reg.identities.values()
            if (code and i.base_code == str(code).upper()) or (name and _same_entity(i.canonical_name, name))
        ),
        None,
    )
    rendered = asset_render.render_asset_block(project, ident, registry=reg) if ident else ""
    if kind == "character" and ("### 四格板" not in rendered or "### 母图" not in rendered):
        stub = build_assets._stub_char(code or "CHR-001", name or "角色", pending=True)
        return stub
    if rendered:
        return rendered
    if kind == "scene":
        return build_assets._stub_scene(code or "SCN-001", name or "场景", pending=True)
    if kind == "prop":
        return build_assets._stub_prop(code or "PRP-001", name or "道具", pending=True)
    if kind == GROUP_KIND:
        return build_assets._stub_group(code or "GRP-001", name or "群像", pending=True)
    return build_assets._stub_char(code or "CHR-001", name or "角色", pending=True)


def _write_one(project: str, target: Dict[str, str], row: Dict[str, Any]
               ) -> Tuple[bool, str]:
    """内存渲染 + A1–A11 预校验 + 写回 registry `prompt_locks`（绝不写 MD 文件）。"""
    from studio_core import asset_store

    kind = target["kind"]
    reg = asset_store.load_registry(project, strict=False)
    ident = next(
        (
            item for item in reg.identities.values()
            if (target["code"] and item.base_code == target["code"].upper())
            or (target["name"] and _same_entity(item.canonical_name, target["name"]))
        ),
        None,
    )
    block_text = _memory_skeleton_block(project, kind, target["code"], target["name"], registry=reg)
    if kind == "character" and ident is not None:
        master = check_assets_lock.section(block_text, "母图")
        if not master.strip() or TODO_MARK in master or "按块内内容落进画面" in master or "按锚定三件套与设定" in master:
            composed, _reason = _render_character(
                target["code"], target["name"], block_text, row,
                project=project, static_traits=_trait_static_cues(ident.traits),
            )
            if composed:
                block_text = composed

    new_block, reason = render_block(kind, target["code"], target["name"], block_text, row)
    if new_block is None:
        return False, reason
    reason = _validate_block(kind, target["name"], new_block)
    if reason:
        return False, "资产锁自检没通过：%s" % reason

    locks_patch = _extract_locks_from_row_and_block(kind, new_block, row)
    try:
        _persist_prompt_locks(project, kind, target["name"], target["code"], locks_patch)
    except Exception as exc:
        return False, "写回 registry 失败：%s" % str(exc)[:120]
    return True, ""


def import_rows(project: str, chapter: int, data: Dict[str, Any],
                rows: List[Dict[str, Any]]) -> Tuple[Dict[str, int], List[str]]:
    """外部 JSONL → 逐条写回资产块（导入专用，不按批次、不整批失败）。

    与 `fill_prompts` 的差别：
    - 不要求块里还有 `{{TODO_`：用户可能拿外部结果覆盖已定稿内容；
    - 每条独立定位、独立写回，坏一条只报一条，不影响其它条；
    - 行号由宽松解析器带进来（`_line`），错误信息据此定位。

    `chapter` 只用于口径对齐（提示词本来就是按章导出的），匹配不限制本章：
    外部结果里若带了清单中其它章的图号，也按图号写回，避免整份作废。
    返回 `({"ok": 成功条数, "failed": 失败条数}, issues)`。
    """
    items = [it for it in (data or {}).get("items") or [] if isinstance(it, dict)]
    by_code: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, Dict[str, Any]] = {}
    for item in items:
        code = str(item.get("code") or "").strip().upper()
        name = str(item.get("name") or "").strip()
        if code:
            by_code[code] = item
        key = norm_name(name)
        if key:
            by_name.setdefault(key, item)

    counts = {"ok": 0, "failed": 0}
    issues: List[str] = []
    seen_codes: set = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        line = int(row.get("_line") or 0)
        where = "第 %d 行" % line if line else "该条"
        code = str(row.get("code") or "").strip().upper()
        name = str(row.get("name") or "").strip()
        target = by_code.get(code) if code else None
        if target is None and name:
            target = by_name.get(norm_name(name))
        if target is None:
            counts["failed"] += 1
            pointer = "code=%s" % code if code else ""
            if name:
                pointer = ("%s, name=%s" % (pointer, name)) if pointer else "name=%s" % name
            issues.append("%s：清单里没有这个资产（%s）"
                          % (where, pointer or "未给出 code/name"))
            continue
        target_code = str(target.get("code") or "").strip().upper()
        if target_code in seen_codes:
            issues.append("%s：%s 在本次输入里重复，已按后一条覆盖"
                          % (where, target_code))
        seen_codes.add(target_code)
        ok, reason = _write_one(project, {
            "code": target_code,
            "kind": str(target.get("kind") or ""),
            "name": str(target.get("name") or ""),
        }, row)
        if ok:
            counts["ok"] += 1
        else:
            counts["failed"] += 1
            issues.append("%s（%s）：%s" % (where, target_code, reason))
    return counts, issues


# ─────────────── 自检 ───────────────
def cmd_selftest(_args: Any = None) -> int:
    """无模型自检：JSONL 截断解析 + 目标筛选 + 渲染与资产锁预校验。"""
    import shutil
    import tempfile

    root = tempfile.mkdtemp(prefix="asset-prompt-selftest-")
    try:
        project = os.path.join(root, "drama")
        os.makedirs(os.path.join(project, "assets"), exist_ok=True)
        from studio_core import asset_store, build_assets

        char_block = build_assets._stub_char("CHR-001", "林晚", pending=True)
        scene_block = build_assets._stub_scene("SCN-001", "民政局门口", pending=True)
        prop_block = build_assets._stub_prop("PRP-001", "牛皮纸袋", pending=True)
        group_block = build_assets._stub_group("GRP-001", "宋府家丁", pending=True)
        asset_store.mutate_batch(
            project,
            expected_revision=0,
            ops=[
                {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
                 "kind": "character", "canonical_name": "林晚"},
                {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
                 "label": "默认", "from": {"chapter": 1},
                 "design_text": "主角；清瘦坚韧，替父守庙"},
                {"op": "add_identity", "entity_id": "ENT-SCN-001", "base_code": "SCN-001",
                 "kind": "scene", "canonical_name": "民政局门口"},
                {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base",
                 "label": "默认", "from": {"chapter": 1}, "design_text": "民政局门口"},
                {"op": "add_identity", "entity_id": "ENT-PRP-001", "base_code": "PRP-001",
                 "kind": "prop", "canonical_name": "牛皮纸袋"},
                {"op": "add_look", "entity_id": "ENT-PRP-001", "variant_type": "base",
                 "label": "默认", "from": {"chapter": 2}, "design_text": "牛皮纸袋"},
                {"op": "add_identity", "entity_id": "ENT-GRP-001", "base_code": "GRP-001",
                 "kind": "group", "canonical_name": "宋府家丁"},
                {"op": "add_look", "entity_id": "ENT-GRP-001", "variant_type": "base",
                 "label": "默认", "from": {"chapter": 1}, "design_text": "宋府家丁"},
            ],
        )

        data = {"items": [
            {"code": "CHR-001", "kind": "character", "name": "林晚",
             "first_chapter": 1, "chapters": [1]},
            {"code": "SCN-001", "kind": "scene", "name": "民政局门口",
             "first_chapter": 1, "chapters": [1]},
            {"code": "PRP-001", "kind": "prop", "name": "牛皮纸袋",
             "first_chapter": 2, "chapters": [2]},
            {"code": "GRP-001", "kind": "group", "name": "宋府家丁",
             "first_chapter": 1, "chapters": [1]},
        ]}

        assert [t["code"] for t in prompt_targets(project, data, 1)] == [
            "CHR-001", "GRP-001", "SCN-001"], prompt_targets(project, data, 1)
        assert "PRP-001" in [t["code"] for t in prompt_targets(project, data, 2)]

        rows = parse_jsonl('{"code":"CHR-001"}\n{"code":"SCN-001"}\n{"code":"PRP-0')
        assert [r["code"] for r in rows] == ["CHR-001", "SCN-001"], rows

        block = _find_block(char_block, "角色", "林晚")
        char_row = {
            "appearance": ["① 脸型骨相：窄长清瘦脸，下颌线锋利", "② 眉形：笔直剑眉",
                           "③ 眼型眼窝：细长丹凤眼，眼窝微陷", "④ 瞳色反光：深黑瞳仁带寒芒",
                           "⑤ 鼻梁山根：挺拔直鼻", "⑥ 唇形唇色：薄唇微抿",
                           "⑦ 下颌线：清晰如削", "⑧ 耳廓：小巧贴颅",
                           "⑨ 标志性特征：左眉尾一道两厘米浅白旧疤", "⑩ 面部肌肉与肤色：苍白冷冽"],
            "costume": ["① 主色：月白", "② 材质：棉麻", "③ 层次：外裙/里衣/腰带",
                        "④ 纹样：袖口暗纹", "⑤ 配饰：木簪", "⑥ 磨损：袖口起毛"],
            "height_cm": 165, "head_ratio": 7, "age": 26,
            "appearance_lock": (
                "Lin Wan: a 26-year-old Chinese woman, oval face with a defined jawline, "
                "thin brows, almond eyes, deep black irises, straight nose, thin pale lips, "
                "close-set ears, a small mole at the end of her left brow, cool pale skin; "
                "moon-white cross-collar long dress, cotton-linen, outer robe over inner "
                "garment with a waist sash, dark embroidered cuffs, wooden hairpin, "
                "slightly frayed cuffs. 165cm."),
            "short_lock": "Lin Wan: low black bun; oval face; moon-white cross-collar robe.",
            "voice": "Voice: low and dry; speaks at a measured pace; blunt.",
        }
        rendered, error = render_block("character", "CHR-001", "林晚", block["block"], char_row)
        assert rendered and not error, error
        assert TODO_MARK not in rendered
        assert _validate_block("character", "林晚", rendered) is None, \
            _validate_block("character", "林晚", rendered)
        assert "### R2 单图提示词（3:4 · 1536×2048" in rendered, rendered
        assert "asset_only：只做资产 QA，不投视频" in rendered, rendered
        assert "无手部遮挡" in rendered, rendered

        # ── 克隆根治（C-ASSET-STUB@1 / C-ASSET-CTX@1）：占位外观由模型推导，不当定稿照抄 ──
        no_face_row = {key: value for key, value in char_row.items() if key != "appearance"}
        no_face_text, no_face_error = render_block(
            "character", "CHR-001", "林晚", block["block"], no_face_row)
        assert no_face_text is None and "appearance" in no_face_error, no_face_error
        assert "待填槽" not in rendered and "标准鹅蛋脸" not in rendered, \
            "占位/硬编码外观不得抄进成品块"
        assert "① 脸型骨相：窄长清瘦脸" in rendered, "外观 10 项必须来自模型推导"


        scene = _find_block(scene_block, "场景", "民政局门口")
        scene_text, scene_error = render_block("scene", "SCN-001", "民政局门口",
                                               scene["block"], {
            "master_prompt": "16:9 电影感场景母版",
            "space": "The entrance: steps on the left, glass doors centre.",
        })
        assert scene_text and not scene_error, scene_error
        assert len(_normalize_grid(["① a", "② b"])) == 2
        # 九宫格降级为可选（R1）：渲染产出 = 母版成品块 + H3 空间句，
        # 不写九宫格小节，也不落 v2 契约行 / lock_ref / 焦段。
        assert "### 母图提示词（16:9 · 2048×1152 · 场景母版 · 无人）" in scene_text, scene_text
        assert "### S2 单图提示词（16:9 · 2048×1152 · 反打/俯瞰" in scene_text, scene_text
        assert "1920×1080" not in scene_text, scene_text
        assert "### H3 空间句（英文，一句：空间结构与固定物件）" in scene_text, scene_text
        for banned in ("### 九宫格", "九宫格契约", "lock_ref", "50mm"):
            assert banned not in scene_text, scene_text
        # row 里残留 grid/lock_ref/focal（旧模型行 / 外部导入）不读、不报错
        legacy_text, legacy_error = render_block(
            "scene", "SCN-001", "民政局门口", scene["block"], {
                "master_prompt": "16:9 电影感场景母版",
                "grid": ["① 门厅", "② 台阶", "③ 玻璃门"],
                "lock_ref": "on", "focal": "85mm",
                "space": "The entrance: steps on the left, glass doors centre.",
            })
        assert legacy_text and not legacy_error, legacy_error
        assert "九宫格" not in legacy_text, legacy_text
        assert "85mm" not in legacy_text, legacy_text
        # 缺 master / 缺 space → 该块保持占位并点名（既有失败语义不变）
        no_master, no_master_error = render_block(
            "scene", "SCN-001", "民政局门口", scene["block"],
            {"space": "The entrance: steps on the left, glass doors centre."})
        assert no_master is None and "缺场景母图提示词" in no_master_error, no_master_error
        no_space, no_space_error = render_block(
            "scene", "SCN-001", "民政局门口", scene["block"],
            {"master_prompt": "16:9 电影感场景母版"})
        assert no_space is None and "缺英文空间句" in no_space_error, no_space_error

        prop = _find_block(prop_block, "道具", "牛皮纸袋")
        prop_text, prop_error = render_block("prop", "PRP-001", "牛皮纸袋", prop["block"], {
            "material": "牛皮纸，浅棕", "size_ref": "A4 大小", "wear": "折角",
            "unique": "红色民政局章", "prompt": "1:1 纯白背景单件道具",
            "form": "A worn brown kraft-paper envelope, A4 size.",
        })
        assert prop_text and not prop_error, prop_error

        # ── 群像卡（GRP）：3 格横拼 16:9、零文字、不刻个体五官 ──
        assert PROMPT_BATCH_OF_KIND[GROUP_KIND] == PROMPT_BATCH_CHARACTER, \
            "群像卡归人物批（单开 group 批每章多一次模型调用）"
        group = _find_block(group_block, GROUP_CN, "宋府家丁")
        assert group is not None, "`## 群像：` 必须能被 _blocks 识别"
        group_row = {
            "uniform": "灰布短打+黑腰带+同色布帽",
            "demographics": "25~40 岁男性为主，混 1~2 名中年女性",
            "height_band": "170~180cm，体格偏壮",
            "headcount": "同框 3~5 人，最多 10 人",
            "scene_bind": "SCN-002 宋府正厅",
        }
        group_text, group_error = render_block("group", "GRP-001", "宋府家丁",
                                               group["block"], group_row)
        assert group_text and not group_error, group_error
        assert TODO_MARK not in group_text
        for token in ("16:9", "2048×1152", "3 格横拼", "零文字", "不刻画个体五官",
                      "禁止出现主角", "① 统一制式", "⑤ 数量与密度基准", "⑦ 状态轨迹",
                      "群像单幅提示词", "视频默认投这张"):
            assert token in group_text, "群像板缺 %r：\n%s" % (token, group_text)
        assert _validate_block("group", "宋府家丁", group_text) is None, \
            _validate_block("group", "宋府家丁", group_text)
        # 人数带不是区间 → 拒写（只写「若干人」等于没锁人数）
        no_band_text, no_band_error = render_block("group", "GRP-001", "宋府家丁",
                                                   group["block"],
                                                   dict(group_row, headcount="人数视剧情而定"))
        assert no_band_text is None and "人数带" in no_band_error, no_band_error
        # 缺统一制式 → 拒写并点名
        no_uniform, no_uniform_error = render_block("group", "GRP-001", "宋府家丁",
                                                   group["block"], dict(group_row, uniform=""))
        assert no_uniform is None and "统一制式" in no_uniform_error, no_uniform_error

        # ── 三路上下文 + 画风单注入 + 标点无粘连（C-ASSET-CTX@1） ──

        with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8",
                  newline="\n") as handle:
            handle.write("第一章\n\n林晚推开庙门，袖口沾着香灰，眼底压着没睡够的青色。\n")
        with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
                  newline="\n") as handle:
            handle.write("# 画风锁\n\n## STYLE 块\n\n```\n"
                         "3D CG stylized, soft frontal key light, low contrast.\n```\n")
        char_items = [{"code": "CHR-001", "kind": "character", "name": "林晚"}]
        solo_data = {"items": [{"code": "CHR-001", "kind": "character",
                                "name": "林晚", "first_chapter": 1}]}
        solo_text = build_messages(project, 1, PROMPT_BATCH_CHARACTER,
                                   char_items, solo_data)[1]["content"]
        assert "兄弟角色已占用特征" not in solo_text, "单角色项目第②路整段跳过：%s" % solo_text

        sibling_appearance = "\n".join([
            "① 脸型骨相：方正粗犷国字脸", "② 眉形：粗平浓眉", "③ 眼型眼窝：重眼睑细眼",
            "④ 瞳色反光：浓墨黑瞳", "⑤ 鼻梁山根：阔鼻扁平", "⑥ 唇形唇色：厚唇微撇",
            "⑦ 下颌线：宽阔刚硬", "⑧ 耳廓：中等略张", "⑨ 标志性特征：左脸颊一道三厘米旧疤"])
        sibling_block = build_assets._stub_char("CHR-002", "陆时衍", pending=True).replace(
            "待填槽：无原文，由填槽模型按角色身份推导", sibling_appearance)
        asset_store.mutate_batch(
            project,
            expected_revision=asset_store.load_registry(project, strict=True).revision,
            ops=[
                {"op": "add_identity", "entity_id": "ENT-CHR-002", "base_code": "CHR-002",
                 "kind": "character", "canonical_name": "陆时衍",
                 "prompt_locks": {"face": sibling_appearance, "fact_status": "confirmed"}},
                {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "base",
                 "label": "默认", "from": {"chapter": 1}, "design_text": "陆时衍"},
            ],
        )

        two_chars = {"items": [
            {"code": "CHR-001", "kind": "character", "name": "林晚", "first_chapter": 1},
            {"code": "CHR-002", "kind": "character", "name": "陆时衍", "first_chapter": 1},
        ]}
        user_text = build_messages(project, 1, PROMPT_BATCH_CHARACTER,
                                   char_items, two_chars)[1]["content"]
        assert "① 身份/行为依据" in user_text and "身份设定：林晚（主角" in user_text, user_text
        assert "原著片段" in user_text and "推开庙门" in user_text, user_text
        assert "② 兄弟角色已占用特征" in user_text, user_text
        assert "标志性特征必须因人而异" in user_text, user_text
        assert "禁用与任何兄弟角色相同的表述" in user_text, user_text
        assert "左脸颊一道三厘米旧疤" in user_text, user_text
        assert "③ 外观 10 项尚无定稿" in user_text, user_text
        assert "已定稿外观 10 项" not in user_text, user_text
        # 此阶段画风气文件只有英文 STYLE 块（无「资产图画风句」小节）：
        # 资产生图提示词绝不注入英文 STYLE 块（R1 单注入语义）
        assert "3D CG stylized" not in user_text, "资产生图不得注入英文 STYLE 块：%s" % user_text
        for glued in ("。，", "，。", "。。", "，，", "、、", "；；"):
            assert glued not in user_text, "提示词出现标点粘连 %r" % glued
        assert _strip_punct_glue("压平光影。，她转身") == "压平光影。她转身"
        assert _strip_punct_glue("深景深，，明亮曝光") == "深景深，明亮曝光"

        # ── 题材设计语言（F1）：无原文描写时按题材默认推导 ──
        # 陆时衍的 registry 身份只有名字、原著里也没有切片：只有它走「无原文描写」分支，
        # 题材段才追加（林晚有身份设定 + 原著片段，原文 > 题材默认）。
        with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
                  newline="\n") as handle:
            handle.write("# 画风锁\n\n## 资产图画风句\n\n```\n"
                         "国风玄幻游戏美术，纯白无缝背景。\n```\n\n"
                         "## STYLE 块\n\n```\n3D CG stylized.\n```\n")
        genre_text = build_messages(
            project, 1, PROMPT_BATCH_CHARACTER,
            [{"code": "CHR-002", "kind": "character", "name": "陆时衍"}],
            two_chars)[1]["content"]
        assert "题材默认（国风玄幻）" in genre_text, genre_text
        assert "男性角色默认长发" in genre_text and "短发仅限现代题材或原文写明" in genre_text, \
            genre_text
        assert "禁现代便服" in genre_text, genre_text
        # 资产图画风句只注入一次（中文画风句进提示词，英文 STYLE 块绝不注入）
        assert genre_text.count("国风玄幻游戏美术") == 1, \
            "资产图画风句在单个提示词内只注入一次：%s" % genre_text
        assert "3D CG stylized" not in genre_text, "资产生图不得注入英文 STYLE 块"
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("✓ asset_prompt self-test 通过（目标筛选 / JSONL 截断 / 块渲染 / 资产锁预校验 / "
          "场景块=母版+空间句（九宫格可选，不落九宫格小节与契约行） / 缺 master/space 保持占位 / "
          "群像卡 16:9·3 格·零文字·不刻个体五官 / 人数带与缺字段拒写 / "
          "占位外观由模型推导 / 三路上下文 / 画风单注入 / 标点无粘连 / 题材默认推导）")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="资产提示词写回（库文件；--self-test 单跑判据）")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    return cmd_selftest(args) if args.self_test else 0
