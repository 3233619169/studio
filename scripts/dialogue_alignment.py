# no-self-test：判据由 tests/test_dialogue_alignment.py 覆盖
"""Exact approved-dialogue coverage; never repair creative text or scene content.

Offsets are half-open Python Unicode character offsets, not bytes or UTF-16 units.
The input episode must come from check_script.parse_episodes. The caller may
normalize speaker/lip annotations first; dialogue text is compared verbatim.
"""

import hashlib
import json
import re

import check_script
import drama_format


ERROR_PREFIX = "分镜改动了剧本对白"


def _scene_key(value):
    text = " ".join(str(value or "").replace("\u3000", " ").split())
    return re.sub(r"\s*·\s*", " · ", text).strip()


def _source_layout(source):
    sources, scenes, occurrences = [], [], {}
    scene, scene_index, scene_run = "", 0, -1
    canonical = iter(source["dialogues"])
    for line in source["lines"]:
        match = check_script.SCENE_RE.match(line)
        if match:
            scene = _scene_key(line[match.end():])
            scene_index += 1
            if not scenes or scenes[-1] != scene:
                scenes.append(scene)
                scene_run += 1
        elif (check_script.SHOT_RE.match(line) or check_script.HOOK_RE.match(line)
              or check_script.ACTION_RE.match(line)):
            continue
        elif check_script.DIALOGUE_RE.match(line):
            # Use the parser's canonical text, including punctuation/whitespace.
            speaker, text, lip = next(canonical)
            key = (scene, speaker, lip, text)
            occurrence = occurrences.get(key, 0) + 1
            occurrences[key] = occurrence
            payload = json.dumps([*key, occurrence], ensure_ascii=False,
                                 separators=(",", ":")).encode("utf-8")
            sources.append({
                "source_id": "dlg_" + hashlib.sha256(payload).hexdigest(),
                "scene": scene,
                "scene_index": scene_index,
                "scene_run": scene_run,
                "speaker": speaker,
                "lip_state": lip,
                "text": text,
                "occurrence": occurrence,
            })
    return sources, scenes


def build_dialogue_sources(source):
    """Return ordered source records for a parsed episode, without mutation.

    IDs hash (normalized scene, speaker, lip state, exact text, duplicate ordinal).
    scene_index/run locate boundaries but are deliberately not part of the ID.
    """
    return _source_layout(source)[0]


def _issue(shot_no, line_no, source, offset, detail, expected, got):
    source_id = source["source_id"] if source else "<end>"
    return (f"{ERROR_PREFIX}：镜 {shot_no} 第 {line_no} 句，"
            f"source_id={source_id} offset={offset}：{detail}；"
            f"剧本 expected={expected!r}，分镜 got={got!r}")


def _validate_spans(spans, expected, by_id):
    """Accept explicit contiguous subdivisions, but not stale/overlapping refs."""
    if not isinstance(spans, list) or not spans:
        return "source_spans 必须是非空区间数组"
    merged = []
    for span in spans:
        if not isinstance(span, dict):
            return "source_spans 条目必须是对象"
        source_id = span.get("source_id")
        if not isinstance(source_id, str) or source_id not in by_id:
            return "source_spans 引用了未知或过期 source_id"
        start, end = span.get("start"), span.get("end")
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(by_id[source_id]["text"])):
            return "source_spans start/end 必须是有效的 Unicode 字符半开区间"
        if merged and merged[-1]["source_id"] == source_id and merged[-1]["end"] == start:
            merged[-1]["end"] = end
        else:
            merged.append({"source_id": source_id, "start": start, "end": end})
    if merged != expected:
        return "source_spans 与原文覆盖冲突（遗漏、重复、乱序或过期引用）"
    return ""


def align_dialogue_sources(source, plan, *, commit=True):
    """Return fidelity errors, deriving spans only after complete valid coverage.

    On success and commit=True, annotate missing line.source_spans and assign the
    canonical plan.dialogue_sources catalog. Explicit spans/catalogs are checked,
    never silently replaced when invalid. On failure no coverage metadata changes.
    Text, shot order/count/durations, scenes, speakers and marks are never changed.
    """
    sources, source_scenes = _source_layout(source)
    first = sources[0] if sources else None
    shots = plan.get("shots", [])
    if not isinstance(shots, list):
        return [_issue("?", 1, first, 0, "shots 必须是数组", "shots 数组", shots)]
    if not source_scenes:
        no = shots[0].get("no", 1) if shots and isinstance(shots[0], dict) else "?"
        return [_issue(no, 1, first, 0, "剧本缺少场景，不能推测对白归属",
                       "剧本场景", source_scenes)]

    planned_scenes, shot_runs = [], []
    for shot_index, shot in enumerate(shots):
        if not isinstance(shot, dict):
            return [_issue(shot_index + 1, 1, first, 0, "镜头必须是对象", "镜头对象", shot)]
        scene = _scene_key(shot.get("scene"))
        if not scene or scene not in source_scenes:
            return [_issue(shot.get("no", shot_index + 1), 1, first, 0,
                           "场景缺失或未知，不会自动补场景", source_scenes, scene)]
        if not planned_scenes or planned_scenes[-1] != scene:
            planned_scenes.append(scene)
        shot_runs.append(len(planned_scenes) - 1)
    if source_scenes != planned_scenes or "" in source_scenes:
        index = next((i for i, run in enumerate(shot_runs)
                      if run >= len(source_scenes)
                      or planned_scenes[run] != source_scenes[run]), max(0, len(shots) - 1))
        no = shots[index].get("no", index + 1) if shots else "?"
        return [_issue(no, 1, first, 0, "场景名称或顺序不一致，不会补镜头",
                       source_scenes, planned_scenes)]

    if "dialogue_sources" in plan and plan["dialogue_sources"] != sources:
        catalog = plan["dialogue_sources"]
        index = 0
        if isinstance(catalog, list):
            index = next((i for i, item in enumerate(sources)
                          if i >= len(catalog) or catalog[i] != item), len(sources))
        want = sources[index] if index < len(sources) else None
        got = catalog[index] if isinstance(catalog, list) and index < len(catalog) else catalog
        no = shots[0].get("no", 1) if shots else "?"
        return [_issue(no, 1, want, 0, "dialogue_sources 已过期或与剧本冲突", want, got)]

    by_id = {item["source_id"]: item for item in sources}
    cursor, offset = 0, 0
    pending = []
    last_no, last_line_no = "?", 1
    for shot_index, shot in enumerate(shots):
        shot_no = shot.get("no", shot_index + 1)
        last_no, last_line_no = shot_no, 1
        lines = shot.get("lines", [])
        if not isinstance(lines, list):
            item = sources[cursor] if cursor < len(sources) else None
            return [_issue(shot_no, 1, item, offset, "lines 必须是数组", "对白数组", lines)]
        for line_no, line in enumerate(lines, 1):
            item = sources[cursor] if cursor < len(sources) else None
            if not isinstance(line, dict) or not isinstance(line.get("text"), str) or not line["text"]:
                return [_issue(shot_no, line_no, item, offset, "对白必须包含非空文本",
                               item["text"][offset:] if item else "<end>", line)]
            text = line["text"]
            speaker = str(line.get("speaker") or "").strip()
            marks = " ".join(str(line.get(key) or "") for key in ("mark", "tone"))
            lip = drama_format.lip_state(speaker, marks)
            # Silent visual cutaways do not advance or interrupt source coverage.
            start_item, start_offset = item, offset
            scene_index = item["scene_index"] if item else None
            pos, spans = 0, []
            while pos < len(text):
                if cursor >= len(sources):
                    end_item = sources[-1] if sources else None
                    return [_issue(shot_no, line_no, end_item,
                                   len(end_item["text"]) if end_item else 0,
                                   "多出剧本没有的对白", "<end>", text[pos:])]
                item = sources[cursor]
                if (not item["scene"] or item["scene"] != _scene_key(shot.get("scene"))
                        or item["scene_run"] != shot_runs[shot_index]
                        or item["scene_index"] != scene_index):
                    return [_issue(shot_no, line_no, item, offset, "对白不得跨场景或调换顺序",
                                   (item["scene"], item["scene_index"], item["scene_run"]),
                                   (shot.get("scene"), scene_index, shot_runs[shot_index]))]
                if (speaker, lip) != (item["speaker"], item["lip_state"]):
                    return [_issue(shot_no, line_no, item, offset, "说话人或口型不一致",
                                   (item["speaker"], item["lip_state"]), (speaker, lip))]
                count = min(len(text) - pos, len(item["text"]) - offset)
                want, got = item["text"][offset:offset + count], text[pos:pos + count]
                if want != got:
                    delta = next(i for i, pair in enumerate(zip(want, got)) if pair[0] != pair[1])
                    return [_issue(shot_no, line_no, item, offset + delta,
                                   "文本不一致（不得改写标点或空白）",
                                   item["text"][offset:], text[pos:])]
                spans.append({"source_id": item["source_id"], "start": offset, "end": offset + count})
                pos += count
                offset += count
                if offset == len(item["text"]):
                    cursor += 1
                    offset = 0
            if "source_spans" in line:
                problem = _validate_spans(line["source_spans"], spans, by_id)
                if problem:
                    return [_issue(shot_no, line_no, start_item, start_offset,
                                   problem, spans, line["source_spans"])]
            else:
                pending.append((line, spans))
            last_no, last_line_no = shot_no, line_no

    if cursor < len(sources):
        item = sources[cursor]
        return [_issue(last_no, last_line_no, item, offset,
                       f"少了第 {cursor + 1} 句的原文覆盖",
                       f"{item['speaker']}：{item['text'][offset:]}", "<end>")]
    if commit:
        for line, spans in pending:
            line["source_spans"] = spans
        plan["dialogue_sources"] = sources
    return []
