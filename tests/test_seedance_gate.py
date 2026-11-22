# -*- coding: utf-8 -*-
"""test_seedance_gate.py — Seedance 机检接线行为（C-SD-WIRE@1）。

判定口径：
- `compile_model` 在 seedance20 档落盘 `.seedance.md` 后跑 `check_seedance.seedance_issues`，
  issues 逐条经 `_from_issue("seedance", ...)` 追加进 diags，`lock.seedance_gate` 记计数；
  机检 FAIL / 异常都不反拦编译（H3 是唯一真源，Seedance 稿是衍生交付物）。
- `lock_status` 的 stale 判定不读 `seedance_gate`——改这个键不制造假 stale。
- 段级接口 payload 新增 `seedance_issues`（消息文本，level 拼前缀）；非 2.0 档为空列表。

adapt / seedance_issues 打桩：本文件只测接线行为，适配器与机检本身的判据由
test_build_seedance / test_check_seedance 覆盖。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_seedance  # noqa: E402
import check_seedance  # noqa: E402
import drama_core as core  # noqa: E402
import shot_contract  # noqa: E402
import studio_server  # noqa: E402
import video_model  # noqa: E402
import pytest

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

# fake adapt 的产物：接线测试只关心「落盘成功 → 机检拿到这份文本」，
# 协议字面结构本身由 test_build_seedance 断言。
SEEDANCE_TEXT = (
    "# 第 1 集 · Seedance 2.0 提示词（由 H3 编译稿确定性适配）\n"
    "\n"
    "## 段 1 · 8s\n"
    "\n"
    "### 参考图\n"
    "@图片1 = 叶飞（青衫少年）\n"
    "\n"
    "### 提示词\n"
    "电影写实风格。\n"
    "镜头1：他抬起左手，{你好。}\n"
    "\n"
    "【约束】\n"
    "1. 全程无字幕、无文字叠加、无水印\n"
    "\n"
    "---\n"
)

# 段级接口解析的最小 H3 稿：`## 段` 头 + [Shot N] 行（对话在镜体内，机检对账用）
H3_PROMPT = (
    "# 第 1 集 H3 编译稿\n"
    "\n"
    "## 段 1 · 8s\n"
    "\n"
    "[subject_definitions]\n"
    "Image 1 = CHR-001（叶飞）: 青衫少年。\n"
    "\n"
    "[summary]\n"
    "叶飞抬手拦人。\n"
    "\n"
    "[Shot 1] 中景 固定\n"
    "- Action: he lifts his left hand\n"
    "<Subject 1>叶飞 says:<d>[Chinese] 你好。</d>\n"
    "\n"
    "[overall_soundscape]\n"
    "wind\n"
)

SEEDANCE_20_TEXT = (
    "# 第 1 集 · Seedance 2.0 提示词（由 H3 编译稿确定性适配）\n"
    "\n"
    "## 段 1 · 8s\n"
    "\n"
    "### 提示词\n"
    "镜头1：他抬起左手，{你好。}\n"
    "\n"
    "【约束】\n"
    "1. 全程无字幕、无文字叠加、无水印\n"
    "\n"
    "---\n"
)

SEEDANCE_25_TEXT = (
    "# 第 1 集 · Seedance 2.5 提示词\n"
    "\n"
    "## 段 1 [00:00-00:08]\n"
    "\n"
    "### 提示词\n"
    "Shot 1 [00:00-00:08] he lifts his left hand\n"
    "\n"
    "---\n"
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
    monkeypatch.setattr(core.build_h3, "collect_shots", lambda *args: (list(shots), "大厅", ""))
    monkeypatch.setattr(core.build_h3, "parse_wiring", lambda *args: ({"人物": "CHR-001"}, ["CHR-001"]))
    monkeypatch.setattr(core, "preflight", lambda *args, **kwargs: [])


def compile_gated(tmp_path, monkeypatch, model_value, issues_result=None, issues_error=None):
    """gate+quality 全开编译一集：adapt / 机检打桩。

    → (ok, diags, target, lock dict, 机检调用记录)。
    """
    video_model.write_video_model(str(tmp_path), model_value)
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    model["_context"]["segments"][0]["shots"][0]["dialogue"] = [
        {"speaker": "CHR-001", "tone": "平", "line": "  你好。 "}]
    save_model(tmp_path, model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: (PLACEHOLDER_TEXT, [], ""))
    monkeypatch.setattr(core, "compilation_input_diags", lambda *a, **k: [])
    monkeypatch.setattr(core, "_expected_dialogue", lambda *a, **k: [])
    monkeypatch.setattr(core, "check_text_integrity", lambda *a, **k: [])
    monkeypatch.setattr(core, "compile_h3_issues", lambda *a, **k: [])
    monkeypatch.setattr(core, "asset_lock_diags", lambda *a, **k: ([], ""))
    monkeypatch.setattr(core, "quality_gate_diags", lambda *a, **k: [])
    monkeypatch.setattr(core.build_seedance, "adapt", lambda *a, **k: (SEEDANCE_TEXT, ""))

    calls = []

    def fake_issues(text, dialogues=None, video_model_value="seedance20"):
        calls.append({"text": text, "dialogues": list(dialogues or []),
                      "model": video_model_value})
        if issues_error is not None:
            raise issues_error
        return list(issues_result or [])

    monkeypatch.setattr(core.check_seedance, "seedance_issues", fake_issues)
    ok, diags, target = core.compile_model(str(tmp_path), 1, model)
    lock_path = Path(tmp_path) / "model" / "ep-001.lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    return ok, diags, target, lock, calls


def _studio_project(tmp_path):
    prompts = tmp_path / "prompts"
    prompts.mkdir(exist_ok=True)
    (prompts / "ep-001.md").write_text(H3_PROMPT, encoding="utf-8")
    (tmp_path / "drama_meta.json").write_text(
        json.dumps({"aspect_ratio": "9:16"}), encoding="utf-8")


# ───────────────────────── drama_core.compile_model 接线 ─────────────────────────


def test_seedance20_compile_runs_check_into_diags_and_lock(tmp_path, monkeypatch):
    ok, diags, target, lock, calls = compile_gated(
        tmp_path, monkeypatch, S20,
        issues_result=[("FAIL", "正文残留 H3 标记 <d>"),
                       ("WARN", "提示词 520 字超出官方建议 500")])
    assert ok and target, diags
    # 机检输入：落盘稿 + 按镜序去空白台词 + 2.0 档
    assert len(calls) == 1
    assert calls[0]["model"] == "seedance20"
    assert calls[0]["text"] == SEEDANCE_TEXT
    assert calls[0]["dialogues"] == ["你好。"]
    # issues 逐条进 diags（gate=seedance，level 原样保留）
    seeded = [d for d in diags if d["gate"] == "seedance"]
    assert [(d["level"], d["message"]) for d in seeded] == [
        ("FAIL", "正文残留 H3 标记 <d>"), ("WARN", "提示词 520 字超出官方建议 500")]
    assert all(d["location"]["episode"] == 1 for d in seeded)
    # FAIL 也不反拦编译：H3 是唯一真源，Seedance 稿永不反拦
    assert not [d for d in diags if d["level"] == "FAIL"]
    # lock 计数与落盘证据
    assert lock["seedance_gate"] == {"FAIL": 1, "WARN": 1}
    assert lock["seedance_file"] and lock["seedance_sha256"]


def test_seedance_check_crash_degrades_to_warn(tmp_path, monkeypatch):
    ok, diags, _target, lock, _calls = compile_gated(
        tmp_path, monkeypatch, S20, issues_error=RuntimeError("boom"))
    assert ok, diags
    degraded = [d for d in diags if d["gate"] == "seedance"]
    assert len(degraded) == 1
    assert degraded[0]["level"] == "WARN"
    assert degraded[0]["message"] == "机检未执行：boom"
    assert degraded[0]["code"] == "seedance.check"
    # 降级不影响落盘与 lock 计数
    assert lock["seedance_file"] and lock["seedance_sha256"]
    assert lock["seedance_gate"] == {"FAIL": 0, "WARN": 0}


def test_seedance25_keeps_zero_gate_and_skips_check(tmp_path, monkeypatch):
    ok, diags, _target, lock, calls = compile_gated(tmp_path, monkeypatch, S25)
    assert ok, diags
    assert calls == [], "2.5 档不跑 2.0 机检"
    assert lock["seedance_gate"] == {"FAIL": 0, "WARN": 0}
    assert lock["seedance_file"], "2.5 档适配稿照常落盘（存量行为冻结）"
    assert not [d for d in diags if d["gate"] == "seedance"]


def test_lock_status_ignores_seedance_gate(tmp_path, monkeypatch):
    ok, _diags, _target, _lock, _calls = compile_gated(tmp_path, monkeypatch, S20)
    assert ok
    assert core.lock_status(str(tmp_path), 1)[0] == "ok"
    # seedance_gate 是提醒计数，不是 stale 判据：改它不制造假过期
    lock_file = Path(tmp_path) / "model" / "ep-001.lock.json"
    raw = json.loads(lock_file.read_text(encoding="utf-8"))
    raw["seedance_gate"] = {"FAIL": 99, "WARN": 99}
    lock_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    state, note = core.lock_status(str(tmp_path), 1)
    assert state == "ok", note


# ───────────────────────── drama_core._model_dialogues ─────────────────────────


def test_model_dialogues_follow_shot_order():
    model = model_for([[source_shot(1), source_shot(2)], [source_shot(3)]])
    model["_context"]["segments"][0]["shots"][0]["dialogue"] = [
        {"speaker": "CHR-001", "tone": "平", "line": "  你好。 "}]
    model["_context"]["segments"][0]["shots"][1]["dialogue"] = [
        {"speaker": "CHR-001", "tone": "平", "line": "   "},
        {"speaker": "CHR-001", "tone": "怒", "line": "站住！"}]
    model["_context"]["segments"][1]["shots"][0]["dialogue"] = [
        {"speaker": "CHR-001", "tone": "平", "line": "走。"}]
    # 按镜序拼接、去空白、纯空白行滤除
    assert core._model_dialogues(model) == ["你好。", "站住！", "走。"]


def test_model_dialogues_without_context_is_empty():
    assert core._model_dialogues({"shots": {}}) == []
    assert core._model_dialogues(None) == []


# ───────────────────────── studio_server 段级 payload ─────────────────────────


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_payload_carries_seedance_issues(tmp_path, monkeypatch):
    _studio_project(tmp_path)
    monkeypatch.setattr(studio_server.video_model_rules, "read_video_model",
                        lambda project_dir: "seedance20")
    monkeypatch.setattr(build_seedance, "adapt", lambda *a, **k: (SEEDANCE_20_TEXT, ""))
    calls = []

    def fake_issues(text, dialogues=None, video_model_value="seedance20"):
        calls.append({"text": text, "dialogues": list(dialogues or []),
                      "model": video_model_value})
        return [("WARN", "引用未声明的 @图片2")]

    monkeypatch.setattr(check_seedance, "seedance_issues", fake_issues)

    segments = studio_server.get_h3_segments_for_episode(str(tmp_path), 1)
    assert len(segments) == 1
    seg = segments[0]
    assert seg["seedance_prompt"].startswith("镜头1：")
    # 消息文本 + level 前缀
    assert seg["seedance_issues"] == ["WARN: 引用未声明的 @图片2"]
    assert calls and calls[0]["model"] == "seedance20"
    # dialogues 来自段内镜体对话（去空白）
    assert calls[0]["dialogues"] == ["你好。"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_payload_has_empty_issues_for_other_models(tmp_path, monkeypatch):
    _studio_project(tmp_path)
    monkeypatch.setattr(studio_server.video_model_rules, "read_video_model",
                        lambda project_dir: "seedance25")
    calls = []

    def fake_issues(text, dialogues=None, video_model_value="seedance20"):
        calls.append(text)
        return [("FAIL", "不该被调用")]

    monkeypatch.setattr(check_seedance, "seedance_issues", fake_issues)
    monkeypatch.setattr(build_seedance, "adapt", lambda *a, **k: (SEEDANCE_25_TEXT, ""))

    segments = studio_server.get_h3_segments_for_episode(str(tmp_path), 1)
    assert len(segments) == 1
    assert segments[0]["seedance_prompt"], "2.5 档英文稿照常返回"
    assert segments[0]["seedance_issues"] == []
    assert calls == []


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_segment_payload_issues_degrade_to_empty_on_crash(tmp_path, monkeypatch):
    _studio_project(tmp_path)
    monkeypatch.setattr(studio_server.video_model_rules, "read_video_model",
                        lambda project_dir: "seedance20")
    monkeypatch.setattr(build_seedance, "adapt", lambda *a, **k: (SEEDANCE_20_TEXT, ""))
    monkeypatch.setattr(check_seedance, "seedance_issues",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))

    segments = studio_server.get_h3_segments_for_episode(str(tmp_path), 1)
    seg = segments[0]
    # 机检异常只清空 issues，不连带清空已生成的 seedance_prompt
    assert seg["seedance_prompt"].startswith("镜头1：")
    assert seg["seedance_issues"] == []
