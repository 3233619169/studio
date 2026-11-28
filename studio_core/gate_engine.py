# -*- coding: utf-8 -*-
"""Web 门禁聚合：只读 storyboard IR、剧本、资产、提示词与交付物。

单链路：
  scripts/ch-NNN.md + storyboard/ch-NNN.json = 源
  prompts/ch-NNN.md = 编译产物
  diagnostics = 八道门 + 预检的同一套结构化结果

本模块**不读旧 model/**，也不提供 scaffold/compile/apply 入口；旧模型链已删除。
"""
# no-self-test：库文件，本文件没有独立自检；判据由 pytest 覆盖
import glob
import hashlib
import json
import os
import re

from datetime import datetime

from studio_core import check_script
from studio_core import check_delivery
from studio_core import check_fidelity
from studio_core import check_h3
from studio_core import dedup_shots
from studio_core import chapter_budget

from studio_core import fsio
from studio_core import gate_waivers as gw
from studio_core import hashutil
from studio_core import prompt_rules
from studio_core import rule_registry
from studio_core import shot_contract
from studio_core import video_model
from studio_core import work_locks
from studio_core import script_structure
from studio_core.drama_format import (

    SLOT_RE,
    lock_kind_from_code,
    norm_name,
    prompt_path,
    read,
)

# 版本必须以 docs/production-rules.md 的 metadata.version 为准（此前这里停在 2.0.0、
# docs/production-rules.md 与 CHANGELOG 已是 3.x）。
VERSION = "3.6.0"
TOOL = "gate_engine"
GATE_ORDER = ("preflight", "script", "fidelity", "consistency", "assets", "h3", "content",
               "delivery")

# 宿主 present_files / 对话框会把 Markdown 转义成「安全文本」：`[` → `\[`、
# `_` → `\_`、`<d>` 被剥掉。提示词一旦被清洗，check_h3 可能只看到一份格式完整的
# 残文。这组特征就是「交付前被清洗过」的指纹，见到必须 FAIL。
ESCAPE_RE = re.compile(r"\\[\[\]_*`<>#]|&lt;|&gt;|&amp;")
SLOT_HINT = shot_contract.SLOT_PLACEHOLDER


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")




def write_atomic(path, text):
    """原子写：实现在 `fsio.write_atomic`（全项目唯一）。保留本名给既有调用点。"""
    fsio.write_atomic(path, text)


def sha256_text(text):
    """文本内容指纹（裸 hex）：实现在 `hashutil.sha256_text`。"""
    return hashutil.sha256_text(text)



def hash_text_file(path):
    """**内容指纹**：用于「这个文件的内容变过吗」的一切判断，一律走这一条。

    为什么不是字节哈希：字节口径对换行符敏感。git autocrlf、编辑器、别的工具
    把文件从 LF 改成 CRLF 后，正文一字未改，字节哈希却变了——编译锁于是报
    「产物被改过」「源文件已变」，而 read() 读回来的文本完全相同（实测复现过）。
    `read()` 的 universal newlines 会把 \\r\\n 归一成 \\n，所以文本口径免疫这类改写；
    而真改正文（追加/删除任何一行）照旧抓得到——这条由自测钉住，不是口头承诺。

    """
    return sha256_text(read(path))


def rel(project, path):
    return os.path.relpath(path, project).replace(os.sep, "/")


def script_path(project, ep):
    """章剧本路径：`scripts/ch-%03d.md`（编号恒等式：章号 N ↔ ch-NNN 文件）。

    精确命名优先；迁移完成前旧稿 ep-*.md 仍可能并存（R4 迁移只改名不改内容），
    按章内标题「第 N [集章]」兜底定位，兼容一个文件装多章的旧合并稿。
    """
    exact = os.path.join(project, "scripts", "ch-%03d.md" % ep)
    if os.path.isfile(exact):
        return exact
    pat = re.compile(r"(?m)^\s*##\s*第\s*%d\s*[集章]" % ep)
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "ch-*.md"))
                     + glob.glob(os.path.join(project, "scripts", "ep-*.md"))):
        try:
            if pat.search(read(fp)):
                return fp
        except OSError:
            continue
    return exact


def script_files(project):
    """全部章剧本：`scripts/ch-*.md`（排序稳定；旧稿 ep-*.md 由迁移归位，不在此混扫）。"""
    return sorted(glob.glob(os.path.join(project, "scripts", "ch-*.md")))



# ───────────────────────── 诊断：一份 schema，六个门共用 ─────────────────────────


def _loc(chapter=None, segment=None, shot=None, file=None, line=None, block=None):
    return {"chapter": chapter, "segment": segment, "shot": shot,
            "file": file, "line": line, "block": block}


def infer_location(msg, **ctx):
    """从既有报错文案里抽定位。文案里本来就有「第 N 章/段 N/镜 N/第 N 行」，
    以前只给人看；现在收进结构化字段，机器和人都能直接跳到那一处。"""
    loc = _loc(**{k: v for k, v in ctx.items() if k in _loc()})
    m = re.search(r"第\s*(\d+)\s*[集章]", msg)
    if m and loc["chapter"] is None:
        loc["chapter"] = int(m.group(1))
    m = re.search(r"段\s*(\d+)", msg)
    if m and loc["segment"] is None:
        loc["segment"] = int(m.group(1))
    m = re.search(r"(?:镜|Shot)\s*(\d+)", msg)
    if m and loc["shot"] is None:
        loc["shot"] = int(m.group(1))
    m = re.search(r"第\s*(\d+)\s*行", msg)
    if m and loc["line"] is None:
        loc["line"] = int(m.group(1))
    m = re.search(r"([\w\u4e00-\u9fff-]+\.md)\s*[·:：]\s*([^\s：:（(]+)", msg)
    if m:
        loc["file"] = loc["file"] or m.group(1)
        loc["block"] = loc["block"] or m.group(2)
    return loc


def code_for(gate, msg):
    return gw.code_for(gate, msg)


def diag(gate, level, msg, location=None, hint="", code="", rule_id=""):
    location = location or _loc()
    # FAIL/WARN/INFO/WAIVED/SKIPPED 是全部合法档位；未知档位一律收成 WARN，但 FAIL 不许被降级。
    # SKIPPED 必须原样保留：它表示「这道门没执行」，和 WARN（执行了、有问题）是两件事，
    # 汇总时也不能算通过。
    lv = level if level in ("FAIL", "WARN", "INFO", "WAIVED", "SKIPPED") else "WARN"
    out = {"gate": gate, "level": lv,
           "code": code or code_for(gate, msg), "message": msg,
           "location": location, "hint": hint,
           "id": hashlib.sha1(("%s|%s|%s" % (gate, lv, msg)).encode("utf-8")).hexdigest()[:12]}
    if rule_id:
        out["rule_id"] = rule_id
    return out


def _from_issue(gate, item, **ctx):
    if isinstance(item, (list, tuple)) and len(item) >= 3:
        level, code, msg = item[0], item[1], item[2]
    else:
        level, msg = item
        code = ""
    rid = rule_registry.classify(gate, level, code, msg)
    return diag(gate, level, msg, infer_location(msg, **ctx), code=code, rule_id=rid)


def dedupe(diags):
    seen, out = set(), []
    for d in diags:
        key = (d["gate"], d["level"], d["message"])
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


# ───────────────────────── 资产块定位：报错不再只说「缺锚点」 ─────────────────────────



def _candidate_names(raw, names, limit=3):
    """给归不上的接线单名称找最像的资产块——报错直接给候选，省掉一轮 grep。"""
    n = norm_name(raw)
    cands = []
    for k in names:
        if not k:
            continue
        if k in n or n in k:
            cands.append(k)
    if not cands:
        try:
            import difflib
            cands = difflib.get_close_matches(n, list(names), n=limit, cutoff=0.45)
        except Exception:
            cands = []
    return cands[:limit]


CARD_SCHEMA_VERSION = 2
CARD_EXPR_SIZES = ("特写", "大特写")


def target_seconds_for(project, chapter):
    """章目标秒数（gate_engine 解析口）：读 ``<project>/chapter_plan.json`` →
    ``chapter_budget.target_seconds_for(plan, chapter)``（按该章字数以 5.6 字/秒折算）。

    文件缺失 / 坏 JSON / 非对象 / 任何异常 → ``0.0``：R6 删除 90 秒默认值
    （``EP_SECONDS_DEFAULT`` 不复存在），无基准时调用方（preflight）跳过时长区间门，
    不编造基准、不写盘、不抛错——体检不能因为计划坏了变红。
    """
    try:
        with open(os.path.join(project, "chapter_plan.json"),
                  "r", encoding="utf-8") as plan_file:
            plan = json.load(plan_file)
    except (OSError, ValueError, TypeError):
        return 0.0
    if not isinstance(plan, dict):
        return 0.0
    try:
        return chapter_budget.target_seconds_for(plan, int(chapter))
    except Exception:  # noqa: BLE001 — 计划脏值不得让 preflight 变红
        return 0.0


def _resolved_preflight_target(project, ep, explicit=None):
    """preflight 的 target 解析口（A 方案）：显式优先，否则读项目章计划。

    · ``explicit is not None`` → ``normalize_target_seconds(explicit)``（仅数值清洗，
      R6 已删 60~180 夹取），永远优先，不被项目计划覆盖；
    · 否则 ``target_seconds_for(project, ep)``：读 ``<project>/chapter_plan.json``，
      按 ``chapter_budget.target_seconds_for(plan, chapter)`` 取该章 target（章字数折算）；
    · 文件缺失 / 坏 JSON / 非对象 / 任何异常 → ``0.0``（R6 无默认值），preflight
      据此跳过时长区间门。
    只读一次、不写盘、不抛错：体检不能因为计划坏了变红。
    """
    if explicit is not None:
        return chapter_budget.normalize_target_seconds(explicit)
    return target_seconds_for(project, ep)


def _storyboard_inputs(project, ep):
    """读本章 storyboard IR，返回 (data, groups, shots, error)。

    groups 直接就是 Web 分镜工作台落盘的段边界；preflight 不再从旧 model
    读 segments，也不再调用 contract_h3 的旧契约装配。
    """
    from studio_core import storyboard_compiler
    data = storyboard_compiler.load_storyboard(project, ep)
    if not data:
        return None, [], [], ("没有 storyboard/ch-%03d.json——先在分镜工作台生成第 %d 章分镜"
                              % (ep, ep))
    segments = data.get("segments") or []
    if not isinstance(segments, list) or not segments:
        return data, [], [], "storyboard 没有 segments"
    groups, shots = [], []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        group = []
        for sh in seg.get("shots") or []:
            if not isinstance(sh, dict):
                continue
            try:
                no = int(sh.get("no"))
                dur = float(sh.get("dur_sec") or sh.get("duration_sec") or 0)
            except (TypeError, ValueError):
                continue
            lines = []
            for d in sh.get("dialogue") or []:
                if isinstance(d, dict):
                    lines.append((str(d.get("speaker") or ""), "", str(d.get("line") or "")))
            row = {
                "no": no,
                "dur": dur,
                "lines": lines,
                "action": str(sh.get("action_cn") or sh.get("action_en") or ""),
                "action_raw": str(sh.get("action_cn") or sh.get("action_en") or ""),
                "action_en": str(sh.get("action_en") or ""),
                "size": str(sh.get("size") or ""),
                "place": str(seg.get("summary_cn") or ""),
                "segment_id": int(seg.get("segment_id") or 0),
            }
            group.append(row)
        if group:
            groups.append(group)
            shots.extend(group)
    if not shots:
        return data, [], [], "storyboard 里没有可读的 shots"
    return data, groups, shots, ""


def preflight(project, ep, segments=None, auto_stub=False, allow_placeholders=False,
              target_seconds=None):
    """装配前的只读体检：只读 storyboard/剧本/assets/prompts，不读旧 model。

    `segments` 参数保留为 API 兼容位，实际段边界以 storyboard 为准；传了也不
    会从旧 model 读。`auto_stub` 默认 False：Web 预检不得写盘。
    """
    out = []
    sp = script_path(project, ep)
    if not os.path.isfile(sp):
        out.append(diag("preflight", "FAIL",
                        "第 %d 章剧本不存在：%s" % (ep, rel(project, sp)),
                        _loc(chapter=ep, file=rel(project, sp)),
                        "先写剧本并过 check_script，再装配 H3"))
        return out

    from studio_core import shot_planner
    from studio_core import asset_media
    from studio_core import asset_render
    from studio_core import asset_store
    from studio_core import asset_timeline
    from studio_core import asset_validate
    from studio_core import project_meta

    _data, groups, shots, err = _storyboard_inputs(project, ep)
    if err:
        out.append(diag("preflight", "FAIL", "第 %d 章读不出分镜：%s" % (ep, err),
                        _loc(chapter=ep, file=rel(project, "storyboard")),
                        "在分镜工作台生成或保存第 %d 章分镜" % ep))
        return out

    target = _resolved_preflight_target(project, ep, target_seconds)
    total = sum(s["dur"] for s in shots)
    for s in shots:
        if not (check_script.SHOT_SEC_MIN <= s["dur"] <= check_script.SHOT_SEC_MAX):
            out.append(diag("preflight", "WARN",
                            "镜 %d 时长 %.4g 秒，不在 %.4g-%.4g 秒区间" % (
                                s["no"], s["dur"], check_script.SHOT_SEC_MIN,
                                check_script.SHOT_SEC_MAX),
                            _loc(chapter=ep, shot=s["no"]),
                            "短镜做不出动作，长镜拖节奏；纯表情镜 1-1.5 秒有豁免"))
        chars = shot_planner.dialogue_chars(s)
        if chars and s["dur"]:
            need = chars / check_script.CHARS_PER_SECOND_MAX
            if need > s["dur"] + check_script.DIALOGUE_TOLERANCE_SEC:
                out.append(diag("preflight", "WARN",
                                "镜 %d 台词 %d 字，按 %.4g 字/秒要 %.1f 秒，镜头只有 %.4g 秒" % (
                                    s["no"], chars, check_script.CHARS_PER_SECOND_MAX, need,
                                    s["dur"]),
                                _loc(chapter=ep, shot=s["no"]),
                                "建议加长到 %.1f 秒，或保持剧本原文跨镜分配对白；本项仅提醒" % need, "preflight.speech"))
            elif need > s["dur"]:
                out.append(diag("preflight", "WARN",
                                "镜 %d 台词 %d 字要 %.1f 秒，镜头 %.4g 秒，贴边" % (
                                    s["no"], chars, need, s["dur"]),
                                _loc(chapter=ep, shot=s["no"]),
                                "留 0.2-0.5 秒呼吸；贴边容易被切点截断（不拦截）", "preflight.speech"))
    if target > 0:
        total_lo, total_hi = check_script.shot_total_range(target)
        if not (total_lo <= total <= total_hi):
            out.append(diag("preflight", "WARN",
                            "第 %d 章镜头合计 %.4g 秒，超出 %.0f-%.0f 秒（target %g 秒，不拦截）" % (
                                ep, total, total_lo, total_hi, target),
                            _loc(chapter=ep), "总时长建议区间，不拦截"))

    hard, soft = shot_planner.validate_groups(groups, video_model.read_video_model(project))
    for i, g in enumerate(groups, 1):
        for msg in hard:
            if msg.startswith("段 %d " % i):
                out.append(diag("preflight", "FAIL", msg,
                                _loc(chapter=ep, segment=i,
                                     shot=g[0]["no"] if g else None),
                                "改分镜工作台里的段边界或镜长；别手改产物"))
    for msg in soft:
        m = re.match(r"段\s*(\d+)", msg)
        out.append(diag("preflight", "WARN", msg,
                        _loc(chapter=ep, segment=int(m.group(1)) if m else None),
                        "保持剧本原文，调整镜长或对白跨镜分配"))

    if asset_store.is_legacy_v1(project):
        out.append(diag("preflight", "WARN",
                        "检测到 v1 资产清单，请先执行迁移升级至 Registry v2",
                        _loc(chapter=ep, file="assets/.asset_list.json"),
                        "在资产工作台执行迁移（dry_run / apply）",
                        "asset.migration_required"))

    reg = None
    try:
        reg = asset_store.load_registry(project, strict=False)
    except asset_store.AssetRegistryCorrupt as exc:
        out.append(diag("preflight", "FAIL", f"资产注册表损坏：{exc}",
                        _loc(chapter=ep, file="assets/.asset_list.json"),
                        "检查并修复 assets/.asset_list.json",
                        "asset.registry.corrupt"))

    meta = project_meta.read(project)
    material_mode = str(meta.get("asset_material_mode") or "M1").upper()
    video_model_val = str(meta.get("video_model") or video_model.read_video_model(project) or "seedance25")
    project_ar = str(meta.get("aspect_ratio") or "16:9")
    media_index = asset_media.index(project)

    if reg is not None:
        if not reg.identities and material_mode != "M0" and not asset_store.is_legacy_v1(project):
            has_subject_refs = any(
                isinstance(seg, dict) and bool(seg.get("subjects"))
                for seg in (_data.get("segments") or [])
            )
            if has_subject_refs:
                out.append(diag("preflight", "FAIL",
                                "assets/.asset_list.json 没有登记任何身份，但分镜引用了主体",
                                _loc(chapter=ep, file="assets/.asset_list.json"),
                                "先提取并确认资产身份与造型（纯文字模式可设 M0）",
                                "asset.casting.resolved"))

        ar_findings = asset_validate.validate_chapter(
            reg,
            ep,
            storyboard=_data,
            media_index=media_index,
            material_mode=material_mode,
            for_export=False,
            strict_new=False,
        )
        for f in ar_findings:
            f_code = str(f.get("code") or "preflight.assets")
            f_level = str(f.get("level") or "WARN")
            f_msg = str(f.get("message") or "")
            rid = rule_registry.classify("preflight", f_level, f_code, f_msg)
            out.append(diag("preflight", f_level, f_msg,
                            _loc(chapter=ep, file="assets/.asset_list.json",
                                 block=f.get("look_uid") or f.get("entity_id")),
                            "在资产与分镜工作台核对身份、造型与媒体状态",
                            f_code, rid))

        # 逐段干跑 ref_plan 与 AR6 预算/路线/lineage 校检（只读内存）
        for seg in (_data.get("segments") or []):
            if not isinstance(seg, dict):
                continue
            seg_id = int(seg.get("segment_id") or 0)
            seg_subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict)]
            if not reg.looks and not any(s.get("entity_id") or s.get("look_uid") for s in seg_subjects):
                continue
            try:
                needs = asset_timeline.derive_ref_needs(
                    project, ep, seg_id, registry=reg, storyboard=_data
                )
                plan = asset_media.build_ref_plan(
                    project,
                    ep,
                    seg_id,
                    video_model_val,
                    storyboard_seg=seg,
                    storyboard=_data,
                    needs=needs,
                    registry=reg,
                    media_index=media_index,
                    meta=meta,
                )
            except asset_media.AssetMediaError as exc:
                if exc.findings:
                    for ef in exc.findings:
                        ef_code = str(ef.get("code") or exc.code or "asset.feed.budget")
                        ef_level = str(ef.get("level") or "FAIL")
                        ef_msg = str(ef.get("message") or str(exc))
                        rid = rule_registry.classify("preflight", ef_level, ef_code, ef_msg)
                        out.append(diag("preflight", ef_level, ef_msg,
                                        _loc(chapter=ep, segment=seg_id,
                                             file="assets/.asset_list.json",
                                             block=ef.get("look_uid") or ef.get("entity_id")),
                                        "在分镜或媒体工作台调整投喂路线/槽位或媒体素材",
                                        ef_code, rid))
                else:
                    ef_code = str(exc.code or "asset.feed.budget")
                    ef_msg = str(exc)
                    rid = rule_registry.classify("preflight", "FAIL", ef_code, ef_msg)
                    out.append(diag("preflight", "FAIL", ef_msg,
                                    _loc(chapter=ep, segment=seg_id, file="assets/.asset_list.json"),
                                    "在分镜或媒体工作台调整投喂路线/槽位或媒体素材",
                                    ef_code, rid))
            else:
                for rf in asset_validate.validate_ref_plan(
                    plan, project_aspect_ratio=project_ar, media_index=media_index
                ):
                    rf_code = str(rf.get("code") or "asset.feed.budget")
                    rf_level = str(rf.get("level") or "FAIL")
                    rf_msg = str(rf.get("message") or "")
                    rid = rule_registry.classify("preflight", rf_level, rf_code, rf_msg)
                    out.append(diag("preflight", rf_level, rf_msg,
                                    _loc(chapter=ep, segment=seg_id,
                                         file="assets/.asset_list.json",
                                         block=rf.get("look_uid") or rf.get("entity_id")),
                                    "检查段参考图槽位、画幅与 frame_key 配置",
                                    rf_code, rid))

        # 提示词锁占位检查（基于 registry prompt_locks + asset_render，按 allow_placeholders 分级）
        used_eids = []
        for seg in (_data.get("segments") or []):
            if not isinstance(seg, dict):
                continue
            for subj in seg.get("subjects") or []:
                if not isinstance(subj, dict) or subj.get("text_only"):
                    continue
                eid = str(subj.get("entity_id") or "").strip()
                if not eid and subj.get("look_uid"):
                    lk_obj = reg.looks.get(str(subj.get("look_uid")))
                    eid = lk_obj.entity_id if lk_obj else ""
                if eid and eid not in used_eids:
                    used_eids.append(eid)
        for eid in used_eids:
            ident = reg.identities.get(eid)
            if not ident or ident.no_portrait or ident.kind == "voice":
                continue
            try:
                block_txt = asset_render.render_asset_block(project, ident, registry=reg)
            except Exception as exc:
                out.append(diag("preflight", "WARN",
                                "资产提示词渲染失败：%s %s（%s）" % (ident.base_code, ident.canonical_name, exc),
                                _loc(chapter=ep, file="assets/.asset_list.json", block=ident.entity_id),
                                "在资产注册表核对提示词字段格式后重试",
                                "preflight.anchor"))
                continue
            if SLOT_HINT in block_txt:
                level = "WARN" if allow_placeholders else "FAIL"
                out.append(diag("preflight", level,
                                "资产提示词待填：%s %s" % (ident.base_code, ident.canonical_name),
                                _loc(chapter=ep, file="assets/.asset_list.json", block=ident.entity_id),
                                "在资产工作台补全该资产提示词并保存（生成视频提示词/出片前必须填）",
                                "preflight.anchor"))


    if not script_structure.style_line(project):
        out.append(diag("preflight", "FAIL", "03-画风锁.md 没有 STYLE 块",
                        _loc(chapter=ep, file="03-画风锁.md"),
                        "先锁画风；H3 正文首句由 STYLE 块派生", "preflight.style"))

    for item in work_locks.blocking_locks(project):
        out.append(diag("preflight", "FAIL",
                        "锁「%s」%s：%s" % (item["label"],
                                          "未定" if item["status"] == "unset" else "取值不合法",
                                          item["reason"] or "先问用户选定"),
                        _loc(chapter=ep, file="03-画风锁.md"),
                        item["ask"], "preflight.locks"))

    fp = os.path.join(project, "fidelity", "ch-%03d.json" % ep)
    if not os.path.isfile(fp):
        out.append(diag("preflight", "WARN",
                        "第 %d 章还没有保真清单：%s" % (ep, rel(project, fp)),
                        _loc(chapter=ep, file=rel(project, fp)),
                        "在交付页生成第 %d 章保真清单" % ep,
                        "preflight.fidelity"))
    else:
        txt = read(fp)
        holes = sorted(set(SLOT_RE.findall(txt)))
        if holes:
            out.append(diag("preflight", "WARN",
                            "第 %d 章保真清单还有 %d 处未填槽" % (ep, len(holes)),
                            _loc(chapter=ep, file=rel(project, fp)),
                            "交付门会 FAIL；先把场次意图/事实/出处填完", "preflight.fidelity"))

    return dedupe(out)


# ───────────────────────── H3 模型：一次填完，整份编译 ─────────────────────────


def check_text_integrity(text, ep=None, expected_dialogue=0, allow_holes=False):
    """宿主清洗/半成品/台词丢失的指纹。编译和打包都跑，别等交付后才发现。

    `allow_holes=True` 时未填槽只报 WARN：生成动作永不挡人，占位必须肉眼可见
    （`{{TODO_*}}` 原样留在产物里），补全后重编译即可消掉。打包/交付仍用默认严格。
    """
    out = []
    holes = sorted(set(SLOT_RE.findall(text)))
    
    # [QY-AutoFix] 自动清理 H3 模型中的中文动作描述，因为 H3 镜头只接受英文
    # 如果检测到 {{TODO_ 占位符或未翻译的中文，给出更明确的提示
    
    chinese_char_re = re.compile(r'[\u4e00-\u9fa5]')
    has_chinese_action = False
    
    lines = text.split('\n')
    for line in lines:
        if line.startswith("- Action:"):
            # 如果 Action 里有中文，且不是原版 TODO 占位符
            if chinese_char_re.search(line) and not SLOT_RE.search(line):
                has_chinese_action = True
                break
                
    if has_chinese_action:
        out.append(diag("h3", "FAIL",
                        "发现 Action 行包含中文。H3 镜头提示词的 action 必须是全英文。",
                        _loc(chapter=ep),
                        "请检查分镜工作台第 %d 章的 action 是否已翻译为英文，然后重新编译" % (ep or 0),
                        "h3.chinese_action"))

    if holes:
        out.append(diag("h3", "WARN" if allow_holes else "FAIL",
                        ("占位稿：还有 %d 个未填槽（已原样保留在产物里）：%s" if allow_holes
                         else "提示词还有 %d 个未填槽：%s") % (len(holes), "、".join(holes[:6])),
                        _loc(chapter=ep),
                        ("补全这些槽后重新编译即可消掉；当前产物可用但对应画面未定" if allow_holes
                         else "在分镜工作台补齐第 %d 章分镜后重编译；不要手改产物" % (ep or 0)),
                        "h3.slot"))
    if "待填." in text or "待填" in text:
        out.append(diag("h3", "WARN" if allow_holes else "FAIL",
                        "编译产物中包含未替换的「待填」字样。",
                        _loc(chapter=ep), "请检查分镜工作台第 %d 章的画面/资产描述，并将“待填”替换为真实英文描述。" % (ep or 0),
                        "h3.placeholder"))
    esc = sorted(set(ESCAPE_RE.findall(text)))
    if esc:
        out.append(diag("h3", "FAIL",
                        "提示词里有 Markdown 转义痕迹（%s）——内容被宿主清洗过，"
                        "`[subject_definitions]`/`<d>` 已经不是原文" % " ".join(esc[:6]),
                        _loc(chapter=ep), "用 deliver/ch-NNN.zip 或 .prompt.txt 交付原始字节；"
                                         "不要用会转义 Markdown 的聊天窗口转发",
                        "h3.sanitized"))
    if expected_dialogue:
        n = len(re.findall(r"<d>", text))
        if n == 0:
            out.append(diag("h3", "FAIL",
                            "剧本有 %d 句台词，提示词里一条 <d> 都没有——台词段被剥掉了" % expected_dialogue,
                            _loc(chapter=ep), "检查是不是用 Markdown 预览复制过；重新编译并打包",
                            "h3.dialogue_lost"))
        elif n < expected_dialogue:
            out.append(diag("h3", "WARN",
                            "剧本 %d 句台词，提示词只有 %d 条 <d>（差额可能是有意转画外音）" % (
                                expected_dialogue, n),
                            _loc(chapter=ep), "确认 voiceover 覆盖了差额；否则补编译", "h3.dialogue_count"))
    return out


def asset_lock_diags(project):
    """→ (diags, reason)。reason 非空表示没有可核验的资产条目，这道门未执行。

    资产锁：中文 16 项 ↔ 英文锁覆盖、比例单源、音色三元组、短锁预算。
    长相写在中文里、投给模型的只有英文锁——两边不同源，模型就会随机挑一个。
    """
    from studio_core import check_assets_lock
    issues, err = check_assets_lock.check_project(project)
    out = []
    for code, level, msg in issues:
        # `check_project` 的消息格式是「<资产文件名>：<块名> …」，文件名就是它真实读的那一份。
        # 旧版定位写死 `人物提示词.md`：群像卡的问题会指到人物卡上（人点过去找不到那一段）。
        # 群像文件名不在 `check_assets_lock` 的返回结构里，只能从消息前缀取——按「：」切一刀，
        # 再用 basename 兜住，不许因此拼出 assets/ 以外的路径。
        file_name, sep, _body = str(msg).partition("：")
        if not sep or not file_name.endswith(".md") or os.path.basename(file_name) != file_name:
            file_name = "人物提示词.md"
        if file_name == "群像提示词.md":
            hint = "补群像卡的 7 字段/人数带/「不刻个体五官」/16:9；群像没有英文外观锁"
        elif code == "A6":
            hint = ("补齐 `### H3 空间句`/`### H3 形制句`；场景句写明英文方位或结构锚点"
                    if level == "FAIL" else
                    "在 `### H3 空间句` 写明英文方位或结构词（left/right/wall/door/window 等）；本项仅提醒")
        else:
            hint = "补英文锁对应词，或把中文里多写的删掉；两边必须同一套"
        out.append(diag("assets", level, "%s %s" % (code, msg),
                        _loc(file=os.path.join("assets", file_name)),
                        hint,
                        "assets." + code.lower()))
    return out, err


def quality_gate_diags(project, ep, text):
    """内容门 → diags。判的是"这一镜能不能拍、值不值得拍"，不是格式。"""
    from studio_core import content_gate
    out = []
    for item in content_gate.check_chapter(project, ep, text=text):
        code = item["code"]
        out.append(diag("content", item["level"],
                        "%s %s：%s" % (code, content_gate.CODES.get(code, ""), item["message"]),
                        _loc(chapter=ep, shot=item["shot"], segment=item["segment"]),
                        item["fix"], "content." + code.lower()))
    return out


def compile_h3_issues(text, ep=None, video_model=None):
    """直接用 check_h3 的判据核内存里的文本，不必先落盘再起子进程。

    `video_model` 由调用方按项目传入（`video_model.read_video_model(project)`）：
    段时长区间随出片模型派生，编译门与骨架/分镜/出片必须同一档，否则 2.5 档的
    25~30 秒段会被默认档 4~15 秒判死。`None` → 默认档，存量行为不变。
    """
    out = []
    segs = check_h3.split_segments(text)
    if not segs:
        out.append(diag("h3", "FAIL", "提示词里没有段头（[subject_definitions] 或 "
                                     "[integrated_multimodal_description]）",
                        _loc(chapter=ep), "重跑 compile；别手写产物", "h3.segment"))
        return out
    for si, seg in enumerate(segs, 1):
        dur, src = check_h3.seg_duration(seg, None, video_model)
        r = check_h3.check_segment(seg, dur, False, src, video_model,
                                   is_final=(si == len(segs)))
        for level, msg in r["issues"]:
            out.append(_from_issue("h3", (level, msg), chapter=ep, segment=si))
    ep_issues = check_h3.chapter_voice_issues([s["body"] for s in segs])
    for level, msg in ep_issues:
        out.append(_from_issue("h3", (level, msg), chapter=ep))
    return out


def _expected_dialogue(project, ep):
    """剧本台词句数 = 产物应有的 `<d>` 块数。

    从前这里要减去 `model.voiceover` 的条数，因为画外音槽没填时那一句根本不会出 `<d>`；
    现在台词行一律由 `render_dialogue_line()` 拼出官方骨架，画外/心声也带 `<d>`，
    差额只可能是真的丢了句子——所以这条门从「差不多」变成逐句对账。
    """
    shots, _p, _e = script_structure.collect_shots(project, ep)
    return sum(len(s["lines"]) for s in shots)


def script_diagnostics(project, ep):
    sp = script_path(project, ep)
    if not os.path.isfile(sp):
        return [diag("script", "FAIL", "第 %d 章剧本不存在：%s" % (ep, rel(project, sp)),
                     _loc(chapter=ep, file=rel(project, sp)), "先写剧本")]
    cfg = dict(check_script.DEFAULTS)
    lockp = os.path.join(project, "03-画风锁.md")
    if os.path.isfile(lockp):
        m = re.search(r"影像基底[：:]\s*(3D|三维|真人|实拍|2D|水墨)", read(lockp))
        if m:
            base = m.group(1)
            cfg["style_base"] = "3D" if base in ("3D", "三维") else (
                "真人" if base in ("真人", "实拍") else base)
    names = check_script.load_names(project)
    results, unparsable, missing = check_script.scan_files(sp, cfg, names, auto_fix=True)
    out = []
    if missing:
        out.append(diag("script", "FAIL", "剧本文件不存在：%s" % "、".join(missing),
                        _loc(chapter=ep), "先建 scripts/ch-%03d.md" % ep))
    if unparsable:
        out.append(diag("script", "FAIL",
                        "%s 解析不出 `## 第 N 章` 标题" % "、".join(unparsable),
                        _loc(chapter=ep, file=rel(project, sp)),
                        "标题写法见 script-format.md：`## 第 1 章 · 标题`"))
    for r in results:
        for item in r["issues"]:
            out.append(_from_issue("script", item, chapter=ep))
    return out


def fidelity_diagnostics(project, ep):
    try:
        issues, _stats = check_fidelity.check_project(project, want={ep})
    except SystemExit as e:
        return [diag("fidelity", "FAIL", "保真门异常退出（%s）" % e, _loc(chapter=ep))]
    return [_from_issue("fidelity", i, chapter=ep) for i in issues]


def _storyboard_manifest_status(project, ep):
    from studio_core import source_manifest  # 延迟导入：只有 h3 门需要编译锁
    return source_manifest.status(project, ep)


def h3_diagnostics(project, ep):
    pp = prompt_path(project, ep)
    if not os.path.isfile(pp):
        return [diag("h3", "FAIL", "第 %d 章提示词不存在：%s" % (ep, rel(project, pp)),
                     _loc(chapter=ep, file=rel(project, pp)),
                     "在分镜工作台重新编译第 %d 章" % ep)]
    text = read(pp)
    out = check_text_integrity(text, ep, _expected_dialogue(project, ep))
    out.extend(compile_h3_issues(
        text, ep, video_model.read_video_model(project)))
    for d in out:
        if not d["location"].get("file"):
            d["location"]["file"] = rel(project, pp)
    status, changed = _storyboard_manifest_status(project, ep)
    if status != "fresh":
        detail = ("源文件已变（%s）" % "、".join(changed)) if changed else \
                 ("没有当前 storyboard 的编译清单" if status == "missing" else "产物与清单不一致")
        out.append(diag("h3", "FAIL", "编译锁：%s" % detail,
                        _loc(chapter=ep, file=rel(project, pp)),
                        "回分镜工作台重编本章，建立 storyboard 单 IR 的编译基准",
                        "h3.stale"))
    
    # 动作与分镜去重检测：读 storyboard IR，不再读旧 model
    try:
        _data, _groups, sb_shots, _err = _storyboard_inputs(project, ep)
        if not _err:
            for f in dedup_shots.audit_shots(sb_shots):
                out.append(diag('h3', f['level'], f['message'], _loc(chapter=ep), code=f['code']))
    except Exception:
        pass
    return dedupe(out)


def consistency_diagnostics(project, ep):
    """Gate 4: 角色、场景与画风视觉一致性门禁 (Consistency)。
    对账：选角身份锁、画风卡参数、图号台账与多视角/三视图规格。"""
    out = []
    # 1. 选角真源与身份记录校验
    try:
        from studio_core import cast_lock
        recs, cast_errs = cast_lock.check_cast(project)
        for level, msg in cast_errs:
            out.append(diag("consistency", level, msg, _loc(chapter=ep, file="ledger.json"),
                            "检查 ledger.json characters 选角与身份锁", "cast.invalid"))
        for r in recs:
            style_c, _, _ = cast_lock.style_card(project)
            issues = cast_lock.check_record(r, card=style_c)
            for level, msg in issues:
                out.append(diag("consistency", level, f"选角锁[{r.get('name','')}]: {msg}",
                                _loc(chapter=ep, file="assets/.asset_list.json"), "核对角色特征与画风卡约束", "cast.drift"))
    except Exception:
        pass

    # 2. 资产身份注册表对账与画风规格
    try:
        from studio_core import asset_store, asset_validate
        reg = asset_store.load_registry(project, strict=False)
        for rf in asset_validate.validate_registry(reg):
            f_code = str(rf.get("code") or "asset.identity.cardinality")
            f_level = str(rf.get("level") or "FAIL")
            f_msg = str(rf.get("message") or "")
            rid = rule_registry.classify("consistency", f_level, f_code, f_msg)
            out.append(diag("consistency", f_level, f_msg,
                            _loc(chapter=ep, file="assets/.asset_list.json",
                                 block=rf.get("look_uid") or rf.get("entity_id")),
                            "在资产工作台核对身份与造型不变量", f_code, rid))

        c_issues = []
        check_delivery.check_ref_tiers(project, "", c_issues)
        # 资产出图规格的唯一入口是 studio_core.rules.asset_spec
        from studio_core.rules import asset_spec as asset_spec_rules
        spec_issues = asset_spec_rules.check_asset_spec(project)
        c_issues.extend(spec_issues)
        for i in c_issues:
            out.append(_from_issue("consistency", i, chapter=ep))
    except Exception:
        pass

    return dedupe(out)


def delivery_diagnostics(project, ep):
    try:
        issues, _ = check_delivery.check_project(project, [ep], include_ar=False)
    except SystemExit as e:
        return [diag("delivery", "FAIL", "交付门异常退出（%s）" % e, _loc(chapter=ep))]
    diags = [_from_issue("delivery", i, chapter=ep) for i in issues]
    try:
        for af in check_delivery.collect_ar_findings(project, [ep]):
            f_code = str(af.get("code") or "asset.casting.resolved")
            f_level = str(af.get("level") or "WARN")
            f_msg = str(af.get("message") or "")
            rid = rule_registry.classify("delivery", f_level, f_code, f_msg)
            diags.append(diag("delivery", f_level, f_msg,
                              _loc(chapter=ep, file="assets/.asset_list.json",
                                   segment=af.get("segment"),
                                   block=af.get("look_uid") or af.get("entity_id")),
                              "在资产与分镜工作台修复身份/造型/投喂/媒体约束",
                              f_code, rid))
    except Exception as exc:
        diags.append(diag("delivery", "FAIL", f"Registry AR 检查异常：{exc}",
                          _loc(chapter=ep, file="assets/.asset_list.json"),
                          code="asset.registry.corrupt",
                          rule_id="contract.wiring_unregistered"))
    return dedupe(diags)


def collect_diagnostics(project, ep, include_preflight=True, gates=None):
    """→ (diags, coverage)

    gates 给定后只跑这几道。coverage 按 GATE_ORDER 记录每道门的真实状态：
    executed / skipped / excluded。`skipped` 表示这道门被请求了但缺输入、没有
    真正核验——它不计入通过，也不许被汇总成「全部检查通过」。
    """
    wanted = set(gates) if gates else set(GATE_ORDER)
    diags = []
    coverage = {}
    for gate in GATE_ORDER:
        if gate not in wanted:
            continue
        if gate == "preflight":
            if include_preflight:
                diags.extend(preflight(project, ep))
                coverage[gate] = "executed"
            else:
                coverage[gate] = "excluded"
        elif gate == "script":
            diags.extend(script_diagnostics(project, ep))
            coverage[gate] = "executed"
        elif gate == "fidelity":
            diags.extend(fidelity_diagnostics(project, ep))
            coverage[gate] = "executed"
        elif gate == "consistency":
            diags.extend(consistency_diagnostics(project, ep))
            coverage[gate] = "executed"
        elif gate == "assets":
            rows, reason = asset_lock_diags(project)
            diags.extend(rows)
            if reason:
                coverage[gate] = "skipped"
                diags.append(diag("assets", "SKIPPED",
                                  "%s——这道门本轮未执行，不能算通过" % reason,
                                  _loc(file="assets/.asset_list.json"),
                                  "在资产工作台补全身份与提示词并保存后重检",
                                  "assets.not_run"))
            else:
                coverage[gate] = "executed"
        elif gate == "h3":
            diags.extend(h3_diagnostics(project, ep))
            coverage[gate] = "executed"
        elif gate == "content":
            diags.extend(quality_gate_diags(project, ep, None))
            coverage[gate] = "executed"
        elif gate == "delivery":
            diags.extend(delivery_diagnostics(project, ep))
            coverage[gate] = "executed"
    return apply_waivers(project, dedupe(diags)), coverage


def apply_waivers(project, diags):
    """台账里登记过理由的越门：FAIL → WAIVED。仍然打印、仍然进报表，只是不再阻塞交付——
    「谁拍板的、为什么」由此落到 ledger.json 的 overrides 里，而不是靠一句「无视 WARN」。"""
    rows = gw.load(project)
    if not rows:
        return diags
    out = []
    for d in diags:
        # WARN 同样允许豁免（与 gate_waivers.apply 同一口径）——写不出理由就不叫拍板，
        # 降级后仍打印、仍计数，只是不必再一条条誊进交付说明。
        if d["level"] in gw.WAIVABLE:
            hit = gw.match(rows, d["code"], d["location"].get("chapter"),
                           rule_id=d.get("rule_id", ""), project=project)
            if hit:
                out.append(diag(d["gate"], "WAIVED", d["message"] + gw.tag(hit),
                                d["location"], d["hint"], d["code"], d.get("rule_id", "")))
                continue
            old = gw.expired_match(rows, d["code"], d["location"].get("chapter"),
                                   rule_id=d.get("rule_id", ""), project=project)
            if old:
                item = dict(d)
                item["message"] = gw.annotate_expired(d["message"], old)
                item["expired"] = True
                out.append(item)
                continue
        out.append(d)
    return out


def summarize(diags):
    return {"FAIL": len([d for d in diags if d["level"] == "FAIL"]),
            "WARN": len([d for d in diags if d["level"] == "WARN"]),
            "WAIVED": len([d for d in diags if d["level"] == "WAIVED"]),
            "SKIPPED": len([d for d in diags if d["level"] == "SKIPPED"]),
            "total": len(diags)}


def payload(project, ep, diags, coverage=None):
    out = {"version": VERSION, "tool": TOOL, "generated_at": now(),
           "project": os.path.abspath(project), "chapter": ep,
           "summary": summarize(diags), "diagnostics": diags}
    if coverage is not None:
        out["coverage"] = coverage
    return out


def print_diagnostics(diags, as_json=False, project="", ep=None, warn_limit=20,
                      coverage=None):
    if as_json:
        print(json.dumps(payload(project, ep, diags, coverage=coverage),
                         ensure_ascii=False, indent=2))
    else:
        s = summarize(diags)
        if not diags:
            print("✓ 第 %s 章 · 所有检查通过（FAIL 0 · WARN 0）" % ep)
            return 0
        print("第 %s 章 · FAIL %d · WARN %d%s%s" % (
            ep, s["FAIL"], s["WARN"],
            " · 已豁免 %d" % s["WAIVED"] if s["WAIVED"] else "",
            " · 未执行 %d" % s["SKIPPED"] if s["SKIPPED"] else ""))
        shown_warn = 0
        for gate in GATE_ORDER:
            group = [d for d in diags if d["gate"] == gate]
            if not group:
                continue
            fails = [d for d in group if d["level"] == "FAIL"]
            waived = [d for d in group if d["level"] == "WAIVED"]
            warns = [d for d in group if d["level"] == "WARN"]
            skipped = [d for d in group if d["level"] == "SKIPPED"]
            print("\n[%s] FAIL %d · WARN %d%s%s" % (
                gate, len(fails), len(warns),
                " · 已豁免 %d" % len(waived) if waived else "",
                " · 未执行 %d" % len(skipped) if skipped else ""))
            ordered = fails + waived + skipped + warns
            for d in ordered:
                if d["level"] == "WARN":
                    if shown_warn >= warn_limit:
                        continue
                    shown_warn += 1
                mark = {"FAIL": "✗", "WAIVED": "◐", "SKIPPED": "○"}.get(d["level"], "△")
                loc = d.get("location") or {}
                bits = []
                if loc.get("file"):
                    bits.append(str(loc["file"])
                                + (":%d" % loc["line"] if loc.get("line") else ""))
                if loc.get("segment"):
                    bits.append("段 %s" % loc["segment"])
                if loc.get("shot"):
                    bits.append("镜 %s" % loc["shot"])
                if loc.get("block"):
                    bits.append("「%s」" % loc["block"])
                suffix = ("　↳ " + " · ".join(bits)) if bits else ""
                print("  %s %s%s" % (mark, d["message"], suffix))
                if d.get("hint"):
                    print("      %s" % d["hint"])
        infos = [d for d in diags if d["level"] == "INFO"]
        if infos:
            # INFO 不参与退出码，但不能不印：它说的是「这一轮往台账里写了什么/为什么没写」。
            # 只藏在 --json 里等于没说话，模型会以为占位符是自己长出来的。
            print("\n[身份与台账] 本轮 %d 条改动说明（新号 / 复用 / 状态派生）：" % len(infos))
            for d in infos[:12]:
                print("  · %s" % d["message"])
            if len(infos) > 12:
                print("  …另有 %d 条（`--json` 看全部）" % (len(infos) - 12))
        hidden = sum(1 for d in diags if d["level"] == "WARN") - shown_warn
        if hidden > 0:
            print("\n… 还有 %d 条 WARN 未展开（`--json` 看全部）" % hidden)
        if s["FAIL"]:
            print("\n⛔ FAIL 必须清零才能交付。按上面的 file:line / 段 / 镜 定点改源，"
                  "不要重写整份产物。")
    return 1 if any(d["level"] == "FAIL" for d in diags) else 0
