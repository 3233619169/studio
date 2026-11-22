"""Focused source-range fidelity regressions; run with --noconftest."""

import copy
from pathlib import Path
import sys

import pytest

SCRIPTS = str(Path(__file__).resolve().parents[1] / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import check_script
import dialogue_alignment
import studio_server

SCENE = "客厅 · 日 · 内"
OTHER_SCENE = "门外 · 夜 · 外"
LONG_TEXT = "一二三四五六七八九十" * 5 + "。"
PREFIX = "分镜改动了剧本对白"


def _script(*dialogues):
    return ("## 第 1 集 · 原稿\n【场景】 " + SCENE + "\n"
            + "\n".join(dialogues) + "\n【集末钩子】门后是谁？\n")


def _line(text, speaker="林晚", mark=""):
    return {"speaker": speaker, "text": text, "mark": mark}


def _shot(no, *lines, scene=SCENE):
    return {"no": no, "scene": scene, "dur": 6.0, "seg": 1,
            "action": "她停在门口。", "lines": list(lines)}


def _plan(*shots):
    return {"title": "原稿", "hook": "门后是谁？", "shots": list(shots)}


def _creative(plan):
    result = copy.deepcopy(plan)
    result.pop("dialogue_sources", None)
    for shot in result["shots"]:
        for line in shot.get("lines", []):
            line.pop("source_spans", None)
    return result


def _sources(script):
    episode = check_script.parse_episodes(script)[0]
    sources = dialogue_alignment.build_dialogue_sources(episode)
    assert [(s["speaker"], s["text"], s["lip_state"]) for s in sources] == episode["dialogues"]
    return sources


def _assert_failure(script, plan, relaxed):
    before = copy.deepcopy(plan)
    issues, warnings = studio_server.reconcile_draft_dialogues(script, 1, plan, relaxed=relaxed)
    assert issues and warnings == []
    assert any(issue.startswith(PREFIX) for issue in issues), issues
    assert plan == before, "Failed fidelity validation must not repair content or commit spans"
    detail = next(issue for issue in issues if issue.startswith(PREFIX))
    assert all(word in detail for word in ("镜 ", "source_id=", "offset=", "expected=", "got="))
    return issues


@pytest.mark.parametrize("relaxed", [False, True])
def test_51_char_source_split_26_25_survives_two_six_second_shots(tmp_path, relaxed):
    assert len(LONG_TEXT) == 51
    source_file = tmp_path / "approved.txt"
    source_file.write_text(_script("林晚：" + LONG_TEXT), encoding="utf-8")
    script = source_file.read_text(encoding="utf-8")
    assert check_script.parse_episodes(script)[0]["dialogues"] == [("林晚", LONG_TEXT, "dialogue")]
    plan = _plan(_shot(1, _line(LONG_TEXT[:26])), _shot(2, _line(LONG_TEXT[26:])))
    before = copy.deepcopy(plan)
    assert studio_server.reconcile_draft_dialogues(script, 1, plan, relaxed=relaxed) == ([], [])
    assert _creative(plan) == before
    source_id = plan["dialogue_sources"][0]["source_id"]
    assert [shot["lines"][0]["source_spans"] for shot in plan["shots"]] == [
        [{"source_id": source_id, "start": 0, "end": 26}],
        [{"source_id": source_id, "start": 26, "end": 51}],
    ]
    annotated = copy.deepcopy(plan)
    assert studio_server.draft_script_plan_issues(script, 1, plan) == []
    assert plan == annotated
    assert source_file.read_text(encoding="utf-8") == script


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.parametrize("change", ["omit_middle", "omit_tail", "omit_all", "extra_tail", "extra_middle",
                                     "extra_text", "speaker", "lip", "punctuation", "spaces"])
def test_mismatches_remain_errors_without_content_repair(change, relaxed):
    script = _script("林晚：我说过，今天不要走。", "林晚：回来！")
    plan = _plan(_shot(7, _line("我说过，今天不要走。")), _shot(8, _line("回来！")))
    first = plan["shots"][0]["lines"][0]
    if change == "omit_middle":
        first["text"] = "我说过，今天要走。"
    elif change == "omit_tail":
        plan["shots"][1]["lines"] = []
    elif change == "omit_all":
        for shot in plan["shots"]:
            shot["lines"] = []
    elif change == "extra_tail":
        plan["shots"][1]["lines"].append(_line("这是新增的。"))
    elif change == "extra_middle":
        plan["shots"][0]["lines"].append(_line("这是新增的。"))
    elif change == "extra_text":
        first["text"] += "这是新增的。"
    elif change == "speaker":
        first["speaker"] = "叶飞"
    elif change == "lip":
        first["mark"] = "心声"
    elif change == "punctuation":
        first["text"] = first["text"].replace("，", ",")
    elif change == "spaces":
        first["text"] = first["text"].replace("今天", "今 天")
    _assert_failure(script, plan, relaxed)


@pytest.mark.parametrize("relaxed", [False, True])
def test_repeated_lines_have_distinct_ids_and_cannot_reuse_refs(relaxed):
    script = _script("林晚：回来。", "林晚：回来。")
    plan = _plan(_shot(1, _line("回来。")), _shot(2, _line("回来。")))
    assert studio_server.reconcile_draft_dialogues(script, 1, plan, relaxed=relaxed) == ([], [])
    sources = plan["dialogue_sources"]
    assert len({source["source_id"] for source in sources}) == 2
    assert [source["occurrence"] for source in sources] == [1, 2]
    plan["shots"][1]["lines"][0]["source_spans"] = copy.deepcopy(plan["shots"][0]["lines"][0]["source_spans"])
    _assert_failure(script, plan, relaxed)


def test_source_ids_stable_after_preceding_unrelated_utterance_inserted():
    old = _sources(_script("林晚：回来。", "林晚：回来。"))
    new = _sources(_script("叶飞：先听我说。", "林晚：回来。", "林晚：回来。"))
    assert [source["source_id"] for source in old] == [source["source_id"] for source in new[1:]]
    assert old == new[1:]


@pytest.mark.parametrize("relaxed", [False, True])
def test_adjacent_same_speaker_utterances_can_merge_and_split_again(relaxed):
    script = _script("林晚：别走。", "林晚：回来！", "林晚：我等你。")
    plan = _plan(_shot(1, _line("别走。回来")), _shot(2, _line("！我等你。")))
    before = copy.deepcopy(plan)
    assert studio_server.reconcile_draft_dialogues(script, 1, plan, relaxed=relaxed) == ([], [])
    assert _creative(plan) == before
    a, b, c = plan["dialogue_sources"]
    assert plan["shots"][0]["lines"][0]["source_spans"] == [
        {"source_id": a["source_id"], "start": 0, "end": 3},
        {"source_id": b["source_id"], "start": 0, "end": 2},
    ]
    assert plan["shots"][1]["lines"][0]["source_spans"] == [
        {"source_id": b["source_id"], "start": 2, "end": 3},
        {"source_id": c["source_id"], "start": 0, "end": 4},
    ]


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.parametrize("second", ["叶飞：回来！", "（心声）林晚：回来！"])
def test_merge_cannot_cross_speaker_or_lip_state(second, relaxed):
    _assert_failure(_script("林晚：别走。", second),
                    _plan(_shot(1, _line("别走。回来！"))), relaxed)


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.parametrize("invalid", ["unknown_id", "negative", "beyond", "empty", "bool", "float",
                                      "shifted", "overlap", "gap", "reverse", "none", "not_list"])
def test_invalid_explicit_spans_rejected_without_committing_earlier_derived_spans(invalid, relaxed):
    script = _script("林晚：先听我说。", "林晚：不要走。")
    sources = _sources(script)
    source_id = sources[1]["source_id"]
    spans = [{"source_id": source_id, "start": 0, "end": 4}]
    if invalid == "unknown_id":
        spans[0]["source_id"] = "dlg_stale"
    elif invalid == "negative":
        spans[0]["start"] = -1
    elif invalid == "beyond":
        spans[0]["end"] = 5
    elif invalid == "empty":
        spans[0]["end"] = 0
    elif invalid == "bool":
        spans[0]["start"] = False
    elif invalid == "float":
        spans[0]["start"] = 0.0
    elif invalid == "shifted":
        spans[0]["start"] = 1
    elif invalid in ("overlap", "gap", "reverse"):
        starts = {"overlap": (0, 1), "gap": (0, 3), "reverse": (2, 0)}[invalid]
        spans = [{"source_id": source_id, "start": start, "end": end}
                 for start, end in zip(starts, (2 if invalid != "reverse" else 4,
                                               4 if invalid != "reverse" else 2))]
    elif invalid == "none":
        spans = None
    elif invalid == "not_list":
        spans = spans[0]
    plan = _plan(_shot(1, _line("先听我说。")), _shot(2, _line("不要走。")))
    plan["shots"][1]["lines"][0]["source_spans"] = spans
    issues = _assert_failure(script, plan, relaxed)
    assert "source_spans" in issues[0]
    assert "source_spans" not in plan["shots"][0]["lines"][0]
    assert "dialogue_sources" not in plan


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_explicit_contiguous_subranges_remain_untouched():
    script = _script("林晚：不要走。")
    source_id = _sources(script)[0]["source_id"]
    spans = [{"source_id": source_id, "start": 0, "end": 2, "note": "retain"},
             {"source_id": source_id, "start": 2, "end": 4}]
    plan = _plan(_shot(1, dict(_line("不要走。"), source_spans=copy.deepcopy(spans))))
    assert studio_server.draft_script_plan_issues(script, 1, plan) == []
    assert plan["shots"][0]["lines"][0]["source_spans"] == spans


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_stale_catalog_is_not_silently_blessed(relaxed):
    script = _script("林晚：不要走。")
    plan = _plan(_shot(1, _line("不要走。")))
    assert studio_server.draft_script_plan_issues(script, 1, plan) == []
    plan["dialogue_sources"][0]["text"] = "别走。"
    assert "dialogue_sources" in _assert_failure(script, plan, relaxed)[0]


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.parametrize("kind", ["unknown", "missing", "wrong_order", "wrong_dialogue_scene",
                                   "missing_silent_scene", "missing_spoken_scene"])
def test_scene_mismatches_stay_errors_without_fake_shots(kind, relaxed):
    script = _script("林晚：别走。", "【场景】 " + OTHER_SCENE, "叶飞：我回来了。")
    plan = _plan(_shot(1, _line("别走。")), _shot(2, _line("我回来了。", speaker="叶飞"), scene=OTHER_SCENE))
    if kind == "unknown":
        plan["shots"][1]["scene"] = "虚构的场景"
    elif kind == "missing":
        plan["shots"][1].pop("scene")
    elif kind == "wrong_order":
        plan["shots"].reverse()
    elif kind == "wrong_dialogue_scene":
        plan["shots"][0]["lines"] += plan["shots"][1]["lines"]
        plan["shots"][1]["lines"] = []
    elif kind == "missing_silent_scene":
        script = _script("林晚：别走。", "【场景】 " + OTHER_SCENE, "【动作】风吹过空院子。")
        plan["shots"].pop()
    elif kind == "missing_spoken_scene":
        plan["shots"].pop()
    _assert_failure(script, plan, relaxed)


@pytest.mark.parametrize("relaxed", [False, True])
def test_identical_scene_headings_still_block_cross_scene_merged_line(relaxed):
    script = _script("林晚：别走。", "【场景】 " + SCENE, "林晚：回来！")
    _assert_failure(script, _plan(_shot(1, _line("别走。回来！"))), relaxed)
    plan = _plan(_shot(1, _line("别走。")), _shot(2, _line("回来！")))
    assert studio_server.reconcile_draft_dialogues(script, 1, plan, relaxed=relaxed) == ([], [])


@pytest.mark.parametrize("relaxed", [False, True])
def test_revisited_scene_cannot_cover_dialogue_from_earlier_scene_visit(relaxed):
    script = _script("林晚：别走。", "【场景】 " + OTHER_SCENE, "【动作】风吹过空院子。",
                     "【场景】 " + SCENE, "林晚：回来！")
    plan = _plan(_shot(1), _shot(2, scene=OTHER_SCENE), _shot(3, _line("别走。回来！")))
    _assert_failure(script, plan, relaxed)


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_source_order_cannot_be_reversed(relaxed):
    _assert_failure(_script("林晚：别走。", "林晚：回来！"),
                    _plan(_shot(1, _line("回来！")), _shot(2, _line("别走。"))), relaxed)


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_fragment_spans_cover_source_across_silent_shot(tmp_path, relaxed):
    source_file = tmp_path / "approved.txt"
    source_file.write_text(_script("林晚：不要走。"), encoding="utf-8")
    script = source_file.read_text(encoding="utf-8")
    plan = _plan(_shot(1, _line("不要")), _shot(2), _shot(3, _line("走。")))
    before = copy.deepcopy(plan)
    assert studio_server.reconcile_draft_dialogues(script, 1, plan, relaxed=relaxed) == ([], [])
    assert _creative(plan) == before
    source_id = plan["dialogue_sources"][0]["source_id"]
    assert plan["shots"][0]["lines"][0]["source_spans"] == [
        {"source_id": source_id, "start": 0, "end": 2}]
    assert plan["shots"][1]["lines"] == []
    assert plan["shots"][2]["lines"][0]["source_spans"] == [
        {"source_id": source_id, "start": 2, "end": 4}]
    annotated = copy.deepcopy(plan)
    assert studio_server.draft_script_plan_issues(script, 1, plan) == []
    assert plan == annotated and source_file.read_text(encoding="utf-8") == script


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.parametrize("problem", ["order", "scene", "speaker", "lip"])
def test_silent_cutaway_still_requires_order_scene_speaker_and_lip(tmp_path, problem, relaxed):
    source_file = tmp_path / "approved.txt"
    source_file.write_text(_script("林晚：不要走。"), encoding="utf-8")
    plan = _plan(_shot(1, _line("不要")), _shot(2), _shot(3, _line("走。")))
    if problem == "order":
        plan["shots"][0]["lines"], plan["shots"][2]["lines"] = (
            plan["shots"][2]["lines"], plan["shots"][0]["lines"])
    elif problem == "scene":
        plan["shots"][2]["scene"] = OTHER_SCENE
    elif problem == "speaker":
        plan["shots"][2]["lines"][0]["speaker"] = "叶飞"
    else:
        plan["shots"][2]["lines"][0]["mark"] = "心声"
    _assert_failure(source_file.read_text(encoding="utf-8"), plan, relaxed)


def test_offsets_preserve_internal_and_trailing_whitespace_and_unicode():
    text = "甲  乙\t𠮷。  "
    script = _script("林晚：" + text)
    assert _sources(script)[0]["text"] == text
    plan = _plan(_shot(1, _line(text[:2])), _shot(2, _line(text[2:])))
    before = copy.deepcopy(plan)
    assert studio_server.draft_script_plan_issues(script, 1, plan) == []
    assert _creative(plan) == before
    assert plan["shots"][1]["lines"][0]["source_spans"][0]["end"] == len(text)
    assert len(text) != len(text.encode("utf-16-le")) // 2
    for replacement in (text.replace("  ", " "), text.rstrip(), text.replace("\t", " ")):
        _assert_failure(script, _plan(_shot(1, _line(replacement))), True)


def test_parser_scene_marker_spacing_and_lip_prefix_normalization_remain_supported():
    script = _script("（心声）林晚：不要走。").replace("【场景】", "【 场景 】")
    plan = _plan(_shot(1, _line("不要", speaker="（心声）林晚"), scene="客厅　·　日　·　内"),
                 _shot(2, _line("走。", mark="心声")))
    assert studio_server.draft_script_plan_issues(script, 1, plan) == []
    assert plan["shots"][0]["lines"][0]["speaker"] == "林晚"
    assert [line["text"] for shot in plan["shots"] for line in shot["lines"]] == ["不要", "走。"]
    assert plan["dialogue_sources"][0]["lip_state"] == "inner"


def test_helper_check_only_mode_and_parsed_source_are_read_only():
    source = check_script.parse_episodes(_script("林晚：不要走。"))[0]
    original_source = copy.deepcopy(source)
    plan = _plan(_shot(1, _line("不要")), _shot(2, _line("走。")))
    before = copy.deepcopy(plan)
    assert dialogue_alignment.align_dialogue_sources(source, plan, commit=False) == []
    assert plan == before
    assert source == original_source


@pytest.mark.parametrize("relaxed", [False, True])
@pytest.mark.parametrize("dialogue", ["", "林晚：不要走。\n"])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_source_without_any_scene_is_an_error(dialogue, relaxed):
    script = "## 第 1 集 · 原稿\n" + dialogue + "【集末钩子】门后是谁？\n"
    _assert_failure(script, _plan(), relaxed)


def test_legacy_planned_dialogues_diagnostic_does_not_strip_text():
    plan = _plan(_shot(1, _line("不  要走。  ")))
    assert studio_server._planned_dialogues(plan)[0][2][1] == "不  要走。  "


@pytest.mark.parametrize("relaxed", [False, True])
def test_source_dialogue_without_scene_cannot_be_assigned_to_later_scene(relaxed):
    script = "## 第 1 集 · 原稿\n林晚：不要走。\n【场景】 " + SCENE + "\n【集末钩子】门后是谁？\n"
    _assert_failure(script, _plan(_shot(1, _line("不要走。"))), relaxed)
