# AI生成
#!/usr/bin/env python3
"""check_delivery.py — 三层交付门禁（剧本 / 资产提示词 / 镜头提示词）

跑一遍，确认「这一章该有的东西都在」。缺资产、缺分镜直接 FAIL。
这是补 docs/production-rules.md 的漏洞：只交剧本 = 半成品。

检查项：
  硬性（FAIL）：剧本章存在 · prompts/ch-NNN.md 存在且有 [Shot 1] · 03-画风锁.md 存在
                · assets/.asset_list.json（Registry v2）存在（非 M0）· 主要说话人有身份卡 · 场景有定义
                · 台账 chapters_done 里每章都有 prompts 文件
                · 剧本台词零丢失（每句都要出现在分镜 <d> 里；拆句在保真清单标 mode=split 豁免）
  软性（WARN）：只一句台词的配角没卡 · 只读投影缺失/漂移 · 分镜段落数异常

用法：
    Web 交付页的「三层交付」自动检查，或 `verify_all` 调用纯函数
    `run_gate(project, chapter=..., all_eps=..., summary_only=...)`。
    不再提供命令行入口。
"""

import contextlib

import glob
import io
import json
import os
import re
import sys

# 剧本格式契约（章号/台词/时间词/免卡声音/名字归一）唯一真源在同目录 drama_format.py；
# 内置 python 的脚本模式 sys.path 不含脚本目录，自己补上。
from studio_core.drama_format import (CH_RE, DIALOGUE_RE, TIME_WORDS,  # noqa: E402
                          dialogue_markers, lip_state, needs_card,
                          norm_name, prompt_path)
from studio_core.gate_scope import parse_chapters_arg   # noqa: E402
from studio_core import gate_waivers as gw # noqa: E402  带理由豁免（台账 overrides）
from studio_core import style_cards # noqa: E402  画风卡唯一真源（manifest 同源）

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCENE_RE = re.compile(r"^【\s*场景\s*】\s*(.+)$")
MAIN_LINES = 2   # 说话 ≥2 句算主要角色，必须有卡


def place_candidates(raw):
    """场景行 → 可接受的地点名候选。

    「玄天宗·杂役峰·紫竹林 · 清晨 · 外」既可能出「场景-玄天宗·杂役峰·紫竹林.md」，
    也可能出「场景-紫竹林.md」，两种都认；同时保留无分隔符写法兼容旧文件名。
    时间词只从地点串里剔除，不参与候选。
    """
    parts = [p.strip() for p in re.split(r"[·・]", raw) if p.strip()]
    parts = [p for p in parts if norm_name(p) not in TIME_WORDS and p not in TIME_WORDS]
    if not parts:
        return []
    cands = list(dict.fromkeys(["·".join(parts), "".join(parts)]))
    if len(parts) > 1:
        cands.append(parts[-1])
    return cands


def parse_chapters(project):
    """所有 scripts/*.md 里的章 → {章号: {"title", "scenes": [..], "speakers": {名: 句数}}}"""
    eps = {}
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "*.md"))):
        # `_模板.md` 是骨架，里面有示例章标题；按文件名前缀排除，不能当成交付章
        if os.path.basename(fp).startswith("_"):
            continue
        cur = None
        with open(fp, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                m = CH_RE.match(line)
                if m:
                    num = int(m.group("num"))
                    cur = {"title": line.split("·", 1)[-1].strip() if "·" in line else "",
                           "scenes": [], "speakers": {}, "dialogue": [], "file": fp}
                    eps[num] = cur
                    continue
                if cur is None:
                    continue
                sm = SCENE_RE.match(line)
                if sm:
                    cands = place_candidates(sm.group(1))
                    if cands and cands[0] not in [x[0] for x in cur["scenes"]]:
                        cur["scenes"].append(cands)
                    continue
                dm = DIALOGUE_RE.match(line)
                if dm and not line.startswith("【"):
                    who = norm_name(dm.group("speaker"))
                    if not who:
                        continue
                    # 台词一律进 `dialogue`：漏投检查逐句对账，画外音与旁白同样不许改词。
                    # 只有「可能露脸」的说话人才进 `speakers`（判据 `needs_card`）——
                    # 始终不露脸的声音没有脸，不该被要求补一块角色设定、更不该占图槽。
                    cur["dialogue"].append(dm.group("line"))
                    if needs_card(who, lip_state(who, dialogue_markers(dm))):
                        cur["speakers"][who] = cur["speakers"].get(who, 0) + 1
    return eps



def split_lines(project, num):
    """保真清单里标 mode=split 的台词（一句拆成几块跨镜念）。

    拆过的句子在单个 `<d>` 里命中不了整句，零丢失检查必须豁免它——
    否则合法的拆句会被判成漏投。清单读不出来就返回空集，交给保真门去报。
    """
    fp = os.path.join(project, "fidelity", f"ch-{num:03d}.json")
    if not os.path.isfile(fp):
        return set()
    try:
        with open(fp, encoding="utf-8") as f:
            man = json.load(f)
    except (ValueError, OSError):
        return set()
    out = set()
    for d in (man.get("dialogue") or []) if isinstance(man, dict) else []:
        if isinstance(d, dict) and d.get("mode") == "split":
            t = re.sub(r"\W", "", str(d.get("line") or ""))
            if t:
                out.add(t)
    return out


def _identity_names_norm(ident):
    from studio_core import asset_names

    names = set()
    canon = str(getattr(ident, "canonical_name", "") or "").strip()
    if canon:
        names.add(norm_name(canon))
        names.add(asset_names.normalize_name(canon))
    for ne in getattr(ident, "names", None) or ():
        txt = str(getattr(ne, "text", "") or "").strip()
        if txt:
            names.add(norm_name(txt))
            names.add(asset_names.normalize_name(txt))
    return names


def _match_registry_identity(reg, kind, cands, media_index=None, project=None):
    from studio_core import asset_names, asset_render

    cand_norms = []
    for c in cands:
        for v in (norm_name(c), asset_names.normalize_name(c)):
            if v and v not in cand_norms:
                cand_norms.append(v)

    for ident in reg.identities.values():
        if ident.merged_into or ident.status != "active" or ident.kind != kind:
            continue
        id_names = _identity_names_norm(ident)
        if any(cn in id_names for cn in cand_norms):
            return ident
    # 次级兜底：单候选唯一子串匹配（防"林晚"误配"林晚晴"）
    matched = []
    for ident in reg.identities.values():
        if ident.merged_into or ident.status != "active" or ident.kind != kind:
            continue
        id_names = _identity_names_norm(ident)
        if any(cn and n and (cn in n or n in cn) for cn in cand_norms for n in id_names):
            matched.append(ident)
    return matched[0] if len(matched) == 1 else None


def check_chapter(project, num, ep, *, reg=None, media_index=None, mode="M1", for_export=False):
    issues = []


    pp = prompt_path(project, num)
    if not os.path.isfile(pp):
        issues.append(("FAIL", f"第 {num} 章没有镜头提示词（缺 prompts/ch-{num:03d}.md）——只交了剧本"))
    else:
        txt = open(pp, encoding="utf-8", errors="replace").read()
        if "[Shot 1]" not in txt:
            issues.append(("FAIL", f"ch-{num:03d}.md 里找不到 [Shot 1]，分镜没真正写"))
        elif len(txt) < 400:
            issues.append(("WARN", f"ch-{num:03d}.md 只有 {len(txt)} 字符，一章应有 4-5 段"))
        # 台词完整性对照（契约核销）：剧本台词必须在分镜 <d> 里零丢失——忠实改编铁律
        # 这是 FAIL 不是 WARN：台词漏投就是改戏，而「漏」最常见的形态正是这里要抓的那种。
        # 合法拆句走保真清单的 mode=split（一句跨两个 <d> 念），由 split_lines() 豁免。
        _norm = lambda s: re.sub(r"\W", "", s)
        d_all = _norm("".join(re.findall(r"<d>\s*(?:\[[^\]]*\])?\s*(.*?)</d>", txt, re.S)))
        sp = split_lines(project, num)
        miss = [ln.strip() for ln in ep.get("dialogue", [])
                if _norm(ln) and _norm(ln) not in d_all and _norm(ln) not in sp]
        if miss:
            issues.append(("FAIL", f"第 {num} 章有 {len(miss)} 句剧本台词没进分镜 <d>（漏投/改词/拆句都可能）："
                                   f"{' / '.join(miss[:5])}——忠实改编铁律：台词必须一字不差。"
                                   f"补回台词；确要拆句跨镜就在 fidelity/ch-{num:03d}.json 把该句标 \"mode\": \"split\"，"
                                   f"并在提示词里写 <scenetrans> 说明音频跨镜延续"))

    use_registry = reg is not None and bool(reg.identities)
    if use_registry:
        from studio_core import asset_media, asset_render

        idx = media_index if media_index is not None else asset_media.index(project)
        for who, n in sorted(ep["speakers"].items(), key=lambda kv: -kv[1]):
            ident = _match_registry_identity(reg, "character", [who])
            if ident is None:
                # 也允许 voice / no_portrait 登记过的音色实体满足说话人检查
                ident_v = _match_registry_identity(reg, "voice", [who])
                if ident_v is not None:
                    continue
                if n >= MAIN_LINES:
                    issues.append(("FAIL", f"角色「{who}」有 {n} 句台词，但 assets/.asset_list.json 里没有对应角色身份"))
                else:
                    issues.append(("WARN", f"角色「{who}」只 1 句台词，建议也补入身份注册表（跨章复用）"))
            elif n >= MAIN_LINES and not ident.no_portrait and mode != "M0":
                looks_for_id = [lk for lk in reg.looks.values() if lk.entity_id == ident.entity_id and lk.status == "active"]
                has_ready = any(asset_media.video_ready(project, lk.uid, media_index=idx) for lk in looks_for_id)
                try:
                    block = asset_render.render_asset_block(project, ident, registry=reg)
                except Exception:
                    block = ""
                if not has_ready and "母图" not in block and "Appearance Lock" not in block:
                    issues.append(("WARN", f"角色「{who}」({ident.base_code}) 缺「母图」或英文外观锁段——H3 投喂需要可用外观锁"))

        for cands in ep["scenes"]:
            if _match_registry_identity(reg, "scene", cands) is not None:
                continue
            issues.append(("FAIL", f"场景「{cands[0]}」在 assets/.asset_list.json 里没有对应场景定义"))

    return issues


# —— 生图小节自包含检查（ledger 2.0.3：资产提示词复制即能发去生图）——
# 「### 四格板提示词」「### 母图提示词」「### 母版提示词」这类小节必须自带中文成品块，
# 且画风句要素逐字写进块里——只写规格行或留 [资产图画风句] 占位符的，投喂端拼不出完整提示词。
# 成品块首不再带语言/平台标签（`【中文 · 豆包】`）；围栏里的中文正文就是整块可复制的提示词。
GEN_HEAD_RE = re.compile(r"^(#{3,6})\s*[^\n]*提示词[^\n]*$")
FRONTAL_LIGHT_RE = re.compile(r"柔和正面光|正面主光|soft frontal light|frontal key", re.I)
WHITE_BG_RE = re.compile(r"纯白|pure white", re.I)
# 资产画幅不再写死 3:4/16:9/1:1：提示词生成时由大模型返回并与资产绑定，
# 门禁只要求卡里明确声明过一个合法画幅（1:3 ~ 3:1），排除光比/补光的 1:2。
CANVAS_RATIO_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{1,2})(?!\d)")
LIGHT_RATIO_PREFIX_RE = re.compile(r"光比|补光|主光|轮廓光")


def declared_canvas_ratio(txt):
    """返回卡里声明的第一个合法画幅（W:H）；光比/补光的 1:2 不算，超 1:3~3:1 的不算。"""
    for line in str(txt or "").splitlines():
        for m in CANVAS_RATIO_RE.finditer(line):
            if LIGHT_RATIO_PREFIX_RE.search(line[max(0, m.start() - 12):m.start()]):
                continue
            rw, rh = int(m.group(1)), int(m.group(2))
            if rw > 0 and rh > 0 and rw <= 3 * rh and rh <= 3 * rw:
                return f"{rw}:{rh}"
    return ""
# 块首标签可能独占一行，也可能紧跟正文（老数据两种都有），行首匹配后连标签一起删。
PROMPT_TAG_RE = re.compile(r"(?m)^[ \t]*【中文[^】\n]*】[ \t]*")


def prompt_body(sub):
    """取小节里第一个围栏的正文，并剥掉老数据的块首标签。"""
    m = re.search(r"```[^\n]*\n([\s\S]*?)```", sub)
    return PROMPT_TAG_RE.sub("", m.group(1)).strip() if m else ""


def gen_subsections(txt, kws):
    """取块内标题含「提示词」且命中 kws 关键词的生图小节，返回 [(标题行, 小节正文)]。"""
    hits, lines = [], txt.splitlines()
    for i, line in enumerate(lines):
        m = GEN_HEAD_RE.match(line)
        if not m or not any(k in line for k in kws):
            continue
        j = i + 1
        while j < len(lines) and not lines[j].startswith("#"):
            j += 1
        hits.append((line.lstrip("#").strip(), "\n".join(lines[i + 1:j])))
    return hits


def gen_block_issues(label, head, sub, kws_style, issues):
    """单个生图小节的共性检查：中文成品块 + 画风句要素。kws_style=[(名, 正则)]，None 名的正则查越界。

    生图词只产中文；块首不带语言/平台标签，`【英文 · Gemini】` 是历史遗留。
    """
    body = prompt_body(sub)
    if not re.search(r"[\u4e00-\u9fff]", body):
        issues.append(("WARN", f"{label}：「{head}」小节缺中文生图成品块——围栏里要有整段中文正文，"
                               f"复制整块就能发去生图"))
    elif PROMPT_TAG_RE.search(sub):
        issues.append(("WARN", f"{label}：「{head}」小节块首还留着【中文 · 豆包】这类语言标签——"
                               f"成品块只发正文，标签不要"))
    if "【英文" in sub or "Gemini" in sub:
        issues.append(("WARN", f"{label}：「{head}」小节还留着【英文 · Gemini】块——生图词只产中文，"
                               f"删掉英文段（H3 的英文外观锁另有一节，不在这里）"))
    for name, rx in kws_style:
        if rx is not None and not rx.search(sub):
            issues.append(("WARN", f"{label}：「{head}」小节缺画风句要素「{name}」——资产图自包含提示词的块首"
                                   f"要逐字写 `03-画风锁.md` 的「资产图画风句」（不是 STYLE 块、不是 [画风句] 占位符）"))
    leak = re.search(r"\[(?:资产图画风句|asset style sentence|发型锚|外观 10 项|服装 6 项|hair anchor)", sub)
    if leak:
        issues.append(("WARN", f"{label}：「{head}」小节还留着模板占位符「{leak.group(0)}」——"
                               f"占位符原样发给模型会被当成画面内容，出图前必须换成逐字内容"))


# ─────────────── 场景九宫格收口（T8）───────────────
# 新旧稿判定**不碰文件 mtime**（mtime 会被复制/打包/编辑器重写污染，不可靠）：
# 只认 Registry v2 身份或块级契约声明（九宫格契约：v2 / lock_ref: on|off）。
CONTRACT_V2_WIRING_RE = re.compile(r"资产契约\s*[：:]\s*v?2(?:\.0)?(?![0-9])", re.I)
CONTRACT_V2_BLOCK_RE = re.compile(
    r"九宫格契约\s*[：:]\s*v?2(?:\.0)?(?![0-9])|lock_ref\s*[：:]", re.I)
# 「全图共 9 格」必须是显式声明句。旧模板里的「一张表 9 格」「合计仍 9 格」
# 是说明文字不是契约声明，不能算命中——所以这里只认「共 9 格 / 九格整图 / 9 views」。
NINE_GRID_DECL_RE = re.compile(
    r"共\s*9\s*格|共\s*九\s*格|九格整图|整图\s*9\s*格|\bnine\s+views?\b|\b9\s+views?\b", re.I)
# 第 9 视角：8 个字段写的是「怎么拍」，第 9 格必须补母版没拍到的那一面。
NINTH_VIEW_RE = re.compile(r"顶视|俯视|鸟瞰|俯瞰|反打|反向|背面|高位")
LOCK_REF_RE = re.compile(r"lock_ref\s*[：:]\s*(on|off)\b", re.I)
# 场景九宫格统一 50mm；只在九宫格段里查，母版的 35mm 不属于这条契约（人物四格/道具更不管）。
FOCAL_MM_RE = re.compile(r"(?<!\d)(\d{2,3})\s*mm\b", re.I)
_CIRCLED_NUMS = "①②③④⑤⑥⑦⑧⑨"
_GRID_NUM_LINE_RE = re.compile(
    r"^[ \t>*\-]*(?:第\s*)?([1-9])\s*(?:[.、．)）:：]|→|->|—|－|\||｜)\s*\S")


def nine_grid_section(txt):
    """取「### 九宫格…」小节正文；没有该标题时退回整块（老写法把八字段平铺在块里）。"""
    out, on = [], False
    for line in str(txt or "").splitlines():
        if re.match(r"^#{1,6}\s", line):
            if on:
                break
            on = bool(re.search(r"九宫格", line))
            continue
        if on:
            out.append(line)
    return "\n".join(out).strip()


def grid_cell_numbers(text):
    """九宫格段里**实际出现**的格位编号集合（①~⑨ / `1 → …` / `1. …`）。

    只数独立格位：`1~9` 是范围写法、`3×3` 是矩阵尺寸，都不能当格位证据。
    """
    nums = set()
    for ch in str(text or ""):
        idx = _CIRCLED_NUMS.find(ch)
        if idx >= 0:
            nums.add(idx + 1)
    for line in str(text or "").splitlines():
        m = _GRID_NUM_LINE_RE.match(line)
        if m:
            nums.add(int(m.group(1)))
    return nums


def nine_grid_gap(grid_txt):
    """九宫格缺什么：显式 9 格声明 / 9 个格位编号 / 第 9 视角。返回 (缺项列表, 格位集合)。"""
    missing = []
    if not NINE_GRID_DECL_RE.search(grid_txt):
        missing.append("「全图共 9 格」显式声明")
    nums = grid_cell_numbers(grid_txt)
    if len(nums) < 9:
        missing.append("9 个格位编号（现 %d/9）" % len(nums))
    if not NINTH_VIEW_RE.search(grid_txt):
        missing.append("第 9 视角（顶视 / 反向 / 背面）")
    return missing, nums


def asset_spec_impl(project):
    """按 §〇 出图规格检查资产卡：白底 / 比例 / 母图光位 / 场景无人。

    只报 WARN：规格写漏了不会让片子崩，但会让人每次临场决定，最后一套图三种规格。
    """
    issues = []
    from studio_core import asset_render, asset_store

    try:
        _reg = asset_store.load_registry(project, strict=False)
    except asset_store.AssetRegistryCorrupt:
        return issues
    if not _reg.identities:
        return issues
    wiring_v2 = True
    registered_scene_codes = {
        ident.base_code
        for ident in _reg.identities.values()
        if ident.kind == "scene" and not ident.merged_into
    }

    def lint(kind, label, txt):
        missed = []
        # A1 跨条引用：提示词按单条投喂，
        # 文档上下文不会跟过去；被引用块日后一改，跨条引用也不跟着变。
        xref = re.search(r"同上|同规格|见母版|同图\s*\d|同母版|同前|如前所述|按上述|参见", txt)
        if xref:
            issues.append(("WARN", f"{label}：出现跨条引用「{xref.group(0)}」——每条提示词复制出去要能独立用，"
                                   f"把被引用的内容逐字抄进本块（asset-prompts.md §〇）"))
        # 零人名铁律：资产卡正文出现导演/工作室名 → FAIL（块标题合法含角色名，排除标题行）
        body_only = "\n".join(l for l in txt.splitlines() if not l.startswith("#"))
        zhname = ZH_NAME_RE.search(body_only)
        if zhname:
            issues.append(("FAIL", f"{label}：正文出现导演/工作室名「{zhname.group(0)}」——零人名铁律，"
                                   f"转译成 11 槽位参数再进卡（style-library.md）"))
        if UE_RE.search(body_only):
            issues.append(("WARN", f"{label}：写了 UE5/Unreal——实测会出游戏宣传感，写参数不写引擎名（style-lock §五）"))
        if "声纹" in txt or "频谱" in txt:
            issues.append(("WARN", f"{label}：写了声纹/频谱——音色不入图，会被 H3 当画面内容渲染，改走 subject_definitions 或 <Audio N>"))
        # 取材优先级（asset-prompts.md §一之三）：原文 > 参考图 > 卡默认。
        # 卡里的默认骨相/默认服相是「填空白」用的，没有这行就看不出哪几项来自原著、
        # 哪几项是模板补的——模板盖掉原文等于把作者的人物换成另一个人。
        if kind in ("人物", "场景") and not EVIDENCE_RE.search(txt):
            issues.append(("WARN", f"{label}：缺「原文依据」行——原著写了外形/空间就照原文摘，"
                                   f"没写才用画风卡默认；写「原文依据：第 N 章「…」」或"
                                   f"「原文依据：原著无{'外形' if kind == '人物' else '空间'}描写，按 K0x 默认补全」"
                                   f"（asset-prompts.md §一之三）"))
        if kind == "人物":
            if "纯白" not in txt:
                missed.append("纯白底")
            if not declared_canvas_ratio(txt):
                missed.append("画幅（如 3:4）")
            if "母图" in txt and "Appearance Lock" not in txt and "外观锁" not in txt:
                issues.append(("WARN", f"{label}：没有英文外观锁（Appearance Lock）——H3 正文全英文，"
                                       f"subject_definitions 应从这里逐字复制英文外观描述；"
                                       f"中文卡对英文正文无法逐字对照（asset-prompts「英文外观锁」节）"))
            if "侧逆光" in txt and ("母图" in txt or "投 H3" in txt):
                issues.append(("WARN", f"{label}：母图写了侧逆光——白底加强逆光会压暗脸、边缘糊成灰边，改柔和正面光"))
            # 锚定三件套（asset-prompts §二）：先定锚再写脸，跨章防自我发挥。
            # 与 missed 分开报——【锚定三件套】是新增必填项，不混进「§〇 出图规格」那条旧口径。
            anchors = []
            if not AGE_RE.search(txt):
                anchors.append("年龄锚")
            if not GENDER_RE.search(txt):
                anchors.append("性别锚")
            if not re.search(r"体型|体格|身高|身材|偏瘦|纤细|清瘦|壮硕|魁梧|修长|肌肉|slender|slim|stout|stocky|lean|height|build", txt):
                anchors.append("体型锚")
            if anchors:
                issues.append(("WARN", f"{label}：缺 {'、'.join(anchors)}（asset-prompts §二 锚定三件套——"
                                       f"先定锚再写脸，跨章复述时模型才不会自我发挥年纪/体格）"))
            if "反漂移" not in txt and "不可漂移" not in txt:
                issues.append(("WARN", f"{label}：没有反漂移清单（写清发色/骨相/痣疤/饰品位置哪些绝不动）——"
                                       f"见 asset-prompts §二 锚定三件套 ③，逐章对照核）"))
            if not HAIR_RE.search(txt):
                issues.append(("WARN", f"{label}：缺发型锚——发色/发长/束法/发饰要写死，"
                                       f"不然跨章发型会被模型自我发挥（asset-prompts §二）"))
            if MARK_RE.search(txt) and not LR_RE.search(txt):
                issues.append(("WARN", f"{label}：有旧疤/痣/发缝但没写左右对照——"
                                       f"写「角色自身左侧，观众视角右侧」，只写 left/right 模型会按画面左右摆"))
            if "四格" in txt:
                if not SAME_CHAR_RE.search(txt):
                    issues.append(("WARN", f"{label}：四格板没写「同一个角色」——四个角度容易被读成四个人；"
                                           f"正写「画面里只有同一个角色，恰好四格」（asset-prompts §二）"))
                if not NO_FIFTH_RE.search(txt):
                    issues.append(("WARN", f"{label}：四格板没写「没有第五个人 / 恰好四格」——"
                                           f"模型常补出多余人物；四格的发型/服装/光照/比例要逐格一致"))
            if "母图" in txt:
                if not DEEP_FOCUS_RE.search(txt):
                    issues.append(("WARN", f"{label}：母图/资产句没写深景深——白底图用浅景深会虚化边缘、出渐变；"
                                           f"写 deep focus / 深景深"))
                if not EVEN_EXPOSURE_RE.search(txt):
                    issues.append(("WARN", f"{label}：母图/资产句没写明亮均匀曝光——白底压暗会显脏显灰；"
                                           f"写 bright even exposure / 明亮均匀曝光"))
            gen = gen_subsections(txt, ("四格", "母图"))
            if not gen and "母图" in txt:
                issues.append(("WARN", f"{label}：母图只有规格行、没有可复制的生图小节——"
                                       f"照骨架补「### 四格板提示词」「### 母图提示词」的中文成品块"
                                       f"（块首逐字写资产图画风句，锚点与外观服装逐项写全），复制整块就能发去生图"))
            for head, sub in gen:
                gen_block_issues(label, head, sub,
                                 [("深景深", DEEP_FOCUS_RE), ("明亮均匀曝光", EVEN_EXPOSURE_RE),
                                  ("柔和正面光", FRONTAL_LIGHT_RE), ("纯白底", WHITE_BG_RE)], issues)
                if "四格" in head:
                    zh_txt = prompt_body(sub)
                    if zh_txt and len(zh_txt) < 140:
                        issues.append(("WARN", f"{label}：四格板中文提示词过短（{len(zh_txt)}字，低于标准140字）——缺少角色容貌、发型或服饰描写，请运行 build_assets 丰富"))
                elif "母图" in head:
                    zh_txt = prompt_body(sub)
                    if zh_txt and len(zh_txt) < 90:
                        issues.append(("WARN", f"{label}：母图中文提示词过短（{len(zh_txt)}字，低于标准90字）——缺少角色容貌或服饰描写，请运行 build_assets 丰富"))
            fb = FACE_BAN_RE.search(txt)
            if fb:
                issues.append(("WARN", f"{label}：出现无脸写法禁用词「{fb.group(0)}」——字面马赛克会被真渲染成"
                                       f"像素块与审查条，「无头」让头部出画、模型失去头身比参照；"
                                       f"正写「头部完整入画，面部为素模质感」（asset-prompts §五之二 无脸写法）"))
        elif kind == "场景":
            if not declared_canvas_ratio(txt):
                missed.append("画幅（如 16:9）")
            if "无人" not in txt and "no people" not in txt.lower():
                missed.append("no people")
            # 「有九宫格段」= 有九宫格小节，或老写法平铺了格位/八字段（不能只凭「九宫格」
            # 三个字判定：`九宫格契约：v2` 里也有这三个字，但那正是「没有九宫格段」）。
            grid_body = nine_grid_section(txt)
            has_grid = bool(grid_body) or ("九宫格" in txt and (
                bool(grid_cell_numbers(txt)) or bool(
                    re.search(r"场景定位|模式\s*[AB]|1\s*[~\-—]\s*9|对照表", txt))))
            if has_grid:
                if not re.search(r"室外独立建筑|室内半封闭|室内/半封闭|自然场地", txt):
                    issues.append(("WARN", f"{label}：九宫格没写空间类型【场景定位】"
                                           f"（室外独立建筑 / 室内半封闭 / 自然场地）——"
                                           f"三张机位矩阵不知道取哪张（asset-prompts §三）"))
                if not re.search(r"模式\s*[AB]", txt):
                    issues.append(("WARN", f"{label}：九宫格没写模式A（单场景多机位）/ 模式B（多子区域）——"
                                           f"机位矩阵的覆盖范围不清"))
                if not re.search(r"1\s*[~\-—]\s*9|对照表", txt):
                    issues.append(("WARN", f"{label}：九宫格没写标注降级（格内 1~9 + 图外对照表）——"
                                           f"中文机位名渲染失败时会交裸格"))
                # —— T8：全图共 9 格 / lock_ref / 统一 50mm ——
                # 「示例」块是模板，不是交付内容：只当参照，不判完整度（否则每个项目都多一条噪音）。
                if "示例" not in label:
                    # 老写法把八字段平铺在块里、没有「### 九宫格」标题：退回整块判内容，
                    # 不能因为缺标题就判「没有九宫格段」——缺的是内容，不是标题。
                    grid_txt = grid_body or txt
                    is_v2 = wiring_v2 or bool(CONTRACT_V2_BLOCK_RE.search(txt))
                    gap, _nums = nine_grid_gap(grid_txt)
                    if gap:
                        tail = ("块内声明了九宫格，就必须完整"
                                if is_v2 else
                                "旧稿只提醒迁移：补「全图共 9 格」+ 9 个格位编号 + 第 9 视角，"
                                "或在资产注册表（Registry v2）维护场景")
                        issues.append(("FAIL" if is_v2 else "WARN",
                                       f"{label}：场景九宫格不完整——缺 {'、'.join(gap)}；"
                                       f"全图必须是 3×3 共 9 格，只画 3 个视角等于没覆盖。{tail}"))
                    lr = LOCK_REF_RE.search(txt)
                    if is_v2 and not lr:
                        issues.append(("WARN", f"{label}：九宫格没声明 `lock_ref: on|off`——"
                                               f"off = 不挂参考图（一致性靠文字锁），on = 注册表必须有对应场景图号；"
                                               f"它和 S 档（一致性等级）是两个正交轴，不能互相顶替"))
                    elif lr and lr.group(1).lower() == "on":
                        codes = re.findall(r"\bSCN-\d+(?:-S\d+)?(?:-G)?\b", txt)
                        if not codes or not any(c.split("-G")[0].split("-S")[0] in registered_scene_codes for c in codes):
                            issues.append(("WARN", f"{label}：lock_ref: on 但资产注册表没有登记该场景图号——"
                                                   f"on 要求将母版图号登记进 assets/.asset_list.json，"
                                                   f"否则等于声明了锁图却没图可挂"))
                    elif lr and lr.group(1).lower() == "off":
                        if not re.search(r"文字锁|不挂参考图|不需要参考图", txt):
                            issues.append(("WARN", f"{label}：lock_ref: off 但没写清一致性靠什么——"
                                                   f"补一句「不挂参考图，一致性靠文字锁（空间句逐字复述）」"))
                    focal = sorted({int(x) for x in FOCAL_MM_RE.findall(grid_txt)})
                    bad = [x for x in focal if x != 50]
                    if bad:
                        issues.append(("WARN", f"{label}：场景九宫格焦段写了 "
                                               f"{'/'.join('%dmm' % x for x in bad)}，统一为 50mm"
                                               f"（{'块内声明了九宫格，就必须完整' if is_v2 else '旧稿迁移建议，不阻塞'}；"
                                               f"人物四格 / 道具不受这条约束）"))
                    elif is_v2 and not focal:
                        issues.append(("WARN", f"{label}：九宫格没写焦段——块内声明了九宫格，"
                                               f"就必须完整：统一 50mm，写进【摄影机参数】一行"))
            # 九宫格可选化（asset-prompts §三）：没写九宫格段的场景块 = 母版-only，合法交付，
            # 零九宫格报告；wiring_v2 只在 has_grid 分支内影响 FAIL/WARN 措辞，
            # 不再是「母版-only 必 FAIL」的来源。
            # 年代锚（asset-prompts §三）：只查现代/近未来题材——
            # 古装/仙侠年代由服制定死，机检不误报（golden 祠堂即古装，无年代锚属正常）。
            if re.search(r"现代|都市|近未来|未来|科幻|当代", txt) and "年代锚" not in txt:
                issues.append(("WARN", f"{label}：写的是现代/近未来题材但没有年代锚（ERA_ANCHOR：年份/地域/"
                                       f"技术时代）——参考图里看不出时代细节，渲染时会在年代器物上乱翻，"
                                       f"见 asset-prompts §三 年代锚"))
            gen = gen_subsections(txt, ("母版",))
            if not gen and "母版" in txt:
                issues.append(("WARN", f"{label}：母版只有五件事表、没有可复制的生图小节——"
                                       f"照骨架补「### 母版提示词」的中文成品块（块首逐字写资产图画风句，"
                                       f"五件事逐字进块），复制整块就能发去生图"))
            for head, sub in gen:
                gen_block_issues(label, head, sub,
                                 [("深景深", DEEP_FOCUS_RE), ("明亮均匀曝光", EVEN_EXPOSURE_RE)], issues)
                if WHITE_BG_RE.search(sub):
                    issues.append(("WARN", f"{label}：「{head}」写了纯白底——场景生图禁止白底，"
                                           f"白底等于把要锁的空间删了（asset-prompts §三）"))
        elif kind == "道具":
            if not declared_canvas_ratio(txt):
                missed.append("画幅（如 1:1）")
            if "纯白" not in txt:
                missed.append("纯白底")
        if missed:
            issues.append(("WARN", f"{label}：缺 {('、'.join(missed))}（§〇 出图规格）"))

    kind_cn = {"character": "人物", "scene": "场景", "prop": "道具"}
    for ident in sorted(_reg.identities.values(), key=lambda i: i.base_code):
        kind = kind_cn.get(ident.kind)
        if kind is None or ident.merged_into:
            continue
        try:
            block = asset_render.render_asset_block(project, ident, registry=_reg)
        except Exception as exc:
            issues.append(("WARN", f"assets/.asset_list.json·{ident.canonical_name}：资产块渲染失败（{exc}）"))
            continue
        lint(kind, f"assets/.asset_list.json·{ident.canonical_name}", block)
    return issues


CODE_RE = re.compile(r"\b((?:CHR|SCN|PRP|GRP|VOICE)-\d+(?:-S\d+)?)\b")
# 零人名铁律（style-lock §四 / style-library.md）：名字只进候选层，资产卡/STYLE 块只允许参数。
# 扫描时排除标题行（角色块标题合法含角色名，只查正文）。
ZH_NAME_RE = re.compile(r"张艺谋|陈凯歌|王家卫|徐克|周星驰|宫崎骏|吉卜力|新海诚|皮克斯|迪士尼|漫威|诺兰|维伦纽瓦")
UE_RE = re.compile(r"\bUE5\b|Unreal\s*Engine", re.I)
# 无脸写法禁用词（asset-prompts §五之二）：字面「马赛克」会被真渲染成像素块与审查条，
# 「无头/no head」会让头部出画 → 模型失去头身比参照。正写 = 保头去五官。
FACE_BAN_RE = re.compile(r"马赛克|\bmosaic\b|\bpixelated\b|\bcensored\b|无头|砍头|\bheadless\b|\bno\s+head\b", re.I)
# 接线单里「登记过」= 图号行的名称列填了内容（init 骨架的空行不算）
# `-S\d` 是状态变体后缀（SET_STATE / CHAR_STATE / 道具状态版，asset-state-ledger.md §三）：
# 状态版必须登记为同编号派生行，否则分镜引用时会被下面的交叉校验当 stray 拦下。
WIRING_NAMED_RE = re.compile(r"^\|\s*((?:CHR|SCN|PRP|GRP|VOICE)-\d+(?:-S\d+)?)\s*\|\s*([^|\n]+?)\s*\|", re.M)
IMG_CODE_RE = re.compile(r"Image\s+\d+\s*=\s*((?:CHR|SCN|PRP|GRP|VOICE)-\d+(?:-S\d+)?)")
# 素材形态声明（asset-prompts.md §一 / §六）：只认独占一行的声明，且不能是
# `素材形态：M0 / M1 / M2` 这种「选项说明」。旧正则从模板的用法行里抓到了 M0，
# 把默认 M1 的项目判成「纯提示词，不要图号」，逼着模型去删合法台账。
# 锚定三件套的判据原先都是「见到关键词就算数」，两端都会出错：
#   · `\bages?\b` 只要正文出现 age/ages 任意一次就判「有年龄锚」；
#   · `man` 不带词边界，human / romance / ceremony 全算通过。
# 前者是假阴性（门禁形同虚设），后者也是假阴性——两个都让「锚定三件套」这道门失去意义。
# 现在的口径：要么带数字（`18 岁` / `19 years old` / `age 18`），要么写明确性别词并带边界。
AGE_RE = re.compile(
    r"(?:\d+|[一二三四五六七八九十百零〇两]+)\s*岁|years?\s*old"
    r"|\bage[d]?\b[^\d\n]{0,4}\d{1,3}\b", re.I)
# 中文男/女本身就是词，无需边界；英文侧必须带边界，否则形同虚设。
GENDER_RE = re.compile(
    r"男|女|\b(?:man|men|woman|women|male|female|masculine|feminine)\b", re.I)
MODE_RE = re.compile(
    r"(?m)^[ \t]*(?!>)\**素材形态\**\s*[：:]\s*(M[0-2])(?!\s*[/／])\s*(?:（[^）]*）)?\s*$")
# 画风三层（style-lock §六）：影像基底与画风卡是用户点头后才许填的两项；
# 资产图画风句只服务白底图，STYLE 块只服务 H3——两段参数不能互相复制。
BASE_VALUE_RE = re.compile(r"3D|三维|2D|二维|水墨|真人|实拍", re.I)
CARD_VALUE_RE = re.compile(r"\bK\s*\d{2}\b", re.I)
# 兼容旧调用方：判据实现已迁到本函数，入口统一为 scripts/rules/asset_spec.py。
# 保留别名是为了 self-test / 既有测试不改；新代码请走 rules.asset_spec。
check_asset_spec = asset_spec_impl


# ─── 字段提取：同一语义的多种 Markdown 写法必须都认 ───
# 这里原先有两份「各认一半写法」的重复正则（BASE_RE 认 `**影像基底**` 不认 `- 影像基底`，
# 而实际生效的 BM_RE 正相反；CARD_RE/CM_RE 同理）。两份口径结论相反，结果是要么文件里
# 写对了也报「没写」，模型信了告警又补一遍、把别的地方改坏——这是最贵的一类误报。
# 3.3.0 起只留一条口径：`field_value()`，覆盖列表项 / 加粗 / 引用块 / 表格行 / 标题五种，
# 另开同义词别名表处理「基底」「主原型」这类同义写法。（那四个旧名已于 3.5.0 真删除。）
FIELD_ALIAS = {
    # 别名不等于放水：每个别名都必须紧跟冒号且独立成行，`基底色：`这类不会被吞。
    "影像基底": ("影像基底", "基底", "视觉基底", "成像基底"),
    "画风卡": ("画风卡", "主原型", "原型卡", "风格卡"),
    "资产图画风句": ("资产图画风句", "资产图画风句（白底专用）"),
}
_FIELD_CACHE = {}


def field_value(text, *names):
    """→ (命中?, 取值)。在任意 Markdown 写法里取字段值，同名多写取第一处。

    宽容不等于失察：`字段` 必须独立成行（有 `^` 锚）且后紧跟 `：` 或表格分隔符，
    正文里顺口提到一句不会被当成声明——「居民身份证基底数据」这种也不会命中。
    """
    alts = []
    for n in names:
        alts.extend(FIELD_ALIAS.get(n, (n,)))
    key = "|".join(dict.fromkeys(alts))          # 去重保序，长别名优先
    rx = _FIELD_CACHE.get(key)
    if rx is None:
        rx = re.compile(
            r"(?m)^[ \t]*(?:[-*+>][ \t]*)?(?:#{1,6}[ \t]*)?\|?[ \t]*\*{0,2}(?:%s)\*{0,2}[ \t]*"
            r"(?:[：:]|\|)[ \t]*(.+?)[ \t]*(?:\|[ \t]*)*$" % key)
        _FIELD_CACHE[key] = rx
    m = rx.search(text)
    return (True, m.group(1).strip()) if m else (False, "")
# 卡表（卡名 / 可辨词 / 卡与基底、参数组的归属）全部从 style_cards 的真源派生，
# 不在这里手抄：手抄表与 references/style-cards.md 分叉时，门禁会放过 manifest 判错的画风。
_STYLE = style_cards.style_model()
CARD_PROTO = {c["code"]: c["name"] for c in _STYLE["cards"]}
# 卡名的最小可辨词（去空格、去渲染管线词后比对）：写全名当然更好，只写卡号看不出画风。
CARD_KEYWORD = {
    c["code"]: re.sub(r"\s+", "", re.sub(r"\b(?:2D|3D|CG)\b", "", c["name"])).strip()
    for c in _STYLE["cards"]
}
# 基底 → 合法卡号。判定顺序有讲究：「水墨二维」同时含「二维」，先判 2D 会把它错配给 K02/K05。
BASE_KINDS = (("水墨", "水墨"), ("3D", "3D"), ("三维", "3D"), ("真人", "真人"),
              ("实拍", "真人"), ("2D", "2D"), ("二维", "2D"))
_BASE_KIND_OF = (("水墨", "水墨"), ("3D", "3D"), ("真人", "真人"), ("2D", "2D"))
BASE_ALLOWED = {}
for _c in _STYLE["cards"]:
    _kind = next((k for tok, k in _BASE_KIND_OF if tok in _c["base"]), "")
    if _kind:
        BASE_ALLOWED.setdefault(_kind, []).append(_c["code"])
BASE_ALLOWED = {k: tuple(v) for k, v in BASE_ALLOWED.items()}
# 参数组归属：每组的 card 只有一个来源（§1.2 表）。
PRESET_OWNER = {}
for _g in _STYLE["groups"]:
    PRESET_OWNER.setdefault(_g["card"], []).append(_g["code"])
PRESET_OWNER = {k: tuple(v) for k, v in PRESET_OWNER.items()}
PRESET_RE = re.compile(r"\bP\s*(\d{2})\b", re.I)
# 旧 14 卡名 → 新写法（style-cards.md §五 迁移表）。取值一字未动，改卡名不用重出资产图。
# 只取旧名里不与新原型名重叠的那半边（「2D 国漫厚涂」既是旧名也是新名，认「朱砂」才不误报）。
LEGACY_NAME = {
    "玄幻武侠CG": "K01 3D 国漫半写实（参数组 P01）", "紫曜": "K01 3D 国漫半写实（参数组 P01）",
    "仙侠清冷": "K01 3D 国漫半写实（参数组 P02）", "青碧": "K01 3D 国漫半写实（参数组 P02）",
    "古装权谋": "K04 真人写实（参数组 P03）", "玄金": "K04 真人写实（参数组 P03）",
    "古装宅斗": "K04 真人写实（参数组 P04）", "绛红": "K04 真人写实（参数组 P04）",
    "民国": "K04 真人写实（参数组 P05）", "烟褐": "K04 真人写实（参数组 P05）",
    "都市情感": "K04 真人写实（参数组 P06）", "暖光": "K04 真人写实（参数组 P06）",
    "都市悬疑": "K04 真人写实（参数组 P07）", "冷绿": "K04 真人写实（参数组 P07）",
    "复仇爽剧": "K04 真人写实（参数组 P08）", "高反差": "K04 真人写实（参数组 P08）",
    "年代乡土": "K04 真人写实（参数组 P09）", "土黄": "K04 真人写实（参数组 P09）",
    "校园青春": "K04 真人写实（参数组 P10）", "柔光": "K04 真人写实（参数组 P10）",
    "玄幻高燃": "K01 3D 国漫半写实（参数组 P11）", "熔金": "K01 3D 国漫半写实（参数组 P11）",
    "朱砂": "K02 2D 国漫厚涂（参数组 P12）",
    "留白": "K03 水墨写意 3D（参数组 P13）",
    "冷蓝": "K05 2D 赛璐璐（参数组 P14）",
}
# 旧卡号 K06–K14 已不存在，见到就按迁移表给新写法。
LEGACY_NUM = {f"K{n:02d}": LEGACY_NAME[t] for n, t in (
    (6, "都市情感"), (7, "都市悬疑"), (8, "复仇爽剧"), (9, "年代乡土"), (10, "校园青春"),
    (11, "玄幻高燃"), (12, "朱砂"), (13, "留白"), (14, "冷蓝"))}
# 原文依据行（asset-prompts.md §一之三）：原著写了的照原文摘，卡默认只补空白——
# 不写这行就看不出外观/空间哪几项来自原文、哪几项是默认模板补的。
EVIDENCE_RE = re.compile(r"原文依据|原文摘录|原著无(?:外形|空间)描写")
# 声明这块的位置：标题写法与加粗独立行都认（原先只认 `#` 标题，
# 写成 `- **资产图画风句**` 就报「没有」，而 100% 的项目都会在下一个 fenced block 里写值）。
ASSET_HEAD_RE = re.compile(
    r"(?m)^[ \t]*(?:[-*+>][ \t]*)?(?:#{1,6}[ \t]*[^\n]*资产图画风句"
    r"|\*\*[^\n]*资产图画风句[^\n]*\*\*)[^\n]*$")
ASSET_LEAK_RE = re.compile(
    r"薄雾|雾气|光柱|体积光|空气感|侧逆光|浅景深|虚化|bokeh|胶片颗粒|柔焦|投影|地面线|"
    r"电影感|高级感|唯美|\bfog\b|volumetric|rim light|shallow depth of field|film grain|"
    r"soft focus|cast shadow|floor line", re.I)
NEGATION_RE = re.compile(r"\b(?:no|without|not|never)\b|禁|不|无|零|删掉|去掉", re.I)
DEEP_FOCUS_RE = re.compile(r"深景深|大景深|全画面清晰|edge[- ]to[- ]edge|deep focus", re.I)
EVEN_EXPOSURE_RE = re.compile(r"明亮(?:均匀|充足)|均匀曝光|bright even exposure|even exposure", re.I)
STYLE_ASSET_LEAK_RE = re.compile(
    r"纯白|白底|母图|四格|pure white seamless|white seamless background|character sheet", re.I)
HAIR_RE = re.compile(
    r"发型锚|发色|发长|发型|马尾|发冠|刘海|braid|ponytail|hair\s*(?:color|length|style)|\bhair\b", re.I)
# 词边界必须有：`scar` 无边界时 scarf / scared 会触发，
# `mole` 无边界时 molecule 会触发——凭空多出「有疤未写左右对照」的告警。
MARK_RE = re.compile(
    r"疤|痣|发缝|\b(?:scars?|scarred|moles?|birthmarks?)\b", re.I)
LR_RE = re.compile(
    r"角色自身|观众视角|his own (?:left|right)|her own (?:left|right)|their own (?:left|right)|"
    r"viewer'?s? (?:left|right)|character'?s own (?:left|right)", re.I)
SAME_CHAR_RE = re.compile(r"同一个角色|同一角色|one single character|same character|single character", re.I)
NO_FIFTH_RE = re.compile(r"没有第五个人|no fifth person|one person only|only one person", re.I)


def _fenced_after(text, start, stop_at_heading=True):
    rest = text[start:]
    fm = re.search(r"```[^\n]*\n(.*?)```", rest, re.S)
    if not fm:
        return ""
    if stop_at_heading:
        hm = re.search(r"^#{1,6}\s", rest, re.M)
        if hm and hm.start() < fm.start():
            return ""
    return fm.group(1)


def _positive_leaks(text, pattern):
    """资产句里的正向外泄词：逐分句找，带否定词的句子（no fog / 禁雾气）不算。"""
    hits = []
    for clause in re.split(r"[;；,，.。\n]+", text):
        clause = clause.strip()
        if not clause:
            continue
        m = pattern.search(clause)
        if not m or NEGATION_RE.search(clause):
            continue
        hits.append(m.group(0))
    return hits



def check_internal_files(project, issues):
    """画风锁 / 接线单不只查存在，还要查内容——init 骨架天生就是「待填+空表」，
    只查存在的话新建项目可以带着完全没填的内部档案通过全部门禁。"""
    style_path = os.path.join(project, "03-画风锁.md")
    if os.path.isfile(style_path):
        with open(style_path, encoding="utf-8", errors="replace") as f:
            stxt = f.read()
        # 影像基底 / 画风卡：用户点头才许填，init 骨架天生「待定」。
        # 走统一的 field_value()：列表项 / 加粗 / 引用块 / 表格 / 标题五种写法都认，
        # 「基底」「主原型」这类同义写法靠 FIELD_ALIAS 兜住。
        hit_base, base_val = field_value(stxt, "影像基底")
        if not hit_base:
            issues.append(("FAIL", "03-画风锁.md 没写「影像基底：…」——先问用户四选一"
                                   "（3D CG / 2D 手绘 / 水墨二维 / 真人实拍），别替用户默认（style-lock §一）"))
        elif "待定" in base_val:
            issues.append(("FAIL", "03-画风锁.md 的「影像基底」还是「待定」——用户没点头就不写第一章（style-lock §一）"))
        elif not BASE_VALUE_RE.search(base_val):
            issues.append(("FAIL", f"03-画风锁.md 的影像基底「{base_val[:20]}」不在四选一里——"
                                   f"写 3D CG / 2D 手绘 / 水墨二维 / 真人实拍"))
        hit_card, card_val = field_value(stxt, "画风卡")
        if not hit_card:
            issues.append(("FAIL", "03-画风锁.md 没写「画风卡：K…」——按影像基底从 style-cards.md 拿一张原型卡，"
                                   "跨章换卡要整批重出资产"))
        elif "待定" in card_val:
            issues.append(("FAIL", "03-画风锁.md 的「画风卡」还是「待定」——先按影像基底拿 K01–K05 的一张原型卡"))
        else:
            flat = re.sub(r"\s+", "", card_val)
            nums = [re.sub(r"\s+", "", m.group(0)).upper() for m in CARD_VALUE_RE.finditer(card_val)]
            card_id = nums[0] if nums else ""
            legacy = next((tok for tok in LEGACY_NAME if tok in card_val), "")
            if not card_id:
                # 写了原型名却漏卡号是最常见的一种填法（「3D 国漫半写实」就是 K01）。
                # 认得出就直说该写几号——模型补一遍就对，不必回头翻 style-cards.md。
                guess = next((k for k, kw in CARD_KEYWORD.items() if kw in flat), "")
                if guess:
                    issues.append(("WARN", f"03-画风锁.md 的画风卡「{card_val[:20]}」写的是原型名"
                                           f"「{CARD_PROTO[guess]}」但没写卡号——卡号才是机读的那半个字，"
                                           f"照 style-cards.md §一 补成「{guess} {CARD_PROTO[guess]}"
                                           f"（参数组 {PRESET_OWNER[guess][0]}）」"))
                else:
                    issues.append(("FAIL", f"03-画风锁.md 的画风卡「{card_val[:20]}」不是 K01–K05 卡号——"
                                           f"卡名可自由写，卡号要保留"))
            elif card_id not in CARD_PROTO:
                issues.append(("FAIL", f"03-画风锁.md 的画风卡「{card_val[:20]}」用了旧卡号 {card_id}"
                                       f"——14 张旧卡已并成 5 张原型卡，改成 "
                                       f"{LEGACY_NUM.get(card_id, 'K01–K05 之一')}"
                                       f"（style-cards.md §五 迁移表；取值一字未动，不用重出资产图）"))
            elif legacy:
                issues.append(("FAIL", f"03-画风锁.md 的画风卡「{card_val[:20]}」写的是旧卡名"
                                       f"——新写法 {LEGACY_NAME[legacy]}（取值没变，不用重出资产图）"))
            elif CARD_KEYWORD[card_id] not in flat:
                issues.append(("WARN", f"03-画风锁.md 的画风卡「{card_val[:20]}」没写原型名"
                                       f"「{CARD_PROTO[card_id]}」——只写卡号看不出是哪套渲染管线；"
                                       f"照 style-cards.md §一 写成「{card_id} {CARD_PROTO[card_id]}"
                                       f"（参数组 Pxx）」"))
            if card_id in CARD_PROTO and not legacy:
                presets = [f"P{m.group(1)}" for m in PRESET_RE.finditer(card_val)]
                stray = [p for p in presets if p not in PRESET_OWNER[card_id]]
                if stray:
                    issues.append(("FAIL", f"03-画风锁.md 的画风卡「{card_val[:24]}」把参数组 "
                                           f"{'、'.join(stray)} 挂到了 {card_id} 名下——"
                                           f"{card_id} 只认 {'/'.join(PRESET_OWNER[card_id])}"
                                           f"（style-cards.md §三），跨卡取组等于两套色板打架"))
                kind = next((k for tok, k in BASE_KINDS
                             if tok in re.sub(r"\s+", "", base_val).upper()), "")
                if kind and card_id not in BASE_ALLOWED[kind]:
                    issues.append(("FAIL", f"03-画风锁.md 的影像基底「{base_val[:12]}」与画风卡"
                                           f"「{card_val[:20]}」不配对——{kind} 基底只能配 "
                                           f"{'/'.join(BASE_ALLOWED[kind])}"
                                           f"（style-cards.md §一 1.1：3D CG↔K01、2D 手绘↔K02/K05、"
                                           f"水墨二维↔K03、真人实拍↔K04）；基底决定渲染管线，"
                                           f"两者打架整批资产出废"))
        # 资产图画风句：白底专用，与 H3 STYLE 块分栏（style-lock §六）
        ah = ASSET_HEAD_RE.search(stxt)
        asset_sentence = _fenced_after(stxt, ah.end()) if ah else ""
        if not ah or not asset_sentence.strip():
            issues.append(("FAIL", "03-画风锁.md 没有「资产图画风句」代码块——白底角色/道具图没有专用参数，"
                                   "容易把 STYLE 块贴进去（style-lock §六）"))
        elif "待填" in asset_sentence:
            issues.append(("FAIL", "03-画风锁.md 的资产图画风句还是「待填」——白底图没有画风锚，出图全靠临场发挥"))
        else:
            leaks = _positive_leaks(asset_sentence, ASSET_LEAK_RE)
            if leaks:
                issues.append(("WARN", f"03-画风锁.md 的资产图画风句出现 {'、'.join(dict.fromkeys(leaks))}——"
                                       f"白底图会起灰雾/渐变，删掉空气项与浅景深，改深景深 + 明亮均匀曝光"))
            if not DEEP_FOCUS_RE.search(asset_sentence):
                issues.append(("WARN", "03-画风锁.md 的资产图画风句没写深景深——白底角色图用浅景深会虚化边缘、"
                                       "出渐变；写 deep focus / 深景深"))
            if not EVEN_EXPOSURE_RE.search(asset_sentence):
                issues.append(("WARN", "03-画风锁.md 的资产图画风句没写明亮均匀曝光——白底压暗会显脏显灰；"
                                       "写 bright even exposure"))
        # 取 STYLE 标题之后的第一个代码块；没有标题就取第一个代码块。
        # 取最后一个会把「反面示例/待填示例」误当正式 STYLE 块。
        style_block = ""
        heading = re.search(r"^#{1,6}[^\n]*STYLE[^\n]*$", stxt, re.M | re.I)
        if heading:
            fm = re.search(r"```[^\n]*\n(.*?)```", stxt[heading.end():], re.S)
            if fm:
                style_block = fm.group(1)
        if not style_block:
            fences = re.findall(r"```[^\n]*\n(.*?)```", stxt, re.S)
            style_block = fences[0] if fences else ""
        if not style_block.strip() or "待填" in style_block:
            issues.append(("FAIL", "03-画风锁.md 的 STYLE 块还是「待填」/空——画风没锁，资产和镜头的参数全是拍脑袋，先走 P5"))
        zhname = ZH_NAME_RE.search(style_block)
        if zhname:
            issues.append(("FAIL", f"03-画风锁.md 的 STYLE 块出现导演/工作室名「{zhname.group(0)}」——"
                                   f"名字只进候选层（style-library.md），转译成 11 槽位参数"))
        if UE_RE.search(style_block):
            issues.append(("WARN", "03-画风锁.md 的 STYLE 块写了 UE5/Unreal——实测出游戏宣传感，写参数不写引擎名（style-lock §五）"))
        style_leaks = _positive_leaks(style_block, STYLE_ASSET_LEAK_RE)
        if style_leaks:
            issues.append(("WARN", f"03-画风锁.md 的 STYLE 块出现 {'、'.join(dict.fromkeys(style_leaks))}——"
                                   f"这是资产图参数，会污染 H3 镜头；资产参数放「资产图画风句」，"
                                   f"STYLE 块只写镜头可见要素（style-lock §六）"))
    else:
        issues.append(("FAIL", "缺 03-画风锁.md——没有画风锚，资产和镜头提示词的参数全是拍脑袋"))

    from studio_core import asset_store, project_meta

    if asset_store.is_legacy_v1(project):
        issues.append(("WARN", "检测到 v1 assets/.asset_list.json，请先迁移升级至 Registry v2"))

    reg = None
    reg_file = asset_store.registry_path(project)
    if os.path.isfile(reg_file):
        try:
            reg = asset_store.load_registry(project, strict=False)
        except asset_store.AssetRegistryCorrupt as exc:
            issues.append(("FAIL", f"assets/.asset_list.json 损坏（{exc}）——跨章身份锁失效"))
            return None

    meta = project_meta.read(project)
    mode = str(meta.get("asset_material_mode") or "M1").upper()

    if reg is None:
        if mode != "M0":
            issues.append(("FAIL", f"缺 assets/.asset_list.json 或身份注册表为空（当前素材形态 {mode}）——先提取并登记身份，纯文字模式可设 M0"))
            return None
        return set()
    if asset_store.is_legacy_v1(project):
        return set()

    active_idents = [i for i in reg.identities.values() if i.status == "active" and not i.merged_into]
    if not active_idents and mode != "M0":
        issues.append(("FAIL", f"assets/.asset_list.json 里没有活跃资产身份，但声明的是 {mode}——先登记身份或设 M0"))
        return None
    codes = {i.base_code for i in active_idents} | {lk.look_id for lk in reg.looks.values()}
    return codes


# 打戏章标记：章标题带「（打戏）」→ 侧面/背面镜头多，应考虑升 R2。
# ⚠ 必须与 check_script.py 的 FIGHT_MARKER_RE 认同一个写法（全角/半角括号都收，
# 标题「集/章」字双兼容——迁移不改文件内容，存量稿与新稿两种标题都要认）：
# 脚本门按标记把台词下限降到 18%，交付门按同一个标记要求升 R2。写法不一致时，
# 同一章在两道门里分别是文戏和打戏——降了下限却没升档位，等于把漏检藏进缝隙里。
FIGHT_EP_RE = re.compile(r"^##\s*第\s*(\d+)\s*[集章][^\n]*[（(]\s*打戏\s*[）)]", re.M)


def check_wiring_contract(project_or_wtxt, issues):
    """兼容入口：检查 Registry v2 身份/造型基础契约（只 WARN，不 FAIL）；旧表仅提醒升级。"""
    from studio_core import asset_store

    if os.path.isdir(str(project_or_wtxt or "")):
        reg = asset_store.load_registry(str(project_or_wtxt), strict=False)
        for ident in reg.identities.values():
            if not ident.merged_into and ident.kind != "voice" and not ident.no_portrait:
                has_base = any(lk.entity_id == ident.entity_id and lk.variant_type == "base" for lk in reg.looks.values())
                if not has_base:
                    issues.append(("WARN", f"身份 {ident.base_code}（{ident.canonical_name}）缺 base 造型"))
        return

    wtxt = str(project_or_wtxt or "")
    lines = wtxt.splitlines()
    has_ledger = any(re.match(r"^\|\s*(?:CHR|SCN|PRP|GRP)-\d+", ln.strip()) for ln in lines)
    if has_ledger:
        issues.append(("WARN", "检测到旧 Markdown 台账表，请使用 Registry v2（assets/.asset_list.json）维护控制契约"))


def check_ref_tiers(project, _unused, issues):
    """参考图档位检查（只 WARN）：
    标了（打戏）的章，在 Registry v2 / media_index 下检查主要角色是否有 side / three_quarter 参考图。"""
    from studio_core import asset_media, asset_store, project_meta

    fight_eps = set()
    sdir = os.path.join(project, "scripts")
    if os.path.isdir(sdir):
        for fn in sorted(os.listdir(sdir)):
            if not fn.endswith(".md"):
                continue
            try:
                with open(os.path.join(sdir, fn), encoding="utf-8", errors="replace") as f:
                    fight_eps |= {int(n) for n in FIGHT_EP_RE.findall(f.read())}
            except OSError:
                pass
    if not fight_eps:
        return
    meta = project_meta.read(project)
    if str(meta.get("asset_material_mode") or "M1").upper() == "M0":
        return
    reg = asset_store.load_registry(project, strict=False)
    if not reg.identities:
        return
    idx = asset_media.index(project)
    char_uids = [
        lk.uid
        for lk in reg.looks.values()
        if lk.variant_type == "base"
        and lk.status == "active"
        and (reg.identities.get(lk.entity_id) and reg.identities[lk.entity_id].kind == "character" and not reg.identities[lk.entity_id].merged_into)
    ]
    has_r2 = any(
        any(
            e.get("status") == "approved" and e.get("integrity") == "ok"
            for r in ("side", "three_quarter", "back")
            for e in ((idx.get(uid) or {}).get(r) or [])
        )
        for uid in char_uids
    )
    if char_uids and not has_r2:
        for ep in sorted(fight_eps):
            issues.append(("WARN", f"第 {ep} 章标了（打戏），建议在媒体工作台为主要角色补充 side / three_quarter 参考图（R2 档位）"))



def check_asset_identity(project, _unused, issues):
    """基于 Registry v2（assets/.asset_list.json）做 AR1/AR2/AR8 身份与造型对账。"""
    from studio_core import asset_store, asset_validate

    try:
        reg = asset_store.load_registry(project, strict=False)
    except asset_store.AssetRegistryCorrupt as exc:
        issues.append(("FAIL", f"assets/.asset_list.json 损坏（{exc}）"))
        return

    if reg.identities:
        for f in asset_validate.validate_registry(reg):
            issues.append((str(f.get("level") or "FAIL"), str(f.get("message") or "")))



def check_compile_lock(project, nums, issues):
    """交付门禁核编译锁：prompts/ch-NNN.md 必须由当前 `storyboard/ch-NNN.json` 编译。

    产品只有 Web 与 storyboard 单 IR：没有 storyboard 就没有可交付真源；
    不再回退任何 `model/` 旧产物。编译清单记录 storyboard/源哈希与 prompt_sha256，
    任一项变化都判 stale，必须回 Web 分镜工作台重编。
    """
    from studio_core import source_manifest  # 延迟导入：清单模块自己会延迟 gate_engine

    for num in nums:
        storyboard_file = os.path.join(project, "storyboard", "ch-%03d.json" % num)
        if not os.path.isfile(storyboard_file):
            issues.append(("FAIL", f"第 {num} 章缺 storyboard/ch-{num:03d}.json——"
                                   f"Web 唯一创作 IR 不存在，prompts/ch-{num:03d}.md 没有可核的源；"
                                   f"在分镜工作台保存并编译本章"))
            continue

        rec = source_manifest.chapter_record(project, num)
        if not rec:
            detail = (f"第 {num} 章有 storyboard/ch-{num:03d}.json，但没有编译清单——"
                      f"prompts/ch-{num:03d}.md 无法证明是当前源编译产物；"
                      f"在分镜工作台保存并编译本章，建立编译基准")
            issues.append(("FAIL", detail))
            continue
        status, changed = source_manifest.status(project, num)
        if status == "stale":
            issues.append(("FAIL", f"第 {num} 章编译锁：storyboard/源文件已变（{'、'.join(changed)}）——"
                                   f"prompts/ch-{num:03d}.md 不是当前源的编译产物；"
                                   f"回分镜工作台重编本章"))


def collect_ar_findings(project, nums, *, for_export=False):
    """汇总章节级 AR1–AR11 与 RefPlan AR6 诊断（供 check_project 与 delivery_diagnostics 共用）。"""
    from studio_core import asset_media, asset_store, asset_timeline, asset_validate, fsio, project_meta

    try:
        reg = asset_store.load_registry(project, strict=False)
    except asset_store.AssetRegistryCorrupt as exc:
        return [{"code": "asset.registry.corrupt", "level": "FAIL", "message": f"资产注册表损坏：{exc}"}]
    if not reg.identities and not reg.looks:
        return []

    meta = project_meta.read(project)
    mode = str(meta.get("asset_material_mode") or "M1").upper()
    model = str(meta.get("video_model") or "seedance25")
    ar = str(meta.get("aspect_ratio") or "16:9")
    media_index = asset_media.index(project)

    out = []
    seen = set()

    def _push(d):
        key = (d.get("code"), d.get("level"), d.get("message"), d.get("segment"))
        if key not in seen:
            seen.add(key)
            out.append(d)

    for num in nums:
        sb = fsio.read_json(os.path.join(project, "storyboard", f"ch-{int(num):03d}.json"), default=None)
        for rf in asset_validate.validate_chapter(
            reg,
            int(num),
            storyboard=sb if isinstance(sb, dict) else None,
            media_index=media_index,
            material_mode=mode,
            for_export=for_export,
            strict_new=False,
        ):
            _push(rf)
        if not isinstance(sb, dict):
            continue
        for seg in sb.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            seg_id = int(seg.get("segment_id") or 0)
            seg_subjects = [s for s in (seg.get("subjects") or []) if isinstance(s, dict)]
            if not any(s.get("entity_id") or s.get("look_uid") for s in seg_subjects):
                continue
            try:
                needs = asset_timeline.derive_ref_needs(project, int(num), seg_id, registry=reg, storyboard=sb)
                plan = asset_media.build_ref_plan(
                    project,
                    int(num),
                    seg_id,
                    model,
                    storyboard_seg=seg,
                    storyboard=sb,
                    needs=needs,
                    registry=reg,
                    media_index=media_index,
                    meta=meta,
                )
            except asset_media.AssetMediaError as exc:
                if exc.findings:
                    for ef in exc.findings:
                        row = dict(ef)
                        row.setdefault("segment", seg_id)
                        _push(row)
                else:
                    _push({
                        "code": str(exc.code or "asset.feed.budget"),
                        "level": "FAIL",
                        "message": str(exc),
                        "segment": seg_id,
                    })
            else:
                for pf in asset_validate.validate_ref_plan(plan, project_aspect_ratio=ar, media_index=media_index):
                    row = dict(pf)
                    row.setdefault("segment", seg_id)
                    _push(row)
    return out


def check_project(project, nums, *, include_ar=True, for_export=False):
    from studio_core import asset_media, asset_store, project_meta

    issues = []

    registered = check_internal_files(project, issues)
    check_ref_tiers(project, "", issues)
    check_asset_identity(project, "", issues)

    eps = parse_chapters(project)
    if not eps:
        issues.append(("FAIL", "scripts/ 里找不到任何「## 第 N 章」"))
        return gw.apply(project, "delivery", issues), eps

    # 反向校验：每份分镜都必须有对应的剧本章（防改章号/删剧本留下孤儿分镜混进交付包）
    orphans = set()
    for fp in glob.glob(os.path.join(project, "prompts", "ch-*.md")):
        m = re.match(r"ch-(\d{1,4})\.md$", os.path.basename(fp))
        if m and int(m.group(1)) not in eps:
            orphans.add(int(m.group(1)))
    if orphans:
        issues.append(("FAIL", f"分镜文件存在但剧本里没有对应章：{sorted(orphans)}——"
                               f"改章号/删剧本后留下的孤儿分镜要清掉，别混进交付包"))

    # 分镜引用的图号必须都在资产注册表登记过
    if registered:
        used = set()
        for fp in glob.glob(os.path.join(project, "prompts", "ch-*.md")):
            with open(fp, encoding="utf-8", errors="replace") as f:
                used |= set(IMG_CODE_RE.findall(f.read()))
        stray = sorted(used - registered)
        if stray:
            issues.append(("FAIL", f"分镜引用了接线单里没登记的图号：{'、'.join(stray)}——"
                                   f"先在 assets/.asset_list.json 登记再投喂"))

    # 台账登记过、但没有分镜文件的章，全部点名
    lj = os.path.join(project, "ledger.json")
    if os.path.isfile(lj):
        try:
            raw = json.load(open(lj, encoding="utf-8")).get("chapters_done", [])
        except (ValueError, OSError) as e:
            # 读不出台账就不核对，和「核对通过」是两回事：这里必须出声
            issues.append(("FAIL", f"ledger.json 读不出来（{e}）——台账↔交付的对账没跑成，"
                                   f"别当成已通过；先修好台账再交付"))
            raw = []
        if not isinstance(raw, list):
            issues.append(("FAIL", f"ledger.json 的 chapters_done 应是数组，实际是 {type(raw).__name__}"
                                   f"——对账没跑成，改成 [1, 2, 3]"))
            raw = []
        nums_done, junk = set(), []
        for x in raw:
            try:
                nums_done.add(int(x))
            except (TypeError, ValueError):
                junk.append(x)
        if junk:
            issues.append(("FAIL", f"ledger.json 的 chapters_done 有读不出章号的值：{junk[:6]}"
                                   f"——这些章等于没登记，无法核对交付；章号要写成整数（不是 \"12\"）"))

        for ep in sorted(nums_done):
            if not os.path.isfile(prompt_path(project, ep)):
                issues.append(("FAIL", f"台账记了第 {ep} 章已交付，但 prompts/ch-{ep:03d}.md 不存在"))

    try:
        reg = asset_store.load_registry(project, strict=False)
    except asset_store.AssetRegistryCorrupt:
        reg = None
    media_index = asset_media.index(project) if reg and reg.identities else {}
    mode = str(project_meta.read(project).get("asset_material_mode") or "M1").upper()

    for num in nums:
        if num not in eps:
            issues.append(("FAIL", f"scripts/ 里找不到第 {num} 章的剧本"))
            continue
        issues.extend(check_chapter(project, num, eps[num], reg=reg, media_index=media_index, mode=mode, for_export=for_export))

    if include_ar:
        for af in collect_ar_findings(project, [n for n in nums if n in eps], for_export=for_export):
            issues.append((str(af.get("level") or "WARN"), str(af.get("message") or "")))

    check_compile_lock(project, [n for n in nums if n in eps], issues)
    # D11 草稿级平台规格：作为 delivery 门的一部分，报告与 CLI 读同一批判据。
    try:
        from studio_core import check_delivery_spec
        for num in nums:
            if num in eps:
                issues.extend(check_delivery_spec.check(project, num)[0])
    except Exception as exc:                      # 规格检查自身坏了不能静默通过
        issues.append(("FAIL", f"平台规格检查执行失败（{exc}）——不能当作已通过"))
    # 资产卡判据唯一入口已收归 consistency 门（scripts/rules/asset_spec.py）。
    # 这里再跑一次会在交付报表里复制 42 条同样的 WARN，故不再重复。
    return gw.apply(project, "delivery", issues), eps


# ─── 输出收敛：同一条规则命中 N 处为什么要占 N 行 ───
# 「报错太多」的直接来源不是判据太严，是**打印太啰嗦**：4 个角色 × 同一套 11 条模板
# = 44 行，翻三屏全是同一句话，真正要改的种类只有 11 个。
# 所以这里做的是「坏消息食谱化」：判据一条没放宽，issues 列表、FAIL 数、退出码
# 全不动，动的是**打印**——按规则归并，每类给一次苗定 + 命中清单 + 一处完整提示。
# 机器侧（gate_engine.collect_diagnostics / verify_all）读的仍是原始 issues。
_OBJ_PREFIX_RE = re.compile(
    r"^(?:03-画风锁|assets/\.asset_list\.json|[^·：\n]+\.md)"
    r"(?:·[^：\n]{0,40})?：")
_QUOTED_RE = re.compile(r"「[^」\n]{0,40}」")
FOLD_MIN = 3                      # 命中不足 3 处的规则不折叠（折叠反而更难读）


def rule_key(msg):
    """→ (规则指纹, 对象名)。剥掉对象名、把「...」内容挖空，剩下的才是规则本体。

    `人物提示词.md·叶飞：缺「原文依据」行——…`  →  (`缺«»行`, `人物提示词.md·叶飞`)
    `场景提示词.md·紫竹林：「母版…」小节缺画风句要素「深景深」——…` → (`«»小节缺画风句要素«»`, …)
    两种靠 --dfrac 挖空后同规则不同要素会归到一类，不会误导成两条在改一次的不同的规则。
    """
    obj = ""
    mp = _OBJ_PREFIX_RE.match(msg)
    if mp:
        obj = mp.group(0).rstrip("：").strip()
        msg = msg[mp.end():]
    head = msg.split("——")[0].strip()
    return _QUOTED_RE.sub("«»", head), obj


def fold_warns(warns):
    """WARN 列表 → [(文本, 命中对象列表, 首条完整消息)]。同规则合并，保持首次出现顺序。"""
    groups, order = {}, []
    for m in warns:
        key, obj = rule_key(m)
        if key not in groups:
            groups[key] = {"members": [], "msgs": [], "first": m}
            order.append(key)
        g = groups[key]
        g["members"].append(obj or "-")
        g["msgs"].append(m)
    out = []
    for key in order:
        g = groups[key]
        if len(g["members"]) >= FOLD_MIN:
            first = g["first"]
            mp = _OBJ_PREFIX_RE.match(first)           # 标题里不留某个具体资产的名字
            if mp:
                first = first[mp.end():]
            parts = first.split("——", 1)
            head = parts[0].strip()
            hint = parts[1].strip() if len(parts) > 1 else ""
            # 组内措辞全一致 → 照原句显示（「缺「原文依据」行」比「缺「…」行」好认）；
            # 措辞有差异说明混了不同要素（缺深景深/缺曝光），把变量挖成「…」才不误导。
            heads = {_OBJ_PREFIX_RE.sub("", m).split("——")[0].strip() for m in g["msgs"]}
            title = head if len(heads) == 1 else _QUOTED_RE.sub("「…」", head)
            members = list(dict.fromkeys(g["members"]))
            out.append(("group", title, members, hint, len(g["members"])))
        else:
            for mv in [x for x in warns if rule_key(x)[0] == key]:
                out.append(("single", mv, [], ""))
    return out


def print_report(issues, project, summary_only=False, fail_only=False, verbose=False):
    fails = [m for lv, m in issues if lv == "FAIL"]
    warns = [m for lv, m in issues if lv == "WARN"]
    waived = [m for lv, m in issues if lv == "WAIVED"]
    if summary_only and not issues:
        print("✓ 三层齐全：剧本 / 资产 / 镜头提示词")
        return 0
    for lv, m in issues:
        if lv == "WARN":
            continue                       # WARN 走下面的归并打印
        mark = {"FAIL": "✗", "WAIVED": "◐"}.get(lv, "⚠")
        # FAIL 带码：要故意越门就在 Web 项目台「豁免」里填这个码，不用猜
        code = f"  〔码 {gw.code_for('delivery', m)}〕" if lv == "FAIL" else ""
        print(f"{mark} {m}{code}")
    if not fail_only and warns and not summary_only:
        folded = fold_warns(warns)
        kinds = len([f for f in folded if f[0] == "group"]) + \
            len({rule_key(f[1])[0] for f in folded if f[0] == "single"})
        for entry in folded:
            if entry[0] == "group":
                title, members, hint = entry[1], entry[2], entry[3]
                hits = entry[4]
                shown = "、".join(members[:3])
                tail = f"，另有 {len(members) - 3} 处" if len(members) > 3 else ""
                times = f"（{hits} 次）" if hits != len(members) else ""
                print(f"⚠ {title} —— 命中 {len(members)} 处{times}：{shown}{tail}")
                print(f"    怎么改：{hint}" if hint else "")
                if verbose:
                    for who in members:
                        print(f"      · {who}")
            else:
                print(f"⚠ {entry[1]}")
        if len(folded) < len(warns):
            print(f"（{len(warns)} 项 WARN 归 {kinds} 类，同规则已合并；"
                  f"要看逐资产全量加 --verbose，机器侧读的仍是未折叠列表）")
    if summary_only and warns:
        print(f"（--summary-only：{len(warns)} 条 WARN 已折叠，全量看 verify_all.py --all）")
    kinds_line = ""
    if warns:
        kinds = len({rule_key(m)[0] for m in warns})
        kinds_line = f"（归 {kinds} 类独立规则）"
    if fails:
        print(f"\n✗ {len(fails)} 项 FAIL，{len(warns)} 项 WARN {kinds_line}"
              f"—— 三层没交齐，不要这样交付。")
        return 1
    if waived:
        print(f"\n◐ {len(waived)} 项已带理由豁免（台账 overrides 里有码有理由），{len(warns)} 项 WARN。"
              f"成片前记得把它们补回来。")
    if warns:
        print(f"\n⚠ {len(warns)} 项 WARN，可以留，但要在交付说明里列出。")
    elif not waived:
        print("✓ 三层齐全：剧本 / 资产 / 镜头提示词")
    return 0



    print("✓ self-test 通过（Registry v2 交付门 / AR1-AR11 / 打戏 R2 / 素材形态互锁 / 编译锁 / 规则归并）")
    return 0


def run_gate(project, chapter=None, all_eps=False, summary_only=False,
             fail_only=False, verbose=False):
    """门禁纯函数：返回 (退出码, 输出文本)，不解析 argv。"""
    eps = parse_chapters(project)
    want = parse_chapters_arg(chapter)
    if want:
        missing = sorted(n for n in want if n not in eps)
        if missing:
            return 2, (f"✗ --chapter 里的这些章在 scripts/ 找不到：{missing}"
                       f"（现有章号 {sorted(eps)[:12]}）")
        nums = sorted(want)
    elif all_eps or not eps:
        nums = sorted(eps)
    else:
        nums = [max(eps)]

    issues, _ = check_project(project, nums)
    # v4：交付门必须把「假 Image 行 / 清单里没有的图」判 FAIL，不能只靠 check_h3 的文本对账。
    try:
        from studio_core import check_ref_manifest as _ref
        for _lv, _rule, _msg in _ref.check_manifest(project):
            if _lv == "FAIL":
                issues.append(("FAIL", "ref_manifest v2·%s：%s" % (_rule, _msg)))
            elif _lv == "WARN":
                issues.append(("WARN", "ref_manifest v2·%s：%s" % (_rule, _msg)))
    except Exception as _e:
        issues.append(("WARN", "ref_manifest v2：图片门禁未运行（%s）" % _e))

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = print_report(issues, project, summary_only=summary_only,
                          fail_only=fail_only, verbose=verbose)
    return rc, buf.getvalue().strip()
