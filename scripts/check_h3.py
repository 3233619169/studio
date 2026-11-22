#!/usr/bin/env python3
"""check_h3.py — MiniMax H3 视频提示词机检（纯标准库）

检查项（对齐官方 base/ref 两份指南的格式约束）：
  字段完整性与顺序 · 时间码递增与上限 · 切镜动词白名单 · 正文英文
  标签定义与引用 · 保留度取值 · (Sx) 编号顺序 · 七段式残留泄漏
  首镜具名主体 · 否定式 · 素材绑定（提示级，不阻塞交付）

用法（`<技能目录>` = 本脚本所在目录；给了 `--project` 就不用写路径）：
    python <技能目录>/check_h3.py --project <项目目录>            # 查 <项目目录>/prompts/ 全部 ep-NNN.md
    python <技能目录>/check_h3.py <项目目录>/prompts/ep-001.md     # 只查一个文件
    python <技能目录>/check_h3.py <文件> --duration 12            # 段头没标秒数时的兜底时长
    python <技能目录>/check_h3.py --project <项目目录> --allow-dissolve
    python <技能目录>/check_h3.py --self-test
"""

import argparse
import glob
import os
import re
import sys
import json

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 作用域/折叠参数与 check_script.py 共用同一份实现（gate_scope.py）
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from gate_scope import add_scope_args, parse_episodes_arg, in_scope, ep_of_file  # noqa: E402
import gate_waivers as gw                        # noqa: E402  带理由豁免（台账 overrides）
import video_model as video_model_rules          # noqa: E402  段长区间随出片模型派生
from drama_format import SLOT_RE            # noqa: E402  装配骨架的待填槽（唯一真源）

SIX = ["subject_definitions", "summary", "retention_analysis",
       "detailed_description", "overall_soundscape", "non_diegetic_music"]
THREE = ["integrated_multimodal_description", "overall_soundscape", "non_diegetic_music"]

# ↓↓↓ 官方口径常量：唯一真源 = references/h3-video-prompt.md §六「硬约束」表。
# 改这里必须同步改那张表；check_consistency.py 会逐条比对，不一致直接 FAIL。
# 依据 MiniMax-AI/MiniMax-H3 README「Model Variants and Input Specifications」+ System Overview。
IMG_MAX = 9               # Images ≤ 9
VIDEO_MAX = 3             # Videos ≤ 3 clips，每段 2-15s、总 ≤15s
AUDIO_MAX = 3             # Audio ≤ 3 clips，每段 2-15s、总 ≤15s
TOTAL_MAX = 12            # Mixed inputs：所有类型文件总数 ≤ 12
# 语义已收窄为「H3 档官方段长区间」：判定一律走 video_model.segment_rule(项目模型)，
# 这两个常量只留给 check_consistency 与既有别名（build_h3.SEG_*）对账文档。
SEG_MIN_DUR = 4.0         # Output duration 4-15 秒
SEG_MAX_DUR = 15.0
OUT_FPS = 24
OUT_AUDIO_KHZ = 32
# 段内镜数预算（实测经验，不是官方限）：(段秒下限, 段秒上限, 镜数下限, 镜数上限)。
# 唯一真源 = 这里——h3-video-prompt.md「每段镜数」与 action-craft.md 的同款表都由它派生，
# check_consistency.py 逐处对账（这张表在 2 份文档里各抄一遍，抄错一次就是一张废片预算）。
SEG_SHOT_BUDGET = ((7, 10, 2, 3), (11, 15, 3, 5))
# 单镜时长区间：和 check_script.py 的 SHOT_SEC_MIN/MAX 是同一条契约，剧本侧与投喂侧各留一份
# 字面量就会各改各的，所以这里也命名成常量，由 check_consistency.py「镜长区间 ↔ 两侧常量」对账。
SEG_SEC_MIN = 1.5
SEG_SEC_MAX = 6.0
# 主体数 ≠ 素材数：纯文字定义的主体不占图槽（asset-prompts.md C 级角色），
# 所以这里只是叙事复杂度提醒，真正会超限的是上面的文件数。
SUBJECT_SOFT_CAP = 9
PROMPT_CHAR_CAP = 7000    # 官方 Prompt length limit ≤ 7000 characters

CUT_VERBS = ["the camera cuts to", "the shot cuts to", "the shot transitions to",
             "the shot changes to", "the shot switches to"]
BAD_TRANSITIONS = ["cross-dissolve", "cross dissolve", "fade to", "fade in", "fade out",
                   "wipe to", "dissolve to"]
VISUAL_RETENTION = {"fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference"}
AUDIO_RETENTION = {"fully_copy", "partially_copy", "reference", "weak_reference"}
# 官方 task-type 前缀（ref_en §3），可组合、不可重复
TASK_TYPES = ["keyframe completion", "reference generation", "video editing",
              "video continuation", "audio reuse", "audio reference"]
# 画内文字必须用英文双引号包原语言（ref_en §5.3 / base §4.5）
# 跨镜台词 / 截断台词标记
SCENETRANS_MARKERS = ["<scenetrans>", "<cutoff>"]
LEAK_PATTERNS = [
    (r"【[^】]*】", "七段式栏名/中文方括号标记"),
    (r"@[A-Z]{2,}", "@ 素材锚点"),
    (r"[“”]", "中文引号（画内文字请用英文直引号）"),
]
NEGATION = re.compile(r"\b(do not|don't|does not|never|no [a-z]+ appears|without any)\b", re.I)


SEG_START = re.compile(r"^\[(subject_definitions|integrated_multimodal_description)\]\s*$")
HEAD_RE = re.compile(r"^(#+\s|\*\*段)")
# 段头标时长：`## 段 1 · 13s` / `## 段 1（13 秒）`——每段各自校验，见 seg_duration()
SEG_DUR_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:s\b|秒)", re.I)
# 宿主 Markdown 预览/聊天气泡会把 `[` `_` `<` 转义、把 <d> 当 HTML 剥掉。
# 被清洗过的提示词看起来仍是一份完整文档，但投喂时结构头和台词已经没了。
ESCAPE_TRACE_RE = re.compile(r"\\[\[\]_*`<>#]|&lt;|&gt;|&amp;")


def integrity_issues(text):
    hits = sorted(set(ESCAPE_TRACE_RE.findall(text)))
    if not hits:
        return []
    return [("FAIL", f"提示词里有 Markdown 转义/HTML 实体痕迹（{' '.join(hits[:6])}）——"
                     f"内容被聊天窗口或 Markdown 预览清洗过，`[subject_definitions]`、"
                     f"`<d>` 已不是原文。交付请用 `drama.py package` 生成的 zip 或 .prompt.txt，"
                     f"不要从渲染后的 Markdown 复制")]


def split_segments(text):
    """把一集的多段提示词拆成段。返回每段的标题与正文。

    段起点以 `[subject_definitions]` / `[integrated_multimodal_description]` 为准：
    一集 4-5 段就是 4-5 个这样的段头。所以三种写法都能切：
      ① 每段前加 `## 段 N` 标题（推荐，标题会作为段名显示）
      ② 段与段之间空一行（不写标题）
      ③ 段与段之间用 `---` 分隔
    以前只认 ①③，②会被整份当成一段，然后误报「字段顺序错误」。
    """
    segs, cur, pending = [], None, []
    for line in text.splitlines():
        s = line.strip()
        if SEG_START.match(s):
            if cur is not None:
                segs.append(cur)
            title = ""
            for h in reversed(pending):
                if HEAD_RE.match(h.strip()):
                    title = re.sub(r"^[#*\s]+", "", h.strip()).strip()
                    break
            cur = {"title": title[:40], "lines": [line]}
            pending = []
        elif HEAD_RE.match(s):                   # 标题行只当段名，不进正文
            if cur is not None:
                # 段正文已经开了又来标题 = 段后备注/下一段，本段到此结束。
                # 不收尾的话备注会被吞进最后一个字段（正片末尾写「待补…」
                # 会被误判成「声音段里混台词 <d>」）。
                segs.append(cur)
                cur = None
            pending = [line]
        elif cur is not None:
            cur["lines"].append(line)
        elif s:                                  # 首个段头之前：只留最近的标题行
            pending = (pending + [line])[-5:]

    if cur is not None:
        segs.append(cur)
    out = [{"title": sg["title"], "body": "\n".join(sg["lines"]).strip("\n")} for sg in segs]
    return out or ([{"title": "", "body": text}] if text.strip() else [])


def parse_fields(body):
    """抽出 [字段名] 段。"""
    found = []
    cur, buf = None, []
    for line in body.splitlines():
        m = re.match(r"^\[([a-z_]+)\]\s*$", line.strip())
        if m:
            if cur:
                found.append((cur, "\n".join(buf)))
            cur, buf = m.group(1), []
        elif cur:
            buf.append(line)
    if cur:
        found.append((cur, "\n".join(buf)))
    return found


def strip_dialogue(text):
    """去掉 <d>...</d> 内的台词，剩下的才是画面正文。"""
    return re.sub(r"<d>.*?</d>", "", text, flags=re.S)


# 零人名铁律（style-lock §四 + style-library.md）：导演/工作室名只进候选层，提示词里只允许可见参数。
# H3 正文是英文——Seedance 版机检只查中文名，这是它管不到的盲区，故单独建英文黑名单。
EN_NAME_RE = re.compile(
    r"Wong Kar-?wai|Tsui Hark|Zhang Yimou|Ang Lee|John Woo|Kurosawa|Kitano|Ghibli|"
    r"Makoto Shinkai|Shinkai|MAPPA|Pixar|Disney|DreamWorks|Nolan|Villeneuve|"
    r"Wes Anderson|Tarantino|Fincher|Kubrick|Tarkovsky", re.I)


SPK_RE = re.compile(r"\((S\d+(?:\s*,\s*S\d+)*)\)")


def speaker_ids(text):
    """取 (Sx) 发声编号；复合 ID (S1,S2) = 多人同时开口，逐个计入。
    旧写法 \\(S(\\d+)\\) 匹配不到 (S1,S2)，会让发声绑定校验静默跳过（假 PASS）。"""
    out = []
    for grp in SPK_RE.findall(text):
        out += [int(x) for x in re.findall(r"S(\d+)", grp)]
    return out


def composite_speakers(text):
    return [g for g in SPK_RE.findall(text) if "," in g]


# 官方 ref-en §5.1 / base-en §4.4：说话人没有对应的已定义主体时，
# 用「稳定的声音描述 + (Sx)」即可，例如 `A low, hoarse male voice (S1)`。
# 这不是未绑定——是官方给画外音/旁白留的合法写法。
VOICE_ONLY_RE = re.compile(
    r"(?:^|[.!?]\s+)\s*(?:a|an|the)\s+"
    r"(?:(?!\b(?:man|woman|boy|girl|person|figure|character)\b)[A-Za-z][A-Za-z'-]*[\s,]+){0,6}"
    r"(?:(?:male|female|child|elderly)\s+)?voice\s*\((S\d+)\)", re.I)
NARRATOR_RE = re.compile(r"\b(?:the\s+)?narrator\s*\((S\d+)\)", re.I)

# 画外音/心声的声画规则（本项目约定，见 references/voiceover-weaving.md）
VOICEOVER_RE = re.compile(r"off-screen\s+voiceover", re.I)
OFFSCREEN_LOOSE_RE = re.compile(r"off-screen", re.I)
INNER_RE = re.compile(r"inner\s+(?:monologue|voice)", re.I)
PHONE_RE = re.compile(r"through\s+the\s+(?:phone|telephone|radio)\s+speaker|over\s+the\s+phone", re.I)
LIPS_RE = re.compile(r"lips\s+remain\s+completely\s+closed", re.I)
DLG_RE = re.compile(r"<d>(.*?)</d>", re.S)
LANG_TAG_RE = re.compile(r"^\s*\[[A-Za-z][A-Za-z /-]*\]\s*")
VOICE_RATIO_CAP = 0.30   # 每集画外音+心声 ≤ 全集合词字符数的 30%（本项目约定）


def _spoken_chars(raw):
    """<d> 内实际说出的字符数：去掉语言标签、[unclear] 与空白。"""
    s = LANG_TAG_RE.sub("", raw).replace("[unclear]", "")
    return len(re.sub(r"\s+", "", s))


def voice_stats(body):
    """统计一段提示词里的画外音/心声：台词字数、块数、跨镜数。

    只认 detailed_description / integrated_multimodal_description；
    声音两段里的 <d> 另有 FAIL（台词只放正文），不计入配额。
    """
    desc = body
    for f, t in parse_fields(body):
        if f in ("detailed_description", "integrated_multimodal_description"):
            desc = t
            break
    total = voice = 0
    os_blocks = vo_blocks = 0
    os_shots, vo_shots = set(), set()
    shot = 0
    for line in desc.splitlines():
        sm = re.search(r"\[Shot (\d+)\]", line)
        if sm:
            shot = int(sm.group(1))
        if "<d>" not in line:
            continue
        chars = sum(_spoken_chars(m.group(1)) for m in DLG_RE.finditer(line))
        total += chars
        is_vo = bool(INNER_RE.search(line))
        is_os = bool(INNER_RE.search(line) or VOICEOVER_RE.search(line) or PHONE_RE.search(line))
        if not is_os:
            continue
        voice += chars
        if is_vo:
            vo_blocks += 1
            if shot:
                vo_shots.add(shot)
        else:
            os_blocks += 1
            if shot:
                os_shots.add(shot)
    return {"total_chars": total, "voice_chars": voice,
            "os_blocks": os_blocks, "vo_blocks": vo_blocks,
            "os_shots": os_shots, "vo_shots": vo_shots}


def episode_voice_issues(bodies):
    """每集（一个提示词文件）的画外音/心声配额。跨段统计，只能在文件级调用。"""
    total = voice = 0
    for b in bodies:
        st = voice_stats(b)
        total += st["total_chars"]
        voice += st["voice_chars"]
    if total and voice / total > VOICE_RATIO_CAP + 1e-9:
        pct = voice / total * 100
        return [("WARN", f"本集画外音/心声 {voice}/{total} 字（{pct:.0f}%），超过本项目 30% 配额——"
                         f"画外音是调味不是主食：先删复述画面的旁白，再改画面动作或角色台词"
                         f"（voiceover-weaving.md）")]
    return []


def episode_scene_issues(bodies):
    """每集（一个提示词文件）的场景图号绑定统计。跨段统计，只能在文件级调用。

    真正的 bug 形态是「整集把场景全丢了」（历史上三集 0 处 SCN-、母版图全废），
    而不是「某个纯人物对话段只投了角色图」——后者合法。所以只在集级判定：
      · 整集没有任何 Image=图号 绑定（官方纯文字写法）→ 不索要场景，跳过；
      · 整集有图号绑定但跨段 0 个 SCN- → FAIL；
      · 至少一段挂了 SCN- → 通过（段级不再逐段索要）。
    """
    IMG_CODE_RE = re.compile(r"Image\s+\d+\s*=\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)")
    any_binding = False
    any_scn = False
    for b in bodies:
        defined = dict(parse_fields(b)).get("subject_definitions", "")
        codes = IMG_CODE_RE.findall(defined)
        if codes:
            any_binding = True
            if any(c.startswith("SCN-") for c in codes):
                any_scn = True
    if any_binding and not any_scn:
        return [("FAIL", "本集用了 `Image N = 图号` 绑定，但整集没有任何一段挂载 SCN- 场景图号——"
                         "跨集空间一致性靠场景母版，缺了它每段空间由模型临场编（补 SCN- 图号或重跑 build_h3）")]
    return []


SUBJ_REF_RE = re.compile(r"<Subject (\d+)>")
REF_IMAGE_RE = re.compile(r"Image\s+(\d+)")
REF_SLOT_RE = re.compile(r"Image\s+(\d+)\s*=\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)")
REF_ACTIVE_RE = re.compile(r"(?:Image\s*)?(\d+)", re.I)

# 文件顶「参考图投喂清单」行：`| 段 | Image N | 图号 | 资产 | 控制什么 |`（build_h3 生成）
MANIFEST_ROW_RE = re.compile(
    r"^\|\s*(\d+)\s*\|\s*Image\s+(\d+)\s*\|\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)\s*\|")


def manifest_issues(text, segs):
    """文件顶投喂清单 ↔ 各段 `Image N = 图号` 对账（WARN 级，与 Image 行同类）。

    清单在首个 [subject_definitions] 之前的文件头里，split_segments 不把它算进任何段正文，
    所以这里单独切文件头解析。官方写法（无 Image 绑定行）不要求清单。
    """
    rows = []
    for line in text.splitlines():
        if SEG_START.match(line.strip()):
            break
        m = MANIFEST_ROW_RE.match(line.strip())
        if m:
            rows.append((int(m.group(1)), int(m.group(2)), m.group(3)))
    actual = []
    for i, seg in enumerate(segs, 1):
        sd = dict(parse_fields(seg["body"])).get("subject_definitions", "")
        pairs = [(int(n), c) for n, c in
                 re.findall(r"Image\s+(\d+)\s*=\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)", sd)]
        if pairs:
            actual.append((i, pairs))
    if not actual:
        return []
    if not rows:
        return [("WARN", "本集用了 `Image N = 图号` 绑定，但文件顶没有「参考图投喂清单」——"
                         "conditions 按什么顺序放图没有对照位（build_h3 装配会在文件顶生成该表）")]
    out = []
    by_seg = {}
    for s, n, c in rows:
        by_seg.setdefault(s, []).append((n, c))

    def fmt(ps):
        return ", ".join("Image %d=%s" % p for p in ps)

    for i, pairs in actual:
        got = by_seg.get(i)
        if got is None:
            out.append(("WARN", "第 %d 段有 `Image N = 图号` 声明，顶部投喂清单却没有第 %d 段的行"
                                "（清单要覆盖每一段，conditions 按段放图）" % (i, i)))
        elif got != pairs:
            out.append(("WARN", "第 %d 段投喂清单与正文 Image 行对不上：清单 (%s) ≠ 正文 (%s)——"
                                "顺序或图号不一致，照正文改清单或重跑 build_h3" % (i, fmt(got), fmt(pairs))))
    extra = sorted(set(by_seg) - {i for i, _ in actual})
    if extra:
        out.append(("WARN", "顶部投喂清单有第 %s 段的行，但那些段没有 `Image N = 图号` 声明——删掉多余行或补绑定"
                           % "、".join(map(str, extra))))
    return out


def check_ref_binding(prompt_text, active_refs):
    """P8：提示词参考槽 ↔ 实际挂图（active_refs）双向对账。只 WARN，不阻塞提交。

    prompt 侧槽位 = `Image N` 声明 ∪ 正文 `<Subject N>`（build_h3 两者同号）；
    active_refs = 真正会挂上的参考图，形如 `{"Image N": url}`。两侧任一多出槽位即缺口：
      · 提示词引用了 N、active_refs 没有 → 清单有、图不在：点名 Image N 与图号；
      · active_refs 有 N、提示词没引用 → 图在、清单没有：点名槽位与文件名；
      · 两侧对齐 → 0 条。
    """
    text = str(prompt_text or "")
    prompt_slots = {int(n) for n in REF_IMAGE_RE.findall(text)}
    prompt_slots |= {int(n) for n in SUBJ_REF_RE.findall(text)}
    codes = {int(n): c for n, c in REF_SLOT_RE.findall(text)}

    items = active_refs.items() if hasattr(active_refs, "items") else [
        (slot, "") for slot in (active_refs or [])]
    active = {}
    for slot, url in items:
        m = REF_ACTIVE_RE.fullmatch(str(slot).strip())
        if m:
            active[int(m.group(1))] = str(url or "")

    out = []
    for n in sorted(prompt_slots - set(active)):
        code = codes.get(n)
        name = "Image %d（%s）" % (n, code) if code else "Image %d" % n
        out.append(("WARN", "参考图绑定缺口：提示词引用了 %s，实际只挂 %d 张参考图——缺这一张"
                            "（清单有、图不在）" % (name, len(active))))
    for n in sorted(set(active) - prompt_slots):
        url = active[n]
        fn = os.path.basename(url.split("?", 1)[0]) or url or "（空路径）"
        out.append(("WARN", "参考图绑定缺口：Image %d 挂了图（%s），提示词却没有 Image %d / <Subject %d> 引用"
                            "（图在、清单没有）" % (n, fn, n, n)))
    return out


def inline_bindings(line, known=None):
    """官方绑定写法：`<Subject N> (Sx)` 内联在描述/台词行里。

    返回 [(subject_no, speaker_no), ...]。复合 ID `(S1,S2)` 的处理：
      · 行内主体的已知绑定并集正好等于复合 ID → 视为一致，不再新增（顺序不敏感）
      · 有主体尚未绑定 → 按出现顺序与剩余编号配对
      · 配不上就不猜，交给「未绑定」检查报出来
    """
    known = known or {}
    by_subject = {}
    for sp, sub in known.items():
        by_subject.setdefault(sub, set()).add(sp)
    subs = [(m.start(), m.group(1)) for m in SUBJ_REF_RE.finditer(line)]
    if not subs:
        return []
    out = []
    for gm in SPK_RE.finditer(line):
        members = [int(x) for x in re.findall(r"S(\d+)", gm.group(1))]
        before = [s for s in subs if s[0] < gm.start()]
        if not before:
            continue
        if len(members) == 1:
            out.append((before[-1][1], members[0]))
            continue
        picked = before[-len(members):]
        if len(picked) != len(members):
            continue
        subjects = [sub for _, sub in picked]
        bound = {sub: set(by_subject.get(sub, ())) for sub in subjects}
        already = set().union(*bound.values())
        if already and already == set(members):
            continue
        unbound = [sub for sub in subjects if not bound[sub]]
        remaining = [sp for sp in members if sp not in already]
        if len(unbound) == len(remaining):
            out += list(zip(unbound, remaining))
    return out


def seg_duration(seg, cli_duration, video_model=None):
    """本段时长的优先级：段头标的 > 命令行 --duration > 当前模型段上限。

    一集 4-5 段时长各不相同（12/13/15 混着排），只用一个全局 --duration
    检查所有段，12 秒段的「末镜超时」会被判成合法——必须让每段带上自己的时长。
    写法：`## 段 1 · 13s` 或 `## 段 1（13 秒）`。

    兜底值随出片模型：默认档 2.0 仍是 15 秒（存量行为不变）；2.5 档取规则的
    30 秒上限，否则 25~30 秒段在没标秒数时会被按 15 秒误判。
    """
    m = SEG_DUR_RE.search(seg.get("title") or "")
    if m:
        return float(m.group(1)), "段头"
    if cli_duration is not None:
        return float(cli_duration), "--duration"
    return video_model_rules.segment_rule(video_model).max_seconds, "默认"


def check_segment(seg, duration, allow_dissolve=False, duration_from="",
                  video_model=None):
    """单段判据。`video_model` 只影响「段时长区间」这一条：

    - 默认档（2.0/H3，`fragment_*` 为 None）逐字沿用既有 4-15 秒判定：
      超区间 FAIL、非整数 WARN；
    - 2.5 档（12~30、推荐 25~30、碎段区 16~24）：低于 12 秒 FAIL（内容不足）、
      16~24 秒只 WARN「偏碎、建议合并」、超过 30 秒 WARN（出片前才硬拦）、
      25~30 秒放行。30 秒整不 FAIL。
    """
    issues = []
    body = seg["body"]
    fields = parse_fields(body)
    names = [f for f, _ in fields]
    rule = video_model_rules.segment_rule(video_model)

    # build_h3.py 装配出的骨架把「画面/声音/概要」留给模型，其余由构造即通过。
    # 槽没填就交是半成品，不是 WARN：它看起来是一份格式完美的提示词，投喂必炸。
    holes = sorted(set(SLOT_RE.findall(body)))
    if holes:
        issues.append(("FAIL", "本段还有 %d 个未填槽：%s——这些是留给画面与声音的判断位，"
                               "用 Edit 就地填掉再交（装配说明见 `build_h3.py --help`）"
                               % (len(holes), ", ".join(holes[:8]))))

    if len(body) > PROMPT_CHAR_CAP:
        issues.append(("FAIL", f"本段 {len(body)} 字符，超过官方提示词上限 {PROMPT_CHAR_CAP} 字符"
                               f"（一条请求承载一段；超限请求会被拒绝）"))

    # 段时长区间随出片模型派生（`video_model.segment_rule`，与分镜/出片同一真源）。
    # 默认档分支保留改造前 4-15 秒的原文与判定，存量产物行为逐字不变。
    src = duration_from or "--duration"
    legacy_range = rule.fragment_min_seconds is None
    if duration < rule.min_seconds - 1e-9:
        if legacy_range:
            issues.append(("FAIL", f"段时长 {duration:g} 秒超出官方 4-15 秒区间（取自{src}）——"
                                   f"段时长是本段自己的目标秒数，写在段头 `## 段 1 · 13s`，"
                                   f"H3 单次生成最长 15 秒，60 秒一集必须切成 4-5 段"))
        else:
            issues.append(("FAIL", f"段时长 {duration:g} 秒过短，低于当前模型下限 "
                                   f"{rule.min_seconds:g} 秒（取自{src}）——段时长是本段自己的"
                                   f"目标秒数，写在段头 `## 段 1 · 25s`，或把相邻段并进来"))
    elif duration > rule.max_seconds + 1e-9:
        if legacy_range:
            issues.append(("FAIL", f"段时长 {duration:g} 秒超出官方 4-15 秒区间（取自{src}）——"
                                   f"段时长是本段自己的目标秒数，写在段头 `## 段 1 · 13s`，"
                                   f"H3 单次生成最长 15 秒，60 秒一集必须切成 4-5 段"))
        else:
            issues.append(("WARN", f"段时长 {duration:g} 秒超过单段上限 {rule.max_seconds:g} 秒"
                                   f"（取自{src}）：内容层只提醒，出片前会拦；"
                                   f"按推荐 {rule.preferred_min_seconds:g}~"
                                   f"{rule.preferred_max_seconds:g} 秒拆段"))
    elif (rule.fragment_min_seconds is not None
          and rule.fragment_min_seconds - 1e-9 <= duration
          <= rule.fragment_max_seconds + 1e-9):
        issues.append(("WARN", f"段时长 {duration:g} 秒偏碎，建议合并到 "
                               f"{rule.preferred_min_seconds:g}~"
                               f"{rule.preferred_max_seconds:g} 秒（取自{src}）："
                               f"段数越少越好，合并后段缝更少、一致性更稳"))
    elif abs(duration - round(duration)) > 1e-9:
        issues.append(("WARN", f"段时长 {duration:g} 秒不是整数（取自{src}）：官方按整数秒取值（4,5,…,15），"
                               f"非整数会让末镜时长算不进模型的时间网格"))

    is_six = "subject_definitions" in names
    expected = SIX if is_six else THREE

    if names != expected:
        if set(names) == set(expected):
            issues.append(("FAIL", f"字段顺序错误，应为 {' → '.join(expected)}"))
        else:
            missing = [f for f in expected if f not in names]
            extra = [f for f in names if f not in expected]
            if missing:
                issues.append(("FAIL", f"缺字段：{'、'.join(missing)}"))
            if extra:
                issues.append(("FAIL", f"多余字段：{'、'.join(extra)}"))

    data = dict(fields)
    desc = data.get("detailed_description") or data.get("integrated_multimodal_description") or ""

    shot_marks = re.findall(r"\[Shot (\d+)\]", desc)
    shots = [int(s) for s in shot_marks]          # 归一成 int，兼容 [Shot 01] 补零写法
    if not shots:
        issues.append(("FAIL", "正文没有 [Shot N] 镜号"))
    else:
        if len(shots) != len(set(shots)):
            issues.append(("FAIL", "镜号重复"))
        if shots != list(range(1, len(shots) + 1)):
            issues.append(("FAIL", f"镜号应从 1 起连续递增（实际 {'→'.join(map(str, shots))}）；"
                                   f"跳号或乱序会让镜头序列与参考图绑定错位"))
        first = None
        for blk in re.split(r"(?=\[Shot 0*\d+\])", desc):
            m = re.match(r"\[Shot 0*(\d+)\]", blk)
            if m and int(m.group(1)) == 1:
                first = blk[m.end():]
                break
        if first:
            head = first[:200]
            if re.search(r"At\s+\d{2}:\d{2}", head):
                issues.append(("FAIL", "[Shot 1] 不应带时间戳"))

        raw = re.findall(r"At\s+(\d{2}):(\d{2})\.(\d{3})", desc)
        times = [int(mm) * 60 + int(ss) + int(ms) / 1000 for mm, ss, ms in raw]
        if any(b < a for a, b in zip(times, times[1:])):
            issues.append(("FAIL", "切点时间码未严格递增"))
        if len(times) != len(set(times)):
            issues.append(("FAIL", "切点时间码重复：两个镜写了同一时间点"))
        if times and times[-1] >= duration:
            issues.append(("FAIL", f"末个切点 {times[-1]:.2f}s 超段时长 {duration:g}s"))
        if times and times == sorted(times) and duration:
            edges = [0.0] + times + [duration]
            gaps = [b - a for a, b in zip(edges, edges[1:])]
            short = [g for g in gaps if g < SEG_SEC_MIN]
            if short:
                issues.append(("WARN", f"有 {len(short)} 个镜短于 {SEG_SEC_MIN:g} 秒（最短 {min(short):.2f}s），动作拍不出来（实测经验）"))
            # 单镜上限：长镜拖节奏，且一段 12-15 秒只装得下 2-5 镜
            long = [g for g in gaps if g > SEG_SEC_MAX]
            if long:
                issues.append(("WARN", f"有 {len(long)} 个镜超过 {SEG_SEC_MAX:g} 秒（最长 {max(long):.2f}s）——长镜容易拖节奏，"
                                       f"考虑拆镜或补一个次要动作（衣摆/尘埃/道具）（实测经验）"))
        if len(shots) > SEG_SHOT_BUDGET[-1][3]:
            lo_s, hi_s, lo_n, hi_n = SEG_SHOT_BUDGET[-1]
            issues.append(("WARN", f"{len(shots)} 个镜，{lo_s}-{hi_s} 秒段建议 {lo_n}-{hi_n} 镜，再多动作会糊"))
        if len(shots) > 1 and len(times) != len(shots) - 1:
            issues.append(("FAIL", f"{len(shots)} 个镜号但只有 {len(times)} 个切点时间码。"
                                   f"两种可能：① 时间码没按 At MM:SS.mmm 写（At 0:4、At 4s、At 00:04 都解析不了）；"
                                   f"② 某个镜漏写时间码。此时递增/超时长/单镜时长三项检查未执行，"
                                   f"先修格式再交付"))

        low = desc.lower()
        if not any(v in low for v in CUT_VERBS) and len(shots) > 1:
            issues.append(("WARN", "多镜但没有用官方切镜短语（the camera/shot cuts to…）"))
        for bt in BAD_TRANSITIONS:
            if bt in low:
                if allow_dissolve:
                    issues.append(("WARN", f"使用了 {bt}——已用 `--allow-dissolve` 声明本集剧本确有「【转场】叠化」要求，"
                                           f"放行但仍要抽查成片：H3 对叠化的执行不稳，接缝处优先用硬切 + 末帧回流"))
                else:
                    issues.append(("FAIL", f"使用了 {bt}，非明确要求不得用叠化/淡入淡出。"
                                           f"剧本确实写了【转场】叠化时，跑 `check_h3.py --allow-dissolve` 放行；"
                                           f"不许为了让门闭嘴而把它改成硬切——那是改导演意图"))

        plain = strip_dialogue(desc)
        cjk = re.findall(r"[\u4e00-\u9fa5]", plain)
        if cjk:
            issues.append(("WARN", f"正文 <d> 之外有 {len(cjk)} 个中文字符（正文应全英文）"))

        style_names = sorted(set(EN_NAME_RE.findall(body)))
        if style_names:
            issues.append(("WARN", f"出现导演/工作室名（{', '.join(style_names)}）——画风词必须转译成可见参数"
                                   f"（style-lock §四 / style-library.md）；若是角色名请忽略本条"))

        framed = re.search(r"(同框|同在画面|一同入画|both of them in frame)", desc)
        if framed:
            issues.append(("WARN", "疑似并列主体句式，首镜应单一主体统摄"))

        # 只扫 <d> 之外的画面正文：<d> 内是原语言台词，中文标点/引号合法；
        # 画内文字才要求英文双引号包原语言（h3-video-prompt.md §5.3）
        for pat, label in LEAK_PATTERNS:
            if re.search(pat, plain):
                issues.append(("FAIL", f"检测到{label}，不应出现在 H3 画面正文（<d> 台词内不受此限）"))

        if NEGATION.search(plain):
            issues.append(("WARN", "含否定式表述，正文应只写「有什么」"))

        empty_count = len(re.findall(r"(empty shot|空镜)", desc, re.I))
        if empty_count > 1:
            issues.append(("WARN", f"空镜 {empty_count} 个，每段至多 1 个"))

        if first:
            head = first[:120]
            is_empty = bool(re.search(r"(empty shot|空镜|no people)", head, re.I))
            has_tag = "<Subject" in head
            if not has_tag and not is_empty and names == SIX:
                defined = data.get("subject_definitions", "")
                cand = re.findall(r"<Subject \d+> is ([A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)?)", defined)
                if not any(c.split()[0] in head for c in cand):
                    issues.append(("WARN", "[Shot 1] 缺少具名主体"))

    if is_six:
        # 新增门禁：检查是否残留字面量「待填」
        raw_json = json.dumps(data, ensure_ascii=False)
        if "待填" in raw_json:
            issues.append(("FAIL", "产物中残留字面量「待填」，必须填入实际内容"))

        defined = data.get("subject_definitions", "")
        tags = set(re.findall(r"<Subject (\d+)>", defined))
        if not tags:
            issues.append(("FAIL", "subject_definitions 里没有 <Subject N> 定义"))
        used = set(re.findall(r"<Subject (\d+)>", desc))
        undefined = used - tags
        if undefined:
            issues.append(("FAIL", f"引用了未定义的主体：{', '.join('<Subject %s>' % t for t in sorted(undefined))}"))
        unused = tags - used
        if unused:
            issues.append(("WARN", f"定义了但正文没引用：{', '.join('<Subject %s>' % t for t in sorted(unused))}（参考图会挂不上，请用 <Subject N> 替代人名）"))
        if len(tags) > SUBJECT_SOFT_CAP:
            # 官方限的是「文件数」不是「主体数」：纯文字定义的主体不占图槽
            # （asset-prompts.md C 级角色）。旧写法在这里直接 FAIL，把文档推荐的省槽路线判成违规，
            # 改成「删掉 C 级主体」又会违反 asset-prompts.md——两门夹杀。真正的超限由下面的槽位检查判。
            issues.append(("WARN", f"定义了 {len(tags)} 个 <Subject>：主体数不等于素材数，"
                                   f"纯文字定义的主体不占图槽（真正的上限是图 ≤{IMG_MAX}/视频 ≤{VIDEO_MAX}/音 ≤{AUDIO_MAX}、总数 ≤{TOTAL_MAX}）；"
                                   f"但同框主要人物要 ≤5 人，机检看不到，必须人核"))

        ret = data.get("retention_analysis", "")
        # 「<Subject N> (appears in [Shot 1], …): 取值」是 h3-video-prompt.md 推荐的带插入语写法，
        # 正则不容插入语就会把这种格式的非法值整条漏检
        for tag, val in re.findall(r"<Subject (\d+)>(?:\s*\([^)]*\))?:\s*([a-z_]+)", ret):
            if val not in VISUAL_RETENTION:
                issues.append(("FAIL", f"<Subject {tag}> 保留度取值非法：{val}"))
        for tag, val in re.findall(r"<Audio (\d+)>(?:\s*\([^)]*\))?:\s*([a-z_]+)", ret):
            if val not in AUDIO_RETENTION:
                issues.append(("FAIL", f"<Audio {tag}> 保留度取值非法：{val}（应为 fully_copy/partially_copy/reference/weak_reference）"))
        if SPK_RE.search(ret):
            issues.append(("FAIL", "retention_analysis 里不应出现 (Sx)"))

        summ = data.get("summary", "")
        if summ.strip():
            sm = summ.strip()
            if not sm.startswith("["):
                issues.append(("FAIL", "summary 必须以方括号 task-type 前缀开头（如 [reference generation]）"))
            else:
                end = sm.find("]")
                head = sm[:end + 1]
                inner = head[1:-1]
                parts = [p.strip() for p in inner.split("+") if p.strip()]
                for p in parts:
                    if p not in TASK_TYPES:
                        issues.append(("FAIL", f"summary 前缀含未知 task-type：{p}"))
                if len(parts) != len(set(parts)):
                    issues.append(("WARN", "summary 前缀 task-type 重复，应不重复组合"))

        if "<scenetrans>" in body and "continues" not in body.lower():
            issues.append(("WARN", "<scenetrans> 出现但缺跨镜连续性说明（continues seamlessly across the cut 等）"))

        # 素材绑定（本项目约定，非官方语法）：官方只要求把图源写进 <Subject N> 定义句。
        # 段首那行 `Image N = 图号` 是给人核对投喂顺序的，缺失提示但不阻塞。
        img_nums = set(re.findall(r"Image\s+(\d+)\s*=", defined))
        img_code = dict(re.findall(r"Image\s+(\d+)\s*=\s*([A-Z]{2,4}-\d+)", defined))
        if img_nums:
            miss = tags - img_nums
            if miss:
                issues.append(("WARN", f"<Subject {', '.join(sorted(miss))}> 没有对应的 Image 声明（建议补 Image 行，否则投喂顺序无处对照）"))
            # R2/S2 升级图与母图共用同一图号（asset-prompts.md「参考图档位」）。
            # 旧写法按「编号一一对应」判，把合法的升级图报成孤儿——补图反而挨警告。
            # 改为先按图号归并：同图号的第二张视为升级档，不单独索要 <Subject>。
            matched_codes = {img_code[n] for n in (img_nums & tags) if n in img_code}
            orphan = sorted(n for n in (img_nums - tags)
                            if n not in img_code or img_code[n] not in matched_codes)
            if orphan:
                issues.append(("WARN", f"Image {', '.join(orphan)} 没挂上任何 <Subject>，也不是已有图号的升级档"
                                       f"（升级图要与母图同图号、同源产出，Role 行写明只供结构）"))
            nocode = img_nums - set(img_code)
            if nocode:
                issues.append(("WARN", f"Image {', '.join(sorted(nocode))} 没写图号（CHR-/SCN-/PRP-），无法核对投喂顺序"))

            # 场景绑定改到集级判定（episode_scene_issues）：一个纯人物对话段合法地只投角色图，
            # 段级一律索要 SCN 会误杀 R2 升级图与纯人物段。真正的 bug 形态是整集零场景。

            # Role 行（官方 ref-en §2.1：Subject 定义要说明每张参考图各「提供什么」）：
            # 有 Image 声明就该有一行 Role 把「图 → 主体」的分工落到字面。与 Image 行同级只 WARN，
            # 对错仍靠人核（h3-video-prompt.md §五「机检看不到、必须人核的四条」）。
            role_line = next((l.strip() for l in defined.splitlines()
                              if l.strip().lower().startswith("role:")), "")
            if img_nums and not role_line:
                issues.append(("WARN", "有 Image 声明但缺 Role 行——官方要求说明每张参考图各提供什么"
                                       "（build_h3 装配会带：`Role: Image 1 locks the appearance of <Subject 1>; …`）"))
            elif role_line:
                covered = {n for part in role_line.split(";")
                           for n in re.findall(r"Image\s+(\d+)[^<]*<Subject\s+\d+>", part)}
                lacked = sorted(img_nums - covered, key=int)
                if not covered:
                    issues.append(("WARN", "Role 行没写任何 `Image N … <Subject N>` 对应——"
                                           "官方口径：每张参考图「提供什么」要落到具体主体上"))
                elif lacked:
                    issues.append(("WARN", "Role 行缺 %s 的对应——每张图都要说明它给哪个主体提供什么"
                                           % ", ".join("Image " + n for n in lacked)))

        # 官方 API role 互斥：first_frame/last_frame 与 reference 素材不能混投。
        # 段间末帧回流的锚图写成 <Picture N>，与角色/场景参考图同段出现——
        # 提示词层面合法（<Picture N> 是官方帧锚标签），但投喂时必须全部走 role=reference_image。
        frame_anchors = set(re.findall(r"<Picture (\d+)>", body))
        if frame_anchors and img_nums:
            issues.append(("WARN", f"段内有帧锚 <Picture {', '.join(sorted(frame_anchors))}> 且同时投参考图："
                                   "投喂时全部素材（含锚图）必须走 role=reference_image，"
                                   "锚图不得标 first_frame——官方 API 两种 role 互斥，混投请求被拒"))

        # 官方素材上限（MiniMax-H3 README · H3-Base-Ref2VA）：
        #   Images ≤9、Videos ≤3、Audio ≤3，且 Mixed inputs 总数 ≤12。
        # 帧锚 <Picture N> 也是一张真实投喂的图（SKILL.md「role 互斥」），过去只数 Image 行会漏算。
        image_files = set(img_nums) | set(frame_anchors)
        # 视频/音频槽按「整段里出现过的标签」数，不只数 subject_definitions：
        # 正文或 summary 引用了 <Video 2>/<Audio 2> 却没在定义段落过编号，官方照样按投喂文件计数——
        # 只数定义段会漏算，把超限的请求判成合法。
        video_slots = len(set(re.findall(r"<Video (\d+)>", body)))
        audio_slots = len(set(re.findall(r"<Audio (\d+)>", body)))
        total_slots = len(image_files) + video_slots + audio_slots
        if len(image_files) > IMG_MAX:
            issues.append(("FAIL", f"参考图 {len(image_files)} 张（含帧锚 <Picture>），超过官方上限 {IMG_MAX}"))
        if video_slots > VIDEO_MAX:
            issues.append(("FAIL", f"<Video N> {video_slots} 个，超过官方参考视频上限 {VIDEO_MAX}"
                                   f"（每段 2-15 秒、视频总时长 ≤15 秒——素材时长机检看不到，要人核）"))
        if audio_slots > AUDIO_MAX:
            issues.append(("FAIL", f"<Audio N> {audio_slots} 个，超过官方参考音频上限 {AUDIO_MAX}"
                                   f"（每段 2-15 秒、音频总时长 ≤15 秒）"))
        if audio_slots and not (image_files or video_slots):
            issues.append(("FAIL", f"投了 {audio_slots} 段参考音频却没有图或视频——"
                                   f"官方 Ref2VA 不接受纯音频+文本，音频必须与图/视频同投"))
        if total_slots > TOTAL_MAX:
            issues.append(("FAIL", f"素材总数 {total_slots}（图 {len(image_files)} + 视频 {video_slots} + 音 {audio_slots}），"
                                   f"超过官方混合输入上限 {TOTAL_MAX}（跨所有文件类型计数）"))

    # 只统计台词行里的 Sx 作为「开口顺序」；定义行里的 (Sx) 是绑定声明，不参与排序。
    dlg_body = "\n".join(l for l in body.splitlines() if "<d>" in l)
    speakers = speaker_ids(dlg_body)
    if speakers:
        first_order = []
        for s in speakers:
            if s not in first_order:
                first_order.append(s)
        if first_order != sorted(first_order):
            issues.append(("FAIL", f"(Sx) 编号未按首现顺序：{first_order}"))
        if first_order and first_order[0] != 1:
            issues.append(("WARN", f"首个说话人编号是 S{first_order[0]}，应从 S1 起"))

        # 说话人绑定：Sx 是「第 x 个开口的人」，与 <Subject N> 的编号不要求相同。
        # 每个 Sx 必须能落到某个主体上，否则声音/音色挂到谁只能靠猜——这是串音的主要来源。
        # 两种写法都认：
        #   ① 官方写法（推荐）：台词行内联 <Subject N> (Sx)，说话即绑定
        #   ② 旧写法（兼容）：definition 行末尾 speaks as (Sx)
        defined_all = data.get("subject_definitions", "")
        decl, subj_spks = {}, {}

        def add_binding(sub, sp, where):
            if sp in decl and decl[sp] != sub:
                issues.append(("FAIL", f"(S{sp}) 被 <Subject {decl[sp]}> 和 <Subject {sub}> "
                                       f"同时绑定（{where}）：声音绑定必须唯一"))
            decl[sp] = sub
            subj_spks.setdefault(sub, set()).add(sp)

        for line in defined_all.splitlines():
            sm = re.match(r"\s*<Subject (\d+)>(.*)", line)
            if not sm:
                continue
            comp = composite_speakers(sm.group(2))
            if comp:
                issues.append(("FAIL", f"<Subject {sm.group(1)}> 的定义行声明了复合 ID「({comp[0]})」："
                                       f"复合 ID 表示多人同时开口，只能用于多主体内联绑定"
                                       f"（如 `<Subject 1> and <Subject 2> (S1,S2)`）；"
                                       f"一个主体只能声明自己那一个 (Sx)"))
            for sp in set(speaker_ids(sm.group(2))):
                add_binding(sm.group(1), sp, "定义行")
        for line in body.splitlines():
            for sub, spk in inline_bindings(line, decl):
                add_binding(sub, spk, "行内")
        for sub, sps in subj_spks.items():
            if len(sps) > 1:
                issues.append(("FAIL", f"<Subject {sub}> 绑定了多个发声编号 {sorted(sps)}："
                                       f"一个主体只能有一个声音"))

        # 官方允许「未定义主体的发声源」用稳定声音描述 + (Sx)，如
        # `A low, hoarse male voice (S1) says in an off-screen voiceover: …`。
        voice_only = set()
        for line in body.splitlines():
            for rx in (VOICE_ONLY_RE, NARRATOR_RE):
                for mm in rx.finditer(line):
                    voice_only.update(int(x) for x in re.findall(r"S(\d+)", mm.group(1)))

        used = sorted(set(speaker_ids(dlg_body)))
        for sp in used:
            if sp not in decl and sp not in voice_only:
                issues.append(("FAIL", f"台词标了 (S{sp})，但没有任何主体绑定它——官方写法在台词行写 "
                                       f"<Subject N> (S{sp})；旧写法在定义行写 speaks as (S{sp})；"
                                       f"画外音/旁白没有对应主体时，用稳定声音描述 + (S{sp})"
                                       f"（如 `A low, hoarse male voice (S{sp})`）。"
                                       f"三种都没有，音色无法绑定"))
        for line in defined_all.splitlines():
            if "<Audio" not in line:
                continue
            am = re.search(r"<Audio (\d+)>.*?for\s+<Subject (\d+)>(?:\s*\(S(\d+)\))?", line)
            if am and am.group(3):
                owner = decl.get(am.group(3))
                if owner and owner != am.group(2):
                    issues.append(("FAIL", f"<Audio {am.group(1)}> 声称绑定 <Subject {am.group(2)}>，"
                                           f"但 (S{am.group(3)}) 属于 <Subject {owner}>：音色会挂错人"))

    sound = data.get("overall_soundscape", "") + data.get("non_diegetic_music", "")
    if "<d>" in sound:
        issues.append(("FAIL", "声音两段里出现了台词 <d>，台词只放正文"))

    # 画外音/心声：官方公式 + 闭口证据 + 每段/每集配额（voiceover-weaving.md §一）
    # 前两条从前只 WARN，于是「心声写成张嘴台词」带着绿标交付出去——它们正是口型串音的
    # 直接成因，一律 FAIL；而且**逐行判**：闭口证据必须紧跟自己那一句，写在段里别处不算。
    vs = voice_stats(body)
    for l in desc.splitlines():
        if "<d>" not in l:
            continue
        if OFFSCREEN_LOOSE_RE.search(l) and not (VOICEOVER_RE.search(l) or PHONE_RE.search(l)):
            issues.append(("FAIL", "这句画外声没写官方固定短语 `says in an off-screen voiceover`"
                                   "（只写 off-screen / voice-over / narrates 都不算，base-en §4.4）："
                                   "`%s`" % l.strip()[:80]))
        if (INNER_RE.search(l) or VOICEOVER_RE.search(l) or PHONE_RE.search(l)) \
                and not LIPS_RE.search(l):
            issues.append(("FAIL", "这句画外声缺闭口证据 `lips remain completely closed`"
                                   "（官方要求紧跟本句 </d> 之后；说话人不在画面里就写画面里那个人）："
                                   "`%s`" % l.strip()[:80]))
    if vs["vo_blocks"] > 1:
        issues.append(("WARN", f"本段心声 {vs['vo_blocks']} 块，应 ≤1 块/段——"
                               f"段内多段心声会把 4-15 秒压成有声书"))
    if len(vs["os_shots"]) > 2:
        issues.append(("WARN", f"本段画外音跨 {len(vs['os_shots'])} 个镜头（应 ≤2）——"
                               f"画外音铺满全段时，观众看的是 PPT"))
    if len(vs["vo_shots"]) > 1:
        issues.append(("WARN", f"本段心声跨 {len(vs['vo_shots'])} 个镜头（应 ≤1）——"
                               f"心声只压在一个人物反应镜上，别跟着剪辑跑"))
    if re.search(r"[{}]", SLOT_RE.sub("", desc)):
        issues.append(("WARN", "正文出现花括号 {}——台词/发声标记只认 `<d>…</d>`，"
                               "不要用 {} 或 {{}} 包台词"))

    return {"title": seg["title"], "shots": len(shots), "issues": issues,
            "duration": duration, "duration_from": src, "lines": seg.get("lines") or []}


def explain_hits(r, msgs):
    """把报错钉到段内原文行：命中 `[Shot N]` / `Image N` / `<Subject N>` / `<Audio N>` / `<d>` 台词片段。
    过去只给规则文案，模型只能重吐整段英文（一段 ≤7000 字符）——定点改一行就够。"""
    lines = r.get("lines") or []
    blocks = []
    for msg in msgs:
        loc = []
        for pat in (r"\[Shot\s*\d+\]", r"Image\s*\d+", r"<Subject\s*\d+[^>]*>",
                    r"<Audio\s*\d+>", r"<Video\s*\d+>"):
            for tok in dict.fromkeys(re.findall(pat, msg)):
                for idx, ln in enumerate(lines):
                    if tok.lower() in ln.lower():
                        loc.append(f"第 {idx + 1} 行 `{ln.strip()[:90]}`")
                        break
        for frag in list(dict.fromkeys(re.findall(r"[「]([^」]{4,40})[」]", msg)))[:1]:
            for idx, ln in enumerate(lines):
                if frag in ln:
                    loc.append(f"第 {idx + 1} 行 `{ln.strip()[:90]}`")
                    break
        if loc:
            blocks.append("      ↳ " + "；".join(list(dict.fromkeys(loc))[:3]))
    return blocks


def report(results, summary_only=False, fail_only=False, explain=False):
    fails = warns = waived_n = 0
    quiet = summary_only or fail_only
    multi_ep = len({r.get("ep") for r in results if r.get("ep") is not None}) > 1
    for i, r in enumerate(results, 1):
        ep_fails = [m for lv, m in r["issues"] if lv == "FAIL"]
        ep_waived = [m for lv, m in r["issues"] if lv == "WAIVED"]
        ep_warns = [m for lv, m in r["issues"] if lv not in ("FAIL", "WAIVED")]
        fails += len(ep_fails)
        warns += len(ep_warns)
        waived_n += len(ep_waived)
        dur = r.get("duration")
        head = (f"第 {r['ep']} 集 " if multi_ep and r.get("ep") else "") + \
               f"段 {r.get('seg_index') or i}"
        if r["title"]:
            head += f" · {r['title']}"
        head += f"  {r['shots']} 镜"
        if dur and r.get("duration_from") != "段头":
            head += f"  ｜ 段时长 {dur:g}s（段头未标秒数，按{r.get('duration_from')}兜底）"
        # 已豁免的不折叠：越门要看得见
        if quiet and not ep_fails and not ep_waived and (fail_only or not ep_warns):
            continue
        if quiet and not ep_fails:
            print(f"△ {head}  WARN {len(ep_warns)} 条（{warn_categories(ep_warns)}）"
                  + (f" 已豁免 {len(ep_waived)} 条" if ep_waived else ""))
            continue
        print(f"{'✗' if ep_fails else '✓'} {head}")
        if quiet:
            for m in ep_fails:
                print(f"    FAIL  {m}  〔码 {gw.code_for('h3', m)}〕")
            for m in ep_waived:
                print(f"    已豁免 {m}")
        else:
            for lv, msg in r["issues"]:
                if lv == "FAIL":
                    print(f"    FAIL  {msg}  〔码 {gw.code_for('h3', msg)}〕")
                else:
                    print(f"    {'已豁免' if lv == 'WAIVED' else 'warn'}  {msg}")
        if explain and (ep_fails or ep_warns):
            for blk in explain_hits(r, ep_fails + ep_warns):
                print(blk)
    print(f"\n合计 {len(results)} 段 · FAIL {fails} · WARN {warns}"
          + (f" · 已豁免 {waived_n}" if waived_n else ""))
    if fails:
        print("⛔ FAIL 必须清零。")
    return 1 if fails else 0


_WARN_CATS = (("素材", "素材槽"), ("Image", "图号"), ("Subject", "主体"), ("段", "段时长"),
              ("Shot", "镜头"), ("台词", "台词"), ("发声", "发声绑定"), ("画风", "画风锚"),
              ("时间码", "时间码"), ("英文", "语言"))


def warn_categories(msgs):
    cats = {}
    for m in msgs:
        for key, label in _WARN_CATS:
            if key in m:
                cats[label] = cats.get(label, 0) + 1
                break
        else:
            cats["其他"] = cats.get("其他", 0) + 1
    return "、".join(f"{k} {v}" for k, v in sorted(cats.items(), key=lambda kv: -kv[1])[:4])



GOOD = """[subject_definitions]
<Subject 1> is Lin Wan, a 26-year-old Chinese woman with shoulder-length black hair tied loosely, pale oval face, thin brows, a faint mole under her right eye, wearing a washed grey coat over a white knit sweater. Her voice is low, slightly hoarse, and she speaks slowly.
<Subject 2> is Lu Shiyan, a 31-year-old Chinese man with short black hair combed back, sharp jawline, cold flat gaze, wearing a charcoal suit. His voice is deep, clipped, and he speaks fast.

[summary]
[reference generation] The target video shows the two exchanging words on the stone landing.

[retention_analysis]
<Subject 1>: fully_preserved
<Subject 2>: fully_preserved

[detailed_description]
[Shot 1] <Subject 1> stands two steps below a grey stone landing, both hands gripping a registration booklet, knuckles pale.
[Shot 2] At 00:04.000, the camera cuts to a medium close-up of <Subject 2> walking down the steps, eyes fixed past her.
<Subject 2> (S1), the young man with a deep, clipped, fast voice, says at a brisk pace: <d>[Chinese] 签了它，我们两清。</d>
[Shot 3] At 00:08.500, the shot cuts to the face of <Subject 1>. Wind lifts the corner of the booklet.
<Subject 1> (S2), the young woman with a low, hoarse, slow voice, says at an even pace: <d>[Chinese] 你就这么急？</d>

[overall_soundscape]
Light winter wind, distant traffic hum, paper rustling.

[non_diegetic_music]
Sparse low piano, single notes.
"""

BAD = """[subject_definitions]
<Subject 1> is Lin Wan.

[summary]
reference generation

[detailed_description]
[Shot 1] At 00:02.000, the camera cuts to 林晚站在台阶下面，手里攥着户口本。
[Shot 2] At 00:01.000, cross-dissolve to her face. She does not move.
The woman (S2) says: <d>[Chinese] 你就这么急？</d>
The man (S1) says: <d>[Chinese] 签了它。</d>
@CHR-001 出现在【站位声明】里

[overall_soundscape]
台词：<d>[Chinese] 你这算什么</d>
"""


MISMATCH = """[subject_definitions]
Image 1 = CHR-001 (A); Image 3 = SCN-001 (B).
<Subject 1> is A.
<Subject 2> is B.

[summary]
[reference generation] The target video shows the two exchanging words on the stone landing.

[retention_analysis]
<Subject 1>: fully_preserved
<Subject 2>: fully_preserved

[detailed_description]
[Shot 1] <Subject 1> stands inside <Subject 2>.

[overall_soundscape]
Wind through bamboo.

[non_diegetic_music]
None.
"""


# R2/S2 升级档：Image 3 与 Image 1 共用图号 CHR-001（asset-prompts.md「参考图档位」）。
# 这条样例的意义是「文档推荐的写法必须零告警」——旧配对逻辑会把它判成孤儿图。
UPGRADE = """[subject_definitions]
Image 1 = CHR-001 (A); Image 2 = CHR-002 (B); Image 3 = CHR-001 (A, R2 side-view structure only).
<Subject 1> is A, a young woman with a low voice; she speaks as (S1).
<Subject 2> is B, a young man with a deep voice; he speaks as (S2).
Role: Image 1 locks the appearance of <Subject 1>; Image 2 locks the appearance of <Subject 2>; Image 3 provides the side-view structure for <Subject 1>.

[summary]
[reference generation] The two meet on the stone landing.

[retention_analysis]
<Subject 1>: fully_preserved
<Subject 2>: fully_preserved

[detailed_description]
[Shot 1] <Subject 1> waits below the steps, facing <Subject 2>.
[Shot 2] At 00:06.000, the camera cuts to a close-up of <Subject 1>.

[overall_soundscape]
Wind through the eaves.

[non_diegetic_music]
None.
"""


def cmd_selftest(_args):
    g = check_segment({"title": "", "body": GOOD}, 12)
    gf = [m for lv, m in g["issues"] if lv == "FAIL"]
    assert not gf, f"合格样例不应有 FAIL，实际：{gf}"
    assert not g["issues"], f"合格样例连 WARN 都不该有（抄它就该零告警），实际：{g['issues']}"
    assert g["shots"] == 3, f"应识别 3 镜，实际 {g['shots']}"

    b = check_segment({"title": "", "body": BAD}, 12)
    bf = " ".join(m for lv, m in b["issues"] if lv == "FAIL")
    assert "切点时间码未严格递增" in bf, "应检出时间码乱序"
    assert "[Shot 1] 不应带时间戳" in bf, "应检出首镜时间戳"
    assert "叠化" in bf or "cross-dissolve" in bf, "应检出禁用转场"
    assert "缺字段" in bf, "应检出缺字段"
    assert "@ 素材锚点" in bf or "七段式栏名" in bf, "应检出泄漏"
    assert "台词" in bf, "应检出台词混入声音段"

    # <d> 内的原语言台词允许中文引号；<d> 外的画内文字才要求英文引号
    in_dlg = check_segment({"title": "", "body": GOOD.replace("签了它，我们两清。", "“你来了。”")}, 12)
    assert not [m for lv, m in in_dlg["issues"] if lv == "FAIL"], \
        f"<d> 内中文引号不应误报：{in_dlg['issues']}"
    out_dlg = check_segment({"title": "", "body": GOOD.replace(
        "Wind lifts the corner of the booklet.", "The words “你来了” appear on the wall.")}, 12)
    assert any("中文引号" in m for lv, m in out_dlg["issues"] if lv == "FAIL"), \
        f"<d> 外的中文引号应 FAIL：{out_dlg['issues']}"

    # 官方写法 `<Subject N> (Sx)` 内联即绑定：GOOD 不含旧声明也必须零告警
    assert "speaks as" not in GOOD, "GOOD 应示范官方内联绑定，不再使用旧声明"
    # 兼容旧写法：删掉内联绑定、改回定义行 speaks as (Sx) 也必须零告警
    legacy = GOOD.replace("<Subject 2> (S1), the young man", "The young man").replace(
        "<Subject 1> (S2), the young woman", "The young woman").replace(
        "His voice is deep, clipped, and he speaks fast.",
        "His voice is deep, clipped, and he speaks fast; he speaks as (S1).").replace(
        "Her voice is low, slightly hoarse, and she speaks slowly.",
        "Her voice is low, slightly hoarse, and she speaks slowly; she speaks as (S2).")
    lg = check_segment({"title": "", "body": legacy}, 12)
    assert not lg["issues"], f"旧声明写法应继续兼容且零告警，实际：{lg['issues']}"
    # 两处绑定都删掉 → 必须 FAIL
    unbound = check_segment({"title": "", "body": GOOD.replace(
        "<Subject 2> (S1), the young man with a deep, clipped, fast voice, says",
        "The young man with a deep, clipped, fast voice (S1) says")}, 12)
    assert any("speaks as (S1)" in m for lv, m in unbound["issues"] if lv == "FAIL"), \
        f"未绑定的说话人应 FAIL：{unbound['issues']}"
    # 复合 ID 的官方写法：两个主体按顺序配对 (S1,S2)
    comp_ok = check_segment({"title": "", "body": GOOD.replace(
        "[Shot 3] At 00:08.500",
        "<Subject 1> and <Subject 2> (S1,S2) answer together: <d>[Chinese] 好。</d>\n"
        "[Shot 3] At 00:08.500")}, 12)
    assert not [m for lv, m in comp_ok["issues"] if lv == "FAIL"], \
        f"官方复合内联绑定不应 FAIL：{comp_ok['issues']}"

    # 时间码格式写错 → 必须 FAIL（否则递增/超时长/单镜时长三项检查被静默跳过）
    for bad_fmt in ("At 0:4", "At 4s", "At 00:04"):
        v = check_segment({"title": "", "body": GOOD.replace("At 00:04.000", bad_fmt)
                           .replace("At 00:08.500", "At 00:08.500" if bad_fmt == "At 00:04" else
                                    ("At 0:8" if bad_fmt == "At 0:4" else "At 8s"))}, 12)
        vf = " ".join(m for lv, m in v["issues"] if lv == "FAIL")
        assert "切点时间码" in vf, f"时间码写成 {bad_fmt!r} 应 FAIL，实际：{v['issues']}"

    # 镜号跳号 / 乱序 → FAIL
    skip = check_segment({"title": "", "body": GOOD.replace("[Shot 3]", "[Shot 9]")}, 12)
    skipf = " ".join(m for lv, m in skip["issues"] if lv == "FAIL")
    assert "连续递增" in skipf, f"镜号跳号应 FAIL：{skipf}"
    reorder_body = GOOD.replace("[Shot 2] At 00:04.000", "[Shot 3] At 00:04.000") \
                       .replace("[Shot 3] At 00:08.500", "[Shot 2] At 00:08.500")
    reorder = check_segment({"title": "", "body": reorder_body}, 12)
    rf = " ".join(m for lv, m in reorder["issues"] if lv == "FAIL")
    assert "连续递增" in rf, f"镜号乱序应 FAIL：{rf}"

    m = check_segment({"title": "", "body": MISMATCH}, 12)
    mw = " ".join(x for lv, x in m["issues"] if lv == "WARN")
    assert "没有对应的 Image 声明" in mw, f"应提示 Subject 无 Image 绑定：{mw}"
    assert "没挂上任何 <Subject>" in mw, f"应提示 Image 无 Subject 定义：{mw}"

    # 带插入语的保留度（h3-video-prompt.md 推荐写法）→ 非法值仍必须被检出
    ret_bad = check_segment({"title": "", "body": GOOD.replace(
        "<Subject 1>: fully_preserved",
        "<Subject 1> (appears in [Shot 1], [Shot 3]): totaly_preserved")}, 12)
    rbf = " ".join(x for lv, x in ret_bad["issues"] if lv == "FAIL")
    assert "取值非法" in rbf, f"带插入语的保留度应检出非法取值，实际：{ret_bad['issues']}"
    ret_ok = check_segment({"title": "", "body": GOOD.replace(
        "<Subject 1>: fully_preserved",
        "<Subject 1> (appears in [Shot 1], [Shot 3]): fully_preserved")}, 12)
    assert not [x for lv, x in ret_ok["issues"] if lv == "FAIL"], f"合法带插入语写法不应报错：{ret_ok['issues']}"

    # 帧锚 + 参考图同段 → WARN 官方 role 互斥（末帧回流投喂纪律）
    anchor = check_segment({"title": "", "body": GOOD.replace(
        "<Subject 1> is Lin Wan",
        "Image 1 = CHR-001 (anchor); Image 2 = CHR-002.\n"
        "<Picture 1> is the first frame of [Shot 1], from the previous segment's last frame.\n"
        "<Subject 1> is Lin Wan")}, 12)
    aw = " ".join(x for lv, x in anchor["issues"] if lv == "WARN")
    assert "role=reference_image" in aw and "互斥" in aw, f"帧锚+参考图应提示 role 互斥：{anchor['issues']}"

    # ── 以下逐条治「文档合法写法被机检判违规」的两门夹杀，以及一处假 PASS ──

    # 升级图（同图号第二张）必须零告警：文档推荐 R2/S2 补一张同源侧脸图
    up = check_segment({"title": "", "body": UPGRADE}, 12)
    assert not up["issues"], f"R2 升级图写法应零告警，实际：{up['issues']}"

    # Role 行（官方 ref-en §2.1：每张参考图「提供什么」要落到具体主体）：
    # 缺行 → WARN；只盖住部分图 → WARN 点名缺哪张
    no_role = check_segment({"title": "", "body": UPGRADE.replace(
        "Role: Image 1 locks the appearance of <Subject 1>; Image 2 locks the appearance of <Subject 2>; "
        "Image 3 provides the side-view structure for <Subject 1>.\n", "")}, 12)
    nrw = " ".join(x for lv, x in no_role["issues"] if lv == "WARN")
    assert "缺 Role 行" in nrw, f"有 Image 声明但没 Role 行应 WARN：{no_role['issues']}"
    half_role = check_segment({"title": "", "body": UPGRADE.replace(
        "; Image 3 provides the side-view structure for <Subject 1>", "")}, 12)
    hrw = " ".join(x for lv, x in half_role["issues"] if lv == "WARN")
    assert "Role 行缺 Image 3" in hrw, f"Role 行没盖全每张图应 WARN 点名：{half_role['issues']}"

    # 文件顶投喂清单 ↔ 正文 Image 行：一致零告警；缺清单/图号错/缺段都要报
    SEG_A = """[subject_definitions]
Image 1 = CHR-001 (A); Image 2 = CHR-002 (B); Image 3 = SCN-001 (C).
<Subject 1> is A, a young woman; she speaks as (S1).
<Subject 2> is B, a young man; he speaks as (S2).
<Subject 3> is C, a courtyard.
Role: Image 1 locks the appearance of <Subject 1>; Image 2 locks the appearance of <Subject 2>; Image 3 locks the location of <Subject 3>.

[summary]
[reference generation] The two meet in the courtyard.

[retention_analysis]
<Subject 1>: fully_preserved
<Subject 2>: fully_preserved
<Subject 3>: partially_preserved

[detailed_description]
[Shot 1] <Subject 1> waits below the steps of <Subject 3>.
[Shot 2] At 00:06.000, the camera cuts to <Subject 2>.

[overall_soundscape]
Wind through the eaves.

[non_diegetic_music]
None.
"""
    MAN = ("| 段 | Image N | 图号 | 资产 | 控制什么 |\n"
           "|---|---|---|---|---|\n"
           "| 1 | Image 1 | CHR-001 | 林晚 | 脸型骨相 |\n"
           "| 1 | Image 2 | CHR-002 | 陆时衍 | 脸型骨相 |\n"
           "| 1 | Image 3 | SCN-001 | 祠堂 | 空间结构 |\n"
           "| 2 | Image 1 | CHR-001 | 林晚 | 脸型骨相 |\n"
           "| 2 | Image 2 | CHR-002 | 陆时衍 | 脸型骨相 |\n"
           "| 2 | Image 3 | SCN-001 | 祠堂 | 空间结构 |\n\n")
    whole = "## 段 1\n\n" + SEG_A + "\n## 段 2\n\n" + SEG_A
    assert not manifest_issues(MAN + whole, split_segments(MAN + whole)), \
        f"清单与正文一致应零告警：{manifest_issues(MAN + whole, split_segments(MAN + whole))}"
    m_no = manifest_issues(whole, split_segments(whole))
    assert m_no and "投喂清单" in m_no[0][1], f"用了 Image 行却没有清单应 WARN：{m_no}"
    m_bad = manifest_issues(MAN.replace("| 2 | Image 2 | CHR-002", "| 2 | Image 2 | SCN-009"),
                            split_segments(MAN + whole))
    assert any("对不上" in x for lv, x in m_bad), f"清单图号写错应 WARN：{m_bad}"
    m_miss = manifest_issues(MAN.replace(
        "| 2 | Image 1 | CHR-001 | 林晚 | 脸型骨相 |\n| 2 | Image 2 | CHR-002 | 陆时衍 | 脸型骨相 |\n"
        "| 2 | Image 3 | SCN-001 | 祠堂 | 空间结构 |\n", ""), split_segments(MAN + whole))
    assert any("没有第 2 段的行" in x for lv, x in m_miss), f"清单缺段应 WARN：{m_miss}"
    m_extra = manifest_issues(MAN + "| 3 | Image 1 | CHR-001 | 林晚 | 脸型骨相 |\n\n",
                              split_segments(MAN + "| 3 | Image 1 | CHR-001 | 林晚 | 脸型骨相 |\n\n" + whole))
    assert any("但那些段没有" in x for lv, x in m_extra), f"清单多出无图段应 WARN：{m_extra}"
    # 官方写法（整集没有 Image 行）不索要清单
    assert not manifest_issues(GOOD + "\n## 段 2\n\n" + GOOD, split_segments(GOOD + "\n## 段 2\n\n" + GOOD)), \
        "无 Image 绑定的官方写法不该被索要投喂清单"

    # 主体数 ≠ 素材数：11 个主体 + 3 张图，不得 FAIL 成「超过素材上限」
    many = "\n".join(f"<Subject {i}> is extra figure {i}." for i in range(3, 12))
    sub = check_segment({"title": "", "body": GOOD.replace(
        "[summary]", many + "\nImage 1 = CHR-001 (A); Image 2 = CHR-002 (B); Image 3 = SCN-001 (C).\n\n[summary]")}, 12)
    subf = " ".join(x for lv, x in sub["issues"] if lv == "FAIL")
    assert "超过素材上限" not in subf, f"纯文字主体不占图槽，不该 FAIL：{subf}"
    subw = " ".join(x for lv, x in sub["issues"] if lv == "WARN")
    assert "主体数不等于素材数" in subw, f"11 个主体应 WARN 并转人核同框数：{sub['issues']}"

    # 复合 ID (S1,S2) 过去匹配不到 → 发声绑定校验静默跳过（假 PASS），现在必须检出
    comp = check_segment({"title": "", "body": GOOD.replace(
        "<Subject 1> (S2), the young woman with a low, hoarse, slow voice, says",
        "The two answer together (S2,S3) says")}, 12)
    compf = " ".join(x for lv, x in comp["issues"] if lv == "FAIL")
    assert "speaks as (S2)" in compf and "speaks as (S3)" in compf, \
        f"复合 ID 里每个编号都要查绑定：{comp['issues']}"
    comp_decl = check_segment({"title": "", "body": GOOD.replace(
        "Her voice is low, slightly hoarse, and she speaks slowly.",
        "Her voice is low, slightly hoarse, and she speaks slowly; they speak as (S2,S3).")}, 12)
    assert any("复合 ID" in x for lv, x in comp_decl["issues"] if lv == "FAIL"), \
        f"主体声明复合 ID 应 FAIL：{comp_decl['issues']}"

    # —— 画外音/心声（voiceover-weaving.md）——
    # 官方公式：says in an off-screen voiceover + 紧跟闭口证据；合法写法零告警
    os_line = ("<Subject 2> (S1) says in an off-screen voiceover: "
               "<d>[Chinese] 签了它，我们两清。</d> while his lips remain completely closed.")
    os_body = GOOD.replace(
        "<Subject 2> (S1), the young man with a deep, clipped, fast voice, says at a brisk pace: "
        "<d>[Chinese] 签了它，我们两清。</d>", os_line)
    os_seg = check_segment({"title": "", "body": os_body}, 12)
    assert not os_seg["issues"], f"官方画外音写法应零告警：{os_seg['issues']}"

    # 未定义主体的画外音：官方允许「稳定声音描述 + (Sx)」，不得判成未绑定
    voice_only_body = GOOD.replace(
        "<Subject 2> (S1), the young man with a deep, clipped, fast voice, says at a brisk pace: "
        "<d>[Chinese] 签了它，我们两清。</d>",
        "A low, hoarse male voice (S1) says in an off-screen voiceover: "
        "<d>[Chinese] 签了它，我们两清。</d> while the on-screen woman's lips remain completely closed.")
    vo_only = check_segment({"title": "", "body": voice_only_body}, 12)
    assert not [m for lv, m in vo_only["issues"] if lv == "FAIL"], \
        f"官方 voice description + (Sx) 不应 FAIL：{vo_only['issues']}"

    # 缺闭口证据 / 只写 off-screen 不写官方短语 → FAIL（原为 WARN，心声张嘴就是这么带绿标交付的）
    no_lips = check_segment({"title": "", "body": os_body.replace(
        " while his lips remain completely closed.", "")}, 12)
    assert any("闭口证据" in m for lv, m in no_lips["issues"] if lv == "FAIL"), \
        f"缺 lips remain completely closed 应 FAIL：{no_lips['issues']}"
    loose = check_segment({"title": "", "body": os_body.replace(
        "says in an off-screen voiceover", "says off-screen")}, 12)
    assert any("固定短语" in m for lv, m in loose["issues"] if lv == "FAIL"), \
        f"只写 off-screen 应 FAIL：{loose['issues']}"
    # 闭口证据写在段里别处：官方是「紧跟本句」，隔一句就不算绑定
    far_apart = os_body.replace(os_line, os_line.replace(
        " while his lips remain completely closed", "")) + \
        "\nThe bystanding maid's lips remain completely closed."
    apart = check_segment({"title": "", "body": far_apart}, 12)
    assert any("闭口证据" in m for lv, m in apart["issues"] if lv == "FAIL"), \
        f"闭口证据不紧跟本句应 FAIL：{apart['issues']}"

    # 心声一段 2 块 / 跨 2 镜 → WARN
    two_vo = os_body.replace(
        os_line,
        "<Subject 2> (S1) says in an off-screen voiceover as an inner monologue: "
        "<d>[Chinese] 签了它。</d> while his lips remain completely closed.").replace(
        "<Subject 1> (S2), the young woman with a low, hoarse, slow voice, says at an even pace: "
        "<d>[Chinese] 你就这么急？</d>",
        "<Subject 1> (S2) says in an off-screen voiceover as an inner monologue: "
        "<d>[Chinese] 你就这么急？</d> while her lips remain completely closed.")
    two = check_segment({"title": "", "body": two_vo}, 12)
    tw = " ".join(m for lv, m in two["issues"] if lv == "WARN")
    assert "应 ≤1 块/段" in tw and "跨 2 个镜头" in tw, f"两段心声应 WARN：{two['issues']}"

    # 画外音跨 3 镜 → WARN（三镜各压一条画外音）
    os3 = os_body.replace(
        "[Shot 1] <Subject 1> stands two steps below a grey stone landing, both hands gripping a registration booklet, knuckles pale.",
        "[Shot 1] <Subject 1> stands two steps below a grey stone landing, both hands gripping a registration booklet, knuckles pale.\n"
        "A low, hoarse male voice (S1) says in an off-screen voiceover: "
        "<d>[Chinese] 一。</d> while his lips remain completely closed.").replace(
        os_line,
        os_line + "\nA low, hoarse male voice (S1) says in an off-screen voiceover: "
        "<d>[Chinese] 二。</d> while his lips remain completely closed.").replace(
        "<Subject 1> (S2), the young woman with a low, hoarse, slow voice, says at an even pace: "
        "<d>[Chinese] 你就这么急？</d>",
        "<Subject 1> (S2), the young woman with a low, hoarse, slow voice, says at an even pace: "
        "<d>[Chinese] 你就这么急？</d>\n"
        "A low, hoarse male voice (S1) says in an off-screen voiceover: "
        "<d>[Chinese] 三。</d> while his lips remain completely closed.")
    o3 = check_segment({"title": "", "body": os3}, 12)
    assert any("跨 3 个镜头" in m for lv, m in o3["issues"] if lv == "WARN"), \
        f"画外音跨 3 镜应 WARN：{o3['issues']}"

    # 花括号包台词 → WARN（官方只认 <d>）
    brace = check_segment({"title": "", "body": GOOD.replace(
        "签了它，我们两清。", "{签了它，我们两清。}")}, 12)
    assert any("花括号" in m for lv, m in brace["issues"] if lv == "WARN"), \
        f"花括号台词应 WARN：{brace['issues']}"

    # 每集 30% 配额：跨段统计；稀释到 30% 以下不报
    assert any("30% 配额" in m for lv, m in episode_voice_issues([os_body]) if lv == "WARN"), \
        "整集只有画外音时应报 30% 配额"
    diluted = os_body.replace(
        "[overall_soundscape]",
        "<Subject 2> (S1) says: <d>[Chinese] " + "字" * 40 + "</d>\n\n[overall_soundscape]")
    assert not episode_voice_issues([diluted]), f"稀释到 30% 以下不该报：{episode_voice_issues([diluted])}"
    assert not episode_voice_issues([]), "空集不该报配额"

    # 官方 Output duration 4-15 秒：过去只查上限，3 秒段照过
    assert any("4-15 秒区间" in x for lv, x in
               check_segment({"title": "", "body": GOOD}, 3)["issues"] if lv == "FAIL"), "3 秒段应 FAIL"
    assert any("不是整数" in x for lv, x in
               check_segment({"title": "", "body": GOOD}, 12.5)["issues"] if lv == "WARN"), "12.5 秒应 WARN"

    # 参考视频要计入混合总数；纯音频+文本官方不接受
    over = check_segment({"title": "", "body": GOOD.replace(
        "[summary]",
        "Image 4 = CHR-004 (D); Image 5 = CHR-005 (E); Image 6 = CHR-006 (F); Image 7 = CHR-007 (G); "
        "Image 8 = CHR-008 (H); Image 9 = CHR-009 (I); Image 10 = CHR-010 (J).\n"
        "<Video 1> sets the walk cycle.\n<Video 2> sets the turn.\n<Video 3> sets the fall.\n"
        "<Audio 1> is a low female voice.\n<Audio 2> is a deep male voice.\n<Audio 3> is a child voice.\n\n"
        "[summary]")}, 12)
    overf = " ".join(x for lv, x in over["issues"] if lv == "FAIL")
    assert "混合输入上限 12" in overf and "视频 3" in overf, f"视频槽应计入总数：{over['issues']}"
    solo_audio = check_segment({"title": "", "body": GOOD.replace(
        "[summary]", "<Audio 1> is a low female voice.\n\n[summary]")}, 12)
    assert any("纯音频" in x for lv, x in solo_audio["issues"] if lv == "FAIL"), \
        f"只投音频不投图/视频应 FAIL：{solo_audio['issues']}"

    # 槽位要按「整段出现的标签」数：定义段没写、只在 summary/正文引用的 <Video N> 官方照样占槽
    offdef = check_segment({"title": "", "body": GOOD.replace(
        "on the stone landing.",
        "on the stone landing. <Video 1> sets the walk. <Video 2> sets the turn. "
        "<Video 3> sets the fall. <Video 4> sets the getup.")}, 12)
    assert any("参考视频上限 3" in x for lv, x in offdef["issues"] if lv == "FAIL"), \
        f"定义段外引用的视频槽必须计入：{offdef['issues']}"

    # 段头秒数优先于 --duration：8 秒段里 8.5 秒的切点，用全局 15 秒检查会整条漏判
    assert seg_duration({"title": "段 2 · 13s"}, None) == (13.0, "段头")
    assert seg_duration({"title": "段 2（13 秒）"}, None) == (13.0, "段头")
    assert seg_duration({"title": ""}, 12) == (12.0, "--duration")
    assert seg_duration({"title": "段 1 · 祠堂门口"}, None) == (15.0, "默认")
    t8 = {"title": "段 1 · 8s", "body": GOOD}
    d8, s8 = seg_duration(t8, 15)
    r8 = check_segment(t8, d8, duration_from=s8)
    assert (d8, s8) == (8.0, "段头") and r8["duration_from"] == "段头"
    assert any("超段时长 8s" in x for lv, x in r8["issues"] if lv == "FAIL"), \
        f"8 秒段的 8.5s 切点必须 FAIL：{r8['issues']}"
    assert not any("超段时长" in x for lv, x in
                   check_segment(t8, 15, duration_from="段头")["issues"] if lv == "FAIL"), \
        "同一份正文按 15 秒检查时不该报超时长——差的就是段头那个数"

    # 剧本确实要求叠化时 --allow-dissolve 放行（降级 WARN），默认仍 FAIL
    d_ok = check_segment({"title": "", "body": BAD}, 12, allow_dissolve=True)
    assert not any("cross-dissolve" in x for lv, x in d_ok["issues"] if lv == "FAIL"), \
        f"--allow-dissolve 后叠化不应 FAIL：{d_ok['issues']}"

    dup = check_segment({"title": "", "body": GOOD.replace("At 00:08.500", "At 00:04.000")}, 12)
    dupf = " ".join(x for lv, x in dup["issues"] if lv == "FAIL")
    assert "切点时间码重复" in dupf, f"应检出两个镜写同一切点：{dupf}"

    pad = check_segment({"title": "", "body": GOOD.replace("[Shot 3]", "[Shot 03]")}, 12)
    assert pad["shots"] == 3, f"[Shot 03] 补零应识别为 3 镜，实际 {pad['shots']}"

    tight = check_segment({"title": "", "body": GOOD.replace("At 00:08.500", "At 00:04.800")}, 12)
    tw = " ".join(x for lv, x in tight["issues"] if lv == "WARN")
    assert "短于 1.5 秒" in tw, f"应提示单镜过短：{tw}"

    # 单镜 >6 秒 → WARN
    drag = check_segment({"title": "", "body": GOOD}, 15)
    dw = " ".join(x for lv, x in drag["issues"] if lv == "WARN")
    assert "超过 6 秒" in dw, f"末镜 6.5s 应提示单镜过长：{dw}"

    # 零人名铁律：H3 正文出现导演/工作室名 → WARN（H3 英文正文是 Seedance 版机检的盲区）
    star = check_segment({"title": "", "body": GOOD.replace(
        "[overall_soundscape]", "In the style of Ghibli animation.\n\n[overall_soundscape]")}, 12)
    sw = " ".join(x for lv, x in star["issues"] if lv == "WARN")
    assert "导演/工作室名" in sw, f"应提示零人名转译：{sw}"

    # 分段：三种写法都要切对（标题 / 纯空行 / ---）
    assert len(split_segments(GOOD + "\n\n" + GOOD)) == 2, "空行连排的两段应切出 2 段"
    assert len(split_segments("## 段 1\n\n" + GOOD + "\n\n## 段 2\n\n" + GOOD)) == 2, "带标题的两段应切出 2 段"
    assert len(split_segments(GOOD + "\n---\n" + GOOD)) == 2, "--- 分隔的两段应切出 2 段"
    titled = split_segments("## 段 2\n\n" + GOOD)[0]
    assert titled["title"] == "段 2", f"段名应取标题行，实际 {titled['title']!r}"
    # 段后备注不能被吞进最后一个字段（否则尾注里的 <d> 会被判成声音段混台词）
    tail = GOOD + "\n\n## 待办\n\n补一版 <d>[Chinese] 台词</d> 的走位 ZZNOTE。\n"
    assert len(split_segments(tail)) == 1, "段后备注不应多切出一段"
    assert "ZZNOTE" not in split_segments(tail)[0]["body"], "段后备注不应进段正文"
    # 段正文里的 <d> 仍在正文（GOOD 自带台词），只是不再被误判成声音段
    data = dict(parse_fields(split_segments(GOOD)[0]["body"]))
    sound = data.get("overall_soundscape", "") + data.get("non_diegetic_music", "")
    assert "<d>" not in sound, "声音两段本就不该有台词"

    # 官方硬限：提示词超 7000 字符 → FAIL
    long = check_segment({"title": "", "body": GOOD + "x" * 7000}, 12)
    assert any("7000" in m for lv, m in long["issues"] if lv == "FAIL"), f"超 7000 字符应 FAIL：{long['issues']}"

    # 官方素材上限：图 >9 → FAIL
    slots = check_segment({"title": "", "body": GOOD.replace(
        "[summary]",
        "Image 1 = CHR-001; Image 2 = CHR-002; Image 3 = CHR-003; Image 4 = CHR-004;\n"
        "Image 5 = CHR-005; Image 6 = CHR-006; Image 7 = CHR-007; Image 8 = CHR-008;\n"
        "Image 9 = CHR-009; Image 10 = CHR-010.\n\n[summary]", 1)}, 12)
    sf = " ".join(m for lv, m in slots["issues"] if lv == "FAIL")
    assert "官方上限 9" in sf, f"图槽 >9 应 FAIL：{slots['issues']}"

    # 官方素材上限：音频 >3 → FAIL
    over_audio = check_segment({"title": "", "body": GOOD.replace(
        "<Subject 1> is Lin Wan",
        "<Audio 1> is v1. <Audio 2> is v2. <Audio 3> is v3. <Audio 4> is v4.\n<Subject 1> is Lin Wan")}, 12)
    assert any("参考音频上限 3" in m for lv, m in over_audio["issues"] if lv == "FAIL"), \
        f"音频 >3 应 FAIL：{over_audio['issues']}"

    # ── 两条新增硬门禁的 mutation 反例（证明门会咬人）──

    # 「待填」残留：正文里留着字面量「待填」→ FAIL；填实后 → 无此 FAIL
    todo_bad = check_segment({"title": "", "body": GOOD.replace(
        "[reference generation] The target video shows the two exchanging words on the stone landing.",
        "[reference generation] 待填.")}, 12)
    assert any("残留字面量「待填」" in m for lv, m in todo_bad["issues"] if lv == "FAIL"), \
        f"残留待填应 FAIL：{todo_bad['issues']}"
    todo_ok = check_segment({"title": "", "body": GOOD}, 12)
    assert not any("待填" in m for lv, m in todo_ok["issues"]), \
        f"合法正文不应误报待填：{todo_ok['issues']}"

    # 集级场景门：整集有图号绑定却 0 个 SCN- → FAIL
    no_scene = ("[subject_definitions]\n"
                "Image 1 = CHR-001 (A); Image 2 = CHR-002 (B).\n"
                "<Subject 1> is A, a woman.\n<Subject 2> is B, a man.\n"
                "Role: Image 1 locks the appearance of <Subject 1>; Image 2 locks the appearance of <Subject 2>.\n")
    assert episode_scene_issues([no_scene]), "整集有绑定却无 SCN- 应 FAIL"
    # 至少一段挂 SCN- → 通过（段级纯人物段合法共存）
    with_scene = no_scene + ("\n[subject_definitions]\n"
                "Image 1 = CHR-001 (A); Image 2 = SCN-001 (B).\n"
                "<Subject 1> is A, a woman.\n<Subject 2> is B, a hall.\n")
    assert not episode_scene_issues([no_scene, with_scene]), "有一段挂 SCN- 应通过"
    # 官方纯文字写法（整集无 Image 绑定）→ 不索要场景
    assert not episode_scene_issues([GOOD]), "官方无图号绑定的写法不该被索要 SCN"

    print("✓ self-test 通过（字段/时间码/转场/泄漏/声音分层/首镜/素材绑定/Role 行/文件顶投喂清单对账/帧锚role互斥/补零镜号/"
          "官方内联发声绑定+旧声明兼容/三种分段写法/段后备注隔离/7000字符/素材上限/带插入语保留度/"
          "升级图零告警/主体数≠素材数/复合ID绑定/段时长4-15整数/段头秒数优先于--duration/视频槽定义段外也计数/视频计入总数/纯音频拒收/"
          "画外音官方公式+闭口证据/voice-only主体/心声配额/30%全集配额/花括号/--allow-dissolve/待填残留/集级场景绑定门）")
    return 0


def cmd_scope_selftest():
    """新门反例：折叠不吞 FAIL、作用域不多不漏、explain 只给真存在的行。"""
    import contextlib
    import io

    def build(text, ep, si):
        segs = split_segments(text)
        dur, src = seg_duration(segs[0], None)
        r = check_segment(segs[0], dur, False, src)
        r["ep"], r["seg_index"] = ep, si
        return r

    good, bad, mis = build(GOOD, 1, 1), build(BAD, 2, 1), build(MISMATCH, 2, 2)
    assert any(lv == "FAIL" for lv, _ in bad["issues"]), "反例样本必须自带 FAIL，否则这条自测没牙"
    assert in_scope(parse_episodes_arg("2"), None) is True, "拿不到集号必须留在作用域内"
    assert in_scope(None, 5), "不限作用域时全查"

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = report([good, bad, mis], summary_only=True)
    txt = buf.getvalue()
    assert rc == 1, "有 FAIL 时折叠模式退出码必须仍是 1"
    assert f"第 {bad['ep']} 集" in txt and "✗" in txt, "FAIL 段不许被折叠掉"
    assert "合计 3 段" in txt, "末行合计必须照打"
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        report([good, bad, mis])
    t2 = buf2.getvalue()
    nf = lambda s: len(re.findall(r"(?m)^    FAIL ", s))
    nw = lambda s: len(re.findall(r"(?m)^    warn ", s))
    assert nf(t2) == nf(txt), "折叠模式查出的 FAIL 条数必须与展开模式一致（判据没放宽）"
    assert nw(t2) > nw(txt), "展开模式必须给更多 warn 明细"
    assert len(t2) > len(txt), "折叠模式的回灌量必须严格小于展开模式"

    hits = explain_hits(bad, [m for lv, m in bad["issues"]][:6])
    for blk in hits:
        assert "第 " in blk, f"explain 只能引用真实行号：{blk}"
    assert explain_hits(bad, ["这条文案里没有任何可反查的记号"]) == [], "无线索不许编造行号"
    print("✓ scope self-test 通过（作用域 / 折叠不吞 FAIL / 回灌量确实下降 / explain 不造行号）")
    return 0


def main():
    p = argparse.ArgumentParser(description="MiniMax H3 视频提示词机检")
    p.add_argument("path", nargs="?", help="提示词文件或目录（不传则取 --project 下的 prompts/）")
    p.add_argument("--project", help="项目目录：给了它就能省掉 path")
    p.add_argument("--duration", type=float, default=None,
                   help="段时长兜底值（官方区间 4-15，不传则用段头标的秒数；两者都没有时按 15 检查并告警）")
    p.add_argument("--allow-dissolve", action="store_true",
                   help="本集剧本确有「【转场】叠化」要求时放行叠化（降级为 WARN），不得为过门而改导演意图")
    add_scope_args(p)
    p.add_argument("--segment", help="只查这些段（逗号分隔，如 2 或 2,3）；配合 --episode 做段级重跑")
    p.add_argument("--explain", action="store_true",
                   help="有问题时反查段内原文行（`↳ 第 N 行 …`），定点改那一行，别重吐整段英文")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--scope-self-test", action="store_true",
                   help="只跑作用域/折叠/explain 三条新门的反例")
    args = p.parse_args()

    if args.self_test:
        return cmd_selftest(args)
    if args.scope_self_test:
        return cmd_scope_selftest()
    if not args.path:
        # 路径全从 --project 推：在哪个目录敲这条命令都一样，不会误扫到技能自己的 scripts/
        if args.project:
            args.path = os.path.join(args.project, "prompts")
        else:
            p.print_help()
            return 2
    if not os.path.exists(args.path):
        print(f"✗ 路径不存在：{args.path}"
              + (f"（由 --project {args.project} 推出，这一层没有 prompts/。"
                 f"先跑 ledger.py next --project \"{args.project}\" 确认台账在这层；"
                 f"台账确实不在，就照它的提示找回上一个会话的项目，别在错目录新建一个）"
                 if args.project else ""), file=sys.stderr)
        return 2

    files = sorted(glob.glob(os.path.join(args.path, "*.md"))) if os.path.isdir(args.path) else [args.path]
    # `_模板.md` 是给人复制用的骨架，不是某一集
    kept = [f for f in files if not os.path.basename(f).startswith("_")]
    if files and not kept:
        print(f"✗ {args.path} 里只有模板（_模板.md），还没有本集提示词——"
              f"先复制成 ep-NNN.md 再填；缺哪一层跑 "
              f'python "<技能目录>/ledger.py" next --project "<项目目录>" 问',
              file=sys.stderr)
        return 2
    files = kept
    # 项目当前出片模型：只有给了 --project 才读得到；读不到就是默认档（存量行为）。
    project_model = (video_model_rules.read_video_model(args.project)
                     if getattr(args, "project", None) else None)
    results = []
    for fp in files:
        if not os.path.isfile(fp):
            print(f"✗ 文件不存在：{fp}——提示词目录用整目录检查：\n    "
                  f'python "<技能目录>/check_h3.py" --project "<项目目录>"',
                  file=sys.stderr)
            return 2
        with open(fp, encoding="utf-8", errors="replace") as f:
            text = f.read()
        integrity = integrity_issues(text)
        segs = split_segments(text)
        file_results = []
        for si, seg in enumerate(segs, 1):
            dur, src = seg_duration(seg, args.duration, project_model)
            r = check_segment(seg, dur, args.allow_dissolve, src, project_model)
            r["ep"] = ep_of_file(fp)
            r["seg_index"] = si
            file_results.append(r)
        if len(segs) > 1 and args.duration is None and all(r["duration_from"] != "段头" for r in file_results):
            # 一集各段秒数不同：整集共用一个兜底值时，短段的「末镜超时/切点越界」会被漏判
            file_results[0]["issues"].append((
                "WARN", f"本集 {len(segs)} 段都没在段头标秒数，全部按 "
                        f"{video_model_rules.segment_rule(project_model).max_seconds:g} 秒兜底检查——"
                        f"12/13 秒段的末镜超时会漏判。写法：`## 段 1 · 13s`（或跑机检时传 --duration）"))
        ep = episode_voice_issues([s["body"] for s in segs])
        if ep and file_results:
            file_results[0]["issues"].extend(ep)
        sc = episode_scene_issues([s["body"] for s in segs])
        if sc and file_results:
            file_results[0]["issues"].extend(sc)
        if integrity and file_results:
            file_results[0]["issues"].extend(integrity)
        for mf in manifest_issues(text, segs):
            if file_results:
                file_results[0]["issues"].append(mf)
        results.extend(file_results)

    if not results:
        print("✗ 没找到可检查的段（需要以 [subject_definitions] 或 [integrated_multimodal_description] 开头）", file=sys.stderr)
        return 2
    want = parse_episodes_arg(args.episode)
    want_seg = parse_episodes_arg(args.segment)
    scoped = [r for r in results if in_scope(want, r["ep"]) and in_scope(want_seg, r["seg_index"])]
    if (want or want_seg) and not scoped:
        print(f"✗ --episode {args.episode} --segment {args.segment} 没有命中任何段"
              f"（现有 {sorted({(r['ep'], r['seg_index']) for r in results})[:12]}）", file=sys.stderr)
        return 2
    if args.project:
        # 台账里登记过理由的越门降为 WAIVED（仍打印，不再算 FAIL）
        scoped = [dict(r, issues=gw.apply(args.project, "h3", r["issues"])) for r in scoped]
    return report(scoped, summary_only=args.summary_only,
                  fail_only=args.fail_only, explain=args.explain)


if __name__ == "__main__":
    sys.exit(main())
