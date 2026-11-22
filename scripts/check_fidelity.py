#!/usr/bin/env python3
"""check_fidelity.py — 改编保真门禁（每集一张证据表）

检查项（FAIL）：
  · fidelity/ep-NNN.json 存在、集号一致、没有孤儿清单
  · 清单里没有 `{{TODO_*}}` 残留槽（`ledger.py fill` 的骨架不算证据表；填完才继续往下核）
  · 每个剧本场景在清单里有对应条目（名称对得上）
  · scenes 的价值翻转 / 权力翻转填写；beats 3-5 条
  · facts 非空，类型合法，每条事实绑定的镜号真实存在
  · 剧本每句台词都有出处条目，清单里也没有剧本外的台词
  · 台词 mode 合法；非 verbatim 必须引原文
  · additions 只收 blocking/reaction/sound/transition 四类，必须有 basis
  · omissions 原因合法；moved 必须写 to_ep
  · 每条 source_quote / basis 都逐字回原文核对，对不上就是编戏
  · 原文读不到（没写 source_file / 路径不存在 / 空文件）时，有待核对的出处一律 FAIL
    ——「没核对」不等于「核对通过」；确无原文可投时用 --allow-unverified-source 显式放行，
      放行后降级为 WARN 且报表仍写「0/N 已核对」，不伪装成全绿

WARN：
  · 场景价值/权力不变但没标 static
  · 台账 must_keep_scenes 里点名、但清单里找不到
  · 连接补足数量超过镜数 2 倍
  · --allow-unverified-source 放行后，出处无从核对

用法：
    python check_fidelity.py --project ./我的项目
    python check_fidelity.py --project ./我的项目 --episode 7
    python check_fidelity.py --project ./我的项目 --episode 7,8 --summary-only
    python check_fidelity.py --project ./我的项目 --allow-unverified-source
    python check_fidelity.py --project ./我的项目 --self-test
"""

import argparse
import glob
import json
import os
import re
import sys

# 剧本格式契约唯一真源在同目录 drama_format.py；内置 python 的脚本模式 sys.path 不含脚本目录。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from drama_format import (DIALOGUE_RE, EP_RE, SLOT_RE, TIME_WORDS,  # noqa: E402
                         VOICE_ONLY, dialogue_markers, lip_state, norm_name)
import gate_waivers as gw                        # noqa: E402  带理由豁免（台账 overrides）
from gate_scope import parse_episodes_arg   # noqa: E402

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCENE_RE = re.compile(r"^【\s*场景\s*】\s*(.+)$")
SHOT_RE = re.compile(r"^【\s*镜\s*(\d{1,3})\s*】")
ACTION_RE = re.compile(r"^【\s*动作\s*】\s*(.*)$")

FACT_TYPES = {"event", "identity", "relationship", "ability", "rule", "evidence", "outcome", "setting"}
FIDELITY_MODES = {"verbatim", "paraphrase", "compression"}
DIALOGUE_MODES = {"verbatim", "split", "narration_to_dialogue", "monologue_to_vo"}
SOURCE_TYPES = {"dialogue", "narration", "monologue"}
ADDITION_TYPES = {"blocking", "reaction", "sound", "transition"}
OMISSION_REASONS = {"compression", "moved", "platform_safety", "user_request", "duplicate"}
MIN_QUOTE = 6
# basis/quote 前面常有人手写「原文：」「原著：」当标记——它不是原文的一部分，核对前剥掉
QUOTE_MARKER_RE = re.compile(r"^(?:原文|原著|正文|书里)\s*[：:]\s*")


def dialogue_provenance(who, state, quote):
    """口型态 → 保真清单的出处口径 `(mode, source_type)`；`(None, None)` = 真的要人填。

    状态是**格式事实**（`drama_format.lip_state` 从剧本括号注派生，模型写不得），所以口径
    也由它算，不让人在清单里再判一次：（心声）只能对原著的内心独白，无脸声音源的画外音
    只能对叙述——旧版一律 verbatim/dialogue，台账就成了「有人开口」的假证据。
    只有台词状态才需要看命中：原文里逐字找得到才敢写 verbatim。
    """
    if state == "inner":
        return ("monologue_to_vo", "monologue")
    if state == "vo" and norm_name(who) in VOICE_ONLY:
        return ("narration_to_dialogue", "narration")
    if quote:
        return ("verbatim", "dialogue")
    return (None, None)


def norm(s):
    """去空白与标点，只留文字/数字，用于台词与出处对照。"""
    return re.sub(r"[\W_]+", "", str(s or ""), flags=re.UNICODE)


def place_of(raw):
    """场景行 → 主体地名：去掉时间/内外词，保留「·」分隔的全路径。"""
    parts = [p.strip() for p in re.split(r"[·・]", re.sub(r"^【\s*场景\s*】", "", raw))]
    parts = [p for p in parts if p and norm_name(p) not in TIME_WORDS]
    return "·".join(parts) if parts else norm_name(raw)


def parse_episodes(path):
    """解析一个剧本文件里的所有集：{集号: {...}}

    `scene_blocks` 与 `scenes` 同序一一对应，额外保留每场的【镜】/【动作】/台词，
    供节拍认领核对；不是新格式，只是把已经读到的行留在内存里。
    """
    eps = {}
    cur = None
    block = None
    shot = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            m = EP_RE.match(line)
            if m:
                cur = {"num": int(m.group("num")), "title": (m.group("title") or "").strip(),
                       "scenes": [], "shots": [], "dialogues": [],
                       "scene_blocks": [], "speakers": set()}
                eps[cur["num"]] = cur
                block = shot = None
                continue
            if cur is None:
                continue
            sm = SCENE_RE.match(line)
            if sm:
                name = place_of(sm.group(1))
                cur["scenes"].append(name)
                block = {"name": name, "shots": [], "speakers": set()}
                cur["scene_blocks"].append(block)
                shot = None
                continue
            hm = SHOT_RE.match(line)
            if hm:
                no = int(hm.group(1))
                cur["shots"].append(no)
                if block is None:
                    block = {"name": "", "shots": [], "speakers": set()}
                    cur["scene_blocks"].append(block)
                shot = {"no": no, "actions": [], "lines": []}
                block["shots"].append(shot)
                continue
            am = ACTION_RE.match(line)
            if am:
                if shot is not None:
                    shot["actions"].append(am.group(1).strip())
                continue
            dm = DIALOGUE_RE.match(line)
            if dm and not line.startswith("【"):
                who = norm_name(dm.group("speaker"))
                if who:
                    # 第三个位置是口型状态（`lip_state`）：保真清单的 mode/source_type
                    # 由它派生——（心声）的台词在原著里是内心独白，不是谁说过的话。
                    cur["dialogues"].append((who, dm.group("line").strip(),
                                             lip_state(who, dialogue_markers(dm))))
                    cur["speakers"].add(who)
                    if block is not None:
                        block["speakers"].add(who)
                    if shot is not None:
                        shot["lines"].append(dm.group("line").strip())
    return eps


def load_scripts(project):
    eps = {}
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "*.md"))):
        if os.path.basename(fp).startswith("_"):
            continue
        for num, ep in parse_episodes(fp).items():
            if num in eps:
                eps[num]["dialogues"].extend(ep["dialogues"])
                eps[num]["scenes"].extend(ep["scenes"])
                eps[num]["shots"].extend(ep["shots"])
                eps[num]["scene_blocks"].extend(ep["scene_blocks"])
                eps[num]["speakers"].update(ep["speakers"])
            else:
                eps[num] = ep
    return eps


def count_pairs(items):
    out = {}
    for item in items:
        out[item] = out.get(item, 0) + 1
    return out


def match_scene(script_scene, manifest_scene):
    a, b = norm(script_scene), norm(manifest_scene)
    if not a or not b:
        return False
    return a in b or b in a


# ── 镜级节拍认领（P2）─────────────────────────────────────────────────────
#
# 只借 shuohao-skills 的「每个节拍至少被一个镜头认领」结构，不引入它的 beat 文法。
# 判据故意只出 WARN：中文同义/省略无法穷举，词表必然漏判；一旦 FAIL，正常改写会被
# 拦死，反而逼人把词表扩到「什么都算认领」。先收集真实负例，等词表与本仓语料对齐后
# 再讨论是否升级（升级前必须全量跑过已存集，确认零误报）。
#
# 覆盖边界：只锚定中文剧本的【动作】行与台词；英文 model/ep-*.json 不在本判据范围。
# 抽象情绪词（恐惧/愤怒/羞辱）不单独判；只有节拍里出现具体行为词（笑/瞪/咬牙/瞳孔/
# 颤/后退…）或引文时才可核，判不了的一律跳过，不制造 WARN。

PHYSICAL_GROUPS = (
    ("attack", ("斩", "劈", "砍", "刺", "扫", "挑", "挥", "击", "捅", "削", "划")),
    ("swing", ("挥", "甩", "舞", "抡")),
    ("grab", ("抓", "攥", "握", "掐", "拎", "擒", "扣")),
    ("push", ("推", "撞", "挤", "扑")),
    ("hit", ("拍", "扇", "抽", "掴", "砸", "敲", "撞")),
    ("kick", ("踢", "踹", "蹬")),
    ("point", ("戳", "指点", "指向", "指尖")),
    ("draw", ("拔剑", "出鞘", "抽剑")),
    ("step", ("踏", "迈", "退", "冲", "逼近", "踏出", "走出", "出雾")),
    ("block", ("堵", "挡", "拦", "围", "封")),
    ("punch", ("晃拳", "挥拳", "出拳", "晃", "拳面", "拳头")),
    ("wound", ("崩裂", "流血", "渗血", "血珠", "伤口", "血痕", "血")),
    ("tear", ("撕毁", "撕成", "撕碎", "撕")),
    ("slide", ("滑出", "滑落", "滑下", "滑")),
    ("expression_laugh", ("笑", "冷笑", "大笑", "讥笑")),
    ("expression_glare", ("瞪", "怒视")),
    ("expression_face", ("瞳孔", "眼神", "脸色", "苍白", "眼眶")),
    ("expression_jaw", ("咬牙", "咬肌", "下颌", "喉结", "鼻翼", "抿嘴", "皱眉")),
    ("expression_tremble", ("颤", "发抖", "后退")),
)

SPEECH_GROUPS = (
    ("refuse", ("拒绝", "不交", "不给", "不肯", "不签", "不答应")),
    ("declare", ("宣告", "宣布", "扬言", "喊", "吼", "叫", "开口", "一字一顿",
                 "说", "念", "读", "讲")),
    ("mock", ("嘲", "嘲讽", "冷笑", "讥笑", "讥讽", "笑他", "否定")),
    ("threat", ("威胁", "警告", "限", "逼", "催", "索要", "讨要", "之内")),
    ("ask", ("问", "质问", "追问")),
)

STOP_BIGRAMS = frozenset({
    "就是", "什么", "一个", "自己", "这里", "那里", "然后", "已经", "还是", "只是",
    "不是", "没有", "可以", "因为", "所以", "如果", "但是", "而且", "他们", "我们",
    "你们", "出来", "起来", "下来", "过去", "仍不", "第一", "当面",
})

STOP_CHARS = frozenset(
    "的了着过与和把被在向到从对为个名一次面他她它们仍不继续又再就才都也还是有无要会能可"
    "应该此这那其之而且并却便则即使给由于以用成做作起来去上下中里外前后旁侧边时候刻间众当")

_QUOTE_PATTERNS = (
    re.compile(r"「([^」]+)」"),
    re.compile(r"“([^”]+)”"),
    re.compile(r'"([^"]+)"'),
)


def _split_clauses(beat):
    """节拍 → 分句。引号里的逗号不切（「少废话，三息之内」是一个引文）。"""
    text = str(beat or "").strip()
    for sep in ("：", ":"):
        if sep in text:
            text = text.split(sep, 1)[1]
            break
    out, buf, depth = [], [], 0
    for ch in text:
        if ch in "「“‘":
            depth += 1
        elif ch in "」”":
            depth = max(0, depth - 1)
        if ch in "，,；;。" and depth == 0:
            seg = "".join(buf).strip()
            if seg:
                out.append(seg)
            buf = []
        else:
            buf.append(ch)
    seg = "".join(buf).strip()
    if seg:
        out.append(seg)
    return out


def _quotes_in(clause):
    out = []
    for pat in _QUOTE_PATTERNS:
        out += pat.findall(clause)
    return out


def _shared_terms(clause, evidence):
    c, e = norm(clause), norm(evidence)
    return {c[i:i + 2] for i in range(len(c) - 1)
            if c[i:i + 2] not in STOP_BIGRAMS and c[i:i + 2] in e}


def _find_group(clause, groups):
    """→ [(组名, 该组全部同义写法, 实际命中的写法)]。"""
    hits = []
    for name, variants in groups:
        matched = [v for v in variants if v in clause]
        if matched:
            hits.append((name, variants, matched))
    return hits


def _target_chars(clause, names):
    """去掉人物名与动作词后剩下的内容字；有「向/到/在/中」时只取标记之后的部分。

    动作词按两张词表**全量**剔除：一句「晃拳催丹」里「晃拳」是肢体、「催」是说话意图，
    只剔一边会把另一边误当成目标字，导致「剑尖」被当成「鼻尖」的等价物。
    """
    text = norm(clause)
    for n in names:
        text = text.replace(norm(n), "")
    for groups in (PHYSICAL_GROUPS, SPEECH_GROUPS):
        for _g, variants in groups:
            for v in variants:
                text = text.replace(norm(v), "")
    marks = list(re.finditer(r"[向到在中]", text))
    if marks:
        text = text[marks[-1].end():]
    return "".join(ch for ch in text if ch not in STOP_CHARS)


def _target_ok(tc, evidence):
    """单字目标必须命中；多字目标至少命中 2 个字。

    只命中一个「尖」不能把「戳到鼻尖」认到「剑尖指向」的镜头上。
    """
    if not tc:
        return True
    if len(tc) == 1:
        return tc in evidence
    return sum(1 for ch in tc if ch in evidence) >= 2


def _match_slot(clause, shots, hits, keys, names):
    """动作同义写法 + 目标内容字，两者都要命中同一个镜头。"""
    tc = _target_chars(clause, names)
    for s in shots:
        ev = "".join("".join(s.get(k) or []) for k in keys)
        ev2 = "".join("".join(s.get("actions") or []) + "".join(s.get("lines") or []))
        if not any(v in ev for _g, variants, _m in hits for v in variants):
            continue
        if not _target_ok(tc, ev) and not _target_ok(tc, ev2):
            continue
        hit_v = [v for _g, variants, _m in hits for v in variants if v in ev]
        return s.get("no"), "镜 %s 命中 %s%s" % (
            s.get("no"), "/".join(hit_v),
            "" if not tc else "；目标字 " + "/".join(ch for ch in tc if ch in ev2))
    return None, "分镜里找不到动作 %s 的同义写法" % "/".join(
        v for _g, _vs, m in hits for v in m)


NOUN_WINDOW = 12
_PHYS_VARIANTS = tuple(v for _g, vs in PHYSICAL_GROUPS for v in vs)


def _noun_terms(clause, evidence, names, skip_lead=False):
    """分句与证据文本共有的名词双字。人物名的任意双字片段都剔掉。

    「陆时衍」若只按整名剔除，它的双字片段「陆时」仍会被当成名词证据；
    分句里的人名不该证明分句自己。`skip_lead` 再剔分句开头的双字（通常是施动者）：
    「黑影翻墙」不能因为「黑影」出现在另一拍的动作镜头里就过检。
    """
    terms = {t for t in _shared_terms(clause, evidence)
             if not any(t in norm(n) for n in names)}
    if skip_lead:
        terms.discard(norm(clause)[:2])
    return terms


def _noun_anchor(clause, shots, names):
    """名词出现在镜头里 → 分句可核。可核不等于认领，认领另由 `_clause_claim` 判。"""
    for s in shots:
        ev = norm("".join(s.get("actions") or []) + "".join(s.get("lines") or []))
        if _noun_terms(clause, ev, names):
            return True
    return False


def _near_action(text, term):
    """名词在动作行里出现时，前后 NOUN_WINDOW 字内有没有独立的动作/表情词。

    名词只能当次要证据：打戏整段改成「两人对峙」后，台词里的「毒囊」「祠堂」
    仍然在，不能让分句凭这些名词过检。与名词自身重叠的命中不算旁证——「伤口」
    「血痕」这类本身就在词表里，否则名词自己就能证明自己。
    """
    for m in re.finditer(re.escape(term), text):
        lo = max(0, m.start() - NOUN_WINDOW)
        hi = min(len(text), m.end() + NOUN_WINDOW)
        window = text[lo:hi]
        for v in _PHYS_VARIANTS:
            if v == term:
                continue
            for vm in re.finditer(re.escape(v), window):
                a, b = lo + vm.start(), lo + vm.end()
                if a < m.end() and m.start() < b:
                    continue
                return True
    return False


def _clause_claim(clause, shots, names):
    """→ (是否认领, 依据类型, 说明)。"""
    qs = _quotes_in(clause)
    if qs:
        dialog = norm("".join("".join(s.get("lines") or []) for s in shots))
        miss = [q for q in qs if norm(q) not in dialog]
        if miss:
            return False, "quote", "引文未出现在台词里：%s" % "、".join(miss)
        # 引文外的具体动作/表情（「张超笑他『没用的废物』」里的「笑」）也要落在镜头上：
        # 只核引文的话，把「仰头大笑」改成「面无表情」仍然会过，表情就白丢了。
        # 只查物理/表情组，不查说话意图——「否定」「宣告」是节拍作者的解释词，
        # 分镜未必照抄，查了会把正常产出误报。
        residue = clause
        for q in qs:
            residue = residue.replace(q, "")
        actions = "".join("".join(s.get("actions") or []) for s in shots)
        for _g, variants, matched in _find_group(residue, PHYSICAL_GROUPS):
            if not any(v in actions for v in variants):
                return False, "quote", "引文外的动作/表情 %s 没有被镜头认领" % "/".join(matched)
        return True, "quote", "引文命中台词"

    speech = _find_group(clause, SPEECH_GROUPS)
    phys = _find_group(clause, PHYSICAL_GROUPS)
    # 说话型先查「动作+台词」；查不到再退到物理动作，覆盖「晃拳催丹」这类一句话里
    # 既有肢体又有说话意图的节拍。
    for how, hits, keys in (("speech", speech, ("actions", "lines")),
                            ("physical", phys, ("actions",))):
        if not hits:
            continue
        no, detail = _match_slot(clause, shots, hits, keys, names)
        if no is not None:
            return True, how, detail

    if speech or phys:
        tried = "/".join(v for _g, _vs, m in (speech + phys) for v in m)
        return False, "action", "分镜里找不到 %s 的动作或台词证据" % tried

    # 名词是次要证据：必须在【动作】行里命中，且同一镜头内该名词附近
    # （NOUN_WINDOW 字内）另有一个动作/表情词，才算旁证。只靠台词里的名词
    # （「毒囊」「祠堂」）或动作行里孤零零的名词，都不再算认领。
    for s in shots:
        actions = norm("".join(s.get("actions") or []))
        shared = _noun_terms(clause, actions, names, skip_lead=True)
        for term in sorted(shared):
            if _near_action(actions, term):
                return True, "noun", "镜 %s 名词 %s 与动作/表情相邻" % (s.get("no"), term)
    for s in shots:
        ev = norm("".join(s.get("actions") or []) + "".join(s.get("lines") or []))
        shared = _noun_terms(clause, ev, names)
        if shared:
            return False, "noun", "只有名词 %s，没有动作/表情旁证（名词只能作次要证据）" % "/".join(sorted(shared))
    return False, "noun", "分镜里找不到可对应的动作/名词"


def check_beat_claims(manifest, script_blocks):
    """对每个 scenes[].beats[] 检查对应场里的镜头有没有认领它。

    返回 [{"scene", "beat", "verifiable", "claimed", "fails", "details"}]，**不写 issues**，
    方便单测直接断言；WARN 由 check_episode 统一出。
    一场节拍里只要有一个可核分句没被认领，整拍就标 unclaimed；一个可核分句都没有的
    （纯抽象情绪/过场）计入 skipped，不制造 WARN。
    """
    names = set()
    for b in script_blocks:
        names |= set(b.get("speakers") or set())
    rows = []
    for sc in (manifest.get("scenes") or []):
        if not isinstance(sc, dict):
            continue
        sname = str(sc.get("script_scene") or "")
        block = None
        for b in script_blocks:
            if match_scene(b.get("name") or "", sname):
                block = b
                break
        beats = sc.get("beats")
        if block is None or not isinstance(beats, list):
            continue
        shots = block.get("shots") or []
        for beat in beats:
            if not str(beat).strip():
                continue
            details, fails, verifiable = [], [], 0
            for c in _split_clauses(beat):
                if (not _quotes_in(c)
                        and not _find_group(c, PHYSICAL_GROUPS)
                        and not _find_group(c, SPEECH_GROUPS)
                        and not _noun_anchor(c, shots, names)):
                    continue
                verifiable += 1
                ok, how, detail = _clause_claim(c, shots, names)
                details.append({"clause": c, "ok": ok, "how": how, "detail": detail})
                if not ok:
                    fails.append(c)
            rows.append({"scene": sname, "beat": str(beat), "verifiable": verifiable,
                         "claimed": verifiable > 0 and not fails,
                         "fails": fails, "details": details})
    return rows



def read_source(project, rel):
    """返回 (原文, 读不到时的原因)。读到但为空也算「读不到」。"""
    if not rel:
        return "", "清单没写 source_file"
    path = rel if os.path.isabs(rel) else os.path.join(project, rel)
    if not os.path.isfile(path):
        return "", f"{path} 不存在"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        return "", f"{path} 读不出来（{e.strerror or e}）"
    if not norm(text):
        return "", f"{path} 是空文件"
    return text, ""


_SENT_RE = re.compile(r"[^。！？!?…\n]+[。！？!?…]?")


def near_quotes(source_text, raw, limit=2):
    """给核不过的出处找原文里最像的句子：→ [(行号, 原句)]。

    模型写 basis 时最常见的是**转述**（「凝气丹」写成「丹药」），判据仍应 FAIL/WARN，
    但报错只给「找不到」会逼它回原文从头 grep。这里把候选摊开，定点改一处即可。
    """
    target = norm(raw)
    if not target or not source_text:
        return []
    import difflib
    scored = []
    for m in _SENT_RE.finditer(source_text):
        sent = m.group(0).strip()
        n = norm(sent)
        if len(n) < 6:
            continue
        if target in n:
            score = 1.0
        else:
            score = difflib.SequenceMatcher(None, target, n).ratio()
        if score >= 0.35:
            line = source_text.count("\n", 0, m.start()) + 1
            scored.append((score, line, sent[:80]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, seen = [], set()
    for _score, line, sent in scored:
        key = norm(sent)
        if key in seen:
            continue
        seen.add(key)
        out.append((line, sent))
        if len(out) >= limit:
            break
    return out


def _with_candidates(msg, source_text, raw):
    cands = near_quotes(source_text, raw)
    if not cands:
        return msg
    return msg + "；原文相近：" + " ｜ ".join(f"第 {ln} 行「{s}」" for ln, s in cands)


def check_episode(num, ep, manifest, project, issues, allow_unverified=False):
    """返回统计 dict；清单还是没填完的骨架时返回 None——不给它一行「✓」。"""
    stats = {"scenes": 0, "facts": 0, "dialogue": 0, "additions": 0,
             "quotes": 0, "quotes_ok": 0, "quotes_unverified": 0,
             "beats": 0, "beat_unclaimed": 0, "beats_skipped": 0}

    def bad(msg):
        issues.append(("FAIL", f"第 {num} 集：{msg}"))

    def warn(msg):
        issues.append(("WARN", f"第 {num} 集：{msg}"))

    if not isinstance(manifest, dict):
        bad("清单根节点必须是对象 {...}")
        return stats

    holes = sorted(set(SLOT_RE.findall(json.dumps(manifest, ensure_ascii=False))))
    if holes:
        bad(f"清单还有 {len(holes)} 处未填槽：{', '.join(holes[:8])}"
            f"{'…' if len(holes) > 8 else ''}——那是 `ledger.py fill` 留给你的判断位"
            f"（场次意图/节拍/事实出处）。骨架不是证据表：留着槽交上来，"
            f"这一门就是在替你没核对的内容打勾")
        # 返回 None 而不是 zeros：骨架不该在报表里得到一行「✓ 第 N 集」
        return None

    if manifest.get("episode") != num:
        bad(f"清单 episode={manifest.get('episode')!r}，与剧本第 {num} 集不一致")
    if not str(manifest.get("source_span") or "").strip():
        bad("缺 source_span（本集吃掉的原文范围）")

    source_rel = str(manifest.get("source_file") or "").strip()
    source_text, source_err = read_source(project, source_rel)
    source_norm = norm(source_text)

    def verify(raw):
        """一条出处：计入核对数，能核就核，核不过就 FAIL。"""
        q = QUOTE_MARKER_RE.sub("", str(raw or "").strip())
        if not q:
            return False
        stats["quotes"] += 1
        if not source_norm:
            return True                     # 稍后统一按「无从核对」处理，这里不重复报
        if norm(q) in source_norm:
            stats["quotes_ok"] += 1
            return True
        return False

    # ── 场次意图 ──
    scenes = manifest.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        bad("scenes 为空：每个【场景】都要有一条场次意图")
        scenes = []
    stats["scenes"] = len(scenes)

    used = set()
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            bad(f"scenes[{i}] 不是对象")
            continue
        name = sc.get("script_scene")
        if not str(name or "").strip():
            bad(f"scenes[{i}] 缺 script_scene")
            continue
        hit = None
        for j, s in enumerate(ep["scenes"]):
            if j not in used and match_scene(s, name):
                hit = j
                break
        if hit is None:
            bad(f"清单场景「{name}」在剧本里找不到对应【场景】")
        else:
            used.add(hit)
        for field in ("function", "objective", "obstacle", "tactic", "subtext", "source",
                      "value_start", "value_end"):
            if not str(sc.get(field) or "").strip():
                bad(f"场景「{name}」缺 {field}")
        beats = sc.get("beats")
        if not isinstance(beats, list) or not (3 <= len(beats) <= 5):
            bad(f"场景「{name}」的 beats 必须是 3-5 条（战术变化），实际 {len(beats) if isinstance(beats, list) else '非数组'}")
        elif any(not str(b).strip() for b in beats):
            bad(f"场景「{name}」有空白 beat")
        static = bool(sc.get("static"))
        if not static and str(sc.get("value_start") or "") == str(sc.get("value_end") or ""):
            bad(f"场景「{name}」价值从头到尾没变（{sc.get('value_start')}）：这场戏没有发生任何事；"
                f"纯过场请标 static 并写明理由")
        ps, pe = sc.get("power_start"), sc.get("power_end")
        if ps and pe and ps == pe and not static:
            warn(f"场景「{name}」权力几何没变（{ps}）：至少让一个人起身/后退/占出口，或标 static")

    for j, s in enumerate(ep["scenes"]):
        if j not in used:
            bad(f"剧本场景「{s}」在清单 scenes[] 里没有条目")

    # ── 镜级节拍认领（只 WARN）──
    # 为什么只 WARN：节拍是中文自由文本，同义/省略/倒装无法穷举；这条判据的词表只覆盖
    # 高频动作与说话意图，升级 FAIL 会把「换了个说法但没丢戏」的正常分镜拦死。先当探针
    # 收集真实负例，等误报清零并稳定一轮后再讨论升级；不要为了让本集变绿去扩词表。
    claims = check_beat_claims(manifest, ep.get("scene_blocks") or [])
    stats["beats"] = len(claims)
    for row in claims:
        if not row["verifiable"]:
            stats["beats_skipped"] += 1
            continue
        if row["claimed"]:
            continue
        stats["beat_unclaimed"] += 1
        detail = "；".join(
            f"「{d['clause']}」{d['detail']}" for d in row["details"] if not d["ok"])
        warn(f"〔码 fidelity.beat_unclaimed〕场景「{row['scene']}」节拍「{row['beat']}」"
             f"没有被镜头认领：{detail}")

    # ── 事实与出处 ──
    facts = manifest.get("facts")
    if not isinstance(facts, list) or not facts:
        bad("facts 为空：身份/关系/规则/证据/因果五把锁至少各留一条证据")
        facts = []
    stats["facts"] = len(facts)
    shot_set = set(ep["shots"])
    seen_ids = set()
    for i, f in enumerate(facts):
        if not isinstance(f, dict):
            bad(f"facts[{i}] 不是对象")
            continue
        fid = str(f.get("id") or "").strip()
        if not fid:
            bad(f"facts[{i}] 缺 id")
        elif fid in seen_ids:
            bad(f"facts id 重复：{fid}")
        seen_ids.add(fid)
        if f.get("type") not in FACT_TYPES:
            bad(f"facts[{fid or i}] type={f.get('type')!r} 不合法（{sorted(FACT_TYPES)}）")
        if not str(f.get("text") or "").strip():
            bad(f"facts[{fid or i}] 缺 text")
        q = str(f.get("source_quote") or "").strip()
        if norm(q) and len(norm(q)) < MIN_QUOTE:
            warn(f"facts[{fid or i}] source_quote 太短（<{MIN_QUOTE} 字），难以核对")
        if not q:
            bad(f"facts[{fid or i}] 缺 source_quote（出处）")
        if f.get("fidelity") not in FIDELITY_MODES:
            bad(f"facts[{fid or i}] fidelity={f.get('fidelity')!r} 不合法")
        shots = f.get("shots")
        if not isinstance(shots, list) or not shots:
            bad(f"facts[{fid or i}] 没绑镜号（shots）")
        else:
            missing = [s for s in shots if not isinstance(s, int) or s not in shot_set]
            if missing:
                bad(f"facts[{fid or i}] 绑了不存在的镜号 {missing}（本集镜号 {sorted(shot_set)}）")
        if q and not verify(q):
            bad(f"facts[{fid or i}] 的 source_quote 在原文里找不到：{q[:30]}")

    # ── 台词出处 ──
    script_pairs = [(norm_name(s), norm(t)) for s, t, _st in ep["dialogues"]]
    # 同一句台词在一集里可能被两个状态用过（先在画内说、又在画外补一句）——
    # 只在一侧登记会让门误报；出现冲突时按「不约束」处理，交给 ledger.py fill 重出。
    state_of = {}
    for s, t, st in ep["dialogues"]:
        key = (norm_name(s), norm(t))
        if key in state_of and state_of[key] != st:
            state_of[key] = ""
        else:
            state_of[key] = st
    script_count = count_pairs(script_pairs)
    man = manifest.get("dialogue")
    if not isinstance(man, list):
        if script_pairs:
            bad("dialogue 不是数组：剧本有台词就必须逐句登记出处")
        man = []
    stats["dialogue"] = len(man)
    man_pairs = []
    for i, d in enumerate(man):
        if not isinstance(d, dict):
            bad(f"dialogue[{i}] 不是对象")
            continue
        who, line = norm_name(d.get("speaker")), norm(d.get("line"))
        if not who or not line:
            bad(f"dialogue[{i}] 缺 speaker 或 line")
            continue
        man_pairs.append((who, line))
        if d.get("mode") not in DIALOGUE_MODES:
            bad(f"台词「{d.get('speaker')}：{d.get('line')}」mode={d.get('mode')!r} 不合法"
                f"（{sorted(DIALOGUE_MODES)}）")
        st = d.get("source_type") or "dialogue"
        if st not in SOURCE_TYPES:
            bad(f"台词「{d.get('speaker')}：{d.get('line')}」source_type={st!r} 不合法")
        # 口型态 → 出处口径：剧本标了（心声）的台词，原著里只有内心独白可对，
        # 不能登记成「谁说过的话」。旧版全篇 verbatim/dialogue，于是台账说有人开口、
        # 画面写着闭嘴——两份证据互相矛盾时没人能指出是哪一份在造假。
        vstate = state_of.get((who, line)) or ""
        if vstate == "inner" and (d.get("mode") != "monologue_to_vo" or st != "monologue"):
            bad(f"台词「{d.get('speaker')}：{d.get('line')}」在剧本里是（心声），"
                f"清单里 mode/source_type 必须是 monologue_to_vo/monologue"
                f"（拿到 {d.get('mode')!r}/{st!r}）")
        elif (vstate == "vo" and who in VOICE_ONLY
              and (d.get("mode") != "narration_to_dialogue" or st != "narration")):
            bad(f"台词「{d.get('speaker')}：{d.get('line')}」是无脸声音源（{who}）的画外音，"
                f"清单里 mode/source_type 必须是 narration_to_dialogue/narration"
                f"（拿到 {d.get('mode')!r}/{st!r}）——旁白的话不是原著里谁说的话")
        q = str(d.get("source_quote") or "").strip()
        if not q:
            bad(f"台词「{d.get('speaker')}：{d.get('line')}」缺 source_quote（原著出处）")
        elif (norm(q) and len(norm(q)) < MIN_QUOTE
              and not (d.get("mode") == "verbatim" and line and line in norm(q))):
            # 原句照抄的短台词（「都错了。」）不必凑长，长到能核对是转述/改写才需要的
            # line 已是上面 norm(d["line"]) 的结果；verbatim 且台词是出处子串 → 短也算核对过
            warn(f"台词「{d.get('speaker')}：{d.get('line')}」source_quote 太短，难以核对")
        if d.get("mode") == "split" and not re.match(r"^\d+/\d+$", str(d.get("part") or "")):
            warn(f"台词「{d.get('speaker')}：{d.get('line')}」是 split，建议写 part 如 1/2")
        # verbatim：剧本台词必须是出处的逐字子串。出处常带引导语（「林晚说：我不签。」），
        # 台词只取说话内容，所以判「包含」不判「相等」——相等会把带引导语的合法出处全判死。
        # 编造仍被抓：台词里只要出现原文没有的词（如「机缘」），就不可能是出处的子串。
        if d.get("mode") == "verbatim":
            nq = norm(q)
            if line and nq and line not in nq:
                bad(f"台词「{d.get('speaker')}：{d.get('line')}」标了 verbatim，但剧本台词不是出处的逐字子串"
                    f"（改过词/删过字/编了原文没有的词）")
        if q and not verify(q):
            bad(_with_candidates(
                f"台词「{d.get('speaker')}：{d.get('line')}」的 source_quote 在原文里找不到：{q[:30]}",
                source_text, q))

    man_count = count_pairs(man_pairs)
    for pair, n in script_count.items():
        if man_count.get(pair, 0) < n:
            bad(f"剧本台词没登记出处（{n - man_count.get(pair, 0)} 句）：{pair[0]}：{pair[1][:30]}")
    for pair, n in man_count.items():
        if script_count.get(pair, 0) < n:
            bad(f"出处表里的台词在剧本里找不到（疑似编台词）：{pair[0]}：{pair[1][:30]}")

    # ── 连接补足 ──
    adds = manifest.get("additions") or []
    if not isinstance(adds, list):
        bad("additions 必须是数组")
        adds = []
    stats["additions"] = len(adds)
    if len(adds) > max(2, len(shot_set) * 2):
        warn(f"additions 有 {len(adds)} 条，超过镜数的 2 倍：连接补足太多，原著的戏被挤掉了")
    for i, a in enumerate(adds):
        if not isinstance(a, dict):
            bad(f"additions[{i}] 不是对象")
            continue
        typ = a.get("type")
        if typ not in ADDITION_TYPES:
            bad(f"additions[{i}] type={typ!r} 不合法：只能补 {sorted(ADDITION_TYPES)}，"
                f"不能新增事件/台词/身份/证据")
        if not str(a.get("text") or "").strip():
            bad(f"additions[{i}] 缺 text")
        basis = str(a.get("basis") or "").strip()
        if len(norm(basis)) < MIN_QUOTE:
            bad(f"additions[{i}] 缺 basis（原文依据），不能写「为了节奏」")
        shots = a.get("shots")
        if not isinstance(shots, list) or not shots:
            bad(f"additions[{i}] 没绑镜号（shots）")
        else:
            missing = [s for s in shots if not isinstance(s, int) or s not in shot_set]
            if missing:
                bad(f"additions[{i}] 绑了不存在的镜号 {missing}")
        if basis and not verify(basis):
            warn(_with_candidates(
                f"additions[{i}] 的 basis 在原文里找不到（如为概述可忽略）：{basis[:30]}",
                source_text, basis))

    # ── 省略 ──
    oms = manifest.get("omissions") or []
    if not isinstance(oms, list):
        bad("omissions 必须是数组")
        oms = []
    for i, o in enumerate(oms):
        if not isinstance(o, dict):
            bad(f"omissions[{i}] 不是对象")
            continue
        if not str(o.get("text") or "").strip():
            bad(f"omissions[{i}] 缺 text")
        reason = o.get("reason")
        if reason not in OMISSION_REASONS:
            bad(f"omissions[{i}] reason={reason!r} 不合法（{sorted(OMISSION_REASONS)}）")
        if reason == "moved":
            if not isinstance(o.get("to_ep"), int) or o.get("to_ep") <= 0:
                bad(f"omissions[{i}] 标了 moved，但没写 to_ep（挪到第几集）")
        elif o.get("to_ep") is not None:
            warn(f"omissions[{i}] 不是 moved，却写了 to_ep")

    if stats["quotes"] and not source_norm:
        stats["quotes_unverified"] = stats["quotes"]
        msg = (f"{stats['quotes']} 条 source_quote/basis 一条都没核对——原文读不到：{source_err}。"
               f"「没核对」不等于「核对通过」，这条静默放行就是编戏的口子："
               f"用 novel_index.py 把原著切成 chapters/ch-NNN.txt，"
               f"再在本集清单的 source_file 写对路径")
        if allow_unverified:
            warn(msg + "（已用 --allow-unverified-source 显式放行，报表仍记 0/N 已核对）")
        else:
            bad(msg)

    return stats


def load_manifest(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), ""
    except json.JSONDecodeError as e:
        return None, f"JSON 损坏：第 {e.lineno} 行第 {e.colno} 列，{e.msg}"
    except OSError as e:
        return None, str(e)


def check_project(project, only=None, allow_unverified=False, want=None):
    """want={7,8} 时只核对这些集；**孤儿清单与 must_keep_scenes 仍按全集判**，
    作用域只缩小「这次要核对的集」，不缩小判据。"""
    issues = []
    eps = load_scripts(project)
    if not eps:
        issues.append(("FAIL", "scripts/ 里找不到任何「## 第 N 集」"))
        return issues, {}

    nums = [only] if only else sorted(eps)
    if want is not None:
        nums = [n for n in nums if n in want]
        if not nums:
            issues.append(("FAIL", f"--episode {sorted(want)} 在本项目里没有任何剧本"
                                   f"（现有集号 {sorted(eps)[:12]}）"))
            return issues, {}
    if only and only not in eps:
        issues.append(("FAIL", f"scripts/ 里找不到第 {only} 集"))
        return issues, {}

    fdir = os.path.join(project, "fidelity")
    manifests = {}
    for fp in sorted(glob.glob(os.path.join(fdir, "ep-*.json"))):
        m = re.match(r"ep-(\d{1,4})\.json$", os.path.basename(fp))
        if not m:
            continue
        num = int(m.group(1))
        if num not in eps and not only:
            issues.append(("FAIL", f"孤儿保真清单：fidelity/{os.path.basename(fp)}，剧本里没有第 {num} 集"))
            continue
        data, err = load_manifest(fp)
        if err:
            issues.append(("FAIL", f"第 {num} 集保真清单无法读取：{err}"))
            continue
        if not isinstance(data, dict):
            # 清单写成 [...] 时后面全靠 .get，不拦住就是一串 Traceback
            issues.append(("FAIL", f"第 {num} 集保真清单根节点应是对象 {{...}}，"
                                   f"实际是 {type(data).__name__}（模板见 fidelity/_模板.json）"))
            continue
        manifests[num] = data

    stats = {}
    for num in nums:
        if num not in manifests:
            issues.append(("FAIL", f"第 {num} 集缺 fidelity/ep-{num:03d}.json——"
                                   f"没有出处表就无法证明没编戏（模板见 fidelity/_模板.json）"))
            continue
        stats[num] = check_episode(num, eps[num], manifests[num], project, issues, allow_unverified)
    stats = {n: s for n, s in stats.items() if s is not None}

    # 台账点名必须保留的名场面
    lj = os.path.join(project, "ledger.json")
    ledger = None
    if os.path.isfile(lj):
        try:
            with open(lj, encoding="utf-8") as f:
                ledger = json.load(f)
        except (ValueError, OSError) as e:
            # 读不出台账就不能核对「名场面有没有被改没」——静默 {} 等于把这道门当过了
            issues.append(("FAIL", f"ledger.json 读不出来（{e}）——must_keep_scenes 无法核对，"
                                   f"别当成已通过；先修好台账（可用 ledger.py status 自检）"))
            ledger = None
        if ledger is not None and not isinstance(ledger, dict):
            issues.append(("FAIL", f"ledger.json 根节点应是对象，实际是 {type(ledger).__name__}"
                                   f"——must_keep_scenes 无法核对"))
            ledger = None
    keeps = (ledger or {}).get("must_keep_scenes") or []
    if keeps:
        hay = ""
        for num in nums:
            man = manifests.get(num)
            if not isinstance(man, dict):
                continue
            hay += json.dumps(man.get("scenes", []), ensure_ascii=False)
            hay += json.dumps(man.get("facts", []), ensure_ascii=False)
        hay_n = norm(hay)
        for item in keeps:
            text = item.get("text") if isinstance(item, dict) else item
            text = str(text or "").strip()
            if text and norm(text) not in hay_n:
                issues.append(("WARN", f"台账 must_keep_scenes 点名「{text}」，但保真清单里找不到对应场次/事实"))
    return gw.apply(project, "fidelity", issues), stats


def print_report(issues, stats, summary_only=False):
    fails = sum(1 for lv, _ in issues if lv == "FAIL")
    warns = sum(1 for lv, _ in issues if lv == "WARN")
    waived = sum(1 for lv, _ in issues if lv == "WAIVED")
    if not summary_only:
        for num in sorted(stats):
            s = stats[num]
            print(f"✓ 第 {num} 集  场景 {s['scenes']} · 事实 {s['facts']} · 台词 {s['dialogue']}"
                  f" · 补足 {s['additions']} · 节拍 {s['beats']}（未认领 {s['beat_unclaimed']}）"
                  + (f" · 出处核对 {s['quotes_ok']}/{s['quotes']}（{s['quotes_unverified']} 条无原文可核）"
                     if s["quotes_unverified"] else f" · 出处核对 {s['quotes_ok']}/{s['quotes']}"))
    elif not issues and stats:
        ok = sum(s["quotes_ok"] for s in stats.values())
        q = sum(s["quotes"] for s in stats.values())
        bu = sum(s["beat_unclaimed"] for s in stats.values())
        print(f"✓ 保真 {len(stats)} 集全过（出处核对 {ok}/{q} · beat_unclaimed={bu}）")
    for lv, msg in issues:
        mark = {"FAIL": "✗", "WAIVED": "◐"}.get(lv, "⚠")
        code = f"  〔码 {gw.code_for('fidelity', msg)}〕" if lv == "FAIL" else ""
        print(f"{mark} {msg}{code}")
    print(f"\n合计 {len(stats)} 集 · FAIL {fails} · WARN {warns}"
          + (f" · 已豁免 {waived}" if waived else ""))
    if fails:
        print("⛔ 保真门禁 FAIL：先补出处或删掉无出处的内容，再交付。")
        return 1
    unverified = sum(s["quotes_unverified"] for s in stats.values())
    if waived:
        print(f"◐ {waived} 条保真判据带理由豁免（台账 overrides 里可查），这不等于「已核对」。")
    if unverified:
        print(f"⚠ 保真门禁放行，但 {unverified} 条出处没回原文核对过——这不等于「已验证」，成片前必须补原文。")
    elif not waived:
        print("✓ 保真门禁通过：每句台词、每个关键事实都有出处且已回原文核对。")
    return 0


def cmd_selftest(_a):
    import copy
    import tempfile

    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "scripts"))
    os.makedirs(os.path.join(d, "fidelity"))
    script = (
        "## 第 1 集 · 祠堂撕婚\n\n"
        "【场景】陆家祠堂 · 日 · 内\n\n"
        "【镜 1】中景 ｜ 固定 ｜ 4s\n"
        "【动作】林晚站在台阶下，手里攥着婚书。\n"
        "林晚：我不签。\n\n"
        "【镜 2】特写 ｜ 缓推 ｜ 4s\n"
        "【动作】陆时衍把婚书抽走，撕成两半。\n"
        "陆时衍：签了，我们两清。\n\n"
        "【镜 3】特写 ｜ 固定 ｜ 4s\n"
        "【动作】林晚垂下眼，盯着他让开的那半步。\n"
        "（心声）林晚：他避开的不是我的手。\n\n"
        "【镜 4】全景 ｜ 固定 ｜ 4s\n"
        "【动作】门外梆子响了一声。\n"
        "（画外）旁白：三更了，祠堂还没散。\n\n"
        "【集末钩子】碎纸里滑出一张照片。\n"
    )
    open(os.path.join(d, "scripts", "ep-001.md"), "w", encoding="utf-8").write(script)
    source = ("他把婚书抽过去，当着她的面撕成两半。\n林晚说：我不签。\n陆时衍说：签了，我们两清。\n"
              "她心里只剩一句：他避开的不是我的手。\n"
              "梆子敲过三下，祠堂里的人还没散尽。")
    os.makedirs(os.path.join(d, "chapters"))
    open(os.path.join(d, "chapters", "ch-001.txt"), "w", encoding="utf-8").write(source)

    good = {
        "episode": 1, "chapter": 1, "chapter_title": "祠堂撕婚",
        "source_file": "chapters/ch-001.txt", "source_span": "第1章前半",
        "scenes": [{
            "script_scene": "陆家祠堂", "function": "当众退婚", "value_start": "被支配",
            "value_end": "握有筹码", "objective": "保住婚书", "obstacle": "陆时衍当众施压",
            "tactic": "先拒签再逼问", "subtext": "她要一个公开的说法",
            "beats": ["起势：要婚书", "加压：当众撕毁", "转折：照片滑出"],
            "power_start": "陆高林低", "power_end": "两人对峙", "static": False,
            "source": "第1章前半"
        }],
        "facts": [{
            "id": "F1", "type": "event", "text": "陆时衍当众撕毁婚书",
            "source_quote": "他把婚书抽过去，当着她的面撕成两半。", "shots": [2],
            "fidelity": "verbatim"
        }],
        "dialogue": [
            {"speaker": "林晚", "line": "我不签。", "mode": "verbatim",
             "source_quote": "林晚说：我不签。", "source_type": "dialogue"},
            {"speaker": "陆时衍", "line": "签了，我们两清。", "mode": "verbatim",
             "source_quote": "陆时衍说：签了，我们两清。", "source_type": "dialogue"},
            # 口径由剧本括号注派生（`dialogue_provenance`）：心声对独白，无脸声音源的画外对叙述
            {"speaker": "林晚", "line": "他避开的不是我的手。", "mode": "monologue_to_vo",
             "source_quote": "她心里只剩一句：他避开的不是我的手。", "source_type": "monologue"},
            {"speaker": "旁白", "line": "三更了，祠堂还没散。", "mode": "narration_to_dialogue",
             "source_quote": "梆子敲过三下，祠堂里的人还没散尽。", "source_type": "narration"},
        ],
        "additions": [{
            "type": "reaction", "text": "林晚盯着那两半纸",
            "basis": "原文：她盯着落在地上的碎纸。", "shots": [2]
        }],
        "omissions": [{"text": "族老寒暄两句", "reason": "compression"}]
    }
    mpath = os.path.join(d, "fidelity", "ep-001.json")

    def put(m):
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=2)

    def rc():
        issues, _ = check_project(d)
        return 1 if any(lv == "FAIL" for lv, _ in issues) else 0, issues

    put(good)
    code, issues = rc()
    assert code == 0, f"合规清单应通过：{issues}"

    # 1) 剧本台词没出处
    m = copy.deepcopy(good); m["dialogue"] = m["dialogue"][:1]; put(m)
    code, issues = rc(); assert code == 1 and any("没登记出处" in x for _, x in issues), issues

    # 2) 出处表编了剧本外的台词
    m = copy.deepcopy(good); m["dialogue"].append(
        {"speaker": "林晚", "line": "你欠我的。", "mode": "verbatim",
         "source_quote": "你欠我的。", "source_type": "dialogue"}); put(m)
    code, issues = rc(); assert code == 1 and any("疑似编台词" in x for _, x in issues), issues

    # 3) 新增事件
    m = copy.deepcopy(good); m["additions"][0]["type"] = "event"; put(m)
    code, issues = rc(); assert code == 1 and any("不合法" in x for _, x in issues), issues

    # 4) 绑了不存在的镜号
    m = copy.deepcopy(good); m["facts"][0]["shots"] = [99]; put(m)
    code, issues = rc(); assert code == 1 and any("不存在的镜号" in x for _, x in issues), issues

    # 5) 价值没变且没标 static
    m = copy.deepcopy(good); m["scenes"][0]["value_end"] = m["scenes"][0]["value_start"]; put(m)
    code, issues = rc(); assert code == 1 and any("没有发生任何事" in x for _, x in issues), issues

    # 6) 原文找不到出处
    m = copy.deepcopy(good); m["facts"][0]["source_quote"] = "他把婚书烧了。"; put(m)
    code, issues = rc(); assert code == 1 and any("找不到" in x for _, x in issues), issues

    # 6b) 没写 source_file：有出处要核对 → FAIL（旧版在这里静默放行，是假绿的主口子）
    m = copy.deepcopy(good); m["source_file"] = ""; put(m)
    code, issues = rc()
    assert code == 1 and any("一条都没核对" in x for _, x in issues), issues
    # 6c) 显式放行：降为 WARN，退出码 0，但报表必须记「未核对」而不是伪装全绿
    issues, st = check_project(d, allow_unverified=True)
    assert not any(lv == "FAIL" for lv, _ in issues), issues
    assert any(lv == "WARN" and "一条都没核对" in x for lv, x in issues), issues
    assert st[1]["quotes_unverified"] == st[1]["quotes"] > 0, st
    # 6d) source_file 指向不存在的文件 → 同样是 FAIL
    m = copy.deepcopy(good); m["source_file"] = "chapters/nope.txt"; put(m)
    code, issues = rc()
    assert code == 1 and any("不存在" in x for _, x in issues), issues
    put(good)
    code, issues = rc(); assert code == 0, f"合规清单应通过：{issues}"

    # 6e) 反例：`ledger.py fill` 的骨架（残留 {{TODO_*}} 槽）必须 FAIL，且不许出 stats——
    #     骨架的每个字段都非空，逐字段核会一路打勾；不留这道口子，半成品就伪装成了证据表
    m = copy.deepcopy(good)
    m["scenes"][0]["objective"] = "{{TODO_S1_OBJECTIVE}}"
    m["dialogue"][1]["source_quote"] = "{{TODO_QUOTE_2}}"
    put(m)
    code_slot, issues_slot = rc()
    assert code_slot == 1 and any(lv == "FAIL" and "未填槽" in x for lv, x in issues_slot), \
        f"残留槽的骨架没被抓住：{issues_slot}"
    _i2, st_slot = check_project(d)
    assert 1 not in st_slot, f"骨架不该有 stats（那会让报表读起来像核过）：{sorted(st_slot)}"
    put(good)
    code, issues = rc()
    assert code == 0, f"填完槽应回到合规：{issues}"

    # 6f) verbatim 判据：台词必须是出处的逐字子串。出处带引导语（「林晚说：我不签。」）合法放行，
    #     但台词里多一个原文没有的词就要抓住——旧判据是「完全相等」，逼着把引导语塞进台词行。
    m = copy.deepcopy(good)
    m["dialogue"][0]["line"] = "我不签字。"          # 比出处多一个「字」
    put(m)
    code, issues = rc()
    assert code == 1 and any("逐字子串" in x for _, x in issues), \
        f"verbatim 台词加了原文没有的字却没 FAIL：{issues}"
    m = copy.deepcopy(good)
    m["dialogue"][0]["source_quote"] = "陆时衍说：签了，我们两清。"   # 出处在原文里，但对不上这句台词
    put(m)
    code, issues = rc()
    assert code == 1 and any("逐字子串" in x for _, x in issues), \
        f"出处与台词不符却没 FAIL：{issues}"
    assert not any("source_quote 在原文里找不到" in x for _, x in issues), \
        f"这条出处在原文里，不该同时报找不到：{issues}"
    put(good)
    code, issues = rc()
    assert code == 0, f"带引导语的 verbatim 出处应放行：{issues}"

    # 7) 场景名对不上
    m = copy.deepcopy(good); m["scenes"][0]["script_scene"] = "城门口"; put(m)
    code, issues = rc(); assert code == 1 and any("找不到对应" in x for _, x in issues), issues

    # 8) moved 没写 to_ep
    m = copy.deepcopy(good); m["omissions"] = [{"text": "夜探", "reason": "moved"}]; put(m)
    code, issues = rc(); assert code == 1 and any("to_ep" in x for _, x in issues), issues

    # 9) 缺清单
    os.remove(mpath)
    code, issues = rc(); assert code == 1 and any("缺 fidelity" in x for _, x in issues), issues

    # 10) 台账点名核对读不出来 → FAIL（静默 {} 等于把这道门当成通过）
    put(good)
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        f.write('{"must_keep_scenes": [{"text": "祠堂撕婚"}],}')     # 尾逗号
    code, issues = rc()
    assert code == 1 and any("ledger.json 读不出来" in x for _, x in issues), issues
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"must_keep_scenes": ["当众退婚", "根本没写过的名场面"]}, f, ensure_ascii=False)
    code, issues = rc()
    assert code == 0 and any("must_keep_scenes 点名「根本没写过的名场面」" in x for lv, x in issues
                             if lv == "WARN"), f"点名的场面缺失应 WARN 但不 FAIL：{issues}"
    assert not any("当众退婚" in x for _, x in issues), f"清单里有的场面不该再点名：{issues}"

    # 11) 清单根节点是数组 → FAIL 说清，不许 AttributeError
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump([1, 2], f)
    code, issues = rc()
    assert code == 1 and any("根节点应是对象" in x for _, x in issues), issues
    assert not any("Traceback" in x for _, x in issues), issues

    # 11.5) 出处口径跟着口型态走（D17）：清单把（心声）写成「谁说过的话」必须 FAIL。
    #        旧版全篇 verbatim/dialogue——台账说有人开口、画面写着闭嘴，两份证据互相矛盾。
    m = copy.deepcopy(good)
    m["dialogue"][2] = dict(m["dialogue"][2], mode="verbatim", source_type="dialogue")
    put(m); code, issues = rc()
    assert code == 1 and any("monologue_to_vo/monologue" in x for _, x in issues), \
        f"（心声）登记成 verbatim/dialogue 却没报错：{issues}"
    m = copy.deepcopy(good)
    m["dialogue"][3] = dict(m["dialogue"][3], mode="verbatim", source_type="dialogue")
    put(m); code, issues = rc()
    assert code == 1 and any("narration_to_dialogue/narration" in x for _, x in issues), \
        f"无脸声音源的画外登记成原著台词却没报错：{issues}"
    put(good); code, issues = rc()
    assert code == 0, f"口径与口型态一致时该放行：{issues}"

    # 12) 作用域：不在本次范围的集不核对，但「缺清单」这类孤儿问题仍要能被全量跑抓到
    put(good)                                       # 第 11 步把清单写成了数组，先恢复
    open(os.path.join(d, "scripts", "ep-002.md"), "w", encoding="utf-8").write(
        "## 第 2 集 · 后一章\n\n【场景】祠堂 · 夜 · 内\n")
    issues_all, stats_all = check_project(d)                      # 不带作用域：第 2 集缺清单要 FAIL
    assert any("第 2 集缺 fidelity" in x for lv, x in issues_all), \
        f"全量跑必须抓到第 2 集缺清单：{issues_all}"
    assert 1 in stats_all and 2 not in stats_all, \
        f"第 2 集缺清单，全量跑不该给它出 stats：{sorted(stats_all)}"
    issues_sc, stats_sc = check_project(d, want={1})             # --episode 1：不碰第 2 集
    assert not any("第 2 集" in x for lv, x in issues_sc), \
        f"作用域内不该核对第 2 集：{issues_sc}"
    assert list(stats_sc) == [1], f"stats 只含本次作用域：{list(stats_sc)}"
    issues_bad, _ = check_project(d, want={99})
    assert any("没有任何剧本" in x for lv, x in issues_bad), "--episode 打错集号必须出声，不许静默全绿"
    assert parse_episodes_arg("7,8") == {7, 8} and parse_episodes_arg(None) is None

    print("✓ self-test 通过（合规清单 / 台词缺失 / 编台词 / 新增事件 / 假镜号 / 价值不变 / 假出处 / "
          "无原文即 FAIL / 显式放行记未核对 / 原文路径失效 / 场景不符 / moved 缺集号 / 缺清单 / "
          "坏台账点名核对出声 / 清单类型不对 / 作用域不漏查 / fill 骨架的残留槽不出✓ / "
          "verbatim 台词须是出处逐字子串 / 出处口径跟口型态）")
    return 0


def main():
    p = argparse.ArgumentParser(description="改编保真门禁（每集一张证据表）")
    p.add_argument("--project", default=".")
    p.add_argument("--episode", help="只核对这些集（逗号分隔，如 7 或 7,8）；不传=全项目")
    p.add_argument("--summary-only", action="store_true",
                   help="全绿时只出一行汇总（判定与退出码不变）")
    p.add_argument("--allow-unverified-source", action="store_true",
                   help="原文确实拿不到时放行「无从核对」的出处（降级为 WARN；"
                        "报表仍显示 n/N 未核对，不等于已验证）")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()

    if a.self_test:
        return cmd_selftest(a)
    if not os.path.isdir(a.project):
        print(f"✗ 项目目录不存在：{a.project}", file=sys.stderr)
        import ledger                                 # 统一文案：先指回上级的项目根与近邻同名项目，
        ledger.no_ledger(a.project)                   # 再劝人 init——盲 init 会把老项目的进度与资产作废
        return 2
    want = parse_episodes_arg(a.episode)
    issues, stats = check_project(a.project, None, a.allow_unverified_source, want)
    return print_report(issues, stats, summary_only=a.summary_only)


if __name__ == "__main__":
    sys.exit(main())
