#!/usr/bin/env python3
"""check_seedance.py — Seedance 稿交付级机检（纯标准库，与 check_h3 同规格）

检查项（对齐火山引擎《Doubao Seedance 2.0 系列提示词指南》官方协议口径）：
  H3 标记残留（FAIL）· 台词逐字对账（FAIL）· 引用未声明图号（FAIL）
  「【」字幕风险（WARN）· 字数超官方建议（WARN）· 约束段缺失（WARN）

分级语义：Seedance 稿是 H3 编译稿的衍生交付物，机检结果只追加进 diags、
永不反拦编译（「生成动作永不挡人」），所以 FAIL 也只代表交付前必须修复。

非 2.0 档（seedance25 等）降级：仅做 H3 残留的 WARN 检查，其余全部跳过。

用法：
    python scripts/check_seedance.py <file.md>                            # 默认 2.0 档六项机检
    python scripts/check_seedance.py <file.md> --video-model seedance25   # 非 2.0 档降级检查
    python scripts/check_seedance.py --self-test                          # 内置正反例自检
"""

import argparse
import re
import sys
from typing import List, Optional, Tuple

# Windows GBK 控制台/管道重定向输出会 UnicodeEncodeError——统一转 UTF-8（与 check_h3 同款兜底）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

MODEL_20 = "seedance20"

# 检查 1（FAIL）：H3 标记残留——契约字面正则，任一命中即 FAIL
H3_RESIDUE_RE = re.compile(
    r"<d>|</d>|<Subject\s|<Picture\s|\(S\d+\)|@Image\d|At \d+:\d|Shot \d+ \[")
# 非 2.0 档降级（WARN）：契约字面只查这两个模式
LEGACY_RESIDUE_RES = (re.compile(r"<d>"), re.compile(r"\(S\d+\)"))

# 检查 2：台词 {} 逐字对账
DIALOGUE_SPAN_RE = re.compile(r"\{([^{}]*)\}")
# 检查 3：@图片N 引用与声明
PIC_REF_RE = re.compile(r"@图片(\d+)")
# 检查 4：字幕风险标记
BRACKET = "【"
CONSTRAINT_HEAD = "【约束】"
# 检查 5：字数双口径（官方建议：中文 ≤500 字 / 英文 ≤1000 词）
CN_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
EN_WORD_RE = re.compile(r"[A-Za-z]+")
CN_CHAR_WARN = 500
EN_WORD_WARN = 1000

# 检查 7：段首格式行 / 画风行（画幅只允许出现在格式行一次）
FORMAT_RE = re.compile(
    r"^格式\s*[:：]\s*(\d+)\s*秒\s*｜\s*(16:9|4:3|1:1|3:4|9:16|21:9)\s*([^｜]*?)\s*｜\s*(480p|720p|1080p|4k)")
STYLE_RE = re.compile(r"^画风\s*[:：]\s*(.+)")
RATIO_TOKEN_RE = re.compile(r"(?<![\d:])(16:9|4:3|1:1|3:4|9:16|21:9)(?![\d:])")

_HEADING_RE = re.compile(r"^#{2,3}\s")          # ## / ### 标题行
_CONSTRAINT_HEAD_RE = re.compile(r"^【约束】")
_HR_RE = re.compile(r"^-{3,}\s*$")              # --- 分隔线


def _section(text, title):
    """取 `### {title}` 小节的正文行（到下一个 ###/## 标题、行首【约束】、--- 或文末）。"""
    lines = text.splitlines()
    start = None
    want = "### " + title
    for i, ln in enumerate(lines):
        if ln.strip() == want:
            start = i + 1
            break
    if start is None:
        return []
    out = []
    for ln in lines[start:]:
        if (_HEADING_RE.match(ln) or _CONSTRAINT_HEAD_RE.match(ln)
                or _HR_RE.match(ln)):
            break
        out.append(ln)
    return out


def _constraint_lines(text):
    """行首【约束】段头之后的行（到下一个 ###/## 标题、--- 或文末）。

    无段头返回 None（调用方据此报「缺约束段」）。
    """
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if _CONSTRAINT_HEAD_RE.match(ln):
            start = i + 1
            break
    if start is None:
        return None
    out = []
    for ln in lines[start:]:
        if _HEADING_RE.match(ln) or _HR_RE.match(ln):
            break
        out.append(ln)
    return out


def _legacy_residue_issues(text):
    """非 2.0 档降级：仅 H3 残留 WARN 检查（<d>、(S\\d+)），其余全部跳过。"""
    issues = []
    for pat in LEGACY_RESIDUE_RES:
        m = pat.search(text)
        if m:
            issues.append(("WARN", f"H3 标记残留（{m.group(0)}）——"
                           "非 2.0 档 Seedance 稿不应残留 H3 标记"))
    return issues


def _h3_residue_issues(text):
    """检查 1：H3 标记残留（FAIL）。2.0 稿是全中文符号体系，正文不得残留 H3 标记。"""
    hits = sorted(set(H3_RESIDUE_RE.findall(text)))
    if not hits:
        return []
    return [("FAIL", "H3 标记残留（" + " ".join(hits) + "）——"
             "Seedance 2.0 稿正文不得残留 <d>/<Subject>/<Picture>/(Sx)/@ImageN/"
             "At 时间码/Shot 时间段等 H3 标记")]


def _dialogue_issues(text, dialogues):
    """检查 2：台词逐字对账（FAIL）。双向：{} 内容必须命中清单；清单条目必须被 {} 命中。"""
    if not isinstance(dialogues, (list, tuple)):
        return []
    wanted = [d.strip() for d in dialogues if isinstance(d, str) and d.strip()]
    if not wanted:
        return []
    issues = []
    spoken = []
    for m in DIALOGUE_SPAN_RE.finditer(text):
        c = m.group(1).strip()
        spoken.append(c)
        if c not in wanted:
            issues.append(("FAIL", f"台词对账失败：{{}} 内「{c}」不在台词清单中"
                           "（台词须逐字进 {{}}，与清单精确对账）"))
    matched = {c for c in spoken if c in wanted}
    for w in wanted:
        if w not in matched:
            issues.append(("FAIL", f"漏台词：台词清单中的「{w}」未出现在任何 {{}} 内"
                           "（清单台词逐条进 {{}}，不许丢）"))
    return issues


def _undeclared_image_issues(text):
    """检查 3：引用未声明的 @图片N（FAIL）——每个被引用编号都必须在同一段的 ### 参考图 声明。"""
    hits = list(_SEG_BLOCK_RE.finditer(text))
    blocks = []
    if hits:
        for i, hit in enumerate(hits):
            end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
            blocks.append(text[hit.end():end])
    else:
        blocks = [text]
    issues = []
    for block in blocks:
        declared = set(PIC_REF_RE.findall("\n".join(_section(block, "参考图"))))
        used = set(PIC_REF_RE.findall(block)) - declared
        if not used:
            continue
        listed = "、".join("@图片" + n for n in sorted(used, key=int))
        issues.append(("FAIL", f"引用了未声明的参考图：{listed} 不在同一段的 ### 参考图 小节声明中"
                       "（正文引用的每个 @图片N 都必须先在参考图小节声明）"))
    return issues


def _bracket_issues(text):
    """检查 4：「【」出现在非行首【约束】段头的位置（WARN，字幕风险）。"""
    bad_lines = []
    for i, ln in enumerate(text.splitlines(), 1):
        body = ln[len(CONSTRAINT_HEAD):] if _CONSTRAINT_HEAD_RE.match(ln) else ln
        if BRACKET in body:
            bad_lines.append(i)
    if not bad_lines:
        return []
    where = "、".join(f"第{n}行" for n in bad_lines[:6])
    more = " 等" if len(bad_lines) > 6 else ""
    return [("WARN", f"「{BRACKET}」出现在非【约束】段头位置（{where}{more}，"
             f"共 {len(bad_lines)} 处）——字幕风险：Seedance 可能把它渲染成屏幕文字，"
             "正文请勿使用【】标记")]


def _length_issues(text):
    """检查 5：每段 ### 提示词 字数双口径（WARN）——中文 >500 字 / 英文 >1000 词分别报。"""
    issues = []
    for duration, body in _prompt_blocks(text):
        if not body.strip():
            continue
        cn = len(CN_CHAR_RE.findall(body))
        if cn > CN_CHAR_WARN:
            issues.append(("WARN", f"段 {duration}s 提示词中文字符 {cn} > 500"
                           "（官方建议：中文提示词 ≤500 字）"))
        en = len(EN_WORD_RE.findall(body))
        if en > EN_WORD_WARN:
            issues.append(("WARN", f"段 {duration}s 提示词英文词 {en} > 1000"
                           "（官方建议：英文提示词 ≤1000 词）"))
    return issues


def _constraint_issues(text):
    """检查 6：缺【约束】段，或约束段缺「无字幕」字样（WARN）。"""
    body = _constraint_lines(text)
    if body is None:
        return [("WARN", "缺【约束】段——Seedance 2.0 稿建议段尾附【约束】"
                 "（全程无字幕 / 禁完全一致人物 / 人物与 @图片N 形象一致）")]
    if "无字幕" not in "\n".join(body):
        return [("WARN", "【约束】段缺「无字幕」字样——"
                 "官方建议约束里明写全程无字幕，否则 Seedance 可能自行渲染字幕")]
    return []


_SEG_BLOCK_RE = re.compile(r"(?m)^##\s*段\s+(\d+)\s*[·:：]\s*(\d+)\s*s\s*$")


def _prompt_blocks(text):
    """→ [(段长秒, ### 提示词 正文)]；没有段头时退化为整篇单个块。"""
    hits = list(_SEG_BLOCK_RE.finditer(text))
    if not hits:
        return [(0, "\n".join(_section(text, "提示词")))]
    blocks = []
    for i, hit in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        block = text[hit.end():end]
        m = re.search(r"(?m)^###\s*提示词\s*$", block)
        if not m:
            continue
        body = block[m.end():]
        body = re.split(r"(?m)^###\s|\n---", body)[0]
        blocks.append((int(hit.group(2)), body))
    return blocks


def _format_and_style_issues(text,
                             expected_ratio: Optional[str] = None,
                             expected_resolution: Optional[str] = None):
    """检查 7：每段首必须有且只有一行「格式」+ 一行「画风」，且与项目配置一致。

    画幅是提交参数：正文只允许格式行出现一次比例，其他地方再写比例就是口径分叉。
    """
    issues = []
    for duration, body in _prompt_blocks(text):
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        if not lines:
            continue
        m = FORMAT_RE.match(lines[0])
        if not m:
            issues.append(("FAIL", f"段 {duration}s：首行缺「格式：X 秒｜比例 构图｜分辨率」"
                           "——画幅/时长必须由项目配置确定性生成，不得手写或省略"))
        else:
            fmt_duration, ratio, composition, resolution = m.groups()
            if duration and int(duration) != int(fmt_duration):
                issues.append(("WARN", f"格式行时长 {fmt_duration}s 与段头 {duration}s 不一致"
                               "（提交时按格式行的 duration 填接口参数）"))
            if expected_ratio and ratio != expected_ratio:
                issues.append(("FAIL", f"正文比例 {ratio} 与项目配置 {expected_ratio} 不一致"
                               "——提示词与提交参数必须同源"))
            if expected_resolution and resolution != expected_resolution:
                issues.append(("FAIL", f"正文分辨率 {resolution} 与项目配置 {expected_resolution} 不一致"))
            if ratio in ("9:16", "3:4") and "竖" not in composition:
                issues.append(("WARN", f"比例 {ratio} 的构图词「{composition}」没写竖构图"
                               "（竖屏站位应按前后纵深组织）"))
        if len(lines) < 2 or not STYLE_RE.match(lines[1]):
            issues.append(("FAIL", f"段 {duration}s：第二行缺「画风：」"
                           "——画风必须来自画风锁，逐段复用一次；分镜正文不得自己发明或省略画风"))
        extra_ratio_lines = [ln[:18] for ln in lines[1:] if RATIO_TOKEN_RE.search(ln)]
        if extra_ratio_lines:
            issues.append(("WARN", f"段 {duration}s：画幅比例在格式行之外又出现 "
                           f"{len(extra_ratio_lines)} 次（如「{extra_ratio_lines[0]}…」）"
                           "——画幅只写一次，其余用构图词"))
    return issues


def seedance_issues(text: str,
                    dialogues: Optional[List[str]] = None,
                    video_model: str = MODEL_20,
                    expected_ratio: Optional[str] = None,
                    expected_resolution: Optional[str] = None) -> List[Tuple[str, str]]:
    """Seedance 稿机检主入口。纯函数：不读盘不写盘、不抛异常。

    返回 (level, msg) 列表，level ∈ {"FAIL", "WARN"}。
    - text 非字符串或空白 → []；
    - video_model 非 seedance20 → 仅 H3 残留的 WARN 检查，其余全部跳过。
    """
    if not isinstance(text, str) or not text.strip():
        return []
    if video_model != MODEL_20:
        return _legacy_residue_issues(text)
    issues = []
    issues += _h3_residue_issues(text)
    issues += _dialogue_issues(text, dialogues)
    issues += _undeclared_image_issues(text)
    issues += _bracket_issues(text)
    issues += _length_issues(text)
    issues += _constraint_issues(text)
    issues += _format_and_style_issues(text, expected_ratio, expected_resolution)
    return issues


# 内置样例（self-test 与 tests 共用）：按 build_seedance.adapt seedance20 档
# 的产物字面结构构造的干净稿——机检应零 FAIL 零 WARN。
GOOD = """# 第 1 集 · Seedance 2.0 提示词（由 H3 编译稿确定性适配）

> 用法：按段复制 `### 提示词` 下的正文到 Seedance 2.0；参考图按 `@图片N` 顺序上传，
> 全部走参考图（全模态参考）模式，不要标首帧/尾帧；每段时长按段头 Xs 填写接口 duration 参数。

## 段 1 · 8s

### 参考图
@图片1 = 林晚（a young woman in a red raincoat holding a broken umbrella）
@图片2 = 老宅（an old courtyard house with mossy grey walls at night）

### 提示词
格式：8 秒｜16:9 横构图｜720p
画风：风格化次世代游戏CG，灰蓝墨黑为底，紫金点缀，低饱和；薄雾浮尘，1:6 光比，35~85mm 低机位。
Cinematic urban drama, realistic night-rain mood.
Staged in a narrow alley outside an old courtyard house.
镜头1：The young woman lowers her broken umbrella and looks up {她终于回来了}, rain dripping from her hair, the mossy gate behind her.
镜头2：Cut to the courtyard gate, moss creeping over the stone lintel, the woman steps inside alone.
<rain on umbrella, distant thunder, wet footsteps on stone>
（low cello theme, melancholic, sparse）

【约束】
1. 全程无字幕、无文字叠加、无水印
2. 禁止出现外形、着装、配饰完全一致的人物
3. 人物与 @图片1、@图片2 形象保持一致，不得变形

---
"""
DIALOGUES = ["她终于回来了"]


def _self_test():
    """内置正反例自检：干净稿零告警、带残留稿逐项命中、降级与非法输入边界。"""
    clean = seedance_issues(GOOD, DIALOGUES)
    assert not clean, f"干净稿不应有任何 issue，实际：{clean}"

    # H3 残留：八类标记全家桶注入，逐项命中同一条 FAIL
    residue = ("Shot 1 [00:00-00:04] At 00:04.500 <Subject 1> <Picture 1> (S1) "
               "<d>回家吧</d> @Image1")
    bad = seedance_issues(
        GOOD.replace("Cut to the courtyard gate", "Cut to the courtyard gate " + residue),
        DIALOGUES)
    bf = " ".join(m for lv, m in bad if lv == "FAIL")
    for frag in ("Shot 1 [", "At 00:0", "<Subject", "<Picture", "(S1)", "<d>", "</d>", "@Image1"):
        assert frag in bf, f"H3 残留应命中 {frag}，实际：{bad}"
    assert not [m for lv, m in bad if lv == "WARN"], f"残留只该报 FAIL，实际：{bad}"

    # 台词对账：{} 内容不命中 + 清单条目漏台词，双向 FAIL
    dlg = seedance_issues(GOOD, ["她回来了"])
    df = " ".join(m for lv, m in dlg if lv == "FAIL")
    assert "台词对账失败" in df and "她终于回来了" in df, \
        f"{{}} 内容不在清单应对账 FAIL：{dlg}"
    assert "漏台词" in df and "她回来了" in df, f"清单未命中条目应漏台词 FAIL：{dlg}"
    dlg2 = seedance_issues(GOOD, ["她终于回来了", "谁在那里"])
    assert "漏台词" in " ".join(m for lv, m in dlg2 if lv == "FAIL") and \
        "台词对账失败" not in " ".join(m for lv, m in dlg2 if lv == "FAIL"), dlg2

    # 未声明图号：镜头区引用 @图片3，参考图小节只声明 1/2
    img = seedance_issues(
        GOOD.replace("moss creeping over the stone lintel",
                     "moss creeping over the stone lintel @图片3"), DIALOGUES)
    imf = " ".join(m for lv, m in img if lv == "FAIL")
    assert "@图片3" in imf and "参考图" in imf, f"未声明图号应 FAIL：{img}"

    # 「【」字幕风险：只 WARN 不 FAIL
    br = seedance_issues(
        GOOD.replace("Cut to the courtyard gate",
                     "Cut to the courtyard gate, a wet sign reads 【危险】"), DIALOGUES)
    assert not [m for lv, m in br if lv == "FAIL"], br
    assert any("字幕风险" in m for lv, m in br if lv == "WARN"), \
        f"【】应报字幕风险 WARN：{br}"

    # 字数双口径：中文 >500、英文 >1000 分别 WARN，且都不 FAIL
    cn = seedance_issues(
        GOOD.replace("（low cello theme, melancholic, sparse）",
                     "雨夜长街灯影摇曳" * 75 + "\n（low cello theme, melancholic, sparse）"),
        DIALOGUES)
    assert not [m for lv, m in cn if lv == "FAIL"], cn
    assert any("中文字符" in m for lv, m in cn if lv == "WARN"), cn
    en = seedance_issues(
        GOOD.replace("Cinematic urban drama", " ".join(["word"] * 1001) + " Cinematic urban drama"),
        DIALOGUES)
    assert not [m for lv, m in en if lv == "FAIL"], en
    assert any("英文词" in m for lv, m in en if lv == "WARN"), en

    # 约束段：缺段、缺「无字幕」各自 WARN
    noc = seedance_issues(GOOD[:GOOD.index(CONSTRAINT_HEAD)] + "\n---\n", DIALOGUES)
    assert any("缺【约束】段" in m for lv, m in noc if lv == "WARN"), noc
    nosub = seedance_issues(
        GOOD.replace("1. 全程无字幕、无文字叠加、无水印", "1. 全程无文字叠加、无水印"), DIALOGUES)
    assert not [m for lv, m in nosub if lv == "FAIL"], nosub
    assert any("无字幕" in m for lv, m in nosub if lv == "WARN"), nosub

    # 格式/画风：缺画风行、比例与配置不符、格式行外重复比例、时长不一致
    nostyle = seedance_issues(GOOD.replace("画风：", "风格："), DIALOGUES)
    assert any("画风" in m for lv, m in nostyle if lv == "FAIL"), nostyle
    ratio_bad = seedance_issues(GOOD, DIALOGUES, expected_ratio="9:16")
    assert any("项目配置" in m for lv, m in ratio_bad if lv == "FAIL"), ratio_bad
    res_bad = seedance_issues(GOOD, DIALOGUES, expected_resolution="1080p")
    assert any("项目配置" in m for lv, m in res_bad if lv == "FAIL"), res_bad
    extra_ratio = seedance_issues(
        GOOD.replace("moss creeping over the stone lintel",
                     "moss creeping over the stone lintel, 9:16 竖构图"), DIALOGUES)
    assert any("格式行之外" in m for lv, m in extra_ratio if lv == "WARN"), extra_ratio
    dur_bad = seedance_issues(GOOD.replace("格式：8 秒", "格式：9 秒"), DIALOGUES)
    assert any("与段头" in m for lv, m in dur_bad if lv == "WARN"), dur_bad

    # 非 2.0 档降级：干净稿 []、残留稿仅 WARN（<d> 与 (S1) 各一条）
    assert seedance_issues(GOOD, DIALOGUES, "seedance25") == []
    lg = seedance_issues("Night rain. <d>回家吧</d> The man (S1) turns around.", None, "seedance25")
    assert lg and all(lv == "WARN" for lv, _ in lg), lg
    assert any("<d>" in m for _, m in lg) and any("(S1)" in m for _, m in lg), lg

    # 输入非法：空/非字符串/未知档/台词清单类型错 → 空 issues，不抛异常
    for bad_in in (None, "", "   \n", 12345):
        assert seedance_issues(bad_in) == []
    assert seedance_issues(GOOD, None, "minimax") == []
    assert seedance_issues(GOOD, "not-a-list") == []

    print("check_seedance self-test: PASS（干净稿零告警 + 残留/台词/图号/【/字数/约束 逐项命中）")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    """CLI：python scripts/check_seedance.py <file.md> [--video-model seedance20]

    退出码：有 FAIL → 1；否则 0；读文件 OSError / 缺参数 → 2。
    """
    p = argparse.ArgumentParser(description="Seedance 稿交付级机检（与 check_h3 同规格）")
    p.add_argument("path", nargs="?", help="Seedance 稿文件（ep-NNN.seedance.md）")
    p.add_argument("--video-model", default=MODEL_20,
                   help="出片模型档：seedance20 跑完整机检，其余档仅 H3 残留 WARN 检查")
    p.add_argument("--ratio", default=None, help="项目配置比例（如 16:9），用于与格式行对账")
    p.add_argument("--resolution", default=None, help="项目配置分辨率（如 720p）")
    p.add_argument("--self-test", action="store_true", help="跑内置正反例自检")
    args = p.parse_args(argv)

    if args.self_test:
        return _self_test()
    if not args.path:
        p.print_usage(sys.stderr)
        print("check_seedance: 缺少文件参数（或改用 --self-test）", file=sys.stderr)
        return 2

    try:
        with open(args.path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        print(f"check_seedance: 读文件失败：{e}", file=sys.stderr)
        return 2

    issues = seedance_issues(text, None, args.video_model, args.ratio, args.resolution)
    if not issues:
        print(f"OK：{args.path} 未发现问题")
        return 0
    for lv, msg in issues:
        print(f"[{lv}] {msg}")
    fails = sum(1 for lv, _ in issues if lv == "FAIL")
    print(f"共 {len(issues)} 条（FAIL {fails} / WARN {len(issues) - fails}）")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())