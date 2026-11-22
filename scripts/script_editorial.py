# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_script_editorial.py 与 studio_server.py --self-test 覆盖
"""出处台账层（B4 双层交付的第二层）。

剧本生成拆成两次调用：第一阶段只写「净稿」（标题/梗概/意图/场次/节拍/钩子，
没有任何出处键），第二阶段对着已写定的净稿补「出处台账」（source_map/characters/
adaptation_log/关系与道具台账/逐拍回指）。拆层的动机是实测事故：单阶段让模型
同时写戏和写证据时，输出预算被台账吃掉，正文反而缩水（9051 个 completion token
只换来 1075 字正文）。净稿阶段的全部篇幅留给戏；台账阶段剧本只读、不改一个字。

本模块只做纯数据变换与消息拼装，不 import studio_server（避免循环依赖）：
- strip_editorial：把模型 stray 带回的台账键/出处键剥掉，保住「净稿无出处」不变量；
- merge_editorial：把台账合回净稿，逐场逐拍写入 source_refs，产出 v2 剧本；
- annotation_messages / annotation_repair_messages：台账阶段的 system+user 与修复追加。
"""

import copy
import json
from typing import Any, Dict, List

import prompt_rules

STAGE = "script_editorial"
REPAIR_MAX_ROUNDS = 2
# 修复提示把**全部**诊断错误交回模型，不再只截前 5 条：出处类错误常常一次
# 冒出十几条，截掉一半模型就以为只改前几条，下一轮又被剩下的判死。20 条是
# 提示词体积上限，超出部分明确报数量，不静默丢弃。
REPAIR_MAX_ISSUES = 20
# 结构化缺口清单最多列 12 行（逐拍缺口在整份台账失效时可达几十条），
# 其余只报数量，避免修复提示比台账本身还长。
REPAIR_MAX_GAPS = 12

# 台账键：净稿里一律不该出现；merge 时从台账层拷回。
EDITORIAL_KEYS = ("source_map", "characters", "adaptation_log",
                  "relationship_deltas", "props_threads", "open_questions")
# v2 语义里「没有内容时填 []」的三个台账：台账层漏给时按 [] 归一，不算错误。
OPTIONAL_LIST_KEYS = ("relationship_deltas", "props_threads", "open_questions")


def _strip_beat_refs(beat: Any) -> None:
    if isinstance(beat, dict):
        beat.pop("source_refs", None)


def strip_editorial(draft: Any) -> Any:
    """剥掉台账键与逐拍 source_refs（深拷贝，不改入参）。

    净稿阶段的模型偶尔会 stray 带回 source_map/characters/schema_version 或给节拍
    挂 source_refs：带着它们进完整性复检会激活出处硬门（_source_ref_issues），
    净稿节拍没有合法回指就会被判死——所以在每次净稿调用后统一剥掉。
    兼容续写片段的顶层 beats 形状（{beats:[{scene_index,...}], hook:{...}}）。
    """
    if not isinstance(draft, dict):
        return draft
    clean = copy.deepcopy(draft)
    for key in EDITORIAL_KEYS:
        clean.pop(key, None)
    clean.pop("schema_version", None)
    scenes = clean.get("scenes")
    if isinstance(scenes, list):
        for scene in scenes:
            if not isinstance(scene, dict):
                continue
            scene.pop("source_refs", None)
            beats = scene.get("beats")
            if isinstance(beats, list):
                for beat in beats:
                    _strip_beat_refs(beat)
    # 续写片段的顶层 beats（还没有并进 scenes 时）。
    top_beats = clean.get("beats")
    if isinstance(top_beats, list):
        for beat in top_beats:
            _strip_beat_refs(beat)
    hook = clean.get("hook")
    if isinstance(hook, dict):
        hook.pop("source_refs", None)
    return clean


def _index_1based(raw: Any, count: int) -> int:
    """1 起序号 → 0 起下标；越界/非整数返回 -1（由调用方跳过，诊断兜底）。"""
    if isinstance(raw, bool) or not isinstance(raw, int):
        return -1
    if not 1 <= raw <= count:
        return -1
    return raw - 1


def _refs_list(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    return [str(ref) for ref in raw if str(ref or "").strip()]


def _source_ids(annotation: Dict[str, Any]) -> List[str]:
    """source_map 里真实存在的 id（去重、保序）。没有合法 id 时不许凭空回填。"""
    ids: List[str] = []
    rows = annotation.get("source_map") if isinstance(annotation, dict) else None
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            sid = str(row.get("id") or "").strip()
            if sid and sid not in ids:
                ids.append(sid)
    return ids


def _valid_refs(raw: Any, valid_ids: List[str]) -> List[str]:
    """只保留能回指 source_map 的 id；非法 id / 空值一律剔除，去重保序。"""
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for ref in raw:
        sid = str(ref or "").strip()
        if sid and sid in valid_ids and sid not in out:
            out.append(sid)
    return out


def _scene_ordinal(raw: Any, count: int) -> int:
    """1 起序号原样返回；bool / 非整数 / 越界返回 -1。"""
    if isinstance(raw, bool) or not isinstance(raw, int):
        return -1
    return raw if 1 <= raw <= count else -1


def normalize_editorial_refs(clean_draft: Dict[str, Any],
                             annotation: Dict[str, Any]) -> tuple:
    """确定性补齐台账的**索引缺口**，返回 ``(annotation, fixes)``。

    实测事故（2026-11-12）：净稿 4 场 53 拍（18/13/11/11），模型三次输出的
    ``scene_refs`` 都只覆盖前 17/10/11/11 拍，尾部 4 拍没有 ``source_refs``；
    修复提示只说「第 N 拍的 source_refs 无法回指 source_map」，模型把它理解成
    id 写错，把整份台账**一字不改重出两轮**，白烧约 10k completion tokens 之后
    才把技术错误甩给用户、判「这一轮没跑完」。

    「漏一条索引」是程序对着净稿就能算出来的机械缺口，不该让模型猜，更不该
    花两轮模型调用。本函数用净稿的真实场号/拍号对齐 ``scene_refs``：
    - 缺条目 → 补 1 起序号的条目；
    - 条目里没有合法回指 → 按**该场已声明的出处范围**保守回填。

    边界：只动回指索引，不改 quote、不新增 source_map 条目、不碰剧本正文一个字。
    source_map 自身没有合法 id 时直接原样返回（那是引文层问题，必须交回模型），
    绝不凭空造一个 S1 冒充有出处。每处改动都写进 ``fixes`` 供审核追溯。
    """
    work = copy.deepcopy(annotation) if isinstance(annotation, dict) else {}
    fixes: List[str] = []
    valid_ids = _source_ids(work)
    scenes = clean_draft.get("scenes") if isinstance(clean_draft, dict) else None
    if not valid_ids or not isinstance(scenes, list) or not scenes:
        return work, fixes

    scene_refs = work.get("scene_refs")
    if not isinstance(scene_refs, list):
        scene_refs = []
        work["scene_refs"] = scene_refs
    by_scene = {}
    for entry in scene_refs:
        if not isinstance(entry, dict):
            continue
        no = _scene_ordinal(entry.get("scene"), len(scenes))
        if no > 0 and no not in by_scene:
            by_scene[no] = entry

    for scene_no, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict):
            continue
        entry = by_scene.get(scene_no)
        if entry is None:
            entry = {"scene": scene_no, "source_refs": [], "beats": []}
            scene_refs.append(entry)
            by_scene[scene_no] = entry
            fixes.append("第 %d 场整场缺出处台账，已补建条目" % scene_no)

        beat_rows = scene.get("beats")
        beat_rows = beat_rows if isinstance(beat_rows, list) else []
        beat_refs = entry.get("beats")
        if not isinstance(beat_refs, list):
            beat_refs = []
            entry["beats"] = beat_refs
        # 用原始 beat 值建索引：模型多写的越界条目（如 5 拍给了第 6 条）原样保留，
        # merge_editorial 本来就会跳过，不要因为重建而复制出重复条目。
        by_beat = {}
        for row in beat_refs:
            if not isinstance(row, dict):
                continue
            no = row.get("beat")
            if isinstance(no, int) and not isinstance(no, bool) and no not in by_beat:
                by_beat[no] = row

        beat_valid = []
        for beat_no in range(1, len(beat_rows) + 1):
            row = by_beat.get(beat_no)
            if row is None:
                row = {"beat": beat_no, "source_refs": []}
                beat_refs.append(row)
                by_beat[beat_no] = row
                fixes.append("第 %d 场第 %d 拍缺出处条目，已补建" % (scene_no, beat_no))
            refs = _valid_refs(row.get("source_refs"), valid_ids)
            raw_refs = row.get("source_refs")
            if refs != raw_refs:
                # 必须原地写回：只记日志不落数据的话，strict 诊断下一轮还会
                # 因同一个非法 id 再次判失败，等于自愈没生效。
                row["source_refs"] = list(refs)
            if len(refs) != (len(raw_refs) if isinstance(raw_refs, list) else 0):
                fixes.append("第 %d 场第 %d 拍有无效 id（回指不到 source_map），已剔除"
                             % (scene_no, beat_no))
            if refs:
                beat_valid.append(refs)

        scene_ids = _valid_refs(entry.get("source_refs"), valid_ids)
        if not scene_ids:
            # 场级范围缺失：用本场节拍已经声明过的合法回指兜底，仍没有才退回第一条引文。
            for refs in beat_valid:
                for sid in refs:
                    if sid not in scene_ids:
                        scene_ids.append(sid)
            if not scene_ids:
                scene_ids = [valid_ids[0]]
            entry["source_refs"] = list(scene_ids)
            fixes.append("第 %d 场缺场级出处范围，已按本场节拍回指归并" % scene_no)
        elif len(scene_ids) != len(entry.get("source_refs") or []):
            entry["source_refs"] = list(scene_ids)
            fixes.append("第 %d 场场级出处有无效 id，已剔除" % scene_no)

        # 逐拍缺口按「本场已声明的出处范围」回填：宁可范围宽一点，也不编造精确引文。
        # 每条都留痕，审核者知道哪几拍是自动补的、需要人工复核到具体句子。
        for beat_no in range(1, len(beat_rows) + 1):
            row = by_beat[beat_no]
            if not _valid_refs(row.get("source_refs"), valid_ids):
                row["source_refs"] = list(scene_ids)
                fixes.append("第 %d 场第 %d 拍缺出处回指，已按本场出处范围回填 %d 条（建议复核到具体句子）"
                             % (scene_no, beat_no, len(scene_ids)))

    characters = work.get("characters")
    if isinstance(characters, list):
        for index, char in enumerate(characters, 1):
            if not isinstance(char, dict):
                continue
            raw_refs = char.get("source_refs")
            refs = _valid_refs(raw_refs, valid_ids)
            if not refs:
                # 缺字段和「填了但无效」都是可确定性补齐的索引缺口。
                char["source_refs"] = [valid_ids[0]]
                fixes.append("characters 第 %d 项缺出处回指，已按首条引文回填" % index)
            elif refs != raw_refs:
                char["source_refs"] = refs
                fixes.append("characters 第 %d 项出处有无效 id，已剔除" % index)

    hook_refs = _valid_refs(work.get("hook_source_refs"), valid_ids)
    if not hook_refs:
        work["hook_source_refs"] = [valid_ids[-1]]
        fixes.append("hook_source_refs 缺出处回指，已按末条引文回填")
    elif hook_refs != work.get("hook_source_refs"):
        work["hook_source_refs"] = hook_refs
        fixes.append("hook_source_refs 有无效 id，已剔除")
    return work, fixes


def editorial_gaps(draft: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从合并稿提取**可执行**的出处缺口清单（给修复提示，不面向用户）。

    与 diagnostics 的中文错误互补：错误说「哪里不通过」，这里直接给出
    「在哪一场/哪一拍、补成什么」，模型不用再猜「无法回指」到底是漏条目
    还是 id 写错。
    """
    gaps: List[Dict[str, Any]] = []
    if not isinstance(draft, dict):
        return gaps
    valid_ids = _source_ids(draft)
    scenes = draft.get("scenes")
    if not isinstance(scenes, list):
        return gaps
    for scene_no, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict):
            continue
        scene_refs = _valid_refs(scene.get("source_refs"), valid_ids)
        if not scene_refs:
            gaps.append({"kind": "scene", "scene": scene_no,
                         "suggested": valid_ids[:1]})
        beats = scene.get("beats")
        if not isinstance(beats, list):
            continue
        for beat_no, beat in enumerate(beats, 1):
            if not isinstance(beat, dict):
                continue
            refs = _valid_refs(beat.get("source_refs"), valid_ids)
            if not refs:
                gaps.append({"kind": "beat", "scene": scene_no, "beat": beat_no,
                             "suggested": scene_refs or valid_ids[:1]})
    characters = draft.get("characters")
    if isinstance(characters, list):
        for index, char in enumerate(characters, 1):
            if isinstance(char, dict) and not _valid_refs(char.get("source_refs"), valid_ids):
                gaps.append({"kind": "character", "index": index,
                             "suggested": valid_ids[:1]})
    hook = draft.get("hook")
    if isinstance(hook, dict) and not _valid_refs(hook.get("source_refs"), valid_ids):
        gaps.append({"kind": "hook", "suggested": valid_ids[-1:]})
    return gaps


def merge_editorial(clean_draft: Dict[str, Any], annotation: Dict[str, Any]) -> Dict[str, Any]:
    """把出处台账合回净稿，返回 schema_version=2 的完整剧本（深拷贝）。

    剧本层（title/summary/episode_intent/scenes 正文/hook 的 type/trigger/question）
    原样保留——台账层无权改戏。台账键从 annotation 拷入；三个可选台账缺省按 []。
    scene_refs 按 1 起场号/拍号把 source_refs 写到对应场与节拍上；越界条目跳过，
    留下的缺口由 strict 诊断报「缺少 source_refs/无法回指」进修复轮，不静默通过。
    """
    merged = copy.deepcopy(clean_draft)
    annotation = annotation if isinstance(annotation, dict) else {}
    merged["schema_version"] = 2
    for key in EDITORIAL_KEYS:
        if key in annotation:
            merged[key] = copy.deepcopy(annotation[key])
        elif key in OPTIONAL_LIST_KEYS:
            merged[key] = []
    scenes = merged.get("scenes")
    scene_refs = annotation.get("scene_refs")
    if isinstance(scenes, list) and isinstance(scene_refs, list):
        for entry in scene_refs:
            if not isinstance(entry, dict):
                continue
            scene_idx = _index_1based(entry.get("scene"), len(scenes))
            if scene_idx < 0:
                continue
            scene = scenes[scene_idx]
            if not isinstance(scene, dict):
                continue
            refs = _refs_list(entry.get("source_refs"))
            if refs:
                scene["source_refs"] = refs
            beats = scene.get("beats")
            beat_refs = entry.get("beats")
            if isinstance(beats, list) and isinstance(beat_refs, list):
                for beat_entry in beat_refs:
                    if not isinstance(beat_entry, dict):
                        continue
                    beat_idx = _index_1based(beat_entry.get("beat"), len(beats))
                    if beat_idx < 0 or not isinstance(beats[beat_idx], dict):
                        continue
                    refs = _refs_list(beat_entry.get("source_refs"))
                    if refs:
                        beats[beat_idx]["source_refs"] = refs
    hook = merged.get("hook")
    hook_refs = _refs_list(annotation.get("hook_source_refs"))
    if isinstance(hook, dict) and hook_refs:
        hook["source_refs"] = hook_refs
    return merged


def annotation_messages(*, name: str, ep: int, clean_draft: Dict[str, Any],
                        source_text: str) -> List[Dict[str, str]]:
    """台账阶段的 system + user：净稿全文（只读）+ 本集完整原文。"""
    user_prompt = (
        "剧目名称：《%s》\n当前集号：第 %d 集\n\n"
        "【剧本正文（只读，不得改一个字；scene/beat 序号按下面的顺序从 1 起数）】\n%s\n\n"
        "【本集原著证据（source_map 的 quote 只能从这里逐字摘取）】\n%s" % (
            name, int(ep),
            json.dumps(clean_draft, ensure_ascii=False, indent=2),
            source_text))
    return [
        {"role": "system",
         "content": prompt_rules.episode_script_editorial_system_prompt()},
        {"role": "user", "content": user_prompt},
    ]


def annotation_repair_messages(messages: List[Dict[str, str]],
                               clean_draft: Dict[str, Any],
                               annotation: Dict[str, Any],
                               issues: List[Any],
                               gaps: Any = None,
                               stagnant: bool = False) -> List[Dict[str, str]]:
    """台账修复：在原 messages 后追加当前台账 + 全部错误 + 可执行缺口清单。

    完整原文已经在 messages 的 user 消息里，修复提示不再重复贴原文——
    引文错误只点名哪条 quote 不在原文中，模型回看证据逐字重摘。

    2026-11-12：原来只说「第 N 拍的 source_refs 无法回指 source_map」，模型
    把整份台账原样重出两轮、一字未改。现在除了把**全部** issue 交回去，还把
    `editorial_gaps()` 算出的「第几场第几拍、补成什么」逐条列成可照抄的 JSON
    片段；`stagnant=True` 时明确点破「上一版和再上一版完全一样」，逼模型真的改。
    """
    base = [dict(message) if isinstance(message, dict) else message
            for message in messages or []]
    try:
        annotation_json = json.dumps(annotation, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        annotation_json = "{}"
    lines = [
        "你上一版出处台账没有通过校验。剧本正文仍然只读、不得改一个字；"
        "只修正下面列出的台账问题，其余台账内容逐字保留；输出完整的台账 JSON，不要解释。",
        "",
        "【剧本正文（只读，序号据此核对）】",
        json.dumps(clean_draft, ensure_ascii=False, separators=(",", ":")),
        "",
        "【上一版出处台账 JSON】",
        annotation_json,
        "",
        "【校验器发现的问题（全部）】",
    ]
    issue_rows = list(issues or [])
    for index, issue in enumerate(issue_rows[:REPAIR_MAX_ISSUES], 1):
        lines.append("%d. %s" % (index, str(issue)))
    if len(issue_rows) > REPAIR_MAX_ISSUES:
        lines.append("（还有 %d 条同类问题未逐条列出，请按同一规则一并修完）"
                     % (len(issue_rows) - REPAIR_MAX_ISSUES))

    gap_rows = [row for row in (gaps or []) if isinstance(row, dict)]
    if gap_rows:
        lines.extend([
            "",
            "【必须真实补齐的回指缺口】下面每一条都要在 scene_refs 里有对应条目，"
            "scene / beat 都是从 1 起数的序号；缺一条校验就还会失败。",
        ])
        for row in gap_rows[:REPAIR_MAX_GAPS]:
            suggested = _refs_list(row.get("suggested"))
            if not suggested:
                continue
            if row.get("kind") == "beat":
                lines.append('第 %s 场补 beats 条目：{"beat": %s, "source_refs": %s}'
                             % (row.get("scene"), row.get("beat"),
                                json.dumps(suggested, ensure_ascii=False)))
            elif row.get("kind") == "scene":
                lines.append('第 %s 场补场级 source_refs：%s'
                             % (row.get("scene"), json.dumps(suggested, ensure_ascii=False)))
            elif row.get("kind") == "character":
                lines.append('characters 第 %s 项补 source_refs：%s'
                             % (row.get("index"), json.dumps(suggested, ensure_ascii=False)))
            elif row.get("kind") == "hook":
                lines.append('补 hook_source_refs：%s'
                             % json.dumps(suggested, ensure_ascii=False))
        if len(gap_rows) > REPAIR_MAX_GAPS:
            lines.append("（还有 %d 条同类缺口，按同一规则给每一场每一拍补齐）"
                         % (len(gap_rows) - REPAIR_MAX_GAPS))
    if stagnant:
        lines.extend([
            "",
            "【重要】你上一轮返回的台账与更早一版**完全相同**，没有做任何修改，"
            "所以问题原封不动。这一轮必须真实增删/修改上面列出的条目，"
            "原样重出同一份 JSON 等于没改，校验会再次失败。",
        ])
    return base + [{"role": "user", "content": "\n".join(lines)}]