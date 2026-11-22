"""C-CLOSURE@1 / C-CHARS-BASIS@1 回归：切分修复器（时长归一器）与 validate_plan 硬门。

覆盖任务 T1 的六类行为：
1. 合并字段取值规则（首/末条目契约字段、state_rank 最高级、major_beats 追加、
   boundary_ordinal、source_spans 拼接）；
2. 复活拆分（过载集在故事理由成立的 reject 断点处切开；banned 理由不复活）；
3. 幂等（修复后再次执行结果一致、warnings 不重复）；
4. 脏值跳过（estimated_seconds 为 NaN/None/inf/非数不中断修复）；
5. 硬门触发（validate_plan 折算时长 < 60 秒 → error；对外文案为原料字数口径）；
6. 硬门不触发（纯比例失衡且最小集 ≥ 60 秒 → 保持 warning）；
7. 容量行原料区间（chars_floor/chars_ceiling 按该集 target 派生，非法输入回 0）。
"""
import copy
import math
import os
import sys

sys.path.insert(0, "scripts")

import episode_plan


def _episode(ep, spans, estimated, **overrides):
    """一集的最小形态：键集与 build_plan_from_boundaries 的机械切分输出一致。"""
    row = {
        "ep": ep,
        "episode_id": "EP-%03d" % ep,
        "target_seconds": 90.0,
        "source_spans": spans,
        "major_beats": ["第 %d 集主事件" % ep, "第 %d 集反制" % ep],
        "characters": [],
        "props": [],
        "estimated_seconds": estimated,
        "confidence": "boundary_split",
        "warnings": [],
        "boundary_ordinal": ep * 10,
        "title": "第 %d 集标题" % ep,
        "entering_state": "第 %d 集进入状态" % ep,
        "hook": "第 %d 集集尾钩子" % ep,
        "goal": "第 %d 集主角目标" % ep,
        "opposition": "第 %d 集具体阻力" % ep,
        "first_strategy": "第 %d 集首次策略" % ep,
        "turn": "第 %d 集反制与换策" % ep,
        "local_payoff": "第 %d 集局部兑现" % ep,
        "exit_state": "第 %d 集出口状态" % ep,
        "next_episode_first_action": "第 %d 集之后的第一个动作" % ep,
        "state_from": "第 %d 集起始状态" % ep,
        "state_to": "第 %d 集结束状态" % ep,
        "state_rank": "R1" if ep % 2 else "R2",
        "counterfactual": "如果没有这一处不可逆状态变化",
        "rejected_alternative": "第 %d 集备选断点" % ep,
        "one_sentence_recall": "第 %d 集一句话回顾" % ep,
    }
    row.update(overrides)
    return row


def _span(chapter, start, end):
    return {"chapter": chapter, "start_line": start, "end_line": end,
            "source_refs": ["CH-%03d" % chapter]}


def _reject_boundary(ordinal, chapter, at_line,
                     reason="这一处与相邻目标属于同一动作，切开只会重复交代"):
    return {"ordinal": ordinal, "chapter": chapter, "at_line": at_line,
            "decision": "reject", "reject_reason": reason}


# ── 1. 合并字段取值规则 ──────────────────────────────────────────────────────

def test_merge_moves_first_and_last_contract_fields():
    episodes = [
        _episode(1, [_span(1, 1, 5)], 30.0),      # 折算 30 秒，过短
        _episode(2, [_span(1, 6, 14)], 100.0),    # 30+100=130 ≤ 198 → 并入下一集
        _episode(3, [_span(1, 15, 20)], 120.0),
    ]
    result = episode_plan.normalize_episode_durations(episodes, [], 3000.0, 90.0)

    assert len(result) == 2
    merged = result[0]
    # 首个被并入条目（原第 1 集）出 entering_state/goal/opposition/first_strategy/title
    assert merged["title"] == "第 1 集标题"
    assert merged["entering_state"] == "第 1 集进入状态"
    assert merged["goal"] == "第 1 集主角目标"
    assert merged["opposition"] == "第 1 集具体阻力"
    assert merged["first_strategy"] == "第 1 集首次策略"
    # 最后一个被并入条目（原第 2 集）出 exit_state/hook/next_episode_first_action/
    # state_from/state_to
    assert merged["exit_state"] == "第 2 集出口状态"
    assert merged["hook"] == "第 2 集集尾钩子"
    assert merged["next_episode_first_action"] == "第 2 集之后的第一个动作"
    assert merged["state_from"] == "第 2 集起始状态"
    assert merged["state_to"] == "第 2 集结束状态"
    # state_rank 取被并入条目中的最高级：R1(第 1 集) vs R2(第 2 集) → R2
    assert merged["state_rank"] == "R2"
    # 被吞并条目的 turn/local_payoff 追加进合并集 major_beats
    assert merged["major_beats"] == [
        "第 2 集主事件", "第 2 集反制",
        "第 1 集主事件", "第 1 集反制",
        "第 1 集反制与换策", "第 1 集局部兑现",
    ]
    assert merged["boundary_ordinal"] == 20
    # source_spans 为被并集间区间的拼接（不重不漏），折算时长可加
    assert merged["source_spans"] == [_span(1, 1, 5), _span(1, 6, 14)]
    assert merged["estimated_seconds"] == 130.0
    assert any("duration_normalized: 第1集原料约1000字，低于单集下限，已并入第2集" in text
               for text in merged["warnings"])
    # 修复后重排为连续编号
    assert [row["ep"] for row in result] == [1, 2]
    assert [row["episode_id"] for row in result] == ["EP-001", "EP-002"]
    assert result[1]["estimated_seconds"] == 120.0


def test_merge_falls_back_to_previous_episode_when_next_would_overload():
    episodes = [
        _episode(1, [_span(1, 1, 10)], 100.0),
        _episode(2, [_span(1, 11, 18)], 30.0),    # 30+180=210 > 198 → 改并前一集
        _episode(3, [_span(1, 19, 30)], 180.0),
    ]
    result = episode_plan.normalize_episode_durations(episodes, [], 3000.0, 90.0)

    assert len(result) == 2
    merged = result[0]
    # 前一集保留 entering 侧字段；末条目（被吞的第 2 集）出 exit 侧字段
    assert merged["title"] == "第 1 集标题"
    assert merged["entering_state"] == "第 1 集进入状态"
    assert merged["exit_state"] == "第 2 集出口状态"
    assert merged["boundary_ordinal"] == 20
    assert merged["source_spans"] == [_span(1, 1, 10), _span(1, 11, 18)]
    assert merged["estimated_seconds"] == 130.0
    assert any("duration_normalized: 第2集原料约1000字，低于单集下限，已并入第1集" in text
               for text in merged["warnings"])
    assert result[1]["estimated_seconds"] == 180.0


# ── 2. 复活拆分 ──────────────────────────────────────────────────────────────

def test_overload_episode_revives_reject_boundary_to_split():
    episodes = [_episode(1, [_span(1, 1, 20)], 250.0)]
    boundaries = [_reject_boundary(7, 1, 10)]
    result = episode_plan.normalize_episode_durations(episodes, boundaries, 3000.0, 90.0)

    assert len(result) == 2
    front, back = result
    # 拆分点落在 used 行数中点附近：[1..10] / [11..20]，折算时长按行数比例分配
    assert front["source_spans"] == [_span(1, 1, 10)]
    assert back["source_spans"] == [_span(1, 11, 20)]
    assert front["estimated_seconds"] == 125.0
    assert back["estimated_seconds"] == 125.0
    assert back["boundary_ordinal"] == 7
    assert [row["ep"] for row in result] == [1, 2]
    for row in result:
        assert any("duration_normalized: 第1集原料过载，已在第10行复活断点拆分" in text
                   for text in row["warnings"])
    # 契约：除兜底情形外，每集折算时长 ∈ [60.0, 198.0]
    assert 60.0 <= front["estimated_seconds"] <= 198.0
    assert 60.0 <= back["estimated_seconds"] <= 198.0


def test_banned_reject_reason_is_not_revived():
    episodes = [_episode(1, [_span(1, 1, 20)], 250.0)]
    boundaries = [_reject_boundary(7, 1, 10, reason="这一段够 90 秒")]
    result = episode_plan.normalize_episode_durations(episodes, boundaries, 3000.0, 90.0)

    assert len(result) == 1
    assert result[0]["estimated_seconds"] == 250.0
    assert any("没有可复活的 reject 断点" in text for text in result[0]["warnings"])


# ── 3. 幂等 ──────────────────────────────────────────────────────────────────

def test_normalizer_is_idempotent():
    episodes = [
        _episode(1, [_span(1, 1, 5)], 30.0),      # 过短 → 并入下一集（超载）
        _episode(2, [_span(1, 6, 30)], 240.0),    # 合并后 270 → 复活拆分
        _episode(3, [_span(1, 31, 40)], 120.0),
    ]
    boundaries = [_reject_boundary(7, 1, 15)]
    first = episode_plan.normalize_episode_durations(episodes, boundaries, 3000.0, 90.0)
    snapshot = copy.deepcopy(first)

    second = episode_plan.normalize_episode_durations(first, boundaries, 3000.0, 90.0)

    assert second == snapshot
    # 修复不动点：所有集折算时长落回区间
    assert all(60.0 <= row["estimated_seconds"] <= 198.0 for row in second)


# ── 4. 脏值跳过 ──────────────────────────────────────────────────────────────

def test_dirty_estimated_seconds_are_skipped_without_breaking_repair():
    # NaN 不能用 == 断言（NaN == NaN 恒 False），单独由
    # test_nan_duration_survives_original_value 覆盖。
    for dirty in (None, float("inf"), "abc"):
        episodes = [
            _episode(1, [_span(1, 1, 10)], dirty),
            _episode(2, [_span(1, 11, 15)], 30.0),
            _episode(3, [_span(1, 16, 24)], 100.0),
        ]
        result = episode_plan.normalize_episode_durations(episodes, [], 3000.0, 90.0)

        # 不抛异常；脏值集按「无有效时长」跳过、原值不被改写；相邻正常集照常修复
        assert len(result) == 2
        assert result[0]["estimated_seconds"] == dirty
        merged = result[1]
        assert merged["estimated_seconds"] == 130.0
        assert merged["source_spans"] == [_span(1, 11, 15), _span(1, 16, 24)]


def test_nan_duration_survives_original_value():
    episodes = [
        _episode(1, [_span(1, 1, 10)], float("nan")),
        _episode(2, [_span(1, 11, 15)], 30.0),
        _episode(3, [_span(1, 16, 24)], 100.0),
    ]
    result = episode_plan.normalize_episode_durations(episodes, [], 3000.0, 90.0)

    assert math.isnan(result[0]["estimated_seconds"])
    assert [row["ep"] for row in result] == [1, 2]


# ── 5/6. validate_plan 硬门 ──────────────────────────────────────────────────

def _plan_with_episodes(text, episodes):
    """最小可过既有校验的 plan：schema/指纹/覆盖/契约字段/state_changes 全部自洽。

    capacity_hint 显式给定 per_ep_chars=900：折算时长 = chars ÷ (900 ÷ 90)
    = chars ÷ 10，便于精确控制触发/不触发。
    """
    return {
        "schema_version": episode_plan.SCHEMA_VERSION,
        "episodes": episodes,
        "episode_count": len(episodes),
        "source_index": episode_plan.chapter_index(text),
        "source_hash": episode_plan.source_hash(text),
        "target_seconds": 90,
        "capacity_hint": {"per_ep_chars": 900, "per_ep_chars_hi": 1800},
        "state_changes": [
            {"ordinal": i, "change": "第 %d 集出口状态" % i,
             "evidence": "第 %d 集证据" % i, "hook": "第 %d 集钩子" % i}
            for i in range(1, len(episodes) + 1)
        ],
    }


def _source_text(total_lines):
    lines = ["第1章" + ("字" * 47)]
    lines.extend("字" * 50 for _ in range(total_lines - 1))  # 每行去空白 50 字
    return "\n".join(lines)


def test_validate_gate_flags_derived_seconds_below_minimum():
    text = _source_text(28)
    episodes = [
        _episode(1, [_span(1, 1, 10)], 50.0),     # 500 字 → 折算 50 秒 < 60
        _episode(2, [_span(1, 11, 28)], 90.0),    # 900 字 → 折算 90 秒；比例 1.8 不触发失衡
    ]
    result = episode_plan.validate_plan(_plan_with_episodes(text, episodes), text)

    assert not result["ok"]
    assert any("第 1 集原料约 500 字，低于单集下限 600 字：与相邻集合并" in error
               for error in result["errors"]), result["errors"]
    # 升级为 error 的同一问题不再以 warning 形式出现
    assert not any("低于单集下限" in warning for warning in result["warnings"])


def test_validate_gate_flags_imbalance_with_tiny_minimum_episode():
    text = _source_text(50)
    episodes = [
        _episode(1, [_span(1, 1, 10)], 50.0),     # 500 字 → 折算 50 秒
        _episode(2, [_span(1, 11, 50)], 200.0),   # 2000 字 → 比例 4.0 且最小集 < 60
    ]
    result = episode_plan.validate_plan(_plan_with_episodes(text, episodes), text)

    assert not result["ok"]
    assert any("第 1 集原料约 500 字，低于单集下限 600 字，且集间失衡 4.0 倍" in error
               for error in result["errors"]), result["errors"]


def test_validate_gate_keeps_pure_imbalance_as_warning():
    text = _source_text(44)
    episodes = [
        _episode(1, [_span(1, 1, 14)], 70.0),     # 700 字 → 折算 70 秒 ≥ 60
        _episode(2, [_span(1, 15, 44)], 150.0),   # 1500 字 → 比例 2.14 > 2
    ]
    result = episode_plan.validate_plan(_plan_with_episodes(text, episodes), text)

    assert result["ok"], result["errors"]
    assert any("episode_imbalance" in warning for warning in result["warnings"])
    assert not any("低于单集下限" in error for error in result["errors"])

# ── 7. 容量行原料区间（C-CHARS-BASIS@1）──────────────────────────────────────

def test_capacity_report_rows_expose_chars_floor_and_ceiling():
    """容量行附带 chars_floor/chars_ceiling，前端可零换算对照。

    per_ep_chars=900、target=90：floor = round(900×60÷90) = 600，
    ceiling = round(900×180×1.1÷90) = 1980；chars = used 行数 × 每行 50 字。
    """
    text = _source_text(30)
    episodes = [
        _episode(1, [_span(1, 1, 10)], 50.0),     # 500 字 → 折算 50 秒 < 60
        _episode(2, [_span(1, 11, 20)], 90.0),    # 500 字；两集均低于 floor
    ]
    report = episode_plan.episode_capacity_report(
        _plan_with_episodes(text, episodes), text)

    rows = {row["ep"]: row for row in report["episodes"]}
    for row in rows.values():
        assert row["chars_floor"] == 600
        assert row["chars_ceiling"] == 1980
    # 前端异常判定口径：chars < floor → warn；ceiling 恒为非负 int
    assert rows[1]["chars"] == 500
    assert rows[1]["chars"] < rows[1]["chars_floor"]
    assert rows[1]["chars_ceiling"] > 0


def test_chars_floor_ceiling_fall_back_to_zero_on_illegal_input():
    """per_ep / row_target 非法（≤0）时两字段为 0，前端不渲染对照区间。"""
    plan = {
        "episodes": [_episode(1, [_span(1, 1, 5)], 50.0)],
        "target_seconds": 90,
        "capacity_hint": {"per_ep_chars": 0, "per_ep_chars_hi": 0},
        "source_index": [],
    }
    report = episode_plan.episode_capacity_report(plan, "")
    row = report["episodes"][0]

    assert row["chars_floor"] == 0
    assert row["chars_ceiling"] == 0