#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结构化交付核心：H3 模型、预检、编译、统一诊断、打包。

一句话架构：
  剧本/资产/接线单 = 人写的源（Markdown，保持可读）
  model/ep-NNN.json = 本集 H3 的创作决定（唯一需要模型填的输入）
  prompts/ep-NNN.md = 编译产物（禁止手改；改 model 再 compile）
  diagnostics = 六道门 + 预检的同一套结构化结果

这样把「生成物当草稿改」变成「改输入、重编译」，也把散在六个脚本里的
报错收成一份带定位的清单。旧脚本仍是判据真源，这里只编排，不另立标准。
"""
# no-self-test：库文件，本文件没有独立自检；判据由 drama.py --self-test（scaffold→apply→编译锁）覆盖
import copy
import glob
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import zipfile
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import build_h3
import build_seedance
import check_continuity
import check_delivery
import check_fidelity
import check_h3
import check_script
import check_seedance
import compile_manifest
import dedup_shots
import episode_budget
import episode_plan
import fsio
import gate_waivers as gw
import hashutil
import prompt_rules
import segment_contract
import shot_contract
import video_model
import work_locks
from drama_format import SLOT_RE, lock_kind_from_code, norm_name, prompt_path, read

# 版本必须以 SKILL.md 的 metadata.version 为准（此前这里停在 2.0.0、
# SKILL.md 与 CHANGELOG 已是 3.x）。
VERSION = "3.6.0"
MODEL_DIR = "model"
DELIVER_DIR = "deliver"
TOOL = "drama_core"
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


def sha256_file(path):
    """文件字节指纹（裸 hex）：实现在 `hashutil.sha256_file`；文件缺失按原语义抛错。"""
    digest = hashutil.sha256_file(path)
    if digest is None:
        raise FileNotFoundError(path)
    return digest


def hash_text_file(path):
    """**内容指纹**：用于「这个文件的内容变过吗」的一切判断，一律走这一条。

    为什么不是 sha256_file：字节口径对换行符敏感。git autocrlf、编辑器、别的工具
    把文件从 LF 改成 CRLF 后，正文一字未改，字节哈希却变了——编译锁于是报
    「产物被改过」「源文件已变」，而 read() 读回来的文本完全相同（实测复现过）。
    `read()` 的 universal newlines 会把 \\r\\n 归一成 \\n，所以文本口径免疫这类改写；
    而真改正文（追加/删除任何一行）照旧抓得到——这条由自测钉住，不是口头承诺。

    什么场合仍该用 sha256_file：**字节级完整性**校验（zip 解包后文件有没有损坏），
    那种场合要看的是字节，不是语义。见 `package_episode` 的 MANIFEST。
    """
    return sha256_text(read(path))


def rel(project, path):
    return os.path.relpath(path, project).replace(os.sep, "/")


def model_path(project, ep):
    return os.path.join(project, MODEL_DIR, "ep-%03d.json" % ep)


def lock_path(project, ep):
    return os.path.join(project, MODEL_DIR, "ep-%03d.lock.json" % ep)




def script_path(project, ep):
    """精确命名优先；兼容一个文件装多集的旧稿（如 `scripts/ep-001-003.md`）。"""
    exact = os.path.join(project, "scripts", "ep-%03d.md" % ep)
    if os.path.isfile(exact):
        return exact
    pat = re.compile(r"(?m)^\s*##\s*第\s*%d\s*集" % ep)
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "ep-*.md"))):
        try:
            if pat.search(read(fp)):
                return fp
        except OSError:
            continue
    return exact


# ───────────────────────── 诊断：一份 schema，六个门共用 ─────────────────────────


def _loc(episode=None, segment=None, shot=None, file=None, line=None, block=None):
    return {"episode": episode, "segment": segment, "shot": shot,
            "file": file, "line": line, "block": block}


def infer_location(msg, **ctx):
    """从既有报错文案里抽定位。文案里本来就有「第 N 集/段 N/镜 N/第 N 行」，
    以前只给人看；现在收进结构化字段，机器和人都能直接跳到那一处。"""
    loc = _loc(**{k: v for k, v in ctx.items() if k in _loc()})
    m = re.search(r"第\s*(\d+)\s*集", msg)
    if m and loc["episode"] is None:
        loc["episode"] = int(m.group(1))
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


def diag(gate, level, msg, location=None, hint="", code=""):
    location = location or _loc()
    # FAIL/WARN/INFO/WAIVED/SKIPPED 是全部合法档位；未知档位一律收成 WARN，但 FAIL 不许被降级。
    # SKIPPED 必须原样保留：它表示「这道门没执行」，和 WARN（执行了、有问题）是两件事，
    # 汇总时也不能算通过。
    lv = level if level in ("FAIL", "WARN", "INFO", "WAIVED", "SKIPPED") else "WARN"
    return {"gate": gate, "level": lv,
            "code": code or code_for(gate, msg), "message": msg,
            "location": location, "hint": hint,
            "id": hashlib.sha1(("%s|%s|%s" % (gate, lv, msg)).encode("utf-8")).hexdigest()[:12]}


def _from_issue(gate, item, **ctx):
    level, msg = item
    return diag(gate, level, msg, infer_location(msg, **ctx))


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


def asset_locations(project):
    """→ {规范名: {file, line, heading, anchors:{kind: line}}}，给缺锚点报错用。"""
    out = {}
    for fn, kind in (("人物提示词.md", "person"), ("场景提示词.md", "scene"),
                     ("道具提示词.md", "prop")):
        path = os.path.join(project, "assets", fn)
        if not os.path.isfile(path):
            continue
        cur = None
        for no, line in enumerate(read(path).splitlines(), 1):
            s = line.strip()
            m = build_h3.LOCK_HEADING.match(s)
            if m:
                cur = norm_name(m.group(1))
                out[cur] = {"file": "assets/" + fn, "line": no, "heading": s,
                            "kind": kind, "anchors": {}}
                continue
            m = build_h3.LOCK_BODY.match(s)
            if m and cur:
                key = m.group(1).replace("H3", "").strip()
                out[cur]["anchors"][key] = no
    return out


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


def model_shot_is_combat(model, no, default):
    """逐镜打斗标记：显式 ``shots[n].is_combat`` 优先于集标题「（打戏）」规则。

    其它集没有这个键，行为完全等于旧口径（default 由集标题判定），
    所以这只是「显式覆盖」，不是改默认。
    """
    if not isinstance(model, dict):
        return default
    row = (model.get("shots") or {}).get(str(no)) if isinstance(model.get("shots"), dict) else None
    if isinstance(row, dict) and isinstance(row.get("is_combat"), bool):
        return row["is_combat"]
    return default


CARD_OBJECT_PREFIX = "被|把|将|给|让|对|朝|向|往|冲|替|为|跟|在|从|于"
CARD_QUIET_TAIL = "身后|身前|面前|背后|身侧|旁边|两侧|侧后"
# combat.initiation 的主动动词白名单（只判「有没有发起方动作」，不判措辞好坏）。
# 按词干前缀匹配，覆盖 -s/-ed/-ing；不在表里的动词一律算「没有」。宁可漏不可误。
COMBAT_ACTIVE_STEMS = ("sweep", "strik", "struck", "wrench", "snap", "driv", "drove",
                       "step", "rais", "pull", "thrust", "cut", "grab", "punch", "kick")
COMBAT_ACTIVE_RE = re.compile(r"\b(?:%s)" % "|".join(COMBAT_ACTIVE_STEMS), re.I)


def card_mentions_as_actor(text, name):
    """人名是否以「主体 / 独立在场」形态出现；逐次出现判断，任一非豁免即算。

    豁免（宁漏勿错）：
    - 所属格：`叶飞的退路 / 叶飞的手 / 叶飞的剑`（名字后紧跟「的」）
    - 动作对象 / 方向 / 被动：名字前紧跟 `被/把/将/给/让/对/朝/向/往/冲/替/为/跟/在/从/于`
    - 空间参照：`在 X 身后 / 从 X 身后 / 向 X 面前`（前缀 + 方位词）
    """
    text = str(text or "")
    for hit in re.finditer(re.escape(name), text):
        before = text[max(0, hit.start() - 4):hit.start()]
        after = text[hit.end():hit.end() + 4]
        if after.startswith("的"):
            continue
        if re.search(r"(?:%s)(?:着)?$" % CARD_OBJECT_PREFIX, before):
            continue
        if re.match(r"(?:%s)" % CARD_QUIET_TAIL, after) and re.search(
                r"(?:在|从|于|往|向|朝)(?:着)?$", before):
            continue
        return True
    return False


def card_character_names(project, model):
    """code → 可读名集合（`_context` 的 label/asset + ledger 的 name/aliases）。

    只收 CHR 主体；拿不到 code 的名字无法归属，宁可不判。
    ledger 目前没有 `aliases` 键时自然只收全名，不编造数据。
    """
    names = {}
    for seg in ((model.get("_context") or {}).get("segments") or []):
        for sub in (seg.get("subjects") or []):
            if not isinstance(sub, dict):
                continue
            code = str(sub.get("code") or "").strip()
            if not code.startswith("CHR"):
                continue
            bucket = names.setdefault(code, set())
            for key in ("label", "asset"):
                value = str(sub.get(key) or "").strip()
                if value:
                    bucket.add(value)
    ledger = {}
    ledger_path = os.path.join(project, "ledger.json")
    if os.path.exists(ledger_path):
        try:
            with open(ledger_path, encoding="utf-8") as stream:
                ledger = json.load(stream)
        except (OSError, ValueError):
            ledger = {}
    for ch in (ledger.get("characters") or []):
        if not isinstance(ch, dict):
            continue
        name = str(ch.get("name") or "").strip()
        if not name:
            continue
        for bucket in names.values():
            if name in bucket:
                for alias in ([name] + list(ch.get("aliases") or [])):
                    alias = str(alias).strip()
                    if alias:
                        bucket.add(alias)
    return {code: sorted(values) for code, values in names.items()}


def card_combat_initiation_hint(initiation, opponents):
    """`initiation` 是否像「对手状态」→ 原因字符串；空串表示未见异常。

    语义（写数据时必须遵守）：`initiation` = 发起方在**首次接触之前**的第一个主动动作，
    不是对手弱点，也不是环境态势。两条判据都宁可漏：以对手名开头，或全句找不到一个
    白名单里的主动动词，任一命中只报 WARN。
    """
    text = str(initiation or "").strip()
    if not text:
        return ""
    low = text.lower()
    for name in opponents:
        if name and low.startswith(name.lower()):
            return "以对手「%s」开头" % name
    if not COMBAT_ACTIVE_RE.search(text):
        return "没有主动动词"
    return ""


def card_english_names(project, model):
    """code → 英文显示名（`Ye Fei`/`Zhang Chao`），只给 `combat.initiation` 人名判据用。

    中文台账名匹配不了英文正文，所以从资产锁开头取英文名；取不到返回空表，
    判据退化为「只看有没有主动动词」。只收 CHR。
    """
    assets = build_h3.parse_assets(project)
    out = {}
    for seg in ((model.get("_context") or {}).get("segments") or []):
        for sub in (seg.get("subjects") or []):
            if not isinstance(sub, dict):
                continue
            code = str(sub.get("code") or "").strip()
            if not code.startswith("CHR") or code in out:
                continue
            label = str(sub.get("label") or "").strip()
            name = shot_contract.card_display_name(
                build_h3.asset_entry(assets, label, code), code)
            if name and name != code:
                out[code] = [name]
    return out


def card_ledger_variants(project):
    """角色名 → 已登记的变体名集合；没有 `variants` 键的角色不进表（=跳过校验）。

    元素兼容对象 `{"name": "blood"}` 与裸字符串 `"blood"`；`base` 恒合法。
    台账坏了就返回空表——变体表是补充数据，不能因为读不到它把整集判失败。
    """
    path = os.path.join(project, "ledger.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as stream:
            ledger = json.load(stream)
    except (OSError, ValueError):
        return {}
    out = {}
    for ch in (ledger.get("characters") or []):
        if not isinstance(ch, dict) or "variants" not in ch:
            continue
        name = str(ch.get("name") or "").strip()
        if not name:
            continue
        bucket = {"base"}
        for item in (ch.get("variants") or []):
            if isinstance(item, dict):
                value = str(item.get("name") or "").strip()
            elif isinstance(item, str):
                value = item.strip()
            else:
                value = ""
            if value:
                bucket.add(value)
        out[name] = bucket
    return out


def card_diagnostics(project, ep, model, shots):
    """镜头卡判据（仅 ``_meta.card_schema >= 2`` 的集启用）。

    W23 起区分「还没填」和「填错了」：每镜三键 `cast/is_combat/combat` 结构齐全
    （空数组、显式 false、四栏空串）且值全空＝还没开始填，不 FAIL，整集合并成一条
    WARN `card.unfilled`；一旦有任何值或打戏标记，就按「填了一半」检查——结构缺键
    报 FAIL `card.missing`，缺 cast 报 FAIL `card.cast`，标了打戏却四栏全空报
    FAIL `card.combat`。W25 补一条 WARN `card.combat_orphan`：`combat` 有内容但
    `is_combat` 不是 true 时照实说出来，因为渲染层只看开关，内容会被静默丢弃。
    老 model 没有 card_schema 时一条都不出，其它集行为不变。
    英文措辞是否被改写，这里不做判断——机器没有语义等价基准。
    """
    if not isinstance(model, dict):
        return []
    meta = model.get("_meta") if isinstance(model.get("_meta"), dict) else {}
    try:
        schema = int(meta.get("card_schema") or 0)
    except (TypeError, ValueError):
        schema = 0
    if schema < CARD_SCHEMA_VERSION:
        return []
    out = []
    rows = model.get("shots") if isinstance(model.get("shots"), dict) else {}
    names = card_character_names(project, model)
    english_names = card_english_names(project, model)
    # code → 该角色已登记的变体集合；ledger 没写 variants 的角色对应不到，
    # 校验时自然跳过（不升级旧台账）。
    ledger_variants = card_ledger_variants(project)
    allowed_variants = {}
    for code, bucket in names.items():
        for candidate in bucket:
            if candidate in ledger_variants:
                allowed_variants[code] = ledger_variants[candidate]
                break

    # 跨镜招式重复：先按「path 优先、其次 impact」收集，再按 (字段, 去空白全文) 分组。
    combat_rows = []
    for s in shots:
        no = int(s["no"])
        row = rows.get(str(no))
        if not isinstance(row, dict) or row.get("is_combat") is not True:
            continue
        combat = row.get("combat") if isinstance(row.get("combat"), dict) else {}
        field = ""
        value = ""
        for candidate in ("path", "impact"):
            raw = str(combat.get(candidate) or "").strip()
            if re.sub(r"\s+", "", raw):
                field, value = candidate, raw
                break
        if field:
            combat_rows.append((no, field, re.sub(r"\s+", "", value), value))
    dup_groups = {}
    for no, field, normalized, value in combat_rows:
        dup_groups.setdefault((field, normalized), []).append((no, value))
    dup_by_shot = {}
    for (field, _normalized), items in dup_groups.items():
        if len(items) < 2:
            continue
        shot_nos = [no for no, _value in items]
        message = "镜 %s 的 combat.%s 完全相同：%s" % (
            "、".join(str(no) for no in shot_nos), field, items[0][1])
        for no in shot_nos:
            dup_by_shot.setdefault(no, []).append(message)

    unfilled = []
    is_act = _is_action_episode(project, ep)
    for s in shots:
        no = int(s["no"])
        row = rows.get(str(no))
        loc = _loc(episode=ep, shot=no)
        if not isinstance(row, dict):
            unfilled.append(no)
            continue
        cast = row.get("cast")
        combat = row.get("combat") if isinstance(row.get("combat"), dict) else {}
        flag = model_shot_is_combat(model, no, is_act)
        cast_filled = isinstance(cast, list) and any(
            isinstance(x, dict) and str(x.get("id") or "").strip() for x in cast)
        combat_filled = any(str(combat.get(k) or "").strip()
                            for k in ("initiation", "path", "impact", "recovery"))
        # 开关与内容脱钩（W25）：渲染层的门是 `shot["is_combat"] is True`
        # （shot_contract.render_card_lines），`combat` 非空但开关不是 true 时，
        # 四栏内容会被静默丢弃——既不进提示词，也不触发上面任何一条判据。
        if combat_filled and row.get("is_combat") is not True:
            filled_steps = [k for k in ("initiation", "path", "impact", "recovery")
                            if str(combat.get(k) or "").strip()]
            out.append(diag("preflight", "WARN",
                            "镜 %d 的 combat 已填 %d 栏但 is_combat 不是 true，"
                            "这些内容不会被渲染进提示词" % (no, len(filled_steps)), loc,
                            "要用这些动作就把 is_combat 打开；不用就清空 combat 四栏",
                            "card.combat_orphan"))
        if not cast_filled and not combat_filled and flag is not True:
            # 三键值全空：还没开始填。不 FAIL，整集最后并成一条 WARN。
            unfilled.append(no)
            continue
        # 已经开始填（有值或标了打戏）：三键结构必须齐，缺一不可。
        missing = [k for k in shot_contract.CARD_SLOTS if k not in row]
        if missing:
            out.append(diag("preflight", "FAIL",
                            "镜 %d 的镜头卡填了一半：缺 %s" % (no, "、".join(missing)), loc,
                            "cast/is_combat/combat 三键要么都留空，要么一起填",
                            "card.missing"))
            continue
        if not isinstance(row.get("is_combat"), bool):
            out.append(diag("preflight", "FAIL",
                            "镜 %d 的 is_combat 必须是 true/false" % no, loc,
                            "用布尔值显式声明本镜是否打戏", "card.missing"))
            continue
        if not isinstance(cast, list) or not cast:
            out.append(diag("preflight", "FAIL", "镜 %d 没有 cast（谁出场不可查）" % no, loc,
                            "至少登记一个主体：id/variant/occurrences/expr", "card.cast"))
            continue
        ids = []
        for item in cast:
            if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                out.append(diag("preflight", "FAIL", "镜 %d 的 cast 有条目缺 id" % no, loc,
                                "每条至少 {id, variant, occurrences, expr}", "card.cast"))
                continue
            cid = str(item["id"]).strip()
            if cid in ids:
                out.append(diag("preflight", "FAIL", "镜 %d 的 cast 重复登记 %s" % (no, cid), loc,
                                "一镜同一主体只登记一条，用 occurrences 计次", "card.cast"))
            ids.append(cid)
            try:
                count = int(item.get("occurrences"))
            except (TypeError, ValueError):
                count = 0
            if count < 1:
                out.append(diag("preflight", "FAIL",
                                "镜 %d 的 %s occurrences 必须 >= 1" % (no, cid), loc,
                                "写了出场就要计次；不出场就别登记", "card.cast"))
        subject = str(row.get("subject") or "").strip()
        if subject and ids and subject != ids[0]:
            out.append(diag("preflight", "FAIL",
                            "镜 %d 的 subject=%s 与 cast[0]=%s 不一致" % (no, subject, ids[0]),
                            loc, "cast[0] 必须是落图主主体", "card.cast"))
        size = str((s.get("facts") or {}).get("size_cn") or "")
        primary = cast[0] if isinstance(cast[0], dict) else {}
        expr = str(primary.get("expr") or "").strip()
        if (size in CARD_EXPR_SIZES and str(primary.get("id") or "").startswith("CHR")
                and (not expr or expr == "none")):
            out.append(diag("preflight", "FAIL",
                            "镜 %d 是%s，主主体必须给 expr" % (no, size), loc,
                            "特写/大特写不写表情等于把表情交给下游猜；用 EXPR 枚举",
                            "card.expr"))
        combat = row.get("combat") if isinstance(row.get("combat"), dict) else {}
        if flag and not any(str(combat.get(k) or "").strip()
                            for k in ("initiation", "path", "impact", "recovery")):
            out.append(diag("preflight", "FAIL", "镜 %d 标了 is_combat 但 combat 四栏全空" % no,
                            loc, "至少填起手/路径/落点之一；收势可选", "card.combat"))
        # 动作密度：每步至少留 1 秒，装满即超载。只报超载，不报「3 秒只拍一个停」。
        steps = sum(1 for k in ("initiation", "path", "impact", "recovery")
                    if str(combat.get(k) or "").strip())
        dur = float(s.get("dur") or 0)
        if flag and steps and dur and dur < steps:
            out.append(diag("preflight", "WARN",
                            "镜 %d 的 combat 填了 %d 步但镜头只有 %.1f 秒（每步 %.2f 秒），"
                            "建议拆镜或减动作" % (no, steps, dur, dur / steps),
                            loc, "一步至少留 1 秒；动作多就把镜头拆开或删步",
                            "card.combat_density"))
        # initiation 语义：必须是发起方的首个主动动作，不能写成对手状态。
        initiation = str(combat.get("initiation") or "").strip()
        if flag and initiation:
            initiator = subject or (ids[0] if ids else "")
            opponents = []
            for cid in ids:
                if cid == initiator:
                    continue
                opponents.extend(names.get(cid) or [])
                opponents.extend(english_names.get(cid) or [])
            why = card_combat_initiation_hint(initiation, opponents)
            if why:
                out.append(diag("preflight", "WARN",
                                "镜 %d 的 combat.initiation 疑似态势描述（%s）：%s；"
                                "建议改写为接触前的第一个主动动作" % (no, why, initiation),
                                loc, shot_contract.PROMPT_COMBAT_INITIATION_RULE,
                                "card.combat_initiation"))
        # 名称覆盖：原文点名 + 此人不是本镜 subject + 也没进 cast → WARN。
        # 只认显式人名；空间指代（在X身后）与代词/泛指不算。只扫动作与说话人，
        # 不扫对白正文——对白里提到的人不一定入画，宁漏勿错。
        if ids and names:
            action = str(s.get("action") or "")
            speakers = " ".join(str(line[0]) for line in (s.get("lines") or []))
            for code, bucket in names.items():
                if code == subject or code in ids:
                    continue
                hits = [name for name in bucket
                        if name in speakers or card_mentions_as_actor(action, name)]
                if hits:
                    hit = sorted(hits, key=lambda value: (-len(value), value))[0]
                    out.append(diag("preflight", "WARN",
                                    "镜 %d 原文提到「%s」（%s），但 cast 未登记" % (no, hit, code),
                                    loc, "把 %s 加进 cast 并计次" % code, "card.cast_missing"))
        # 变体登记：只查「用了 ledger 没写的变体」；角色没写 variants 就整条跳过。
        for item in cast:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            variant = str(item.get("variant") or "").strip()
            allowed = allowed_variants.get(cid)
            if not cid or not variant or allowed is None or variant in allowed:
                continue
            out.append(diag("preflight", "WARN",
                            "镜 %d 的 %s 变体「%s」未在 ledger 登记" % (no, cid, variant),
                            loc, "在 ledger.json 的 characters[].variants 里补登记，或改用已登记的变体",
                            "card.variant"))
        for message in dup_by_shot.get(no, []):
            out.append(diag("preflight", "WARN", message, loc,
                            "两镜同一招式等于没写；改其中一镜的 path/impact", "card.combat_dup"))
    if unfilled:
        shown = "、".join(str(n) for n in unfilled[:10]) + ("…" if len(unfilled) > 10 else "")
        out.append(diag("preflight", "WARN",
                        "第 %d 集有 %d 镜尚未填写镜头卡（cast/is_combat/combat 全空）：镜 %s"
                        % (ep, len(unfilled), shown),
                        _loc(episode=ep), "开写后三键一起填；填一半会 FAIL", "card.unfilled"))
    return out


def _resolved_preflight_target(project, ep, explicit=None):
    """preflight 的 target 解析口（A 方案）：显式优先，否则只读项目计划。

    · ``explicit is not None`` → ``normalize_target_seconds(explicit)``，永远优先，
      不被项目计划覆盖（显式值非法时 normalize 回退 90，preflight 不抛）；
    · 否则读 ``<project>/episode_plan.json``，按
      ``episode_plan.target_seconds_for(plan, ep)`` 取该集 target（集不存在退计划顶层）；
    · 文件缺失 / 坏 JSON / 非对象 / 任何异常 → ``EP_SECONDS_DEFAULT``（90）。
    只读一次、不写盘、不抛错：体检不能因为计划坏了变红。
    """
    if explicit is not None:
        return episode_budget.normalize_target_seconds(explicit)
    try:
        with open(os.path.join(project, "episode_plan.json"),
                  "r", encoding="utf-8") as plan_file:
            plan = json.load(plan_file)
    except (OSError, ValueError, TypeError):
        return episode_budget.normalize_target_seconds(None)
    if not isinstance(plan, dict):
        return episode_budget.normalize_target_seconds(None)
    try:
        seconds = episode_plan.target_seconds_for(plan, int(ep))
    except Exception:  # noqa: BLE001 — 计划脏值不得让 preflight 变红
        return episode_budget.normalize_target_seconds(None)
    return episode_budget.normalize_target_seconds(seconds)


def preflight(project, ep, segments=None, auto_stub=True, allow_placeholders=False,
              target_seconds=None):
    """装配前的可行性体检。返回结构化诊断；有任何 FAIL 就不该进装配。

    单集 target 的解析（A 方案，缺省也能按项目自己的计划判）：
    · ``target_seconds is not None`` → 显式值最高优先（``normalize`` 后使用）；
    · ``target_seconds is None`` → 只读 ``<project>/episode_plan.json``，按
      ``episode_plan.target_seconds_for(plan, ep)`` 语义取该集 target（集不存在退
      计划顶层），再 ``normalize``；
    · 文件缺失 / 坏 JSON / 字段非法 / 任何异常 → 回退 ``EP_SECONDS_DEFAULT``（90），
      不抛错、不写盘。

    这样 ``compile_model`` / ``scaffold_model`` / CLI 等既有调用点即使一行不改，
    旧 60 秒项目也按 60 秒窗口判、90 秒项目按 90 秒窗口判，不会出现「计划说 60、
    体检按 90 判死」的分叉。整集镜头时长合计窗口按解析出的 target 派生
    （``check_script.shot_total_range``），不再写死 52~80 秒。

    ``auto_stub=False`` 是给「只读预检」用的：跳过 ``auto_stub_assets`` 的写盘
    补齐，不修改资产提示词骨架；默认 ``True``，既有调用方（``compile_model`` /
    ``scaffold_model`` 等）行为完全不变。``auto_stub=True`` 也**不再发新图号、
    不再写 04-素材接线单**：接线单的唯一写入者是资产清单（``asset_list``），
    这里只按已登记图号补提示词骨架，并把未登记的名字作为说明报出来。

    ``allow_placeholders`` 区分**骨架阶段**与**编译/出片阶段**：资产块里的
    ``{{TODO_*}}`` 是「待填」标记，不是「缺内容」。出骨架（``scaffold_model``）时
    应是可继续的提醒；生成视频提示词 / 编译 / 交付前的门必须仍然判 FAIL。
    · ``True``  → 占位符降为 WARN「资产块已建好，提示词待填」，不拦骨架生成；
    · ``False`` → 维持 FAIL（默认，既有语义不变）。
    ``auto_stub=False`` 的只读预检（``/api/storyboard/preflight-prompts``）必须保持
    默认 ``False``：那段关卡就在问「锚点填了没有」，不能把待填当通过。
    """
    out = []
    sp = script_path(project, ep)
    if not os.path.isfile(sp):
        out.append(diag("preflight", "FAIL",
                        "第 %d 集剧本不存在：%s" % (ep, rel(project, sp)),
                        _loc(episode=ep, file=rel(project, sp)),
                        "先写剧本并过 check_script，再装配 H3"))
        return out

    shots, place, err = build_h3.collect_shots(project, ep)
    if err:
        out.append(diag("preflight", "FAIL", "第 %d 集读不出分镜：%s" % (ep, err),
                        _loc(episode=ep, file=rel(project, sp)),
                        "补【镜】行并跑 check_script --explain"))
        return out

    # A 方案：缺省 target 时按项目自己的计划判（显式值永远优先），只读一次。
    target = _resolved_preflight_target(project, ep, target_seconds)

    # 模型已有显式分段时按它体检：check 和 apply 看的必须是同一套边界，
    # 否则会出现「check 绿、apply 却因分段失败」。scaffold 会把计划分段显式传进来。
    model, _merr = load_model(project, ep)
    if segments is None and model and model.get("segments"):
        try:
            segments = [int(n) for n in model["segments"]]
        except (TypeError, ValueError):
            segments = None

    # 分镜本身的硬区间：单镜 1.5-6 秒；整集合计按该集 target 派生（60 秒基准 52-80 秒）
    total = sum(s["dur"] for s in shots)
    for s in shots:
        if not (check_script.SHOT_SEC_MIN <= s["dur"] <= check_script.SHOT_SEC_MAX):
            out.append(diag("preflight", "WARN",
                            "镜 %d 时长 %.4g 秒，不在 %.4g-%.4g 秒区间" % (
                                s["no"], s["dur"], check_script.SHOT_SEC_MIN,
                                check_script.SHOT_SEC_MAX),
                            _loc(episode=ep, shot=s["no"]),
                            "短镜做不出动作，长镜拖节奏；纯表情镜 1-1.5 秒有豁免"))
        # 单镜台词预算：以前只有整集占比门，镜 3 塞 20 字 / 3 秒能一路绿到投喂。
        chars = build_h3.dialogue_chars(s)
        if chars and s["dur"]:
            # 语速上限与容差只有一个真源（check_script.CHARS_PER_SECOND_MAX /
            # DIALOGUE_TOLERANCE_SEC）：内容门 C7 与这里必须同一把尺，
            # 否则同一句台词一处判过关、另一处判念不完。
            need = chars / check_script.CHARS_PER_SECOND_MAX
            if need > s["dur"] + check_script.DIALOGUE_TOLERANCE_SEC:
                out.append(diag("preflight", "WARN",
                                "镜 %d 台词 %d 字，按 %.4g 字/秒要 %.1f 秒，镜头只有 %.4g 秒" % (
                                    s["no"], chars, check_script.CHARS_PER_SECOND_MAX, need,
                                    s["dur"]),
                                _loc(episode=ep, shot=s["no"]),
                                "建议加长到 %.1f 秒，或保持剧本原文跨镜分配对白；本项仅提醒" % need, "preflight.speech"))
            elif need > s["dur"]:
                out.append(diag("preflight", "WARN",
                                "镜 %d 台词 %d 字要 %.1f 秒，镜头 %.4g 秒，贴边" % (
                                    s["no"], chars, need, s["dur"]),
                                _loc(episode=ep, shot=s["no"]),
                                "留 0.2-0.5 秒呼吸；贴边容易被切点截断（不拦截）", "preflight.speech"))
    total_lo, total_hi = check_script.shot_total_range(target)
    if not (total_lo <= total <= total_hi):
        out.append(diag("preflight", "WARN",
                        "第 %d 集镜头合计 %.4g 秒，超出 %.0f-%.0f 秒（target %g 秒，不拦截）" % (
                            ep, total, total_lo, total_hi, target),
                        _loc(episode=ep), "总时长建议区间，不拦截"))

    # 动作来源对账（W3）：model 里登记过来源就逐镜比哈希，不等即该镜一条 action_drift。
    # 旧 model / golden 没有 `_meta.action_source`，直接跳过（不报「未登记」）。
    # 判据只抓「剧本动作改过、model 还没重扫」——抓不到英文 start/change/stop 是否已过期，
    # 那三格是人写的自由文本，机器没有共同基准可比。
    meta = model.get("_meta") if isinstance(model, dict) and isinstance(model.get("_meta"), dict) else {}
    src_map = meta.get("action_source") if isinstance(meta.get("action_source"), dict) else {}
    if src_map:
        cur_lines = _action_source_lines(project, ep)
        for s in shots:
            rec = src_map.get(str(s["no"]))
            if not isinstance(rec, dict):
                continue
            if rec.get("sha256") == sha256_text(_one_line(s["action"])):
                continue
            out.append(diag("preflight", "WARN",
                            "镜 %d 的动作已改，model 里的来源哈希与剧本不一致" % s["no"],
                            _loc(episode=ep, shot=s["no"], file=rel(project, sp),
                                 line=cur_lines.get(s["no"]) or rec.get("line")),
                            "先跑 scaffold 刷新来源，再把这一镜的英文 start/change/stop 重填一遍",
                            "action_drift"))

    # 镜头卡（W5）：只对 `_meta.card_schema>=2` 的集启用；老 model 一条不出。
    if model:
        out.extend(card_diagnostics(project, ep, model, shots))

    groups, notes, err = build_h3.plan_groups(
        shots, segments, video_model.read_video_model(project))
    if err:
        out.append(diag("preflight", "FAIL", "第 %d 集分不出段：%s" % (ep, err),
                        _loc(episode=ep), "先跑 build_h3 --plan 看建议边界"))
        return out
    hard, soft = build_h3.validate_groups(
        groups, video_model.read_video_model(project))
    for i, g in enumerate(groups, 1):
        for msg in hard:
            if msg.startswith("段 %d " % i):
                out.append(diag("preflight", "FAIL", msg,
                                _loc(episode=ep, segment=i,
                                     shot=g[0]["no"] if g else None),
                                "改剧本的镜长/断点，或 --segments 重切；别手改产物"))
    for msg in soft:
        m = re.match(r"段\s*(\d+)", msg)
        out.append(diag("preflight", "WARN", msg,
                        _loc(episode=ep, segment=int(m.group(1)) if m else None),
                        "保持剧本原文，调整镜长或对白跨镜分配"))

    # 接线单归名：这条以前要等装配全失败才发现，且只报「主体归名全失败」
    assets = build_h3.parse_assets(project)
    entries = build_h3.parse_wiring_entries(project)
    
    # [QY-AutoFix] 自动补齐缺失的资产提示词块，免去大模型手动敲 Markdown 的时间。
    # 只读预检（auto_stub=False）不得写盘；auto_stub=True 也只补「已登记图号」的块，
    # 发号与接线单写入统一收敛到资产清单（allow_mint=False，施工图 2.1.3）。
    if auto_stub:
        from build_assets import auto_stub_assets
        for note in auto_stub_assets(project, ep, shots, entries, assets,
                                     allow_mint=False) or []:
            # 说明必须进诊断流：藏在返回值里等于没说话。歧义身份是 WARN（要改或列进交付说明），
            # 复用/新号是 INFO（记账用，不阻塞）。
            out.append(diag("preflight", "WARN" if note.startswith("⚠") else "INFO", note,
                            _loc(episode=ep, file="04-素材接线单.md"),
                            "同一个人只许一个图号：异常状态走 -S 派生，认不准就先定身份再 scaffold"))

        # 重新加载补齐后的资产和接线单
        assets = build_h3.parse_assets(project)
        entries = build_h3.parse_wiring_entries(project)

    if not entries:
        out.append(diag("preflight", "FAIL", "04-素材接线单.md 没有登记任何图号",
                        _loc(episode=ep, file="04-素材接线单.md"),
                        "先按 init 骨架登记 CHR/SCN/PRP 图号"))
    locs = asset_locations(project)
    for code, label in entries:
        if not label.strip():
            continue
        if code.startswith("VOICE") or code.startswith("GRP"):
            continue
        key = build_h3.match_key(label, assets)
        if not key:
            cands = _candidate_names(label, list(assets))
            hint = ("候选资产块：" + "、".join(cands)) if cands else \
                   "assets/ 里没有相近块；先建 ## 角色：<名> / ## 场景：<名> / ## 道具：<名>"
            out.append(diag("preflight", "FAIL",
                            "接线单 %s「%s」对不上 assets 里的任何块" % (code, label),
                            _loc(episode=ep, file="04-素材接线单.md", block=label),
                            hint, "preflight.wiring"))

    # 每段主体与锚点：缺哪条、在哪个文件第几行、该补哪个标题，一次报全
    used = []
    for group in groups:
        codes, _scene, _dropped = build_h3.segment_subjects(
            group, *build_h3.parse_wiring(project))
        for c in codes:
            if c not in used:
                used.append(c)
    label_of = {}
    for code, label in entries:
        label_of.setdefault(code, label)
    for code in used:
        label = label_of.get(code, code)
        if not label.strip():
            continue
        key = build_h3.match_key(label, assets)
        if not key:
            continue
        # 查哪几栏英文锁：与 `prompt_rules` 生成资产卡时落的栏同一张表。
        # 旧版在这里按「CHR / PRP / 其余当场景」重列一遍标题：道具因此被要求补「H3 空间句」，
        # 而装配器给它补的是形制句——查的栏和填的栏不是同一栏，缺了也永远报不齐。
        need = [(field, heading)
                for field, heading, _jk in
                prompt_rules.asset_lock_fields(lock_kind_from_code(code))]
        for field, heading in need:
            val = (assets.get(key) or {}).get(field) or ""
            if val.strip() and SLOT_HINT not in val:
                continue
            where = locs.get(key)
            loc = _loc(episode=ep,
                       file=(where or {}).get("file"),
                       line=(where or {}).get("line"),
                       block=key)
            placeholder = bool(val.strip()) and SLOT_HINT in val
            if placeholder:
                # 同一字段只报一条：占位符是「已建块、待填」，不是「缺小节」。
                # 旧版对同一字段连报「缺…」+「还是占位符」两条，FAIL 数虚高且重复。
                level = "WARN" if allow_placeholders else "FAIL"
                out.append(diag("preflight", level,
                                "资产块已建好，提示词待填：%s %s（%s）"
                                % (code, heading, val.strip()[:40]),
                                loc,
                                "把 %s 换成真实英文锚点；生成视频提示词 / 出片前必须填"
                                % val.strip()[:40],
                                "preflight.anchor"))
                continue
            out.append(diag("preflight", "FAIL",
                            "%s「%s」缺 %s" % ((where or {}).get("file", "assets"), key, heading),
                            loc,
                            "在该块下补 `### %s` + 一行英文；每项目只填一次，之后每集自动带上" % heading,
                            "preflight.anchor"))

    # 模型就绪度：没 scaffold 就先给一条明确入口，不让模型猜 JSON 长什么样
    mp = model_path(project, ep)
    if not os.path.isfile(mp):
        out.append(diag("preflight", "WARN",
                        "本集还没有 H3 模型：%s" % rel(project, mp),
                        _loc(episode=ep, file=rel(project, mp)),
                        "跑 `drama.py scaffold --project <项目> --episode %d` 生成一次性填写的 JSON" % ep,
                        "preflight.model"))
    else:
        model, err = load_model(project, ep)
        if err:
            out.append(diag("preflight", "FAIL", "H3 模型读不出来：%s" % err,
                            _loc(episode=ep, file=rel(project, mp)),
                            "修 JSON；别在编译失败时手改 prompts 产物", "preflight.model"))
        else:
            missing = missing_model_fields(model)
            if missing:
                out.append(diag("preflight", "WARN",
                                "H3 模型还有 %d 处没填：%s" % (
                                    len(missing), "、".join(missing[:8])),
                                _loc(episode=ep, file=rel(project, mp)),
                                "填 model/ep-%03d.json 后跑 `drama.py apply`" % ep,
                                "preflight.model"))
            # 声音表的键必须与「按当前契约算出的主体表」同源：模型后来声明的主角会把说话人
            # 挤出图槽，那个说话人就欠一条稳定声音描述。这里 FAIL，别等 apply 报内部不一致。
            wiring, ordr = build_h3.parse_wiring(project)
            want = {str(n) for n in build_h3.voice_keys(groups, wiring, ordr, model)[0].values()}
            have = {str(k) for k in (model.get("voiceover") or {})}
            lost = sorted(want - have, key=_voice_key_sort)
            if lost:
                out.append(diag("preflight", "FAIL",
                                "H3 模型的声音表少了 %d 个键：%s——这些说话人在本段没有可用的主体图，"
                                "台词行要用「稳定声音描述」，槽位空着就会产出没人填的 {{TODO_VOICEOVER_*}}"
                                % (len(lost), "、".join("voiceover.%s" % k for k in lost)),
                                _loc(episode=ep, file=rel(project, mp)),
                                "跑 `drama.py scaffold --project <项目> --episode %d` 保填刷新，"
                                "它会按当前契约补出空键（已填内容不动）" % ep,
                                "preflight.voiceover"))
            stale = sorted(have - want, key=_voice_key_sort)
            if stale:
                out.append(diag("preflight", "WARN",
                                "H3 模型的 voiceover 有 %d 个键当前剧本用不到：%s"
                                % (len(stale), "、".join(stale)),
                                _loc(episode=ep, file=rel(project, mp)),
                                "留着不影响装配；确认剧本改完后删掉，或直接跑一次 scaffold 刷新",
                                "preflight.voiceover"))

    # 画风锁：没有 STYLE 块，正文就没有统一的视觉句
    if not build_h3.style_line(project):
        out.append(diag("preflight", "FAIL", "03-画风锁.md 没有 STYLE 块",
                        _loc(episode=ep, file="03-画风锁.md"),
                        "先锁画风；H3 正文首句由 STYLE 块派生", "preflight.style"))

    # 六把锁：任一把未定/非法即 FAIL。锁是画风、台词容量、段缝的共同前提，
    # 缺一把后面每道门都只能拿默认值猜，而默认值正是最贵的返工来源。
    for item in work_locks.blocking_locks(project):
        out.append(diag("preflight", "FAIL",
                        "锁「%s」%s：%s" % (item["label"],
                                          "未定" if item["status"] == "unset" else "取值不合法",
                                          item["reason"] or "先问用户选定"),
                        _loc(episode=ep, file="03-画风锁.md"),
                        item["ask"], "preflight.locks"))

    # 保真清单：H3 可以先生成，但交付前必须齐；TODO 槽提前报，别等交付门
    fp = os.path.join(project, "fidelity", "ep-%03d.json" % ep)
    if not os.path.isfile(fp):
        out.append(diag("preflight", "WARN",
                        "第 %d 集还没有保真清单：%s" % (ep, rel(project, fp)),
                        _loc(episode=ep, file=rel(project, fp)),
                        "跑 `ledger.py fill --project <项目> --episode %d` 出骨架" % ep,
                        "preflight.fidelity"))
    else:
        txt = read(fp)
        holes = sorted(set(SLOT_RE.findall(txt)))
        if holes:
            out.append(diag("preflight", "WARN",
                            "第 %d 集保真清单还有 %d 处未填槽" % (ep, len(holes)),
                            _loc(episode=ep, file=rel(project, fp)),
                            "交付门会 FAIL；先把场次意图/事实/出处填完", "preflight.fidelity"))

    # 分镜衔接（P3）：同场相邻镜的 180° 轴线/站位连续性。
    # 只报 WARN——中性镜、运动镜、跨场景切、故意越轴都是合法创作，一刀切 FAIL 会拦正常
    # 产出；判据读 model 的 facing 枚举，不复用 blocking.analyze_blocking()（那是站位描述
    # 生成器，左右按角色顺序硬塞，没有轴线结构）。
    if model:
        for item in check_continuity.continuity_breaks(model):
            out.append(diag("preflight", "WARN", item["message"],
                            _loc(episode=ep, shot=item["shot"]),
                            item["hint"], item["code"]))
        # 镜间接续（stop → start）：只判同一主体的物理状态明确互斥；同样只 WARN，
        # 因为时间跳跃/闪回/跳切/主动改变状态都是合法切换，识别不了的不硬报。
        for item in check_continuity.transition_breaks(model):
            out.append(diag("preflight", "WARN", item["message"],
                            _loc(episode=ep, shot=item["shot"]),
                            item["hint"], item["code"]))
        # 武器状态链：同场同一主体、同一把剑跨镜累计；拔/收鞘前置不成立才报 WARN。
        # 跨场景/时间跳转/跳切都会重置，识别不了的不硬报。
        for item in check_continuity.weapon_state_chain(model):
            out.append(diag("preflight", "WARN", item["message"],
                            _loc(episode=ep, shot=item["shot"]),
                            item["hint"], item["code"]))
    if notes:
        for n in notes:
            out.append(diag("preflight", "WARN", n, _loc(episode=ep),
                            "分段提醒；不改也能装配，但先确认这是有意的断点", "preflight.segment"))
    return dedupe(out)


# ───────────────────────── H3 模型：一次填完，整份编译 ─────────────────────────


def load_model(project, ep):
    path = model_path(project, ep)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError:
        return None, "文件不存在"
    except ValueError as e:
        return None, "JSON 损坏：%s" % e
    if not isinstance(data, dict):
        return None, "根节点应是对象 {...}"
    if data.get("episode") not in (None, ep):
        return None, "episode=%r 与第 %d 集不一致" % (data.get("episode"), ep)
    return data, ""


def _empty(v):
    return not str(v or "").strip() or SLOT_HINT in str(v)


def _voice_key_sort(key):
    """voiceover 键排序：数字键按大小，脏键排到后面——体检不能因为一个手写的键炸掉。"""
    return (0, int(key)) if key.isdigit() else (1, 0)


def _segment_counts(segments):
    if not isinstance(segments, list) or not segments:
        return None
    return segments if all(type(n) is int and n > 0 for n in segments) else None


def _model_shots(model):
    shots = model.get("shots")
    if isinstance(shots, list):
        return {str(s.get("shot_id", i + 1)): s for i, s in enumerate(shots) if isinstance(s, dict)}
    return shots if isinstance(shots, dict) else {}


def _context_shots(model):
    return [shot for seg in segment_contract.model_segments(model)
            if isinstance(seg.get("shots"), list) for shot in seg["shots"] if isinstance(shot, dict)]


def _comparable_shots(current, previous):
    comparable = []
    for actual, stored in zip(current, previous):
        actual = dict(actual)
        if "scene" not in stored and "scene_head" not in stored:
            actual.pop("scene", None)
            actual.pop("scene_head", None)
        comparable.append(actual)
    return comparable


def derive_end_frames(model):
    """段末镜缺 end_frame 时，用该镜自己的 stop(+background) 确定性派生，返回补齐数。

    与 studio_server._autofill_end_frame 同一口径：只重排已填判断位，不引入新内容；
    stop 为空就不派生（没有来源不编造）。幂等：已填的不覆盖。
    """
    if not isinstance(model, dict):
        return 0
    shots = _model_shots(model)
    fixed = 0
    for seg in segment_contract.model_segments(model):
        rows = seg.get("shots") if isinstance(seg.get("shots"), list) else []
        if not rows or not isinstance(rows[-1], dict) or "no" not in rows[-1]:
            continue
        shot = shots.get(str(rows[-1]["no"]))
        if not isinstance(shot, dict) or not _missing_text(shot.get("end_frame")):
            continue
        stop = str(shot.get("stop") or "").strip()
        if not stop:
            continue
        background = str(shot.get("background") or "").strip()
        shot["end_frame"] = stop + ("；" + background if background else "")
        fixed += 1
    return fixed


def _missing_text(value):
    return not isinstance(value, str) or _empty(value) or bool(SLOT_RE.search(value))


def missing_model_fields(model):
    """Return missing/invalid creative field paths, deriving coverage from the contract."""
    if not isinstance(model, dict):
        return ["model"]
    missing = []
    counts = _segment_counts(model.get("segments"))
    context_segments = segment_contract.model_segments(model)
    if counts is None:
        missing.append("segments")
    segment_ids = {str(i) for i in range(1, len(counts or []) + 1)}
    segment_ids.update(str(seg.get("index", i)) for i, seg in enumerate(context_segments, 1))
    for key in ("summary", "sound", "music"):
        values = model.get(key)
        if not isinstance(values, dict):
            values = {}
        for no in sorted(segment_ids | set(values), key=_voice_key_sort):
            if _missing_text(values.get(no)):
                missing.append("%s.%s" % (key, no))
    shots = _model_shots(model)
    context_shots = _context_shots(model)
    expected = [str(s["no"]) for s in context_shots if "no" in s]
    if not expected and counts:
        expected = [str(i) for i in range(1, sum(counts) + 1)]
    ends = {str(seg["shots"][-1]["no"]) for seg in context_segments
            if isinstance(seg.get("shots"), list) and seg["shots"]
            and isinstance(seg["shots"][-1], dict) and "no" in seg["shots"][-1]}
    if counts:
        offset = 0
        for count in counts:
            offset += count
            if offset <= len(expected):
                ends.add(expected[offset - 1])
    for no in dict.fromkeys(expected + list(shots)):
        shot = shots.get(no)
        if not isinstance(shot, dict):
            # Missing/malformed objects need the same whitelisted slot completion
            # as empty ones, including end_frame only at actual shot boundaries.
            shot = {}
        required = shot_contract.REQUIRED_SLOTS + (("end_frame",) if no in ends else ())
        for key in required:
            if _missing_text(shot.get(key)):
                missing.append("shots.%s.%s" % (no, key))
        for key in shot_contract.OPTIONAL_SLOTS:
            if key not in required and key in shot and (
                    not isinstance(shot[key], str) or SLOT_HINT in shot[key] or SLOT_RE.search(shot[key])):
                missing.append("shots.%s.%s" % (no, key))
    context = model.get("_context") if isinstance(model.get("_context"), dict) else {}
    voices = model.get("voiceover") if isinstance(model.get("voiceover"), dict) else {}
    voice_rows = context.get("voices") if isinstance(context.get("voices"), list) else []
    voice_ids = {str(row["key"]) for row in voice_rows if isinstance(row, dict) and "key" in row}
    for key in sorted(voice_ids | set(voices), key=_voice_key_sort):
        if _missing_text(voices.get(key)):
            missing.append("voiceover.%s" % key)
    return list(dict.fromkeys(missing))


def missing_creative_fields(model):
    """缺项里剔除「代码能确定性派生」的槽 → 生成/补全侧只算真需要人写的。

    目前只有段末 `end_frame`：有 stop 就能派生（stop[；background]），没有 stop
    才仍需人写。严格门（打包/交付）仍用 `missing_model_fields`，口径不放松。
    """
    shots = _model_shots(model) if isinstance(model, dict) else {}
    out = []
    for path in missing_model_fields(model):
        bits = path.split(".")
        if len(bits) == 3 and bits[0] == "shots" and bits[2] == "end_frame":
            shot = shots.get(bits[1]) if isinstance(shots, dict) else None
            if isinstance(shot, dict) and str(shot.get("stop") or "").strip():
                continue
        out.append(path)
    return out


def stale_model_fields(model, shots):
    """Require stored segment bindings as well as coverage and current script facts."""
    if not isinstance(model, dict):
        return ["model"]
    counts = _segment_counts(model.get("segments"))
    if counts is None or sum(counts) != len(shots):
        return ["segments"]
    context = segment_contract.model_segments(model)
    if len(context) != len(counts):
        return ["_context.segments"]
    stale, offset, seen = [], 0, set()
    meta = model.get("_meta") if isinstance(model.get("_meta"), dict) else {}
    sources = meta.get("segment_sources")
    for index, (segment, count) in enumerate(zip(context, counts), 1):
        path = "_context.segments.%d" % index
        group = shots[offset:offset + count]
        offset += count
        stored = segment.get("shots")
        if str(segment.get("index", index)) != str(index):
            stale.append(path + ".index")
        valid_stored = isinstance(stored, list) and all(isinstance(s, dict) for s in stored)
        if not valid_stored or len(stored) != count:
            stale.append(path + ".shots")
        else:
            comparable = _comparable_shots(group, stored)
            if segment_contract.fingerprint(stored) != segment_contract.fingerprint(comparable):
                stale.append(path + ".shots")
            for shot in stored:
                no = str(shot.get("no"))
                if no in seen:
                    stale.append(path + ".shots")
                seen.add(no)
        source = sources.get(str(index)) if isinstance(sources, dict) else None
        if (not isinstance(source, dict) or not valid_stored
                or source.get("fingerprint") != segment_contract.fingerprint(stored)):
            stale.append("_meta.segment_sources.%d" % index)
    return list(dict.fromkeys(stale))


def _stamp_segment_sources(model):
    sources = {}
    for i, segment in enumerate(segment_contract.model_segments(model), 1):
        signature = segment_contract.fingerprint(segment.get("shots") or [])
        segment["id"] = "SEG-" + signature[:16]
        sources[str(segment.get("index", i))] = {"fingerprint": signature}
    model.setdefault("_meta", {})["segment_sources"] = sources


def _one_line(text):
    if text is None:
        return ""
    # [QY-AutoFix] 如果文本已经是列表、字典等复杂对象，不要强行 str(text) 然后再正则，这会导致把 Python 的语法符号带进 prompt
    if not isinstance(text, str):
        return text
    return re.sub(r"\s+", " ", text).strip()


def _action_source_lines(project, ep):
    """→ {镜号: 行号}：剧本里每镜**第一条**【动作】行的行号。

    行号只用于定位报错；来源哈希按 `collect_shots` 的合并动作文本算，两边都从同一份
    剧本派生。正则复用剧本语法真源（`check_script.SHOT_RE/ACTION_RE`），不另写一套。
    """
    out, cur = {}, None
    for no, line in enumerate(read(script_path(project, ep)).splitlines(), 1):
        m = check_script.SHOT_RE.match(line)
        if m:
            cur = int(m.group(1))
            continue
        if cur is not None and cur not in out and check_script.ACTION_RE.match(line):
            out[cur] = no
    return out


def _is_action_episode(project, ep):
    """本集是否打戏集——只认集标题里的「（打戏）」。

    口径直接复用 `check_script.FIGHT_MARKER_RE`（`check_delivery.FIGHT_EP_RE` 是同一写法）：
    分镜层另立一套判据，同一集就会在剧本门判文戏、在去重门判武戏。
    这里只给集级标记：镜级「这一镜是不是打」没有既有真源，硬造一套动词表
    会和剧本门的分级对不上，宁可不判。
    """
    path = script_path(project, ep)
    if not os.path.isfile(path):
        return False
    for line in read(path).splitlines():
        m = check_script.EP_RE.match(line.strip())
        if m and int(m.group("num")) == ep:
            return bool(check_script.FIGHT_MARKER_RE.search(m.group("title") or ""))
    return False


def scaffold_model(project, ep, segments=None, force=False, target_seconds=None, auto_stub=True):
    """Return (path, error, note), honoring explicit groups and retaining only source-matched work."""
    mp = model_path(project, ep)
    shots, place, err = build_h3.collect_shots(project, ep)
    if err:
        return None, err, ""
    project_model = video_model.read_video_model(project)
    if segments is not None and _segment_counts(segments) is None:
        return None, "segments 必须是非空正整数镜数数组；显式分段不会自动重排", ""
    groups, notes, err = build_h3.plan_groups(shots, segments, project_model)
    if err:
        return None, err, ""
    blockers = _group_contract_diags(groups, project_model, ep)
    if blockers:
        return None, "分段不合规，显式边界不会自动重排：\n  " + "\n  ".join(d["message"] for d in blockers), ""

    # 体检放在生成骨架之前：锚点/归名/台词预算有 FAIL 时先修源，
    # 否则会白填几十个字段，到 apply 才被同一批问题挡住。
    # 骨架阶段允许「资产块已建好、提示词待填」：补块写出的 `{{TODO_*}}` 是待填标记，
    # 不该在这时候拦骨架生成；编译/出片门（compile_model / preflight-prompts）仍按默认 False 判 FAIL。
    fails = [d for d in preflight(project, ep, [len(g) for g in groups],
                                  allow_placeholders=True, auto_stub=auto_stub,
                                  target_seconds=target_seconds)
             if d["level"] == "FAIL"]
    if fails:
        lines = []
        for d in fails:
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
            lines.append("  ✗ %s%s" % (d["message"],
                                      (" ↳ " + " · ".join(bits)) if bits else ""))
        return None, ("装配前体检查出 %d 条 FAIL，先修再生成骨架：\n%s"
                      % (len(fails), "\n".join(lines))), ""

    wiring_by_name, order = build_h3.parse_wiring(project)
    assets = build_h3.parse_assets(project)
    ledger, _err = build_h3.load_ledger(project)
    ledger = ledger or {}
    cast = []
    for c in (ledger.get("characters") or []):
        nm = c.get("name") if isinstance(c, dict) else str(c)
        if nm:
            cast.append(nm)

    # 保填刷新时，已填的模型就是当前契约：主体表里多了「模型显式声明的主角」，
    # 被图槽上限挤掉的说话人因此需要一条新的声音键。骨架不按同一份契约算就补不出这个键，
    # 到 apply 只剩「装配器内部不一致」一条死路——那等于把刷新该干的活推给 --force 重填。
    old = None
    if os.path.isfile(mp) and not force:
        try:
            old = json.loads(read(mp))
        except ValueError as e:
            return None, ("%s 读不出来（%s）：要么修这份 JSON，要么加 --force 按剧本重出骨架"
                          % (rel(project, mp), e)), ""
        if not isinstance(old, dict):
            return None, ("%s 根节点不是对象，没法保填刷新；加 --force 按剧本重出"
                          % rel(project, mp)), ""

    # 无主体说话人的稳定声音描述：与装配器同一判据（build_h3.voice_keys），键即 {{TODO_VOICEOVER_n}}
    _vkeys, vrows = build_h3.voice_keys(groups, wiring_by_name, order, old)
    # 打戏集标记：`dedup_shots` 的打戏四要素判据要按镜读 is_combat，
    # 而既有真源只有集标题的「（打戏）」。一次算好，别在循环里反复读剧本。
    is_action_episode = _is_action_episode(project, ep)
    # 动作来源（W3）：每镜记 {line, sha256}，剧本改动后 preflight 能精确报到哪一镜。
    # 行号在 scaffold 侧算一次存快照；字段名用 sha256 而非方案文档字面的 sha1——
    # 有意偏离：复用仓库既有的 `sha256_text()`，不为对齐字面另引 hashlib.sha1。
    src_lines = _action_source_lines(project, ep)

    model = {
        "_help": ("只填判断位：每段 summary/sound/music 各一句；每镜填 subject/facing/start/change/stop/"
                  "background（+段末 end_frame，选填 prop/light_delta/intent）。景别·机位·运镜·秒数"
                  "已从剧本派生在 _context.segments[].shots[] 里，照抄不用管。"
                  "每镜另有三键镜头卡：cast（出场主体：id/variant/occurrences/expr）、"
                  "is_combat（本镜是否打戏）、combat（打戏四栏：起手/招式路径/落点/收势，"
                  "**起手、路径、落点任一栏填了就算合格**，收势可选）。三键全空＝还没开始填，"
                  "不阻塞；填了一半（缺键或标了打戏却四栏全空）会 FAIL。"
                  "voiceover 的每个键只填一条**英文声音描述名词短语**（如 `A low, hoarse male voice`），"
                  "不写台词、不写整句——台词行的官方骨架（口型态与闭口证据）由代码拼。"
                  "填完跑 `drama.py apply --project <项目> --episode %d`。"
                  "不要在 prompts/ep-%03d.md 里改——那是编译产物，重编译会覆盖。" % (ep, ep)),
        "_meta": {"action_source": {
            str(s["no"]): {"line": src_lines.get(s["no"]),
                           "sha256": sha256_text(_one_line(s["action"]))}
            for s in shots},
            # W23：新集直接启用镜头卡契约；已存在的模型由 _refresh_model 保留原值。
            "card_schema": shot_contract.CARD_SCHEMA_VERSION},
        "episode": ep,
        "segments": [len(g) for g in groups],
        "allow_dissolve": False,
        "summary": {str(i): "" for i in range(1, len(groups) + 1)},
        "shots": {str(s["no"]): shot_contract.empty_slots() for s in shots},
        "sound": {str(i): "" for i in range(1, len(groups) + 1)},
        "music": {str(i): "" for i in range(1, len(groups) + 1)},
        "voiceover": {r["key"]: "" for r in vrows},
        "_context": {
            "script": rel(project, script_path(project, ep)),
            "style": build_h3.style_line(project),
            "cast": cast,
            "voices": vrows,
            "segments": [],
        },
    }
    for i, g in enumerate(groups, 1):
        codes, scene, _dropped = build_h3.segment_subjects(g, wiring_by_name, order, old)
        seg = {"index": i, "duration": int(round(sum(s["dur"] for s in g))),
               "scene": scene,
               "subjects": [{"code": c, "label": next((k for k, v in wiring_by_name.items()
                                                       if v == c), c),
                             "asset": build_h3.match_key(
                                 next((k for k, v in wiring_by_name.items() if v == c), ""),
                                 assets)} for c in codes],
               "shots": []}
        for s in g:
            f = s["facts"]
            shot_ctx = {
                "no": s["no"], "place": s["place"], "dur": s["dur"],
                "scene": s.get("scene_head", s["place"]),
                # 事实位：只读，装配时按剧本重算；这里写出来是给填判断位的人看现场
                "size": f["size_cn"], "angle": f["angle"] or "平视",
                "move": f["move"], "lens_mm": f["lens"],
                "script_action": _one_line(s["action"]),
                # 动作原文（未压空白）：dedup_shots 的「静态呆滞 / 相邻动词重复」
                # 两条判据只读这个字段。以前只写 script_action，判据读不到动作，
                # 等价于死代码——不要在这里另算一份，直接抄剧本【动作】行。
                "action_raw": s["action"],
                # 逐镜打斗标记：显式 shots[n].is_combat 优先于集标题「（打戏）」，
                # 缺省才回落到集级口径。其它集没有这个键，行为与旧版完全一致。
                "is_combat": model_shot_is_combat(old, s["no"], is_action_episode),
                "dialogue": [{"speaker": sp, "tone": tn, "line": ln}
                             for sp, tn, ln in s["lines"]],
            }
            seg["shots"].append(shot_ctx)
        model["_context"]["segments"].append(seg)
    if notes:
        model["_context"]["segment_notes"] = notes
    _stamp_segment_sources(model)
    if old is None:
        write_atomic(mp, json.dumps(model, ensure_ascii=False, indent=2) + "\n")
        return mp, "", ""
    note = _refresh_model(old, model)
    write_atomic(mp, json.dumps(old, ensure_ascii=False, indent=2) + "\n")
    return mp, "", note


def _retimed_speech_placements(shots, placements):
    """Rebuild shot windows only for a complete, ordered match to stored line spans."""
    if not isinstance(placements, list):
        return None
    result, cursor = [], 0.0
    for shot in shots:
        try:
            duration = float(shot.get("dur"))
        except (TypeError, ValueError, OverflowError):
            return None
        if isinstance(shot.get("dur"), bool) or not math.isfinite(duration) or duration <= 0:
            return None
        end = cursor + duration
        if not math.isfinite(end):
            return None
        for line in shot.get("dialogue") or []:
            index = len(result)
            if not isinstance(line, dict) or index >= len(placements):
                return None
            placement = placements[index]
            spans = line.get("source_spans")
            if (not isinstance(placement, dict) or not isinstance(spans, list) or not spans
                    or str(placement.get("shot_no")) != str(shot.get("no"))
                    or placement.get("speaker") != line.get("speaker")
                    or placement.get("text") != line.get("text", line.get("line"))
                    or placement.get("source_spans") != spans):
                return None
            value = copy.deepcopy(placement)
            value.update(window_start_sec=round(cursor, 6), window_end_sec=round(end, 6))
            result.append(value)
        cursor = end
    return result if len(result) == len(placements) else None


def _refresh_dialogue_metadata(previous, current, archive):
    """Preserve exact source spans across matched facts; rebuild duration-dependent windows."""
    context = previous.get("_context")
    if not isinstance(context, dict):
        return
    before, after = _context_shots(previous), _context_shots(current)
    metadata = {key: copy.deepcopy(context[key]) for key in ("dialogue_sources", "speech_placements")
                if key in context}
    spans = [{"shot_no": shot.get("no"), "line_index": index,
              "source_spans": copy.deepcopy(line["source_spans"])}
             for shot in before for index, line in enumerate(shot.get("dialogue") or [])
             if isinstance(line, dict) and "source_spans" in line]
    if not metadata and not spans:
        return

    def source_facts(shots):
        return [{key: value for key, value in segment_contract.normalized_shot(shot).items()
                 if key != "dur"} for shot in shots]

    reason = ""
    if source_facts(before) != source_facts(after):
        reason = "Ordered source facts changed"
    else:
        meta = previous.get("_meta") if isinstance(previous.get("_meta"), dict) else {}
        sources = meta.get("segment_sources")
        for index, segment in enumerate(segment_contract.model_segments(previous), 1):
            source = sources.get(str(segment.get("index", index))) if isinstance(sources, dict) else None
            if (not isinstance(source, dict)
                    or source.get("fingerprint") != segment_contract.fingerprint(segment.get("shots") or [])):
                reason = "Stored source fingerprint no longer matches context"
                break
    if reason:
        archive["dialogue"] = dict(metadata, source_spans=spans,
                                   reason=reason + "; reapply the approved shot plan.")
        return
    for stored, shot in zip(before, after):
        for old_line, line in zip(stored.get("dialogue") or [], shot.get("dialogue") or []):
            if isinstance(old_line, dict) and isinstance(line, dict) and "source_spans" in old_line:
                line["source_spans"] = copy.deepcopy(old_line["source_spans"])
    target = current["_context"]
    target.update(metadata)
    if "speech_placements" in metadata:
        placements = _retimed_speech_placements(after, metadata["speech_placements"])
        if placements is None:
            archive["dialogue"] = {
                "speech_placements": target.pop("speech_placements"),
                "reason": "Speech placements do not match line spans or valid shot durations; "
                          "reapply the approved shot plan."}
        else:
            target["speech_placements"] = placements


def _refresh_model(old, fresh):
    """Retain creative work by source identity and archive invalidated values for recovery."""
    previous = copy.deepcopy(old)
    archive = {"segments": [], "shots": {}, "voiceover": {}}
    old_segments = segment_contract.model_segments(previous)
    fresh_segments = segment_contract.model_segments(fresh)
    old_meta = previous.get("_meta") if isinstance(previous.get("_meta"), dict) else {}
    old_sources = old_meta.get("segment_sources")
    matched = {}
    for i, segment in enumerate(fresh_segments, 1):
        group = segment.get("shots") or []
        for j, candidate in enumerate(old_segments, 1):
            key = str(candidate.get("index", j))
            stored = candidate.get("shots") or []
            if key in matched.values() or not stored or len(stored) != len(group):
                continue
            signature = segment_contract.fingerprint(stored)
            source = old_sources.get(key) if isinstance(old_sources, dict) else None
            if not isinstance(source, dict) or source.get("fingerprint") != signature:
                continue
            if signature == segment_contract.fingerprint(_comparable_shots(group, stored)):
                matched[str(segment.get("index", i))] = key
                break
    old_segment_keys = {str(seg.get("index", i)) for i, seg in enumerate(old_segments, 1)}
    for key in ("summary", "sound", "music"):
        values = previous.get(key) if isinstance(previous.get(key), dict) else {}
        old_segment_keys.update(values)
        old[key] = {str(seg.get("index", i)): copy.deepcopy(values.get(matched.get(str(seg.get("index", i))), ""))
                    for i, seg in enumerate(fresh_segments, 1)}
    for key in sorted(old_segment_keys - set(matched.values()), key=_voice_key_sort):
        record = {"index": key}
        for name in ("summary", "sound", "music"):
            values = previous.get(name)
            if isinstance(values, dict) and key in values:
                record[name] = values[key]
        record["context"] = next((seg for i, seg in enumerate(old_segments, 1)
                                  if str(seg.get("index", i)) == key), None)
        archive["segments"].append(record)

    old_context = {str(s.get("no")): s for s in _context_shots(previous)}
    new_context = {str(s.get("no")): s for s in _context_shots(fresh)}
    def boundaries(segments):
        return {str(seg["shots"][-1]["no"]) for seg in segments if seg.get("shots")}
    old_ends, new_ends = boundaries(old_segments), boundaries(fresh_segments)
    # Boundary facts alone cannot prove that an old end_frame belongs to this group.
    matched_ends = {str(segment["shots"][-1]["no"])
                    for i, segment in enumerate(fresh_segments, 1)
                    if str(segment.get("index", i)) in matched and segment.get("shots")}
    old_shots = _model_shots(previous)
    old["shots"] = {}
    for no, blank in _model_shots(fresh).items():
        base = old_shots.get(no)
        if not isinstance(base, dict):
            if base is not None:
                archive["shots"][no] = base
            old["shots"][no] = copy.deepcopy(blank)
            continue
        value = copy.deepcopy(blank)
        value.update(base)
        before = segment_contract.normalized_shot(old_context.get(no, {}))
        comparable = _comparable_shots([new_context.get(no, {})], [old_context.get(no, {})])[0]
        after = segment_contract.normalized_shot(comparable)
        changed = no not in old_context or any(before[key] != after[key] for key in ("scene", "action", "dialogue"))
        invalid = {}
        if changed:
            for key in shot_contract.REQUIRED_SLOTS + shot_contract.OPTIONAL_SLOTS + shot_contract.CARD_SLOTS:
                if key in base:
                    invalid[key] = base[key]
                value[key] = copy.deepcopy(blank.get(key, shot_contract.empty_slots()[key]))
        elif (no in old_ends or no in new_ends) and no not in matched_ends:
            if "end_frame" in base:
                invalid["end_frame"] = base["end_frame"]
            value["end_frame"] = ""
        if invalid:
            archive["shots"][no] = {"fields": invalid, "context": old_context.get(no)}
        old["shots"][no] = value
    for no in old_shots.keys() - old["shots"].keys():
        archive["shots"][no] = {"fields": old_shots[no], "context": old_context.get(no)}

    def voice_speakers(model):
        context = model.get("_context") or {}
        return {str(row["key"]): norm_name(row.get("speaker")) for row in context.get("voices", [])
                if isinstance(row, dict) and "key" in row}
    old_speakers, new_speakers = voice_speakers(previous), voice_speakers(fresh)
    old_voices = previous.get("voiceover") if isinstance(previous.get("voiceover"), dict) else {}
    by_speaker = {speaker: key for key, speaker in old_speakers.items() if speaker}
    old["voiceover"], used_voices = {}, set()
    for key, blank in (fresh.get("voiceover") or {}).items():
        speaker = new_speakers.get(key)
        source = by_speaker.get(speaker) if speaker else (key if key not in old_speakers else None)
        old["voiceover"][key] = old_voices.get(source, blank)
        if source in old_voices:
            used_voices.add(source)
    for key in old_voices.keys() - used_voices:
        archive["voiceover"][key] = {"speaker": old_speakers.get(key), "value": old_voices[key]}

    meta = old.get("_meta") if isinstance(old.get("_meta"), dict) else {}
    fresh_meta = fresh.get("_meta") if isinstance(fresh.get("_meta"), dict) else {}
    meta.setdefault("card_schema", fresh_meta.get("card_schema"))
    meta["action_source"] = copy.deepcopy(fresh_meta.get("action_source", {}))
    for key in ("episode", "segments", "_help", "_context"):
        if key in fresh:
            old[key] = copy.deepcopy(fresh[key])
    _refresh_dialogue_metadata(previous, old, archive)
    if any(archive.values()):
        history = meta.get("invalidated", [])
        if not isinstance(history, list):
            history = [history]
        meta["invalidated"] = history + [archive]
    old.setdefault("allow_dissolve", fresh.get("allow_dissolve", False))
    old["_meta"] = meta
    old.pop("_compiled", None)
    _stamp_segment_sources(old)
    filled = sum(_count_filled(old[key]) for key in ("summary", "sound", "music", "shots", "voiceover"))
    note = "保填刷新：已填内容 %d 处保留；%d 个相同段按来源匹配；失效内容已归档至 _meta.invalidated。" % (filled, len(matched))
    if "dialogue" in archive:
        note += " 对白来源映射或时间窗已失效，须重新应用已审核分镜。"
    return note


def _count_filled(node):
    """字典里非空的叶子数——只用于刷新报账。"""
    n = 0
    for v in node.values():
        if isinstance(v, dict):
            n += _count_filled(v)
        elif str(v or "").strip():
            n += 1
    return n


def _deep_merge(base, patch):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def _slot_values(model):
    """段级槽的值。镜头级已无槽：镜内内容由 `build_h3.render` 从契约直接渲染。

    只收**非空**值：空串/占位提示一律不映射，让 `{{TODO_*}}` 原样留在正文里。
    从前空值也被映射成 ""，`_fill` 把占位符擦成空白——产物看着完整、其实什么都没写，
    这是「36 项没填却像正常稿」的根源。
    """
    vals = {}
    for g, v in (model.get("summary") or {}).items():
        if not _empty(v):
            vals["{{TODO_SUMMARY_%s}}" % g] = _one_line(v)
    for key, prefix in (("sound", "SOUND"), ("music", "MUSIC")):
        for g, v in (model.get(key) or {}).items():
            if not _empty(v):
                vals["{{TODO_%s_%s}}" % (prefix, g)] = _one_line(v)
    for no, v in (model.get("voiceover") or {}).items():
        if not _empty(v):
            vals["{{TODO_VOICEOVER_%s}}" % no] = _one_line(v)
    return vals


def _fill(text, vals):
    def rep(m):
        return vals.get(m.group(0), m.group(0))
    return SLOT_RE.sub(rep, text)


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
                        _loc(episode=ep),
                        "请检查 model/ep-%03d.json 中的 shots[n].action 是否已翻译为英文，然后重跑 apply" % (ep or 0),
                        "h3.chinese_action"))

    if holes:
        out.append(diag("h3", "WARN" if allow_holes else "FAIL",
                        ("占位稿：还有 %d 个未填槽（已原样保留在产物里）：%s" if allow_holes
                         else "提示词还有 %d 个未填槽：%s") % (len(holes), "、".join(holes[:6])),
                        _loc(episode=ep),
                        ("补全这些槽后重新编译即可消掉；当前产物可用但对应画面未定" if allow_holes
                         else "填 model/ep-%03d.json 后重编译；不要手改产物" % (ep or 0)),
                        "h3.slot"))
    if "待填." in text or "待填" in text:
        out.append(diag("h3", "WARN" if allow_holes else "FAIL",
                        "编译产物中包含未替换的「待填」字样。",
                        _loc(episode=ep), "请检查 model/ep-%03d.json 及其关联资产，并将“待填”替换为真实英文描述。" % (ep or 0),
                        "h3.placeholder"))
    esc = sorted(set(ESCAPE_RE.findall(text)))
    if esc:
        out.append(diag("h3", "FAIL",
                        "提示词里有 Markdown 转义痕迹（%s）——内容被宿主清洗过，"
                        "`[subject_definitions]`/`<d>` 已经不是原文" % " ".join(esc[:6]),
                        _loc(episode=ep), "用 deliver/ep-NNN.zip 或 .prompt.txt 交付原始字节；"
                                         "不要用会转义 Markdown 的聊天窗口转发",
                        "h3.sanitized"))
    if expected_dialogue:
        n = len(re.findall(r"<d>", text))
        if n == 0:
            out.append(diag("h3", "FAIL",
                            "剧本有 %d 句台词，提示词里一条 <d> 都没有——台词段被剥掉了" % expected_dialogue,
                            _loc(episode=ep), "检查是不是用 Markdown 预览复制过；重新编译并打包",
                            "h3.dialogue_lost"))
        elif n < expected_dialogue:
            out.append(diag("h3", "WARN",
                            "剧本 %d 句台词，提示词只有 %d 条 <d>（差额可能是有意转画外音）" % (
                                expected_dialogue, n),
                            _loc(episode=ep), "确认 voiceover 覆盖了差额；否则补编译", "h3.dialogue_count"))
    return out


def asset_lock_diags(project):
    """→ (diags, reason)。reason 非空表示没有可核验的资产条目，这道门未执行。

    资产锁：中文 16 项 ↔ 英文锁覆盖、比例单源、音色三元组、短锁预算。
    长相写在中文里、投给模型的只有英文锁——两边不同源，模型就会随机挑一个。
    """
    import check_assets_lock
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
    import quality_score
    out = []
    for item in quality_score.check_episode(project, ep, text=text):
        code = item["code"]
        out.append(diag("content", item["level"],
                        "%s %s：%s" % (code, quality_score.CODES.get(code, ""), item["message"]),
                        _loc(episode=ep, shot=item["shot"], segment=item["segment"]),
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
                        _loc(episode=ep), "重跑 compile；别手写产物", "h3.segment"))
        return out
    for si, seg in enumerate(segs, 1):
        dur, src = check_h3.seg_duration(seg, None, video_model)
        r = check_h3.check_segment(seg, dur, False, src, video_model)
        for level, msg in r["issues"]:
            out.append(_from_issue("h3", (level, msg), episode=ep, segment=si))
    ep_issues = check_h3.episode_voice_issues([s["body"] for s in segs])
    for level, msg in ep_issues:
        out.append(_from_issue("h3", (level, msg), episode=ep))
    return out


def _expected_dialogue(project, ep):
    """剧本台词句数 = 产物应有的 `<d>` 块数。

    从前这里要减去 `model.voiceover` 的条数，因为画外音槽没填时那一句根本不会出 `<d>`；
    现在台词行一律由 `render_dialogue_line()` 拼出官方骨架，画外/心声也带 `<d>`，
    差额只可能是真的丢了句子——所以这条门从「差不多」变成逐句对账。
    """
    shots, _p, _e = build_h3.collect_shots(project, ep)
    return sum(len(s["lines"]) for s in shots)


def _group_contract_diags(groups, project_model, ep):
    rule = video_model.segment_rule(project_model)
    out = []
    for index, group in enumerate(groups, 1):
        total = sum(float(s.get("dur") or 0) for s in group)
        if total < rule.min_seconds - 1e-9:
            out.append(diag("h3", "FAIL", "段 %d 内容时长 %.4g 秒低于模型下限 %g 秒" % (index, total, rule.min_seconds),
                            _loc(episode=ep, segment=index), "内容不足；明确修改镜长或边界后再刷新，不自动补写", "h3.segment_under_min"))
        elif total > rule.max_seconds + 1e-9:
            out.append(diag("h3", "FAIL", "段 %d 时长 %.4g 秒超过模型提交上限 %g 秒" % (index, total, rule.max_seconds),
                            _loc(episode=ep, segment=index), "明确拆段并重填受影响段的判断位；编译不会自动重切", "h3.segment_over_max"))
        if len({s.get("scene_head", s.get("place")) for s in group}) > 1:
            out.append(diag("h3", "FAIL", "段 %d 跨场景，须明确拆段" % index,
                            _loc(episode=ep, segment=index), "按场景边界更新显式分段", "h3.segment_scene"))
    hard, _soft = build_h3.validate_groups(groups, project_model)
    for message in hard:
        if "低于当前模型下限" not in message:
            out.append(diag("h3", "FAIL", message, _loc(episode=ep), "修改源镜头后刷新骨架", "h3.segments"))
    return out


def _compiler_shot_diags(project, ep, model, groups):
    wiring, order = build_h3.parse_wiring(project)
    out = []
    for group in groups:
        for index, source in enumerate(group):
            no = str(source["no"])
            shot = _model_shots(model).get(no)
            code = build_h3.resolve_code(shot.get("subject"), wiring, order)
            person = None if not code else build_h3.image_kind_from_code(code) not in ("scene", "prop")
            facts = source.get("facts") or {}
            last = index == len(group) - 1
            for level, message in shot_contract.shot_issues(no, copy.deepcopy(shot), facts, seg_last=last, person=person):
                if level == "FAIL":
                    out.append(diag("h3", "FAIL", message, _loc(episode=ep, shot=source["no"]),
                                    "修改创作输入后再编译；编译不自动修补", "h3.shot"))
            normalized = shot_contract.normalize_shot_dict(shot, person=person, size_cn=facts.get("size_cn"), seg_last=last)
            if normalized != shot:
                out.append(diag("h3", "FAIL", "镜 %s 需要显式修订，渲染器不能代改创作输入" % no,
                                _loc(episode=ep, shot=source["no"]), "检查英文槽和构图描述，修改 model 后再编译", "h3.shot_repair_required"))
    return out


def compilation_input_diags(project, ep, model, allow_incomplete=False, shot_cards=True):
    """预检与编译共用同一套只读输入校验。

    `allow_incomplete=True`：缺创作字段只报 WARN，编译照常出占位稿
    （生成动作永不挡人）。结构类问题（segments 非法、来源过期、模型不一致）
    仍然 FAIL——那些不是「还没写」，而是「写了也对不上」。
    """
    segs = _segment_counts(model.get("segments")) if isinstance(model, dict) else None
    if segs is None:
        return [diag("h3", "FAIL", "segments 必须是非空正整数镜数数组，如 [3,3,2,2,2]",
                     _loc(episode=ep), "按 _context.segments 的 shots 数量填；编译不会重切", "h3.segments")]
    missing = missing_creative_fields(model) if allow_incomplete else missing_model_fields(model)
    placeholders = []
    if missing:
        if not allow_incomplete:
            return [diag("h3", "FAIL", "H3 模型还有 %d 处没填：%s" % (len(missing), "、".join(missing[:10])),
                         _loc(episode=ep, file=rel(project, model_path(project, ep))),
                         "先补全缺失内容，再单独运行免费编译", "h3.model")]
        placeholders.append(diag("h3", "WARN",
                                 "占位稿：H3 模型还有 %d 处没填（占位符会原样留在产物里）：%s" % (
                                     len(missing), "、".join(missing[:10])),
                                 _loc(episode=ep, file=rel(project, model_path(project, ep))),
                                 "补全这些槽后重新编译即可消掉；当前产物对应画面未定", "h3.model"))
    shots, _place, err = build_h3.collect_shots(project, ep)
    if err:
        return [diag("h3", "FAIL", err, _loc(episode=ep), "修复剧本后再编译", "h3.source")]
    stale = stale_model_fields(model, shots)
    if stale:
        return [diag("h3", "FAIL", "模型分段或事实已过期：" + "、".join(stale[:10]),
                     _loc(episode=ep), "显式刷新骨架并重填受影响判断位；来源哈希不能代替事实校验", "h3.stale")]
    project_model = video_model.read_video_model(project)
    groups, _notes, err = build_h3.plan_groups(shots, segs, project_model)
    if err:
        return [diag("h3", "FAIL", err, _loc(episode=ep), "修正显式镜数覆盖", "h3.segments")]
    blockers = _group_contract_diags(groups, project_model, ep)
    for message in build_h3.facts_issues(shots):
        blockers.append(diag("h3", "FAIL", message, _loc(episode=ep), "修正剧本事实位", "h3.facts"))
    if blockers:
        if not allow_incomplete:
            return blockers
        # 占位稿：段长/跨场景/事实位的问题照报，但不挡产出
        for d in blockers:
            d["level"] = "WARN"
            d["degraded"] = True
        placeholders.extend(blockers)
    if shot_cards:
        blockers = _compiler_shot_diags(project, ep, model, groups)
        if blockers:
            if not allow_incomplete:
                return blockers
            for d in blockers:
                d["level"] = "WARN"
                d["degraded"] = True
            placeholders.extend(blockers)
    disk_model, disk_error = load_model(project, ep)
    if disk_error or disk_model != model:
        return [diag("h3", "FAIL", "待编译模型与已保存模型不一致",
                     _loc(episode=ep), "先保存 model 或通过 apply 提交补丁", "h3.model_source")]
    return placeholders


def _project_format(project):
    """项目画幅：(ratio, resolution)。studio_config.format 优先，drama_meta.ratio 兜底。"""
    ratio, resolution = "16:9", "720p"
    cfg_path = os.path.join(project, "studio_config.json")
    try:
        cfg = json.loads(read(cfg_path)) if os.path.isfile(cfg_path) else {}
        fmt = cfg.get("format") if isinstance(cfg, dict) else {}
        if isinstance(fmt, dict):
            candidate = str(fmt.get("ratio") or "").strip()
            if re.match(r"^\d+(?:\.\d+)?:\d+(?:\.\d+)?$", candidate):
                ratio = candidate
            candidate = str(fmt.get("resolution") or "").strip()
            if candidate in ("480p", "720p", "1080p", "4k"):
                resolution = candidate
    except (OSError, ValueError):
        pass
    meta_path = os.path.join(project, "drama_meta.json")
    if ratio == "16:9":
        try:
            meta = json.loads(read(meta_path)) if os.path.isfile(meta_path) else {}
        except (OSError, ValueError):
            meta = {}
        candidate = str(meta.get("ratio") or meta.get("aspect_ratio") or "").strip()
        if re.match(r"^\d+(?:\.\d+)?:\d+(?:\.\d+)?$", candidate):
            ratio = candidate
    return ratio, resolution


def _project_ratio(project):
    """项目画幅比例：studio_config.format.ratio → drama_meta.ratio → 16:9。"""
    return _project_format(project)[0]


def _project_resolution(project):
    """项目分辨率：studio_config.format.resolution → 720p。"""
    return _project_format(project)[1]


def _model_dialogues(model):
    """按镜序收集模型台词行（去空白）——Seedance 机检台词对账的输入。

    台词真源在 `_context` 段的 `shots[].dialogue`（{speaker, tone, line}），
    分镜卡槽位 `shots[no]` 没有 dialogue 键；经 segment_contract 既有入口遍历，
    `_context` 缺失时返回空清单（机检对空台词清单跳过对账项，行为安全）。
    """
    lines = []
    for seg in segment_contract.model_segments(model or {}):
        for shot in seg.get("shots") or []:
            for item in shot.get("dialogue") or []:
                if isinstance(item, dict):
                    text = str(item.get("line") or item.get("text") or "").strip()
                else:
                    text = str(item or "").strip()
                if text:
                    lines.append(text)
    return lines


def compile_model(project, ep, model, gate=True, allow_incomplete=False, quality=True,
                  changed_only=False):
    """确定性装配已保存内容；失败不改模型或提示词。

    `allow_incomplete=True` → 缺创作内容也照样装配并落盘，缺的槽以 `{{TODO_*}}`
    原样留在产物里，所有严格门 FAIL 降级为 WARN（生成动作永不挡人）。
    `quality=False` → 生成态：只验「能不能装配」（结构/来源/正文完整），不跑交付门
    （镜头卡、资产锁、H3 质量评分）——那些属于交付与优化，不该拦住出稿。
    默认 True 保持交付级严格：打包/交付/CI 走这条路。
    `changed_only=True` → 镜级增量（P1-2）：按 `.studio/compile_manifest.json` 的指纹
    只报/只重编变了的段，其余段沿用上次产物字节；**门禁照旧全量跑**，见
    `compile_manifest.reconcile`。
    """
    blockers = compilation_input_diags(project, ep, model,
                                      allow_incomplete=allow_incomplete,
                                      shot_cards=quality)
    hard = [d for d in blockers if d["level"] == "FAIL"]
    if hard:
        return False, blockers, ""
    diags = list(blockers)                     # 非严格时只剩「占位」WARN
    segs = model["segments"]
    pf = preflight(project, ep, segs, auto_stub=False)
    pf_fails = [d for d in pf if d["level"] == "FAIL"]
    if pf_fails:
        if not allow_incomplete:
            return False, pf_fails, ""
        diags.extend(pf)
    # 段末 end_frame 由该镜自己的 stop(+background) 派生：可判定的不请求模型、不挡人。
    derive_end_frames(model)

    text, notes, err = build_h3.render(project, ep, segs, allow_write=False)
    if err:
        return False, [diag("h3", "FAIL", "装配输入有问题：%s" % err,
                            _loc(episode=ep), "先跑 `drama.py preflight` 看定位",
                            "h3.render")], ""
    text = _fill(text, _slot_values(model))
    text = text.replace("（`build_h3.py` 装配骨架）", "（drama.py 编译产物）")
    text = re.sub(r"(?m)^> .*$", "", text, count=4)
    header = ("> 由 `drama.py apply` 从 model/ep-%03d.json + 剧本/资产/接线单编译。\n"
              "> 禁止手改：改模型或源文件后重编译；原始交付用 `drama.py package`。\n"
              % ep)
    text = text.replace("（drama.py 编译产物）\n", "（drama.py 编译产物）\n\n" + header, 1)
    text = re.sub(r"\n{3,}", "\n\n", text)

    # 镜级增量（P1-2）：在**门禁之前**复用旧段字节，保证下面所有门判的都是最终产物。
    # 关掉这条路时（默认）每个字节与升级前完全一致。
    if changed_only:
        text, inc_report = compile_manifest.reconcile(project, ep, text)
        for gap in inc_report.get("gaps") or ():
            diags.append(diag("h3", "WARN",
                              "段 %s 的指纹判定为未变、但重新拼装的字节不同：%s"
                              % (gap.get("index"), gap.get("reason")),
                              _loc(episode=ep, file=rel(project, prompt_path(project, ep))),
                              "已采用新字节（改动没丢）；把这一镜的新增输入补进 "
                              "`compile_manifest.describe()` 的单镜输入并用测试锁住",
                              "compile.fingerprint_gap"))
        if inc_report.get("skipped"):
            diags.append(diag("h3", "WARN", "增量编译未启用：%s" % inc_report["skipped"],
                              _loc(episode=ep), "先修好「算不出台账」的原因，再重编译",
                              "compile.manifest_skipped"))

    expected = _expected_dialogue(project, ep)
    diags.extend(check_text_integrity(text, ep, expected, allow_holes=True) if allow_incomplete
                  else check_text_integrity(text, ep, expected))
    if gate and quality:
        diags.extend(compile_h3_issues(
            text, ep, video_model.read_video_model(project)))
        adiags, aerr = asset_lock_diags(project)
        diags.extend(adiags)
        if aerr:
            diags.append(diag("assets", "SKIPPED", "%s——资产门未执行" % aerr,
                              _loc(file=os.path.join("assets", "人物提示词.md")),
                              "填好人物/场景/道具提示词后重编译", "assets.not_run"))
        # 内容门：格式全绿也可能"景别全一样、代词写反、台词念不完、心声写成张嘴台词"。
        # 这是旧版最缺的一层——60+ 判据全在格式上，内容零校验。
        diags.extend(quality_gate_diags(project, ep, text))
    degraded = 0
    if allow_incomplete:
        # 生成动作永不挡人：结构上还能装配时，所有严格门 FAIL 一律降级为提醒，
        # 产物照常写进 prompts/，未填槽以 {{TODO_*}} 原样留在正文里。
        failed = [d for d in diags if d["level"] == "FAIL"]
        degraded = len(failed)
        for d in failed:
            d["level"] = "WARN"
            d["degraded"] = True
        if degraded:
            diags.append(diag("h3", "WARN",
                              "占位稿：%d 条严格门未通过，已降级为提醒（交付前必须清零）" % degraded,
                              _loc(episode=ep), "补全/修正后重编译；package 与交付仍按严格门判定",
                              "h3.degraded"))
    fails = [d for d in diags if d["level"] == "FAIL"]
    if fails:
        # 失败也留证据：候选写进 model/，不污染 prompts/（门禁只扫 prompts/*.md）
        cand = os.path.join(project, MODEL_DIR, "ep-%03d.candidate.md" % ep)
        write_atomic(cand, text)
        diags.append(diag("h3", "WARN", "候选已写到 %s 供排查（不是交付物）" % rel(project, cand),
                          _loc(episode=ep, file=rel(project, cand))))
        return False, diags, ""

    target = prompt_path(project, ep)
    write_atomic(target, text)
    # Seedance 交付形态：同一份 H3 内容确定性适配成 @ImageN + 时间段提示词。
    # H3 门已经全部通过才走到这里；适配失败只提醒、不污染 H3 交付物。
    seedance_target = ""
    seedance_sha = ""
    seedance_gate = {"FAIL": 0, "WARN": 0}
    current_model = video_model.read_video_model(project)
    if gate and quality and current_model in ("seedance25", "seedance20"):
        seedance_text, seedance_err = build_seedance.adapt(
            text, ep, current_model, ratio=_project_ratio(project),
            resolution=_project_resolution(project))
        if seedance_err:
            diags.append(diag("seedance", "WARN", "Seedance 适配稿没生成：%s" % seedance_err,
                              _loc(episode=ep), "H3 稿已正常落盘；先修 H3 稿再重编译",
                              "seedance.adapter"))
        else:
            seedance_target = build_seedance.seedance_path(target)
            write_atomic(seedance_target, seedance_text)
            seedance_sha = sha256_text(seedance_text)
            if current_model == "seedance20":
                # 交付级机检只追加提醒，永不反拦编译：H3 是唯一真源，Seedance 稿是衍生交付物。
                try:
                    issues = check_seedance.seedance_issues(
                        seedance_text, _model_dialogues(model), "seedance20",
                        _project_ratio(project), _project_resolution(project))
                except Exception as exc:
                    diags.append(diag("seedance", "WARN", "机检未执行：%s" % exc,
                                      _loc(episode=ep), "机检不影响编译结果；修复后重编译",
                                      "seedance.check"))
                else:
                    for issue in issues:
                        diags.append(_from_issue("seedance", issue, episode=ep))
                    seedance_gate = {"FAIL": sum(1 for lv, _ in issues if lv == "FAIL"),
                                     "WARN": sum(1 for lv, _ in issues if lv == "WARN")}
    remaining = missing_creative_fields(model)
    lock = {
        "episode": ep, "compiled_at": now(), "tool": TOOL, "version": VERSION,
        "model": rel(project, model_path(project, ep)),
        # 出片模型是**编译输入的身份**之一（决定段长/镜数/排段教学），但刻意不进
        # `inputs`：那份哈希是「源文件是否改过」的账，混进设置键会让存量产物在没人
        # 动过源文件时集体变 stale。这里单列一个字段，由 `lock_status` 只在「锁里
        # 已有该字段」时才比对——存量锁没有该键，行为与升级前完全一致。
        "video_model": video_model.read_video_model(project),
        "inputs": input_hashes(project, ep, model),
        "prompt_sha256": sha256_text(text),
        "chars": len(text),
        "seedance_file": rel(project, seedance_target) if seedance_target else "",
        "seedance_sha256": seedance_sha,
        # 2.0 档机检计数（衍生交付物提醒）；lock_status 的 stale 判定不读该键。
        "seedance_gate": dict(seedance_gate),
        "complete": not remaining and degraded == 0,
        "degraded": degraded,
        # 严格门 FAIL 数在 allow_incomplete 路径会被降级成 WARN；锁里必须保留
        # 降级前的真实数量，否则 UI 会看到 "FAIL: 0" 却拿到一份不可交付的稿。
        "gate": {"FAIL": degraded, "WARN": len([d for d in diags if d["level"] == "WARN"])},
    }
    write_atomic(lock_path(project, ep), json.dumps(lock, ensure_ascii=False, indent=2) + "\n")
    model["_compiled"] = {"at": lock["compiled_at"], "sha256": lock["prompt_sha256"],
                          "segments": len(segs or []), "gated": bool(gate),
                          "seedance_file": lock["seedance_file"],
                          "complete": not remaining and degraded == 0, "degraded": degraded}
    write_atomic(model_path(project, ep), json.dumps(model, ensure_ascii=False, indent=2) + "\n")
    return True, diags, target


def _model_digest(model):
    """模型创作内容的哈希：`_compiled` 是回写元数据，不算输入，否则 apply 完立刻 stale。"""
    data = dict(model or {})
    data.pop("_compiled", None)
    return sha256_text(json.dumps(data, ensure_ascii=False, sort_keys=True))


def input_hashes(project, ep, model=None):
    """→ {相对路径: sha256}。只收真正影响提示词的源；台账每集都变，不算。"""
    files = [script_path(project, ep), os.path.join(project, "03-画风锁.md"),
             os.path.join(project, "04-素材接线单.md"),
             os.path.join(project, "assets", "人物提示词.md"),
             os.path.join(project, "assets", "场景提示词.md"),
             os.path.join(project, "assets", "道具提示词.md")]
    out = {}
    for fp in files:
        if os.path.isfile(fp):
            # 文本口径：脚本/画风锁/接线单/资产被 autocrlf 或改写行尾时，内容没变就不该判「源已变」
            out[rel(project, fp)] = hash_text_file(fp)
    mp = model_path(project, ep)
    if model is not None:
        out[rel(project, mp)] = _model_digest(model)
    elif os.path.isfile(mp):
        try:
            out[rel(project, mp)] = _model_digest(json.loads(read(mp)))
        except ValueError:
            # model 坏到解析不了，退回文件指纹（同文本口径，别在这里又换回字节）
            out[rel(project, mp)] = hash_text_file(mp)
    return out


def lock_status(project, ep):
    """→ (状态, 说明)。ok / stale / missing / prompt_missing / orphan。"""
    lp = lock_path(project, ep)
    pp = prompt_path(project, ep)
    if not os.path.isfile(pp):
        return "prompt_missing", "还没有编译产物"
    if not os.path.isfile(model_path(project, ep)):
        # 提示词在、模型没了：旧锁证明的是旧模型与旧提示词的配对，
        # 不能继续冒充当前产物；旧提示词只读保留。
        return "orphan", "分镜模型已失效，旧提示词仅可查看"
    if not os.path.isfile(lp):
        return "missing", "产物没有编译锁（可能是手写或旧版本生成）"
    try:
        with open(lp, encoding="utf-8") as f:
            lock = json.load(f)
    except (OSError, ValueError):
        return "missing", "编译锁读不出来"
    if lock.get("prompt_sha256") != hash_text_file(pp):
        return "stale", "产物被改过（与编译锁哈希不一致）"
    have = input_hashes(project, ep)
    if lock.get("inputs") != have:
        return "stale", "源文件已变（剧本/资产/接线单/画风锁/台账），产物是旧的"
    # 出片模型改过 → 段长/镜数/排段教学已换口径，旧产物仍按上一档排段。
    # 只在锁里记过模型时才判：存量锁没有该键（升级前编译的产物），一律不追认，
    # 避免「没人改过任何东西却全员变 stale」。
    locked_model = lock.get("video_model")
    if locked_model is not None:
        current_model = video_model.read_video_model(project)
        if video_model.normalize_video_model(locked_model) != current_model:
            return "stale", "出片模型已改（%s → %s），产物按旧段长规则排" % (
                video_model.segment_rule(locked_model).label,
                video_model.segment_rule(current_model).label)
    return "ok", "产物与模型/源文件一致"


def apply_model(project, ep, patch_path=None, changed_only=False):
    """补丁合并进模型→整份编译。补丁文件可只写要改的字段。"""
    model, err = load_model(project, ep)
    if err:
        return False, [diag("h3", "FAIL", "没有可用的 H3 模型：%s" % err,
                            _loc(episode=ep, file=rel(project, model_path(project, ep))),
                            "先 scaffold；模型是唯一创作输入", "h3.model")], ""
    if patch_path:
        try:
            with open(patch_path, encoding="utf-8") as f:
                patch = json.load(f)
        except (OSError, ValueError) as e:
            return False, [diag("h3", "FAIL", "补丁读不出来：%s" % e,
                                _loc(episode=ep, file=rel(project, patch_path)),
                                "补丁必须是合法 JSON 对象", "h3.model")], ""
        if not isinstance(patch, dict):
            return False, [diag("h3", "FAIL", "补丁根节点应是对象 {...}",
                                _loc(episode=ep, file=rel(project, patch_path)),
                                "只写要改的字段，如 {\"shots\": {\"1\": {...}}}", "h3.model")], ""
        _deep_merge(model, patch)
        model.pop("_compiled", None)
    # 模型必须先落盘再编译：镜头契约的渲染在 `build_h3.render` 里**从磁盘读**
    # model/ep-NNN.json。旧顺序是「先编译后落盘」，只在装配器不读模型时碰巧成立；
    # 契约化之后必须把创作决定先写下来，否则 apply 编译的永远是上一版契约。
    # 落盘是事务性的：编译 FAIL 时把模型恢复成调用前的内容，prompts/lock 不动。
    mp = model_path(project, ep)
    original = read(mp) if os.path.isfile(mp) else None
    write_atomic(mp, json.dumps(model, ensure_ascii=False, indent=2) + "\n")
    ok, diags, target = compile_model(project, ep, model, changed_only=changed_only)
    if not ok:
        if original is None:
            if os.path.isfile(mp):
                os.remove(mp)
        else:
            write_atomic(mp, original)
    return ok, diags, target


# ───────────────────────── 六道门的统一诊断 ─────────────────────────


def script_diagnostics(project, ep):
    sp = script_path(project, ep)
    if not os.path.isfile(sp):
        return [diag("script", "FAIL", "第 %d 集剧本不存在：%s" % (ep, rel(project, sp)),
                     _loc(episode=ep, file=rel(project, sp)), "先写剧本")]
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
                        _loc(episode=ep), "先建 scripts/ep-%03d.md" % ep))
    if unparsable:
        out.append(diag("script", "FAIL",
                        "%s 解析不出 `## 第 N 集` 标题" % "、".join(unparsable),
                        _loc(episode=ep, file=rel(project, sp)),
                        "标题写法见 script-format.md：`## 第 1 集 · 标题`"))
    for r in results:
        for item in r["issues"]:
            out.append(_from_issue("script", item, episode=ep))
    return out


def fidelity_diagnostics(project, ep):
    try:
        issues, _stats = check_fidelity.check_project(project, want={ep})
    except SystemExit as e:
        return [diag("fidelity", "FAIL", "保真门异常退出（%s）" % e, _loc(episode=ep))]
    return [_from_issue("fidelity", i, episode=ep) for i in issues]


def h3_diagnostics(project, ep):
    pp = prompt_path(project, ep)
    if not os.path.isfile(pp):
        return [diag("h3", "FAIL", "第 %d 集提示词不存在：%s" % (ep, rel(project, pp)),
                     _loc(episode=ep, file=rel(project, pp)),
                     "先跑 `drama.py apply`（或旧流程 build_h3.py）")]
    text = read(pp)
    out = check_text_integrity(text, ep, _expected_dialogue(project, ep))
    out.extend(compile_h3_issues(
        text, ep, video_model.read_video_model(project)))
    for d in out:
        if not d["location"].get("file"):
            d["location"]["file"] = rel(project, pp)
    status, why = lock_status(project, ep)
    if status != "ok":
        out.append(diag("h3", "FAIL", "编译锁：%s" % why,
                        _loc(episode=ep, file=rel(project, pp)),
                        "改源后重跑 apply；手改 prompt 会被下一次编译覆盖",
                        "h3.stale"))
    
    # 动作与分镜去重检测
    try:
        model, _ = load_model(project, ep)
        if model:
            all_s = []
            if 'segments' in model and isinstance(model['segments'], list):
                for seg in model.get('_context', {}).get('segments', []):
                    if not isinstance(seg, dict):
                        continue
                    for shot in seg.get('shots') or []:
                        if isinstance(shot, dict):
                            all_s.append(shot)
            for f in dedup_shots.audit_shots(all_s):
                out.append(diag('h3', f['level'], f['message'], _loc(episode=ep), code=f['code']))
    except Exception:
        pass
    return dedupe(out)


def consistency_diagnostics(project, ep):
    """Gate 4: 角色、场景与画风视觉一致性门禁 (Consistency)。
    对账：选角身份锁、画风卡参数、图号台账与多视角/三视图规格。"""
    out = []
    # 1. 选角真源与身份记录校验
    try:
        import cast_lock
        recs, cast_errs = cast_lock.check_cast(project)
        for level, msg in cast_errs:
            out.append(diag("consistency", level, msg, _loc(episode=ep, file="ledger.json"),
                            "检查 ledger.json characters 选角与身份锁", "cast.invalid"))
        for r in recs:
            style_c, _, _ = cast_lock.style_card(project)
            issues = cast_lock.check_record(r, card=style_c)
            for level, msg in issues:
                out.append(diag("consistency", level, f"选角锁[{r.get('name','')}]: {msg}",
                                _loc(episode=ep, file="04-素材接线单.md"), "核对角色特征与画风卡约束", "cast.drift"))
    except Exception:
        pass

    # 2. 资产图号身份对账与画风规格
    try:
        wpath = os.path.join(project, "04-素材接线单.md")
        wtxt = read(wpath) if os.path.isfile(wpath) else ""
        c_issues = []
        check_delivery.check_asset_identity(project, wtxt, c_issues)
        check_delivery.check_ref_tiers(project, wtxt, c_issues)
        spec_issues = check_delivery.check_asset_spec(project)
        c_issues.extend(spec_issues)
        for i in c_issues:
            out.append(_from_issue("consistency", i, episode=ep))
    except Exception:
        pass

    return dedupe(out)


def delivery_diagnostics(project, ep):
    try:
        issues, _ = check_delivery.check_project(project, [ep])
    except SystemExit as e:
        return [diag("delivery", "FAIL", "交付门异常退出（%s）" % e, _loc(episode=ep))]
    return [_from_issue("delivery", i, episode=ep) for i in issues]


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
                                  _loc(file=os.path.join("assets", "人物提示词.md")),
                                  "把人物/场景/道具提示词填成真条目后重跑 "
                                  "`drama.py check --gates assets`",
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
            hit = gw.match(rows, d["code"], d["location"].get("episode"))
            if hit:
                out.append(diag(d["gate"], "WAIVED", d["message"] + gw.tag(hit),
                                d["location"], d["hint"], d["code"]))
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
           "project": os.path.abspath(project), "episode": ep,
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
            print("✓ 第 %s 集 · 所有检查通过（FAIL 0 · WARN 0）" % ep)
            return 0
        print("第 %s 集 · FAIL %d · WARN %d%s%s" % (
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


# ───────────────────────── 打包：交付原始字节，并在包内复检 ─────────────────────────


def package_files(project, ep):
    files = [prompt_path(project, ep), script_path(project, ep),
             os.path.join(project, "fidelity", "ep-%03d.json" % ep),
             os.path.join(project, "03-画风锁.md"),
             os.path.join(project, "04-素材接线单.md"),
             os.path.join(project, "ledger.json"),
             model_path(project, ep)]
    for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
        files.append(os.path.join(project, "assets", fn))
    for fn in ("ep-%03d_cutlist.md" % ep, "ep-%03d.srt" % ep, "ep-%03d_cutlist.json" % ep):
        files.append(os.path.join(project, DELIVER_DIR, fn))
    return [fp for fp in files if os.path.isfile(fp)]


def package_episode(project, ep, out=None):
    """zip 原始字节 + 解包复检。聊天窗口转发 .md 会被转义，压缩包不会。"""
    pp = prompt_path(project, ep)
    if not os.path.isfile(pp):
        return False, [diag("delivery", "FAIL", "没有可打包的提示词：%s" % rel(project, pp),
                            _loc(episode=ep, file=rel(project, pp)),
                            "先跑 `drama.py apply`", "package.missing")]
    text = read(pp)
    diags = check_text_integrity(text, ep, _expected_dialogue(project, ep))
    diags.extend(compile_h3_issues(
        text, ep, video_model.read_video_model(project)))
    if any(d["level"] == "FAIL" for d in diags):
        return False, diags

    out = out or os.path.join(project, DELIVER_DIR, "ep-%03d.zip" % ep)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    files = package_files(project, ep)
    manifest = {"episode": ep, "created_at": now(), "tool": TOOL, "version": VERSION,
                "prompt_sha256": sha256_text(text), "files": {}}
    for fp in files:
        # 这里刻意用**字节**口径：MANIFEST 是打包那一刻的文件快照，回答的是
        # 「zip 解出来的字节有没有损坏」，不是「内容改过吗」。前者要看字节。
        manifest["files"][rel(project, fp)] = sha256_file(fp)
    tmp = out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for fp in files:
            z.write(fp, rel(project, fp))
        z.writestr("MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")

    # 解包复检：不是只看 zip 里有没有文件，而是重新读原始字节再跑一次 H3 判据
    with tempfile.TemporaryDirectory(prefix="drama-pkg-") as td:
        with zipfile.ZipFile(tmp) as z:
            z.extractall(td)
        got = read(os.path.join(td, "prompts", "ep-%03d.md" % ep))
        if sha256_text(got) != manifest["prompt_sha256"]:
            os.remove(tmp)
            return False, [diag("delivery", "FAIL", "打包后提示词哈希不一致",
                                _loc(episode=ep, file=out),
                                "压缩包损坏或写入过程被改写", "package.hash")]
        recheck = check_text_integrity(got, ep, _expected_dialogue(project, ep))
        recheck.extend(compile_h3_issues(
            got, ep, video_model.read_video_model(project)))
        if any(d["level"] == "FAIL" for d in recheck):
            os.remove(tmp)
            return False, recheck
    os.replace(tmp, out)

    # 再给一份纯文本：有些聊天窗口对 .txt 不转义，复制即可投喂
    txt_path = os.path.splitext(out)[0] + ".prompt.txt"
    write_atomic(txt_path, text)
    diags.append(diag("delivery", "WARN", "原始字节包：%s（%d 个文件）" % (
        rel(project, out), len(files) + 1), _loc(episode=ep, file=rel(project, out))))
    diags.append(diag("delivery", "WARN", "纯文本副本：%s" % rel(project, txt_path),
                      _loc(episode=ep, file=rel(project, txt_path))))
    return True, diags


# ───────────────────────── 台账统计：SLO 要看真实动作 ─────────────────────────


def read_run_log(project):
    path = os.path.join(project, "docs", "run-log.jsonl")
    rows = []
    for line in read(path).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def stats(project, ep=None):
    """按集汇总轮次/工具调用/字符数；没有记录就明说没记录，不编数。"""
    rows = read_run_log(project)
    if ep is not None:
        rows = [r for r in rows if r.get("episode") in (ep, str(ep), None)]
    if not rows:
        return {"episodes": [], "note": "docs/run-log.jsonl 没有可读记录"}
    by = {}
    for r in rows:
        n = r.get("episode")
        if n is None:
            continue
        key = str(n)
        b = by.setdefault(key, {"episode": n, "rounds": 0, "tool_calls": 0,
                                "context_chars": 0, "fails": 0})
        b["rounds"] += 1
        b["tool_calls"] += int(r.get("tool_calls") or 0)
        b["context_chars"] += int(r.get("context_chars") or 0)
        if r.get("exit") not in (0, None):
            b["fails"] += 1
    return {"episodes": [by[k] for k in sorted(by, key=lambda x: int(x) if x.isdigit() else 0)],
            "note": "tool_calls 只统计显式记录；模型 Write/Edit 未入账时这个数会偏低"}
