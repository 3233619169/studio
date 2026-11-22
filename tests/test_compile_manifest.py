#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""镜级增量编译台账（P1-2）的验收测试。

分三层验：
  A 纯函数：切段可拼回、差分能点名到字段、级联与全局变化不误判成「本段自己改了」；
  B 端到端（golden 副本）：不变 → 全段复用且产物逐字节等于 golden；
     改第 5 镜 → 只有含它的段重编、其余段哈希不变；门禁仍全量跑（诊断集合一致）；
  C 默认关闭：不传 `changed_only` 时一个字节都不变、不台账。

所有产物都写在 tmp_path，fixture 只读。
"""
import hashlib
import json
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import compile_manifest  # noqa: E402
import drama_core as core  # noqa: E402

GOLDEN = os.path.join(HERE, "fixtures", "golden")


# ───────────────────── A. 纯函数 ─────────────────────

def _seg(index, shots, codes, first, assets=None):
    return {"index": index,
            "shots": [{"no": no, "fp": fp, "fields": compile_manifest.field_hashes(fields)}
                      for no, fp, fields in shots],
            "codes": codes, "first": first, "assets": assets or {}}


def _manifest():
    return {"version": compile_manifest.VERSION, "episode": 1,
            "global": {"style": "s", "video_model": "h3", "segments": [2, 2], "card_schema": 0},
            "segments": [_seg(1, [(1, "a", {"contract.stop": "站"}), (2, "b", {"contract.stop": "走"})],
                              ["CHR-001", "SCN-001"], ["CHR-001", "SCN-001"]),
                         _seg(2, [(3, "c", {"contract.stop": "回头"}), (4, "d", {"contract.stop": "走"})],
                              ["CHR-001", "CHR-002"], ["CHR-002"])]}


def test_split_rebuilds_byte_for_byte():
    text = "前言\n\n## 段 1 · 6s\nA\n\n## 段 2 · 5s\nB\n"
    preamble, blocks = compile_manifest.split_segments(text)
    assert preamble + "".join(block for _i, block in blocks) == text
    assert [i for i, _b in blocks] == [1, 2]
    # 没有分段头就不硬切：宁可放弃复用，也不猜边界
    assert compile_manifest.split_segments("没有分段头\n") == (None, [])


def test_untouched_manifest_reuses_every_segment():
    report = compile_manifest.diff(_manifest(), _manifest())
    assert report["reused"] == [1, 2] and not report["recompiled"]
    assert not report["cascaded"]


def test_shot_change_names_the_field_and_stays_in_its_segment():
    cur = json.loads(json.dumps(_manifest()))
    cur["segments"][1]["shots"][0]["fp"] = "c2"
    cur["segments"][1]["shots"][0]["fields"]["contract.stop"] = compile_manifest._sha("回身")
    report = compile_manifest.diff(_manifest(), cur)

    assert report["reused"] == [1]
    assert [row["index"] for row in report["recompiled"]] == [2]
    assert "镜 3" in report["recompiled"][0]["reasons"][0]
    assert "contract.stop" in report["recompiled"][0]["reasons"][0]


def test_upstream_first_appearance_change_marks_downstream_as_cascade():
    cur = json.loads(json.dumps(_manifest()))
    # 上游第 2 镜改成让 CHR-002 出场：它自己的镜变了（算重编），
    # 而下游段里 CHR-002 从「首现（全锁）」变成「复现（短锁）」——这一段才叫级联
    cur["segments"][0]["shots"][1]["fp"] = "b2"
    cur["segments"][0]["shots"][1]["fields"]["contract.subject"] = compile_manifest._sha("CHR-002")
    cur["segments"][0]["codes"] = ["CHR-001", "SCN-001", "CHR-002"]
    cur["segments"][0]["first"] = ["CHR-001", "SCN-001", "CHR-002"]
    cur["segments"][1]["first"] = []
    report = compile_manifest.diff(_manifest(), cur)

    assert [row["index"] for row in report["recompiled"]] == [1, 2]
    assert [row["index"] for row in report["cascaded"]] == [2]
    assert any(str(row["reasons"]).startswith("['级联：") for row in report["recompiled"])


def test_global_change_recompiles_everything_with_reason():
    cur = json.loads(json.dumps(_manifest()))
    cur["global"]["style"] = "s2"
    report = compile_manifest.diff(_manifest(), cur)

    assert [row["index"] for row in report["recompiled"]] == [1, 2]
    assert "画风锁 STYLE 变了" in report["global_changed"]


def test_first_run_is_not_reported_as_reuse():
    report = compile_manifest.diff(None, _manifest())
    assert report["first_run"] and len(report["recompiled"]) == 2 and not report["reused"]
    assert "首次编译" in compile_manifest.summary_line(report)


def test_segment_removal_is_reported_as_structure():
    cur = json.loads(json.dumps(_manifest()))
    cur["segments"] = cur["segments"][:1]
    report = compile_manifest.diff(_manifest(), cur)
    assert any("这一段没了" in row["reasons"][0] for row in report["recompiled"])


# ───────────────────── B. 端到端（golden 副本） ─────────────────────

@pytest.fixture()
def project(tmp_path):
    """golden 副本 + 把 `_meta.segment_sources` 按当前剧本重新盖章。

    golden 的模型是历史快照，来源哈希与 scripts 已经对不上（存量 fixture 事实）；
    盖章只改这一处台账字段，不动任何创作内容——下面「不变时逐字节等于 golden」正是在
    验这一点：盖完章重编译出来的产物必须与 golden 的 prompts 完全一致。
    """
    proj = str(tmp_path / "drama")
    shutil.copytree(GOLDEN, proj)
    model, err = core.load_model(proj, 1)
    assert not err
    core._stamp_segment_sources(model)
    core.write_atomic(core.model_path(proj, 1),
                      json.dumps(model, ensure_ascii=False, indent=2) + "\n")
    return proj


def _seg_hashes(path):
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    _preamble, blocks = compile_manifest.split_segments(text)
    return {i: hashlib.sha256(block.encode("utf-8")).hexdigest() for i, block in blocks}


def _prompt(proj):
    with open(core.prompt_path(proj, 1), encoding="utf-8", newline="") as f:
        return f.read()


def _apply(proj, patch_path=None):
    ok, diags, _target = core.apply_model(proj, 1, patch_path, changed_only=True)
    return ok, diags, compile_manifest.last_report(proj, 1) or {}


def test_first_incremental_compile_reproduces_golden_bytes(project):
    ok, diags, report = _apply(project)
    assert ok, [d["message"] for d in diags if d["level"] == "FAIL"]
    assert report["first_run"] and not report["reused"] and len(report["recompiled"]) == 6
    # 验收 3：台账从零建起的这一次编译，产物与 golden 逐字节一致
    with open(os.path.join(GOLDEN, "prompts", "ep-001.md"), encoding="utf-8", newline="") as f:
        golden = f.read()
    assert _prompt(project) == golden


def test_no_change_reuses_all_segments_and_keeps_bytes(project):
    _apply(project)
    before = _prompt(project)
    before_seg = _seg_hashes(core.prompt_path(project, 1))

    ok, diags, report = _apply(project)
    assert ok
    assert report["reused"] == [1, 2, 3, 4, 5, 6] and not report["cascaded"]
    assert _prompt(project) == before
    assert _seg_hashes(core.prompt_path(project, 1)) == before_seg


def test_shot_change_recompiles_only_its_segment(project):
    _apply(project)
    before_seg = _seg_hashes(core.prompt_path(project, 1))

    model, _err = core.load_model(project, 1)
    patch = {"shots": {"5": dict(model["shots"]["5"],
                                 start="lifts his hand to the sheathed blade")}}
    patch_path = os.path.join(project, "patch.json")
    with open(patch_path, "w", encoding="utf-8") as f:
        json.dump(patch, f, ensure_ascii=False)

    ok, diags, report = _apply(project, patch_path)
    assert ok, [d["message"] for d in diags if d["level"] == "FAIL"]
    assert [row["index"] for row in report["recompiled"]] == [2]
    assert report["reused"] == [1, 3, 4, 5, 6]
    assert "镜 5" in report["recompiled"][0]["reasons"][0]
    assert "contract.start" in report["recompiled"][0]["reasons"][0]
    # 验收 1：其它段输出哈希不变（含前言）
    after_seg = _seg_hashes(core.prompt_path(project, 1))
    assert all(before_seg[i] == after_seg[i] for i in (1, 3, 4, 5, 6))
    assert before_seg[2] != after_seg[2]


def test_asset_edit_cascades_but_spares_segments_that_use_full_lock(project):
    _apply(project)
    before_seg = _seg_hashes(core.prompt_path(project, 1))

    asset = os.path.join(project, "assets", "人物提示词.md")
    with open(asset, encoding="utf-8", newline="") as f:
        raw = f.read()
    old = "Lin Wan: low black bun with a wooden hairpin; oval face, defined jaw; moon-white cross-collar robe."
    new = "Lin Wan: low black bun with a wooden hairpin; oval face, narrow jaw; moon-white cross-collar robe."
    assert old in raw
    with open(asset, "w", encoding="utf-8", newline="") as f:
        f.write(raw.replace(old, new, 1))

    ok, _diags, report = _apply(project)
    assert ok
    # 段 1 用的是全锁（首现），短锁改了与它无关 → 复用；其余段读短锁 → 级联重编
    assert report["reused"] == [1]
    assert [row["index"] for row in report["cascaded"]] == [2, 3, 4, 5, 6]
    assert "assets" in report["cascaded"][0]["reasons"][0]
    after_seg = _seg_hashes(core.prompt_path(project, 1))
    assert before_seg[1] == after_seg[1]
    assert all(before_seg[i] != after_seg[i] for i in (2, 3, 4, 5, 6))


def test_gates_still_run_in_full_under_changed_only(project):
    _apply(project)
    ok_inc, diags_inc, _rep = _apply(project)
    assert ok_inc

    model, _err = core.load_model(project, 1)
    ok_full, diags_full, _target = core.compile_model(project, 1, model, changed_only=False)
    assert ok_full
    # 门禁的判定与数量都不因「没改」而减少：同一份产物上诊断集合必须一致
    assert {d["code"] for d in diags_inc} == {d["code"] for d in diags_full}
    assert len(diags_inc) == len(diags_full)


def test_tampered_artifact_is_reported_and_rebuilt_from_ledger(project):
    """产物被外部改过：不复用那段旧字节，按台账重编，并如实记一条缺口。"""
    _apply(project)
    prompt_path = core.prompt_path(project, 1)
    with open(prompt_path, encoding="utf-8", newline="") as f:
        text = f.read()
    start = text.index("## 段 2 · ")
    end = text.index("## 段 3 · ")
    tampered = text[:start] + "## 段 2 · 6s\n\n（有人手改了这一整段）\n\n" + text[end:]
    with open(prompt_path, "w", encoding="utf-8", newline="") as f:
        f.write(tampered)

    _ok, _diags, report = _apply(project)
    assert report["gaps"], "产物被手改后必须留下缺口记录，而不是静默复用"
    assert 2 not in report["reused"]
    # 重编结果回到台账那一版：手改的内容不该被当成「新版」留下来
    assert "（有人手改了这一整段）" not in _prompt(project)


# ───────────────────── C. 默认关闭 ─────────────────────

def test_changed_only_is_off_by_default(project):
    ok, _diags, _target = core.apply_model(project, 1, None)
    assert ok
    assert not os.path.exists(compile_manifest.manifest_path(project)), \
        "默认路径不该建台账：升级前行为必须一个字节都不变"
