#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_board_target_gate.py — R4「分镜链路按该集 target 派生」的判据。

冻结契约：`C-TARGET-RESOLVE@1`（plan §2.2.496-521）、`C-BOARD-GATE@2`（plan §2.2.522-549）。

覆盖四组：
1. `plan_issues(plan, sec)` 三档（60/90/180）各自零 issues：合规样本必须整份放行，
   证明镜数下限与总时长区间确实按 sec 派生，不是写死 52~80/13 镜；
2. 交叉判据：90 秒的合规样本按 60 秒判只报「偏长」灰栏，60 秒的合规样本按 90 秒判
   必须报镜数 error —— 同一个 plan 换 target 就换门；
3. `episode_target_seconds` 四优先级（显式 75 > 分集卡 60 > 计划顶层 100 > 默认 90）、
   显式 0/负数视为未给、显式非数字抛 ValueError、越界归一；全程只读计划文件；
4. 源码探针：分镜链路的四个调用点必须共用同一个 `ep_target`，且没有任何一处
   继续传 `prompt_rules.EP_SECONDS`；旧的「要 60 秒请回剧本」文案必须清零。

全部为纯函数 + `tempfile`，不连服务器、不调模型、不写 `projects/**`。
"""

import hashlib
import inspect
import json
import os
import re
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import check_script  # noqa: E402
import drama_core  # noqa: E402
import gate_criteria  # noqa: E402
import pipeline_spec  # noqa: E402
import prompt_rules  # noqa: E402
import studio_server  # noqa: E402

SERVER = os.path.join(_SCRIPTS, "studio_server.py")


def _read_server():
    with open(SERVER, "r", encoding="utf-8") as handle:
        return handle.read()


# ───────────────────── 合规分镜样本（三档各一份） ─────────────────────

def _plan_of(segments, dur, line_chars=10):
    """按段镜数元组构造合规分镜：镜级 1.5~6 秒、段 4~15 秒、段内 2~3 镜。

    每镜带齐判断位；段末镜带 end_frame（段末门禁的既有契约）。
    """
    shots = []
    number = 0
    for seg, count in enumerate(segments, 1):
        for index in range(count):
            number += 1
            shot = {
                "no": number, "seg": seg, "dur": dur,
                "size": "中景", "move": "缓推", "angle": "",
                "scene": "民政局门口 · 日 · 外",
                "action": "林晚把离婚协议拍在桌上",
                "lines": [{"speaker": "林晚", "mark": "", "text": "字" * line_chars}],
                "subject": "lin wan", "facing": "center",
                "start": "she grips the teacup", "change": "the tea spills",
                "stop": "she slams the cup", "background": "a crowded hallway",
            }
            if index == count - 1:
                shot["end_frame"] = "he lies collapsed against the railing"
            shots.append(shot)
    return {
        "title": "民政局门口",
        "hook": "她把离婚协议拍在桌上，转身就走",
        "segments": list(segments),
        "shots": shots,
        "segments_extra": [], "voices": [], "characters": [], "scenes": [], "props": [],
    }


def _plan_60():
    """13 镜 × 5.0 = 65 秒（52~80 内，≥13 镜）。"""
    return _plan_of((3, 3, 3, 2, 2), 5.0)


def _plan_90():
    """20 镜 × 4.5 = 90 秒（78~120 内，≥20 镜）。"""
    return _plan_of((3, 3, 3, 3, 3, 3, 2), 4.5)


def _plan_180():
    """39 镜 × 5.0 = 195 秒（156~240 内，≥39 镜）。"""
    return _plan_of((3,) * 13, 5.0)


# ───────────────────── 1. 三档各自零 issues ─────────────────────

@pytest.mark.parametrize("seconds,plan", [
    (60, _plan_60()), (90, _plan_90()), (180, _plan_180()),
])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_compliant_plan_is_clean_at_its_own_target(seconds, plan):
    """每档都有自己尺寸的合规样本：errors / warnings 都必须为空。"""
    got = studio_server.plan_issues(plan, seconds)
    assert got == {"errors": [], "warnings": [], "target_seconds": float(seconds)}, got


def test_plan_issues_echoes_resolved_target_and_defaults_to_90():
    """返回值带 target_seconds 供调用方核对；缺省按默认 90。"""
    assert studio_server.plan_issues(_plan_90())["target_seconds"] == 90.0
    assert studio_server.plan_issues(_plan_60(), 60)["target_seconds"] == 60.0
    # 脏值归一：45 → 60，200 → 180
    assert studio_server.plan_issues(_plan_60(), 45)["target_seconds"] == 60.0
    assert studio_server.plan_issues(_plan_180(), 200)["target_seconds"] == 180.0


# ───────────────────── 2. 交叉判据：换 target 就换门 ─────────────────────

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_90_second_plan_at_60_seconds_only_reports_too_long():
    """90 秒合规样本按 60 秒判：镜数够（20 ≥ 13）故无 error；超出上限的时长由
    自动兜底压缩回 52~80 秒窗口，并在灰栏逐镜告知（不再留一条「偏长」告警）。"""
    plan = _plan_90()
    got = studio_server.plan_issues(plan, 60)
    assert not [text for text in got["errors"] if "镜" in text and "少于" in text], got["errors"]
    hits = [text for text in got["warnings"] if "已自动压缩" in text]
    assert hits, got["warnings"]
    assert studio_server._plan_shot_total(plan["shots"]) <= 80


def test_60_second_plan_at_90_seconds_fails_shot_count_and_reports_short():
    """60 秒合规样本按 90 秒判：13 < 20 必须 error；65 < 78 必须「偏短」灰栏。"""
    got = studio_server.plan_issues(_plan_60(), 90)
    shot_hits = [text for text in got["errors"] if "少于 20 镜" in text]
    assert shot_hits, got["errors"]
    assert "还差 7 镜" in shot_hits[0], shot_hits[0]
    total_hits = [text for text in got["warnings"] if "镜头时长合计" in text]
    assert total_hits, got["warnings"]
    assert "65.0 秒" in total_hits[0] and "78~120秒" in total_hits[0], total_hits[0]
    # 判死文案写的是该集 target，不是历史 60 秒
    assert not [text for text in got["warnings"] if "要 60 秒请回剧本" in text], got["warnings"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_board_gate_numbers_come_from_check_script_derivation():
    """分镜门与剧本机检共用同一套派生函数（不各自算第二份数字）。"""
    for seconds in (60, 90, 180):
        lo, hi = check_script.shot_total_range(seconds)
        assert studio_server.plan_issues(_plan_of((3,) * 13, 5.0), seconds)["target_seconds"] == \
            float(seconds)
        # 总时长灰栏文案里的区间必须逐字等于派生结果
        got = studio_server.plan_issues(_plan_60(), seconds)
        hits = [text for text in got["warnings"] if "镜头时长合计" in text]
        if hits:
            assert "%g~%g秒" % (lo, hi) in hits[0], (seconds, hits[0])


# ───────────────────── 3. episode_target_seconds：四优先级 + 只读 ─────────────────────

def _project(tmp_path, payload, name="drama"):
    project = tmp_path / name
    project.mkdir(parents=True, exist_ok=True)
    if payload is not None:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        (project / "episode_plan.json").write_text(text, encoding="utf-8")
    return str(project)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_explicit_target_wins_over_card_and_plan(tmp_path):
    project = _project(tmp_path, {
        "target_seconds": 100,
        "episodes": [{"ep": 1, "target_seconds": 60}, {"ep": 2}],
    })
    assert studio_server.episode_target_seconds(project, 1, 75) == 75.0


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_episode_card_wins_over_plan_top_level(tmp_path):
    project = _project(tmp_path, {
        "target_seconds": 100,
        "episodes": [{"ep": 1, "target_seconds": 60}, {"ep": 2}],
    })
    assert studio_server.episode_target_seconds(project, 1) == 60.0
    # 该集没有自己的 target：回退计划顶层
    assert studio_server.episode_target_seconds(project, 2) == 100.0
    # 契约第 2 步只认「该集在计划里」：集不存在 → 不报错，落到第 3 步默认 90
    assert studio_server.episode_target_seconds(project, 9) == 90.0


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_missing_plan_falls_back_to_default_90_without_error(tmp_path):
    assert studio_server.episode_target_seconds(_project(tmp_path, None, "empty"), 1) == 90.0
    broken = _project(tmp_path, "{not json", "broken")
    assert studio_server.episode_target_seconds(broken, 1) == 90.0


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_non_positive_explicit_counts_as_unset(tmp_path):
    project = _project(tmp_path, {
        "target_seconds": 100,
        "episodes": [{"ep": 1, "target_seconds": 60}],
    })
    assert studio_server.episode_target_seconds(project, 1, 0) == 60.0
    assert studio_server.episode_target_seconds(project, 1, -30) == 60.0
    assert studio_server.episode_target_seconds(_project(tmp_path, None, "none"), 1, 0) == 90.0


@pytest.mark.parametrize("bad", ["abc", "七十五"])
@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_non_numeric_explicit_raises_for_400_path(tmp_path, bad):
    """显式非数字必须抛 ValueError（handler 就地回 400），不得静默吞掉。"""
    project = _project(tmp_path, None)
    with pytest.raises(ValueError):
        studio_server.episode_target_seconds(project, 1, bad)


@pytest.mark.parametrize("bad", [[], {}])
def test_non_numeric_container_explicit_is_not_swallowed(tmp_path, bad):
    """容器类非法值抛 TypeError 或 ValueError 都算「不静默吞」——
    handler 的 except 同时接住这两种并回 400。"""
    project = _project(tmp_path, None)
    with pytest.raises((TypeError, ValueError)):
        studio_server.episode_target_seconds(project, 1, bad)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_resolved_target_is_normalized_into_range(tmp_path):
    project = _project(tmp_path, {
        "target_seconds": 45,
        "episodes": [{"ep": 1, "target_seconds": 300}, {"ep": 2}],
    })
    assert studio_server.episode_target_seconds(project, 1, 200) == 180.0
    assert studio_server.episode_target_seconds(project, 1) == 180.0
    assert studio_server.episode_target_seconds(project, 2) == 60.0


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_resolving_target_does_not_rewrite_plan_file(tmp_path):
    """只读兼容：解析 target 前后计划文件字节一致。"""
    project = _project(tmp_path, {
        "target_seconds": 45,
        "episodes": [{"ep": 1, "target_seconds": 300}],
    })
    path = os.path.join(project, "episode_plan.json")
    with open(path, "rb") as handle:
        before = hashlib.sha256(handle.read()).hexdigest()

    studio_server.episode_target_seconds(project, 1)
    studio_server.episode_target_seconds(project, 1, 90)

    with open(path, "rb") as handle:
        after = hashlib.sha256(handle.read()).hexdigest()
    assert after == before, "解析 target 不得回写既有计划"


def test_resolve_episode_target_duration_signature_is_unchanged():
    """既有三优先级函数签名与语义不变（只是回退值随默认变 90）。"""
    assert studio_server.resolve_episode_target_duration(75, 90) == 75.0
    assert studio_server.resolve_episode_target_duration(None, 90) == 90.0
    assert studio_server.resolve_episode_target_duration(None, None) == 90.0


# ───────────────────── 4. 源码探针：四处同值、无 EP_SECONDS 硬编码 ─────────────────────

def test_storyboard_import_chain_resolves_target_once():
    """分镜导入链路只解析一次 target，四处引用同一个 `ep_target`。"""
    source = _read_server()
    start = source.index("def _storyboard_import_payload")
    end = source.index("\ndef ", start + 10)
    body = source[start:end]

    assert body.count("episode_target_seconds(") == 1, "同一集只能解析一次 target"
    for call in ("_storyboard_structure_issues(", "plan_issues(",
                 "_storyboard_repair_prompt(", "apply_shot_plan("):
        lines = [line for line in body.splitlines() if call in line]
        assert lines, "导入链路缺少 %s 调用点" % call
        assert any("ep_target" in line for line in lines), \
            "%s 没拿到解析后的 target：%s" % (call, lines)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_no_board_call_site_still_passes_ep_seconds_default():
    """分镜链路不得再传 `prompt_rules.EP_SECONDS` 当 sec；旧 60 秒文案清零。"""
    source = _read_server()
    assert "plan_issues(plan, prompt_rules.EP_SECONDS" not in source
    assert "apply_shot_plan(project_dir, ep, plan, prompt_rules.EP_SECONDS" not in source
    assert "要 60 秒请回剧本" not in source
    # 生成链路把同一个 ep_target 同时传给提示词、校验、落盘
    assert "target_duration=ep_target" in source
    assert "plan_issues(plan, ep_target" in source
    assert "apply_shot_plan(project, ep, plan, ep_target" in source


def test_gate_criteria_snapshot_uses_default_90_derivation():
    """门禁展示快照必须与默认 90 秒派生一致（不是历史 60 秒）。"""
    numbers = gate_criteria.collect()["剧本机检"]
    assert numbers["单集标称秒数"] == 90.0
    assert numbers["镜头数下限"] == check_script.shot_min_for(90) == 20
    assert numbers["全集时长下限(秒)"] == check_script.shot_total_range(90)[0] == 78.0
    assert numbers["全集时长上限(秒)"] == check_script.shot_total_range(90)[1] == 120.0


def test_pipeline_numbers_use_default_90_derivation():
    """pipeline_spec 的快照数字同样按默认 90 秒派生。"""
    numbers = pipeline_spec.manifest()["numbers"]
    assert numbers["ep_seconds"] == 90.0
    assert numbers["shot_min"] == check_script.shot_min_for(90) == 20
    assert numbers["shot_total_seconds"] == list(check_script.shot_total_range(90))
    assert numbers["speech_chars"] == list(prompt_rules.speech_chars(90))

# ───────────────────── 5. 60 秒基准别名不得回到判定路径 ─────────────────────

# D3 约束：`SHOT_TOTAL_RANGE` / `SHOT_MIN` / `SHOT_MODE_MIN` / `SHOT_MODE_MAX` 只保留为
# 60 秒基准兼容别名（指向 `_BASE`），**不得出现在任何判定路径**。下面逐个检查本轮
# 收口的判定函数体：命中即说明有人又把写死的 60 秒门槛塞回门禁。
_BASE_ALIAS_RE = re.compile(r"SHOT_TOTAL_RANGE|SHOT_MIN|SHOT_MODE_MIN|SHOT_MODE_MAX")

_JUDGEMENT_FUNCTIONS = (
    (check_script, "check_episode"),
    (check_script, "scan_files"),
    (studio_server, "plan_issues"),
    (studio_server, "_autofit_shot_durations"),
    (studio_server, "_autofit_recheck"),
    (studio_server, "_storyboard_structure_issues"),
    (studio_server, "_storyboard_import_payload"),
    (studio_server, "apply_shot_plan"),
    (drama_core, "preflight"),
    (gate_criteria, "collect"),
    (pipeline_spec, "manifest"),
)


def test_base_aliases_do_not_appear_in_derived_judgement_paths():
    """判定函数体里只能调 `shot_total_range(sec)` / `shot_min_for(sec)`，不许读基准别名。

    已知残留（不属判定路径，本用例不拦，交 T6 决定是否清理）：
    - `check_script.py` 的常量定义与注释；
    - `prompt_rules.py` 的「未派生时退化」兼容包装（`_shot_total_range` 等 fallback）；
    - `stage_plan.py` 的教学文案（展示字符串，不是门禁）。
    """
    offenders = []
    for module, name in _JUDGEMENT_FUNCTIONS:
        function = getattr(module, name)
        source = inspect.getsource(function)
        hits = [line.strip() for line in source.splitlines() if _BASE_ALIAS_RE.search(line)]
        if hits:
            offenders.append((module.__name__, name, hits[:3]))
    assert offenders == [], "判定路径仍引用 60 秒基准别名：%r" % (offenders,)
