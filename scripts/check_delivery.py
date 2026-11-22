# AI生成
#!/usr/bin/env python3
"""check_delivery.py — 三层交付门禁（剧本 / 资产提示词 / 镜头提示词）

跑一遍，确认「这一集该有的东西都在」。缺资产、缺分镜直接 FAIL。
这是补 SKILL.md 的漏洞：只交剧本 = 半成品。

检查项：
  硬性（FAIL）：剧本集存在 · prompts/ep-NNN.md 存在且有 [Shot 1] · 03-画风锁.md 存在
                · 04-素材接线单.md 存在 · 主要说话人有角色卡 · 场景有母版
                · 台账 episodes_done 里每集都有 prompts 文件
                · 剧本台词零丢失（每句都要出现在分镜 <d> 里；拆句在保真清单标 mode=split 豁免）
  软性（WARN）：只一句台词的配角没卡 · 角色卡缺外观 10 项标记 · 分镜段落数异常

用法：
    python check_delivery.py --project ./我的项目              # 检查最新一集
    python check_delivery.py --project ./我的项目 --episode 7
    python check_delivery.py --project ./我的项目 --all        # 逐集全查
    python check_delivery.py --self-test
"""

import argparse
import functools
import glob
import json
import os
import re
import sys

# 剧本格式契约（集号/台词/时间词/免卡声音/名字归一）唯一真源在同目录 drama_format.py；
# 内置 python 的脚本模式 sys.path 不含脚本目录，自己补上。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from drama_format import (ASSET_BLOCK_RE, ASSET_FILE_FOR_KIND,  # noqa: E402
                          DIALOGUE_RE, EP_RE, TIME_WORDS,
                          dialogue_markers, lip_state, needs_card,
                          norm_name, prompt_path)
from gate_scope import parse_episodes_arg   # noqa: E402
import gate_waivers as gw                   # noqa: E402  带理由豁免（台账 overrides）
import style_cards                          # noqa: E402  画风卡唯一真源（manifest 同源）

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


def parse_episodes(project):
    """所有 scripts/*.md 里的集 → {集号: {"title", "scenes": [..], "speakers": {名: 句数}}}"""
    eps = {}
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "*.md"))):
        # `_模板.md` 是骨架，里面有示例集标题；按文件名前缀排除，不能当成交付集
        if os.path.basename(fp).startswith("_"):
            continue
        cur = None
        with open(fp, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                m = EP_RE.match(line)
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


AGG_FILES = {"人物": ASSET_FILE_FOR_KIND["character"],
             "场景": ASSET_FILE_FOR_KIND["scene"],
             "道具": ASSET_FILE_FOR_KIND["prop"]}
SEC_RE = ASSET_BLOCK_RE


def parse_sections(path):
    """把「## 角色：叶飞」这类聚合文档拆成 {名字: 原文块}。"""
    secs, cur, buf = {}, None, []
    if not os.path.isfile(path):
        return secs
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = SEC_RE.match(line.rstrip("\n"))
            if m:
                if cur:
                    secs[cur] = "".join(buf)
                # 「## 角色：林晚（主角）」也认成「林晚」
                cur = re.sub(r"[（(].*?[)）]", "", m.group(1)).strip()
                buf = [line]
            elif cur is not None:
                buf.append(line)
    if cur:
        secs[cur] = "".join(buf)
    return secs


def asset_sections(project, kind):
    """聚合文档里的分节：{名字: 块}。没有聚合文档就返回空。

    带缓存：一集里每个说话人、每个场景都会查一次，逐集重读整份文档会白烧 5 倍时间
    （130 集实测 454ms → 86ms）。`check_project` 开头清一次，保证同一进程内不读到旧内容。
    """
    return _asset_sections(project, kind)


@functools.lru_cache(maxsize=16)
def _asset_sections(project, kind):
    if not os.path.isdir(os.path.join(project, "assets")):
        return {}
    return parse_sections(os.path.join(project, "assets", AGG_FILES[kind]))


def asset_text(project, kind, name, ambiguous=None):
    """取某角色的资产块原文：先查聚合文档，再退回老的「人物-名字.md」单文件。

    匹配规则（防串卡）：先精确匹配（与说话人一字不差），再做包含匹配；
    包含命中**多个**候选时不猜（「林晚」不能因为前缀碰巧命中「林晚晴」的卡）——
    返回 None，并把候选写进 ambiguous 列表让调用方告警。
    """
    stems = [s for s in (name, name.replace("（", "").replace("）", "")) if s]
    secs = asset_sections(project, kind)
    keys = list(secs.keys())

    def pick(cands):
        """候选里挑块：唯一才认。"""
        uniq = sorted(set(cands))
        if len(uniq) == 1:
            return uniq[0]
        if uniq and ambiguous is not None:
            ambiguous.append((name, uniq))
        return None

    hit = None
    for s in stems:                              # 1) 精确匹配优先
        if s in keys:
            hit = s
            break
    if hit is None:                              # 2) 包含匹配：唯一才回退
        cands = [k for k in keys
                 if any(s and (s in k or k in s) for s in stems)]
        hit = pick(cands)
    if hit is not None:
        return secs[hit]

    if not os.path.isdir(os.path.join(project, "assets")):
        return None
    singles = []
    for fp in glob.glob(os.path.join(project, "assets", f"{kind}-*.md")) + \
            glob.glob(os.path.join(project, "assets", f"{kind}_*.md")):
        base = norm_name(os.path.basename(fp)[len(kind) + 1:-3])
        if any(s and (s in base or base in s) for s in stems):
            singles.append((fp, base))
    if singles:
        picked = pick([b for _, b in singles])
        if picked is not None:
            for fp, base in singles:
                if base == picked:
                    with open(fp, encoding="utf-8", errors="replace") as f:
                        return f.read()
    return None




def split_lines(project, num):
    """保真清单里标 mode=split 的台词（一句拆成几块跨镜念）。

    拆过的句子在单个 `<d>` 里命中不了整句，零丢失检查必须豁免它——
    否则合法的拆句会被判成漏投。清单读不出来就返回空集，交给保真门去报。
    """
    fp = os.path.join(project, "fidelity", f"ep-{num:03d}.json")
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


def check_episode(project, num, ep):
    issues = []
    ambiguous = []          # (名字, [候选块名])——资产块匹配歧义，最后统一告警

    pp = prompt_path(project, num)
    if not os.path.isfile(pp):
        issues.append(("FAIL", f"第 {num} 集没有镜头提示词（缺 prompts/ep-{num:03d}.md）——只交了剧本"))
    else:
        txt = open(pp, encoding="utf-8", errors="replace").read()
        if "[Shot 1]" not in txt:
            issues.append(("FAIL", f"ep-{num:03d}.md 里找不到 [Shot 1]，分镜没真正写"))
        elif len(txt) < 400:
            issues.append(("WARN", f"ep-{num:03d}.md 只有 {len(txt)} 字符，一集应有 4-5 段"))
        # 台词完整性对照（契约核销）：剧本台词必须在分镜 <d> 里零丢失——忠实改编铁律
        # 这是 FAIL 不是 WARN：台词漏投就是改戏，而「漏」最常见的形态正是这里要抓的那种。
        # 合法拆句走保真清单的 mode=split（一句跨两个 <d> 念），由 split_lines() 豁免。
        _norm = lambda s: re.sub(r"\W", "", s)
        d_all = _norm("".join(re.findall(r"<d>\s*(?:\[[^\]]*\])?\s*(.*?)</d>", txt, re.S)))
        sp = split_lines(project, num)
        miss = [ln.strip() for ln in ep.get("dialogue", [])
                if _norm(ln) and _norm(ln) not in d_all and _norm(ln) not in sp]
        if miss:
            issues.append(("FAIL", f"第 {num} 集有 {len(miss)} 句剧本台词没进分镜 <d>（漏投/改词/拆句都可能）："
                                   f"{' / '.join(miss[:5])}——忠实改编铁律：台词必须一字不差。"
                                   f"补回台词；确要拆句跨镜就在 fidelity/ep-{num:03d}.json 把该句标 \"mode\": \"split\"，"
                                   f"并在提示词里写 <scenetrans> 说明音频跨镜延续"))

    for who, n in sorted(ep["speakers"].items(), key=lambda kv: -kv[1]):
        card = asset_text(project, "人物", who, ambiguous)
        if card is not None:
            if n >= MAIN_LINES and "母图" not in card:
                issues.append(("WARN", f"角色「{who}」的块里没有「母图」段——H3 投喂要的是母图，四格板不进 H3"))
            continue
        if n >= MAIN_LINES:
            issues.append(("FAIL", f"角色「{who}」有 {n} 句台词，但 assets/人物提示词.md 里没有「## 角色：{who}」这一块"))
        else:
            issues.append(("WARN", f"角色「{who}」只 1 句台词，建议也补一块（跨集复用）"))

    for cands in ep["scenes"]:
        if any(asset_text(project, "场景", c, ambiguous) is not None for c in cands):
            continue
        issues.append(("FAIL", f"场景「{cands[0]}」在 assets/场景提示词.md 里没有对应「## 场景：」块（母版 + 九宫格）"))

    for name, cands in ambiguous:
        issues.append(("WARN", f"资产块匹配歧义：「{name}」同时命中 {'、'.join(cands)}，已按缺块处理——"
                               f"块名要和说话人/场景名一字不差（短剧常见 林晚/林晚晴 这类前缀名，猜错就串脸）"))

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
# 只认文件里的显式契约声明，两个载体任选其一：
#   · 项目级：`04-素材接线单.md` 写 `资产契约：v2`
#   · 块级：场景块写 `九宫格契约：v2` 或 `lock_ref: on|off`
# 两者都无 = 旧稿：九宫格不完整只 WARN + 迁移提示，绝不阻塞——
# 历史项目里九宫格写法五花八门，一刀切 FAIL 会造成大面积噪音（用户明确反对）。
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


def check_asset_spec(project):
    """按 §〇 出图规格检查资产卡：白底 / 比例 / 母图光位 / 场景无人。

    只报 WARN：规格写漏了不会让片子崩，但会让人每次临场决定，最后一套图三种规格。
    """
    issues = []
    adir = os.path.join(project, "assets")
    if not os.path.isdir(adir):
        return issues

    # 九宫格 lock_ref 要核对图号是否真的挂进接线单；项目级契约声明也从这里读。
    wtxt = ""
    wpath = os.path.join(project, "04-素材接线单.md")
    if os.path.isfile(wpath):
        try:
            with open(wpath, encoding="utf-8", errors="replace") as f:
                wtxt = f.read()
        except OSError:
            wtxt = ""
    wiring_v2 = bool(CONTRACT_V2_WIRING_RE.search(wtxt))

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
            # 锚定三件套（asset-prompts §二）：先定锚再写脸，跨集防自我发挥。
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
                                       f"先定锚再写脸，跨集复述时模型才不会自我发挥年纪/体格）"))
            if "反漂移" not in txt and "不可漂移" not in txt:
                issues.append(("WARN", f"{label}：没有反漂移清单（写清发色/骨相/痣疤/饰品位置哪些绝不动）——"
                                       f"见 asset-prompts §二 锚定三件套 ③，逐集对照核）"))
            if not HAIR_RE.search(txt):
                issues.append(("WARN", f"{label}：缺发型锚——发色/发长/束法/发饰要写死，"
                                       f"不然跨集发型会被模型自我发挥（asset-prompts §二）"))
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
                                "或在 04-素材接线单.md 写 `资产契约：v2` 明确进入新契约")
                        issues.append(("FAIL" if is_v2 else "WARN",
                                       f"{label}：场景九宫格不完整——缺 {'、'.join(gap)}；"
                                       f"全图必须是 3×3 共 9 格，只画 3 个视角等于没覆盖。{tail}"))
                    lr = LOCK_REF_RE.search(txt)
                    if is_v2 and not lr:
                        issues.append(("WARN", f"{label}：九宫格没声明 `lock_ref: on|off`——"
                                               f"off = 不挂参考图（一致性靠文字锁），on = 接线单必须挂图号；"
                                               f"它和 S 档（一致性等级）是两个正交轴，不能互相顶替"))
                    elif lr and lr.group(1).lower() == "on":
                        codes = re.findall(r"\bSCN-\d+(?:-S\d+)?(?:-G)?\b", txt)
                        if not codes or not any(c in wtxt for c in codes):
                            issues.append(("WARN", f"{label}：lock_ref: on 但接线单没挂该场景图号——"
                                                   f"on 要求把母版/九宫格图号登记进 04-素材接线单.md，"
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

    for kind, fname in AGG_FILES.items():
        secs = asset_sections(project, kind)
        for name, txt in secs.items():
            lint(kind, f"{fname}·{name}", txt)

    # 兼容老的「人物-名字.md」单文件写法
    for fn in sorted(os.listdir(adir)):
        if not fn.endswith(".md") or "_模板" in fn or fn in AGG_FILES.values():
            continue
        for kind in AGG_FILES:
            if fn.startswith(f"{kind}-") or fn.startswith(f"{kind}_"):
                try:
                    with open(os.path.join(adir, fn), encoding="utf-8", errors="replace") as f:
                        lint(kind, fn, f.read())
                except OSError:
                    pass
                break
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
            issues.append(("FAIL", "03-画风锁.md 的「影像基底」还是「待定」——用户没点头就不写第一集（style-lock §一）"))
        elif not BASE_VALUE_RE.search(base_val):
            issues.append(("FAIL", f"03-画风锁.md 的影像基底「{base_val[:20]}」不在四选一里——"
                                   f"写 3D CG / 2D 手绘 / 水墨二维 / 真人实拍"))
        hit_card, card_val = field_value(stxt, "画风卡")
        if not hit_card:
            issues.append(("FAIL", "03-画风锁.md 没写「画风卡：K…」——按影像基底从 style-cards.md 拿一张原型卡，"
                                   "跨集换卡要整批重出资产"))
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

    wiring_path = os.path.join(project, "04-素材接线单.md")
    if not os.path.isfile(wiring_path):
        issues.append(("FAIL", "缺 04-素材接线单.md——图号与投喂顺序没台账，跨集必串脸"))
        return None
    with open(wiring_path, encoding="utf-8", errors="replace") as f:
        wtxt = f.read()
    # 素材形态声明（铁律「交付首行声明形态」的机检化）：M1 默认，缺声明不阻塞但提示。
    # 必须先判形态再判台账：M0 = 纯提示词、按文档就不要图号（asset-prompts.md §〇 + SKILL.md 铁律
    # 「不写不存在的图号」）。旧顺序先 FAIL 掉空台账，M0 永远过不了交付，唯一的「修法」是编图号——
    # 而编图号正是同一文档禁止的。这就是两门夹杀。
    mm = MODE_RE.search(wtxt)
    if not mm:
        issues.append(("WARN", "04-素材接线单.md 没声明素材形态（`素材形态：M0 / M1 / M2`，M1 默认）——"
                               "每次交付首行要声明，否则无法判断一致性靠什么保证"))
    mode = mm.group(1) if mm else "M1"

    named = {code for code, label in WIRING_NAMED_RE.findall(wtxt) if label.strip()}
    if not named and mode != "M0":
        m2 = ("；M2 更是直接声称「已入库」却一条没登记，等于蒙混" if mode == "M2" else "")
        issues.append(("FAIL", f"04-素材接线单.md 的图号台账一行都没登记（CHR-/SCN-/PRP- 行的名称列是空的），"
                               f"但声明的是 {mode}——{mode} 要占位图号才谈得上投喂顺序{m2}。"
                               f"确实只交提示词、不要图号，就声明 M0"))
    elif mode == "M0" and CODE_RE.search(wtxt):
        issues.append(("WARN", "声明 M0（纯提示词、无图号）但接线单里出现了图号——"
                               "M0 的意思是这些编号还没有真实素材对应；若图已生成请改 M2 并逐条登记"))
    check_wiring_contract(wtxt, issues)
    return set(CODE_RE.findall(wtxt)), wtxt


# 打戏集标记：集标题带「（打戏）」→ 侧面/背面镜头多，应考虑升 R2。
# ⚠ 必须与 check_script.py 的 FIGHT_MARKER_RE 认同一个写法（全角/半角括号都收）：
# 脚本门按标记把台词下限降到 18%，交付门按同一个标记要求升 R2。写法不一致时，
# 同一集在两道门里分别是文戏和打戏——降了下限却没升档位，等于把漏检藏进缝隙里。
FIGHT_EP_RE = re.compile(r"^##\s*第\s*(\d+)\s*集[^\n]*[（(]\s*打戏\s*[）)]", re.M)


def check_wiring_contract(wtxt, issues):
    """接线单「只控制什么 / 不控制什么」两列的完整性（只 WARN，不 FAIL）。

    分层口径（施工图 T2/T3）：结构缺失是 WARN；只有「声明了却指向不存在图号」
    （分镜 stray / 状态版未登记）才 FAIL。旧六列台账因此不会整份挂掉——
    这里只提醒「表头还是旧版」，迁移由资产清单渲染一次完成。

    两列都在**表头末尾**：前 5 个数据格是跨模块契约（`build_h3.parse_alias_rows`
    读第 5 格别名），渲染器与校验器都按表头名定位，不靠猜列序。
    """
    lines = wtxt.splitlines()
    header_idx = None
    for i, line in enumerate(lines):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if "只控制什么" in cells and "不控制什么" in cells:
            header_idx = i
            break
    if header_idx is None:
        # 只在真有 ① 图号台账时提醒；M0 纯提示词项目没有台账，别制造噪音。
        # 这里是「可挂图子集」：VOICE 是音频锚、不是可挂图资产，故不含 VOICE——
        # 全集契约见 asset-prompts.md §六「图号约定」的两组，不要当笔误补上。
        has_ledger = any(
            re.match(r"^\|\s*(?:CHR|SCN|PRP|GRP)-\d+", line.strip())
            for line in lines)
        if has_ledger:
            issues.append(("WARN", "04-素材接线单.md 的 ① 图号台账还是旧表头（缺「只控制什么 / "
                                   "不控制什么」两列）——旧稿不阻塞；到「资产清单」保存/锁定一次，"
                                   "渲染会把两列补到表头末尾并同步数据"))
        return

    cells = [c.strip() for c in lines[header_idx].strip().strip("|").split("|")]
    i_ctrl = cells.index("只控制什么")
    i_not = cells.index("不控制什么")
    for line in lines[header_idx + 1:]:
        s = line.strip()
        if not s.startswith("|"):
            break
        if re.match(r"^\|[\s\-:|]+\|?$", s):
            continue
        row = [c.strip() for c in s.strip("|").split("|")]
        code = row[0].upper() if row else ""
        # 同样只校「可挂图子集」：VOICE 不出现在这两列，故不在正则里（详见图号全集注释）。
        if not re.match(r"^(?:CHR|SCN|PRP|GRP)-\d+(?:-S\d+)?$", code):
            continue
        ctrl = row[i_ctrl] if i_ctrl < len(row) else ""
        no_ctrl = row[i_not] if i_not < len(row) else ""
        if not ctrl and not no_ctrl:
            issues.append(("WARN", f"接线单 {code} 的「只控制什么 / 不控制什么」两列都空——"
                                   f"挂图前要写明这张图锁什么、不锁什么（asset-prompts.md §六）；"
                                   f"空着会让装配按类型默认值兜底，模型可能按错职责挂图"))


def check_ref_tiers(project, wtxt, issues):
    """参考图档位检查（只 WARN）：
    ① 接线单要有「参考图档位」声明（每集 R1/S1 起）；
    ② 标了（打戏）的集，档位表里该集应是 R2（或明确接受风险）。"""
    if "参考图档位" not in wtxt:
        issues.append(("WARN", "04-素材接线单.md 没有「参考图档位」声明——每集应声明角色档 R1/R2 与场景档 S1/S2"
                               "（默认 R1/S1；打戏集升 R2，反打/高机位集升 S2，见 asset-prompts.md）"))
        return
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
    for ep in sorted(fight_eps):
        row = re.search(rf"^\|\s*{ep}\s*\|([^|\n]*)\|([^|\n]*)\|", wtxt, re.M)
        cells = (row.group(1) + row.group(2)).upper() if row else ""
        if "R2" not in cells:
            issues.append(("WARN", f"第 {ep} 集标了（打戏），接线单档位仍是 R1——打戏侧面/背面镜头多，"
                                   "建议升 R2（母图 + 3/4 侧脸，同源产出，Role 行写明只供结构）；"
                                   "槽位紧张可维持 R1，但要在交付说明里写明"))


# 换装是**独立图号**（asset-prompts.md §二 换装 ④），所以「林晚」+「林晚·婚服」两个基态号是合法的，
# 不能按「同一核心名两个号」误杀。状态词表在 drama_format（-S 派生），这里是另一套语义。
OUTFIT_WORDS = ("服", "装", "造型", "Outfit", "outfit")


def check_asset_identity(project, wtxt, issues):
    """① 图号台账 + assets 提示词的身份对账：一人两号、别名绑两号、同名两份卡。

    图号是跨集锁脸的唯一键，所以身份错不会自己现形——它变成成片里「第三集换了张脸」。
    四种错形分开判：
      · 同一写法登记了两个基态号（重复提取资产的最终形态，必须 FAIL）
      · 异常状态另发了基态号（该是 `CHR-001-S1`，asset-state-ledger §二「同编号派生」）
      · 别名列把同一个写法绑到两张号（装配按第一个命中投喂，正文按另一张描）
      · assets 里同一个人两份卡（外观锁取哪一份说不清，scaffold 重跑就会长出来）
    """
    from drama_format import entity_core, is_state_variant
    from build_h3 import LOCK_HEADING      # 资产块标题的唯一写法在装配器那边，这里不另抄一份

    rows = [(m.group(1), m.group(2).strip()) for m in WIRING_NAMED_RE.finditer(wtxt)
            if m.group(2).strip()]
    if rows:
        base_of = lambda code: code.split("-S")[0]          # noqa: E731
        by_norm, core_bases = {}, {}
        for code, label in rows:
            if code.startswith("VOICE-") or code.startswith("AUD-"):
                continue
            by_norm.setdefault(norm_name(label), set()).add(base_of(code))
            c = entity_core(label)
            if c:
                core_bases.setdefault(c, set()).add(base_of(code))
        for name, codes in sorted(by_norm.items()):
            if len(codes) > 1:
                issues.append(("FAIL", f"接线单里「{name}」占了 {len(codes)} 个图号："
                                       f"{'、'.join(sorted(codes))}——同一张脸只能有一个基态号，"
                                       f"两张号就是两套外观锁。是同一个人就留一个号、删掉多余行；"
                                       f"是换装才另发（asset-prompts.md §二），异常状态走 -S 派生"))
        for code, label in rows:
            if "-S" in code or not is_state_variant(label):
                continue
            core = entity_core(label)
            others = sorted(core_bases.get(core, set()) - {base_of(code)})
            if others:
                issues.append(("FAIL", f"「{label}」（{code}）是「{core}」的异常状态，"
                                       f"却占了一个新基态号——母号已在 {'、'.join(others)}。"
                                       f"按 asset-state-ledger.md §二 改成 `{others[0]}-S1` 并列行，"
                                       f"垫母图派生、脸锁段复用"))
        alias_codes = {}
        for line in wtxt.splitlines():
            s = line.strip()
            if not s.startswith("|"):
                continue
            m = WIRING_NAMED_RE.match(s)
            if not m or m.group(1).startswith(("VOICE-", "AUD-")):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if len(cells) < 5 or not cells[4]:
                continue
            for raw in re.split(r"[、，,;；/]+", cells[4]):
                a = norm_name(raw)
                if a:
                    alias_codes.setdefault(a, set()).add(base_of(m.group(1)))
        for a, codes in sorted(alias_codes.items()):
            if len(codes) > 1:
                issues.append(("FAIL", f"别名「{a}」同时登记在 {'、'.join(sorted(codes))} 两张号下——"
                                       f"装配只能猜一个，投喂就漂移。删掉其中一行的别名，"
                                       f"确属两个人就给各自起可区分的归名"))
        for core, codes in sorted(core_bases.items()):
            extra = {c for c in codes if len(c) > 1}
            if len(codes) <= 1 or not extra:
                continue
            named = [lab for cd, lab in rows
                     if base_of(cd) in codes and any(w in lab for w in OUTFIT_WORDS)]
            if named:
                continue                      # 换装行：文档规定就是独立图号，不算身份冲突
            issues.append(("WARN", f"「{core}」在接线单里有 {len(codes)} 个基态号："
                                   f"{'、'.join(sorted(codes))}——若不是换装（名称列带服/装字样），"
                                   f"要确认是不是同一个人；同一人就合并图号"))

    for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
        path = os.path.join(project, "assets", fn)
        if not os.path.isfile(path):
            continue
        seen = {}
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = LOCK_HEADING.match(line.strip())
                if m:
                    seen.setdefault(norm_name(m.group(1)), []).append(m.group(1).strip())
        for name, heads in sorted(seen.items()):
            if len(heads) > 1:
                issues.append(("FAIL", f"assets/{fn} 里「{heads[0]}」有 {len(heads)} 份卡片——"
                                       f"外观锁取哪一份说不清，装配按第一份投喂。"
                                       f"合并成一份，或确属两个角色就改成不同归名"))


def check_compile_lock(project, nums, issues):
    """交付门禁核编译锁：prompts/ep-NNN.md 必须是**当前源**的编译产物。

    为什么交付门也要查一遍：`drama.py check` 里这条是 FAIL，但六门串跑
    （verify_all / record --verify / package）走的是子进程，不经过 drama_core——
    手改过 prompt、或改完 model/剧本没重编译，就从这道缝里带着旧产物交付出去。
    """
    if not glob.glob(os.path.join(project, "model", "ep-*.json")):
        # 没有 model/ ⇒ 无法证明 prompts/ 是编译产物（可能是从聊天窗口抄回来的）。
        # 原先这里直接 return，手写稿正好掉进这条静默通道——看着过了，其实没人验过它。
        # 现在出声；判 FAIL 会把没跑过 scaffold 的存量项目一棍子打死，所以停在 WARN。
        issues.append(("WARN", "项目里没有 model/，prompts/ep-NNN.md 无法证明是 apply 编译出来的"
                               "（手写抄回来的稿带着渲染痕迹也是静默过的）——"
                               "跑一次 `drama.py scaffold` → `apply` 就有了比对基准；"
                               "在这一步之前，稿件改动没有机器兜底"))
        return
    try:
        import drama_core           # 延迟导入：drama_core 顶层就 import 了本模块
    except Exception as e:
        issues.append(("FAIL", f"编译锁核对没跑成（导入 drama_core 失败：{e}）——"
                               f"这不等于通过，先修好再交付"))
        return
    for num in nums:
        status, why = drama_core.lock_status(project, num)
        if status == "ok" or status == "prompt_missing":
            continue                # 没产物的集由「三层齐全」那道门点名，这里不重复报
        issues.append(("FAIL", f"第 {num} 集编译锁：{why}——prompts/ep-{num:03d}.md 不是当前源的编译产物；"
                               f"改 model/剧本/资产后重跑 `drama.py apply --project <项目> --episode {num}`，"
                               f"手改 prompt 会被下一次编译覆盖"))


def check_project(project, nums):
    issues = []
    _asset_sections.cache_clear()        # 同一进程重查（自检/多项目）时不吃旧缓存

    reg = check_internal_files(project, issues)
    registered = reg[0] if reg else None
    if reg and reg[1] is not None:
        check_ref_tiers(project, reg[1], issues)
        check_asset_identity(project, reg[1], issues)

    eps = parse_episodes(project)
    if not eps:
        issues.append(("FAIL", "scripts/ 里找不到任何「## 第 N 集」"))
        return gw.apply(project, "delivery", issues), eps

    # 反向校验：每份分镜都必须有对应的剧本集（防改集号/删剧本留下孤儿分镜混进交付包）
    orphans = set()
    for fp in glob.glob(os.path.join(project, "prompts", "ep-*.md")):
        m = re.match(r"ep-(\d{1,4})\.md$", os.path.basename(fp))
        if m and int(m.group(1)) not in eps:
            orphans.add(int(m.group(1)))
    if orphans:
        issues.append(("FAIL", f"分镜文件存在但剧本里没有对应集：{sorted(orphans)}——"
                               f"改集号/删剧本后留下的孤儿分镜要清掉，别混进交付包"))

    # 分镜引用的图号必须都在接线单登记过（接线单自己错了没人发现，等于没有图号台账）
    if registered is not None:
        used = set()
        for fp in glob.glob(os.path.join(project, "prompts", "ep-*.md")):
            with open(fp, encoding="utf-8", errors="replace") as f:
                used |= set(IMG_CODE_RE.findall(f.read()))
        stray = sorted(used - registered)
        if stray:
            issues.append(("FAIL", f"分镜引用了接线单里没登记的图号：{'、'.join(stray)}——"
                                   f"先在 04-素材接线单.md 登记再投喂"))

    # 台账登记过、但没有分镜文件的集，全部点名
    lj = os.path.join(project, "ledger.json")
    if os.path.isfile(lj):
        try:
            raw = json.load(open(lj, encoding="utf-8")).get("episodes_done", [])
        except (ValueError, OSError) as e:
            # 读不出台账就不核对，和「核对通过」是两回事：这里必须出声
            issues.append(("FAIL", f"ledger.json 读不出来（{e}）——台账↔交付的对账没跑成，"
                                   f"别当成已通过；先修好台账再交付"))
            raw = []
        if not isinstance(raw, list):
            issues.append(("FAIL", f"ledger.json 的 episodes_done 应是数组，实际是 {type(raw).__name__}"
                                   f"——对账没跑成，改成 [1, 2, 3]"))
            raw = []
        nums_done, junk = set(), []
        for x in raw:
            try:
                nums_done.add(int(x))
            except (TypeError, ValueError):
                junk.append(x)
        if junk:
            issues.append(("FAIL", f"ledger.json 的 episodes_done 有读不出集号的值：{junk[:6]}"
                                   f"——这些集等于没登记，无法核对交付；集号要写成整数（不是 \"12\"）"))
        for ep in sorted(nums_done):
            if not os.path.isfile(prompt_path(project, ep)):
                issues.append(("FAIL", f"台账记了第 {ep} 集已交付，但 prompts/ep-{ep:03d}.md 不存在"))

    for num in nums:
        if num not in eps:
            issues.append(("FAIL", f"scripts/ 里找不到第 {num} 集的剧本"))
            continue
        issues.extend(check_episode(project, num, eps[num]))

    check_compile_lock(project, [n for n in nums if n in eps], issues)
    issues.extend(check_asset_spec(project))
    return gw.apply(project, "delivery", issues), eps


# ─── 输出收敛：同一条规则命中 N 处为什么要占 N 行 ───
# 「报错太多」的直接来源不是判据太严，是**打印太啰嗦**：4 个角色 × 同一套 11 条模板
# = 44 行，翻三屏全是同一句话，真正要改的种类只有 11 个。
# 所以这里做的是「坏消息食谱化」：判据一条没放宽，issues 列表、FAIL 数、退出码
# 全不动，动的是**打印**——按规则归并，每类给一次苗定 + 命中清单 + 一处完整提示。
# 机器侧（drama_core.collect_diagnostics / verify_all）读的仍是原始 issues。
_OBJ_PREFIX_RE = re.compile(
    r"^(?:03-画风锁|04-素材接线单|人物提示词\.md|场景提示词\.md|道具提示词\.md)"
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
        # FAIL 带码：要故意越门就抄这个码进 `ledger.py waive --code …`，不用猜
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


def cmd_selftest(_a):
    import tempfile

    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "scripts"))
    os.makedirs(os.path.join(d, "prompts"))
    # 合成剧本按真实规格给足篇幅（≈620 字 · 1 场景 · 1 钩子，与 script-format.md 范例同源），
    # 不再用两行小样——门禁要在接近真实交付的输入上跑才有意义。
    script = (
        "## 第 1 集 · 退婚\n\n"
        "【场景】民政局门口 · 日 · 外\n\n"
        "【动作】林晚站在台阶下，手里攥着户口本，指节泛白。\n\n"
        "陆时衍：签了它，我们两清。\n\n"
        "【动作】林晚没动。风把户口本的角掀起来，她用手压住。\n\n"
        "林晚：你就这么急？\n\n"
        "陆时衍：急的是你，不是我。\n\n"
        "【动作】他把婚书抽出去，当着她的面撕成两半，纸屑落在她鞋面上。\n\n"
        "林晚：三年，你就用一张纸说完？\n\n"
        "陆时衍：纸是你先要的，字也是你先签的。\n\n"
        "【动作】林晚蹲下去，一片一片捡起来，膝盖压住裙摆。\n\n"
        "林晚：我签了，你就能把这三年当没发生过？\n\n"
        "陆时衍：签了，对谁都好。\n\n"
        "【动作】他把外套搭在臂弯，转身往车门走。\n\n"
        "林晚：对谁好？对你好，还是对她好？\n\n"
        "陆时衍：别提她。\n\n"
        "【动作】他停了半秒，手搭在车门上，没拉。\n\n"
        "林晚：她是谁？\n\n"
        "陆时衍：你没有资格问。\n\n"
        "【动作】台阶上的水洼映着两个人影，一高一低，都没说话。\n\n"
        "林晚：这张照片，你为什么还留着？\n\n"
        "【动作】最后一堆纸里夹着一张照片，边角被水泡软了。\n\n"
        "陆时衍：不是我的。\n\n"
        "林晚：背面有字。\n\n"
        "陆时衍：别念。\n\n"
        "【动作】她捏着照片站起来，拇指擦过背面的字迹。\n\n"
        "林晚：那你留着它做什么？\n\n"
        "陆时衍：忘了扔。\n\n"
        "【动作】他把脸偏开，喉结上下动了一次。\n\n"
        "林晚：你连扔都舍不得。\n\n"
        "陆时衍：随你怎么想。\n\n"
        "林晚：你记得今天是什么日子吗？\n\n"
        "陆时衍：都过去了。\n\n"
        "林晚：你过不去。\n\n"
        "林晚：三年前的今天，你在这门口等了我四个小时。\n\n"
        "陆时衍：那是以前。\n\n"
        "【集末钩子】照片背面还有一行小字：她不知道你还活着。\n"
    )
    open(os.path.join(d, "scripts", "ep-001-010.md"), "w", encoding="utf-8").write(script)

    issues, _ = check_project(d, [1])
    assert any("镜头提示词" in m for _, m in issues), "应报缺分镜"
    assert any("画风锁" in m for _, m in issues), "应报缺画风锁"
    assert any("陆时衍" in m for _, m in issues), "应报缺角色卡"

    # 补齐三层后应通过（资产走聚合文档：一个文件装所有角色）
    open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8").write(
        "# 画风锁\n\n影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）\n\n"
        "## 资产图画风句\n\n```\n纯白无缝背景，85mm 压缩，深景深，明亮均匀曝光，无投影、无雾气。\n```\n\n"
        "## STYLE 块\n\n```\n3D CG stylized, soft frontal key light, low contrast.\n```\n")
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "# 接线单\n\n| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
        "| CHR-001 | 林晚 | 投 H3 | ✅ |\n\n"
        "## 参考图档位\n\n| 集 | 角色档 | 场景档 | 触发原因 |\n|---|---|---|---|\n| 1 | R1 | S1 | 默认 |\n")
    os.makedirs(os.path.join(d, "assets"))
    pp = os.path.join(d, "assets", "人物提示词.md")

    def write_chars(*blocks):
        head = "# 人物提示词\n\n> 使用说明：这行里出现「声纹」不算资产内容，也不该被查\n\n"
        open(pp, "w", encoding="utf-8").write(head + "".join(blocks))

    ok_block = ("## 角色：{}\n\n原文依据：原著无外形描写，按画风卡 K04 默认骨相补全\n\n外观\n\n"
                "发型锚：黑色长发及腰，低盘发。\n\n"
                "Appearance Lock (EN, canonical): the young woman with long black hair reaching the waist, "
                "an oval face, thin brows, a faint mole under her right eye (her own right, the viewer's left), "
                "wearing a washed grey coat.\n\n"
                "### 母图（投 H3）\n纯白底 3:4 柔和正面光 深景深 明亮均匀曝光\n\n")
    def bad_block(name, extra=""):
        # 缺英文外观锁的块（测 WARN 用）
        return f"## 角色：{name}\n\n外观{extra}\n\n### 母图（投 H3）\n纯白底 3:4 柔和正面光\n\n"
    write_chars(bad_block("陆时衍"), bad_block("林晚"))
    scene_ok = ("## 场景：民政局门口\n\n原文依据：原著无空间描写，五件事按剧情调度定死\n\n"
                "母版 16:9 无人\n")
    open(os.path.join(d, "assets", "场景提示词.md"), "w", encoding="utf-8").write(scene_ok)
    # 台词零丢失是 FAIL，所以合规样例必须把剧本每句都投进 <d>——
    # 从这里手写一份台词副本迟早和上面那串 script 漂移，直接从解析结果生成。
    dlines = parse_episodes(d)[1]["dialogue"]
    body = "".join(f"[Shot 1] 段落 {i} scene text goes here. " + "x" * 200 + "\n\n" for i in range(8))
    body += "".join(f"<d>[Chinese] {ln}</d>\n\n" for ln in dlines)
    open(os.path.join(d, "prompts", "ep-001.md"), "w", encoding="utf-8").write(body)

    # 缺英文外观锁 → WARN（英文锁是 H3 subject_definitions 的逐字复制源）
    issues, _ = check_project(d, [1])
    assert any("外观锁" in m for _, m in issues), f"缺英文外观锁应报 WARN：{issues}"

    write_chars(ok_block.format("陆时衍"), ok_block.format("林晚"))
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL"], f"补齐后仍有 FAIL：{issues}"
    assert not [m for _, m in issues if "外观锁" in m], f"有英文外观锁时不应再报：{issues}"
    assert not [m for _, m in issues if "§〇" in m], f"规格齐全时不该报 §〇：{issues}"
    assert not [m for _, m in issues if "声纹" in m], "说明区里的「声纹」不该被当成资产问题"

    # 台词漏投 → FAIL：剧本里每一句都必须出现在分镜 <d> 里（忠实改编铁律）
    drop = dlines[-1]
    pf = os.path.join(d, "prompts", "ep-001.md")
    open(pf, "w", encoding="utf-8").write(
        body.replace(f"<d>[Chinese] {drop}</d>", "<d>[Chinese] 这句被改掉了</d>"))
    issues, _ = check_project(d, [1])
    hit = [m for lv, m in issues if lv == "FAIL" and "没进分镜" in m]
    assert hit and drop in hit[0], f"漏投台词应 FAIL 并点名该句：{issues}"

    # 确要拆句跨镜 → 保真清单标 mode=split 即豁免（一句拆两块念，单条 <d> 命中不了整句）
    os.makedirs(os.path.join(d, "fidelity"), exist_ok=True)
    mf = os.path.join(d, "fidelity", "ep-001.json")
    with open(mf, "w", encoding="utf-8") as f:
        json.dump({"episode": 1, "dialogue": [
            {"speaker": "林晚", "line": drop, "mode": "split"}]}, f, ensure_ascii=False)
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "没进分镜" in m], \
        f"标了 mode=split 的拆句不该再报漏投：{issues}"
    os.remove(mf)
    open(pf, "w", encoding="utf-8").write(body)
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "没进分镜" in m], \
        f"补回台词后不该再报漏投：{issues}"

    # 母图写侧逆光 → 应被指出（白底 + 强逆光会糊边）
    write_chars(ok_block.format("陆时衍"),
                "## 角色：林晚\n\n外观\n\n### 母图（投 H3）\n纯白底 3:4 侧逆光\n\n")
    issues, _ = check_project(d, [1])
    assert any("侧逆光" in m for _, m in issues), "母图用侧逆光应报 WARN"

    # 角色块漏规格 → 应被点名
    write_chars(ok_block.format("陆时衍"), "## 角色：林晚\n\n外观\n\n")
    issues, _ = check_project(d, [1])
    assert any("§〇" in m for _, m in issues), "漏白底/比例应报 §〇"

    # 图上画声纹/频谱 → 应被点名（音色不入图）
    write_chars(ok_block.format("陆时衍"),
                "## 角色：林晚\n\n外观\n纯白 3:4\n音色：底部画声纹频谱\n\n")
    issues, _ = check_project(d, [1])
    assert any("声纹" in m for _, m in issues), "写声纹/频谱应报 WARN"

    # 无脸写法禁用词 → 应被点名；正向状态句不误报（asset-prompts §五之二）
    write_chars(ok_block.format("陆时衍"),
                "## 角色：林晚\n\n外观\n纯白 3:4\n第 2 格：正面全身，面部打马赛克\n\n")
    issues, _ = check_project(d, [1])
    assert any("无脸写法" in m for _, m in issues), "提示词里写马赛克应报 WARN"
    for bad in ("头部裁掉，headless 站立", "face with no head", "pixelated 面部"):
        write_chars(ok_block.format("陆时衍"),
                    "## 角色：林晚\n\n外观\n纯白 3:4\n第 3 格：侧面全身，%s\n\n" % bad)
        issues, _ = check_project(d, [1])
        assert any("无脸写法" in m for _, m in issues), f"禁用词漏拦：{bad}"
    write_chars(ok_block.format("陆时衍"),
                "## 角色：林晚\n\n外观\n纯白 3:4\n第 2 格：正面全身，头部完整入画、面部为素模质感\n\n")
    issues, _ = check_project(d, [1])
    assert not [m for _, m in issues if "无脸写法" in m], f"正向写法不该误报：{issues}"

    # —— 生图小节自包含：复制整块就能发去豆包（ledger 骨架 2.0.3 起只产中文正文，不带标签）——
    gen_ok = (
        "## 角色：沈昭\n\n原文依据：原著无外形描写，按画风卡 K01 默认骨相补全\n\n"
        "发型锚：黑色短发，额前碎发。\n纯白 3:4 Appearance Lock: a young man with short black hair.\n\n"
        "### 母图提示词（3:4 · 1536×2048 · 纯白 · 柔和正面光）\n\n"
        "```text\n"
        "next-gen 国风玄幻游戏角色渲染，风格化 CGI 3D；85mm 焦段压缩感，深景深，边缘到边缘清晰；"
        "柔和正面光，明亮均匀曝光；纯白无缝背景；黑色短发，额前碎发。\n"
        "```\n\n")

    def gen_msgs(iss, who="沈昭"):
        return " ".join(m for _, m in iss if who in m
                        and any(k in m for k in ("生图小节", "画风句要素", "【英文", "中文生图成品块",
                                                 "语言标签", "占位符")))

    write_chars(gen_ok)
    issues, _ = check_project(d, [1])
    assert not gen_msgs(issues), f"自包含母图块不该报生图问题：{gen_msgs(issues)}"

    # 只写规格行的老块 → WARN「没有可复制的生图小节」
    write_chars(ok_block.format("陆时衍"))
    issues, _ = check_project(d, [1])
    assert "生图小节" in gen_msgs(issues, "陆时衍"), \
        f"母图只有规格行应 WARN：{issues}"

    # 还留着【英文 · Gemini】块 → WARN（生图词只产中文，历史英文段要删）
    write_chars(gen_ok + "【英文 · Gemini】\nnext-gen Chinese fantasy game character render.\n\n")
    issues, _ = check_project(d, [1])
    assert "【英文" in gen_msgs(issues), f"残留英文块应 WARN：{gen_msgs(issues)}"

    # 块首还留着【中文 · 豆包】→ WARN（成品块只发正文）
    write_chars(gen_ok.replace("```text\n", "```text\n【中文 · 豆包】\n", 1))
    issues, _ = check_project(d, [1])
    assert "语言标签" in gen_msgs(issues), f"残留语言标签应 WARN：{gen_msgs(issues)}"

    # 中文块没有画风句要素 → 逐项 WARN（深景深/明亮均匀曝光/柔和正面光/纯白底）
    thin = gen_ok.replace("深景深，边缘到边缘清晰", "浅景深").replace(
        "柔和正面光，明亮均匀曝光；纯白无缝背景", "暗调氛围光")
    write_chars(thin)
    issues, _ = check_project(d, [1])
    gm = gen_msgs(issues)
    for want in ("深景深", "明亮均匀曝光", "柔和正面光", "纯白底"):
        assert want in gm, f"缺「{want}」应被点名：{gm}"

    # 占位符没换掉 → WARN（原样发出去会被当成画面内容）
    write_chars(gen_ok.replace("next-gen 国风玄幻游戏角色渲染", "[资产图画风句]"))
    issues, _ = check_project(d, [1])
    assert "占位符" in gen_msgs(issues), f"留着占位符应 WARN：{gen_msgs(issues)}"

    # 老的单文件写法仍应被认（向后兼容）
    os.remove(pp)
    open(os.path.join(d, "assets", "人物-林晚.md"), "w", encoding="utf-8").write(
        "外观\n\n## 母图（投 H3）\n纯白底 3:4 柔和正面光\n")
    open(os.path.join(d, "assets", "人物-陆时衍.md"), "w", encoding="utf-8").write(
        "外观\n\n## 母图（投 H3）\n纯白底 3:4 柔和正面光\n")
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL"], f"老写法也应通过：{issues}"

    # —— 编译锁：六门串跑走子进程、不经过 drama_core，旧产物/手改 prompt 只能在这道门抓住 ——
    import drama_core
    os.makedirs(os.path.join(d, "model"), exist_ok=True)
    mpath = os.path.join(d, "model", "ep-001.json")
    lockp = os.path.join(d, "model", "ep-001.lock.json")
    model = {"episode": 1, "segments": []}
    orig_prompt = open(pf, "rb").read()          # 二进制：Windows 文本模式会把 \n 写成 \r\n，哈希就飘了
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False)
    issues, _ = check_project(d, [1])
    assert any(lv == "FAIL" and "编译锁" in m for lv, m in issues), \
        f"有 model/ 却没编译锁（手写产物）应 FAIL：{issues}"

    with open(lockp, "w", encoding="utf-8") as f:
        # 必须与 drama_core 的比对口径一致（现在是文本口径 hash_text_file）。
        # 早年这一行写的是 sha256_file，与当时的字节比对恰好同口径所以一直是绿的；
        # 比对改成文本口径后，temp 里的 pf 是裸写（Windows 上 CRLF），
        # 字节哈希与文本哈希不等——不跟着改，下面那条断言当场红。
        json.dump({"episode": 1, "inputs": drama_core.input_hashes(d, 1, model),
                   "prompt_sha256": drama_core.hash_text_file(pf)}, f)
    issues, _ = check_project(d, [1])
    assert not any("编译锁" in m for _, m in issues), \
        f"锁和产物、源都一致时不该报编译锁：{issues}"

    # 换行符口径：外部把产物/源改成 CRLF 而正文一字未改，不该判「被改过」——
    # 这是统一成文本哈希的全部用意，反过来也钉住「真篡改仍要抓得到」。
    orig_bytes = open(pf, "rb").read()
    try:
        with open(pf, "wb") as f:
            f.write(orig_bytes.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        issues, _ = check_project(d, [1])
        assert not any("编译锁" in m for _, m in issues), \
            f"只是换行符变了（正文未改）不该报编译锁：{issues}"
    finally:
        with open(pf, "wb") as f:
            f.write(orig_bytes)

    open(pf, "wb").write(orig_prompt + b"\n<!-- xiu -->\n")
    issues, _ = check_project(d, [1])
    assert any(lv == "FAIL" and "产物被改过" in m for lv, m in issues), \
        f"手改 prompt 应 FAIL：{[m for lv, m in issues if lv == 'FAIL']}"
    open(pf, "wb").write(orig_prompt)

    # 源变了、产物没重编译 → 同样是 FAIL（旧版只有 drama.py check 抓得到）
    open(mpath, "w", encoding="utf-8").write(json.dumps({"episode": 1, "segments": [{"x": 1}]},
                                                        ensure_ascii=False))
    issues, _ = check_project(d, [1])
    assert any(lv == "FAIL" and "源文件已变" in m for lv, m in issues), \
        f"改完 model 没重编译应 FAIL：{[m for lv, m in issues if lv == 'FAIL']}"
    os.remove(mpath)
    os.remove(lockp)

    # —— 九宫格可选化（asset-prompts §三：母版必出，九宫格是可选工具）——
    # 两态：没写九宫格段的场景块零九宫格类报告；写了九宫格段才查完整度。
    scene_path = os.path.join(d, "assets", "场景提示词.md")
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "# 接线单\n\n资产契约：v2\n\n"
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
        "| CHR-001 | 林晚 | 投 H3 | ✅ |\n\n"
        "## 参考图档位\n\n| 集 | 角色档 | 场景档 | 触发原因 |\n|---|---|---|---|\n| 1 | R1 | S1 | 默认 |\n")
    # 态一：母版-only（连「九宫格」三个字都没有）→ 接线单声明了 v2 也不再 FAIL，零九宫格类报告
    open(scene_path, "w", encoding="utf-8").write(
        "## 场景：民政局门口\n\n母版 16:9 无人\n")
    issues, _ = check_project(d, [1])
    assert not [m for _, m in issues if ("九宫格" in m or "lock_ref" in m or "焦段" in m
                                         or "空间类型" in m or "模式" in m or "标注降级" in m)], \
        f"无九宫格段的场景块不该报任何九宫格类问题：{issues}"
    # 只剩一行 `九宫格契约：v2`（有「九宫格」三个字但没有九宫格段）→ 同样零报告
    open(scene_path, "w", encoding="utf-8").write(
        "## 场景：民政局门口\n\n母版 16:9 无人\n\n九宫格契约：v2\n")
    issues, _ = check_project(d, [1])
    assert not [m for _, m in issues if ("九宫格" in m or "lock_ref" in m or "焦段" in m)], \
        f"只有契约声明行不算九宫格段，不该报：{issues}"
    # 态二：块内写了九宫格段 → 完整度判定生效；接线单声明 v2（wiring_v2）时缺 9 格 → FAIL
    grid_partial = (
        "## 场景：民政局门口\n\n母版 16:9 无人\n\n### 九宫格\n\n"
        "场景定位：室内半封闭；模式A 单场景多机位；"
        "lock_ref：off（不挂参考图，一致性靠文字锁）；焦段：50mm。\n"
        "1 → 进门视角\n2 → 主活动区\n3 → 窗侧光位\n")
    open(scene_path, "w", encoding="utf-8").write(grid_partial)
    issues, _ = check_project(d, [1])
    assert any(lv == "FAIL" and "九宫格不完整" in m and "必须完整" in m for lv, m in issues), \
        f"接线单声明 v2 且块内写了九宫格段、缺 9 格应 FAIL（措辞=声明了九宫格就必须完整）：{issues}"

    # lock_ref: on 但接线单没挂图号 → WARN（声明锁图却没图可挂）
    open(scene_path, "w", encoding="utf-8").write(
        grid_partial.replace("lock_ref：off（不挂参考图，一致性靠文字锁）", "lock_ref：on"))
    issues, _ = check_project(d, [1])
    assert any(lv == "WARN" and "lock_ref: on" in m for lv, m in issues), \
        f"lock_ref: on 没挂图号应 WARN：{issues}"

    # —— 场景母版生图小节：自包含中文块 + 禁白底 ——
    scene_gen = (
        "## 场景：老宅祠堂\n\n原文依据：原著无空间描写，五件事按剧情调度定死\n\n"
        "### 母版提示词（16:9 · 2048×1152 · 无人）\n\n"
        "```text\nnext-gen 国风玄幻游戏场景渲染，风格化 CGI 3D；深景深，边缘到边缘清晰，"
        "明亮均匀曝光；祠堂天井，香案固定于北墙下，16:9 横构图，平视机位，无人。\n```\n")
    open(scene_path, "w", encoding="utf-8").write(scene_gen)
    issues, _ = check_project(d, [1])
    assert not gen_msgs(issues, "老宅祠堂"), f"自包含母版块不该报生图问题：{gen_msgs(issues, '老宅祠堂')}"
    assert not [m for _, m in issues if ("16:9" in m or "no people" in m) and "老宅祠堂" in m], \
        f"母版块规格齐全不该报 §〇：{issues}"

    # 母版小节写了纯白底 → WARN（白底等于把要锁的空间删了）
    open(scene_path, "w", encoding="utf-8").write(
        scene_gen.replace("明亮均匀曝光；祠堂天井", "明亮均匀曝光；纯白无缝背景，祠堂天井"))
    issues, _ = check_project(d, [1])
    assert any("纯白底" in m and "老宅祠堂" in m for _, m in issues), f"场景生图块写白底应 WARN：{issues}"

    # 母版只有五件事、没有生图小节 → WARN
    open(scene_path, "w", encoding="utf-8").write(
        "## 场景：老宅祠堂\n\n原文依据：原著无空间描写\n\n母版五件事：坐标系/尺度/地面/空气/固定物件\n")
    issues, _ = check_project(d, [1])
    assert any("生图小节" in m and "老宅祠堂" in m for _, m in issues), f"缺母版生图小节应 WARN：{issues}"
    write_chars(gen_ok)
    open(scene_path, "w", encoding="utf-8").write(scene_gen)

    # —— 零人名铁律 + UE5（style-lock §四/§五）——

    # 资产卡正文出现工作室名 → FAIL（块标题含角色名不误报）
    write_chars(ok_block.format("陆时衍"),
                "## 角色：林晚\n\n外观 借鉴吉卜力的水彩底色\n\n### 母图（投 H3）\n纯白底 3:4 柔和正面光\n\n")
    issues, _ = check_project(d, [1])
    assert any("零人名" in m and "FAIL" == lv for lv, m in issues), f"资产卡出现吉卜力应 FAIL：{issues}"

    # 写 UE5 → WARN（style-lock §五：写参数不写引擎名）
    write_chars(ok_block.format("陆时衍"),
                "## 角色：林晚\n\n外观 UE5 渲染质感\n\n### 母图（投 H3）\n纯白底 3:4 柔和正面光\n\n")
    issues, _ = check_project(d, [1])
    assert any("UE5" in m for _, m in issues), f"写 UE5 应报 WARN：{issues}"

    # STYLE 块出现导演名 → FAIL
    write_chars(ok_block.format("陆时衍"), ok_block.format("林晚"))
    open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8").write(
        "# 画风锁\n\n## STYLE 块\n\n```\n王家卫式霓虹暖黄，狭窄空间。\n```\n")
    issues, _ = check_project(d, [1])
    assert any("STYLE 块出现导演" in m and "FAIL" == lv for lv, m in issues), f"STYLE 块人名应 FAIL：{issues}"

    # STYLE 标题后跟合法块、再跟一个「待填」反面示例 → 不能把反面示例当正式块
    open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8").write(
        "# 画风锁\n\n## STYLE 块\n\n```\n3D CG stylized, soft frontal key light.\n```\n\n"
        "## 反面示例\n\n```\n待填\n```\n")
    issues, _ = check_project(d, [1])
    assert not any("STYLE 块还是" in m for _, m in issues), f"STYLE 块取错围栏：{issues}"

    # 场景名解析：时间词不能当地点，分隔符要保留
    assert place_candidates("玄天宗 · 杂役峰 · 紫竹林 · 破晓 · 外")[0] == "玄天宗·杂役峰·紫竹林", \
        place_candidates("玄天宗 · 杂役峰 · 紫竹林 · 破晓 · 外")
    assert "紫竹林" in place_candidates("玄天宗 · 杂役峰 · 紫竹林 · 破晓 · 外")
    assert place_candidates("民政局门口 · 雨夜 · 外")[0] == "民政局门口", \
        place_candidates("民政局门口 · 雨夜 · 外")

    # `_模板.md` 里的示例集标题不能被当成交付集
    open(os.path.join(d, "scripts", "_模板.md"), "w", encoding="utf-8").write(
        "## 第 99 集 · 示例\n\n【场景】示例 · 日 · 外\n\n【集末钩子】示例。\n")
    assert 99 not in parse_episodes(d), "_模板.md 被当成了第 99 集"

    # 恢复干净状态，供后续用例使用
    open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8").write(
        "# 画风锁\n\n## STYLE 块\n\n```\n3D CG stylized, soft frontal key light, low contrast.\n```\n")

    # —— 新增四道内容门禁 ——

    # 1) 画风锁 STYLE 块还「待填」→ FAIL（init 骨架天生就是这个状态，不许混过门禁）
    open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8").write(
        "# 画风锁\n\n## STYLE 块\n\n```\n待填\n```\n")
    issues, _ = check_project(d, [1])
    assert any("待填" in m and "FAIL" == lv for lv, m in issues), f"STYLE 块待填应 FAIL：{issues}"

    # 2) 接线单图号台账全空 → FAIL
    open(os.path.join(d, "03-画风锁.md"), "w", encoding="utf-8").write(
        "# 画风锁\n\n## STYLE 块\n\n```\n3D CG stylized.\n```\n")
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-001 |  |  | ⏳ |\n")
    issues, _ = check_project(d, [1])
    assert any("登记" in m and "FAIL" == lv for lv, m in issues), f"接线单空表应 FAIL：{issues}"

    # 3) 分镜引用没登记的图号 → FAIL（接线单只登了 CHR-999，分镜却用 CHR-001）
    p1 = os.path.join(d, "prompts", "ep-001.md")
    open(p1, "w", encoding="utf-8").write("Image 1 = CHR-001\n" + open(p1, encoding="utf-8").read())
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-999 | 陌生号 |  | ✅ |\n")
    issues, _ = check_project(d, [1])
    assert any("没登记的图号" in m for lv, m in issues if lv == "FAIL"), f"stray 图号应 FAIL：{issues}"

    # 3b) GRP 图号同样纳入交叉校验（分镜用 GRP-001，接线单只登 CHR → FAIL）
    open(p1, "w", encoding="utf-8").write("Image 1 = GRP-001\n" + open(p1, encoding="utf-8").read().replace("Image 1 = CHR-001\n", ""))
    issues, _ = check_project(d, [1])
    assert any("GRP-001" in m and "没登记的图号" in m for lv, m in issues if lv == "FAIL"), f"stray GRP 应 FAIL：{issues}"
    open(p1, "w", encoding="utf-8").write(open(p1, encoding="utf-8").read().replace("Image 1 = GRP-001\n", ""))

    # 4) 孤儿分镜：prompts 里有 ep-009 但剧本没有第 9 集 → FAIL
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-001 | 林晚 | 投 H3 | ✅ |\n")
    open(os.path.join(d, "prompts", "ep-009.md"), "w", encoding="utf-8").write(
        "[Shot 1] orphan segment. " + "x" * 200 + "\n")
    issues, _ = check_project(d, [1])
    assert any("没有对应集" in m for lv, m in issues if lv == "FAIL"), f"孤儿分镜应 FAIL：{issues}"
    os.remove(os.path.join(d, "prompts", "ep-009.md"))

    # 5) 角色块匹配歧义：剧本说话人「林晚」但资产里只有「林晚晴」→ 不许猜，FAIL + WARN
    d2 = tempfile.mkdtemp()
    os.makedirs(os.path.join(d2, "scripts"))
    os.makedirs(os.path.join(d2, "prompts"))
    os.makedirs(os.path.join(d2, "assets"))
    open(os.path.join(d2, "scripts", "ep-001-009.md"), "w", encoding="utf-8").write(
        "## 第 1 集 · 歧义\n\n【场景】门口 · 日 · 外\n\n【动作】她站着。\n\n"
        "林晚：我不同意。\n林晚：没得谈。\n\n【集末钩子】她转身。\n")
    open(os.path.join(d2, "03-画风锁.md"), "w", encoding="utf-8").write(
        "```\n3D CG stylized.\n```\n")
    open(os.path.join(d2, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "| CHR-001 | 林晚 |  | ✅ |\n")
    open(os.path.join(d2, "assets", "人物提示词.md"), "w", encoding="utf-8").write(
        "## 角色：林晚晴\n\n外观\n\n### 母图（投 H3）\n纯白 3:4\n\n"
        "## 角色：林晚来\n\n外观\n\n### 母图（投 H3）\n纯白 3:4\n\n")
    open(os.path.join(d2, "prompts", "ep-001.md"), "w", encoding="utf-8").write(
        "[Shot 1] test. " + "x" * 200 + "\n")
    issues, _ = check_project(d2, [1])
    assert any("匹配歧义" in m for _, m in issues), f"前缀歧义应告警：{issues}"
    assert any("没有「## 角色：林晚」" in m for lv, m in issues if lv == "FAIL"), \
        f"歧义时不得拿林晚晴的卡充数：{issues}"

    # 6) 参考图档位：缺声明 → WARN；打戏集 R1 → WARN；声明 R2 → 无告警
    open(os.path.join(d, "scripts", "ep-002-010.md"), "w", encoding="utf-8").write(
        "## 第 2 集 · 换命（打戏）\n\n【场景】竹林 · 日 · 外\n\n【动作】林晚侧身避刀。\n\n"
        "林晚：就这点本事？\n\n【集末钩子】刀落在她肩头。\n")
    wiring_base = ("| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-001 | 林晚 | 投 H3 | ✅ |\n\n"
                   "## 参考图档位\n\n| 集 | 角色档 | 场景档 | 触发原因 |\n|---|---|---|---|\n")
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "# 接线单\n\n" + wiring_base + "| 1 | R1 | S1 | 默认 |\n| 2 | R1 | S1 | 默认 |\n")
    issues, _ = check_project(d, [1])
    assert any("打戏" in m and "R2" in m for _, m in issues), f"打戏集 R1 应报 WARN：{issues}"
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "# 接线单\n\n" + wiring_base + "| 1 | R1 | S1 | 默认 |\n| 2 | R2 | S2 | 打戏+反打 |\n")
    issues, _ = check_project(d, [1])
    assert not [m for _, m in issues if "打戏" in m], "档位升 R2 后不应再报打戏 WARN"

    # 6b) 半角括号也要认：check_script 用 FIGHT_MARKER_RE（全角半角都收）降台词下限，
    #     这里若只认全角，同一集就成了「脚本当打戏、交付当文戏」，档位不升 R2 也没人报错。
    open(os.path.join(d, "scripts", "ep-002-010.md"), "w", encoding="utf-8").write(
        "## 第 2 集 · 换命(打戏)\n\n【场景】竹林 · 日 · 外\n\n【动作】林晚侧身避刀。\n\n"
        "林晚：就这点本事？\n\n【集末钩子】刀落在她肩头。\n")
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "# 接线单\n\n" + wiring_base + "| 1 | R1 | S1 | 默认 |\n| 2 | R1 | S1 | 默认 |\n")
    issues, _ = check_project(d, [1])
    assert any("打戏" in m and "R2" in m for _, m in issues), \
        f"半角 (打戏) 也要触发 R2 告警：{issues}"
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "# 接线单\n\n" + wiring_base.replace("## 参考图档位", "## 其他") + "| 1 | R1 | S1 | 默认 |\n")
    issues, _ = check_project(d, [1])
    assert any("参考图档位" in m and "WARN" == lv for lv, m in issues), "缺档位声明应报 WARN"
    os.remove(os.path.join(d, "scripts", "ep-002-010.md"))

    # 7) 素材形态 ↔ 图号台账的互锁（两门夹杀的回归位）：
    #    M0 = 纯提示词、按文档就不要图号，所以「台账空」在 M0 下必须放行；
    #    旧顺序先 FAIL 掉空台账，M0 永远过不了交付，唯一修法是编图号——正是同一文档禁止的。
    d3 = tempfile.mkdtemp()
    for sub in ("scripts", "prompts", "assets"):
        os.makedirs(os.path.join(d3, sub))
    open(os.path.join(d3, "scripts", "ep-001-001.md"), "w", encoding="utf-8").write(
        "## 第 1 集 · 空场\n\n【场景】空地 · 日 · 外\n\n【动作】她站着。\n\n"
        "林晚：站住。\n\n【集末钩子】他停了。\n")
    open(os.path.join(d3, "03-画风锁.md"), "w", encoding="utf-8").write("```\n3D CG stylized.\n```\n")
    open(os.path.join(d3, "assets", "人物提示词.md"), "w", encoding="utf-8").write(
        "## 角色：林晚\n\n外观\n\n### 母图（投 H3）\n纯白 3:4\n\n")
    open(os.path.join(d3, "prompts", "ep-001.md"), "w", encoding="utf-8").write(
        "[Shot 1] she stands. " + "x" * 200 + "\n")
    empty_table = ("| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n")

    def mode_msgs(wiring_text):
        open(os.path.join(d3, "04-素材接线单.md"), "w", encoding="utf-8").write(wiring_text)
        iss, _ = check_project(d3, [1])
        return [(lv, m) for lv, m in iss if "素材形态" in m or "图号台账" in m or "M0" in m]

    f0 = mode_msgs("# 接线单\n\n素材形态：M0\n\n" + empty_table)
    assert not [x for x in f0 if x[0] == "FAIL"], f"M0 空台账不该 FAIL（文档就说 M0 不要图号）：{f0}"
    f1 = mode_msgs("# 接线单\n\n素材形态：M1\n\n" + empty_table)
    assert any(lv == "FAIL" and "M1" in m for lv, m in f1), f"M1 空台账必须 FAIL：{f1}"
    f2 = mode_msgs("# 接线单\n\n素材形态：M2\n\n" + empty_table)
    assert any(lv == "FAIL" and "M2" in m for lv, m in f2), f"M2 空台账必须 FAIL 且点名 M2：{f2}"
    fy = mode_msgs("# 接线单\n\n素材形态：M0\n\n" + empty_table + "| CHR-001 | 林晚 | 投 H3 | ✅ |\n")
    assert any(lv == "WARN" and "M0" in m for lv, m in fy), f"M0 却出现图号应 WARN：{fy}"
    fn = mode_msgs("# 接线单\n\n" + empty_table)
    assert any(lv == "WARN" and "素材形态" in m for lv, m in fn), f"缺形态声明应 WARN：{fn}"

    # —— 8) 锚定三件套 + 反漂移清单（asset-prompts §二，用 d 目录）——
    # 前序「向后兼容」用例留下的单文件（人物-林晚.md 等）会和聚合文档并存，
    # 兼容分支会再扫一遍导致缺三锚的旧内容误报——先清掉，让聚合文档成为唯一来源。
    for _legacy in ("人物-林晚.md", "人物-陆时衍.md"):
        _lf = os.path.join(d, "assets", _legacy)
        if os.path.isfile(_lf):
            os.remove(_lf)
    write_chars(ok_block.format("陆时衍"), ok_block.format("林晚"))
    issues, _ = check_project(d, [1])
    assert any("体型锚" in m for _, m in issues), f"角色卡缺体型锚应报 WARN：{issues}"
    full_block = ("## 角色：{}\n\n外观\n\n"
                  "年龄锚：26 岁；性别锚：女性；体型锚：偏瘦，身高约 165cm。\n\n"
                  "反漂移清单：绝不动——发色黑、左眉尾小痣、木簪方向。\n\n"
                  "Appearance Lock (EN, canonical): the young woman with an oval face, thin brows, "
                  "a faint mole under her right eye, wearing a washed grey coat.\n\n"
                  "### 母图（投 H3）\n纯白底 3:4 柔和正面光\n\n")
    write_chars(full_block.format("陆时衍"), full_block.format("林晚"))
    issues, _ = check_project(d, [1])
    assert not [m for _, m in issues if "体型锚" in m or "年龄锚" in m or "性别锚" in m or "反漂移" in m], \
        f"三锚+反漂移写全后不应再报：{issues}"

    # —— 9) 年代锚（asset-prompts §三）：现代/近未来题材场景缺年代锚 → WARN；补 → 不报 ——
    open(scene_path, "w", encoding="utf-8").write(
        "## 场景：民政局门口\n\n母版 16:9 无人 现代都市\n")
    issues, _ = check_project(d, [1])
    assert any("年代锚" in m for _, m in issues), f"现代场景缺年代锚应报 WARN：{issues}"
    open(scene_path, "w", encoding="utf-8").write(
        "## 场景：民政局门口\n\n母版 16:9 无人 现代都市\n\n年代锚：2024，中国大陆都市，智能手机时代。\n")
    issues, _ = check_project(d, [1])
    assert not [m for _, m in issues if "年代锚" in m], f"写了年代锚不应再报：{issues}"

    # —— 10) 状态变体图号（-S 后缀）对账：asset-state-ledger §三 登记规则 ——
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-001 | 林晚 | 投 H3 | ✅ |\n")
    p1 = os.path.join(d, "prompts", "ep-001.md")
    # 前序 3b 用例把 p1 清到只剩图号行（open("w") 先截断再 read 的旧写法所致）；
    # 这里重建完整分镜（含台词 <d>），让本用例只测图号交叉，不掺「分镜没正文」「台词漏投」的既有 FAIL。
    open(p1, "w", encoding="utf-8").write("Image 1 = CHR-001-S1\n" + body)
    issues, _ = check_project(d, [1])
    assert any("CHR-001-S1" in m and "没登记的图号" in m for lv, m in issues if lv == "FAIL"), \
        f"状态版未在接线单登记应 FAIL：{issues}"
    open(os.path.join(d, "04-素材接线单.md"), "w", encoding="utf-8").write(
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-001 | 林晚 | 投 H3 | ✅ |\n"
        "| CHR-001-S1 | 林晚·重伤 | 垫母图派生，脸锁段复用 | ⏳ |\n")
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "CHR-001-S1" in m], \
        f"状态版登记后不应再 FAIL：{issues}"

    # —— 10b) 实体身份对账：一人两号 / 状态另发基态号 / 别名绑两号 / 同名两份卡 ——
    wf = os.path.join(d, "04-素材接线单.md")
    head = "| 图号 | 名称 | 用途 | 状态 | 别名 |\n|---|---|---|---|---|\n"
    open(wf, "w", encoding="utf-8").write(
        head + "| CHR-001 | 林晚 | 投 H3 | ✅ | |\n| CHR-002 | 林晚 | 投 H3 | ⏳ | |\n")
    issues, _ = check_project(d, [1])
    assert any("林晚」占了 2 个图号" in m for lv, m in issues if lv == "FAIL"), \
        f"同一写法两个基态号必须 FAIL（重复提取资产的最终形态）：{issues}"
    open(wf, "w", encoding="utf-8").write(head + "| CHR-001 | 林晚 | 投 H3 | ✅ | |\n")
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "占了 2 个图号" in m], \
        f"并成一个号后不该再报：{issues}"

    open(wf, "w", encoding="utf-8").write(
        head + "| CHR-001 | 林晚 | 投 H3 | ✅ | |\n| CHR-002 | 林晚·重伤 | 投 H3 | ⏳ | |\n")
    issues, _ = check_project(d, [1])
    assert any("异常状态" in m and "CHR-001-S1" in m for lv, m in issues if lv == "FAIL"), \
        f"状态写成新基态号必须 FAIL 并给出 -S1 改法：{issues}"
    open(wf, "w", encoding="utf-8").write(
        head + "| CHR-001 | 林晚 | 投 H3 | ✅ | |\n| CHR-001-S1 | 林晚·重伤 | 垫母图派生 | ⏳ | |\n")
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "异常状态" in m], \
        f"改成立并行后不该再报：{issues}"

    # 换装按文档是独立图号（asset-prompts §二），不能被身份对账误杀
    open(wf, "w", encoding="utf-8").write(
        head + "| CHR-001 | 林晚 | 投 H3 | ✅ | |\n| CHR-006 | 林晚·婚服 | 换装 | ✅ | |\n")
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if "林晚" in m and ("占了" in m or "基态号" in m or "确认是不是同一个人" in m)], \
        f"换装行被误判成身份冲突：{issues}"

    open(wf, "w", encoding="utf-8").write(
        head + "| CHR-001 | 林晚 | 投 H3 | ✅ | 晚晚 |\n| CHR-002 | 陆时衍 | 投 H3 | ✅ | 晚晚 |\n")
    issues, _ = check_project(d, [1])
    assert any("别名「晚晚」同时登记" in m for lv, m in issues if lv == "FAIL"), \
        f"一个别名绑两张号必须 FAIL：{issues}"

    keep = open(scene_path, encoding="utf-8").read()
    open(scene_path, "w", encoding="utf-8").write(keep + "\n## 场景：民政局门口\n\n另一版空间句\n")
    issues, _ = check_project(d, [1])
    assert any("有 2 份卡片" in m for lv, m in issues if lv == "FAIL"), \
        f"同一场景两份卡必须 FAIL（scaffold 重跑就是从这里长出来的）：{issues}"
    open(scene_path, "w", encoding="utf-8").write(keep)
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "份卡片" in m], \
        f"合并成一份后不该再报：{issues}"
    open(wf, "w", encoding="utf-8").write(
        "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n| CHR-001 | 林晚 | 投 H3 | ✅ |\n"
        "| CHR-001-S1 | 林晚·重伤 | 垫母图派生，脸锁段复用 | ⏳ |\n")

    # —— 11) 台账↔交付对账的三种坏台账：都不得静默跳过（没核对 ≠ 核对通过）——
    lf = os.path.join(d, "ledger.json")
    open(lf, "w", encoding="utf-8").write('{"episodes_done": [1],}')     # 尾逗号
    issues, _ = check_project(d, [1])
    assert any("ledger.json 读不出来" in m for lv, m in issues if lv == "FAIL"), \
        f"坏台账必须 FAIL 出声，不能当没台账：{issues}"
    with open(lf, "w", encoding="utf-8") as f:
        json.dump({"episodes_done": [1, "x", 2]}, f, ensure_ascii=False)
    issues, _ = check_project(d, [1])
    assert any("读不出集号" in m for lv, m in issues if lv == "FAIL"), f"脏集号应 FAIL：{issues}"
    assert any("第 2 集已交付" in m for lv, m in issues if lv == "FAIL"), \
        f"登记了但没分镜的第 2 集应被点名：{issues}"
    assert not [m for lv, m in issues if lv == "FAIL" and "第 1 集已交付" in m], \
        f"第 1 集有分镜，不该被点名：{issues}"
    with open(lf, "w", encoding="utf-8") as f:
        json.dump({"episodes_done": {"1": True}}, f, ensure_ascii=False)
    issues, _ = check_project(d, [1])
    assert any("应是数组" in m for lv, m in issues if lv == "FAIL"), f"类型不对应 FAIL：{issues}"
    os.remove(lf)
    issues, _ = check_project(d, [1])
    assert not [m for lv, m in issues if lv == "FAIL" and "ledger" in m], \
        f"没台账时不该报台账问题：{issues}"

    # 21) 作用域：--episode 只缩小「逐集核对」的范围，包级不变量（孤儿分镜）照样要抓——
    #     否则「用单集参数把孤儿文件藏起来」就成了新的蒙混口子。
    with open(lf, "w", encoding="utf-8") as f:
        json.dump({"episodes_done": [1]}, f, ensure_ascii=False)
    with open(os.path.join(d, "prompts", "ep-005.md"), "w", encoding="utf-8") as f:
        f.write("[subject_definitions]\n<Subject 1> is nobody.\n")
    issues, _ = check_project(d, [1])
    assert any("孤儿分镜" in m for lv, m in issues if lv == "FAIL"), \
        f"单集作用域不该放过孤儿分镜：{issues}"
    assert not [m for lv, m in issues if lv == "FAIL" and "第 5 集" in m], \
        f"第 5 集不在作用域内，不该被逐集核对：{issues}"

    # —— 22) 画风三层（style-lock §六）：影像基底 / 画风卡 / 资产图画风句 / STYLE 块 ——
    sf = os.path.join(d, "03-画风锁.md")
    good_asset = ("next-gen Chinese fantasy game character render, stylized CGI 3D, not a photograph; "
                  "85mm compression, deep focus, sharp edge to edge, bright even exposure; "
                  "pure white seamless background, no gradient, no cast shadow, no fog, "
                  "no shallow depth of field.")

    def write_style(head="", asset=good_asset,
                    style="3D CG stylized, soft frontal key light, low contrast."):
        stxt2 = "# 画风锁\n\n"
        if head:
            stxt2 += head + "\n\n"
        if asset is not None:
            stxt2 += "## 资产图画风句\n\n```\n" + asset + "\n```\n\n"
        stxt2 += "## STYLE 块\n\n```\n" + style + "\n```\n"
        open(sf, "w", encoding="utf-8").write(stxt2)

    def style_msgs():
        iss, _ = check_project(d, [1])
        # 按文件名前缀过滤：资产卡里也会出现「画风卡」三个字（原文依据行），按关键词筛会串进来
        return [(lv, m) for lv, m in iss if m.startswith("03-画风锁")]

    # 漏写基底/卡、写「待定」、写了但不在四选一 —— 都是「锁未定」，一律 FAIL：
    # 锁是画风/台词容量/段缝的共同前提，交给 WARN 等于允许带默认值交付。
    write_style()
    ms = style_msgs()
    assert any(lv == "FAIL" and "影像基底" in m for lv, m in ms), f"缺影像基底应 FAIL：{ms}"
    assert any(lv == "FAIL" and "画风卡" in m for lv, m in ms), f"缺画风卡应 FAIL：{ms}"
    write_style(head="影像基底：待定\n\n画风卡：待定")
    ms = style_msgs()
    assert any(lv == "FAIL" and "影像基底" in m for lv, m in ms), f"影像基底待定应 FAIL：{ms}"
    assert any(lv == "FAIL" and "画风卡" in m for lv, m in ms), f"画风卡待定应 FAIL：{ms}"
    write_style(head="影像基底：油画\n\n画风卡：第三张卡")
    ms = style_msgs()
    assert any(lv == "FAIL" and "影像基底" in m for lv, m in ms), f"基底不在四选一应 FAIL：{ms}"
    assert any(lv == "FAIL" and "画风卡" in m for lv, m in ms), f"卡号缺失应 FAIL：{ms}"
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）")
    assert not style_msgs(), f"基底/卡写全不该再报：{style_msgs()}"

    # 5 张原型卡（style-cards §一 1.1）：基底↔卡不配对 FAIL，卡名/参数组/旧号各 WARN
    write_style(head="影像基底：真人实拍\n\n画风卡：K01 3D 国漫半写实（参数组 P01）")
    ms = style_msgs()
    assert any(lv == "FAIL" and "不配对" in m for lv, m in ms), f"真人实拍配 K01 应 FAIL：{ms}"
    write_style(head="影像基底：水墨二维\n\n画风卡：K03 水墨写意 3D（参数组 P13）")
    assert not [m for lv, m in style_msgs() if lv == "FAIL"], \
        f"「水墨二维」含二维，必须先判水墨才不错配 K02/K05：{style_msgs()}"
    write_style(head="影像基底：2D 手绘\n\n画风卡：K05 2D 赛璐璐（参数组 P14）")
    assert not style_msgs(), f"2D 手绘配 K05 是合法组合：{style_msgs()}"
    write_style(head="影像基底：真人实拍\n\n画风卡：K04 真人写实（参数组 P06）")
    assert not style_msgs(), f"真人实拍配 K04 是合法组合：{style_msgs()}"
    write_style(head="影像基底：3D CG\n\n画风卡：K01")
    ms = style_msgs()
    assert any(lv == "WARN" and "没写原型名" in m for lv, m in ms), f"只写卡号看不出画风应 WARN：{ms}"
    write_style(head="影像基底：3D CG\n\n画风卡：K02 仙侠清冷·青碧")
    ms = style_msgs()
    assert any(lv == "FAIL" and "旧卡名" in m for lv, m in ms), f"旧卡名应 FAIL 并给新写法：{ms}"
    write_style(head="影像基底：真人实拍\n\n画风卡：K08 复仇爽剧·高反差")
    ms = style_msgs()
    assert any(lv == "FAIL" and "旧卡号" in m for lv, m in ms), f"K06–K14 已并入原型卡应 FAIL：{ms}"
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P06）")
    ms = style_msgs()
    assert any(lv == "FAIL" and "参数组" in m for lv, m in ms), f"参数组挂错卡应 FAIL：{ms}"
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）")
    assert not style_msgs(), f"合规写法不该再报：{style_msgs()}"

    # 资产句：待填 → FAIL；正向写浅景深/雾气 → WARN；缺深景深/均匀曝光 → 各自 WARN
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）", asset="待填")
    assert any(lv == "FAIL" and "资产图画风句" in m for lv, m in style_msgs()), \
        f"资产句待填应 FAIL：{style_msgs()}"
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）",
                asset="3D CG stylized; shallow depth of field; soft focus; "
                      "fog drifting over the white background; deep focus; bright even exposure.")
    ms = style_msgs()
    assert any(lv == "WARN" and "资产图画风句出现" in m for lv, m in ms), f"资产句空气项应 WARN：{ms}"
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）",
                asset="3D CG stylized, soft frontal light, pure white seamless background, "
                      "no fog, no shallow depth of field.")
    ms = style_msgs()
    assert any(lv == "WARN" and "深景深" in m for lv, m in ms), f"资产句缺深景深应 WARN：{ms}"
    assert any(lv == "WARN" and "明亮均匀曝光" in m for lv, m in ms), f"资产句缺均匀曝光应 WARN：{ms}"

    # 资产参数混进 STYLE 块 → WARN（H3 镜头不需要白底/母图/四格参数）
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）",
                style="3D CG stylized; pure white seamless background; character sheet layout.")
    ms = style_msgs()
    assert any(lv == "WARN" and "STYLE 块出现" in m for lv, m in ms), f"STYLE 块混资产参数应 WARN：{ms}"

    # 角色卡：缺发型锚 → WARN；有痣疤却无左右对照 → WARN；补全后不报
    mark_block = ("## 角色：林晚\n\n外观 纯白 3:4 左眉尾有旧疤\n\n"
                  "Appearance Lock (EN): the young woman with a scar on her left brow.\n\n"
                  "### 母图（投 H3）\n纯白底 3:4 柔和正面光 深景深 明亮均匀曝光\n\n")
    write_chars(ok_block.format("陆时衍"), mark_block)
    msgs = " ".join(m for _, m in check_project(d, [1])[0])
    assert "发型锚" in msgs, f"缺发型锚应 WARN：{msgs}"
    assert "左右对照" in msgs, f"痣疤没写左右对照应 WARN：{msgs}"
    fixed_block = ("## 角色：林晚\n\n外观 纯白 3:4 左眉尾有旧疤\n\n"
                   "发型锚：黑色长发及腰，高马尾，额前碎发。\n\n"
                   "Appearance Lock (EN): the young woman with long black hair and a scar on her left brow "
                   "(her own left, the viewer's right).\n\n"
                   "### 母图（投 H3）\n纯白底 3:4 柔和正面光 深景深 明亮均匀曝光\n\n")
    write_chars(ok_block.format("陆时衍"), fixed_block)
    msgs = " ".join(m for _, m in check_project(d, [1])[0])
    assert "发型锚" not in msgs and "左右对照" not in msgs, f"发型锚+左右对照写全不该再报：{msgs}"

    # 四格板：没写「同一个角色」「没有第五个人」→ 各自 WARN；补全后不报
    four_bad = ("## 角色：林晚\n\n外观 纯白 3:4 四格\n\n"
                "发型锚：黑色长发及腰。\n\n"
                "Appearance Lock (EN): the young woman with long black hair.\n\n"
                "### 母图（投 H3）\n纯白底 3:4 柔和正面光 深景深 明亮均匀曝光\n\n")
    write_chars(ok_block.format("陆时衍"), four_bad)
    msgs = " ".join(m for _, m in check_project(d, [1])[0])
    assert "同一个角色" in msgs, f"四格没写同一角色应 WARN：{msgs}"
    assert "第五个人" in msgs, f"四格没写没有第五个人应 WARN：{msgs}"
    four_ok = ("## 角色：林晚\n\n外观 纯白 3:4\n"
               "画面里只有同一个角色，恰好四格，没有第五个人。\n\n"
               "发型锚：黑色长发及腰。\n\n"
               "Appearance Lock (EN): the young woman with long black hair.\n\n"
               "### 母图（投 H3）\n纯白底 3:4 柔和正面光 深景深 明亮均匀曝光\n\n")
    write_chars(ok_block.format("陆时衍"), four_ok)
    msgs = " ".join(m for _, m in check_project(d, [1])[0])
    assert "同一个角色" not in msgs and "第五个人" not in msgs, f"四格写全不该再报：{msgs}"

    # 母图缺深景深/明亮均匀曝光 → 各自 WARN
    lite_mother = ("## 角色：林晚\n\n外观 纯白 3:4\n\n"
                   "发型锚：黑色长发及腰。\n\n"
                   "Appearance Lock (EN): the young woman with long black hair.\n\n"
                   "### 母图（投 H3）\n纯白底 3:4 柔和正面光\n\n")
    write_chars(ok_block.format("陆时衍"), lite_mother)
    msgs = " ".join(m for _, m in check_project(d, [1])[0])
    assert "深景深" in msgs, f"母图缺深景深应 WARN：{msgs}"
    assert "明亮均匀曝光" in msgs, f"母图缺均匀曝光应 WARN：{msgs}"

    # 原文依据行（asset-prompts §一之三）：角色卡与场景卡缺了各 WARN，写了不报
    write_chars(ok_block.format("陆时衍"), ok_block.format("林晚"))
    open(os.path.join(d, "assets", "场景提示词.md"), "w", encoding="utf-8").write(
        "## 场景：民政局门口\n\n母版 16:9 无人\n")
    ev = [m for _, m in check_project(d, [1])[0] if "原文依据" in m]
    assert ev and any("场景提示词" in m for m in ev), f"场景卡缺原文依据应 WARN：{ev}"
    assert not any("人物提示词" in m for m in ev), f"角色卡写了原文依据不该再报：{ev}"
    open(os.path.join(d, "assets", "场景提示词.md"), "w", encoding="utf-8").write(scene_ok)
    ev = [m for _, m in check_project(d, [1])[0] if "原文依据" in m]
    assert not ev, f"两类卡都写了原文依据不该再报：{ev}"
    write_chars(ok_block.format("陆时衍"),
                ok_block.format("林晚").replace("原文依据：原著无外形描写，按画风卡 K04 默认骨相补全\n\n", ""))
    ev = [m for _, m in check_project(d, [1])[0] if "原文依据" in m]
    assert ev and all("林晚" in m for m in ev), f"缺原文依据的 WARN 要指到具体角色块：{ev}"

    # 恢复到本段之前的合规状态（后续「折叠输出」用例继续用）
    write_style(head="影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）")
    write_chars(ok_block.format("陆时衍"), ok_block.format("林晚"))

    # 23) 折叠输出：WARN 可以少印，FAIL 一条都不能少，退出码两边必须一致
    import contextlib
    import io

    with open(os.path.join(d, "prompts", "ep-009.md"), "w", encoding="utf-8") as f:
        f.write("[subject_definitions]\n<Subject 1> is nobody.\n")     # 再造一个孤儿，凑出 FAIL
    issues2, _ = check_project(d, [1])
    b_full = io.StringIO()
    with contextlib.redirect_stdout(b_full):
        rc_full = print_report(issues2, d)
    b_brief = io.StringIO()
    with contextlib.redirect_stdout(b_brief):
        rc_brief = print_report(issues2, d, summary_only=True)
    assert rc_full == rc_brief == 1, f"折叠不该改退出码：{rc_full}/{rc_brief}"
    assert len(b_brief.getvalue()) < len(b_full.getvalue()), "折叠模式的回灌量必须更小"
    assert sum(1 for ln in b_brief.getvalue().splitlines() if ln.startswith("✗")) == \
        sum(1 for ln in b_full.getvalue().splitlines() if ln.startswith("✗")), "FAIL 条数两边必须一样"

    # 24) 字段提取的宽容度：语义写对的多种 Markdown 写法不许被判「没写」
    #     这条是踩出来的：项目明明写了 `- **基底**：3D CG`，门禁报「没写影像基底」，
    #     模型信了告警又去改一遍、把别的地方改坏——误报比漏报贵得多。
    for good in ("影像基底：3D CG", "- 影像基底：3D CG", "- **影像基底**：3D CG",
                 "**影像基底**：3D CG", "> 影像基底：3D CG", "| 影像基底 | 3D CG |",
                 "## 影像基底：3D CG", "- **基底**：3D CG（建模感）",
                 "*   影像基底  :  2D 手绘"):
        hit, val = field_value(good, "影像基底")
        assert hit and val, f"合法写法被判「没写影像基底」：{good!r}"
    for bad in ("这里先把影像基底讲清楚再举例", "居民身份证基底数据已归档", "基底咚咚响"):
        hit, _v = field_value(bad, "影像基底")
        assert not hit, f"正文提及被误当成字段声明（会漏报真缺口）：{bad!r}"
    assert not field_value("随便一段没有该字段的话", "影像基底")[0], "没写就必须承认没写"
    hh, vv = field_value("| 画风卡 | K01 3D 国漫半写实（参数组 P01） |", "画风卡")
    assert hh and "K01" in vv, f"表格写法取不到卡号：{vv!r}"
    assert ASSET_HEAD_RE.search("**资产图画风句**"), "加粗写法不认资产图画风句标题"
    assert ASSET_HEAD_RE.search("## 资产图画风句（白底专用）"), "标题写法不认"
    assert not ASSET_HEAD_RE.search("记得把资产图画风句补上"), "正文提及不应算标题"

    # 25) 规则归并：同一条规则命中 N 处合成一类，且不许改动 issues 本体
    lots = [("WARN", f"人物提示词.md·角色{i}：缺「原文依据」行——原著写了就照摘") for i in range(9)]
    folded = fold_warns([m for _lv, m in lots])
    assert len(folded) == 1 and folded[0][0] == "group", f"9 处同类应合成 1 组：{folded}"
    assert len(folded[0][2]) == 9, f"组里要记住全部 9 个命中对象：{folded[0][2]}"
    mixed = [("WARN", "人物提示词.md·甲：缺「原文依据」行——A"),
             ("WARN", "场景提示词.md·乙：缺「原文依据」行——A"),
             ("WARN", "道具提示词.md·丙：缺「原文依据」行——A")]
    assert len(fold_warns([m for _lv, m in mixed])) == 1, "跨文件同类也要归并"
    few = [("WARN", f"人物提示词.md·角色{i}：四格板没写「同一个角色」——x") for i in range(2)]
    assert all(e[0] == "single" for e in fold_warns([m for _lv, m in few])), "不足 3 处不要折叠"
    snapshot = [m for _lv, m in lots]
    fold_warns(snapshot)
    assert snapshot == [m for _lv, m in lots], "fold_warns 不许改动传进来的消息"

    # 26) 判据关键词必须带词边界。缺这个 \b 时两头都错：
    #     假阴性（`human` 里含 man、`age` 裸词）比假阳性更危险——门看着在查，实际形同虚设；
    #     假阳性（`scarf` 含 scar）则凭空造告警，让人白改一轮源文件。
    for human_txt in ("A human romance ceremony narrative", "ceremony for mankind retirees",
                      "供应链管理 teamwork coordination"):
        assert not GENDER_RE.search(human_txt), f"无关英文不应满足性别锚：{human_txt!r}"
    for real_txt in ("性别：男", "female warrior", "Women: 2", "man with sword", "男主角"):
        assert GENDER_RE.search(real_txt), f"明确性别写法反而没认出来：{real_txt!r}"
    for noisy in ("she wore a scarf, scared of the molecule", "data molecule analysis",
                  "a scary dog barks"):
        assert not MARK_RE.search(noisy), f"无关英文不应触发痣疤告警：{noisy!r}"
    for mark in ("a scar at the end of his left brow", "old scars on both arms",
                 "a mole under the right eye", "scarred hands", "左眉尾一道两厘米旧疤"):
        assert MARK_RE.search(mark), f"真实的疤/痣反而没认出来：{mark!r}"
    for loose in ("his age shows in his eyes", "it ages well with time"):
        assert not AGE_RE.search(loose), f"裸 age/ages 不应算年龄锚：{loose!r}"
    for age in ("18 岁", "19 years old", "age 26", "二十六岁"):
        assert AGE_RE.search(age), f"带数字的年龄写法没认出来：{age!r}"

    # 27) 接线单「只控制什么 / 不控制什么」：结构缺失只 WARN，不许 FAIL；
    #     旧六列表头只提醒迁移，旧稿不能被整份拦下（分层：结构缺失 WARN，指向不存在的图号才 FAIL）。
    head8 = ("| 图号 | 名称 | 用途 | 状态 | 别名 | 备注 | 只控制什么 | 不控制什么 |\n"
             "|---|---|---|---|---|---|---|---|\n")
    c_issues = []
    check_wiring_contract(head8 + "| CHR-001 | 林晚 | 投 H3 | ✅ | | 首见本集 |  |  |\n",
                          c_issues)
    assert len(c_issues) == 1 and c_issues[0][0] == "WARN" and "两列都空" in c_issues[0][1], c_issues
    c_issues = []
    check_wiring_contract(head8 + "| CHR-001 | 林晚 | 投 H3 | ✅ | | 首见本集 | "
                                  "脸型骨相、发型、服制 | 姿态、表情、景别、光照 |\n", c_issues)
    assert c_issues == [], f"两列都填了不该再报：{c_issues}"
    c_issues = []
    check_wiring_contract("| 图号 | 名称 | 用途 | 状态 | 别名 | 备注 |\n|---|---|---|---|---|---|\n"
                          "| CHR-001 | 林晚 | 投 H3 | ✅ | 小晚 | 首见本集 |\n", c_issues)
    assert len(c_issues) == 1 and c_issues[0][0] == "WARN" and "旧表头" in c_issues[0][1], c_issues

    print("✓ self-test 通过（真实长度合成剧本/缺分镜/缺资产/缺英文外观锁/补齐通过/聚合文档/出图规格/"
          "向后兼容/九宫格三矩阵提示/九宫格 9 格契约（新稿 FAIL·旧稿 WARN）/lock_ref 开关/50mm 统一/画风锁待填/接线单空表/图号交叉/孤儿分镜/块名歧义/参考图档位/"
          "半角打戏标记/素材形态互锁/锚定三件套/年代锚/状态版图号登记/实体身份对账（一人两号·状态占基态号·别名绑两号·同名两份卡）/台词漏投 FAIL/mode=split 豁免/"
          "无脸写法禁用词/坏台账对账出声/作用域不藏孤儿/画风三层（基底·卡·资产句·STYLE 块）/"
          "基底↔卡配对 FAIL/原型卡名与参数组归属/旧卡号旧卡名迁移/原文依据行/"
          "发型锚/左右对照/四格同人/母图深景深与均匀曝光/生图小节自包含（中文块·无语言标签·画风句要素·英文残留·占位符残留·场景禁白底）/折叠不改退出码/"
          "字段提取宽容度（五种写法 + 负例不误伤）/规则归并/锚点关键词词边界（性别·痣疤·年龄）/"
          "接线单控制契约（两列空 WARN·旧六列表头只提醒迁移））")
    return 0


def main():
    p = argparse.ArgumentParser(description="三层交付门禁")
    p.add_argument("--project", required=False)
    p.add_argument("--episode", help="只查这些集的三层交付（逗号分隔，如 7 或 7,8）；"
                                    "不传=最新一集；--all=逐集全查")
    p.add_argument("--all", action="store_true")
    p.add_argument("--summary-only", action="store_true",
                   help="无问题时只出一行结论；WARN 折叠为条数（FAIL 一律照打，退出码不变）")
    p.add_argument("--fail-only", action="store_true",
                   help="只出 FAIL：排错时不被 Craft 建议淹没（判据与退出码不变）")
    p.add_argument("--verbose", action="store_true",
                   help="折叠后把每一处命中对象逐行列出（默认只列前 3 处）")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()

    if a.self_test:
        return cmd_selftest(a)
    if not a.project:
        p.print_help()
        return 2

    eps = parse_episodes(a.project)
    want = parse_episodes_arg(a.episode)
    if want:
        missing = sorted(n for n in want if n not in eps)
        if missing:
            print(f"✗ --episode 里的这些集在 scripts/ 找不到：{missing}"
                  f"（现有集号 {sorted(eps)[:12]}）", file=sys.stderr)
            return 2
        nums = sorted(want)
    elif a.all or not eps:
        nums = sorted(eps)
    else:
        nums = [max(eps)]

    issues, _ = check_project(a.project, nums)
    return print_report(issues, a.project, summary_only=a.summary_only,
                        fail_only=a.fail_only, verbose=a.verbose)


if __name__ == "__main__":
    sys.exit(main())
