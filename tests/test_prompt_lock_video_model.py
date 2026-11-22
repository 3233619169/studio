# -*- coding: utf-8 -*-
"""test_prompt_lock_video_model.py — 出片模型是编译输入的身份之一（C-PROMPT-MODEL-LOCK@1）。

为什么需要：`video_model` 决定段长/镜数/排段教学，但原先不在 `lock_status` 的判定里，
于是切档后旧产物继续显示「已编译/ok」，用户看到的仍是按上一档排的产物，段长不合规只能
在出片前拦截里才暴露。

判定口径（保守，用户选定）：
- 编译时把 `video_model` 写进 `model/ep-NNN.lock.json`；
- 只有锁里**记过**该字段的产物才比对，不一致 → stale；
- 升级前编译的存量锁没有该字段，一律不追认，避免「谁也没改过却全员 stale」。

`video_model` 刻意不进 `input_hashes`：那份哈希是「源文件是否改过」的账。
"""

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import drama_core as core  # noqa: E402
import shot_contract  # noqa: E402
import video_model  # noqa: E402

S25 = video_model.VIDEO_MODEL_SEEDANCE25
S20 = video_model.VIDEO_MODEL_SEEDANCE20

# 与 test_nonblocking_compile 同口径的最小装配产物（含未填槽，走占位稿路径）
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


def save_model(project, model):
    directory = Path(project) / "model"
    directory.mkdir(exist_ok=True)
    path = directory / "ep-001.json"
    path.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
    return path


def compiler_inputs(monkeypatch, shots):
    monkeypatch.setattr(core.build_h3, "collect_shots", lambda *args: (copy.deepcopy(shots), "大厅", ""))
    monkeypatch.setattr(core.build_h3, "parse_wiring", lambda *args: ({"人物": "CHR-001"}, ["CHR-001"]))
    monkeypatch.setattr(core, "preflight", lambda *args, **kwargs: [])


def compile_once(project, monkeypatch, video_model_value):
    """写 meta → 编译一集 → 返回写出的锁。"""
    video_model.write_video_model(str(project), video_model_value)
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    save_model(project, model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: (PLACEHOLDER_TEXT, [], ""))
    ok, diags, target = core.compile_model(str(project), 1, model, gate=False,
                                           allow_incomplete=True)
    assert ok and target, diags
    lock_path = Path(project) / "model" / "ep-001.lock.json"
    return json.loads(lock_path.read_text(encoding="utf-8")), lock_path


def test_compile_records_video_model_in_lock(tmp_path, monkeypatch):
    lock, _ = compile_once(tmp_path, monkeypatch, S20)
    assert lock["video_model"] == S20


def test_switch_model_turns_old_product_stale(tmp_path, monkeypatch):
    lock, _ = compile_once(tmp_path, monkeypatch, S20)
    assert lock["video_model"] == S20
    assert core.lock_status(str(tmp_path), 1)[0] == "ok"

    # 切到 2.5：段长口径从 4~15 秒换成 12~30 秒，旧产物必须被判过期
    video_model.write_video_model(str(tmp_path), S25)
    state, note = core.lock_status(str(tmp_path), 1)
    assert state == "stale"
    assert "Seedance 2.0" in note and "Seedance 2.5" in note, note
    assert "出片模型" in note

    # 重新编译一次就恢复 ok，且锁记的是新档
    compile_once(tmp_path, monkeypatch, S25)
    state, note = core.lock_status(str(tmp_path), 1)
    assert state == "ok", note


def test_prompt_without_model_is_orphan(tmp_path):
    """提示词在、模型没了：旧产物不能继续冒充当前产物。"""
    prompts = tmp_path / "prompts"
    prompts.mkdir(parents=True, exist_ok=True)
    (prompts / "ep-001.md").write_text("old prompt\n", encoding="utf-8")

    state, note = core.lock_status(str(tmp_path), 1)
    assert state == "orphan"
    assert "分镜模型已失效" in note


def test_legacy_lock_without_video_model_is_not_retroactively_stale(tmp_path, monkeypatch):
    """升级前编译的锁没有该字段：切档也不追认，避免存量项目集体变 stale。"""
    _lock, lock_path = compile_once(tmp_path, monkeypatch, S20)
    raw = json.loads(lock_path.read_text(encoding="utf-8"))
    raw.pop("video_model")
    lock_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    video_model.write_video_model(str(tmp_path), S25)
    state, note = core.lock_status(str(tmp_path), 1)
    assert state == "ok", note


def test_lock_model_is_normalized_before_compare(tmp_path, monkeypatch):
    """锁里存了非精确写法（旧版本 / 手改）时先归一，不制造假 stale。"""
    _lock, lock_path = compile_once(tmp_path, monkeypatch, S20)
    raw = json.loads(lock_path.read_text(encoding="utf-8"))
    raw["video_model"] = "  SEEDANCE-2.0  "   # 归一后仍是默认档
    lock_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    state, note = core.lock_status(str(tmp_path), 1)
    assert state == "ok", note


def test_video_model_stays_out_of_input_hashes(tmp_path, monkeypatch):
    """模型是身份字段，不是源文件账：混进 inputs 会让存量产物无故 stale。"""
    compile_once(tmp_path, monkeypatch, S20)
    hashes = core.input_hashes(str(tmp_path), 1)
    assert all("drama_meta.json" not in key for key in hashes), hashes
