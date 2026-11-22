#!/usr/bin/env python3
"""check_dialogue.py — 台词拟人化只读探测（纯标准库）

回答一个问题：**这些台词像不像人说的**。只覆盖可判定的六类子集：

  A 书面虚词      台词里出现「是否/因此/从而/…/进行」→ WARN（并给本集命中密度）
  B 长句无停顿    单句 ≥20 字且句内没有任何停顿标点 → WARN
  C 对话段零语气词 同一场景的台词 ≥40 字且语气词数为 0 → WARN
  D 称呼漂移      同一说话人称呼同一族亲属/关系用了多种写法（妈/母亲/娘…）→ WARN
  E 称呼未登记    项目存在 address_ledger.json 时：对照台账找出未登记的规范写法 → WARN
                  （无台账/台账损坏一律不启用，避免误伤；损坏要在报告里说明，不许静默空转）
  F 心声第三人称  带（心声）/（内心）/（独白）标记的台词里出现说话人本名、且全句
                  没有第一人称代词 → WARN（心声必须第一人称；闭口由编译层派生）

**只报不改**：本脚本全部结论都是 WARN，不阻断、不改写台词，退出码永远是 0
（路径不存在/用法错误才是 2）。下游有「台词逐字保留」铁律，改台词必须回
台词过站（`references/dialogue-doctor.md` §五）。本脚本**不并入** `verify_all` 的 FAIL 集。

**处方层**：每条命中带 `fix_hint`（≤3 条候选改法，`references/dialogue-prescription.md`）。
处方只**换说法**、不**加信息**——任何原著没有的事实（谁做的/为什么/后来怎样）一律落
`open_questions`，不许借「口语化」进正文；改写仍由人确认，机检不新增 FAIL。

判定口径的边界（诚实声明）：
  · 「有没有人味」无法机检。这里只探测可判定的子集，不能替代人工过站。
  · 虚词只扫**台词文本**，不扫场景/动作/语气注（古装剧本的场景描述可以用书面语）。
  · 古装/文言对白、宣判段等刻意书面段落会天然命中 A/B/C——它们是**提示**，不是缺陷，
    人工复核后按段豁免（`references/dialogue-doctor.md` §五）。
  · 赛道③（解说类旁白）按 laoli 口径整体豁免 A/B/C；D 仍保留。

用法（`<技能目录>` = 本脚本所在目录）：
    python <技能目录>/check_dialogue.py --project <项目目录>          # 查 <项目>/scripts/ 全部 ep-*.md
    python <技能目录>/check_dialogue.py --project <项目目录> --json   # 有 address_ledger.json 时自动启用 E 类
    python <技能目录>/check_dialogue.py <文件或目录>
    python <技能目录>/check_dialogue.py <文件> --track 3               # 解说旁白赛道：豁免 A/B/C
    python <技能目录>/check_dialogue.py <文件> --long-min 24 --flat-min 50
    python <技能目录>/check_dialogue.py <文件> --json                  # 给下游读的结构化结果
    python <技能目录>/check_dialogue.py --self-test

退出码：0 正常（有 WARN 也是 0，只报不改）· 2 用法错误或路径不存在
"""

import argparse
import glob
import json
import os
import re
import sys

# 剧本格式契约的唯一真源在 drama_format.py；脚本模式下 sys.path 不含脚本目录，自己补。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from drama_format import EP_RE, DIALOGUE_RE, dialogue_markers, lip_state  # noqa: E402

# Windows GBK 控制台/管道没有 ✓⚠，重定向输出会 UnicodeEncodeError——统一转 UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCENE_RE = re.compile(r"^【\s*场景\s*】")
HOOK_RE = re.compile(r"^【\s*集末钩子\s*】")

# ── 判据与阈值（本文件的唯一真源；改这里，文档与 prompt_rules 跟着引用）──────────
# A 类：现代剧口语台词里不会出现的书面虚词（laoli `dialogue-naturalization.md` §2.2）。
BOOKISH_WORDS = ("是否", "因此", "从而", "鉴于", "予以", "加以", "可否", "何以",
                 "颇为", "甚为", "以及", "然而", "由于", "进行")
# B 类：句内停顿标点。句末标点先切句，所以这里只判「句内」。
SENT_END_MARKS = "。！？!?…"
PAUSE_INNER_MARKS = "，、；：—…"
LONG_SENTENCE_MIN = 20
# C 类：同一场景内台词累计字数下限 + 语气词表（laoli C28b）。
TONE_WORDS = ("啊", "呀", "吧", "呢", "嘛", "哦", "唉", "哎", "喂", "嗯", "哈")
FLAT_SEGMENT_MIN = 40
# D 类：称呼族。同一说话人 + 同一族出现 ≥2 种「规范写法」即 WARN。
# 第三列是规范写法：妈/妈妈 是同一写法的长短变体，不该报；妈/母亲/娘 才是漂移。
ADDRESS_FORMS = (
    ("妈妈", "母亲", "妈"), ("妈", "母亲", "妈"), ("母亲", "母亲", "母亲"),
    ("娘亲", "母亲", "娘"), ("娘", "母亲", "娘"), ("阿妈", "母亲", "阿妈"),
    ("爸爸", "父亲", "爸"), ("爸", "父亲", "爸"), ("父亲", "父亲", "父亲"),
    ("爹爹", "父亲", "爹"), ("爹", "父亲", "爹"), ("阿爸", "父亲", "阿爸"),
    ("师傅", "师父", "师傅"), ("师父", "师父", "师父"),
    ("哥哥", "兄弟", "哥"), ("哥", "兄弟", "哥"), ("兄长", "兄弟", "兄长"),
    ("姐姐", "姐妹", "姐"), ("姐", "姐妹", "姐"), ("姊", "姐妹", "姊"),
)
# 含称呼字但指别的东西：先在文本里抹掉，避免「姑娘」的「娘」、「表哥」的「哥」误命中。
ADDRESS_EXCLUDE = ("姑娘", "娘子", "娘娘", "姑妈", "姨妈", "大妈", "老妈子", "奶妈",
                   "干妈", "表哥", "表姐", "小姐", "师兄", "师弟", "师姐", "师妹",
                   "老娘", "他妈", "妈的")

# ── 处方层（只换说法，不是改写许可）─────────────────────────────────────────
# A 类：书面→口语对照（机检子集）。全集示例见 references/dialogue-prescription.md §二；
# 这里是 A 类命中时拼 fix_hint 的唯一真源（prompt_rules 只引用 BOOKISH_WORDS，不受影响）。
SPOKEN_FIXES = {
    "是否": ("是不是", "该不该", "……吗"),
    "因此": ("所以", "这么一来"),
    "从而": ("这才", "然后就"),
    "鉴于": ("考虑到", "看在……的份上"),
    "予以": ("给", "给个……"),
    "加以": ("……一下", "直接用动词（「加以整备」→「整备」）"),
    "可否": ("能不能", "……吗"),
    "何以": ("为什么", "怎么会"),
    "颇为": ("挺", "相当"),
    "甚为": ("非常", "特别"),
    "以及": ("还有", "跟"),
    "然而": ("可是", "不过"),
    "由于": ("因为", "……的缘故"),
    "进行": ("直接用动词（「进行调查」→「调查」）",),
}
# B/C 类通用处方（撒碎屑四法：打断 / 掉尾 / 重复 / 语气词）。
FIX_HINT_B = ("在语义边界断句，拆成两句短话",
              "句中补一处停顿标点（，、；——）",
              "让说话人被打断或掉尾（破折号/省略号），剩余信息交给动作")
FIX_HINT_C = ("按场合在一句句尾补一个语气词（吧/呢/啊/嗯…）",
              "加打断或掉尾：话没说完就被抢走",
              "垫一句口头禅式的重复（「…我说真的」），不为凑数堆语气词")
# E 类台账文件名（真源；文档 dialogue-prescription.md §一 引用不重定义）。
ADDRESS_LEDGER_FILENAME = "address_ledger.json"

LEVEL_WARN = "WARN"

# F 类：第一人称自称。古装/玄幻自称一并收进来，避免把「吾/在下/本座」误判成第三人称。
# 「自己」是反身代词，单独出现时也算角色在说自己，不报。
FIRST_PERSON_SELF = ("我", "俺", "咱", "吾", "在下", "本座", "本人", "自己")


def _text_chars(s):
    """台词的「字」= 非空白、非标点字符数。标点不是字，也不算进长句字数。"""
    return len(re.sub(r"[\s\W_]+", "", str(s or "")))


def split_sentences(text):
    """按句末标点切句（保留标点）。句末 = 。！？!?…。"""
    out, buf = [], ""
    for ch in str(text or ""):
        buf += ch
        if ch in SENT_END_MARKS:
            if buf.strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def parse_script(text, filename):
    """剧本文本 → 集列表；每行保留原始行号（人工定位用）。"""
    episodes, cur = [], None
    for no, raw in enumerate(text.splitlines(), 1):
        m = EP_RE.match(raw)
        if m:
            cur = {"file": filename, "num": int(m.group("num")),
                   "title": (m.group("title") or "").strip(), "lines": [], "warns": []}
            episodes.append(cur)
            continue
        if cur is None:
            continue
        entry = {"no": no, "raw": raw}
        dm = DIALOGUE_RE.match(raw)
        if dm:
            markers = dialogue_markers(dm)
            entry.update(kind="dialogue", speaker=dm.group("speaker").strip(),
                         text=dm.group("line").strip(), markers=markers,
                         lip=lip_state(dm.group("speaker").strip(), markers))
        elif SCENE_RE.match(raw):
            entry["kind"] = "scene"
        elif HOOK_RE.match(raw):
            entry["kind"] = "hook"
        else:
            entry["kind"] = "other"
        cur["lines"].append(entry)
    return episodes


# ─────────────────────────── A 书面虚词 ───────────────────────────
def _bookish_fix_hint(words):
    """A 类处方：≤3 条「书面→口语」候选改法（SPOKEN_FIXES 没覆盖的词给通用改法）。"""
    hints = []
    for w in words:
        fixes = SPOKEN_FIXES.get(w)
        if fixes:
            hints.append("「%s」→「%s」" % (w, " / ".join(fixes[:2])))
        else:
            hints.append("「%s」换成口语说法，或删掉重组这句" % w)
        if len(hints) >= 3:
            break
    return hints


def check_bookish(ep):
    hits = []
    for e in ep["lines"]:
        if e["kind"] != "dialogue":
            continue
        words = [w for w in BOOKISH_WORDS if w in e["text"]]
        if words:
            hits.append({"code": "A", "kind": "书面虚词", "level": LEVEL_WARN,
                         "line": e["no"], "quote": e["raw"],
                         "words": words,
                         "fix_hint": _bookish_fix_hint(words),
                         "detail": "台词出现书面虚词「%s」，口语一般不这么说" % "、".join(words)})
    return hits


def bookish_density(ep):
    """每集虚词命中密度（词次 / 台词字数 × 1000）。没台词时返回 0。"""
    chars = sum(_text_chars(e["text"]) for e in ep["lines"] if e["kind"] == "dialogue")
    n = sum(len(h["words"]) for h in ep["warns"] if h["code"] == "A")
    return (n * 1000.0 / chars) if chars else 0.0


# ─────────────────────────── B 长句无停顿 ───────────────────────────
def check_long_sentences(ep, long_min=LONG_SENTENCE_MIN):
    hits = []
    for e in ep["lines"]:
        if e["kind"] != "dialogue":
            continue
        for sent in split_sentences(e["text"]):
            core = sent.rstrip(SENT_END_MARKS)
            n = _text_chars(core)
            if n < long_min:
                continue
            if any(p in core for p in PAUSE_INNER_MARKS):
                continue
            hits.append({"code": "B", "kind": "长句无停顿", "level": LEVEL_WARN,
                         "line": e["no"], "quote": e["raw"], "sentence": sent,
                         "chars": n,
                         "fix_hint": list(FIX_HINT_B),
                         "detail": "%d 字一口气念完、句内没有任何停顿标点（≥%d 字即报）"
                                   % (n, long_min)})
    return hits


# ─────────────────── C 对话段零语气词 ───────────────────
def dialogue_segments(ep):
    """同一场景内的台词 = 一个对话段（场景/钩子/集边界切开）。

    动作行与镜行**不**切开对话段：一场戏里演员中间走位、镜头切换，仍是同一段对话。
    这正是 laoli C28b 的「一段对话」在剧本层的可判定近似。
    """
    segs, cur = [], []
    for e in ep["lines"]:
        if e["kind"] == "dialogue":
            cur.append(e)
        elif e["kind"] in ("scene", "hook"):
            if cur:
                segs.append(cur)
                cur = []
    if cur:
        segs.append(cur)
    return segs


def check_flat_segments(ep, flat_min=FLAT_SEGMENT_MIN):
    hits = []
    for seg in dialogue_segments(ep):
        total = sum(_text_chars(e["text"]) for e in seg)
        if total < flat_min:
            continue
        if any(w in e["text"] for e in seg for w in TONE_WORDS):
            continue
        hits.append({"code": "C", "kind": "对话段零语气词", "level": LEVEL_WARN,
                     "start": seg[0]["no"], "end": seg[-1]["no"], "chars": total,
                     "quote": seg[0]["raw"],
                     "lines": [e["no"] for e in seg],
                     "fix_hint": list(FIX_HINT_C),
                     "detail": "同一场景 %d 字台词一个语气词都没有（≥%d 字即报）："
                               "按场合补一处句尾/垫词，但不许为凑字数堆语气词" % (total, flat_min)})
    return hits


# ─────────────────── D 称呼漂移 ───────────────────
def find_addresses(text):
    """台词 → [(写法, 族, 规范写法)]。先抹掉「姑娘/表哥」这类假朋友，再按词长倒序占位。"""
    masked = str(text or "")
    for w in ADDRESS_EXCLUDE:
        masked = masked.replace(w, "□" * len(w))
    out, taken = [], [False] * len(masked)
    for form, family, norm in sorted(ADDRESS_FORMS, key=lambda x: -len(x[0])):
        start = 0
        while True:
            i = masked.find(form, start)
            if i < 0:
                break
            if not any(taken[i:i + len(form)]):
                out.append((form, family, norm))
                for k in range(i, i + len(form)):
                    taken[k] = True
            start = i + 1
    return out


def _address_fix_hint(norms):
    """D 类处方：稳定写法优先；确需变化时走台账（先事件后登记）。"""
    return ("同一关系阶段全程固定用其中一种写法（如「%s」）" % norms[0],
            "若剧情确需变化：先写触发事件，再把新阶段写法登记进 <项目>/address_ledger.json")


def check_address(episodes):
    """跨集聚合：同一说话人 + 同一称呼族，出现 ≥2 种规范写法 → 一条 WARN。"""
    buckets = {}
    for ep in episodes:
        for e in ep["lines"]:
            if e["kind"] != "dialogue":
                continue
            for form, family, norm in find_addresses(e["text"]):
                buckets.setdefault((e["speaker"], family), []).append({
                    "file": ep["file"], "ep": ep["num"], "line": e["no"],
                    "quote": e["text"], "form": form, "norm": norm})
    hits = []
    for (speaker, family), items in buckets.items():
        norms = []
        for it in items:
            if it["norm"] not in norms:
                norms.append(it["norm"])
        if len(norms) < 2:
            continue
        hits.append({"code": "D", "kind": "称呼漂移", "level": LEVEL_WARN,
                     "speaker": speaker, "family": family, "norms": norms,
                     "locations": items,
                     "fix_hint": list(_address_fix_hint(norms)),
                     "detail": "同一说话人「%s」称呼%s族用了 %d 种写法（%s）："
                               "同一关系阶段称呼应稳定，要变须有事件触发并在称呼台账登记"
                               % (speaker, family, len(norms), " / ".join(norms))})
    return hits


# ─────────────────── E 称呼未登记（仅当项目存在台账时启用）───────────────────
def load_address_ledger(project):
    """读 <project>/address_ledger.json → (台账 dict 或 None, 说明或 None)。

    台账格式：键 = 称呼族（母亲/父亲/兄弟/姐妹/师父）或「族@说话人」限定单说话人，
    值 = 允许的规范写法清单。缺文件 → (None, None)：E 类不启用（避免误伤）；
    损坏/格式错 → (None, 原因)：照常不启用，但报告必须说明，不许静默空转。
    """
    if not project:
        return None, None
    fp = os.path.join(project, ADDRESS_LEDGER_FILENAME)
    if not os.path.isfile(fp):
        return None, None
    try:
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return None, "%s 读取失败（%s）：E 类未启用" % (ADDRESS_LEDGER_FILENAME, exc)
    if not isinstance(data, dict):
        return None, "%s 顶层必须是对象（称呼族 → 写法清单）：E 类未启用" % ADDRESS_LEDGER_FILENAME
    ledger = {}
    for k, v in data.items():
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            ledger[str(k)] = [x for x in v if x]
    return ledger, None


def _unregistered_fix_hint(family, norm, allowed):
    return ("若确有此关系阶段：把「%s」登记进 address_ledger.json 的「%s」清单"
            % (norm, family),
            "改用台账已登记写法（%s）" % (" / ".join(allowed[:4]) if allowed else "见台账"),
            "两种写法分属不同关系阶段时，按「%s@说话人」分别登记" % family)


def check_unregistered(episodes, ledger):
    """E 称呼未登记：对照台账找出**未登记**的规范写法 → WARN。

    判据：说话人用到的 (族, 规范写法) 不在该族登记清单里。该族完全没登记
    （半台账）不报——用户逐族 opted-in，没登记的族不归机检管。
    """
    if not ledger:
        return []
    usage = {}
    for ep in episodes:
        for e in ep["lines"]:
            if e["kind"] != "dialogue":
                continue
            for form, family, norm in find_addresses(e["text"]):
                allowed = ledger.get("%s@%s" % (family, e["speaker"])) or ledger.get(family)
                if not allowed or norm in allowed:
                    continue
                u = usage.setdefault((family, norm),
                                     {"speakers": [], "locations": [], "allowed": allowed})
                if e["speaker"] not in u["speakers"]:
                    u["speakers"].append(e["speaker"])
                u["locations"].append({"file": ep["file"], "ep": ep["num"], "line": e["no"],
                                       "quote": e["text"], "form": form, "norm": norm})
    hits = []
    for (family, norm), u in sorted(usage.items()):
        hits.append({"code": "E", "kind": "称呼未登记", "level": LEVEL_WARN,
                     "family": family, "norm": norm, "speakers": u["speakers"],
                     "locations": u["locations"],
                     "fix_hint": list(_unregistered_fix_hint(family, norm, u["allowed"])),
                     "detail": "称呼「%s」（%s 族）不在 address_ledger.json 登记清单里"
                               "（说话人：%s）" % (norm, family, "、".join(u["speakers"]))})
    return hits


# ─────────────────── F 心声第三人称 ───────────────────
def _first_person_pos(text):
    """第一个第一人称代词的位置；没有返回 -1。"""
    poses = [text.find(w) for w in FIRST_PERSON_SELF if w in text]
    return min(poses) if poses else -1


def check_inner_person(ep):
    """心声/内心/独白行：说话人本名出现在第一人称之前，或全句无第一人称 → WARN。

    只查带 `lip_state == inner` 的行：普通对白、画外音、介质声不查。
    「我，叶飞，……」这种同位语第一人称在前，不报；「叶飞……我……」这种先第三人称
    叙述再补「我」的写法仍报——它先讲了一个第三人称的叶飞，再让叶飞开口。
    不查「他/她」单独出现——角色完全可能在心声里想别人。
    """
    hits = []
    for e in ep["lines"]:
        if e["kind"] != "dialogue" or e.get("lip") != "inner":
            continue
        speaker = e["speaker"]
        text = e["text"]
        name_pos = text.find(speaker) if speaker else -1
        if name_pos < 0:
            continue
        first_pos = _first_person_pos(text)
        if first_pos >= 0 and first_pos < name_pos:
            continue
        hits.append({
            "code": "F", "kind": "心声第三人称", "level": LEVEL_WARN,
            "line": e["no"], "quote": e["raw"], "speaker": speaker,
            "fix_hint": (
                "改成第一人称：句首加「我」，或把「%s……」改成「我……」" % speaker,
                "保留名字用同位语：「我，%s，……」" % speaker,
                "若这句其实是第三人称旁白，移出心声，改成画外音或删掉",
            ),
            "detail": "心声里说话人本名「%s」出现在第一人称之前（或全句没有第一人称）："
                      "这是第三人称叙述，不是角色此刻的内心语言" % speaker,
        })
    return hits


# ─────────────────────────── 汇总 ───────────────────────────
def analyze(episodes, track=1, long_min=LONG_SENTENCE_MIN, flat_min=FLAT_SEGMENT_MIN):
    """填每集 warns，返回跨集的称呼漂移 hits。track=3（解说旁白）豁免 A/B/C。"""
    for ep in episodes:
        ep["warns"] = []
        if track != 3:
            ep["warns"] += check_bookish(ep)
            ep["warns"] += check_long_sentences(ep, long_min)
            ep["warns"] += check_flat_segments(ep, flat_min)
        ep["warns"] += check_inner_person(ep)
    return check_address(episodes)


def collect(path):
    if os.path.isdir(path):
        return sorted(glob.glob(os.path.join(path, "ep-*.md")))
    return [path]


def scan_files(paths, track=1, long_min=LONG_SENTENCE_MIN, flat_min=FLAT_SEGMENT_MIN,
               ledger=None):
    """→ (episodes, address, unregistered, missing, unparsable)。**只读**：不写任何文件。"""
    episodes, missing, unparsable = [], [], []
    for fp in paths:
        if not os.path.isfile(fp):
            missing.append(fp)
            continue
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            missing.append(fp)
            continue
        eps = parse_script(text, os.path.basename(fp))
        if not eps:
            unparsable.append(os.path.basename(fp))
            continue
        episodes.extend(eps)
    address = analyze(episodes, track=track, long_min=long_min, flat_min=flat_min)
    unregistered = check_unregistered(episodes, ledger)
    return episodes, address, unregistered, missing, unparsable


def _count_codes(episodes, address, unregistered=()):
    counts = {"A": 0, "B": 0, "C": 0, "D": len(address), "E": len(unregistered), "F": 0}
    for ep in episodes:
        for w in ep["warns"]:
            counts[w["code"]] = counts.get(w["code"], 0) + 1
    return counts


def report(episodes, address, unregistered=(), limit=200):
    counts = _count_codes(episodes, address, unregistered)
    total = sum(counts.values())
    for ep in episodes:
        lines = [e for e in ep["lines"] if e["kind"] == "dialogue"]
        chars = sum(_text_chars(e["text"]) for e in lines)
        print(f"✓ {ep['file']} · 第 {ep['num']} 集 · {ep['title'] or '（无标题）'}"
              f"  [台词 {len(lines)} 句 / {chars} 字]")
        print(f"    虚词密度 {bookish_density(ep):.1f}/千字 · WARN {len(ep['warns'])} 条")
        shown = 0
        for w in ep["warns"]:
            if shown >= limit:
                print(f"    … 其余 {len(ep['warns']) - shown} 条从略（--limit 调大）")
                break
            shown += 1
            if w["code"] == "A":
                print(f"    warn 〔A 书面虚词〕第 {w['line']} 行 `{w['quote'][:60]}`："
                      f"命中「{'、'.join(w['words'])}」·本集密度 {bookish_density(ep):.1f}/千字")
            elif w["code"] == "B":
                print(f"    warn 〔B 长句无停顿〕第 {w['line']} 行 `{w['quote'][:70]}`：{w['detail']}")
            elif w["code"] == "C":
                print(f"    warn 〔C 对话段零语气词〕第 {w['start']}-{w['end']} 行"
                      f"（{w['chars']} 字）：整段无语气词（{'/'.join(TONE_WORDS)}）；"
                      f"段首 `{w['quote'][:50]}`")
            elif w["code"] == "F":
                print(f"    warn 〔F 心声第三人称〕第 {w['line']} 行 `{w['quote'][:70]}`："
                      f"「{w['speaker']}」的心声出现本名但无第一人称")
            if w.get("fix_hint"):
                print(f"        ↳ 可改（只换说法，不加信息）：{'；'.join(w['fix_hint'])}")
        if lines:
            print()

    if address:
        print("— 称呼一致性（跨集聚合）—")
        for h in address[:limit]:
            print(f"  warn 〔D 称呼漂移〕「{h['speaker']}」称 {h['family']} 族："
                  f"{' / '.join(h['norms'])}")
            for loc in h["locations"][:8]:
                print(f"        {loc['file']} · 第 {loc['ep']} 集 · 第 {loc['line']} 行 "
                      f"`{loc['quote'][:60]}`（用了「{loc['form']}」）")
            if h.get("fix_hint"):
                print(f"        ↳ 可改（只换说法，不加信息）：{'；'.join(h['fix_hint'])}")
        print()

    if unregistered:
        print("— 称呼未登记（对照 address_ledger.json）—")
        for h in unregistered[:limit]:
            print(f"  warn 〔E 称呼未登记〕「{'、'.join(h['speakers'])}」用「{h['norm']}」"
                  f"（{h['family']} 族）")
            for loc in h["locations"][:8]:
                print(f"        {loc['file']} · 第 {loc['ep']} 集 · 第 {loc['line']} 行 "
                      f"`{loc['quote'][:60]}`（用了「{loc['form']}」）")
            if h.get("fix_hint"):
                print(f"        ↳ 可改（只换说法，不加信息）：{'；'.join(h['fix_hint'])}")
        print()

    print(f"合计 {len(episodes)} 集 · WARN {total} 条"
          f"（A 书面虚词 {counts.get('A', 0)} / B 长句无停顿 {counts.get('B', 0)}"
          f" / C 对话段零语气词 {counts.get('C', 0)} / D 称呼漂移 {counts.get('D', 0)}"
          f" / E 称呼未登记 {counts.get('E', 0)} / F 心声第三人称 {counts.get('F', 0)}）")
    print("只报不改：不阻断、不改写台词；改台词必须回台词过站（dialogue-doctor.md §五）；"
          "处方细则见 dialogue-prescription.md。")
    return 0


def as_json(episodes, address, unregistered=(), ledger=None, ledger_note=None):
    return {
        "episodes": [{
            "file": ep["file"], "episode": ep["num"], "title": ep["title"],
            "dialogue_chars": sum(_text_chars(e["text"]) for e in ep["lines"]
                                  if e["kind"] == "dialogue"),
            "bookish_density_per_kchar": round(bookish_density(ep), 2),
            "warns": ep["warns"],
        } for ep in episodes],
        "address_drift": address,
        "unregistered_addresses": unregistered,
        "address_ledger": {"enabled": ledger is not None, "note": ledger_note},
        "summary": _count_codes(episodes, address, unregistered),
        "policy": "warn_only",
    }


# ─────────────────────────── CLI ───────────────────────────
def cmd_selftest(_args):
    # ── A：正例命中 / 反例不命中 ──
    def _codes(text, track=1):
        eps = parse_script(text, "selftest.md")
        addr = analyze(eps, track=track)
        return [w["code"] for ep in eps for w in ep["warns"]], eps, addr

    a_pos = "## 第 1 集 · A\n\n【场景】屋内 · 夜 · 内\n\n林晚：我是否应该去？\n\n【集末钩子】灯灭了。\n"
    codes, eps, _ = _codes(a_pos)
    assert "A" in codes, "A 正例（「是否」）应命中：%r" % (codes,)
    assert any(w["line"] == 5 for w in eps[0]["warns"] if w["code"] == "A"), "A 命中行号应为 5"
    a_neg = "## 第 1 集 · A\n\n【场景】屋内 · 夜 · 内\n\n林晚：我该不该去？\n\n【集末钩子】灯灭了。\n"
    assert "A" not in _codes(a_neg)[0], "A 反例（「该不该」）不该命中"

    # ── B：正例 22 字无停顿；反例加逗号；边界 19 字不报 ──
    b_pos = ("## 第 1 集 · B\n\n【场景】屋内 · 夜 · 内\n\n"
             "林晚：我已经把当年所有的事情原原本本告诉过你一遍了\n\n【集末钩子】灯灭了。\n")
    codes, eps, _ = _codes(b_pos)
    assert "B" in codes, "B 正例（22 字无停顿）应命中：%r" % (codes,)
    b_neg = ("## 第 1 集 · B\n\n【场景】屋内 · 夜 · 内\n\n"
             "林晚：我已经把当年所有的事情，原原本本告诉过你一遍了。\n\n【集末钩子】灯灭了。\n")
    assert "B" not in _codes(b_neg)[0], "B 反例（有逗号停顿）不该命中"
    b_edge = ("## 第 1 集 · B\n\n【场景】屋内 · 夜 · 内\n\n"
              "林晚：我早就已经把当年那些事情全都告诉过你了。\n\n【集末钩子】灯灭了。\n")
    assert "B" not in _codes(b_edge)[0], "B 边界（19 字）不该命中"
    # 每一个停顿标点都要能救回一句长句
    for mark in "，、；：—":
        src = ("## 第 1 集 · B\n\n【场景】屋内 · 夜 · 内\n\n"
               "林晚：我已经把当年所有的事情MARK原原本本告诉过你一遍了。\n"
               "【集末钩子】灯灭了。\n").replace("MARK", mark)
        assert "B" not in _codes(src)[0], "停顿标点「%s」未生效" % mark

    # ── C：正例 41 字零语气词；反例 ①有语气词 ②不足 40 字 ③场景切换不合并 ──
    c_body = ("林晚：我不同意分开。\n"
              "陆时衍：我想跟你谈一谈我们之间的问题。\n"
              "林晚：我们已经走到这一步了，还有什么好谈的。\n"
              "陆时衍：我不想听。\n")
    c_pos = "## 第 1 集 · C\n\n【场景】屋内 · 夜 · 内\n\n" + c_body + "\n【集末钩子】灯灭了。\n"
    codes, eps, _ = _codes(c_pos)
    assert "C" in codes, "C 正例（41 字零语气词）应命中：%r" % (codes,)
    c_neg_tone = c_pos.replace("我不同意分开。", "我不同意分开吧。")
    assert "C" not in _codes(c_neg_tone)[0], "C 反例（有「吧」）不该命中"
    c_neg_short = ("## 第 1 集 · C\n\n【场景】屋内 · 夜 · 内\n\n"
                   "林晚：我不同意分开。\n陆时衍：我不想听。\n\n【集末钩子】灯灭了。\n")
    assert "C" not in _codes(c_neg_short)[0], "C 反例（不足 40 字）不该命中"
    c_neg_split = ("## 第 1 集 · C\n\n【场景】屋内 · 夜 · 内\n\n"
                   "林晚：我不同意分开。\n\n【场景】院中 · 夜 · 外\n\n"
                   "陆时衍：我想跟你谈一谈我们之间的问题。\n\n【集末钩子】灯灭了。\n")
    assert "C" not in _codes(c_neg_split)[0], "C 反例（两个场景各自不足 40 字）不该合并"

    # ── D：正例同一说话人「妈/母亲」；反例不同说话人；假朋友与同形变体不报 ──
    d_pos = ("## 第 1 集 · D\n\n【场景】屋内 · 夜 · 内\n\n"
             "张超：妈，我回来了。\n张超：母亲，您坐。\n\n【集末钩子】门开了。\n")
    codes, _eps, addr = _codes(d_pos)
    assert len(addr) == 1 and addr[0]["code"] == "D", "D 正例应命中 1 条：%r" % (addr,)
    assert set(addr[0]["norms"]) == {"妈", "母亲"}, addr[0]["norms"]
    d_neg = ("## 第 1 集 · D\n\n【场景】屋内 · 夜 · 内\n\n"
             "林晚：妈，我走了。\n张超：母亲，您慢走。\n\n【集末钩子】门开了。\n")
    assert _codes(d_neg)[2] == [], "D 反例（不同说话人）不该命中"
    d_exclude = ("## 第 1 集 · D\n\n【场景】屋内 · 夜 · 内\n\n"
                 "林晚：姑娘，你慢走。\n张超：表哥，你坐。\n\n【集末钩子】门开了。\n")
    assert _codes(d_exclude)[2] == [], "D 假朋友（姑娘/表哥）不该命中"
    d_same = ("## 第 1 集 · D\n\n【场景】屋内 · 夜 · 内\n\n"
              "张超：妈，我回来了。\n张超：妈妈，您坐。\n\n【集末钩子】门开了。\n")
    assert _codes(d_same)[2] == [], "D 同形变体（妈/妈妈）不该报成漂移"

    # ── 赛道③豁免 A/B/C，但 D 保留 ──
    assert "A" not in _codes(a_pos, track=3)[0], "track=3 应豁免 A"
    assert _codes(d_pos, track=3)[2], "track=3 不该豁免 D"

    # ── 只读：扫描前后文件内容必须一字不变 ──
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        fp = os.path.join(td, "ep-001.md")
        raw = a_pos
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write(raw)
        before = open(fp, "rb").read()
        episodes, address, _unreg, missing, unparsable = scan_files([fp])
        after = open(fp, "rb").read()
        assert before == after, "check_dialogue 必须只读：文件被改写了"
        assert missing == [] and unparsable == [], (missing, unparsable)
        assert len(episodes) == 1 and episodes[0]["num"] == 1
        # 路径不存在要报出来（否则是一道静默空转的门）
        _e, _a, _u, miss, _p = scan_files([os.path.join(td, "nope.md")])
        assert miss, "不存在的路径必须报出来"

    # ── F：心声第三人称；第一人称/同位语/想别人不报 ──
    f_pos = ("## 第 1 集 · F\n\n【场景】屋内 · 夜 · 内\n\n"
             "（心声）叶飞：叶飞握紧了剑，他知道今天必须活着出去。\n\n【集末钩子】门开了。\n")
    codes, eps, _ = _codes(f_pos)
    assert "F" in codes, "F 正例（心声出现本名且无第一人称）应命中：%r" % (codes,)
    f_hit = next(w for w in eps[0]["warns"] if w["code"] == "F")
    assert f_hit["speaker"] == "叶飞" and f_hit["level"] == "WARN", f_hit
    assert 1 <= len(f_hit["fix_hint"]) <= 3, "F 类 fix_hint 应为 1~3 条：%r" % f_hit["fix_hint"]
    f_inner = next(e for e in eps[0]["lines"] if e["kind"] == "dialogue")
    assert f_inner["lip"] == "inner", "（心声）应派生 inner 口型态：%r" % f_inner
    f_neg_first = f_pos.replace("叶飞握紧了剑，他知道今天必须活着出去。", "我握紧了剑，指节已经发白。")
    assert "F" not in _codes(f_neg_first)[0], "F 反例（第一人称）不该命中"
    f_mixed = f_pos.replace("叶飞握紧了剑，他知道今天必须活着出去。", "叶飞握紧了剑，我知道今天必须活着出去。")
    assert "F" in _codes(f_mixed)[0], "F 混合例（先第三人称叙述再补「我」）应命中"
    f_neg_other = f_pos.replace("叶飞握紧了剑，他知道今天必须活着出去。", "他握紧了剑，心里只有一个念头。")
    assert "F" not in _codes(f_neg_other)[0], "F 反例（只写他、不写本名）不该命中"
    f_neg_appos = f_pos.replace("叶飞握紧了剑，他知道今天必须活着出去。", "我，叶飞，今天必须活着出去。")
    assert "F" not in _codes(f_neg_appos)[0], "F 反例（同位语「我，叶飞」）不该命中"
    f_neg_plain = f_pos.replace("（心声）", "")
    assert "F" not in _codes(f_neg_plain)[0], "F 只查心声标记行，普通对白不该命中"

    # ── 旧格式（无【镜】行）也能解析出台词；全部结论必须是 WARN ──
    old = ("## 第 1 集 · 旧格式\n\n【场景】屋内 · 夜 · 内\n\n"
           "林晚：我是否同意？\n【动作】她转身。\n\n【集末钩子】门开了。\n")
    codes, eps, _ = _codes(old)
    _dlg = [e for e in eps[0]["lines"] if e["kind"] == "dialogue"]
    assert "A" in codes and _dlg and _dlg[0]["speaker"] == "林晚", "旧格式解析失败"
    assert all(w["level"] == "WARN" for ep in eps for w in ep["warns"]), "只报不改：不得产生非 WARN"

    # ── 处方层：A/B/C/D/F 每条命中都带 fix_hint（≤3 条候选改法）──
    codes, eps, _ = _codes(a_pos)
    a_hit = next(w for w in eps[0]["warns"] if w["code"] == "A")
    assert 1 <= len(a_hit["fix_hint"]) <= 3, "A 类 fix_hint 应为 1~3 条：%r" % a_hit["fix_hint"]
    assert all("是否" in h for h in a_hit["fix_hint"]), "A 类 fix_hint 应围绕命中词给改法"
    codes, eps, _ = _codes(b_pos)
    b_hit = next(w for w in eps[0]["warns"] if w["code"] == "B")
    assert 1 <= len(b_hit["fix_hint"]) <= 3, "B 类 fix_hint 应为 1~3 条"
    codes, eps, _ = _codes(c_pos)
    c_hit = next(w for w in eps[0]["warns"] if w["code"] == "C")
    assert 1 <= len(c_hit["fix_hint"]) <= 3, "C 类 fix_hint 应为 1~3 条"
    codes, _eps, addr = _codes(d_pos)
    assert 1 <= len(addr[0]["fix_hint"]) <= 3, "D 类 fix_hint 应为 1~3 条"

    # ── E 称呼未登记：无台账不启用；有台账对照报未登记写法；半台账/限定说话人/损坏各归各位 ──
    e_eps = parse_script(d_pos, "selftest.md")  # 张超同场用了「妈」「母亲」
    assert check_unregistered(e_eps, None) == [], "无台账不得启用 E"
    assert load_address_ledger(None) == (None, None), "无项目目录时不启用 E"
    e_hits = check_unregistered(e_eps, {"母亲": ["妈"]})
    assert len(e_hits) == 1 and e_hits[0]["code"] == "E" and e_hits[0]["norm"] == "母亲", e_hits
    assert 1 <= len(e_hits[0]["fix_hint"]) <= 3, "E 类必须带 fix_hint"
    assert e_hits[0]["level"] == "WARN", "只报不改：E 也不得产生非 WARN"
    assert check_unregistered(e_eps, {"母亲": ["妈", "母亲"]}) == [], "已登记写法不该报 E"
    assert check_unregistered(e_eps, {"母亲@张超": ["妈", "母亲"]}) == [], "说话人限定登记应生效"
    assert check_unregistered(e_eps, {"父亲": ["爸"]}) == [], "族未登记（半台账）不该报"
    with tempfile.TemporaryDirectory() as td2:
        with open(os.path.join(td2, ADDRESS_LEDGER_FILENAME), "w", encoding="utf-8") as f:
            f.write("{oops")
        led, note = load_address_ledger(td2)
        assert led is None and note, "损坏台账必须给出说明，不许静默空转"

    # ── JSON 可序列化（含 E 与台账状态）──
    eps = parse_script(c_pos, "selftest.md")
    addr = analyze(eps)
    e_unreg = check_unregistered(eps, {"母亲": ["妈"]})
    blob = json.dumps(as_json(eps, addr, e_unreg, ledger={"母亲": ["妈"]}), ensure_ascii=False)
    assert "warn_only" in blob and "对话段零语气词" in blob and "unregistered_addresses" in blob

    print("✓ check_dialogue.py 自检通过（A/B/C/D/F 各有正例+反例 / 阈值边界 / 停顿标点 / "
          "假朋友与同形称呼 / 心声第一人称与闭口态 / 赛道③豁免 A/B/C 但保留 F / 只读不改 / 旧格式解析 / "
          "全部 WARN / fix_hint≤3 / E 类有台账才启用）")
    return 0


def main():
    p = argparse.ArgumentParser(description="台词拟人化只读探测（只报不改，不阻断）")
    p.add_argument("path", nargs="?", help="剧本文件或目录（不传则取 --project 下的 scripts/）")
    p.add_argument("--project", help="项目目录：path 省略时查它的 scripts/；"
                                     "存在 address_ledger.json 时启用 E 类称呼未登记")
    p.add_argument("--track", type=int, choices=(1, 2, 3), default=1,
                   help="赛道：3 = 解说类旁白，按 laoli 口径豁免 A/B/C（D/F 仍查）")
    p.add_argument("--long-min", type=int, default=LONG_SENTENCE_MIN,
                   help="B 类单句字数下限（默认 %d）" % LONG_SENTENCE_MIN)
    p.add_argument("--flat-min", type=int, default=FLAT_SEGMENT_MIN,
                   help="C 类对话段字数下限（默认 %d）" % FLAT_SEGMENT_MIN)
    p.add_argument("--limit", type=int, default=200, help="每集/每类最多打印多少条明细")
    p.add_argument("--json", action="store_true", help="输出结构化 JSON（供下游读）")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        return cmd_selftest(a)

    target = a.path or (os.path.join(a.project, "scripts") if a.project else "")
    if not target:
        p.print_help()
        return 2
    paths = collect(target)
    if not paths:
        print("✗ %s 下没有 ep-*.md——本集剧本还没落盘" % target, file=sys.stderr)
        return 2
    ledger, ledger_note = load_address_ledger(a.project)
    episodes, address, unregistered, missing, unparsable = scan_files(
        paths, track=a.track, long_min=a.long_min, flat_min=a.flat_min, ledger=ledger)
    if missing:
        print("✗ 路径不存在：%s" % "、".join(missing), file=sys.stderr)
        return 2
    if unparsable:
        print("⚠ 解析不出集号（跳过的文件）：%s" % "、".join(unparsable), file=sys.stderr)
    if ledger_note:
        print("⚠ %s" % ledger_note, file=sys.stderr)
    if a.json:
        print(json.dumps(as_json(episodes, address, unregistered,
                                 ledger=ledger, ledger_note=ledger_note),
                         ensure_ascii=False, indent=2))
        return 0
    return report(episodes, address, unregistered, limit=a.limit)


if __name__ == "__main__":
    sys.exit(main())