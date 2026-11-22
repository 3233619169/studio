#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""quality_score.py — 镜内内容门 C1-C16（**检查清单，不打分**）

为什么要换掉旧版：旧版本质是词表计数器——「文中出现过 wide shot / push in 就给分」，
把词塞进去即满分，而且只在 `drama.py package` 里打印、不参与门禁。它给人的是
「已达标」的错觉，不是质量。这里改成逐条判据：每条给 FAIL/WARN + 精确到镜/段的
定位 + 可执行的改法；分数只留给 LLM judge（docs/PROMPT-BEST-PRACTICES.md §5）。

判据分两层：
  · **构造层**（C1/C2/C4/C6/C9/C10/C12/C15）：直接判镜头契约 + 剧本镜头行事实，渲染前就能拦；
  · **产物层**（C3/C5/C7/C8/C11/C13/C14/C15/C16）：判装配出来的段正文（台词长度/语速/重复/
    多样性/相似度/口型态/远景露脸），这些只有整段拼出来才看得见。

表演下限 **ACT** 单独一条：判剧本中文动作行（台词镜的「具体神态 + 具体动作」）。
它是**只读建议**，永远 WARN、不进 docs §5 的 C 码契约，也不影响交付退出码；
理由是本 skill 已有 10 条 FAIL 判据，再加硬门只会加剧报错疲劳。

判据↔文档同源：本文件顶部的阈值常量与 docs/PROMPT-BEST-PRACTICES.md §4.3 的表格
  一一对应，`check_consistency.py` 会核对。门的名字也从 `CODES` 生成（`GATE_TITLE`），
  加一条判据不必去改五处调用点。

用法：
    python quality_score.py --project ./我的项目 --episode 1
    python quality_score.py prompts/ep-001.md          # 没项目上下文时只跑产物层
    python quality_score.py --self-test
"""
import argparse
import difflib
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import build_h3
import check_h3
import check_script
import emotion_trans
import shot_contract as sc
from drama_format import image_kind_from_code, lip_state, prompt_path, read

# ── 判据参数：每一条都写清出处，别让判据变成玄学 ───────────────────────
LINE_CHAR_MAX = 30          # 单句台字上限（5.6 字/秒 × 官方单镜 6 秒上限的余量）
SPEECH_RATE_HI = check_script.CHARS_PER_SECOND_MAX
SPEECH_RATE_CRITICAL = 6.5  # 工业容错门限：超过 6.5 字/秒才判 FAIL，5.6~6.5 判 WARN 供节奏微调
# 字/秒上限的**唯一真源**在 check_script.CHARS_PER_SECOND_MAX（与 preflight 共用）。
# 这里不再写字面量：`check_consistency.py` 的文档↔代码对账会顺着模块引用取真值。
LINES_PER_SHOT_WARN = 3     # 一镜 3 句：口型/情绪切换开始抖
LINES_PER_SHOT_FAIL = 4     # 一镜 4 句：一个生成单元接不住
LINES_PER_SEG_WARN = 6      # 一段（4-15 秒）超过 6 句：听不清谁在说
SEG_DEF_SHARE = 0.40        # 非首现段：[subject_definitions] 占正文比例上限（首现段写全锁，另算）
SEG_DEF_SHARE_FIRST = 0.55  # 首现段上限（必须写全锁：脸与服制只交代这一次）
SIM_MAX = 0.92              # 跨段镜头行相似度上限（模板疲劳）
STATIC_RUN_WARN = 3         # 连续 3 镜不动：段落没有推进
DIVERSITY_MIN_DUR = 11      # ≥11 秒的段要 3 档景别，短段 2 档

# ── 表演下限（ACT）：台词镜必须同时有「具体神态 + 具体动作」──
# 只判剧本镜头行（中文），因为 FACS 词表与空泛结果词都是中文；产物是英文，
# 英文侧已有 C15（口型）与 C16（远景不露脸），不在这里重复一遍。
# 拆句用 `[^，。；、,;!?！？\s]`：神态与动作必须在同一小句内相邻，跨句不算。
_ACT_BREAK = r"[^，。；、,;!?！？\s]"
# 四区（眉 / 眼 / 颧颊 / 嘴下颌）的「部位 + 肌肉动作」；只认部位词在前，
# 「抬眼 / 咬牙 / 抿唇」这类动词在前的写法由 ACT_EXPR_VERB 兜住。
ACT_EXPR_NOUN = re.compile(
    r"(?:眉心|眉头|眉梢|眉毛|双眉|内眉|眉内端|眉峰|瞳孔|眼睑|眼皮|眼眶|睫毛|目光|视线|"
    r"眼神|双眼|眼睛|眼底|眼中|眼里|嘴角|颧骨|颧|脸颊|面颊|腮|下眼睑|下唇|上唇|嘴唇|"
    r"唇|下颌|下巴|牙关|咬肌|牙齿|牙|喉结|喉咙|鼻翼|鼻头)" + _ACT_BREAK + r"{0,4}"
    r"(?:压|蹙|拧|挑|抬|锁|聚|皱|舒展|绷|紧|垂|缩|睁|眯|移|定|避开|泛红|湿润|颤|眨|"
    r"扫|闪|斜|凝|收|躲|扬|提|抽|抖|扯|抿|咬|滚|张|敛|动|翕|凸|吞)")
ACT_EXPR_VERB = re.compile(
    r"(?:抬|眨|眯|睁|瞪|垂|闭|咬|抿|蹙|皱|挑|锁|压|扬|扯)(?:起|紧|大|住|着|下|上|成|了)?"
    r"(?:眼|眸|眉|眉头|唇|嘴|嘴角|牙|牙关|下颌|下巴|鼻翼|喉结)")
# 明确目光落点：不写肌肉也算「在演」（如「正眼看她」「盯着那两半纸」）。
# 头/眼朝向 + 看/望 是最常见的「目光落点」写法（「低头看照片」），一并认。
ACT_EXPR_GAZE = re.compile(
    r"(?:盯着|盯住|望向|看向|目视|直视|正眼看|抬眼|看着|"
    r"低头看|抬头看|侧头看|转头看|垂眼看|抬眼看|锁定|视线落在?|目光落在?|眼神落在?)")
# 「怒目圆睁 / 双目圆睁」：动词不在部位后面，单列一条，避免把「怒目」当空泛词。
ACT_EXPR_EYES = re.compile(
    r"(?:怒目|双目|两眼)" + _ACT_BREAK + r"{0,4}(?:圆睁|睁|瞪)")
ACT_EXPR_RE = re.compile("(?:%s|%s|%s|%s)" % (
    ACT_EXPR_NOUN.pattern, ACT_EXPR_VERB.pattern, ACT_EXPR_GAZE.pattern,
    ACT_EXPR_EYES.pattern))

# 可执行动词（手/脚/躯干/位移）。不含说/道/问/答/喊/吼——声音不是表演动作；
# 「压着嗓子 / 开口 / 低念」这类交付语先摘掉再判，免得「压」「开」冒充动作。
ACT_ACTION_RE = re.compile(
    r"(握|攥|抓|捏|掐|按|推|拉|拽|扯|抽|夺|抢|递|接|收|放|搁|举|挥|斩|劈|刺|挡|格|"
    r"踢|踹|扑|撞|抱|搂|扶|掀|撕|砸|扔|丢|抛|甩|拍|敲|踏|踩|走|跑|奔|冲|退|撤|跪|蹲|"
    r"起身|转身|回身|侧身|弯腰|俯身|低头|抬头|点头|摇头|摆手|伸手|探|摸|抚|揉|搓|擦|抹|"
    r"解|系|推开|拉开|关上|打开|搬|拎|提|扛|背对|背过|背起|背抵|背靠|跨|迈|靠|倚|趴|翻滚|跃|跳|窜|躲|挪|"
    r"上前|逼近|晃|戳|指向|指着|指住|不松|停|站定|顿住|抵|压|换|伸|避|凑近|探身|欠身)")
ACT_SPEECH_ONLY_RE = re.compile(
    r"(压着嗓子|压低声线|放轻声音|低声|沉声|开口|低念|低语|轻声|一字一字|拖长尾音|"
    r"从喉间" + _ACT_BREAK + r"{0,6}|怒喝|喝道|吼道|喊道|说出|问道|答道)")

# 词表基座 = 剧本层已有的两张表（`check_script.EMOTION_WORDS` 动作行情绪词、
# `VAGUE_TONE_WORDS` 语气注空泛词），再并上 `emotion_trans.VAGUE_TERMS` 补的结果词。
# 不在这里另抄一份同义词表：跨层各维护一份，迟早对同一句给出不同答案。
# ACT 的职责是**表演诊断**（缺神态/缺动作 + FACS 改写建议），不重复判剧本层的台词规则。
ACT_VAGUE_TERMS = tuple(dict.fromkeys(
    tuple(check_script.EMOTION_WORDS) + tuple(check_script.VAGUE_TONE_WORDS)
    + tuple(emotion_trans.VAGUE_TERMS)))

PRONOUN_FEMALE = {"she", "her", "hers", "herself"}
PRONOUN_MALE = {"he", "him", "his", "himself"}
PRONOUN_RE = re.compile(r"\b(she|her|hers|herself|he|him|his|himself)\b", re.I)
# 性别只有一把尺：外观锁 → 性别 的正则真源在 `shot_contract`（闭口证据的所有格也用同一对）。
# 这里再抄一份，C5 和「her/his lips」就会对同一条锁给出不同答案。
FEMALE_LOCK = sc.FEMALE_LOCK
MALE_LOCK = sc.MALE_LOCK
STATIC_PHRASE = re.compile(r"\b(static|locked off|no camera move)\b", re.I)
DELIVERY_RE = re.compile(r"in a ([a-z ,\-]+) voice at a ([a-z ,\-]+) pace", re.I)
SHOT_LINE_RE = re.compile(r"^\[Shot (\d+)\](.*)$", re.M)
DEF_HEAD_RE = re.compile(r"^\[subject_definitions\]\s*$", re.M)
NEXT_SECTION_RE = re.compile(r"^\[(?:summary|retention_analysis|detailed_description|"
                             r"overall_soundscape|non_diegetic_music)\]", re.M)
DIALOGUE_RE = check_h3.DLG_RE      # 台词标签只有一个定义处（check_h3.DLG_RE），别在这里再抄一份

CODES = {
    "C1": "每镜命中合法景别词",
    "C2": "相邻镜不得撞机位",
    "C3": "段内景别多样性",
    "C4": "每段至少一次运镜",
    "C5": "主体代词与外观锁一致",
    "C6": "subject 必填且可解析",
    "C7": "台词句数/单句长度/字每秒",
    "C8": "段内交付短语不重复",
    "C9": "每镜有终点（stop）",
    "C10": "空词黑名单零命中",
    "C11": "否定式表述只是补充",
    "C12": "静止措辞与运镜事实不冲突",
    "C13": "定义块预算",
    "C14": "跨段镜头行不雷同",
    "C15": "口型态与说话人·剧本标记一致",
    "C16": "远景档不写脸部信息",
    # ACT 不占 C 编号：它是**只读建议**（永远 WARN），不进 docs §5 的 FAIL/WARN 判据契约，
    # 免得加一条建议就要求文档/run-log 同步漂移。渲染与消费方式与 C 码完全一致。
    "ACT": "台词镜必挂具体神态与具体动作",
}

# 有确定性派生链的判据：重编译 / 重装配即可修，不需要模型重写（C1 景别、C4 运镜、
# C6 subject 图号、C8 交付短语、C12 静止措辞、C13 定义块、C15 口型态、C16 远景脸词）。
# 这个标记只用于**分流**（UI 自动修复后重试 / 折叠提示），不参与 FAIL/WARN 判定：
# 级别仍由各判据自己的出口决定，两者互不推导。
AUTO_FIXABLE_CODES = frozenset({"C1", "C4", "C6", "C8", "C12", "C13", "C15", "C16"})

# 门的名字由 C 码表生成：加一条判据只改 CODES，五处调用点（verify_all / drama / drama_core /
# 报告 / 自检）跟着变——名字和码表分叉过，run-log 里就出现过「C1-C14」报 C15 的事故。
# ACT 不是 C 码，不参与编号；门名保持 C1-C16，避免 run-log/台账里的历史键漂移。
_C_CODES = tuple(c for c in CODES if c.startswith("C"))
GATE_TITLE = "内容门 C1-C%d" % max(int(c[1:]) for c in _C_CODES)


def _issue(code, level, message, fix, shot=None, segment=None):
    """一条门禁诊断。

    `auto_fixable` 由码表自动推导（AUTO_FIXABLE_CODES），是**附加字段**：
    老调用方只读 code/level/message/fix/shot/segment，多一个键不影响；
    新调用方可据此把「重编译即修」的问题与「必须模型重写」的问题分流。
    """
    return {"code": code, "level": level, "message": message, "fix": fix,
            "shot": shot, "segment": segment,
            "auto_fixable": code in AUTO_FIXABLE_CODES}


def _clip(text, n=18):
    """台词截给报告看的前若干字（去空白，避免 `<d>` 里的换行把报告拉歪）。"""
    t = re.sub(r"\s+", "", str(text or ""))
    return (t[:n] + "…") if len(t) > n else t


# ── 「人」有两个问题，别混成一个 ──────────────────────────────────────
# 群像卡（GRP）是**人**：能施动、能当镜内主体、能代表「众人」说话；
# 但群像卡明确「不刻画个体五官」（`references/props-and-crowd.md` §二），
# 所以它**没有**个体人脸、口型证据、性别外观锁。下面两个判断分别回答这两个问题：
#   · is_person            = 能不能当施动者/说话人 → 角色与群像都算；
#   · has_individual_face  = 有没有可读的个体五官/口型/性别锁 → 只有角色卡算。
# 判据一律走 `drama_format.image_kind_from_code`（前缀表的唯一真源），
# 不在这里另抄一份 `startswith("CHR")`：抄一份就迟早和上游分叉。
def is_person(code):
    """能施动/能说话的主体：角色卡与群像卡。场景/道具/音色卡/认不出的图号都不算。"""
    return image_kind_from_code(code) in ("character", "group")


def has_individual_face(code):
    """有可读的个体人脸与口型：只有角色卡。群像是「一群人」，不刻个体五官。"""
    return image_kind_from_code(code) == "character"


# ── 产物层解析 ────────────────────────────────────────────────────────
def parse_segment_body(body):
    """段正文 → {defs, shots:[(no, line)], dialogue:[line]}。"""
    defs = ""
    m = DEF_HEAD_RE.search(body)
    if m:
        tail = body[m.end():]
        nxt = NEXT_SECTION_RE.search(tail)
        defs = (tail[:nxt.start()] if nxt else tail).strip()
    shots = [(int(no), line.strip()) for no, line in SHOT_LINE_RE.findall(body)]
    dialogue = DIALOGUE_RE.findall(body)
    return {"defs": defs, "shots": shots, "dialogue": dialogue}


# ── 构造层：判契约 + 剧本事实 ─────────────────────────────────────────
def check_contract(shots, contract, groups, wiring_by_name, order):
    out = []
    facts_of = {s["no"]: s["facts"] for s in shots}

    # C6 subject 必填且能解析到图号（不许"人来猜"）
    for s in shots:
        no = s["no"]
        shot = build_h3.contract_shot(contract, no)
        if not isinstance(shot, dict):
            out.append(_issue("C6", "FAIL", "镜 %d 没有契约对象（旧版字符串 action 已废弃）" % no,
                              "跑 `drama.py scaffold --force` 重出骨架，按 slots 填判断位", shot=no))
            continue
        subj = str(shot.get("subject") or "").strip()
        if not subj:
            out.append(_issue("C6", "FAIL", "镜 %d 的 subject 为空：主语不许留给模型推断" % no,
                              "填图号或接线单资产名（CHR-001 / 林晚）", shot=no))
        elif not build_h3.resolve_code(subj, wiring_by_name, order):
            out.append(_issue("C6", "FAIL", "镜 %d 的 subject=%r 在接线单里查无此号" % (no, subj),
                              "核对 04-素材接线单.md ① 图号台账，或改用图号", shot=no))

    # C1/C9/C10/C12 逐镜
    for s in shots:
        no = s["no"]
        shot = build_h3.contract_shot(contract, no) or {}
        f = facts_of.get(no) or {}
        if not f.get("size_cn"):
            out.append(_issue("C1", "FAIL", "镜 %d 的镜头行没有合法景别词" % no,
                              "按 references/script-format.md 写 `【镜 N】景别 · 机位 ｜ 运镜 ｜ 秒数`",
                              shot=no))
        if not str(shot.get("stop") or "").strip():
            out.append(_issue("C9", "FAIL", "镜 %d 没有 stop（镜内终点）：切点会漂" % no,
                              "写终点姿态或位移（`his hand stays flat on the frame`）", shot=no))
        fields = " ".join(str(shot.get(k) or "") for k in
                          ("start", "change", "stop", "background", "end_frame"))
        if STATIC_PHRASE.search(fields) and \
                not str(f.get("move") or "").startswith("holds a static"):
            out.append(_issue("C12", "FAIL",
                              "镜 %d 画面写「静止/camera static」，但镜头行是「%s」"
                              % (no, f.get("move") or "?"),
                              "二者取一：删掉静止措辞，或把运镜改成固定", shot=no))
        for key in ("start", "change", "stop", "background", "light_delta", "end_frame"):
            low = str(shot.get(key) or "").lower()
            hit = next((w for w in sc.EMPTY_WORDS if w in low), "")
            if hit:
                out.append(_issue("C10", "FAIL", "镜 %d 的 %s 用了空词「%s」" % (no, key, hit),
                                  "换成光位/色温/焦段/材质四者之一", shot=no))

    # C2 撞机位 + C4 运镜密度
    for gi, group in enumerate(groups, 1):
        prev = None
        run = 0
        for s in group:
            shot = build_h3.contract_shot(contract, s["no"]) or {}
            f = s["facts"]
            # key 用渲染后的英文机位。ANGLE_ADJ 的新词（侧45度/侧面/背面/荷兰角/
            # 手持轻中重）各有唯一英文，C2 能按物理机位区分；俯拍/俯视/高机位这类
            # 同机位别名仍归一为 high-angle，合并判定是刻意的（它们本来就是同一个机位）。
            key = (f.get("size_cn"), f.get("angle"))
            subj = str(shot.get("subject") or "")
            if prev is not None and key == prev[1]:
                out.append(_issue("C2", "WARN",
                                  "段 %d 镜 %d 与镜 %d 的景别+机位完全相同（%s %s）"
                                  % (gi, s["no"], prev[0], key[0], key[1] or ""),
                                  "换一档景别或换一个角度：同机位连切等于没剪",
                                  shot=s["no"], segment=gi))
            elif (prev is not None and prev[2] == subj and key[0] == prev[1][0]
                  # 两个都写了明确机位且英文不同（侧45度/侧面/背面/荷兰角/手持三档
                  # 各有唯一英文）＝已经换过机位，不该再按「角度读不出差别」提醒；
                  # 只有一侧是默认平视（渲染为空）时才保留这条宽松提醒。
                  and not (key[1] and prev[1][1])):
                out.append(_issue("C2", "WARN",
                                  "段 %d 镜 %d 与镜 %d 同主体同景别，角度读不出差别"
                                  % (gi, s["no"], prev[0]),
                                  "同主体连切要换机位（俯/仰/侧）", shot=s["no"], segment=gi))
            prev = (s["no"], key, subj)
            if str(f.get("move") or "").startswith("holds a static"):
                run += 1
                if run == STATIC_RUN_WARN:
                    out.append(_issue("C4", "WARN",
                                      "段 %d 连续 %d 镜不动（到镜 %d）：段落没有推进"
                                      % (gi, run, s["no"]),
                                      "中间插一个缓推/跟移，或把这三镜并成一镜",
                                      shot=s["no"], segment=gi))
            else:
                run = 0
        if group and all(str(s["facts"].get("move") or "").startswith("holds a static")
                         for s in group):
            out.append(_issue("C4", "FAIL",
                              "段 %d 全静止：整段没有运镜，H3 会输出一张会呼吸的照片" % gi,
                              "至少一镜写缓推/缓拉/跟移/环绕", segment=gi))

    # C15 构造层：口型态由剧本括号注确定性派生（`drama_format.lip_state`），
    # 派生结果必须和「这一段里谁在画面里」对得上。旧版三种对不上都静默放行：
    # 心声说话人没接线、无主体却声明开口台词、场景/道具署名台词。
    for gi, group in enumerate(groups, 1):
        # 与渲染同一份裁剪结果（`segment_subjects`）：门禁用未裁剪的名单，
        # 就会放行「说话人被 IMG_MAX 挤出主体表」的剧本，到 apply 才炸。
        seg_codes = set(build_h3.segment_subjects(
            group, wiring_by_name, order, contract)[0])
        for s in group:
            for sp, tn, _t in s["lines"]:
                code = build_h3.resolve_code(sp, wiring_by_name, order)
                st = lip_state(sp, tn)
                # 用途：这句台词是不是交给了「能说话的主体」——群像也是人（「众人」可说话），
                # 只有场景/道具/音色卡这类无施动者资产才算错。
                if code and not is_person(code):
                    out.append(_issue(
                        "C15", "FAIL",
                        "镜 %d 的台词署名「%s」，但它在接线单里是 %s（场景/道具图号）："
                        "不会说话的资产不能挂嘴" % (s["no"], sp, code),
                        "把说话人换成在场角色名，或把这句交给旁白（（画外））",
                        shot=s["no"], segment=gi))
                elif st == "dialogue" and (not code or code not in seg_codes):
                    out.append(_issue(
                        "C15", "FAIL",
                        "镜 %d 的台词（%s）没有口型归属：说话人「%s」%s，而这行没标（画外）"
                        % (s["no"], _clip(_t), sp or "未具名",
                           "不在接线单里" if not code else "不在本段主体表里"),
                        "三选一：给说话人登记图号 / 这行标（画外）走声音描述 / "
                        "本段少挂一个次要主体，把图槽让给说话人",
                        shot=s["no"], segment=gi))
                # 用途：这句心声要落在画面里那张**个体的嘴**上（闭口证据）。
                # 群像卡不刻个体五官，所以群像说话人仍然拦——这里要的是「人脸」而不是「人」。
                elif st == "inner" and (not code or not has_individual_face(code)):
                    out.append(_issue(
                        "C15", "FAIL",
                        "镜 %d 的心声（%s）说话人「%s」不是已接线的角色："
                        "心声要写在画面里那张闭着的嘴上，没有脸就没有闭口证据"
                        % (s["no"], _clip(_t), sp or "未具名"),
                        "改成已接线角色的心声，或把这句标（画外）当旁白",
                        shot=s["no"], segment=gi))
    return out


def check_acting(shots):
    """ACT（只 WARN）：有台词的镜必须同时给出「具体神态」与「具体动作」。

    为什么只 WARN：本 skill 已有 10 条 FAIL 判据，再加一条 FAIL 只会加剧报错疲劳；
    而「演得好不好」是创作判断，模型重写才能修，门禁的责任是**指出来**，不是拦保存。

    判据（一处实现，`check_episode` 调用；`check_text` 没有剧本上下文，不跑）：
      · 具体神态 = FACS 四区（眉/眼/颧颊/嘴下颌）的部位+肌肉动作，或明确目光落点；
      · 具体动作 = 动作行里至少一个可执行动词（说/道/喊/吼这类发声不算）；
      · 空泛结果词（开心/难过/愤怒/冷笑…）= 情绪结论，不是可拍信号，命中即点名，
        并用 `emotion_trans.find_vague()` 给肌肉级改写建议（**只建议，不改稿**）。

    远/全/空镜不要求神态：C16 已按几何禁止那些景别写脸（脸只占画面几个百分点），
    在这里要求「瞳孔收缩」等于逼导演两门都过不去。中全景及更近的景别才判。
    """
    out = []
    for s in shots or ():
        lines = [t for _sp, _m, t in (s.get("lines") or ()) if str(t or "").strip()]
        if not lines:
            continue                                   # 没有台词：不是台词镜
        size = str((s.get("facts") or {}).get("size_cn") or "")
        if size in sc.NO_FACE_SIZES:
            continue                                   # 远景/全景/空镜：脸读不出来
        action = str(s.get("action") or "")
        # 神态位 = 动作行 + 台词的语气/前置注（`（冷笑）`），不含 <d> 里的台词正文
        # （「你竟敢冷笑」是台词内容，不是表演提示）。
        tone = " ".join(str(m or "") for _sp, m, _t in (s.get("lines") or ()))
        scene = action + " " + tone

        has_expr = bool(ACT_EXPR_RE.search(scene))
        # 先摘掉已认作神态的片段，再判动作：否则「嘴角下压」里的「压」会被当成
        # 身体动作，把「有神态无动作」错判成合格。
        body = ACT_SPEECH_ONLY_RE.sub("", ACT_EXPR_RE.sub(" ", action))
        has_action = bool(ACT_ACTION_RE.search(body))
        vague = emotion_trans.find_vague(scene, ACT_VAGUE_TERMS)

        if has_expr and has_action and not vague:
            continue

        lacks = []
        if not has_expr:
            lacks.append("缺具体神态")
        if not has_action:
            lacks.append("缺具体动作")
        if vague:
            lacks.append("空泛词 " + "、".join("「%s」" % t for t, _s in vague))

        fixes = []
        if vague:
            fixes.append("把情绪结论换成肌肉级描述：" + "；".join(
                "「%s」→ %s" % (t, sug) for t, sug in vague))
        if not has_expr:
            fixes.append("神态补到 FACS 四区之一（眉/眼/颧颊/嘴下颌的肌肉动作，"
                         "或写明目光落在哪里）；不要用形容词代替。"
                         "若这一镜是道具/手部插入（画面里本来没有脸），"
                         "把这句标（画外，带闭口证据）或挂到相邻反应镜")
        if not has_action:
            fixes.append("动作至少一个可执行动词（握/攥/转身/推开…）；"
                         "若这是刻意的纯表情镜（emotion-shots §五，一集 ≤3 个），"
                         "把台词标（画外）或挂到相邻反应镜")
        out.append(_issue(
            "ACT", "WARN",
            "镜 %d 有台词，但画面%s：模型只会给一张通用脸 / 角色站着说话"
            % (s.get("no"), "、".join(lacks)),
            "；".join(fixes), shot=s.get("no")))
    return out


def _has_first_appearance(seg_index, groups, contract, wiring_by_name, order):
    """本段是否某个主体的**首次出场**（首现段必须写全锁，不设总量预算）。"""
    if not groups or seg_index - 1 >= len(groups):
        return False
    seen = set()
    for gi, group in enumerate(groups, 1):
        codes = set()
        for s in group:
            shot = build_h3.contract_shot(contract, s["no"]) or {}
            for raw in [shot.get("subject")] + [sp for sp, _t, _l in s["lines"]]:
                code = build_h3.resolve_code(raw, wiring_by_name, order)
                if code:
                    codes.add(code)
        if gi == seg_index:
            return bool(codes - seen)
        seen |= codes
    return False


# ── 产物层：口型四态与远景露脸 ────────────────────────────────────────
# 这两条都判**已拼出的句子**，所以放产物层。装配器按官方骨架渲染不等于免检：
# 产物可以被手改、可以被上一版覆盖，而原缺陷「（心声）编译成张嘴台词」正是这么漏出去的。
STATE_CN = {"dialogue": "开口台词", "inner": "心声", "vo": "画外音", "media": "介质声"}


def check_lip_states(group, body, seg_index):
    """C15 产物层：每句 `<d>` 恰好声明一种口型态，闭口态要带闭口证据，且与剧本括号注一致。"""
    out = []
    want = {}
    for s in group or ():
        for sp, tn, txt in s["lines"]:
            want.setdefault(re.sub(r"\s+", "", txt), set()).add(lip_state(sp, tn))
    for line in body.splitlines():
        if "<d>" not in line:
            continue
        raw = " ".join(check_h3.DLG_RE.findall(line))
        key = re.sub(r"\s+", "", check_h3.LANG_TAG_RE.sub("", raw))
        states = sc.lip_states_of(line)
        if len(states) != 1:
            out.append(_issue(
                "C15", "FAIL",
                "台词行（%s）声明了 %d 种口型态（%s）：一句只能有一种，两种都等于没写"
                % (_clip(raw), len(states),
                   "、".join(STATE_CN.get(x, x) for x in sorted(states)) or "一种都没有"),
                "改剧本括号注再重编译。骨架：开口 `with active lip-sync` / "
                "画外 `says in an off-screen voiceover` + 闭口证据", segment=seg_index))
            continue
        st = next(iter(states))
        if st in sc.LIP_CLOSED_REQUIRED and not sc.LIP_CLOSED_RE.search(line):
            out.append(_issue(
                "C15", "FAIL",
                "台词行（%s）是%s，却没有闭口证据 `lips remain completely closed`"
                % (_clip(raw), STATE_CN[st]),
                "重编译（`shot_contract.render_dialogue_line()` 会拼上）；"
                "缺这一句，模型照例给画外音配张嘴", segment=seg_index))
        exp = want.get(key)
        if exp and st not in exp:
            out.append(_issue(
                "C15", "FAIL",
                "台词行（%s）剧本标的是%s，产物写成%s"
                % (_clip(raw), "、".join(sorted(STATE_CN[x] for x in exp)), STATE_CN[st]),
                "别改产物：改剧本括号注或修装配器后重编译", segment=seg_index))
    return out


def check_far_faces(group, shot_lines, seg_index):
    """C16：远/全/空档的 `[Shot N]` 行里不出现脸部·眼神词。

    判据是几何，不是审美：`face_share_of_frame()` 给出这个景别里脸占画面高度的比例，
    个位数百分点下写「瞳孔收缩」只有两条出路——把脸画糊，或把镜头推近（景别就不是远景了）。
    构造层 `shot_contract.shot_issues()` 编译前已经拦一次，这里防手改与旧产物残留。
    """
    out = []
    facts_of = {s["no"]: s["facts"] for s in group or ()}
    for no, line in shot_lines:
        size = str((facts_of.get(no) or {}).get("size_cn") or "") or sc.size_cn_in_line(line)
        if size not in sc.NO_FACE_SIZES:
            continue
        hits = sc.face_words_in(line)
        if not hits:
            continue
        lo, hi = sc.face_share_of_frame(size)
        body_lo, body_hi = sc.FRAME_COVERAGE.get(size, (0.0, 0.0))
        out.append(_issue(
            "C16", "FAIL",
            "镜 %d 是「%s」：人物只占画面高度 %d-%d%%、脸只占 %.1f-%.1f%%，"
            "镜头行里却写了 %s" % (no, size, int(body_lo * 100), int(body_hi * 100),
                                   lo * 100, hi * 100, "、".join(hits[:4])),
            sc.no_face_fix(size), shot=no, segment=seg_index))
    return out


# ── 产物层：判段正文 ──────────────────────────────────────────────────
def check_product(segs, groups, ctx=None):
    ctx = ctx or {}
    contract = ctx.get("contract") or {}
    wiring_by_name = ctx.get("wiring") or {}
    order = ctx.get("order") or []
    name_of = ctx.get("name_of") or {}
    assets = ctx.get("assets") or {}
    out = []
    for si, sg in enumerate(segs, 1):
        body = sg["body"]
        parsed = parse_segment_body(body)
        group = groups[si - 1] if si - 1 < len(groups) else []
        dur = float(int(round(sum(s["dur"] for s in group)))) if group else 0.0

        if parsed["defs"] and body:
            share = len(parsed["defs"]) / max(len(body), 1)
            # 首现段必须写全锁（唯一一次交代脸与服制的地方），只限比例；
            # 之后的段只有短锁能过——把全锁再抄一遍才是真的贵。
            first_seen = _has_first_appearance(si, groups, contract, wiring_by_name, order)
            cap = SEG_DEF_SHARE_FIRST if first_seen else SEG_DEF_SHARE
            if share > cap:
                out.append(_issue(
                    "C13", "WARN",
                    "段 %d 的 [subject_definitions] 占正文 %.0f%%（上限 %.0f%%）"
                    % (si, share * 100, cap * 100),
                    "首现写全锁、同集后续段只写短锁；音色压成一句", segment=si))
            if not first_seen:
                for line in parsed["defs"].splitlines():
                    if not line.startswith("<Subject"):
                        continue
                    name = next((n for n in name_of.values() if n and n in line), "")
                    short = (assets.get(name) or {}).get("short") or ""
                    if short and len(line) > 2 * len(short) + 40:
                        out.append(_issue(
                            "C13", "WARN",
                            "段 %d 里 %s 的定义行 %d 字符：非首现段还在用全锁（短锁 %d 字符）"
                            % (si, name, len(line), len(short)),
                            "把 `### 短锁` 填上并让装配器用它；全锁只在首现段出现", segment=si))

        # C7
        n_lines = sum(len(s["lines"]) for s in group)
        if n_lines > LINES_PER_SEG_WARN:
            out.append(_issue("C7", "WARN",
                              "段 %d 有 %d 句台词（>%d）：听不清谁在说"
                              % (si, n_lines, LINES_PER_SEG_WARN),
                              "把台词分给相邻段，或减句", segment=si))
        for s in group:
            lines = s["lines"]
            if len(lines) >= LINES_PER_SHOT_FAIL:
                out.append(_issue("C7", "FAIL",
                                  "镜 %d 有 %d 句台词：一个生成单元接不住这么多次换口型"
                                  % (s["no"], len(lines)),
                                  "拆镜，或把其中一句移到相邻镜", shot=s["no"], segment=si))
            elif len(lines) >= LINES_PER_SHOT_WARN:
                out.append(_issue("C7", "WARN",
                                  "镜 %d 有 %d 句台词：口型/情绪切换会抖" % (s["no"], len(lines)),
                                  "能拆则拆；留在一镜时确保换人清晰", shot=s["no"], segment=si))
            for _sp, _tn, txt in lines:
                n = len(re.sub(r"\s", "", txt))
                if n > LINE_CHAR_MAX:
                    out.append(_issue("C7", "FAIL",
                                      "镜 %d 单句 %d 字（>%d）：单镜念不完"
                                      % (s["no"], n, LINE_CHAR_MAX),
                                      "拆句或缩短到 %d 字以内" % LINE_CHAR_MAX,
                                      shot=s["no"], segment=si))
            shot_chars = sum(len(re.sub(r"\s", "", txt)) for _sp, _tn, txt in lines)
            # 口型单元是整个镜头，不是单句：一镜三句各 13 字、总 39 字，
            # 逐句都“没超”但 4 秒镜头根本念不完。按整镜总字数/镜长判。
            rate = shot_chars / s["dur"] if s["dur"] else 0.0
            if rate > SPEECH_RATE_CRITICAL:
                out.append(_issue("C7", "FAIL",
                                  "镜 %d 整镜台词 %.1f 字/秒（上限 %.1f）：%.1f 秒放不下 %d 字"
                                  % (s["no"], rate, SPEECH_RATE_CRITICAL, s["dur"], shot_chars),
                                  "加长镜头、删字，或把台词分给相邻镜",
                                  shot=s["no"], segment=si))
            elif rate > SPEECH_RATE_HI:
                out.append(_issue("C7", "WARN",
                                  "镜 %d 整镜台词 %.1f 字/秒偏快（建议上限 %.1f）：%.1f 秒念 %d 字偏紧凑（不拦截）"
                                  % (s["no"], rate, SPEECH_RATE_HI, s["dur"], shot_chars),
                                  "出片前建议适当加长镜头或微调台词",
                                  shot=s["no"], segment=si))

        # C3 段内景别多样性：整段一个景别才是真平；长段 4 镜以上只见 2 档也算平
        if group:
            classes = {(s["facts"].get("size_class") or "") for s in group}
            classes.discard("")
            flat = len(group) >= 2 and len(classes) < 2
            thin = len(group) >= 4 and dur >= DIVERSITY_MIN_DUR and len(classes) < 3
            if flat or thin:
                out.append(_issue("C3", "WARN",
                                  "段 %d %d 镜 / %.0f 秒只有 %d 档景别（%s）"
                                  % (si, len(group), dur, len(classes),
                                     "整段一个机位" if flat else "长段节奏平"),
                                  "段内拉开一档：远/中/近各来一次", segment=si))

        # C8
        counts = {}
        for timbre, pace in DELIVERY_RE.findall(body):
            key = "in a %s voice at a %s pace" % (timbre.strip(), pace.strip())
            counts[key] = counts.get(key, 0) + 1
        for key, c in counts.items():
            if c > 2:
                out.append(_issue("C8", "WARN", "段 %d 里「%s」出现 %d 次：模板疲劳" % (si, key, c),
                                  "换交付说法（轻声/沉声/咬牙），或删重复状语", segment=si))

        # C11
        plain = DIALOGUE_RE.sub(" ", body)
        negs = check_h3.NEGATION.findall(plain)
        if len(negs) > 1:
            out.append(_issue("C11", "WARN",
                              "段 %d 有 %d 处否定式表述（%s）"
                              % (si, len(negs), "、".join(sorted(set(negs))[:3])),
                              "改成正向描述：H3 没有 negative prompt 机制", segment=si))

        # C15 口型四态 · C16 远景不露脸
        out.extend(check_lip_states(group, body, si))
        out.extend(check_far_faces(group, parsed["shots"], si))

    # C14
    rows = [parse_segment_body(sg["body"])["shots"] for sg in segs]
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a = " ".join(x[1] for x in rows[i])
            b = " ".join(x[1] for x in rows[j])
            if not a or not b:
                continue
            ratio = difflib.SequenceMatcher(None, a, b).ratio()
            if ratio > SIM_MAX:
                out.append(_issue("C14", "WARN",
                                  "段 %d 与段 %d 镜头行相似度 %.2f（>%.2f）：模板疲劳"
                                  % (i + 1, j + 1, ratio, SIM_MAX),
                                  "同句式的两段要换运镜与景别起点", segment=i + 1))
    return out


def check_pronouns(shots, contract, wiring_by_name, order, assets, name_of):
    """C5：从英文外观锁推性别，再查该镜动作里的代词。

    只在「本镜字段里没有别的角色名」时判——双人镜里的 `her` 可能指对方，
    那种情况下任何自动判断都是误报，宁可漏判也不误判。
    """
    out = []
    chr_names = [(name_of.get(c) or "") for c in (order or [])]
    for s in shots:
        shot = build_h3.contract_shot(contract, s["no"]) or {}
        code = build_h3.resolve_code(shot.get("subject"), wiring_by_name, order)
        # 用途：从英文外观锁推性别，再判代词。群像卡没有个体外观锁（只锁统一制式与人数带），
        # 拿它推性别必然误判，所以这里要的是「个体人脸/外观锁」而不是「人」。
        if not code or not has_individual_face(code):
            continue
        name = name_of.get(code, "")
        lock = (assets.get(name) or {}).get("lock") or ""
        female = bool(FEMALE_LOCK.search(lock))
        male = bool(MALE_LOCK.search(lock)) and not female
        if not (female or male):
            continue
        fields = " ".join(str(shot.get(k) or "") for k in
                          ("start", "change", "stop", "background", "end_frame"))
        if any(other and other != name and other in fields for other in chr_names):
            continue
        found = {w.lower() for w in PRONOUN_RE.findall(fields)}
        if not found:
            continue
        wrong = (found & PRONOUN_MALE) if female else (found & PRONOUN_FEMALE)
        right = (found & PRONOUN_FEMALE) if female else (found & PRONOUN_MALE)
        if wrong and not right:
            out.append(_issue("C5", "FAIL",
                              "镜 %d 的主体 %s 是%s，动作里却只有 %s：性别指代写反了"
                              % (s["no"], name or code, "女性" if female else "男性",
                                 "/".join(sorted(wrong))),
                              "按外观锁的性别统一代词，或直接重复 `<Subject N>`",
                              shot=s["no"]))
    return out


# ── 对外入口 ──────────────────────────────────────────────────────────
def check_episode(project, ep, text=None):
    """→ issues（含 code/level/message/fix/shot/segment）。项目上下文齐全，两层全跑。

    `text` 传内存里的编译产物（compile_model 还没落盘时用它）；不传就读 prompts/。
    """
    shots, _place, err = build_h3.collect_shots(project, ep)
    if err:
        return [_issue("C1", "FAIL", "读不出第 %d 集镜头：%s" % (ep, err), "先修剧本镜头行")]
    contract, cerr = build_h3.load_contract(project, ep)
    if cerr:
        return [_issue("C6", "FAIL", "没有可用的镜头契约：%s" % cerr,
                       "跑 `drama.py scaffold --episode %d` 再填判断位" % ep)]
    wiring_by_name, order = build_h3.parse_wiring(project)
    assets = build_h3.parse_assets(project)
    segments = contract.get("segments")
    groups, _notes, gerr = build_h3.plan_groups(
        shots, [int(n) for n in segments] if segments else None)
    if gerr:
        return [_issue("C4", "FAIL", "分段不合规：%s" % gerr, "改剧本镜头数或 --segments")]

    out = check_contract(shots, contract, groups, wiring_by_name, order)
    name_of = {}
    for c in order:
        raw = next((k for k, v in wiring_by_name.items() if v == c), "")
        name_of[c] = build_h3.match_key(raw, assets) or raw
    out.extend(check_pronouns(shots, contract, wiring_by_name, order, assets, name_of))
    # ACT 只读剧本镜头行（中文神态/动作 + 台词语气注），不依赖产物；永远是 WARN。
    out.extend(check_acting(shots))

    text = text if text is not None else read(prompt_path(project, ep))
    segs = check_h3.split_segments(text) if text else []
    if not segs:
        out.append(_issue("C3", "FAIL", "第 %d 集还没有编译产物" % ep,
                          "跑 `drama.py apply --episode %d`" % ep))
    else:
        out.extend(check_product(segs, groups, {"contract": contract,
                                                "wiring": wiring_by_name, "order": order,
                                                "name_of": name_of, "assets": assets}))
    return out


def check_text(text, groups=None):
    """没有项目上下文时只跑产物层（C3/C7/C8/C11/C13/C14/C15/C16）。

    C15 的「与剧本括号注一致」需要 group；没有就只判状态唯一性与闭口证据。
    C16 的景别改从渲染好的 `[Shot N]` 行反查（`shot_contract.size_cn_in_line`）。
    ACT（表演下限）判的是剧本中文动作行，没有剧本上下文时无法判，故不在这一层跑。
    """
    segs = check_h3.split_segments(text)
    return check_product(segs, groups or []) if segs else []


def summarize(issues):
    fails = [i for i in issues if i["level"] == "FAIL"]
    warns = [i for i in issues if i["level"] == "WARN"]
    by_code = {}
    for i in issues:
        by_code.setdefault(i["code"], []).append(i)
    return fails, warns, by_code


def render_report(issues, title=""):
    lines = []
    fails, warns, by_code = summarize(issues)
    if title:
        lines.append(title)
    if not issues:
        lines.append("✓ %s 全绿（%d 条判据，含表演下限 ACT）" % (GATE_TITLE, len(CODES)))
        return lines
    for code in sorted(CODES):
        for i in by_code.get(code, []):
            loc = []
            if i["segment"]:
                loc.append("段 %d" % i["segment"])
            if i["shot"]:
                loc.append("镜 %d" % i["shot"])
            lines.append("%s %s %s%s：%s" % (
                "✗" if i["level"] == "FAIL" else "△", code,
                ("[%s] " % "·".join(loc)) if loc else "", CODES[code], i["message"]))
            lines.append("    改法：%s" % i["fix"])
    lines.append("合计 FAIL %d · WARN %d" % (len(fails), len(warns)))
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(prog="quality_score.py",
                                 description="镜内内容门 %s（检查清单，不打分）" % GATE_TITLE)
    ap.add_argument("--project", help="项目目录")
    ap.add_argument("--episode", help="集号，可写 `7,8` 或 `all`")
    ap.add_argument("--all", action="store_true", help="判全部集")
    ap.add_argument("prompt", nargs="?", help="只判一份提示词产物（无项目上下文）")
    ap.add_argument("--summary-only", action="store_true", help="只打印合计行")
    ap.add_argument("--self-test", action="store_true", dest="selftest")
    a = ap.parse_args(argv)
    if a.selftest:
        return _selftest()
    if a.project and (a.episode or a.all):
        eps = _episode_list(a.project, "all" if a.all else a.episode)
        worst = 0
        for ep in eps:
            issues = check_episode(a.project, ep)
            fails = [i for i in issues if i["level"] == "FAIL"]
            if a.summary_only:
                print("%s 第 %d 集 · FAIL %d · WARN %d" % (
                    "✗" if fails else "✓", ep, len(fails),
                    len([i for i in issues if i["level"] == "WARN"])))
            else:
                for line in render_report(issues, title="── 第 %d 集 ──" % ep):
                    print(line)
            worst |= (1 if fails else 0)
        return worst
    if a.prompt:
        issues = check_text(read(a.prompt))
        for line in render_report(issues):
            print(line)
        return 1 if any(i["level"] == "FAIL" for i in issues) else 0
    print("✗ 要 --project <目录> --episode N，或给一份 prompts/ep-NNN.md", file=sys.stderr)
    return 2


def _episode_list(project, spec):
    """`7,8` / `all` → [7, 8]；只认 prompts/ep-NNN.md 真有的集。"""
    import glob as _glob
    have = sorted(int(os.path.basename(p)[3:6])
                  for p in _glob.glob(os.path.join(project, "prompts", "ep-*.md"))
                  if re.match(r"ep-\d{3}\.md$", os.path.basename(p)))
    if spec in (None, "", "all"):
        return have
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out or have


def _selftest():
    """反例必须被抓住：这份自检只验判据会不会响，不验 golden 是否漂亮。"""
    shots = [{"no": 1, "place": "堂", "dur": 3.0, "action": "x", "lines": [],
              "facts": {"size_cn": "特写", "size_en": "close-up", "size_class": "近",
                        "angle": "", "move": "holds a static shot", "dur": 3.0, "lens": 85}},
             {"no": 2, "place": "堂", "dur": 3.0, "action": "x", "lines": [],
              "facts": {"size_cn": "特写", "size_en": "close-up", "size_class": "近",
                        "angle": "", "move": "holds a static shot", "dur": 3.0, "lens": 85}}]
    shots[0]["lines"] = [("甲", "", "一"), ("乙", "", "二"), ("甲", "", "三"), ("乙", "", "四")]
    contract = {"shots": {"1": {"subject": "", "stop": "",
                                "start": "he turns", "change": "ok", "background": "cinematic feel"},
                          "2": {"subject": "CHR-001", "stop": "he holds still", "start": "she turns",
                                "change": "her hand closes", "background": "a wall"}}}
    wiring = {"林晚": "CHR-001"}
    groups = [shots]
    issues = check_contract(shots, contract, groups, wiring, ["CHR-001"])
    codes = {i["code"] for i in issues}
    assert "C6" in codes, codes          # subject 为空
    assert "C9" in codes, codes          # stop 为空
    assert "C10" in codes, codes         # 空词
    assert "C2" in codes, codes          # 景别+机位完全相同
    assert "C4" in codes, codes          # 段内全静止
    issues = check_product([{"body": "[subject_definitions]\n<Subject 1> is A, x.\n"
                                     "[detailed_description]\n[Shot 1] A close-up.\n"
                                     "<Subject 1> (S1) says in a low voice at a slow pace: "
                                     "<d>[Chinese] 一二三</d>\n"
                                     "<Subject 1> (S1) says in a low voice at a slow pace: "
                                     "<d>[Chinese] 一二三</d>\n"
                                     "<Subject 1> (S1) says in a low voice at a slow pace: "
                                     "<d>[Chinese] 一二三</d>\n"
                                     "This does not move and never turns.\n"}], groups)
    codes = {i["code"] for i in issues}
    assert "C7" in codes, codes          # 一镜 4 句 + 字/秒超
    assert "C8" in codes, codes          # 同一交付短语 3 次
    assert "C11" in codes, codes         # 否定式
    # C5：外观锁是女性，动作里只有 his → 必须报
    assets = {"林晚": {"lock": "Lin Wan: a 26-year-old Chinese woman, ..."}}
    issues = check_pronouns(shots[:1], {"shots": {"1": {"subject": "CHR-001", "start": "his hand rises"}}},
                            wiring, ["CHR-001"], assets, {"CHR-001": "林晚"})
    assert issues and issues[0]["code"] == "C5", issues
    # 双人镜（同镜字段里出现别的角色名）不判：那里的 his 可能指对方，判了就是误报
    issues = check_pronouns(
        shots[:1],
        {"shots": {"1": {"subject": "CHR-001", "start": "his hand rises over 陆时衍's shoulder"}}},
        wiring, ["CHR-001", "CHR-002"], assets, {"CHR-001": "林晚", "CHR-002": "陆时衍"})
    assert not issues, issues

    # —— C15 口型四态 ——
    def _shot(no, lines, size="特写"):
        return {"no": no, "place": "堂", "dur": 3.0, "action": "x", "lines": lines,
                "facts": {"size_cn": size, "size_en": "close-up", "size_class": "近",
                          "angle": "", "move": "pushes in at slow speed", "dur": 3.0, "lens": 85}}
    filled = {"subject": "CHR-001", "stop": "she holds still", "start": "she turns",
              "change": "her hand closes", "background": "a wall", "facing": "center"}

    # 构造层：心声说话人没接线 → 拦。旧版放它过编译，产物就成了一句张嘴台词（原缺陷）。
    inner_bad = [_shot(7, [("乙", "（心声）", "我不肯")])]
    issues = check_contract(inner_bad, {"shots": {"7": filled}}, [inner_bad], wiring, ["CHR-001"])
    assert any(i["code"] == "C15" and "心声" in i["message"] for i in issues), issues

    # 构造层：开口台词的说话人不在本段主体表 → 拦（没有脸可绑嘴）
    dlg_bad = [_shot(8, [("丙", "", "转身")])]
    issues = check_contract(dlg_bad, {"shots": {"8": filled}}, [dlg_bad], wiring, ["CHR-001"])
    assert any(i["code"] == "C15" and "口型归属" in i["message"] for i in issues), issues

    # 构造层：场景/道具署名台词 → 拦（旧版把祠堂写成 "he snatches the booklet" 的同一族）
    scn_bad = [_shot(10, [("祠堂", "", "门开了")])]
    issues = check_contract(scn_bad, {"shots": {"10": filled}}, [scn_bad],
                            {"祠堂": "SCN-001", "林晚": "CHR-001"}, ["SCN-001", "CHR-001"])
    assert any(i["code"] == "C15" and "不会说话" in i["message"] for i in issues), issues

    # 群像（GRP）当说话人：群像是人，能代表「众人」说话 → C15 不该按「不会说话」拦
    grp_wiring = {"宋府家丁": "GRP-001", "林晚": "CHR-001"}
    grp_filled = dict(filled, subject="GRP-001")
    grp_ok = [_shot(12, [("宋府家丁", "", "列队")])]
    issues = check_contract(grp_ok, {"shots": {"12": grp_filled}}, [grp_ok],
                            grp_wiring, ["GRP-001", "CHR-001"])
    assert not [i for i in issues if i["code"] == "C15"], issues

    # 但心声要个体闭口证据：群像不刻个体五官，群像说话人仍然拦（这里要的是「人脸」）
    grp_inner = [_shot(13, [("宋府家丁", "（心声）", "我不肯")])]
    issues = check_contract(grp_inner, {"shots": {"13": grp_filled}}, [grp_inner],
                            grp_wiring, ["GRP-001", "CHR-001"])
    assert any(i["code"] == "C15" and "心声" in i["message"] for i in issues), issues

    # C5 同理：群像卡没有个体外观锁，不拿它推性别（否则「侍女群像」会被判 her/his 写反）
    grp_assets = {"宋府家丁": {"lock": "a row of young women in identical grey robes"}}
    issues = check_pronouns(
        grp_ok, {"shots": {"12": {"subject": "GRP-001", "start": "his hand rises"}}},
        grp_wiring, ["GRP-001"], grp_assets, {"GRP-001": "宋府家丁"})
    assert not issues, issues

    # 正例：已接线角色 + 本段主体表里有他 → C15 不该响
    ok = [_shot(9, [("林晚", "（心声）", "我不肯")])]
    issues = check_contract(ok, {"shots": {"9": filled}}, [ok], wiring, ["CHR-001"])
    assert not [i for i in issues if i["code"] == "C15"], issues

    def _prod(body, group):
        return check_product([{"body": body}], [group])

    head = "[subject_definitions]\n<Subject 1> is A, x.\n[detailed_description]\n[Shot 1] A close-up.\n"
    # 产物层：剧本是心声，产物写成张嘴台词 → FAIL（这条就是「心声带绿标交付」的回归门）
    issues = _prod(head + "<Subject 1> (S1) says with active lip-sync: <d>[Chinese] 我不肯</d>\n", ok)
    assert any(i["code"] == "C15" and "心声" in i["message"] for i in issues), issues
    # 产物层：心声却没有闭口证据 → FAIL
    issues = _prod(head + "<Subject 1> (S1) says in an off-screen voiceover as an inner monologue: "
                          "<d>[Chinese] 我不肯</d>\n", ok)
    assert any(i["code"] == "C15" and "闭口证据" in i["message"] for i in issues), issues
    # 产物层：一行声明两种口型态（自相矛盾）→ FAIL
    issues = _prod(head + "<Subject 1> (S1) says with active lip-sync, then says in an "
                          "off-screen voiceover: <d>[Chinese] 我不肯</d> "
                          "while her lips remain completely closed.\n", ok)
    assert any(i["code"] == "C15" and "种口型态" in i["message"] for i in issues), issues
    # 正例：官方心声骨架齐全 → C15 零命中
    issues = _prod(head + "<Subject 1> (S1) says in an off-screen voiceover as an inner monologue: "
                          "<d>[Chinese] 我不肯</d> while her lips remain completely closed.\n", ok)
    assert not [i for i in issues if i["code"] == "C15"], issues
    # —— 介质声（第 4 态）：金样例是古装戏，没有电话/广播可写，四态的最后一态在这里回归 ——
    med = [_shot(11, [("张超", "（电话）", "签了它")])]
    # 反例：剧本是介质声，产物编译成张嘴台词 → FAIL（和 D15 同一族，只是换个态）
    issues = _prod(head + "<Subject 1> (S1) says with active lip-sync: <d>[Chinese] 签了它</d>\n", med)
    assert any(i["code"] == "C15" and "介质声" in i["message"] for i in issues), issues
    # 反例：介质声骨架对，却漏了闭口证据 → FAIL
    issues = _prod(head + "<Subject 1> (S1) says through the phone speaker: <d>[Chinese] 签了它</d>\n", med)
    assert any(i["code"] == "C15" and "闭口证据" in i["message"] for i in issues), issues
    # 正例：官方介质声骨架（`through the phone speaker` + 闭口证据）→ 零命中
    issues = _prod(head + "<Subject 1> (S1) says through the phone speaker: "
                          "<d>[Chinese] 签了它</d> while his lips remain completely closed.\n", med)
    assert not [i for i in issues if i["code"] == "C15"], issues

    # —— C16 远景不露脸 ——
    far = [_shot(1, [("林晚", "", "我不肯")], size="远景")]
    far[0]["facts"]["size_en"] = "wide shot"
    issues = _prod(head + "[Shot 1] A wide shot of <Subject 1> crossing the yard, "
                          "her eyes narrowing.\n", far)
    issues = [i for i in issues if i["code"] == "C16"]
    assert issues and "eyes" in issues[0]["message"], issues
    assert "改成" in issues[0]["fix"] or "换成" in issues[0]["fix"], issues[0]["fix"]
    # 正例：同句换到中景就合法（判的是几何，不是词表洁癖）
    near = [dict(far[0], facts=dict(far[0]["facts"], size_cn="近景"))]
    assert not [i for i in _prod(head + "[Shot 1] A close shot of <Subject 1>, "
                                 "her eyes narrowing.\n", near) if i["code"] == "C16"], near
    # 没有项目上下文时景别从渲染行反查：长词优先，`extreme close-up` 不能读成 `close-up`
    assert sc.size_cn_in_line("A medium close-up of her hand.") == "中近景", sc.size_cn_in_line("A medium close-up of her hand.")
    assert sc.size_cn_in_line("An extreme close-up of the seal.") == "大特写"
    assert sc.size_cn_in_line("A wide shot of the yard, nobody close enough to read a face.") == "远景"
    assert sc.size_cn_in_line("An extreme wide shot of the yard.") == "大远景"
    assert sc.size_cn_in_line("A wide full shot of the hall.") == "大全景"

    # —— ACT 表演下限（只 WARN，永不 FAIL）——
    def _act(action, lines=None, size="近景"):
        return [{"no": 1, "action": action, "facts": {"size_cn": size},
                 "lines": lines if lines is not None else [("甲", "", "你来了")]}]

    # 有神态无动作 → 点名缺动作（`压` 是神态动词，不许冒充身体动作）
    issues = check_acting(_act("他嘴角下压、下颌绷紧"))
    assert issues and "缺具体动作" in issues[0]["message"], issues
    assert issues[0]["level"] == "WARN" and issues[0]["code"] == "ACT", issues
    # 有动作无神态 → 点名缺神态
    issues = check_acting(_act("他抬手推开木门"))
    assert issues and "缺具体神态" in issues[0]["message"], issues
    # 两者都有 → 不报
    assert not check_acting(_act("他嘴角下压、下颌绷紧，抬手推开木门")), "有神态有动作不该报"
    # 空泛结果词 → 点名 + 给 FACS 改写建议（只建议，不改稿）
    issues = check_acting(_act("她冷笑着靠过来，抬手按住门框"))
    assert issues and "空泛词" in issues[0]["message"] and "冷笑" in issues[0]["message"], issues
    assert "嘴角" in issues[0]["fix"], issues[0]["fix"]
    issues = check_acting(_act("他愤怒地说完，抬手按住门框"))
    assert issues and "愤怒" in issues[0]["message"], issues
    assert "咬肌" in issues[0]["fix"], issues[0]["fix"]
    # 肌肉级描述 → 不判空泛
    assert not [i for i in check_acting(_act("他嘴角下压、下颌绷紧地说，抬手按住门框"))
                if "空泛" in i["message"]], "肌肉级描述不该判空泛"
    # 远景不要求神态（C16 已按几何禁脸）；无台词不判
    assert not check_acting(_act("他站着说话", size="远景")), "远景不该要求演脸"
    assert not check_acting(_act("他站着", lines=[])), "无台词镜不判"

    print("✓ quality_score.py 自检通过（C2/C4/C5/C6/C7/C8/C9/C10/C11/C15/C16 + ACT 反例全部命中）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
