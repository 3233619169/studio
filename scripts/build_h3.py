# AI生成
#!/usr/bin/env python3
"""build_h3.py — 从剧本 + 台账 + 画风锁 + 接线单装配 prompts/ep-NNN.md 骨架

为什么要有这个脚本：一集 H3 提示词里真正需要判断的只有「这一镜画面里发生了什么」，
其余全是查表与拼串——顶部参考图投喂清单、`Image N = 图号 (字母)`、`<Subject N>` 定义句、
Role 行、`(Sx)` 发声编号、段头秒数、切点时间码、保留度、画风句、英文外观锁、台词行本身。以前这些由模型手打，
于是 SKILL.md 必须写一整段「别凭记忆搭结构」，而手打错一处就要多跑一轮机检多改一轮。
装配器把它们变成**由构造即通过**：⛔ 不放宽任何判据，`check_h3.py` 照旧独立重跑，
产物不豁免机检，未填的槽反而会被 `check_h3` 判 FAIL（填没填逃不掉）。

镜内内容不再是一个自由文本槽。一镜 = **镜头契约**（word 见 `shot_contract.py`）：
    · 事实位 size/angle/light/move/dur 由本脚本从剧本镜头行**确定性派生**（模型不许改）
    · 判断位 subject/facing/start/change/stop/background（+段末 end_frame、选填 prop/
      light_delta/intent）由模型写在 `model/ep-NNN.json`，本脚本**只渲染不创作**
    · 台词行的**口型状态也不进判断位**：由 `drama_format.lip_state()` 从剧本括号注
      （（画外）/（心声）/（电话）与说话人）确定性派生，再由
      `shot_contract.render_dialogue_line()` 拼官方骨架

契约缺位/越界 → 不编译，一次报全（`shot_contract.shot_issues`）

留给模型的段级槽（用 Edit 就地填，别整份重写）：
    {{TODO_VOICEOVER_n}} 第 n 个「本段没有已定义主体的说话人」的**稳定声音描述**
                        （官方 ref-en §5.1：`A low, hoarse male voice`）。一个说话人一条，
                        全集所有镜头复用同一串；句子骨架仍由代码拼，模型不写句子。
    {{TODO_SUMMARY_N}}  第 N 段一句话英文概要
    {{TODO_SOUND_N}}    第 N 段声层（音效/环境声）
    {{TODO_MUSIC_N}}    第 N 段配乐
    {{TODO_VOICE_n}}    人物英文音色句、{{TODO_SCENE_n}} 场景英文空间句——**每项目只填一次**，
                        填进 assets/人物提示词.md 与 assets/场景提示词.md 后，以后每集自动带上。

用法（命令一律写全两条路径，见 SKILL.md「命令怎么跑」）：
    python build_h3.py --project ./我的项目 --episode 7                # 贪心分段，落盘骨架
    python build_h3.py --project ./我的项目 --episode 7 --segments 3,3,2,2,2
                                                                       # 模型定边界（每段镜数）
    python build_h3.py --project ./我的项目 --episode 7 --plan          # 只报建议分段，不落盘
    python build_h3.py --project ./我的项目 --episode 7 --check         # 槽填完没有、确定性行有没有被改
    python build_h3.py --project ./我的项目 --episode 7 --board         # 出故事板（独立产物 → previs/，不进投喂）
    python build_h3.py --self-test

边界是判断，不是检索：段与段要切在冲突收尾处，所以 `--segments` 接受模型的切法，
不给就用「不超 15 秒、不跨场景、每镜 1.5-6 秒」三条硬约束贪心 packing。

退出码：0 成/一致 · 1 有未填槽或不一致 · 2 输入缺失/用法错误
"""

import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from drama_format import (ANCHOR_WORDS, ASSET_BLOCK_RE, ASSET_FILE_FOR_KIND,  # noqa: E402
                          ASSET_FILE_KIND, DIALOGUE_RE, LOCK_FIELD_OF_WORD,
                          LOCK_FIELDS, LOCK_HEADING_RE, LOCK_HEADING_TEXT,
                          SLOT_RE, VOICE_ONLY, dialogue_markers,
                          image_kind_from_code, lip_state,
                          lock_field_of_word, media_surface, norm_name, read)
import check_h3                                                        # noqa: E402
import check_script                                                    # noqa: E402
import export_shotlist                                                 # noqa: E402
import shot_contract                                                   # noqa: E402
import video_model as video_model_rules                                # noqa: E402
from gate_scope import ep_of_file                                      # noqa: E402

# 兼容别名：这两个常量只是「H3 档官方区间」（check_h3 的 4~15 秒），
# 不是全局段长真源。新增判定代码一律 `video_model_rules.segment_rule(...)`，
# 不得直接引用本模块或 check_h3 的段长常量。
SEG_MIN_DUR = check_h3.SEG_MIN_DUR        # 官方 4-15 秒：秒数区间不在这里重述
SEG_MAX_DUR = check_h3.SEG_MAX_DUR
SHOT_MIN = check_h3.SEG_SEC_MIN
SHOT_MAX = check_h3.SEG_SEC_MAX
IMG_MAX = check_h3.IMG_MAX
TOTAL_MAX = check_h3.TOTAL_MAX
# 每段说话负载直接套剧本门自己的算术（5 字/秒 × 占比上限 75%），不在这里另立一个语速：
# 装配器提的边界要和 check_script 判的是同一笔账，否则提出来就被下一道门打回。
SPEECH_RATE = check_script.SPEECH_RATE
SPEECH_SHARE_HI = check_script.SPEECH_MAX_RATIO

# 段数软预算：SKILL.md 说一集 4-5 段，装配器按剧本总时长贪心 packing，超这个数只提醒
SEG_SOFT_MAX = 6
DUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s|S|秒)")
CODE_RE = re.compile(r"^[A-Z]{2,4}-\d+(?:[-·]S\d+)?$")
IMG_ORDER_RE = re.compile(r"^\|\s*Image\s*\d+\s*\|\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)\s*\|\s*([^|]+?)\s*\|")
LEDGER_RE = re.compile(r"^\|\s*([A-Z]{2,4}-\d+(?:[-·]S\d+)?)\s*\|\s*([^|]+?)\s*\|")
LOCK_HEADING = ASSET_BLOCK_RE   # `## 角色：X` / `## 场景：X` / `## 道具：X`（标题词单源）
# 锁栏标题词与「标题→字段」表在 `drama_format`（解析口径单源）
LOCK_BODY = LOCK_HEADING_RE
# 只认英文锚点三类（外观锁/短锁是「锁」，不是「每项目一次」的锚点，抹锚点自检时不能连它们一起抹）
ANCHOR_HEAD_RE = re.compile(r"(?m)^#{3}\s*(?:H3\s*)?(" + "|".join(ANCHOR_WORDS) + r")")
STYLE_FENCE = re.compile(r"^##\s*STYLE", re.I)




def load_ledger(project):
    """读台账 → (data, 错误说明)。**走 ledger.load()**，不自己 json.load。

    原先这里另起一份解析，绕开了 ledger.load 的字段兜底：同一份台账，
    `ledger status` 看到的是补齐后的状态，装配侧却可能因为少一个字段就崩——
    两处口径不一致，而台账是模型手工编辑的纯 JSON，漏字段是常态不是异常。
    本模块不在 ledger 顶层 import 链上（ledger 不 import build_h3），
    但依然用函数内延迟 import：少一个模块级回边，少一处将来会成环的地方。
    """
    import ledger as _ledger
    path = os.path.join(project, "ledger.json")
    if not os.path.isfile(path):
        return None, f"没有台账：{path}"
    try:
        data = _ledger.load(project)
    except _ledger.LedgerBroken as e:
        return None, f"台账 JSON 坏了：{e}——先修台账再装配，见 references/troubleshooting.md"
    if data is None:
        return None, f"没有台账：{path}"
    return data, ""


def find_script(project, ep):
    """本集剧本：ep-NNN.md 或合并稿 ep-001-003.md 里对应的那一节。"""
    d = os.path.join(project, "scripts")
    if not os.path.isdir(d):
        return "", ""
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".md") or ep_of_file(os.path.join(d, fn)) is None:
            continue
        text = read(os.path.join(d, fn))
        whole = text
        nums = [int(m.group(1))
                for m in re.finditer(r"(?m)^##\s*第\s*(\d{1,4})\s*集", whole)]
        if nums and ep not in nums:
            continue
        if len(nums) > 1:
            keep = []
            cur = None
            for line in whole.splitlines():
                m = re.match(r"^##\s*第\s*(\d{1,4})\s*集", line)
                if m:
                    cur = int(m.group(1))
                if cur == ep:
                    keep.append(line)
            text = "\n".join(keep)
        if text.strip():
            return os.path.join(d, fn), text
    return "", ""


def style_line(project):
    """取 STYLE 块内容：`## STYLE 块` 之后第一个 ``` 围栏里的文本，压成一行。"""
    lines = read(os.path.join(project, "03-画风锁.md")).splitlines()
    for i, line in enumerate(lines):
        if not STYLE_FENCE.match(line.strip()):
            continue
        buf, inside = [], False
        for nxt in lines[i + 1:]:
            s = nxt.strip()
            if s.startswith("```"):
                if inside:
                    break
                inside = True
                continue
            if inside:
                if s and not s.startswith(">"):  # 忽略引用块（如 > 只给 H3 段首用...）
                    buf.append(s)
            elif s and not s.startswith("#") and not s.startswith(">"):
                buf.append(s)
                break
        text = " ".join(x for x in buf if x)
        text = re.sub(r"\s+", " ", text).strip(" ;")
        if text:
            return text if text.endswith(".") else text + "."
    return ""


# 群像条目在 `parse_assets` 里的独立命名空间前缀。
# 为什么必须分开：`## 群像：林晚` 与 `## 角色：林晚` 是两个资产（一群人 vs 一个人）。
# 同一个 dict 键会让后读的群像把角色条目覆盖掉（kind 变 group、lock 清空），
# 装配随即报「缺英文锚点」。前缀不能是 `(group)`——`norm_name` 会把括号剥掉，又撞回原键。
GROUP_KEY_PREFIX = "群像:"
# 群像没有英文外观锁，投喂时给一句确定性英文：只锁「统一制式、无个体脸」，不编长相。
GROUP_BODY_EN = "a uniform group whose members share one costume and no individual facial features"
# 群像卡 ⑤「数量与密度基准」的人数带：与 `check_assets_lock.GROUP_HEADCOUNT_BAND` 同口径
# （那边是资产门的判据，这里只取人数用于故事板判类）。
GROUP_HEADCOUNT_RE = re.compile(r"(\d+)\s*(?:[~～]|[-–—]|至)\s*\d+\s*人")
# 取不到人数带时按 3 人兜底：群像卡的语义就是「一群人」（⑤ 是 7 个必填字段之一），
# 卡片残缺不能退化成「画面里只有 1 个人」，否则群像单独成段又会被判成文戏 4 格。
GROUP_HEADCOUNT_FALLBACK = 3


def group_key(name):
    """群像条目的 dict 键（独立命名空间，绝不与同名角色/场景/道具互相覆盖）。"""
    return GROUP_KEY_PREFIX + norm_name(name)


def asset_entry(assets, name, code=""):
    """按图号类别取资产条目：群像走独立命名空间，其余保持原键。"""
    if image_kind_from_code(code) == "group":
        return assets.get(group_key(name)) or {}
    return assets.get(name) or {}


def group_headcount(assets, name, code=""):
    """群像主体 → 在场人数**下限**；取不到人数带（卡片残缺）按 3 兜底。

    为什么不取上限：人数带常写成「同框 3~5 人，最多 10 人」，上限是容量而不是在场人数，
    拿上限会把 3 个家丁判成 10 人军队；下限才是「这段至少站着几个人」的确定值。
    """
    raw = (asset_entry(assets, name, code) or {}).get("headcount", "")
    m = GROUP_HEADCOUNT_RE.search(raw or "")
    return int(m.group(1)) if m else GROUP_HEADCOUNT_FALLBACK


def parse_assets(project):
    """assets/*.md → {规范名: {lock, short, voice_en, space_en}}；标题按「## 角色：X」归组。

    `short` 是 `### 短锁`：每项目写一次的三点识别（发型/骨相/服制主色）。
    首现段落用全锁、同集后续段用短锁——由装配器确定性选择，不让模型逐段压缩（压缩必漂移）。

    群像卡（`## 群像：X`）存到 `群像:X` 这个独立键：与同名角色并存时两者都留下，
    且**不改** character/scene/prop 的键与值（既有解析结果逐字节不变）。
    """
    out = {}
    for fn, kind in ASSET_FILE_KIND.items():
        # 装配器内部把角色叫 person（`prompt_rules`/`studio_server` 那边叫 character），
        # 只在这一处换算，文件名不再手打第二遍
        key = "person" if kind == "character" else kind
        path = os.path.join(project, "assets", fn)
        if not os.path.isfile(path):
            continue
        cur = None
        bucket = None
        entry = None
        # 群像卡的 ①~⑦ 是裸行（不在 `###` 小节里）：⑤ 的人数带要单独收进 `headcount`，
        # 否则故事板只能看到「有张群像卡」，数不出这段站着几个人。
        in_group_body = False
        for line in read(path).splitlines():
            m = LOCK_HEADING.match(line.strip())
            if m:
                cur = norm_name(m.group(1))
                # 群像单独键：既不被后读的场景/道具同名块覆盖，也不覆盖已读的角色块
                entry = out.setdefault(group_key(cur) if kind == "group" else cur,
                                       {"kind": key, **dict.fromkeys(LOCK_FIELDS, "")})
                bucket = None
                in_group_body = kind == "group"
                continue
            if cur is None:
                continue
            m = LOCK_BODY.match(line.strip())
            if m:
                bucket = lock_field_of_word(m.group(1))
                continue
            if line.strip().startswith("###"):
                bucket = None
                in_group_body = False
                continue
            if bucket and line.strip():
                entry[bucket] = (entry[bucket] + " " + line.strip()).strip()
            elif kind == "group" and in_group_body and "headcount" not in entry:
                if GROUP_HEADCOUNT_RE.search(line):
                    entry["headcount"] = line.strip()
    return out


def parse_wiring_entries(project):
    """04-素材接线单.md → [(图号, 名称原文)]。保留原始标签，别名解析另做。"""
    text = read(os.path.join(project, "04-素材接线单.md"))
    out, seen = [], set()
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("##"):
            continue
        m = IMG_ORDER_RE.match(s) or LEDGER_RE.match(s)
        if not m or not CODE_RE.match(m.group(1)):
            continue
        key = (m.group(1), norm_name(m.group(2)))
        if key in seen:
            continue
        seen.add(key)
        out.append((m.group(1), m.group(2).strip()))
    return out


def parse_alias_rows(project):
    """接线单 ① 图号台账的可选「别名」列 → {图号: [别名…]}；老表没有这一列就返回 {}。

    别名列收的是派生规则抓不到的写法（`小飞`、`杂役叶飞`）。登记过就等于说「这是同一个人」——
    补占位符时不许再给他发一个新图号，否则同一张脸有两套外观锁（asset-state-ledger §三）。
    """
    text = read(os.path.join(project, "04-素材接线单.md"))
    out = {}
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("##") or s.startswith("|---"):
            continue
        m = LEDGER_RE.match(s)
        if not m or not CODE_RE.match(m.group(1)) or m.group(1).startswith(("VOICE-", "AUD-")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 5:
            continue
        for raw in re.split(r"[、，,;；/]+", cells[4]):
            a = norm_name(raw)
            if not a:
                continue
            bucket = out.setdefault(m.group(1), [])
            if a not in bucket:
                bucket.append(a)
    return out


def wiring_aliases(label, assets=None):
    """接线单标签 → 剧本里可能出现的写法。

    真实坑：接线单写「叶飞 四格板 + 母图」，剧本只写「叶飞」。过去把整条标签
    当唯一键，主体归名全失败，装配报「未定义主体」。这里把整条、拆分项、
    资产块规范名、去掉后缀的核心名都登记为同一图号的别名。
    """
    raw = norm_name(label)
    if not raw:
        return []
    out = [raw]

    def add(s):
        s = norm_name(s)
        if s and s not in out:
            out.append(s)

    if assets:
        hit = match_key(raw, assets)
        if hit:
            add(hit)
    for part in re.split(r"[+＋、/·|｜\s]+", raw):
        add(part)
        if assets:
            hit = match_key(part, assets)
            if hit:
                add(hit)
    core = re.sub(r"(四格板|母图|定妆照?|三视图|设定图|立绘|参考图|概念图|图)$", "", raw)
    if core != raw:
        add(core)
        if assets:
            hit = match_key(core, assets)
            if hit:
                add(hit)
    return out


def parse_wiring(project):
    """04-素材接线单.md → ({可匹配名称: 图号}, [图号顺序])。

    键包含原标签与别名，subjects_for/primary_subject 才能在剧本里找到主体。
    """
    assets = parse_assets(project)
    by_name, order = {}, []
    for code, label in parse_wiring_entries(project):
        if code not in order:
            order.append(code)
        for alias in wiring_aliases(label, assets):
            by_name.setdefault(alias, code)
    return by_name, order


def match_key(name, table):
    """剧本里的地点/人名 → 接线单/资产里的规范名：先精确，再互相包含。

    `群像:X` 这类独立命名空间的键不参与近似匹配：那是「一群人」，不能拿来当人名/地名
    的归名结果（否则补角色块会被一句「已有近似块」挡掉）。
    """
    n = norm_name(name)
    if not n:
        return ""
    if n in table:
        return n
    for k in table:
        if not k or k.startswith(GROUP_KEY_PREFIX):
            continue
        if k in n or n in k:
            return k
    return ""


def contract_path(project, ep):
    """`<项目>/model/ep-NNN.json` —— 镜头契约（判断位的唯一落盘处）。"""
    return os.path.join(project, "model", "ep-%03d.json" % int(ep))


def load_contract(project, ep):
    """→ (契约 dict, 错误说明)。缺文件不是"降级为自由文本"，而是"先 scaffold"。"""
    path = contract_path(project, ep)
    if not os.path.isfile(path):
        return None, ("没有镜头契约 %s——先跑 `drama.py scaffold --project <项目> --episode %d`，"
                      "把 9 个判断位填完再装配（镜内内容不再接受自由文本槽）"
                      % (os.path.join("model", "ep-%03d.json" % int(ep)), int(ep)))
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return None, "镜头契约 JSON 读不出来：%s" % e
    if not isinstance(data, dict) or not isinstance(data.get("shots"), dict):
        return None, ("镜头契约结构不对：`shots` 必须是 {\"1\": {...}, \"2\": {...}} 的对象。"
                      "旧版字符串 action 已废弃，跑 `drama.py scaffold --force` 重出")
    return data, ""


def contract_shot(contract, no):
    """取某一镜的契约；兼容 key 写成 int 的 JSON。"""
    shots = (contract or {}).get("shots") or {}
    return shots.get(str(no)) if str(no) in shots else shots.get(no)


def timecode(sec):
    ms = int(round(sec * 1000.0))
    return "%02d:%02d.%03d" % (ms // 60000, (ms // 1000) % 60, ms % 1000)


def collect_shots(project, ep):
    """本集剧本 → 扁平镜头列表（含事实位、所属场景、秒数、动作文本、台词与语气注）。

    事实位（景别/机位/用光/运镜/焦段）由 `shot_contract.parse_shot_line()` 从镜头行派生，
    认不出的标记立刻记进 `fact_errors`——**不猜、不按位置硬解释**。
    旧版这里只收了 no/place/dur/action/lines，把 `【镜 3】近景 · 仰拍 ｜ 缓推 ｜ 4s`
    的景别与运镜整块丢掉，于是 H3 正文里一镜的"怎么拍"全靠模型自由发挥。
    """
    path, text = find_script(project, ep)
    if not text.strip():
        return [], "", "没有第 %d 集剧本：先写 scripts/ep-%03d.md 再装配" % (ep, ep)
    eps = export_shotlist.parse(text)
    mine = [e for e in eps if e["num"] == ep] or eps
    if not mine:
        return [], "", "剧本 %s 里解析不出第 %d 集" % (path, ep)
    shots = []
    places = []
    for scene in mine[0]["scenes"]:
        head = scene["head"]
        raw_head = head.strip()
        parts = [norm_name(p) for p in re.split(r"[·、，,\s/—\-()（）]+", raw_head) if p.strip()]
        place = parts[0] if parts else norm_name(raw_head)
        places.append(place)
        for sh in scene["shots"]:
            facts, fact_errors = shot_contract.parse_shot_line(sh["segs"])
            dur = facts["dur"]
            if dur <= 0:
                for seg in reversed(sh["segs"]):
                    m = DUR_RE.search(seg)
                    if m:
                        dur = float(m.group(1))
                        break
            lines = []
            for raw in sh["lines"]:
                m = DIALOGUE_RE.match(raw)
                if m:
                    # 第二格存「前置注 + 语气注」的合并串（`（电话）张超（低声）：` → `（电话）（低声）`）：
                    # 口型状态和英文交付状语都从这一格派生，只留语气注会把「（电话）」丢掉。
                    lines.append((m.group("speaker").strip(),
                                  dialogue_markers(m),
                                  m.group("line").strip()))
                elif raw:
                    lines.append(("", "", raw))
            shots.append({"no": sh["no"], "place": place, "dur": dur,
                          "scene_head": raw_head, "place_parts": parts,
                          "action": " ".join(sh["actions"]), "lines": lines,
                          "facts": facts, "fact_errors": fact_errors})
    if not shots:
        # 镜数下限随该集目标时长派生（60 秒 ≥13 镜 / 90 秒 ≥20 镜 / 180 秒 ≥39 镜）：
        # 不写死某一个档位，避免 90 秒项目被“13 镜起”误导后撞镜数门返工。
        return [], "", (
            "第 %d 集没有【镜】行——逐镜模式下镜数要够：按本集目标时长派生"
            "（60 秒 ≥%d 镜、90 秒 ≥%d 镜、180 秒 ≥%d 镜）；先补分镜（跑 gate_criteria.py 看区间）"
        ) % (
            ep,
            check_script.shot_min_for(60),
            check_script.shot_min_for(90),
            check_script.shot_min_for(180),
        )
    for sh in shots:
        if sh["dur"] <= 0:
            return [], "", "镜 %d 的【镜】行没有秒数（写法：`【镜 1】大全景 ｜ 缓推 ｜ 4s`）" % sh["no"]
    return shots, places[0], ""


def facts_issues(shots):
    """把每镜的事实位错误汇总成一份清单（一次报全，别让模型跑十几轮）。"""
    out = []
    for s in shots:
        for msg in s.get("fact_errors") or ():
            out.append("镜 %d：%s" % (s["no"], msg))
    return out


def dialogue_chars(shot):
    return sum(len(re.sub(r"\s", "", t)) for _sp, _tn, t in shot.get("lines") or ())


def segment_subjects(group, wiring_by_name, order, contract=None):
    """本段挂图的主体表（官方 ≤IMG_MAX 张，超了裁掉）。

    渲染、`voice_keys`、门禁与骨架必须读同一个函数、同一份主体表（已按官方 ≤IMG_MAX 裁剪）。
    返回 `(codes, 场景图号, 被裁掉的数量)`。算得不一样，画外说话人就拿不到声音槽键，
    产物里会留一个没人填的 `{{TODO_VOICEOVER_*}}`。
    """
    codes, scene = subjects_for(group, wiring_by_name, order, contract)
    return codes[:IMG_MAX], scene, max(0, len(codes) - IMG_MAX)


def voice_keys(groups, wiring_by_name, order, contract=None):
    """需要「稳定声音描述」的说话人 → 序号表。序号就是 `{{TODO_VOICEOVER_n}}` 的 n。

    官方 ref-en §5.1：说话人没有本段已定义主体时，写「稳定声音描述 + (Sx)」，
    而**同一集里这条描述要逐字稳定**（这段写 low、那段写 deep 就是两个旁白）。
    逐字稳定不能靠提醒模型——所以这里给每个说话人一个序号，全集所有镜头复用同一条，
    模型只在 `model/ep-NNN.json` 的 `voiceover` 里填一次名词短语，句子骨架仍由代码拼。

    判据与 `render()` 的 `on_stage` 完全同源（同一个 `segment_subjects`）：
    说话人归不出图号 / 本身是不出卡的声音源（`VOICE_ONLY`）/ 被图槽上限裁掉——三种都要声音描述。
    返回 ({名字: 序号}, [{key/speaker/state/shots/lines}])；后者进 `_context` 给填表的人看。
    """
    keys, where = {}, {}
    for g in groups:
        codes, _scene, _dropped = segment_subjects(g, wiring_by_name, order, contract)
        for s in g:
            for sp, tn, t in s["lines"]:
                label = norm_name(sp) or ("镜%d" % s["no"])
                code = resolve_code(sp, wiring_by_name, order)
                if code and code in codes and label not in VOICE_ONLY:
                    continue
                keys.setdefault(label, len(keys) + 1)
                hit = where.setdefault(label, {"shots": [], "lines": [], "states": []})
                if s["no"] not in hit["shots"]:
                    hit["shots"].append(s["no"])
                hit["lines"].append(t)
                st = lip_state(sp, tn)
                if st not in hit["states"]:
                    hit["states"].append(st)
    rows = [{"key": str(keys[n]), "speaker": n, "state": "/".join(v["states"]),
             "shots": v["shots"], "lines": v["lines"]} for n, v in where.items()]
    return keys, rows


def plan_groups(shots, segments=None, video_model=None):
    """把镜头分成 H3 段。返回 (分组, 提醒)。分组是 [[shot,...],...]。

    四条硬约束：段长按当前出片模型派生（`segment_rule`）、每镜 1.5-6 秒、
    段内镜数上限取规则的 `shot_max`；另外不跨场景——场景切换是段边界
    （H3 段间衔接要求）。

    `video_model=None` → 默认档（2.0：4~15 秒、2~3 镜），旧调用行为不变。
    """
    rule = video_model_rules.segment_rule(video_model)
    notes = []
    if segments:
        groups, i = [], 0
        for n in segments:
            if i + n > len(shots):
                return [], None, "--segments %s 超出本集 %d 镜" % (",".join(map(str, segments)), len(shots))
            groups.append(shots[i:i + n])
            i += n
        if i != len(shots):
            return [], None, "--segments 合计 %d 镜，本集 %d 镜：少 %d 镜（不许留「其余同理」）" % (
                i, len(shots), len(shots) - i)
        # 成功路径必须回 []，不能回 None：render() 会 notes.extend()，None 直接崩。
        # 这就是 `--segments` 一直不可用的根因。
        return groups, notes, ""

    groups, cur, total = [], [], 0.0
    for sh in shots:
        if cur and (sh["place"] != cur[-1]["place"]):
            notes.append("镜 %d 换到「%s」——场景切换按段边界处理" % (sh["no"], sh["place"]))
            groups.append(cur)
            cur, total = [], 0.0
        cand_total = total + sh["dur"]
        cand_gaps_ok = cand_total / (len(cur) + 1) <= SHOT_MAX
        # 台词密度不在这里硬拆：validate_groups 会按段出提醒，整集占比门才是判据。
        # 一句 26 字的镜硬拆成单镜段，只会制造更多 5-6 秒段和 <4 秒尾段。
        if cur and (cand_total > rule.max_seconds or len(cur) >= rule.shot_max
                    or not cand_gaps_ok):
            groups.append(cur)
            cur, total = [sh], sh["dur"]
        else:
            cur.append(sh)
            total = cand_total
    if cur:
        groups.append(cur)
    # 段不足 4 秒 → 先整段并回，再从上一段借镜，别产出一个必 FAIL 的段。
    # 既适用于集末尾段，也适用于场景切换前的场内碎片段。
    def _dur(g):
        return sum(s["dur"] for s in g)

    for i in range(1, len(groups)):
        if _dur(groups[i]) < rule.min_seconds:
            prev, cur_g = groups[i - 1], groups[i]
            same_place = prev[0]["place"] == cur_g[0]["place"]
            if same_place and _dur(prev) + _dur(cur_g) <= rule.max_seconds \
                    and len(prev) + len(cur_g) <= rule.shot_max:
                groups[i - 1] = prev + cur_g
                groups.pop(i)
                break
            elif same_place:
                while len(prev) > 1 and _dur(cur_g) < rule.min_seconds \
                        and len(cur_g) < rule.shot_max:
                    cand = prev[-1]
                    if cand["place"] != cur_g[0]["place"]:
                        break
                    new_prev = _dur(prev) - cand["dur"]
                    new_cur = _dur(cur_g) + cand["dur"]
                    if new_prev < rule.min_seconds or new_cur > rule.max_seconds:
                        break
                    prev.pop()
                    cur_g.insert(0, cand)
    return groups, notes, ""


def validate_groups(groups, video_model=None):
    """段秒数与切点可行性 → (硬伤, 提醒)。

    `video_model=None` → 默认档（2.0：4~15 秒），旧调用行为不变。段长判定按
    `video_model_rules.segment_rule()` 派生（与 `studio_server._segment_duration_gate`
    同一组规则，两处结论必须逐段一致）：

    - 低于下限（`< min - 1e-9`）：硬伤——内容不足，注水救不了；
    - 高于上限（`> max + 1e-9`）：提醒——这是出片平台的单段生成上限，属参数门，
      出片前由 `plan_segment_video` 硬拦；
    - 2.5 档落在 16~24 秒碎段区（含端点）：只提醒「偏碎、建议合并到 25~30 秒」，
      绝不与「必须拆」共用同一句（合并是节奏建议，不是平台限制）。

    段内平均单镜超 6 秒仍是硬伤；台词太挤仍是提醒。本函数**只读**：不修改
    `groups`、不写盘、不调用自动补齐。
    """
    rule = video_model_rules.segment_rule(video_model)
    hard, soft = [], []
    for i, g in enumerate(groups, 1):
        # 与 `studio_server._group_total_dur` 同一容错方向：非法 dur 按 0 计。
        total = sum(float(s.get("dur") or 0.0) for s in g if isinstance(s, dict))
        d = total
        chars = sum(dialogue_chars(s) for s in g)
        cap = SPEECH_SHARE_HI * SPEECH_RATE * d
        if d < rule.min_seconds - 1e-9:
            hard.append("段 %d（镜 %s）合计 %.4g 秒过短，低于当前模型下限 %g 秒："
                        "和上一段并或加长镜头" % (
                            i, "+".join(str(s["no"]) for s in g), total,
                            rule.min_seconds))
        elif d > rule.max_seconds + 1e-9:
            soft.append("段 %d（镜 %s）合计 %.4g 秒超过单段上限 %g 秒：分镜可以先保存，"
                        "编译前须显式拆段并补全受影响段资料" % (
                            i, "+".join(str(s["no"]) for s in g), total,
                            rule.max_seconds))
        elif (rule.fragment_min_seconds is not None
              and rule.fragment_min_seconds - 1e-9 <= d
              <= rule.fragment_max_seconds + 1e-9):
            soft.append("段 %d（镜 %s）合计 %.4g 秒偏碎，建议合并到 %g~%g 秒"
                        "（不拦截；段数越少越好，合并后更好衔接）" % (
                            i, "+".join(str(s["no"]) for s in g), total,
                            rule.preferred_min_seconds, rule.preferred_max_seconds))
        if len(g) > 1 and d / len(g) > SHOT_MAX:
            hard.append("段 %d 是 %d 镜 / %.4g 秒，单镜 %.2f 秒 > 单镜上限 %g 秒："
                        "多切一镜（镜 %s）" % (
                            i, len(g), d, d / len(g), SHOT_MAX,
                            "+".join(str(s["no"]) for s in g)))
        if chars > cap and d > 0:
            soft.append("段 %d（镜 %s）台词 %d 字，%.4g 秒的建议台词容量 %.0f 字"
                        "（按 %g 字/秒、%.0f%% 台词占比估算；实际密度 %.4g 字/秒）："
                        "建议调整时长或对白跨镜分配，保持剧本原文；本项仅提醒" % (
                            i, "+".join(str(s["no"]) for s in g), chars, d, cap,
                            SPEECH_RATE, SPEECH_SHARE_HI * 100, chars / d))
    return hard, soft


def resolve_code(subject, wiring_by_name, order):
    """契约里的 subject（图号或人名标签）→ 图号。认不出就是空——由 C6 判 FAIL，不猜。"""
    s = str(subject or "").strip()
    if not s:
        return ""
    if s in order:
        return s
    hit = match_key(s, wiring_by_name)
    return wiring_by_name.get(hit, "") if hit else ""


def subjects_for(group, wiring_by_name, order, contract=None):
    """本段主体：**契约显式声明的**主体 + 台词说话人 + 场景，按接线单顺序编号。

    旧版靠 `text.find(人名)` 猜每镜主语，双人同框句（「她把婚书递给他」）必然选错——
    golden 样例里把祠堂（SCN）渲染成 "he snatches the booklet"、把女主写成 "he" 都是这么来的。
    现在主语只认契约字段；台词说话人（剧本事实）与场景照样要挂图，一个都不能少。
    """
    codes = []
    scene_code = ""
    text_bits = []
    for s in group:
        shot = contract_shot(contract, s["no"]) if contract else None
        code = resolve_code((shot or {}).get("subject"), wiring_by_name, order)
        if code and code not in codes:
            codes.append(code)
        for sp, _tn, _t in s["lines"]:
            c = resolve_code(sp, wiring_by_name, order)
            if c and c not in codes:
                codes.append(c)
        for k in ("background", "prop"):
            v = str((shot or {}).get(k) or "")
            if v:
                text_bits.append(v)
        text_bits.append(s["action"] or "")
        for sp, _tn, t in s["lines"]:
            text_bits.append(sp + t)
    text = re.sub(r"\s", "", " ".join(text_bits))

    # 道具（PRP）不占主语位，但背景/动作里写了就该挂上，否则那张参考图白投。
    # **只扫道具**：角色必须由契约 subject 或台词说话人显式声明——按人名子串去猜谁在画面里，
    # 正是旧版把「她递给他」判成他在动手、把女主写成 he 的那条路。
    for name, code in wiring_by_name.items():
        if not name or not code.startswith("PRP"):
            continue
        if name in text and code not in codes:
            codes.append(code)

    # 层次化多策略场景解析 (Hierarchical Scene Resolver)
    g_places = [s.get("place", "") for s in group]
    g_heads = [s.get("scene_head", "") for s in group]
    g_parts = set()
    for s in group:
        for p in s.get("place_parts", []):
            g_parts.add(p)

    scn_entries = [(name, code) for name, code in wiring_by_name.items() if code.startswith("SCN")]

    matched_scn = None
    # 策略 A：接线单名称作为子串出现在剧本完整场景行中（如 "紫竹林" in "玄天宗 · 杂役峰 · 紫竹林"）
    for name, code in scn_entries:
        if any(name and name in h for h in g_heads if h):
            matched_scn = code
            break

    # 策略 B：接线单名称与分词候选精确或相互包含匹配
    if not matched_scn:
        for name, code in scn_entries:
            if any(name and (name == p or name in p or p in name) for p in g_parts if p):
                matched_scn = code
                break

    # 策略 C：place 包含匹配
    if not matched_scn:
        for name, code in scn_entries:
            if any(name and (name in pl or pl in name) for pl in g_places if pl):
                matched_scn = code
                break

    # 策略 D：动作行或台词中提到了场景名
    if not matched_scn:
        for name, code in scn_entries:
            if name and name in text:
                matched_scn = code
                break

    # 策略 E：若整集已使用 Image 绑定，但本段未显式命中，兜底取第一个场景，确保 SCN- 永不丢失
    if not matched_scn and scn_entries:
        matched_scn = scn_entries[0][1]

    if matched_scn:
        scene_code = matched_scn
        if matched_scn not in codes:
            codes.append(matched_scn)

    ranked = [c for c in order if c in codes] + [c for c in codes if c not in order]
    return ranked, scene_code


# 每条锚点：落在哪个文件、小节标题、槽名前缀、parse_assets 里的键。
# 标题文本与字段名都取自 `drama_format`——`prompt_rules` 生成资产卡时写的就是这两串，
# 这里再手打一遍的话，补上去的锚点小节和 `drama_core.preflight` 查的小节就成了两个名字。
ANCHOR_FILE_SLOT = {"英文外观锁": (ASSET_FILE_FOR_KIND["character"], "LOCK"),
                    "音色句": (ASSET_FILE_FOR_KIND["character"], "VOICE"),
                    "空间句": (ASSET_FILE_FOR_KIND["scene"], "SPACE"),
                    "形制句": (ASSET_FILE_FOR_KIND["prop"], "SHAPE")}
ANCHOR_SLOT_KEYS = {"英文外观锁": "lock", "音色句": "voice",
                    "空间句": "scene", "形制句": "prop"}
ANCHORS = {ANCHOR_SLOT_KEYS[w]: (fn, "### " + LOCK_HEADING_TEXT[w], slot, LOCK_FIELD_OF_WORD[w])
           for w, (fn, slot) in ANCHOR_FILE_SLOT.items()}


def ensure_anchors(project, needed, allow_write=True):
    """把缺的「每项目只填一次」英文锚点补进 assets/，返回还缺的清单（填完再重跑装配）。

    needed = [(图号, 名称, 锚点键)]，锚点键 ∈ ANCHORS。
    锚点落在 assets 而不是每集的 prompts/ep-NNN.md：一条音色句留五个段槽，等于让模型
    把同一个判断做五遍；抄错一处就是两张脸两种音色。
    """
    assets = parse_assets(project)
    missing = []
    for code, raw_name, key in needed:
        fn, head, slot, field = ANCHORS[key]
        want = "{{TODO_%s_%s}}" % (slot, code)
        # 先归名再查：接线单写「陆家祠堂」、资产标题写「祠堂」，不归名会把已填的锚点当成缺，
        # 于是每集都要求重填同一条——「每项目一次」的承诺就破了。
        name = match_key(raw_name, assets) or raw_name
        got = (assets.get(name) or {}).get(field) or ""
        if got.strip() and want not in got:
            continue
        path = os.path.join(project, "assets", fn)
        text = read(path)
        if not text:
            missing.append("%s %s（%s）：没有 assets/%s——先按 asset-prompts.md 出这一项"
                           % (key, code, name, fn))
            continue
        if want not in text and allow_write:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(insert_under(text, name, "%s\n%s\n" % (head, want)))
        missing.append("%s %s（%s）→ %s" % (key, code, name, os.path.join("assets", fn)))
        if allow_write:
            assets = parse_assets(project)
    return missing


def insert_under(text, name, block, heading="条目"):
    """把小节插进它真正的条目里：`## <name>` 之后、下一个 `## ` 之前。

    追到文件末尾会把音色句挂到最后一个角色名下——下一集装配就挂错人。
    """
    lines = text.splitlines()
    target = norm_name(name)
    start = None
    for i, line in enumerate(lines):
        m = LOCK_HEADING.match(line.strip())
        if m and norm_name(m.group(1)) == target:
            start = i
            break
    if start is None:
        return text.rstrip() + "\n\n## %s\n%s" % (name, block)
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].strip().startswith("## "):
            end = j
            break
    head = lines[:end]
    while head and not head[-1].strip():
        head.pop()
    return "\n".join(head) + "\n\n" + block + "\n" + "\n".join(lines[end:]).lstrip("\n")


def _onscreen_possessive(code, name_of, assets):
    """闭口证据写在谁脸上的后半句（`while <poss> lips remain completely closed`）。

    本镜主体在画：从它的英文外观锁确定性推所有格，推不出性别用 `their`，不替作者选性别。
    主体是场景/道具（画面里没有人）：用官方样例的名词写法，不硬编性别。
    主体是群像（GRP）：一群人不指定个体，用 `the group's`，绝不套 `her/his/the boy's`。
    """
    kind = image_kind_from_code(code)
    if kind == "group":
        return "the group's"
    if code and kind not in ("scene", "prop"):
        art = asset_entry(assets, name_of.get(code, ""), code)
        return shot_contract.lock_possessive(art.get("lock", ""))
    return "the on-screen figure's"


def render(project, ep, segments=None, allow_write=True):
    """→ (文本, 提醒列表, 错误)。错误非空表示不落盘。

    **镜内内容一律来自镜头契约**（`model/ep-NNN.json`）：事实位从剧本镜头行派生，
    判断位由模型填，本函数只做确定性拼装。缺契约 / 缺判断位 / 越界 / 中文混入
    ——统统不落盘，并一次报全。旧版这里给每镜留一个 `{{TODO_SHOT_n}}` 自由文本槽，
    等于把"怎么拍"整块交回去，机检也就只能查格式。
    """
    shots, _place, err = collect_shots(project, ep)
    if err:
        return "", [], err
    bad_facts = facts_issues(shots)
    if bad_facts:
        return "", [], ("镜头行的摄像标记有问题（事实位认不出，装配不出来）：\n  %s\n"
                        "改剧本镜头行：`【镜 N】景别 · 机位 ｜ 运镜 ｜ 秒数`；"
                        "词表见 references/script-format.md「镜头行三段」"
                        % "\n  ".join(bad_facts))

    contract, cerr = load_contract(project, ep)
    if cerr:
        return "", [], cerr

    if segments is None:
        segments = contract.get("segments")
    if (not isinstance(segments, list) or not segments
            or any(type(n) is not int or n <= 0 for n in segments)):
        return "", [], "segments 必须是非空正整数镜数数组；装配不会猜测或重切分段"

    # 编译链路也必须按项目当前出片模型切段：否则 2.5 档的 25~30 秒段会在编译阶段
    # 被按默认档 15 秒重切，与骨架/分镜/出片三处结论分裂。
    project_model = video_model_rules.read_video_model(project)
    rule = video_model_rules.segment_rule(project_model)
    groups, notes, err = plan_groups(shots, segments, project_model)
    notes = notes or []
    if err:
        return "", [], err
    for index, group in enumerate(groups, 1):
        total = sum(s["dur"] for s in group)
        if total > rule.max_seconds + 1e-9:
            return "", [], "段 %d 时长 %.4g 秒超过模型上限 %g 秒；请显式拆段并补全，装配不会自动重切" % (
                index, total, rule.max_seconds)

    bad = validate_groups(groups, project_model)
    hard, soft = bad
    notes.extend("⚠ " + s for s in soft)
    if hard:
        return "", notes, "\n".join(hard) + "\n改法：跑 `--plan` 看建议边界，或按冲突节拍用 `--segments 3,3,2` 重切"

    wiring_by_name, order = parse_wiring(project)

    # 契约校验先做：段末镜才要求 end_frame，所以必须分段之后才判；
    # `person` 要看解析出的图号（CHR 才是施动者的镜），所以接线单必须先读。
    cissues = []
    for gi, group in enumerate(groups, 1):
        for si, s in enumerate(group, 1):
            shot = contract_shot(contract, s["no"])
            code = resolve_code((shot or {}).get("subject"), wiring_by_name, order)
            person = None if not code else image_kind_from_code(code) not in ("scene", "prop")
            for _level, msg in shot_contract.shot_issues(
                    s["no"], shot, s["facts"], seg_last=(si == len(group)), person=person):
                if _level == "FAIL":
                    cissues.append("[段 %d] %s" % (gi, msg))
                else:
                    notes.append("⚠ [段 %d] %s" % (gi, msg))
    if cissues:
        return "", notes, ("镜头契约还有 %d 处不合规（%s）：\n  %s"
                           % (len(cissues), os.path.join("model", "ep-%03d.json" % int(ep)),
                              "\n  ".join(cissues[:40])))

    assets = parse_assets(project)
    style = style_line(project)
    if not style:
        notes.append("⚠ 03-画风锁.md 没有 STYLE 块——先锁画风（SKILL.md「首次开工」第 1 问）")

    # 先算每段主体，再一次性补齐/核对英文锚点：锚点是「每项目一次」的资产，不是每段的填空
    planned = []
    name_of = {}
    needed = []
    for gi, group in enumerate(groups, 1):
        codes, _scene, dropped = segment_subjects(group, wiring_by_name, order, contract)
        if dropped:
            notes.append("⚠ 段 %d 需要 %d 张参考图，超过官方上限 %d：按 h3-video-prompt.md「缺图时降级」"
                         "把次要主体改成纯文字定义（不占图槽）；已裁掉 %d 个，被裁掉的说话人"
                         "改走稳定声音描述" % (gi, len(codes) + dropped, IMG_MAX, dropped))
        planned.append(codes)
        for c in codes:
            if c not in name_of:
                raw = next((k for k, v in wiring_by_name.items() if v == c), "")
                name_of[c] = match_key(raw, assets) or raw
            nm = name_of[c]
            # 类别走真源 `drama_format.CODE_KIND_PREFIXES`，本文件不再写第二份前缀表
            kind = image_kind_from_code(c)
            if kind == "group":
                # 群像卡没有英文外观锁/音色句、也没有场景空间句：它是「一群人」，
                # 不锚任何「每项目只填一次」的英文项（锚点只服务个体脸与空间）
                keys = ()
            elif kind == "scene":
                keys = (("scene", "space_en"),)
            elif kind == "prop":
                keys = (("prop", "space_en"),)
            else:
                keys = (("lock", "lock"), ("voice", "voice_en"))
            for key, field in keys:
                got = (asset_entry(assets, nm, c).get(field) or "").strip()
                if not got and (c, nm, key) not in needed:
                    needed.append((c, nm, key))
    gaps = ensure_anchors(project, needed, allow_write)
    if gaps:
        return "", notes, ("本集缺 %d 条「每项目只填一次」的英文锚点，已在 assets 里补好脚手架：\n  %s\n"
                           "填完这些再跑同一条装配命令——之后每集自动带上，不再问第二次"
                           % (len(gaps), "\n  ".join(gaps)))
    assets = parse_assets(project)

    slots = []
    def slot(name):
        if name not in slots:
            slots.append(name)
        return name

    # 无主体说话人的稳定声音描述：一个说话人一个序号，全集复用同一条（官方要求逐字稳定）。
    # 传 contract：判据必须与下面 `on_stage` 用的主体表同一个（含图槽裁剪）。
    vkeys, vrows = voice_keys(groups, wiring_by_name, order, contract)
    for r in vrows:
        notes.append("说话人「%s」（镜 %s）在段内没有已定义主体：在 model/ep-%03d.json 的 "
                     "voiceover[\"%s\"] 填一句英文名词短语（如 `A low, hoarse male voice`），"
                     "台词行骨架仍由代码拼；口型态 %s"
                     % (r["speaker"], "、".join(str(x) for x in r["shots"]), int(ep),
                        r["key"], r["state"]))

    # 每类「只控制什么」：类别取自 drama_format 真源，本文件不再判前缀
    KIND_CTRL = {"scene": "空间结构、固定物件位置", "prop": "形制、唯一识别点",
                 "group": "统一制式与人数带", "character": "脸型骨相、发型、服制"}

    def kind_ctrl(c):
        return KIND_CTRL.get(image_kind_from_code(c), KIND_CTRL["character"])

    def role_of(c):
        # 官方 ref-en §2.1：Subject 定义要说清每张参考图各「提供什么」——这里逐图写成 Role 行
        kind = image_kind_from_code(c)
        if kind == "scene":
            return "locks the location of"
        if kind == "prop":
            return "locks the form of"
        if kind == "group":
            # 群像参考图不锁个体脸：只锁统一制式（与 CHR 的 appearance 是两回事）
            return "locks the uniform of"
        return "locks the appearance of"

    feed_rows = []
    for gi, codes in enumerate(planned, 1):
        for i, c in enumerate(codes, 1):
            feed_rows.append((gi, i, c, (name_of.get(c) or "").strip(), kind_ctrl(c)))

    out = ["# 第 %d 集 · H3 镜头提示词（`build_h3.py` 装配骨架）" % ep,
           "",
           "> 结构行（顶部投喂清单/段头秒数/切点时间码/Image 与 Subject 绑定/Role 行/(Sx) 编号/保留度/画风句/景别运镜/台词）",
           "> 由 `build_h3.py` 从 剧本 + 镜头契约(model/ep-%03d.json) + 画风锁 + 接线单 派生——**要改就改输入再重跑，别改产物**。" % int(ep),
           "> **发 MiniMax**：每段正文（`## 段 N` 到下一段前）整段复制进 prompt；参考图按顶部"
           "「参考图投喂清单」的段与顺序放进 conditions（图不进 prompt 正文，role=reference_image）。",
           "> 镜内画面来自契约判断位（subject/facing/start/change/stop/background + 段末 end_frame），"
           "景别·机位·运镜来自剧本镜头行——**镜头级已无待填槽**。",
           "> 段级仍有 `{{TODO_*}}`（概要/声层/配乐/画外音）：填完跑 `--check`（还有槽=半成品），"
           "再跑 `check_h3.py --episode %d`。" % ep,
           ""]
    if feed_rows:
        out.append("## 参考图投喂清单（conditions 按此顺序逐段放图；本表给组请求的人看，不复制进 prompt 正文）")
        out.append("")
        out.append("| 段 | Image N | 图号 | 资产 | 控制什么 |")
        out.append("|---|---|---|---|---|")
        for gi, i, c, nm, ctrl in feed_rows:
            out.append("| %d | Image %d | %s | %s | %s |" % (gi, i, c, nm, ctrl))
        out.append("")
    # 镜头卡渲染开关：只有 `_meta.card_schema>=2` 的集才多印两/三行；
    # legacy 集一次都不调用，golden 输出逐字不变。
    meta = contract.get("_meta") if isinstance(contract.get("_meta"), dict) else {}
    try:
        card_schema = int(meta.get("card_schema") or 0)
    except (TypeError, ValueError):
        card_schema = 0
    card_mode = card_schema >= shot_contract.CARD_SCHEMA_VERSION
    card_names = {}
    if card_mode:
        for c in name_of:
            card_names[c] = shot_contract.card_display_name(
                asset_entry(assets, name_of.get(c, ""), c), c)

    seen = set()          # 本集已出现过的主体：首现用全锁，后续段用短锁（省 token 且不漂移）
    for gi, group in enumerate(groups, 1):
        d = float(int(round(sum(s["dur"] for s in group))))
        codes = planned[gi - 1]
        letter = {c: chr(ord("A") + i) for i, c in enumerate(codes)}
        tag = {c: i + 1 for i, c in enumerate(codes)}
        # (Sx) = 本段内首次开口的顺序（官方绑定写法：内联在台词行上）
        spk = {}
        voiced = set()      # 本段已交代过音色的角色：交付语只出现一次

        out.append("## 段 %d · %ds" % (gi, int(d)))
        out.append("")
        out.append("[subject_definitions]")
        out.append("; ".join("Image %d = %s (%s)" % (tag[c], c, letter[c]) for c in codes) + ".")
        def_chars = 0
        for c in codes:
            art = asset_entry(assets, name_of.get(c, ""), c)
            kind = image_kind_from_code(c)
            if kind in ("scene", "prop"):
                body, tail = art.get("space_en", ""), ""
            elif kind == "group":
                # 群像：无个体脸可写，用一句确定性英文说明「统一制式 + 不刻个体五官」；
                # 不读 lock/voice（群像卡没有这两栏，读了只会是空串）
                body, tail = GROUP_BODY_EN, ""
            else:
                full = (art.get("lock", "") or "").strip()
                short = (art.get("short", "") or "").strip()
                # 首现全锁、后续段短锁：由代码确定性选择，绝不让模型逐段压缩（逐段压缩必漂移）
                body = full if (c not in seen or not short) else short
                voice = (art.get("voice_en", "") or "").strip()
                tail = (" " + voice.rstrip(".") + ".") if voice else ""
                if c not in seen and not short:
                    notes.append("⚠ %s（%s）没有 `### 短锁`：本集后续段会重复全锁、挤占画面字数"
                                 "——补一条 ≤20 词的短锁（发型/骨相/服制主色）" % (name_of.get(c) or c, c))
            def_chars += len("<Subject %d> is %s, %s.%s" % (tag[c], letter[c], body.rstrip("."), tail))
            out.append(("<Subject %d> is %s, %s.%s" % (tag[c], letter[c], body.rstrip("."), tail)).strip())
            seen.add(c)
        if def_chars > shot_contract.SUBJECT_DEF_MAX_CHARS:
            notes.append("⚠ 段 %d 的 [subject_definitions] 约 %d 字符，超过 %d 预算："
                         "把外观锁压成短锁、音色压成一句"
                         % (gi, def_chars, shot_contract.SUBJECT_DEF_MAX_CHARS))
        roles = ["Image %d %s <Subject %d>" % (tag[c], role_of(c), tag[c]) for c in codes]
        if roles:
            out.append("Role: " + "; ".join(roles) + ".")
        out.append("")
        out.append("[summary]")
        out.append("[reference generation] " + slot("{{TODO_SUMMARY_%d}}" % gi))
        out.append("")
        out.append("[retention_analysis]")
        for c in codes:
            keep = "partially_preserved" if c.startswith("SCN") else "fully_preserved"
            out.append("<Subject %d>: %s" % (tag[c], keep))
        out.append("")
        out.append("[detailed_description]")
        if style:
            out.append(style)
        scene_tags = ["<Subject %d>" % tag[c] for c in codes if c.startswith("SCN")]
        prop_tags = ["<Subject %d>" % tag[c] for c in codes if c.startswith("PRP")]
        anchor = []
        if scene_tags:
            anchor.append("Staged in " + ", ".join(scene_tags))
        if prop_tags:
            anchor.append("with " + ", ".join(prop_tags) + " in frame")
        if anchor:
            out.append(("; ".join(anchor)) + ".")

        cuts = [d * i / len(group) for i in range(1, len(group))] if len(group) > 1 else []
        for si, s in enumerate(group, 1):
            shot = contract_shot(contract, s["no"])
            code = resolve_code(shot.get("subject"), wiring_by_name, order)
            if not code:
                return "", notes, ("镜 %d 的 subject=%r 解析不出图号：接线单里没有这个名字。"
                                   "写图号（CHR-001）或接线单上的资产名" % (s["no"], shot.get("subject")))
            if code not in tag:
                # 契约声明的主角被图槽上限挤掉时**绝不现编一个 Image N**：
                # `[subject_definitions]` 只印本段主体表里那几张，多出来的绑定没有对应参考图，
                # 正文却写着 `Image 10 = ...`——图文各说各话，正是旧版「缺图静默降级」的来路。
                return "", notes, (
                    "段 %d 镜 %d 的主角「%s」被本段图槽上限（官方 ≤%d 张）挤掉了：主体表里没有它的图号绑定。"
                    "把本段一个次要主体改成纯文字描述（从该镜 subject/background/prop 里去掉它），"
                    "或按 references/h3-video-prompt.md「缺图时降级」把这段拆成两段"
                    % (gi, s["no"], shot.get("subject"), IMG_MAX))
            cut = timecode(cuts[si - 2]) if si > 1 else None
            line_txt = shot_contract.render_shot_line(
                si, shot, s["facts"], "<Subject %d>" % tag[code],
                cut_time=cut, seg_last=(si == len(group)),
                person=image_kind_from_code(code) not in ("scene", "prop"))
            out.append(line_txt)
            if card_mode:
                out.extend(shot_contract.render_card_lines(shot, tag, card_names))
            # 同镜在画的其他主体：台词行要说清「只有说话人动嘴」，
            # 双人同框是说话人错位（该闭嘴的张嘴）的高发帧。
            on_screen = [m for m in re.findall(r"<Subject (\d+)>", line_txt)]
            listeners_for_shot = sorted({int(x) for x in on_screen})

            for nm, tone, txt in s["lines"]:
                state = lip_state(nm, tone)
                code2 = resolve_code(nm, wiring_by_name, order)
                label = norm_name(nm) or ("镜%d" % s["no"])
                on_stage = (code2 in tag) and label not in VOICE_ONLY
                if on_stage:
                    who = "<Subject %d>" % tag[code2]
                    sp = spk.setdefault(code2, len(spk) + 1)
                elif state == "dialogue":
                    # 开口台词必须有脸可绑：没有已定义主体却写 `with active lip-sync`，
                    # 模型只能猜一个张嘴的人——猜错就是口型串到旁人脸上。所以不降级、不代写，
                    # 直接退回给作者三条出路（C15 构造层在编译前也会报同一条）。
                    return "", notes, (
                        "镜 %d 的台词「%s」没有口型归属：说话人「%s」%s，而这行没标（画外）。"
                        "改法三选一：在 04-素材接线单.md 给它登记图号 / 这行标（画外）走"
                        "稳定声音描述 / 本段少挂一个次要主体，把图槽让给说话人"
                        % (s["no"], re.sub(r"\s+", "", txt)[:18], nm or "未具名",
                           "不在接线单里" if not code2 else "不在本段主体表里（超出图槽上限 %d 张）" % IMG_MAX))
                else:
                    # 无主体说话人（旁白/群声/未接线/超出图槽上限）：官方允许且要求
                    # 「稳定声音描述 + (Sx)」，描述由模型在 model 的 voiceover 里按说话人填一次。
                    sp = spk.setdefault("voice:%s" % label, len(spk) + 1)
                    if label not in vkeys:
                        # 到这里只能是不匹配（`voice_keys` 与 `on_stage` 读同一个 `segment_subjects`），
                        # 绝不回退成「拿镜号当键」——那会在产物里留一个永远没人填的槽。
                        return "", notes, (
                            "镜 %d 的台词说话人「%s」要用稳定声音描述，却没进声音表（装配器内部不一致）。"
                            "跑 `drama.py scaffold --project <项目> --episode %d` 重刷骨架，"
                            "它会按当前契约补 `voiceover` 的键；仍复现就把本集 `model/ep-%03d.json` 留下报上去"
                            % (s["no"], nm, int(ep), int(ep)))
                    who = slot("{{TODO_VOICEOVER_%d}}" % vkeys[label])
                art = asset_entry(assets, name_of.get(code2, ""), code2) if on_stage else {}
                delivery = "" if not on_stage or code2 in voiced else \
                    shot_contract.voice_delivery(art.get("voice_en", "") or "", tone)
                if on_stage:
                    voiced.add(code2)
                # 闭口证据挂在谁脸上：心声/在画主体的画外音是说话人自己；
                # 介质声与无主体旁白不在画面里，写在画面里那个人脸上（voiceover-weaving.md §一）。
                if on_stage and state in ("inner", "vo"):
                    closed = shot_contract.lock_possessive(art.get("lock", ""))
                else:
                    closed = _onscreen_possessive(code, name_of, assets)
                listeners = ["<Subject %d>" % x for x in listeners_for_shot
                             if on_stage and x != tag[code2]]
                out.append(shot_contract.render_dialogue_line(
                    state, who, sp, txt, delivery, closed,
                    media_surface(tone) if state == "media" else "", listeners))
        out.append("")
        out.append("[overall_soundscape]")
        out.append(slot("{{TODO_SOUND_%d}}" % gi))
        out.append("")
        out.append("[non_diegetic_music]")
        out.append(slot("{{TODO_MUSIC_%d}}" % gi))
        out.append("")
    return "\n".join(out).rstrip() + "\n", notes, ""


# ──────────────────── 故事板（独立产物 · 不进投喂） ────────────────────
# 形态参考 `.laoli-ref/sd-storyboard-engine_references_storyboard-sheet-template.md`：
# 每段一张多面板、七态动作相位（起始/过程/接触/顶点/结果/反应/出口）、
# 本段出口帧 = 下段入口帧、面板边界 ≠ 剪辑点（一格＝一个相位，不是一次切镜）。
#
# 与 `render()` 的关系：**并列**，不是分支。`render()` 的返回值/投喂稿正文逐字节不变；
# 故事板只读同一批真源（剧本 → 分段 → 契约 → 接线单），单独返回 markdown。
# **不调出图、不写 prompts/、不占素材图槽、不参与 check_h3 的投喂校验**（素材形态 E 锁）。
BOARD_DIR = "previs"            # 不叫 storyboard：pipeline_run 里 storyboard 已专指「拆镜」阶段（产物是 prompts/）
BOARD_PHASE_EN = {"起始": "START", "过程": "PROCESS", "接触": "CONTACT",
                  "顶点": "APEX", "结果": "RESULT", "反应": "REACTION", "出口": "EXIT"}
BOARD_PHASES = {                 # 格数下限与七态的最小集（laoli §三）
    "文": ("起始", "过程", "反应", "出口"),
    "打": ("起始", "过程", "接触", "顶点", "结果", "出口"),
    "群8": ("起始", "过程", "接触", "顶点", "结果", "反应", "接触", "出口"),
    "群9": ("起始", "过程", "接触", "顶点", "结果", "反应", "接触", "结果", "出口"),
}
BOARD_LAYOUT = {"文": "2×2 四宫格", "打": "2×3 六宫格", "群8": "2×4 八宫格",
                "群9": "3×3 九宫格（故事板九格，不是场景九宫格）"}
# 景别档位（落差用）：真源是 `shot_contract.SIZE_NOUN` 的 size_class，这里只给序数。
BOARD_SIZE_LEVEL = {"远": 0, "全": 1, "中": 2, "近": 3, "特": 4}
# 英文机位 → 中文展示词。**真源仍是 `shot_contract.ANGLE_ADJ`**，这张表只做反查展示
# （`collect_shots` 的 facts.angle 只留英文）；漏词由 `--self-test` 的集合断言抓住。
BOARD_ANGLE_CN = {
    "high-angle": "俯拍",
    "low-angle": "仰拍",
    "over-the-shoulder": "过肩",
    "point-of-view": "主观",
    "three-quarter angle": "侧45度",   # T1 表现力词：方向轴
    "profile angle": "侧面",
    "rear angle": "背面",
    "Dutch angle": "荷兰角",
    "light handheld": "手持轻",        # T1 表现力词：稳定度轴
    "moderate handheld": "手持中",
    "heavy handheld": "手持重",
}
# 相位 → 契约判断位（搬运，不新造）。动作中间段读 change，落定读 stop。
BOARD_PHASE_FIELD = {"起始": "start", "过程": "change", "接触": "change",
                     "顶点": "change", "结果": "stop", "反应": "stop", "出口": "stop"}


def board_path(project, ep):
    """故事板落盘位置：`<项目>/previs/ep-NNN.md`（独立目录，与 prompts/ 并列）。"""
    return os.path.join(project, BOARD_DIR, "ep-%03d.md" % int(ep))


def episode_title(project, ep):
    """本集剧本标题（`## 第 N 集 · 标题`）；读不到返回空串。

    只用于打戏判定——真源 `check_script.FIGHT_MARKER_RE` 判的就是这一串。
    """
    _path, text = find_script(project, ep)
    if not text.strip():
        return ""
    eps = export_shotlist.parse(text)
    mine = [e for e in eps if e["num"] == int(ep)] or eps
    return (mine[0]["title"] or "").strip() if mine else ""


def board_is_combat(project, ep, contract=None):
    """→ (打戏?, 依据)。两处同源：集标题的「（打戏）」与契约里的 `is_combat`。

    `drama_core.scaffold` 就是按同一集标题标记写 `is_combat` 的，所以两处不该互斥；
    只要一处为真就算打戏，避免契约没刷新时故事板把打戏按文戏拆成 4 格。
    """
    title = episode_title(project, ep)
    if check_script.FIGHT_MARKER_RE.search(title):
        return True, "集标题「%s」带（打戏）（真源 check_script.FIGHT_MARKER_RE）" % title
    shots = (contract or {}).get("shots") or {}
    if any(isinstance(v, dict) and v.get("is_combat") for v in shots.values()):
        return True, ("契约 model/ep-%03d.json 的 is_combat=true"
                      "（drama_core 按同一集标题标记写入）" % int(ep))
    return False, "集标题无「（打戏）」且契约 is_combat=false（文戏）"


def board_tier(combat, chr_count, group_headcount=0):
    """→ (kind, 格数, 判类依据)。

    群战只在**打戏集**上升级：非打戏的多人同框仍是文戏 4 格——
    对话戏按动作相位拆 8 格，等于把文戏当打戏拍。
    「≥3 人同框＝群戏」的阈值与 `references/blocking.md` 的分镜预演触发条件同源。

    在场人数 = 契约显式声明的角色主体 + 群像卡人数带下限（`group_headcount`）。
    群像不是 1 个人：它代表一群人（群像卡 ⑤ 锁的就是人数带），所以「主体只有群像」的
    打戏段也必须升到群战 8/9 格，而不是按 0 个角色主体拆成文戏 4 格。
    纯 CHR 段 `group_headcount=0`，判类文字与格数保持原样（golden 基线不动）。
    """
    group_headcount = max(0, int(group_headcount or 0))
    people = chr_count + group_headcount
    if combat and people >= 4:
        if group_headcount:
            return "群9", 9, ("打戏集 + 本段 %d 名角色主体 + 群像 %d 人（人数带下限）"
                              "＝ %d 人同框（≥4）→ 群战 8~9 格取 9"
                              % (chr_count, group_headcount, people))
        return "群9", 9, "打戏集 + 本段 %d 名角色主体（≥4）→ 群战 8~9 格取 9" % chr_count
    if combat and people == 3:
        if group_headcount:
            return "群8", 8, ("打戏集 + 本段 %d 名角色主体 + 群像 %d 人（人数带下限）"
                              "＝ %d 人同框（≥3 人同框＝群戏）→ 群战 8 格"
                              % (chr_count, group_headcount, people))
        return "群8", 8, "打戏集 + 本段 3 名角色主体（≥3 人同框＝群戏）→ 群战 8 格"
    if combat:
        return "打", 6, "集标题带「（打戏）」→ 打戏 6 格，本段 %d 名角色主体" % chr_count
    if group_headcount:
        return "文", 4, ("文戏 → 4 格（起始/过程/反应/出口）；本段 %d 名角色主体 + 群像 %d 人"
                         "（非打戏不按动作相位拆格）" % (chr_count, group_headcount))
    return "文", 4, "文戏 → 4 格（起始/过程/反应/出口）；本段 %d 名角色主体" % chr_count


def panels_to_shots(n_shots, n_panels):
    """格序 = 镜序的映射：返回每格对应的镜下标（0 基），首尾必取、单调不减。

    镜数 ≥ 格数：按比例抽样，末格一定落在段末镜（出口帧必须来自段末镜）；
    镜数 < 格数：一镜拆多格（laoli §12.2 的「镜X 的 A/B 两瞬」），首格=镜1、末格=末镜。
    """
    if n_shots <= 0 or n_panels <= 0:
        return []
    if n_panels == 1:
        return [n_shots - 1]
    return [int(round(i * (n_shots - 1) / float(n_panels - 1))) for i in range(n_panels)]


def board_size_gap(prev_class, next_class):
    """景别档位差 → (级差, 人读说明)。0=同档、1=相邻档、>1=跳档；空镜不参与。"""
    if prev_class == "空" or next_class == "空":
        return None, "不可比（含空镜，空镜不参与人物景别落差）"
    if prev_class not in BOARD_SIZE_LEVEL or next_class not in BOARD_SIZE_LEVEL:
        return None, "不可比（景别档位未认）"
    gap = abs(BOARD_SIZE_LEVEL[prev_class] - BOARD_SIZE_LEVEL[next_class])
    return gap, "%d 级（%s）" % (gap, "同档" if gap == 0 else ("相邻档，常规" if gap == 1 else "跳档，WARN"))


def board_seam(prev_size_cn, prev_class, next_size_cn, next_class):
    """段缝一行 → (markdown 句, WARN 句或 "")。>1 级只提示、不 FAIL（不阻断投喂）。"""
    gap, gap_txt = board_size_gap(prev_class, next_class)
    line = ("本段出口「%s」→ 下段首格「%s」；景别落差 **%s**。"
            % (prev_size_cn or "?", next_size_cn or "?", gap_txt))
    warn = ""
    if gap is not None and gap > 1:
        warn = ("景别落差 %d 级（>1）：「%s」直切「%s」会顿挫——把下段首镜改到相邻档，"
                "或补一个过渡镜；WARN，不阻断投喂"
                % (gap, prev_size_cn or "?", next_size_cn or "?"))
    return line, warn


def _board_cell(text):
    """表格单元格：压空白 + 转义管道符，别让契约原句把表格撑断。"""
    return re.sub(r"\s+", " ", str(text or "")).strip().replace("|", "\\|")


def _board_name(code, name_of):
    nm = (name_of.get(code) or "").strip()
    return ("%s %s" % (code, nm)).strip() if code else ""


def _board_who(code, name_of):
    """故事板的主体/人物栏：群像按**群体**写，不编个体脸。

    群像卡锁的是「这群人统一制式」，没有个体五官可写；这里只补一句确定性说明，
    与投喂稿 `GROUP_BODY_EN` 同义，避免故事板把 GRP-001 写成某张脸。
    """
    txt = _board_name(code, name_of)
    if txt and image_kind_from_code(code) == "group":
        return txt + "（群体，不刻个体五官）"
    return txt


def _board_prop(text):
    """契约里的道具状态：`none` / 空 都表示「本镜无道具」，别把 none 当状态写进去。"""
    v = _board_cell(text)
    return "" if v.lower() in ("none", "null", "n/a", "无") else v


def _board_angle(facts):
    """机位展示：中文（T1 表现力词） / 英文。平视是默认值，写「平视（默认）」。"""
    en = (facts or {}).get("angle") or ""
    if not en:
        return "平视（默认）"
    cn = BOARD_ANGLE_CN.get(en) or en
    return "%s / %s" % (cn, en)


def _board_mapping(mapping, n_shots):
    pairs = ["格%d→镜%d" % (i, si + 1) for i, si in enumerate(mapping, 1)]
    return "%d 镜 → %d 格（%s）" % (n_shots, len(mapping), "、".join(pairs))


def render_board(project, ep, segments=None, allow_write=False):
    """→ (故事板 markdown, 提醒列表, 错误)。**只读**：不写盘、不补锚点、不调出图。

    与 `render()` 共用同一批输入与同一套段边界（契约 segments → plan_groups →
    validate_groups），所以故事板的「出口帧→下段首格」和投喂稿的段缝逐段对得上；
    但返回值完全独立——`render()` 一个字都不改。
    `allow_write` 只为与 `render()` 同形保留：本函数任何取值都不落盘（落盘在 `write_board`）。
    """
    _ = allow_write

    shots, _place, err = collect_shots(project, ep)
    if err:
        return "", [], err
    bad_facts = facts_issues(shots)
    if bad_facts:
        return "", [], ("镜头行的摄像标记有问题（故事板格头认不出景别/机位）：\n  %s\n"
                        "改剧本镜头行：`【镜 N】景别 · 机位 ｜ 运镜 ｜ 秒数`" % "\n  ".join(bad_facts))

    contract, cerr = load_contract(project, ep)
    if cerr:
        return "", [], cerr
    if segments is None and contract:
        segs = contract.get("segments")
        if segs:
            try:
                segments = [int(n) for n in segs]
            except (TypeError, ValueError):
                return "", [], ("model/%s 里的 segments 不是正整数列表：%r（应如 [3,3,2]）"
                                % ("ep-%03d.json" % int(ep), segs))

    project_model = video_model_rules.read_video_model(project)
    groups, notes, err = plan_groups(shots, segments, project_model)
    notes = notes or []
    if err:
        return "", notes, err
    hard, soft = validate_groups(groups, project_model)
    notes.extend("⚠ " + s for s in soft)
    if hard:
        return "", notes, ("段边界有硬伤，故事板不出（否则段缝会和投喂稿错位）：\n  %s"
                           % "\n  ".join(hard))

    wiring_by_name, order = parse_wiring(project)
    assets = parse_assets(project)
    name_of = {}
    for nm, code in wiring_by_name.items():
        if code and code not in name_of:
            name_of[code] = match_key(nm, assets) or nm

    combat, combat_why = board_is_combat(project, ep, contract)

    out = ["# 第 %d 集 · 故事板（段级预演 · 独立产物）" % ep,
           "",
           "> **不进投喂**：不在 `prompts/`、不占素材图槽、不参与 `check_h3` 的投喂校验；"
           "只出提示词文本，**不调用出图**。落盘 `%s/ep-%03d.md`。" % (BOARD_DIR, int(ep)),
           "> **面板边界 ≠ 剪辑点**：一格 = 一个动作相位，不是一次切镜；格数多 ≠ 要多切镜。",
           "> 每段一张：文戏 4 格（2×2）｜打戏 6 格（2×3）｜群战 8~9 格（2×4 / 3×3）。",
           ""]

    for gi, group in enumerate(groups, 1):
        codes, scene_code = subjects_for(group, wiring_by_name, order, contract)
        chr_count = len([c for c in codes if c.startswith("CHR")])
        # 群像代表一群人：按群像卡 ⑤ 人数带下限计入在场人数（不是 1 个人）。
        # 段级主体本来就是并集（台词说话人也算），加和不会是偏低估计。
        group_codes = [c for c in codes if image_kind_from_code(c) == "group"]
        group_people = sum(group_headcount(assets, name_of.get(c, ""), c)
                           for c in group_codes)
        people = chr_count + group_people
        kind, n_panels, tier_why = board_tier(combat, chr_count, group_people)
        mapping = panels_to_shots(len(group), n_panels)
        label = "文戏" if kind == "文" else ("打戏" if kind == "打" else "群战（%d 人）" % people)
        dur = int(round(sum(s["dur"] for s in group)))
        out.append("## 段 %d · %ds · %s · %s · %d 格（%s）" % (
            gi, dur, group[0]["place"], label, n_panels, BOARD_LAYOUT[kind]))
        out.append("")
        if gi == 1:
            out.append("**入口帧**：本段首格即全片入口（无上段可承接）。")
        else:
            out.append("**入口帧**：承接段 %d 出口帧（人物/手位/道具/光影/轴线/未完成动作，"
                       "见上段「出口帧」一行）。" % (gi - 1))
        out.append("")
        out.append("| 格 | 相位 | 镜 | 景别 | 机位 | 主体 | 画面基准（契约原文，搬运不改写） |")
        out.append("|---|---|---|---|---|---|---|")

        for pi, phase in enumerate(BOARD_PHASES[kind]):
            s = group[mapping[pi]]
            shot = contract_shot(contract, s["no"]) or {}
            facts = s["facts"] or {}
            code = resolve_code(shot.get("subject"), wiring_by_name, order)
            who = _board_who(code, name_of) if code else "（契约 subject 未填）"
            if scene_code and scene_code != code:
                who += "；" + _board_name(scene_code, name_of)
            prop_txt = _board_prop(shot.get("prop"))
            if prop_txt:
                who += "；道具：" + prop_txt
            size_txt = ("%s / %s" % (facts.get("size_cn") or "?", facts.get("size_en") or "?"))
            field = BOARD_PHASE_FIELD[phase]
            body = _board_cell(shot.get(field) or "")
            if phase == "出口":
                end = _board_cell(shot.get("end_frame") or "")
                if end:
                    body = (body + "；末帧：" + end) if body else "末帧：" + end
            if not body:
                body = "（契约 %s 未填——不编造）" % field
            # 同一镜被拆成两格（镜数<格数）：契约只有一个 change，拆不出两瞬——标出来，不冒充新画面
            repeat = mapping[:pi].count(mapping[pi])
            if repeat:
                body += "（同镜第 %d 相位；契约该判断位未拆细）" % (repeat + 1)
            out.append("| %d | %s %s | 镜%d | %s | %s | %s | %s |" % (
                pi + 1, phase, BOARD_PHASE_EN[phase], s["no"], _board_cell(size_txt),
                _board_angle(facts), _board_cell(who), body))

        # 出口帧六项：人物 / 手位 / 道具状态 / 光影 / 轴线 / 未完成动作（laoli §四）
        last = group[mapping[-1]]
        ls = contract_shot(contract, last["no"]) or {}
        lcode = resolve_code(ls.get("subject"), wiring_by_name, order)
        lwho = _board_who(lcode, name_of) if lcode else "契约 subject 未填"
        stop = _board_cell(ls.get("stop") or "")
        end = _board_cell(ls.get("end_frame") or "")
        prop = _board_prop(ls.get("prop"))
        light = _board_cell(ls.get("light_delta") or "")
        facing = _board_cell(ls.get("facing") or "")
        # 末镜是空镜/环境镜时，「人物」栏不写 SCN 冒充人：点明末镜为空镜，再列本段有脸的主体
        if lcode and image_kind_from_code(lcode) in ("scene", "prop"):
            final_person = ("末镜为空镜/环境镜（%s）；本段角色主体=%s"
                            % (_board_name(lcode, name_of),
                               "、".join(_board_who(c, name_of) for c in codes
                                         if image_kind_from_code(c) in ("character", "group"))
                               or "无"))
        else:
            final_person = lwho if lcode else "契约 subject 未填"
        exit_items = [
            "人物=%s" % final_person,
            "手位/姿态=%s" % (stop or "契约 stop 未填"),
            "道具状态=%s" % (prop or "无登记道具"),
            "光影=%s" % (light or "沿用本段光影基准（契约未填增量）"),
            "轴线=%s" % (facing or "契约 facing 未填"),
            "未完成动作=%s" % (end or "契约 end_frame 未填（下段按 stop 承接）"),
        ]
        out.append("")
        out.append("**出口帧（六项 · 段末镜 %d）**：%s。" % (last["no"], "；".join(exit_items)))

        if gi < len(groups):
            nxt = groups[gi][0]
            nf = nxt["facts"] or {}
            seam, warn = board_seam(last["facts"].get("size_cn"), last["facts"].get("size_class"),
                                    nf.get("size_cn"), nf.get("size_class"))
            out.append("**段缝（出口帧 → 段 %d 首格）**：%s" % (gi + 1, seam))
            if warn:
                notes.append("⚠ 段 %d→%d %s" % (gi, gi + 1, warn))
        else:
            out.append("**段缝（剧终）**：本段出口即全片末帧，无下段可接。")

        out.append("")
        out.append("> 判类依据：%s；格序=镜序：%s。面板边界≠剪辑点（一格=一个动作相位）。"
                   % (tier_why, _board_mapping(mapping, len(group))))
        out.append("")

    out.append("> 全集判类：%s。故事板只预演「这段戏怎么演」，镜内英文正文仍以 `prompts/ep-%03d.md` 为准。"
               % (combat_why, int(ep)))
    return "\n".join(out).rstrip() + "\n", notes, ""


def write_board(project, ep, segments=None, out=None):
    """只读装配并落盘故事板 → (路径 或 None, 提醒, 错误)。

    **只写这一个派生产物**：不碰 `prompts/`、不改 `assets/`、不改接线单、不发资产号。
    """
    text, notes, err = render_board(project, ep, segments=segments)
    if err:
        return None, notes, err
    target = out or board_path(project, ep)
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    if read(target) != text:          # 内容没变就不落盘（派生件幂等）
        with open(target, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return target, notes, ""


def render_check(project, ep):
    """核对已落盘文件：还有没有槽、结构行有没有被改动。"""
    path = os.path.join(project, "prompts", "ep-%03d.md" % ep)
    if not os.path.isfile(path):
        return 2, ["✗ 没有 %s——跑 `build_h3.py --project <项目目录> --episode %d`" % (path, ep)]
    have = read(path)
    open_slots = sorted(set(SLOT_RE.findall(have)))
    want, _notes, err = render(project, ep, allow_write=False)
    if err:
        return 2, ["✗ 装配输入有问题：%s" % err]
    drift = []
    if want is not None:
        want_lines = [l for l in want.splitlines() if l.strip() and not SLOT_RE.search(l)]
        have_lines = [l.strip() for l in have.splitlines()]
        for l in want_lines:
            if l.strip() not in have_lines and not any(l.strip().startswith(h) or h.startswith(l.strip())
                                                       for h in have_lines):
                drift.append(l)
    if open_slots:
        return 1, [f"✗ 还有 {len(open_slots)} 个未填槽：{', '.join(open_slots[:12])}"
                   + ("…" if len(open_slots) > 12 else ""),
                   "  填法：用 Edit 就地替换，别整份重写；`check_h3.py --episode %d` 会把没填的判 FAIL" % ep]
    if drift:
        return 1, ["✗ 有 %d 行装配出来的结构行被改了：%s" % (
            len(drift), "; ".join(drift[:3])),
            "  ⛔ 结构行由 `build_h3.py` 从剧本/台账/画风锁派生——要改请改输入再重跑，不是改产物"]
    return 0, ["✓ 槽位填齐、结构行与装配一致（%d 段）" % have.count("[subject_definitions]")]


def report_plan(project, ep, segs=None):
    """把建议分段摊开：边界是判断，所以先给方案再让模型改，别让它自己算秒数。"""
    shots, _place, err = collect_shots(project, ep)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 2
    groups, notes, err = plan_groups(shots, segs)
    if err:
        print("✗ %s" % err, file=sys.stderr)
        return 2
    total = sum(s["dur"] for s in shots)
    print("第 %d 集 %d 镜 · 剧本合计 %g 秒" % (ep, len(shots), total))
    for n in notes:
        print("  %s" % n)
    for i, g in enumerate(groups, 1):
        d = int(round(sum(s["dur"] for s in g)))
        print("  段 %d · %ds ｜ 镜 %s ｜ %d 条台词" % (
            i, d, "+".join(str(s["no"]) for s in g), sum(len(s["lines"]) for s in g)))
    hard, soft = validate_groups(groups)
    for s in soft:
        print("  ⚠ %s" % s)
    for b in hard:
        print("  ✗ %s" % b)
    if hard:
        print("  改法：按冲突节拍重新划边界，跑 `--segments 3,3,2,2,2` 重装配")
        return 1
    print("✓ 这组边界合规（4-15 秒/段 · 1.5-6 秒/镜 · 不跨场景）——直接装配：跑不带 --segments 的 build_h3")
    print("  要按冲突节拍换断点，就跑 `build_h3.py --project <项目目录> --episode %d --segments %s`"
          % (ep, ",".join(str(len(g)) for g in groups)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="build_h3.py", description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", help="装 ledger.json 的项目目录")
    ap.add_argument("--episode", type=int, help="集号")
    ap.add_argument("--segments", help="每段镜数，如 3,3,2,2,2（不写就按 4-15 秒贪心分段）")
    ap.add_argument("--plan", action="store_true", help="只报建议分段与秒数，不落盘")
    ap.add_argument("--check", action="store_true", help="核对已落盘文件：槽填完没有、结构行有没有被改")
    ap.add_argument("--board", action="store_true",
                    help="出故事板（独立产物 → previs/ep-NNN.md；不进投喂/不占图槽/不调出图）")
    ap.add_argument("--fill-json", help="一次性填槽：读 model/ep-NNN.json（drama.py scaffold 生成），"
                                        "整份编译+过 check_h3，FAIL 不落盘")
    ap.add_argument("--out", help="写到别处（默认 prompts/ep-NNN.md；带 --board 时默认 previs/ep-NNN.md）")
    ap.add_argument("--force", action="store_true", help="覆盖已填完的产物（会要重填全部槽）")
    ap.add_argument("--self-test", action="store_true", dest="selftest")
    a = ap.parse_args(argv)
    if a.selftest:
        return cmd_selftest(a)
    if not a.project or not a.episode or a.episode <= 0:
        print("✗ 要 --project <项目目录> 和正的 --episode N（装配只按集跑）", file=sys.stderr)
        print("  用法见 `python build_h3.py --help`；断点续跑先问 `ledger.py next --project <项目目录>`", file=sys.stderr)
        return 2
    if a.check:
        rc, lines = render_check(a.project, a.episode)
        for l in lines:
            print(l)
        return rc

    if a.fill_json:
        # 兼容入口：新流程的主入口是 `drama.py apply`；这里让只记得 build_h3 的
        # 调用也能一次填完 53 个槽，而不是回到「生成骨架 → 57 次 Edit」的老路。
        try:
            import drama_core
        except ImportError as e:
            print("✗ 批量填槽需要 drama_core.py：%s" % e, file=sys.stderr)
            return 2
        model, err = drama_core.load_model(a.project, a.episode) if os.path.normpath(
            a.fill_json) == os.path.normpath(drama_core.model_path(a.project, a.episode)) else (None, "")
        if model is None:
            try:
                with open(a.fill_json, encoding="utf-8") as f:
                    model = json.load(f)
            except (OSError, ValueError) as e:
                print("✗ --fill-json 读不出来：%s" % e, file=sys.stderr)
                return 2
        ok, diags, target = drama_core.compile_model(a.project, a.episode, model)
        if not ok:
            drama_core.print_diagnostics(diags, False, a.project, a.episode)
            return 1
        print("✓ 已编译 %s（%d 字符）" % (target, len(read(target))))
        for d in diags:
            if d["level"] == "WARN":
                print("  △ %s" % d["message"])
        return 0

    segs = None
    if a.segments:
        try:
            segs = [int(x) for x in re.split(r"[,，\s]+", a.segments.strip()) if x]
        except ValueError:
            print("✗ --segments 要写成 `3,3,2,2,2`（每段镜数的正整数）", file=sys.stderr)
            return 2
    if a.board:
        # 故事板是**并列产物**：只读装配、只落 previs/，绝不写 prompts/ 或补资产锚点
        target, notes, err = write_board(a.project, a.episode, segs, a.out)
        for n in notes:
            print(n)
        if err:
            print("✗ 故事板没出：%s" % err, file=sys.stderr)
            return 2
        print("✓ 已出故事板 %s（不进投喂 · 不占素材图槽 · 不调出图）" % target)
        return 0
    if a.plan:
        return report_plan(a.project, a.episode, segs)
    text, notes, err = render(a.project, a.episode, segs)
    for n in notes:
        print(n)
    if err:
        print("✗ 装配停在结构之外的问题：%s" % err, file=sys.stderr)
        print("  核对不了就出声——不许跳过本段、也不许手搭一个未装配的文件蒙混（见 SKILL.md 门禁诚实原则）",
              file=sys.stderr)
        return 2
    target = a.out or os.path.join(a.project, "prompts", "ep-%03d.md" % a.episode)
    if os.path.isfile(target) and not a.out and not a.force:
        old = read(target)
        if old.strip() and not SLOT_RE.search(old):
            print("✗ %s 已是一份填完的产物，不覆盖" % target, file=sys.stderr)
            print("  装配输入（剧本/台账/画风锁/接线单）变了就先跑 `--check` 看差在哪；"
                  "确认要重出、接受重填，再加 `--force`", file=sys.stderr)
            return 2
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    n_slots = len(set(SLOT_RE.findall(text)))
    print("✓ 已装配 %s（%d 段 · %d 个待填槽）" % (
        target, text.count("[subject_definitions]"), n_slots))
    print("  下一步：填 `model/ep-%03d.json` 的 shots（subject / facing / start / change / stop / "
          "background，段末镜再加 end_frame）与声层/概要，" % int(a.episode))
    print("  再跑 `drama.py apply`（内容门会一次报全所有不合规，不落盘）")
    return 0


def cmd_selftest(_a):
    """装配骨架填上内容后必须 0 FAIL · 0 WARN——这是「由构造即通过」的唯一证明。"""
    import tempfile
    gold = os.path.join(os.path.dirname(_HERE), "tests", "fixtures", "golden")
    assert os.path.isdir(gold), "金样例不在 %s：自检要它做基准" % gold
    with tempfile.TemporaryDirectory() as td:
        proj = os.path.join(td, "p")
        import shutil
        shutil.copytree(gold, proj)
        # 反例（先跑）：把金样例 assets 里的 H3 英文锚点抹干净 → 第一次装配必须停下来点名，
        # 而不是把同一个音色判断留成五个段槽让模型抄五遍
        stripped = []
        for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
            p = os.path.join(proj, "assets", fn)
            if not os.path.isfile(p):
                continue
            with open(p, encoding="utf-8") as f:
                lines = f.read().splitlines()
            keep, drop_body = [], False
            for line in lines:
                if ANCHOR_HEAD_RE.match(line.strip()):
                    drop_body = True
                    continue
                if drop_body and line.strip():
                    drop_body = False
                    continue
                keep.append(line)
            if len(keep) != len(lines):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("\n".join(keep) + "\n")
                stripped.append(fn)
        assert stripped, "反例没抹掉任何锚点小节——金样例的 assets 里没有 `### H3 音色句`，" \
                         "这道反例是空的，缺锚点会不会拦住没人知道"
        _t, _n, first_err = render(proj, 1)
        assert first_err and "英文锚点" in first_err, \
            "缺锚点没被拦住（应停下补 assets 脚手架）：%s" % first_err
        for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
            p = os.path.join(proj, "assets", fn)
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    s = f.read()
                with open(p, "w", encoding="utf-8") as f:
                    f.write(SLOT_RE.sub("a steady voice with cool undertone", s))
        for ep in (1, 2, 3):
            # 每集都可能带出新的场景/道具：先把三集的锚点脚手架全部补出来，再一次填完
            _t, _n, e = render(proj, ep)
            if e and "英文锚点" in e:
                for fn in ("人物提示词.md", "场景提示词.md", "道具提示词.md"):
                    p = os.path.join(proj, "assets", fn)
                    if os.path.isfile(p):
                        with open(p, encoding="utf-8") as f:
                            s = f.read()
                        with open(p, "w", encoding="utf-8") as f:
                            f.write(SLOT_RE.sub("a steady voice with cool undertone", s))
        # 反例（D18）：把图槽上限压到 1 张，本段主体表必然裁掉说话人。装配器要么停下点名，
        # 要么把这句交给稳定声音描述——**绝不允许现编一个没有参考图的 `Image N`**：
        # 旧版的静默降级就是在这里发生的，正文写 `Image 10 = …` 而定义块只有 9 张。
        _saved = IMG_MAX
        try:
            globals()["IMG_MAX"] = 1
            _t1, _n1, err_trim = render(proj, 1)
            assert err_trim or "{{TODO_VOICEOVER_" in _t1, \
                "图槽裁掉说话人时既没停下也没走稳定声音描述——它在给画外的主体现编图绑定"
            assert not re.search(r"\bImage \d{2,}\b", _t1 or ""), \
                "主体被裁掉后产物出现了两位数的 Image 绑定（图槽外的主体被现编出来了）"
        finally:
            globals()["IMG_MAX"] = _saved
        for ep in (1, 2, 3):
            text, notes, err = render(proj, ep)
            assert not err, "第 %d 集装配报错：%s" % (ep, err)
            assert text.strip(), "第 %d 集装配出空文件" % ep
            # 两类槽两种填法：`{{TODO_VOICEOVER_n}}` 填的是「稳定声音描述」，
            # 必须长成官方那句式（限定词 + 修饰语 + `voice`）才绑得上 (Sx)；
            # 拿画面动作句去填它，check_h3 就判「(Sx) 没有主体绑定」——那正是自检要拦的。
            def _fill(m):
                if "VOICEOVER" in m.group(0):
                    return "A low, hoarse male voice"
                return "holds the paper and looks away"
            filled = SLOT_RE.sub(_fill, text)
            assert not SLOT_RE.search(filled), "第 %d 集填完还有槽" % ep
            segs = check_h3.split_segments(filled)
            assert segs, "第 %d 集填完的文件拆不出段" % ep
            fails = []
            for sg in segs:
                d, src = check_h3.seg_duration(sg, None)
                for level, msg in check_h3.check_segment(sg, d, duration_from=src)["issues"]:
                    fails.append("%s %s：%s" % (level, sg["title"], msg))
            assert not fails, "第 %d 集装配产物没过 check_h3（判据没放宽）：%s" % (ep, " / ".join(fails))
            # 装配的槽只该剩「画面/概要/声音」这三类判断，不该有绑定与结构
            names = set(SLOT_RE.findall(text))
            assert all(re.match(r"\{\{TODO_(SHOT|SUMMARY|SOUND|MUSIC|VOICEOVER)_\d+\}\}", x)
                       for x in names), "装配漏了结构类槽：%s" % sorted(names)
            # 剧本里的每句台词都必须逐字出现在产物里（交付门按这个对账）
            _p, script_text = find_script(proj, ep)
            for m in DIALOGUE_RE.finditer(script_text):
                assert m.group("line").strip() in filled, "第 %d 集丢了台词：%s" % (ep, m.group("line"))
        # 反例：末段 3 秒时不能直接落盘——从上一段借镜重排，镜序与总数不变
        tail = [{"no": i, "place": "s", "dur": d, "action": "", "lines": []}
                for i, d in enumerate([6, 5, 4, 3], 1)]
        tg, _tn, _te = plan_groups(tail)
        assert not _te, _te
        assert [s["no"] for g in tg for s in g] == [1, 2, 3, 4], tg
        default_rule = video_model_rules.segment_rule(None)
        assert all(sum(s["dur"] for s in g) >= default_rule.min_seconds for g in tg), tg
        # 反例：故意给一段超当前模型上限 / 单镜超 6 秒 / 低于下限的边界，必须被抓住而不是落盘
        # 反例：故意给一段超默认档上限的边界（每镜 4.5 秒合规，只让段长超）——应出提醒、不判硬伤
        big = [{"no": i, "place": "s", "dur": 4.5, "action": "", "lines": []}
               for i in range(1, 5)]
        hard, soft = validate_groups([big])
        assert not hard, "段超上限不该再判硬伤（段上限是出片平台参数，分镜层只提醒）"
        assert any("超过单段上限 %g 秒" % default_rule.max_seconds in s for s in soft), \
            "段合计 %g 秒超默认档上限 %g 秒没出提醒：出片前就没人知道要拆段" % (
                sum(s["dur"] for s in big), default_rule.max_seconds)
        hard, _soft = validate_groups([[big[0]], [big[1]]])
        assert not hard, "两个合规段被判成硬伤：%s" % hard
        hard, _soft = validate_groups([[{"no": 3, "place": "s", "dur": 3.0,
                                         "action": "", "lines": []}]])
        assert hard, "段时长 3 秒 < 默认档下限 4 秒没被抓"
        # 2.5 档：22 秒落在碎段区 → 「偏碎」提醒，且不该复用「超过单段上限」那句
        frag = [{"no": i, "place": "s", "dur": 5.5, "action": "", "lines": []}
                for i in range(1, 5)]
        hard25, soft25 = validate_groups([frag], video_model_rules.VIDEO_MODEL_SEEDANCE25)
        assert not hard25, hard25
        assert any("偏碎" in s for s in soft25), soft25
        assert not any("超过单段上限" in s for s in soft25), soft25
        # 2.5 档：31.2 秒超过 30 秒上限 → 「超过单段上限 30 秒」
        long25 = [{"no": i, "place": "s", "dur": 5.2, "action": "", "lines": []}
                  for i in range(1, 7)]
        _hard, soft_long = validate_groups([long25], video_model_rules.VIDEO_MODEL_SEEDANCE25)
        assert any("超过单段上限 30 秒" in s for s in soft_long), soft_long
        # 反例：没填完的骨架必须被 check_h3 判 FAIL——「由构造即通过」不等于「没填也能交」
        text1, _n, e1 = render(proj, 1)
        assert not e1, e1
        raw = check_h3.split_segments(text1)
        hole = check_h3.check_segment(raw[0], check_h3.seg_duration(raw[0], None)[0],
                                      duration_from="段头")["issues"]
        assert any(lv == "FAIL" and "未填槽" in msg for lv, msg in hole), \
            "未填槽的骨架没被 check_h3 抓住：半成品会伪装成一份格式完美的提示词投进生成"
        # ── 故事板（独立产物）：与 render() 并列，不改投喂稿、不进 prompts/ ──
        assert set(BOARD_ANGLE_CN) == {v for v in shot_contract.ANGLE_ADJ.values() if v}, \
            "故事板机位展示表与 shot_contract.ANGLE_ADJ 不同步：%s" % sorted(
                set(BOARD_ANGLE_CN) ^ {v for v in shot_contract.ANGLE_ADJ.values() if v})
        for ep, want_panels, want_label in ((1, 4, "文戏"), (3, 6, "打戏")):
            bd, _bn, be = render_board(proj, ep)
            assert not be, "第 %d 集故事板报错：%s" % (ep, be)
            assert ("· %s · %d 格" % (want_label, want_panels)) in bd, \
                "第 %d 集应是 %s %d 格：%s" % (ep, want_label, want_panels, bd[:300])
            for mark in ("| 1 | 起始 START |", "景别", "机位", "主体",
                         "**出口帧（六项", "**段缝（出口帧 → 段"):
                assert mark in bd, "第 %d 集故事板缺「%s」" % (ep, mark)
            assert "不进投喂" in bd, "故事板没有「不进投喂」声明"
        # 格序=镜序：首尾必取、单调不减
        assert panels_to_shots(3, 4) == [0, 1, 1, 2], panels_to_shots(3, 4)
        assert panels_to_shots(2, 4) == [0, 0, 1, 1], panels_to_shots(2, 4)
        assert panels_to_shots(6, 4) == [0, 2, 3, 5], panels_to_shots(6, 4)
        # 段缝正反成对：0/1 级是常规、不出 WARN；>1 级必须 WARN 且不 FAIL；空镜不可比
        line, warn = board_seam("大全景", "全", "中景", "中")
        assert "1 级" in line and not warn, (line, warn)
        line, warn = board_seam("大全景", "全", "近景", "近")
        assert "2 级" in line and "WARN" in warn, (line, warn)
        line, warn = board_seam("空镜", "空", "中景", "中")
        assert "不可比" in line and not warn, (line, warn)
        # 群战判类：只有打戏集 + ≥3 角色才升 8/9 格；非打戏不升
        assert board_tier(True, 3)[1] == 8 and board_tier(True, 4)[1] == 9, "群战格数不对"
        assert board_tier(True, 2)[1] == 6 and board_tier(False, 6)[1] == 4, "文戏被按动作戏拆格"
        # 机位格头用 T1 表现力词（侧45度/背面/荷兰角/手持三档）；平视是默认值
        assert _board_angle({"angle": "three-quarter angle"}) == "侧45度 / three-quarter angle"
        assert _board_angle({"angle": "heavy handheld"}) == "手持重 / heavy handheld"
        assert _board_angle({}) == "平视（默认）"
        # 落盘位置：只进 previs/，prompts/ 一集不多；render() 输出里没有故事板内容
        prompts_before = sorted(os.listdir(os.path.join(proj, "prompts")))
        target, _wn, we = write_board(proj, 1)
        assert not we and target and os.path.normpath(target).startswith(
            os.path.normpath(os.path.join(proj, BOARD_DIR))), target
        assert sorted(os.listdir(os.path.join(proj, "prompts"))) == prompts_before, \
            "故事板写进了 prompts/（投喂层被污染）"
        assert "故事板" not in text1 and "出口帧" not in text1 and BOARD_DIR not in text1, \
            "render() 输出里出现了故事板内容（故事板必须与投喂稿隔离）"
    print("✓ self-test 通过（装配产物填槽后过 check_h3 全门 · 台词逐字齐 · 反例抓住 · "
          "故事板并列不进投喂/段缝落差正反例）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
