#!/usr/bin/env python3
"""check_h3.py — MiniMax H3 视频提示词机检（纯标准库）

检查项（对齐官方 base/ref 两份指南的格式约束）：
  字段完整性与顺序 · 时间码递增与上限 · 切镜动词白名单 · 正文英文
  标签定义与引用 · 保留度取值 · (Sx) 编号顺序 · 七段式残留泄漏
  首镜具名主体 · 否定式 · 素材绑定（提示级，不阻塞交付）

用法（由 Web 分镜工作台/交付页调用；纯函数入口 `run_gate(project, ...)`）：
    Web 分镜工作台的分镜诊断
    `verify_all` 调用 `run_gate(project, chapter=..., segment=..., duration=..., ...)`
"""

import contextlib
import glob
import io
import os
import re
import sys
import json

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 作用域/折叠参数与 check_script.py 共用同一份实现（gate_scope.py）
from studio_core.gate_scope import (parse_chapters_arg,  # noqa: E402
                        in_scope, chapter_of_file)
from studio_core import gate_waivers as gw # noqa: E402  带理由豁免（台账 overrides）
from studio_core import video_model as video_model_rules # noqa: E402  段长区间随出片模型派生
from studio_core.drama_format import SLOT_RE            # noqa: E402  装配骨架的待填槽（唯一真源）

SIX = ["subject_definitions", "summary", "retention_analysis",
       "detailed_description", "overall_soundscape", "non_diegetic_music"]
THREE = ["integrated_multimodal_description", "overall_soundscape", "non_diegetic_music"]

# ↓↓↓ 官方口径常量：唯一真源已抽到 `studio_core.limits`（叶子模块）。
# 这里 re-export 旧名，保持既有调用与契约测试不变；改数值去 limits.py，
# 并同步 references/h3-video-prompt.md §六「硬约束」表。
from studio_core.limits import (  # noqa: E402
    IMG_MAX, VIDEO_MAX, AUDIO_MAX, TOTAL_MAX,
    SEG_MIN_DUR, SEG_MAX_DUR, SEG_SEC_MIN, SEG_SEC_MAX,
    SEG_SHOT_BUDGET, SUBJECT_SOFT_CAP, PROMPT_CHAR_CAP,
)

OUT_FPS = 24
OUT_AUDIO_KHZ = 32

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
                     f"`<d>` 已不是原文。请从分镜工作台重新编译或导出打包，"
                     f"不要从渲染后的 Markdown 复制")]


def split_segments(text):
    """把一章的多段提示词拆成段。返回每段的标题与正文。

    段起点以 `[subject_definitions]` / `[integrated_multimodal_description]` 为准：
    一章 4-5 段就是 4-5 个这样的段头。所以三种写法都能切：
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
VOICE_RATIO_CAP = 0.30   # 每章画外音+心声 ≤ 全章合词字符数的 30%（本项目约定）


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


def chapter_voice_issues(bodies):
    """每章（一个提示词文件）的画外音/心声配额。跨段统计，只能在文件级调用。"""
    total = voice = 0
    for b in bodies:
        st = voice_stats(b)
        total += st["total_chars"]
        voice += st["voice_chars"]
    if total and voice / total > VOICE_RATIO_CAP + 1e-9:
        pct = voice / total * 100
        return [("WARN", f"本章画外音/心声 {voice}/{total} 字（{pct:.0f}%），超过本项目 30% 配额——"
                         f"画外音是调味不是主食：先删复述画面的旁白，再改画面动作或角色台词"
                         f"（voiceover-weaving.md）")]
    return []


def chapter_scene_issues(bodies, project=None):
    """每章（一个提示词文件）的场景图号绑定统计。跨段统计，只能在文件级调用。

    真正的 bug 形态是「整章把场景全丢了」（历史上三章 0 处 SCN-、母版图全废），
    而不是「某个纯人物对话段只投了角色图」——后者合法。所以只在章级判定：
      · 整章没有任何 Image=图号 绑定（官方纯文字写法）→ 不索要场景，跳过；
      · 整章有图号绑定但跨段 0 个 SCN- → FAIL；
      · 至少一段挂了 SCN- → 通过（段级不再逐段索要）。
    v4 口径：若 ref_manifest 里根本没有 video_ready 的 SCN，则降为 WARN——
    这是「缺图按文字降级」，不是装配漏图；不能逼装配器写假 Image 行。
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
        if project:
            from studio_core import ref_manifest as _rm
            m = _rm.load_manifest(project)
            if m and not [c for c in (_rm.ready_asset_codes(project, m) if hasattr(_rm, "ready_asset_codes") else [])
                              if c.startswith("SCN-")]:
                return [("WARN", "本章没有任何 SCN- 场景母图可挂（ref_manifest 无 video_ready 场景）："
                         "按 v4 文字降级，不伪造 Image 行；补场景母版后在工作台重编")]
        return [("FAIL", "本章用了 `Image N = 图号` 绑定，但整章没有任何一段挂载 SCN- 场景图号——"
                         "跨章空间一致性靠场景母版，缺了它每段空间由模型临场编（补齐 SCN- 图号并重编）")]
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
        return [("WARN", "本章用了 `Image N = 图号` 绑定，但文件顶没有「参考图投喂清单」——"
                         "conditions 按什么顺序放图没有对照位（由编译器自动生成该表）")]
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
                                "顺序或图号不一致，照正文修正或重新编译分镜" % (i, fmt(got), fmt(pairs))))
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
      · 行内主体的已知绑定全量合并后正好等于复合 ID → 视为一致，不再新增（顺序不敏感）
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
    """本段时长优先读段头；2.5 可退命令行/模型上限，固定目标档缺段头即失败。"""
    m = SEG_DUR_RE.search(seg.get("title") or "")
    if m:
        return float(m.group(1)), "段头"
    rule = video_model_rules.segment_rule(video_model)
    if rule.target_seconds is not None:
        return 0.0, "缺段头"
    if cli_duration is not None:
        return float(cli_duration), "--duration"
    return rule.max_seconds, "默认"


def check_segment(seg, duration, allow_dissolve=False, duration_from="",
                  video_model=None, is_final=False):
    """单段判据。2.0/H3 非尾段精确目标秒数，尾段允许平台下限到目标秒数。

    2.5 保持原区间判定：低于下限 FAIL、超过上限 WARN、碎段区只 WARN。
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
                               "请在分镜工作台补全后重编"
                               % (len(holes), ", ".join(holes[:8]))))

    if len(body) > PROMPT_CHAR_CAP:
        issues.append(("FAIL", f"本段 {len(body)} 字符，超过官方提示词上限 {PROMPT_CHAR_CAP} 字符"
                               f"（一条请求承载一段；超限请求会被拒绝）"))

    # 段长判定与分镜、保存、出片共用 video_model.segment_rule 真源。
    src = duration_from or "--duration"
    if rule.target_seconds is not None:
        if src == "缺段头":
            issues.append(("FAIL", "固定目标模型缺段头秒数，无法校验提交时长"))
        elif not video_model_rules.duration_matches_rule(rule, duration, is_final=is_final):
            if duration < rule.min_seconds - 1e-9:
                detail = "尾段也须达到平台下限 %g 秒" % rule.min_seconds
            elif not is_final:
                detail = "非尾段必须精确等于固定目标 %g 秒" % rule.target_seconds
            else:
                detail = "尾段只允许 %g~%g 秒" % (rule.min_seconds, rule.target_seconds)
            issues.append(("FAIL", f"段时长 {duration:g} 秒不符合当前模型固定目标 "
                                   f"{rule.target_seconds:g} 秒（取自{src}）：{detail}"))
    elif duration < rule.min_seconds - 1e-9:
        issues.append(("FAIL", f"段时长 {duration:g} 秒过短，低于当前模型下限 "
                               f"{rule.min_seconds:g} 秒（取自{src}）——段时长是本段自己的"
                               f"目标秒数，写在段头 `## 段 1 · 25s`，或把相邻段并进来"))
    elif duration > rule.max_seconds + 1e-9:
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
        issues.append(("WARN", f"段时长 {duration:g} 秒不是整数（取自{src}）：官方按整数秒取值，"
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
                    issues.append(("WARN", f"使用了 {bt}——已声明本章剧本确有「【转场】叠化」要求，"
                                           f"放行但仍要抽查成片：H3 对叠化的执行不稳，接缝处优先用硬切 + 末帧回流"))
                else:
                    issues.append(("FAIL", f"使用了 {bt}，非明确要求不得用叠化/淡入淡出。"
                                           f"剧本确实写了【转场】叠化时，在交付核对时用 "
                                           f"`verify_all.py --allow-dissolve` 放行；"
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

            # 场景绑定改到章级判定（chapter_scene_issues）：一个纯人物对话段合法地只投角色图，
            # 段级一律索要 SCN 会误杀 R2 升级图与纯人物段。真正的 bug 形态是整章零场景。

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
        # 帧锚 <Picture N> 也是一张真实投喂的图（docs/production-rules.md「role 互斥」），过去只数 Image 行会漏算。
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

    # 画外音/心声：官方公式 + 闭口证据 + 每段/每章配额（voiceover-weaving.md §一）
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
    multi_chapter = len({r.get("chapter") for r in results if r.get("chapter") is not None}) > 1
    for i, r in enumerate(results, 1):
        ep_fails = [m for lv, m in r["issues"] if lv == "FAIL"]
        ep_waived = [m for lv, m in r["issues"] if lv == "WAIVED"]
        ep_warns = [m for lv, m in r["issues"] if lv not in ("FAIL", "WAIVED")]
        fails += len(ep_fails)
        warns += len(ep_warns)
        waived_n += len(ep_waived)
        dur = r.get("duration")
        head = (f"第 {r['chapter']} 章 " if multi_chapter and r.get("chapter") else "") + \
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


def run_gate(project, chapter=None, segment=None, duration=None,
             allow_dissolve=False, summary_only=False, fail_only=False, explain=False):
    """门禁纯函数：返回 (退出码, 输出文本)，不解析 argv。"""
    target = os.path.join(project, "prompts")
    if not os.path.isdir(target):
        return 2, f"✗ 提示词目录不存在：{target}"

    files = sorted(glob.glob(os.path.join(target, "*.md")))
    # `_模板.md` 是给人复制用的骨架，不是某一章；`ch-*.seedance.md` 是衍生交付物，
    # 不是 H3 六段式，扫进来会把它当成「缺 integrated_multimodal_description」的第 4 段。
    kept = [f for f in files
            if not os.path.basename(f).startswith("_")
            and not os.path.basename(f).endswith(".seedance.md")]
    if files and not kept:
        return 2, (f"✗ {target} 里只有模板（_模板.md），还没有本章提示词——"
                   f"先复制成 ch-NNN.md 再填；缺哪一层看 Web 项目台的「下一层缺什么」")

    project_model = video_model_rules.read_video_model(project)
    results = []
    for fp in kept:
        if not os.path.isfile(fp):
            return 2, f"✗ 文件不存在：{fp}"
        with open(fp, encoding="utf-8", errors="replace") as f:
            text = f.read()
        integrity = integrity_issues(text)
        segs = split_segments(text)
        file_results = []
        for si, seg in enumerate(segs, 1):
            dur, src = seg_duration(seg, duration, project_model)
            r = check_segment(seg, dur, allow_dissolve, src, project_model,
                              is_final=(si == len(segs)))
            r["chapter"] = chapter_of_file(fp)
            r["seg_index"] = si
            file_results.append(r)
        if len(segs) > 1 and duration is None and all(r["duration_from"] != "段头" for r in file_results):
            # 一章各段秒数不同：整章共用一个兜底值时，短段的「末镜超时/切点越界」会被漏判
            file_results[0]["issues"].append((
                "WARN", f"本章 {len(segs)} 段都没在段头标秒数，全部按 "
                        f"{video_model_rules.segment_rule(project_model).max_seconds:g} 秒兜底检查——"
                        f"12/13 秒段的末镜超时会漏判。写法：`## 段 1 · 13s`"))
        ep = chapter_voice_issues([s["body"] for s in segs])
        if ep and file_results:
            file_results[0]["issues"].extend(ep)
        sc = chapter_scene_issues([s["body"] for s in segs], project=project)
        if sc and file_results:
            file_results[0]["issues"].extend(sc)
        if integrity and file_results:
            file_results[0]["issues"].extend(integrity)
        for mf in manifest_issues(text, segs):
            if file_results:
                file_results[0]["issues"].append(mf)
        results.extend(file_results)

    if not results:
        return 2, "✗ 没找到可检查的段（需要以 [subject_definitions] 或 [integrated_multimodal_description] 开头）"
    want = parse_chapters_arg(chapter)
    want_seg = parse_chapters_arg(segment)
    scoped = [r for r in results if in_scope(want, r["chapter"]) and in_scope(want_seg, r["seg_index"])]
    if (want or want_seg) and not scoped:
        return 2, (f"✗ --chapter {chapter} --segment {segment} 没有命中任何段"
                   f"（现有 {sorted({(r['chapter'], r['seg_index']) for r in results})[:12]}）")
    scoped = [dict(r, issues=gw.apply(project, "h3", r["issues"])) for r in scoped]

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = report(scoped, summary_only=summary_only, fail_only=fail_only, explain=explain)
    return rc, buf.getvalue().strip()
