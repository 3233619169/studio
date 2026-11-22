# -*- coding: utf-8 -*-
"""生成动作永不挡人：缺创作内容也要出占位稿，且占位必须肉眼可见。"""

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import drama_core as core
import shot_contract


def source_shot(no, duration=4):
    facts, errors = shot_contract.parse_shot_line(["中景", "固定", "%ss" % duration])
    return {"no": no, "place": "大厅", "scene_head": "大厅", "dur": duration,
            "action": "人物抬起左手。", "lines": [], "facts": facts, "fact_errors": errors}


def context_shot(source):
    facts = source["facts"]
    return {"no": source["no"], "place": source["place"], "scene": source["scene_head"],
            "dur": source["dur"], "size": facts["size_cn"], "angle": facts["angle"] or "平视",
            "move": facts["move"], "script_action": source["action"], "dialogue": []}


def model_for(groups, filled=True):
    shots = [shot for group in groups for shot in group]
    model = {"episode": 1, "segments": [len(group) for group in groups], "allow_dissolve": False,
             "_help": "", "_meta": {}, "shots": {}, "voiceover": {},
             "_context": {"voices": [], "segments": [
                 {"index": i, "shots": [context_shot(shot) for shot in group]}
                 for i, group in enumerate(groups, 1)]}}
    for key in ("summary", "sound", "music"):
        model[key] = {str(i): "%s group %d" % (key, i) if filled else ""
                      for i in range(1, len(groups) + 1)}
    for source in shots:
        value = shot_contract.empty_slots()
        if filled:
            value.update(subject="CHR-001", facing="center", start="raises his left hand",
                         change="closes his fingers", stop="holds his fist at chest height",
                         background="stone walls remain still", end_frame="holds his fist at chest height")
        model["shots"][str(source["no"])] = value
    core._stamp_segment_sources(model)
    return model


def save_model(tmp_path, model):
    directory = tmp_path / "model"
    directory.mkdir(exist_ok=True)
    path = directory / "ep-001.json"
    path.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
    return path


def compiler_inputs(monkeypatch, shots):
    monkeypatch.setattr(core.build_h3, "collect_shots", lambda *args: (copy.deepcopy(shots), "大厅", ""))
    monkeypatch.setattr(core.build_h3, "parse_wiring", lambda *args: ({"人物": "CHR-001"}, ["CHR-001"]))
    monkeypatch.setattr(core, "preflight", lambda *args, **kwargs: [])


PLACEHOLDER_TEXT = (
    "[subject_definitions]\n"
    "> CHR-001（叶飞）：青衫少年。\n\n"
    "[integrated_multimodal_description]\n"
    "[shot 1] 中景 固定\n"
    "- Summary: {{TODO_SUMMARY_1}}\n"
    "- Sound: {{TODO_SOUND_1}}\n"
    "- Music: {{TODO_MUSIC_1}}\n"
    "- Action: he lifts his left hand\n"
)


def test_incomplete_model_still_emits_placeholder_draft(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots], filled=False)
    save_model(tmp_path, model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: (PLACEHOLDER_TEXT, [], ""))

    ok, diags, target = core.compile_model(str(tmp_path), 1, model, gate=False, allow_incomplete=True)
    assert ok and target, diags
    body = Path(target).read_text(encoding="utf-8")
    assert "{{TODO_SUMMARY_1}}" in body          # 占位肉眼可见，没有被通用句糊住
    assert "{{TODO_SOUND_1}}" in body
    assert [d for d in diags if d["level"] == "FAIL"] == []
    assert any(d.get("code") == "h3.model" for d in diags)
    lock = json.loads((tmp_path / "model" / "ep-001.lock.json").read_text(encoding="utf-8"))
    assert lock["complete"] is False


def test_same_input_still_fails_when_strict(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots], filled=False)
    save_model(tmp_path, model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: (PLACEHOLDER_TEXT, [], ""))

    ok, diags, target = core.compile_model(str(tmp_path), 1, copy.deepcopy(model), gate=False)
    assert not ok and not target
    assert diags[0]["code"] == "h3.model"
    assert not (tmp_path / "prompts" / "ep-001.md").exists()


def test_end_frame_is_derived_not_requested():
    shots = [source_shot(1), source_shot(2)]
    model = model_for([[shots[0], shots[1]]], filled=True)
    model["shots"]["2"]["end_frame"] = ""        # 段末镜缺末帧，但有 stop
    assert "shots.2.end_frame" in core.missing_model_fields(model)
    assert "shots.2.end_frame" not in core.missing_creative_fields(model)
    assert core.derive_end_frames(model) == 1
    assert model["shots"]["2"]["end_frame"] == "holds his fist at chest height；stone walls remain still"
    assert "shots.2.end_frame" not in core.missing_model_fields(model)
    assert core.derive_end_frames(model) == 0   # 幂等


def test_end_frame_without_stop_is_still_a_real_gap():
    shots = [source_shot(1), source_shot(2)]
    model = model_for([[shots[0], shots[1]]], filled=True)
    model["shots"]["2"]["end_frame"] = ""
    model["shots"]["2"]["stop"] = ""             # 没有来源就不派生
    assert "shots.2.end_frame" in core.missing_creative_fields(model)
    assert core.derive_end_frames(model) == 0
