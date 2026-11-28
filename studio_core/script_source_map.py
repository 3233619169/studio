#!/usr/bin/env python3
"""script_source_map.py — 剧本场景 ↔ 原文段落映射（确定性、只读、零模型调用）

回答剧本页「对照」模式的核心问题：这一场剧本用的是原文哪几段。
消费方：`server/routers/script.py` 的 `GET /api/script/source-map`。

锚点纪律（与改编保真门同一套证据口径，不新造判据、不引入模糊匹配）：

  · 一级锚点 = 保真清单 `fidelity/ch-NNN.json` 里逐字核验过的 `source_quote`
    （dialogue/facts）。门禁已经替人核过「逐字回原文」，这里只复用结论。
  · 二级锚点 = 剧本台词行逐字命中原文（`check_fidelity.norm` 同款归一后包含）。
    只给**一场都没有一级锚点**的场景兜底——避免把口头禅钉到全文首次出现处，
    把已映射场景的区间拉偏。
  · 转述/改写没有逐字锚点：本场如实 `mapped=false`。不猜、不用相似度凑数
    （门禁对核不过的出处给 `near_quotes` 候选让人工改清单，这里同样不替人下结论）。

段落口径：章节正文去掉「第 N 章」标题行后按空白行分段；段内换行与全角缩进
原样保留——对照栏用 whitespace-pre-wrap 原样渲染。`split_paragraphs` 是唯一
实现，前端 `lib/scriptSourceMap.ts` 是镜像副本，两端单测锁同一组用例。

定位口径：把全部段落归一化后连成一条 `full_norm`（附每段起点偏移表），quote
归一化后在 `full_norm` 里 find——**跨段 quote**（清单里常见：两句台词中间隔着
空行与标点）也能落出精确的段落区间 [para_start, para_end]；区间外/转述如实丢。

场景口径：按【场景】标记出现顺序编号（1 起始），与前端 `parseScriptBlocks` 一致。
台词绑定：清单 `dialogue[].line` 与场景内台词行按归一化相等/互含匹配（与
`check_fidelity` 的台词↔出处绑定同口径）；事实 quote 只绑定「与其段落区间有重叠
的已映射场景」，无重叠如实丢弃（计数返回，不硬塞给最近场景）。

产物：纯 dict（schema_version 锁口径变更），不写盘、不进门禁、不调模型。
"""

import bisect
import re

from studio_core.check_fidelity import MIN_QUOTE, QUOTE_MARKER_RE, norm
from studio_core.drama_format import DIALOGUE_RE, SLOT_RE

SCHEMA_VERSION = 1

# 前端 withoutChapterHeading 的镜像（frontend/src/lib/scriptSourceMap.ts 同则注释互指）
_CHAPTER_HEADING_RE = re.compile(r"^\s*第\s*\d+\s*章[^\n]*\n+")
# 空白行 = 只含空白字符（含全角空格）的行；空白行是段落分隔，段内换行保留
_PARA_SPLIT_RE = re.compile(r"\n[ \t\r\f\v\u3000]*\n+")
# 锚点回填 payload 的 quote 截断长度（展示用，超长截断不参与比对）
_ANCHOR_QUOTE_MAX = 80

SCENE_MARK_RE = re.compile(r"^【\s*场景\s*】\s*(.*)$")


def strip_chapter_heading(text):
    """剥掉章节正文首行「第 N 章 …」标题，与前端对照栏渲染同一份正文体。"""
    return _CHAPTER_HEADING_RE.sub("", str(text or ""))


def split_paragraphs(source_text):
    """章节正文 → 段落列表：空白行分段，段内换行与全角缩进原样保留。

    索引即映射契约里的 para 序号；前端必须用同一规则切段后按 data-para 渲染。
    """
    body = strip_chapter_heading(source_text).strip("\n\r")
    if not body.strip():
        return []
    parts = _PARA_SPLIT_RE.split(body)
    return [p.strip("\n\r") for p in parts if p.strip()]


def parse_script_scenes(script_text):
    """剧本正稿 → 场景列表 [{scene_no, scene_name, dialogues}]。

    编号规则与前端 `parseScriptBlocks` 一致：【场景】标记出现顺序 1 起始；
    标记前出现的台词不属于任何场景（对照映射不收）。
    """
    scenes = []
    for raw in str(script_text or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        m = SCENE_MARK_RE.match(line)
        if m:
            scenes.append({
                "scene_no": len(scenes) + 1,
                "scene_name": m.group(1).strip(),
                "dialogues": [],
            })
            continue
        if not scenes:
            continue
        dm = DIALOGUE_RE.match(line)
        if dm:
            scenes[-1]["dialogues"].append(str(dm.group("line") or "").strip())
    return scenes


def _clean_quote(raw):
    """清单 quote → 可定位文本：剥「原文：」类标记与待填槽，返回 None 表示没有。"""
    q = QUOTE_MARKER_RE.sub("", str(raw or "").strip())
    if not q or SLOT_RE.search(q):
        return None
    return q


class _ParaIndex:
    """段落归一化全文索引：quote → 段落区间（支持跨段 quote 的精确定位）。"""

    def __init__(self, paragraphs):
        norms = [norm(p) for p in paragraphs]
        self.full = "".join(norms)
        self.offsets = []
        pos = 0
        for n in norms:
            self.offsets.append(pos)
            pos += len(n)

    def locate(self, quote):
        """→ (para_start, para_end) | None。归一化后不足 MIN_QUOTE 字不定位。"""
        target = norm(quote)
        if len(target) < MIN_QUOTE:
            return None
        idx = self.full.find(target)
        if idx < 0:
            return None
        start = bisect.bisect_right(self.offsets, idx) - 1
        end = bisect.bisect_right(self.offsets, idx + len(target) - 1) - 1
        return (start, end)


def _match_scene(scenes, line_text):
    """清单 dialogue[].line → 场景：归一化相等优先，互包含次之（口径同保真门）。"""
    target = norm(line_text)
    if not target:
        return None
    for sc in scenes:
        for dline in sc["dialogues"]:
            if norm(dline) == target:
                return sc["scene_no"]
    for sc in scenes:
        for dline in sc["dialogues"]:
            dnorm = norm(dline)
            if dnorm and len(dnorm) >= MIN_QUOTE and (dnorm in target or target in dnorm):
                return sc["scene_no"]
    return None


def build_source_map(source_text, script_text, fidelity_manifest=None):
    """映射主入口：原文正文 + 剧本正稿 + 可选保真清单 → 结构化映射 dict。

    返回（schema_version=1）：
      paragraphs_count          段落数（split_paragraphs 口径）
      manifest_found/filled     保真清单是否存在 / 是否有可核对的真出处
      scenes[]                  scene_no/scene_name + mapped/para_start/para_end/anchors[]
      mapped_scenes             已映射场景数
      stats                     逐类丢弃计数（对账可见，不静默吞）
    """
    paragraphs = split_paragraphs(source_text)
    para_index = _ParaIndex(paragraphs)
    scenes = parse_script_scenes(script_text)

    manifest = fidelity_manifest if isinstance(fidelity_manifest, dict) else None
    manifest_found = manifest is not None

    stats = {
        "skipped_quotes": 0,       # quote 存在但原文里逐字找不到（转述/改写/源错）
        "unbound_dialogue": 0,     # 定位到了但绑不回任何场景台词行
        "unbound_facts": 0,        # 事实 quote 与所有已映射场景区间无重叠
        "short_quotes": 0,         # 归一化后不足 MIN_QUOTE，无法可靠定位
    }

    scene_entries = [{
        "scene_no": sc["scene_no"],
        "scene_name": sc["scene_name"],
        "mapped": False,
        "para_start": None,
        "para_end": None,
        "anchors": [],
    } for sc in scenes]
    by_no = {e["scene_no"]: e for e in scene_entries}

    def add_anchor(scene_no, span, kind, quote, speaker=""):
        para_start, para_end = span
        entry = by_no[scene_no]
        entry["anchors"].append({
            "para": para_start,
            "para_end": para_end,
            "kind": kind,
            "quote": quote[:_ANCHOR_QUOTE_MAX],
            "speaker": speaker,
        })
        entry["mapped"] = True
        if entry["para_start"] is None or para_start < entry["para_start"]:
            entry["para_start"] = para_start
        if entry["para_end"] is None or para_end > entry["para_end"]:
            entry["para_end"] = para_end

    manifest_filled = False
    if manifest is not None:
        # ── 一级锚点：清单台词出处（quote 逐字核对过的结论直接复用）──
        for item in manifest.get("dialogue") or []:
            if not isinstance(item, dict):
                continue
            quote = _clean_quote(item.get("source_quote"))
            if quote is None:
                continue
            manifest_filled = True
            span = para_index.locate(quote)
            if span is None:
                if len(norm(quote)) < MIN_QUOTE:
                    stats["short_quotes"] += 1
                else:
                    stats["skipped_quotes"] += 1
                continue
            scene_no = _match_scene(scenes, item.get("line"))
            if scene_no is None:
                stats["unbound_dialogue"] += 1
                continue
            add_anchor(scene_no, span, "fidelity_dialogue", quote,
                       speaker=str(item.get("speaker") or ""))

        # ── 一级锚点：事实出处（只绑与已映射场景区间有重叠的，无重叠丢弃）──
        for item in manifest.get("facts") or []:
            if not isinstance(item, dict):
                continue
            quote = _clean_quote(item.get("source_quote"))
            if quote is None:
                continue
            manifest_filled = True
            span = para_index.locate(quote)
            if span is None:
                if len(norm(quote)) < MIN_QUOTE:
                    stats["short_quotes"] += 1
                else:
                    stats["skipped_quotes"] += 1
                continue
            owner = None
            for entry in scene_entries:
                if entry["para_start"] is None:
                    continue
                if span[0] <= entry["para_end"] and entry["para_start"] <= span[1]:
                    owner = entry["scene_no"]
                    break
            if owner is None:
                stats["unbound_facts"] += 1
                continue
            add_anchor(owner, span, "fidelity_fact", quote)

    # ── 二级锚点：只给零锚点场景兜底，台词行逐字命中原文 ──
    for sc in scenes:
        entry = by_no[sc["scene_no"]]
        if entry["mapped"]:
            continue
        for dline in sc["dialogues"]:
            if not dline:
                continue
            span = para_index.locate(dline)
            if span is not None:
                add_anchor(sc["scene_no"], span, "verbatim_line", dline)
                break

    for entry in scene_entries:
        entry["anchors"].sort(key=lambda a: a["para"])

    return {
        "schema_version": SCHEMA_VERSION,
        "paragraphs_count": len(paragraphs),
        "manifest_found": manifest_found,
        "manifest_filled": manifest_filled,
        "scenes": scene_entries,
        "mapped_scenes": sum(1 for e in scene_entries if e["mapped"]),
        "total_scenes": len(scene_entries),
        "stats": stats,
    }
