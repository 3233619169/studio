import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_script
import dialogue_alignment
import drama_core as core
import segment_contract as contract
import shot_contract


def source_shot(no, duration=4):
    facts, errors = shot_contract.parse_shot_line(["中景", "固定", "%ss" % duration])
    return {"no": no, "place": "大厅", "scene_head": "大厅", "dur": duration,
            "action": "人物抬起左手。", "lines": [], "facts": facts, "fact_errors": errors}


def context_shot(source):
    facts = source["facts"]
    return {"no": source["no"], "place": source["place"], "scene": source["scene_head"],
            "dur": source["dur"], "size": facts["size_cn"], "angle": facts["angle"] or "平视",
            "move": facts["move"], "script_action": source["action"],
            "dialogue": [{"speaker": sp, "tone": tn, "line": text} for sp, tn, text in source["lines"]]}


def model_for(groups, filled=True, proven=True):
    shots = [shot for group in groups for shot in group]
    model = {"episode": 1, "segments": [len(group) for group in groups], "allow_dissolve": False,
             "_help": "", "_meta": {}, "shots": {}, "voiceover": {},
             "_context": {"voices": [], "segments": [
                 {"index": i, "shots": [context_shot(shot) for shot in group]}
                 for i, group in enumerate(groups, 1)]}}
    for key in ("summary", "sound", "music"):
        model[key] = {str(i): "%s group %d" % (key, i) if filled else "" for i in range(1, len(groups) + 1)}
    for source in shots:
        value = shot_contract.empty_slots()
        if filled:
            value.update(subject="CHR-001", facing="center", start="raises his left hand",
                         change="closes his fingers", stop="holds his fist at chest height",
                         background="stone walls remain still", end_frame="holds his fist at chest height")
        model["shots"][str(source["no"])] = value
    if proven:
        core._stamp_segment_sources(model)
    return model


def split(shots, counts):
    result, offset = [], 0
    for count in counts:
        result.append(shots[offset:offset + count])
        offset += count
    return result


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


def test_fingerprint_normalizes_studio_core_and_collected_shapes():
    source = source_shot(1)
    source["lines"] = [("甲", "（心声） （低声）", "别动。")]
    studio = {"no": "1", "dur": "4.0", "scene": "大厅", "size": "中景", "angle": "平视",
              "move": "固定", "action": " 人物抬起左手。\n", "lines": [
                  {"speaker": "甲", "mark": "心声", "tone": "低声", "text": "别动。"}]}
    assert contract.fingerprint([source]) == contract.fingerprint([context_shot(source)])
    assert contract.fingerprint([source]) == contract.fingerprint([studio])
    studio.update(seg=99, id="irrelevant", summary="ignored", start="different creative work")
    assert contract.fingerprint([source]) == contract.fingerprint([studio])


@pytest.mark.parametrize("field,value", [("no", 9), ("dur", 5), ("scene", "院子"), ("size", "近景"),
                                         ("angle", "俯拍"), ("move", "缓推"), ("script_action", "转身。"),
                                         ("dialogue", [{"speaker": "乙", "tone": "心声", "line": "走。"}])])
def test_fingerprint_tracks_each_source_fact(field, value):
    original = context_shot(source_shot(1))
    changed = copy.deepcopy(original)
    changed[field] = value
    assert contract.fingerprint([original]) != contract.fingerprint([changed])


def test_fingerprint_is_ordered_and_context_helper_is_read_only():
    groups = [[source_shot(1), source_shot(2)], [source_shot(3), source_shot(4)]]
    assert contract.fingerprint(groups[0]) != contract.fingerprint(list(reversed(groups[0])))
    model = model_for(groups)
    before = copy.deepcopy(model)
    assert contract.model_segments(model) == model["_context"]["segments"]
    assert model == before
    assert contract.model_segments({}) == []


def test_missing_fields_finds_deleted_maps_keys_shots_and_final_frames(tmp_path):
    model = model_for([[source_shot(1), source_shot(2)], [source_shot(3), source_shot(4)]])
    del model["summary"]["2"]
    del model["sound"]
    del model["music"]["1"]
    del model["shots"]["1"]
    del model["shots"]["2"]["end_frame"]
    del model["shots"]["4"]["stop"]
    model["_context"]["voices"] = [{"key": "7", "speaker": "旁白"}]
    missing = set(core.missing_model_fields(model))
    assert {"summary.2", "sound.1", "sound.2", "music.1", "shots.2.end_frame",
            "shots.4.stop", "voiceover.7"} <= missing
    assert {"shots.1." + key for key in shot_contract.REQUIRED_SLOTS} <= missing
    assert "shots.1" not in missing and "shots.1.end_frame" not in missing


@pytest.mark.parametrize("value", [None, 42, True, [], {}, "", " \n", "{{TODO_SUMMARY_1}}"])
def test_missing_fields_rejects_wrong_text_types_and_placeholders(value):
    model = model_for([[source_shot(1), source_shot(2)]])
    for key in ("summary", "sound", "music"):
        model[key]["1"] = value
    model["shots"]["1"]["start"] = value
    model["shots"]["2"]["end_frame"] = value
    model["voiceover"]["1"] = value
    missing = core.missing_model_fields(model)
    assert {"summary.1", "sound.1", "music.1", "shots.1.start", "shots.2.end_frame", "voiceover.1"} <= set(missing)


def test_regroup_five_to_eight_retains_only_identical_groups_and_archives_text():
    shots = [source_shot(i) for i in range(1, 21)]
    old = model_for(split(shots, [4] * 5))
    fresh = model_for(split(shots, [2] * 6 + [4, 4]), filled=False)
    old["summary"]["99"] = "orphaned user text"
    old["allow_dissolve"] = True
    before = copy.deepcopy(old)
    core._refresh_model(old, fresh)
    assert old["segments"] == [2] * 6 + [4, 4]
    for key in ("summary", "sound", "music"):
        assert [old[key][str(i)] for i in range(1, 7)] == [""] * 6
        assert old[key]["7"] == before[key]["4"]
        assert old[key]["8"] == before[key]["5"]
        assert set(old[key]) == set(map(str, range(1, 9)))
    assert old["allow_dissolve"] is True
    assert old["shots"]["1"] == before["shots"]["1"]
    assert old["shots"]["16"] == before["shots"]["16"]
    archived = old["_meta"]["invalidated"][-1]
    assert any(record.get("summary") == "orphaned user text" for record in archived["segments"])
    assert any(record.get("summary") == before["summary"]["1"] for record in archived["segments"])
    for i, seg in enumerate(contract.model_segments(old), 1):
        signature = contract.fingerprint(seg["shots"])
        assert seg["id"] == "SEG-" + signature[:16]
        assert old["_meta"]["segment_sources"][str(i)] == {"fingerprint": signature}


def test_reorder_reindex_retains_identical_groups_without_positional_reuse():
    groups = [[source_shot(1), source_shot(2)], [source_shot(3), source_shot(4)]]
    old = model_for(groups)
    before = copy.deepcopy(old)
    core._refresh_model(old, model_for(list(reversed(groups)), filled=False))
    for key in ("summary", "sound", "music"):
        assert old[key] == {"1": before[key]["2"], "2": before[key]["1"]}
    assert old["shots"] == before["shots"]
    assert "invalidated" not in old["_meta"]


@pytest.mark.parametrize("change", ["action", "dialogue", "scene", "timing"])
def test_changed_group_clears_metadata_but_preserves_untouched_group(change):
    groups = [[source_shot(1), source_shot(2)], [source_shot(3), source_shot(4)]]
    old = model_for(groups)
    before = copy.deepcopy(old)
    fresh = model_for(groups, filled=False)
    first = fresh["_context"]["segments"][0]["shots"][0]
    if change == "action":
        first["script_action"] = "人物转身离开。"
    elif change == "dialogue":
        first["dialogue"] = [{"speaker": "甲", "line": "等等。", "tone": "低声"}]
    elif change == "scene":
        first["scene"] = "院子"
    else:
        first["dur"] = 5
    core._refresh_model(old, fresh)
    for key in ("summary", "sound", "music"):
        assert old[key]["1"] == ""
        assert old[key]["2"] == before[key]["2"]
    if change == "timing":
        assert old["shots"]["1"] == before["shots"]["1"]
    else:
        assert old["shots"]["1"]["start"] == ""
    assert old["shots"]["2"]["start"] == before["shots"]["2"]["start"]
    assert old["shots"]["2"]["end_frame"] == ""
    assert old["shots"]["3"] == before["shots"]["3"]
    assert old["shots"]["4"] == before["shots"]["4"]


def test_boundary_only_changes_invalidate_only_affected_end_frames():
    shots = [source_shot(i) for i in range(1, 7)]
    old = model_for(split(shots, [3, 3]))
    before = copy.deepcopy(old)
    core._refresh_model(old, model_for(split(shots, [2, 4]), filled=False))
    for no, value in old["shots"].items():
        expected = copy.deepcopy(before["shots"][no])
        if no in ("2", "3", "6"):
            expected["end_frame"] = ""
        assert value == expected
    assert set(old["_meta"]["invalidated"][-1]["shots"]) == {"2", "3", "6"}


def test_removed_segments_and_shots_are_archived_not_active():
    groups = [[source_shot(1), source_shot(2)], [source_shot(3), source_shot(4)]]
    old = model_for(groups)
    core._refresh_model(old, model_for(groups[:1], filled=False))
    assert set(old["summary"]) == {"1"}
    assert set(old["shots"]) == {"1", "2"}
    assert set(old["_meta"]["invalidated"][-1]["shots"]) == {"3", "4"}


def test_voice_descriptions_follow_stable_speaker_not_numeric_key():
    groups = [[source_shot(1), source_shot(2)]]
    old, fresh = model_for(groups), model_for(groups, filled=False)
    old["_context"]["voices"] = [{"key": "1", "speaker": "甲"}, {"key": "2", "speaker": "乙"}]
    old["voiceover"] = {"1": "A low male voice", "2": "A clear female voice"}
    fresh["_context"]["voices"] = [{"key": "1", "speaker": "乙"}, {"key": "2", "speaker": "甲"}, {"key": "3", "speaker": "丙"}]
    fresh["voiceover"] = {"1": "", "2": "", "3": ""}
    core._refresh_model(old, fresh)
    assert old["voiceover"] == {"1": "A clear female voice", "2": "A low male voice", "3": ""}


def test_missing_proof_does_not_bypass_current_fact_checks():
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots], proven=False)
    for shot in model["_context"]["segments"][0]["shots"]:
        del shot["scene"]
    assert core.stale_model_fields(model, shots) == ["_meta.segment_sources.1"]
    shots[0]["action"] = "人物转身。"
    assert core.stale_model_fields(model, shots) == [
        "_context.segments.1.shots", "_meta.segment_sources.1"]


def test_matching_hash_does_not_prove_current_script_or_coverage():
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    core._stamp_segment_sources(model)
    assert core.stale_model_fields(model, shots) == []
    assert core.stale_model_fields(model, shots + [source_shot(3)]) == ["segments"]
    model["_context"]["segments"][0]["shots"][0]["dur"] = 9
    stale = core.stale_model_fields(model, shots)
    assert "_context.segments.1.shots" in stale
    assert "_meta.segment_sources.1" in stale


@pytest.mark.parametrize("sources", ["absent_meta", "absent_sources", None, [], 42, {}])
def test_unproven_segments_are_stale_and_archived_without_losing_shot_slots(sources):
    shots = [source_shot(no) for no in range(1, 5)]
    groups = split(shots, [2, 2])
    old = model_for(groups, proven=False)
    if sources == "absent_meta":
        del old["_meta"]
    elif sources != "absent_sources":
        old["_meta"]["segment_sources"] = sources
    old["shots"]["1"].update(prop="a folded fan", intent="hesitates")
    before = copy.deepcopy(old)
    assert core.stale_model_fields(old, shots) == ["_meta.segment_sources.1", "_meta.segment_sources.2"]
    assert old == before
    fresh = model_for(groups, filled=False)
    fresh_before = copy.deepcopy(fresh)
    core._refresh_model(old, fresh)
    assert fresh == fresh_before
    archived = old["_meta"]["invalidated"][-1]
    assert [record["index"] for record in archived["segments"]] == ["1", "2"]
    for index, record in enumerate(archived["segments"]):
        assert record["context"] == before["_context"]["segments"][index]
        for key in ("summary", "sound", "music"):
            assert old[key] == {"1": "", "2": ""}
            assert record[key] == before[key][str(index + 1)]
    expected = copy.deepcopy(before["shots"])
    for no in ("2", "4"):
        expected[no]["end_frame"] = ""
        assert archived["shots"][no]["fields"] == {"end_frame": before["shots"][no]["end_frame"]}
    assert old["shots"] == expected
    assert set(archived["shots"]) == {"2", "4"}
    assert core.stale_model_fields(old, shots) == []
    assert old["_meta"]["segment_sources"] == fresh["_meta"]["segment_sources"]


@pytest.mark.parametrize("entry", ["absent", None, [], 42, {}, {"fingerprint": None},
                                  {"fingerprint": "wrong"}, "other_group"])
def test_partial_proof_retains_only_the_verified_group(entry):
    shots = [source_shot(no) for no in range(1, 5)]
    groups = split(shots, [2, 2])
    old = model_for(groups)
    sources = old["_meta"]["segment_sources"]
    if entry == "absent":
        del sources["2"]
    else:
        sources["2"] = copy.deepcopy(sources["1"] if entry == "other_group" else entry)
    before = copy.deepcopy(old)
    assert core.stale_model_fields(old, shots) == ["_meta.segment_sources.2"]
    assert old == before
    core._refresh_model(old, model_for(groups, filled=False))
    archived = old["_meta"]["invalidated"][-1]
    assert len(archived["segments"]) == 1 and archived["segments"][0]["index"] == "2"
    for key in ("summary", "sound", "music"):
        assert old[key] == {"1": before[key]["1"], "2": ""}
        assert archived["segments"][0][key] == before[key]["2"]
    expected = copy.deepcopy(before["shots"])
    expected["4"]["end_frame"] = ""
    assert old["shots"] == expected
    assert set(archived["shots"]) == {"4"}
    assert archived["shots"]["4"]["fields"] == {"end_frame": before["shots"]["4"]["end_frame"]}
    assert old["_context"]["segments"][0] == before["_context"]["segments"][0]
    assert old["_meta"]["segment_sources"]["1"] == before["_meta"]["segment_sources"]["1"]


def test_refresh_keeps_genuinely_stamped_unchanged_segments_exactly():
    shots = [source_shot(no) for no in range(1, 5)]
    groups = split(shots, [2, 2])
    old = model_for(groups)
    before = copy.deepcopy(old)
    assert core.stale_model_fields(old, shots) == []
    core._refresh_model(old, model_for(groups, filled=False))
    for key in ("summary", "sound", "music", "shots", "_context"):
        assert old[key] == before[key]
    assert old["_meta"]["segment_sources"] == before["_meta"]["segment_sources"]
    assert "invalidated" not in old["_meta"]
    assert core.stale_model_fields(old, shots) == []


def test_24_shot_nine_group_legacy_first_five_values_are_not_proven(tmp_path, monkeypatch):
    counts = [3, 2, 3, 3, 3, 3, 3, 3, 1]
    shots = [source_shot(no) for no in range(1, 25)]
    for shot in shots[3:5]:
        shot.update(place="竹林", scene_head="竹林", action="人物拨开竹叶。")
    groups = split(shots, counts)
    legacy = model_for(groups, proven=False)
    for key in ("summary", "sound", "music"):
        for index in range(6, 10):
            legacy[key][str(index)] = ""
    legacy["summary"]["2"] = "The characters descend into the cellar."
    legacy["_meta"]["invalidated"] = [{"segments": [{"summary": "earlier archived work"}]}]
    before = copy.deepcopy(legacy)
    stale = ["_meta.segment_sources.%d" % index for index in range(1, 10)]
    assert "segment_sources" not in legacy["_meta"]
    assert core.stale_model_fields(legacy, shots) == stale
    assert set(core.missing_model_fields(legacy)) == {
        "%s.%d" % (key, index) for key in ("summary", "sound", "music") for index in range(6, 10)}
    assert legacy == before

    # Filling the 12 empty slots cannot legitimize the first five wrongly bound values.
    complete = copy.deepcopy(legacy)
    for key in ("summary", "sound", "music"):
        for index in range(6, 10):
            complete[key][str(index)] = "%s group %d" % (key, index)
    path = save_model(tmp_path, complete)
    raw, complete_before = path.read_bytes(), copy.deepcopy(complete)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: pytest.fail("unproven model reached render"))
    ok, diagnostics, target = core.compile_model(str(tmp_path), 1, complete, gate=False)
    assert not ok and not target and diagnostics[0]["code"] == "h3.stale"
    assert all(field in diagnostics[0]["message"] for field in stale)
    assert path.read_bytes() == raw and complete == complete_before

    core._refresh_model(legacy, model_for(groups, filled=False))
    assert legacy["segments"] == counts
    assert legacy["_meta"]["invalidated"][:-1] == before["_meta"]["invalidated"]
    archived = legacy["_meta"]["invalidated"][-1]
    assert len(archived["segments"]) == 9
    for index, record in enumerate(archived["segments"], 1):
        assert record["context"] == before["_context"]["segments"][index - 1]
        for key in ("summary", "sound", "music"):
            assert record[key] == before[key][str(index)]
            assert legacy[key][str(index)] == ""
    expected = copy.deepcopy(before["shots"])
    ends = {str(group[-1]["no"]) for group in groups}
    for no in ends:
        expected[no]["end_frame"] = ""
        assert archived["shots"][no]["fields"] == {"end_frame": before["shots"][no]["end_frame"]}
    assert legacy["shots"] == expected and set(archived["shots"]) == ends
    assert len(core.missing_model_fields(legacy)) == 36
    assert core.stale_model_fields(legacy, shots) == []
    refreshed = copy.deepcopy(legacy)
    core._refresh_model(legacy, model_for(groups, filled=False))
    assert legacy == refreshed


def test_compile_incomplete_model_never_repairs_or_mutates_it(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    del model["summary"]["1"]
    del model["shots"]["2"]["end_frame"]
    path = save_model(tmp_path, model)
    before, raw = copy.deepcopy(model), path.read_bytes()
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: pytest.fail("render called for incomplete model"))
    ok, diagnostics, target = core.compile_model(str(tmp_path), 1, model)
    assert not ok and not target and diagnostics[0]["code"] == "h3.model"
    assert model == before and path.read_bytes() == raw
    assert not (tmp_path / "prompts").exists()


@pytest.mark.parametrize("duration,code", [(1, "h3.segment_under_min"), (8, "h3.segment_over_max")])
def test_compile_blocks_under_and_over_duration_without_regrouping(tmp_path, monkeypatch, duration, code):
    shots = [source_shot(1, duration), source_shot(2, duration)]
    model = model_for([shots])
    path = save_model(tmp_path, model)
    before, raw = copy.deepcopy(model), path.read_bytes()
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: pytest.fail("invalid duration reached renderer"))
    original = core.build_h3.plan_groups
    def explicit_only(shots, segments=None, video_model=None):
        assert segments == [2]
        return original(shots, segments, video_model)
    monkeypatch.setattr(core.build_h3, "plan_groups", explicit_only)
    ok, diagnostics, _ = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert not ok and code in {d["code"] for d in diagnostics}
    assert model == before and path.read_bytes() == raw


def test_compile_stale_context_fails_before_render(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    path = save_model(tmp_path, model)
    raw = path.read_bytes()
    shots[0]["lines"] = [("甲", "低声", "别动。")]
    compiler_inputs(monkeypatch, shots)
    ok, diagnostics, _ = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert not ok and diagnostics[0]["code"] == "h3.stale"
    assert path.read_bytes() == raw


def test_compile_refuses_renderer_auto_repair_without_mutating_input(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    model["shots"]["1"]["start"] = "he raises his left hand"
    path = save_model(tmp_path, model)
    raw, before = path.read_bytes(), copy.deepcopy(model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: pytest.fail("auto repair reached render"))
    ok, diagnostics, _ = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert not ok and diagnostics
    assert model == before and path.read_bytes() == raw


def test_compile_uses_read_only_preflight_render_and_only_adds_compiled_metadata(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    save_model(tmp_path, model)
    before = copy.deepcopy(model)
    compiler_inputs(monkeypatch, shots)
    seen = []
    def preflight(project, ep, segments, **kwargs):
        assert kwargs["auto_stub"] is False and segments == [2]
        seen.append("preflight")
        return []
    def render(project, ep, segments, **kwargs):
        assert kwargs["allow_write"] is False and segments == [2]
        seen.append("render")
        return "compiled user content", [], ""
    monkeypatch.setattr(core, "preflight", preflight)
    monkeypatch.setattr(core.build_h3, "render", render)
    monkeypatch.setattr(core, "check_text_integrity", lambda *args: [])
    ok, diagnostics, target = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert ok and not diagnostics and Path(target).is_file()
    assert seen == ["preflight", "render"]
    assert {k: v for k, v in model.items() if k != "_compiled"} == before


@pytest.mark.parametrize("counts", [[], [0, 2], [-1, 3], [True, 1], [1.5, 0.5], [1], [3], ["2"]])
def test_explicit_scaffold_rejects_invalid_counts_never_auto_plans(tmp_path, monkeypatch, counts):
    shots = [source_shot(1), source_shot(2)]
    compiler_inputs(monkeypatch, shots)
    original = core.build_h3.plan_groups
    def explicit_only(shots, segments=None, video_model=None):
        assert segments is not None
        return original(shots, segments, video_model)
    monkeypatch.setattr(core.build_h3, "plan_groups", explicit_only)
    path, error, _ = core.scaffold_model(str(tmp_path), 1, segments=counts)
    assert path is None and error
    assert not (tmp_path / "model").exists()


def scaffold_inputs(monkeypatch, shots):
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "parse_assets", lambda *args: {})
    monkeypatch.setattr(core.build_h3, "load_ledger", lambda *args: ({}, ""))
    monkeypatch.setattr(core.build_h3, "style_line", lambda *args: "locked style")
    monkeypatch.setattr(core.build_h3, "voice_keys", lambda *args: ({}, []))
    monkeypatch.setattr(core.build_h3, "segment_subjects", lambda *args: ([], "大厅", 0))
    monkeypatch.setattr(core, "_action_source_lines", lambda *args: {})
    monkeypatch.setattr(core, "_is_action_episode", lambda *args: False)


def test_explicit_scaffold_keeps_counts_and_shot_numbers(tmp_path, monkeypatch):
    shots = [source_shot(i) for i in (11, 12, 21, 22)]
    scaffold_inputs(monkeypatch, shots)
    original = core.build_h3.plan_groups
    calls = []
    def explicit_only(shots, segments=None, video_model=None):
        calls.append(segments)
        assert segments == [1, 3]
        return original(shots, segments, video_model)
    monkeypatch.setattr(core.build_h3, "plan_groups", explicit_only)
    path, error, _ = core.scaffold_model(str(tmp_path), 1, segments=[1, 3])
    assert path and not error and calls == [[1, 3]]
    model = json.loads(Path(path).read_text(encoding="utf-8"))
    assert model["segments"] == [1, 3]
    assert list(model["shots"]) == ["11", "12", "21", "22"]
    assert len(model["_meta"]["segment_sources"]) == 2


def test_stamped_refresh_retains_unchanged_work_while_adding_full_scene_context():
    shots = [source_shot(1), source_shot(2)]
    for shot in shots:
        shot["scene_head"] = "大厅 · 日 · 内"
    old = model_for([shots])
    for shot in old["_context"]["segments"][0]["shots"]:
        del shot["scene"]
    core._stamp_segment_sources(old)
    before = copy.deepcopy(old)
    core._refresh_model(old, model_for([shots], filled=False))
    assert old["summary"] == before["summary"]
    assert old["shots"] == before["shots"]
    assert "invalidated" not in old["_meta"]
    assert core.stale_model_fields(old, shots) == []


def test_refresh_does_not_trust_changed_context_with_mismatched_provenance():
    shots = [source_shot(1), source_shot(2)]
    old = model_for([shots])
    core._stamp_segment_sources(old)
    old["_context"]["segments"][0]["shots"][0]["script_action"] = "人物转身。"
    shots[0]["action"] = "人物转身。"
    core._refresh_model(old, model_for([shots], filled=False))
    assert old["summary"]["1"] == ""
    assert old["_meta"]["invalidated"][-1]["segments"][0]["summary"] == "summary group 1"


def test_missing_fields_handles_wrong_container_types_and_only_requires_boundary_end(tmp_path):
    model = model_for([[source_shot(1), source_shot(2)]])
    del model["shots"]["1"]["end_frame"]
    assert core.missing_model_fields(model) == []
    model["shots"] = None
    model["_context"]["voices"] = None
    model["_context"]["segments"][0]["shots"] = 3
    missing = set(core.missing_model_fields(model))
    assert missing == {"shots.%d.%s" % (no, key) for no in (1, 2) for key in shot_contract.REQUIRED_SLOTS} | {
        "shots.2.end_frame"}
    assert core.stale_model_fields(model, [source_shot(1), source_shot(2)]) == [
        "_context.segments.1.shots", "_meta.segment_sources.1"]


@pytest.mark.parametrize("counts", [None, [], [0], [-1, 3], [True, 1], [1.5, 0.5], ["2"]])
def test_direct_renderer_rejects_invalid_groups_without_guessing(tmp_path, monkeypatch, counts):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    model["segments"] = counts
    path = save_model(tmp_path, model)
    before = path.read_bytes()
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "plan_groups", lambda *a, **k: pytest.fail("invalid groups guessed"))
    text, _, error = core.build_h3.render(str(tmp_path), 1, allow_write=False)
    assert not text and "segments" in error
    assert path.read_bytes() == before


def test_direct_renderer_never_regroups_overlong_segment(tmp_path, monkeypatch):
    shots = [source_shot(no) for no in range(1, 5)]
    model = model_for([shots])
    path = save_model(tmp_path, model)
    before = path.read_bytes()
    compiler_inputs(monkeypatch, shots)
    original = core.build_h3.plan_groups
    calls = []
    def explicit_only(shots, segments=None, video_model=None):
        calls.append(segments)
        assert segments == [4]
        return original(shots, segments, video_model)
    monkeypatch.setattr(core.build_h3, "plan_groups", explicit_only)
    text, _, error = core.build_h3.render(str(tmp_path), 1, allow_write=False)
    assert not text and "超过模型上限" in error
    assert calls == [[4]] and path.read_bytes() == before


def test_direct_renderer_never_rewrites_creative_slots(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    model["shots"]["1"]["start"] = "he raises his left hand"
    path = save_model(tmp_path, model)
    before = path.read_bytes()
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "parse_assets", lambda *a: {})
    monkeypatch.setattr(core.build_h3, "style_line", lambda *a: "locked style")
    monkeypatch.setattr(shot_contract, "normalize_shot_dict", lambda *a, **k: pytest.fail("renderer rewrote slots"))
    _, _, error = core.build_h3.render(str(tmp_path), 1, allow_write=False)
    assert error and path.read_bytes() == before


def test_actual_renderer_failure_does_not_change_saved_model(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    path = save_model(tmp_path, model)
    raw, before = path.read_bytes(), copy.deepcopy(model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "parse_assets", lambda *args: {})
    monkeypatch.setattr(core.build_h3, "style_line", lambda *args: "locked style")
    ok, diagnostics, _ = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert not ok and diagnostics[0]["code"] == "h3.render"
    assert path.read_bytes() == raw and model == before
    assert not (tmp_path / "assets").exists()


def test_late_compile_failure_preserves_model_and_existing_outputs(tmp_path, monkeypatch):
    shots = [source_shot(1), source_shot(2)]
    model = model_for([shots])
    path = save_model(tmp_path, model)
    raw, before = path.read_bytes(), copy.deepcopy(model)
    prompt = Path(core.prompt_path(str(tmp_path), 1))
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("original prompt", encoding="utf-8")
    lock = Path(core.lock_path(str(tmp_path), 1))
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("original lock", encoding="utf-8")
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *args, **kwargs: ("invalid candidate", [], ""))
    monkeypatch.setattr(core, "check_text_integrity", lambda *args: [core.diag("h3", "FAIL", "bad candidate")])
    ok, diagnostics, _ = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert not ok and diagnostics
    assert path.read_bytes() == raw and model == before
    assert prompt.read_text(encoding="utf-8") == "original prompt"
    assert lock.read_text(encoding="utf-8") == "original lock"


@pytest.mark.parametrize("duration", [1, 8])
def test_explicit_scaffold_invalid_duration_returns_error_without_replanning(tmp_path, monkeypatch, duration):
    shots = [source_shot(1, duration), source_shot(2, duration)]
    scaffold_inputs(monkeypatch, shots)
    original = core.build_h3.plan_groups
    calls = []
    def explicit_only(shots, segments=None, video_model=None):
        calls.append(segments)
        assert segments == [2]
        return original(shots, segments, video_model)
    monkeypatch.setattr(core.build_h3, "plan_groups", explicit_only)
    path, error, _ = core.scaffold_model(str(tmp_path), 1, segments=[2])
    assert path is None and error and calls == [[2]]


def test_scaffold_without_counts_is_the_only_auto_plan_path(tmp_path, monkeypatch):
    shots = [source_shot(i) for i in range(1, 5)]
    scaffold_inputs(monkeypatch, shots)
    original = core.build_h3.plan_groups
    calls = []
    def record(shots, segments=None, video_model=None):
        calls.append(segments)
        return original(shots, segments, video_model)
    monkeypatch.setattr(core.build_h3, "plan_groups", record)
    path, error, _ = core.scaffold_model(str(tmp_path), 1)
    assert path and not error and calls == [None]


def dialogue_model(tmp_path, proven=True):
    """A server-shaped projection: two exact sources, four independent visual shots."""
    text = "别  走。\t𠮷！  "
    script = "## 第 1 集 · 原稿\n【场景】 大厅\n甲：" + text + "\n甲：回来。\n"
    approved = tmp_path / "approved.txt"
    approved.write_text(script, encoding="utf-8")
    source = check_script.parse_episodes(approved.read_text(encoding="utf-8"))[0]
    shots = [source_shot(no) for no in (11, 12, 21, 22)]
    for shot, lines in zip(shots, [[("甲", "", text[:3])], [], [("甲", "", text[3:])], [("甲", "", "回来。")]]):
        shot["lines"] = lines
    plan = {"shots": [{"no": shot["no"], "scene": "大厅", "lines": [
        {"speaker": sp, "tone": tone, "text": line} for sp, tone, line in shot["lines"]]} for shot in shots]}
    assert dialogue_alignment.align_dialogue_sources(source, plan) == []
    model = model_for(split(shots, [2, 2]), proven=proven)
    context = model["_context"]
    context["dialogue_sources"] = copy.deepcopy(plan["dialogue_sources"])
    context["speech_placements"] = []
    cursor = 0.0
    for shot, planned in zip(core._context_shots(model), plan["shots"]):
        for line, original in zip(shot["dialogue"], planned["lines"]):
            line["source_spans"] = copy.deepcopy(original["source_spans"])
            context["speech_placements"].append({
                "shot_no": shot["no"], "speaker": line["speaker"], "text": line["line"],
                "source_spans": copy.deepcopy(line["source_spans"]),
                "window_start_sec": cursor, "window_end_sec": cursor + shot["dur"]})
        cursor += shot["dur"]
    if proven:
        core._stamp_segment_sources(model)
    return model, shots


def projected_spans(model):
    return [copy.deepcopy(line.get("source_spans")) for shot in core._context_shots(model)
            for line in shot["dialogue"]]


def test_dialogue_fingerprint_keeps_whitespace_and_punctuation_exact(tmp_path):
    text = "甲  乙\t𠮷。　 "
    shot = source_shot(1)
    shot["lines"] = [("甲", "（心声）", text)]
    studio = context_shot(shot)
    studio["lines"] = [{"speaker": "甲", "mark": "心声", "text": text}]
    signature = contract.fingerprint([shot])
    assert signature == contract.fingerprint([context_shot(shot)]) == contract.fingerprint([studio])
    for replacement in (text.replace("  ", " "), text.replace("\t", " "), text.rstrip(),
                        " " + text, text.replace("。", ".")):
        changed = copy.deepcopy(shot)
        changed["lines"] = [("甲", "（心声）", replacement)]
        assert contract.fingerprint([changed]) != signature
        assert contract.fingerprint([context_shot(changed)]) != signature
    assert contract.normalized_shot(shot)["dialogue"][0]["text"] == text


@pytest.mark.parametrize("counts", [[2, 2], [1, 3]])
def test_scaffold_refresh_preserves_exact_dialogue_projection(tmp_path, monkeypatch, counts):
    model, shots = dialogue_model(tmp_path)
    before = copy.deepcopy(model)
    model["_compiled"] = {"stale": True}
    path = save_model(tmp_path, model)
    scaffold_inputs(monkeypatch, shots)
    for _ in range(2):
        result, error, note = core.scaffold_model(str(tmp_path), 1, segments=counts)
        assert result == str(path) and not error
        refreshed = json.loads(path.read_text(encoding="utf-8"))
        assert refreshed["segments"] == counts
        for key in ("dialogue_sources", "speech_placements"):
            assert refreshed["_context"][key] == before["_context"][key]
        assert projected_spans(refreshed) == projected_spans(before)
        assert core.stale_model_fields(refreshed, shots) == []
        assert "_compiled" not in refreshed
        assert all("dialogue" not in record for record in refreshed["_meta"].get("invalidated", []))


@pytest.mark.parametrize("shot_index", [0, 1])
def test_refresh_retimes_matched_spans_including_silent_shots(tmp_path, shot_index):
    model, shots = dialogue_model(tmp_path)
    before = copy.deepcopy(model)
    fresh = model_for(split(shots, [1, 3]), filled=False)
    core._context_shots(fresh)[shot_index]["dur"] = 6.25
    fresh_before = copy.deepcopy(fresh)
    core._refresh_model(model, fresh)
    assert fresh == fresh_before
    assert model["_context"]["dialogue_sources"] == before["_context"]["dialogue_sources"]
    assert projected_spans(model) == projected_spans(before)
    placements = model["_context"]["speech_placements"]
    assert [(p["window_start_sec"], p["window_end_sec"]) for p in placements] == [
        (0.0, 6.25 if shot_index == 0 else 4.0), (10.25, 14.25), (14.25, 18.25)]
    for old, new in zip(before["_context"]["speech_placements"], placements):
        assert {k: v for k, v in new.items() if not k.startswith("window_")} == {
            k: v for k, v in old.items() if not k.startswith("window_")}
    assert all("dialogue" not in record for record in model["_meta"]["invalidated"])


@pytest.mark.parametrize("change", ["whitespace", "punctuation", "speaker", "lip", "scene",
                                   "action", "camera", "reorder", "renumber", "silent_insert", "remove"])
def test_refresh_archives_projection_when_full_ordered_source_changes(tmp_path, change):
    model, shots = dialogue_model(tmp_path)
    before = copy.deepcopy(model)
    changed = copy.deepcopy(shots)
    if change in ("whitespace", "punctuation", "speaker", "lip"):
        sp, tone, text = changed[-1]["lines"][0]
        changed[-1]["lines"] = [("乙" if change == "speaker" else sp,
                                 "心声" if change == "lip" else tone,
                                 text + " " if change == "whitespace" else
                                 text.replace("。", "！") if change == "punctuation" else text)]
    elif change == "scene":
        changed[-1]["scene_head"] = "院子"
    elif change == "action":
        changed[-1]["action"] = "人物转身。"
    elif change == "camera":
        changed[-1]["facts"]["size_cn"] = "近景"
    elif change == "reorder":
        changed = changed[2:] + changed[:2]
    elif change == "renumber":
        for shot in changed:
            shot["no"] += 100
    elif change == "silent_insert":
        changed.insert(1, source_shot(13))
    else:
        changed.pop()
    fresh = model_for([changed], filled=False)
    fresh_before = copy.deepcopy(fresh)
    note = core._refresh_model(model, fresh)
    assert fresh == fresh_before
    assert "dialogue_sources" not in model["_context"] and "speech_placements" not in model["_context"]
    assert all(span is None for span in projected_spans(model))
    archived = model["_meta"]["invalidated"][-1]["dialogue"]
    assert "source facts changed" in archived["reason"] and "重新应用" in note
    for key in ("dialogue_sources", "speech_placements"):
        assert archived[key] == before["_context"][key]
    assert [row["source_spans"] for row in archived["source_spans"]] == projected_spans(before)


@pytest.mark.parametrize("problem", ["shot_no", "text", "source_spans", "missing_line_spans",
                                    "extra", "not_list", "bad_duration", "nan_duration"])
def test_refresh_invalidates_unsafe_placement_windows_without_inventing_spans(tmp_path, problem):
    model, shots = dialogue_model(tmp_path)
    fresh = model_for(split(shots, [2, 2]), filled=False)
    placements = model["_context"]["speech_placements"]
    if problem in ("shot_no", "text", "source_spans"):
        placements[-1][problem] = "stale"
    elif problem == "missing_line_spans":
        del core._context_shots(model)[0]["dialogue"][0]["source_spans"]
    elif problem == "extra":
        placements.append(copy.deepcopy(placements[-1]))
    elif problem == "not_list":
        model["_context"]["speech_placements"] = None
    else:
        core._context_shots(fresh)[1]["dur"] = "invalid" if problem == "bad_duration" else float("nan")
    before = copy.deepcopy(model)
    note = core._refresh_model(model, fresh)
    assert "speech_placements" not in model["_context"]
    assert model["_context"]["dialogue_sources"] == before["_context"]["dialogue_sources"]
    assert projected_spans(model) == projected_spans(before)
    archived = model["_meta"]["invalidated"][-1]["dialogue"]
    assert archived["speech_placements"] == before["_context"]["speech_placements"]
    assert "line spans or valid shot durations" in archived["reason"] and "时间窗已失效" in note


@pytest.mark.parametrize("value", ["absent", None, 42, [], "malformed"])
def test_missing_shot_objects_report_repairable_slots_at_true_boundaries(tmp_path, value):
    model = model_for([[source_shot(11), source_shot(12)], [source_shot(21), source_shot(22)]])
    complete = copy.deepcopy(model)
    for no in ("11", "12"):
        if value == "absent":
            del model["shots"][no]
        else:
            model["shots"][no] = value
    path = save_model(tmp_path, model)
    before, raw = copy.deepcopy(model), path.read_bytes()
    expected = {"shots.%s.%s" % (no, key) for no in ("11", "12") for key in shot_contract.REQUIRED_SLOTS}
    expected.add("shots.12.end_frame")
    assert set(core.missing_model_fields(model)) == expected
    assert model == before and path.read_bytes() == raw
    patch = {"shots": {}}
    for field in expected:
        _, no, key = field.split(".")
        patch["shots"].setdefault(no, {})[key] = complete["shots"][no][key]
    core._deep_merge(model, patch)
    assert core.missing_model_fields(model) == []


def test_compile_retains_projection_without_generating_or_retiming_it(tmp_path, monkeypatch):
    model, shots = dialogue_model(tmp_path)
    save_model(tmp_path, model)
    before = copy.deepcopy(model)
    compiler_inputs(monkeypatch, shots)
    monkeypatch.setattr(core.build_h3, "render", lambda *a, **k: ("compiled user content", [], ""))
    monkeypatch.setattr(core, "check_text_integrity", lambda *args: [])
    assert core.compilation_input_diags(str(tmp_path), 1, model) == []
    ok, diagnostics, target = core.compile_model(str(tmp_path), 1, model, gate=False)
    assert ok and not diagnostics and Path(target).is_file()
    assert {key: value for key, value in model.items() if key != "_compiled"} == before


@pytest.mark.parametrize("proof", ["missing", "partial"])
def test_refresh_archives_dialogue_metadata_without_complete_stored_proof(tmp_path, proof):
    model, shots = dialogue_model(tmp_path, proven=proof != "missing")
    if proof == "partial":
        del model["_meta"]["segment_sources"]["2"]
    else:
        assert "segment_sources" not in model["_meta"]
    before = copy.deepcopy(model)
    note = core._refresh_model(model, model_for(split(shots, [2, 2]), filled=False))
    assert "dialogue_sources" not in model["_context"]
    assert "speech_placements" not in model["_context"]
    assert all(span is None for span in projected_spans(model))
    archived = model["_meta"]["invalidated"][-1]["dialogue"]
    for key in ("dialogue_sources", "speech_placements"):
        assert archived[key] == before["_context"][key]
    assert [row["source_spans"] for row in archived["source_spans"]] == projected_spans(before)
    assert "fingerprint no longer matches context" in archived["reason"]
    assert "重新应用" in note
    assert core.stale_model_fields(model, shots) == []


def test_refresh_rejects_projection_with_stale_context_provenance(tmp_path):
    model, shots = dialogue_model(tmp_path)
    core._context_shots(model)[-1]["script_action"] = "人物转身。"
    shots[-1]["action"] = "人物转身。"
    before = copy.deepcopy(model)
    core._refresh_model(model, model_for(split(shots, [2, 2]), filled=False))
    assert "dialogue_sources" not in model["_context"]
    assert "speech_placements" not in model["_context"]
    assert all(span is None for span in projected_spans(model))
    archived = model["_meta"]["invalidated"][-1]["dialogue"]
    assert "fingerprint no longer matches context" in archived["reason"]
    assert archived["dialogue_sources"] == before["_context"]["dialogue_sources"]


def test_canonical_collected_dialogue_keeps_internal_whitespace(tmp_path):
    text = "甲  乙\t𠮷。"
    path = Path(core.script_path(str(tmp_path), 1))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("## 第 1 集 · 原稿\n【场景】 大厅\n【镜 1】中景 ｜ 固定 ｜ 4s\n"
                    "【动作】人物抬起左手。\n甲（心声）：" + text + "\n", encoding="utf-8")
    shots, _, error = core.build_h3.collect_shots(str(tmp_path), 1)
    assert not error and len(shots) == 1
    assert shots[0]["lines"][0][2] == text
    assert contract.fingerprint(shots) == contract.fingerprint([context_shot(shots[0])])
    changed = copy.deepcopy(shots)
    changed[0]["lines"] = [("甲", shots[0]["lines"][0][1], text.replace("  ", " "))]
    assert contract.fingerprint(shots) != contract.fingerprint(changed)
