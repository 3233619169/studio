#!/usr/bin/env python3
# no-self-test：库文件，判据由 test_script_doctor --self-test 覆盖
"""action_repeat.py — 动作拍重复与语料单一检测（纯标准库、纯函数）

契约 C-ACTION-REPORT@1。输入是剧本稿 `draft["scenes"][*]["beats"][*]`，
只统计 `type == "action"` 的节拍。产出四类结果，全部只作提示，不抛错：

1. `window_repeats`：同一场内滑动 3 个动作拍内出现相同动词且相同宾语。
2. `verb_share`：ATTACK_VERBS 命中动词占全部动作拍的比例。
3. `flat_runs`：同一场内同维度（动词 / 宾语）连续 5 拍及以上相同。
4. `budget`：动作拍数与按 2.5 秒/拍估算的时长。
"""

from typing import Any, Dict, List, Optional, Tuple

ATTACK_VERBS = ("劈", "砍", "刺", "挡", "格", "撞", "推", "拽", "绊", "扑",
                "翻", "滚", "跃", "退", "挥", "砸", "扫", "挑", "捅", "斩")

ACTION_BEAT_SECONDS = 2.5
REPEAT_WINDOW = 3
FLAT_RUN_MIN = 5
OBJECT_MAX_CHARS = 4

# 宾语片段在这些字处截断：标点、空白都不属于名词片段。
BREAK_CHARS = frozenset("，。！？、；：,.!?;:\"'“”‘’（）()《》<>【】[]…—～~ \t\r\n")
_VERB_SET = frozenset(ATTACK_VERBS)


def _empty_report() -> Dict[str, Any]:
    return {
        "window_repeats": [],
        "verb_share": {},
        "flat_runs": [],
        "budget": {"action_beats": 0, "estimated_seconds": 0.0},
    }


def _action_beats(scene: Any) -> List[Dict[str, Any]]:
    if not isinstance(scene, dict):
        return []
    beats = scene.get("beats")
    if not isinstance(beats, list):
        return []
    return [beat for beat in beats
            if isinstance(beat, dict) and str(beat.get("type") or "").strip() == "action"]


def _first_verb(text: str) -> Tuple[Optional[str], int]:
    """文本中最先出现的攻击动词及其位置；同位置取 ATTACK_VERBS 声明顺序靠前者。"""
    verb, position = None, -1
    for candidate in ATTACK_VERBS:
        found = text.find(candidate)
        if found < 0:
            continue
        if verb is None or found < position:
            verb, position = candidate, found
    return verb, position


def _object_after(text: str, start: int) -> str:
    """动词后 1~4 字的名词片段，遇标点、空白或另一个攻击动词即截断。"""
    chars: List[str] = []
    index = start
    while index < len(text) and len(chars) < OBJECT_MAX_CHARS:
        char = text[index]
        if char in BREAK_CHARS or char in _VERB_SET:
            break
        chars.append(char)
        index += 1
    return "".join(chars)


def _scene_entries(scene: Any) -> List[Tuple[str, str, str]]:
    entries: List[Tuple[str, str, str]] = []
    for beat in _action_beats(scene):
        text = str(beat.get("text") or "")
        verb, position = _first_verb(text)
        object_part = _object_after(text, position + 1) if verb else ""
        entries.append((verb or "", object_part, text))
    return entries


def _window_repeats(scene_no: int, entries: List[Tuple[str, str, str]]) -> List[Dict[str, Any]]:
    repeats: List[Dict[str, Any]] = []
    for index in range(1, len(entries)):
        verb, object_part, text = entries[index]
        if not verb:
            continue
        for back in range(max(0, index - REPEAT_WINDOW + 1), index):
            prev_verb, prev_object, _ = entries[back]
            if prev_verb == verb and prev_object == object_part:
                repeats.append({"scene": scene_no, "index": index + 1,
                                "verb": verb, "text": text})
                break
    return repeats


def _flat_runs(scene_no: int, entries: List[Tuple[str, str, str]]) -> List[Dict[str, Any]]:
    runs: List[Dict[str, Any]] = []
    for dimension, offset in (("verb", 0), ("object", 1)):
        start = 0
        while start < len(entries):
            value = entries[start][offset]
            end = start + 1
            while end < len(entries) and entries[end][offset] == value:
                end += 1
            if value and end - start >= FLAT_RUN_MIN:
                runs.append({"scene": scene_no, "dimension": dimension,
                             "start": start + 1, "length": end - start})
            start = end
    return runs


def action_repeat_report(draft: Dict[str, Any]) -> Dict[str, Any]:
    """按 C-ACTION-REPORT@1 返回四键报告；非法输入返回空 / 零值结构，不抛错。"""
    report = _empty_report()
    if not isinstance(draft, dict):
        return report
    scenes = draft.get("scenes")
    if not isinstance(scenes, list):
        return report

    action_beats = 0
    verb_counts: Dict[str, int] = {}
    for scene_no, scene in enumerate(scenes, 1):
        entries = _scene_entries(scene)
        action_beats += len(entries)
        for verb, _object_part, _text in entries:
            if verb:
                verb_counts[verb] = verb_counts.get(verb, 0) + 1
        report["window_repeats"].extend(_window_repeats(scene_no, entries))
        report["flat_runs"].extend(_flat_runs(scene_no, entries))

    if verb_counts:
        report["verb_share"] = {
            verb: round(count / float(action_beats), 2)
            for verb, count in verb_counts.items()
        }
    report["budget"] = {
        "action_beats": action_beats,
        "estimated_seconds": float(action_beats * ACTION_BEAT_SECONDS),
    }
    return report