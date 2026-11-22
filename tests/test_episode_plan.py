import os
import sys

sys.path.insert(0, "scripts")

import episode_plan
import prompt_rules


def _long_chapter():
    rows = ["第1章 证据"]
    rows.extend(
        "第%d段：主角追查证据，敌人不断阻拦，主角被迫换策并付出代价，局势继续升级。" % i
        for i in range(1, 220)
    )
    return "\n".join(rows)


def test_long_chapter_becomes_multiple_candidate_episodes():
    text = _long_chapter()
    plan = episode_plan.build_candidate_plan(text, target_seconds=60)

    assert len(plan["episodes"]) > 1
    assert episode_plan.validate_plan(plan, text)["ok"]
    assert all(item["source_spans"] for item in plan["episodes"])


def test_plan_covers_source_without_overlap():
    text = _long_chapter()
    plan = episode_plan.build_candidate_plan(text, target_seconds=60)
    first = plan["episodes"][0]
    # F6：覆盖率 ≤5% 的边界漏行只发 warning、不阻断；本用例守的是「大占比漏行
    # 必须判 error」，所以把漏行量放大到远超 5%（第一集 66 行里漏掉 41 行）。
    first["source_spans"][0]["end_line"] -= 40

    result = episode_plan.validate_plan(plan, text)
    assert not result["ok"]
    assert any("未分配" in error for error in result["errors"])


def test_extract_uses_locked_span_instead_of_whole_chapter():
    text = _long_chapter()
    plan = episode_plan.build_candidate_plan(text, target_seconds=60)
    first_text, chapters = episode_plan.extract_episode_text(text, plan["episodes"][0])
    whole = text

    assert chapters == [1]
    assert first_text
    assert len(first_text) < len(whole)


def test_strict_validation_requires_ready_status():
    text = _long_chapter()
    plan = episode_plan.build_candidate_plan(text, target_seconds=60)
    assert not episode_plan.validate_plan(plan, text, strict=True)["ok"]
    plan["status"] = "ready"
    assert episode_plan.validate_plan(plan, text, strict=True)["ok"]


def _semantic_episode(ep, chapter, start, end):
    """一集的最小模型输出：契约字段 + 本集覆盖的「不可逆状态变化」条目。

    `state_changes` 是分集输出的必填事实（集数必须由它推出）：每集一条，
    `ordinal` 与集号一致，`change` 取本集 `exit_state`、`hook` 取集尾钩子、
    `evidence` 指向本章行区间。夹具补齐它以后，「清单 1 条 / 1 集」仍自洽，
    原断言测的仍是同一件事（结构正确才 ready）。
    """
    return {
        "ep": ep,
        "episode_id": "EP-%03d" % ep,
        "title": "EP %d turning point" % ep,
        "entering_state": "The protagonist starts under pressure.",
        "hook": "A witness reveals a contradiction.",
        "goal": "The protagonist must secure the evidence.",
        "opposition": "The rival blocks access.",
        "first_strategy": "They request the archive through official channels.",
        "turn": "The archive has already been altered.",
        "local_payoff": "A copied receipt proves the rival was present.",
        "exit_state": "The rival now knows the protagonist has the receipt.",
        "next_episode_first_action": "The protagonist hides the receipt before the rival arrives.",
        "major_beats": ["A witness reveals a contradiction."],
        "state_changes": [{
            "ordinal": ep,
            "change": "The rival now knows the protagonist has the receipt.",
            "evidence": "第 %d 章第 %d-%d 行" % (chapter, start, end),
            "hook": "A witness reveals a contradiction.",
        }],
        "source_spans": [{"chapter": chapter, "start_line": start, "end_line": end,
                          "source_refs": ["CH-%03d" % chapter]}],
    }


def test_semantic_model_plan_is_ready_only_after_hard_validation():
    text = "第一行\n第二行\n第三行\n第四行"
    output = {"episodes": [
        _semantic_episode(1, 1, 1, 2),
        _semantic_episode(2, 1, 3, 4),
    ]}

    plan = episode_plan.build_semantic_plan(text, output)

    assert plan["status"] == "ready"
    assert plan["schema_version"] == 2
    assert plan["episode_count"] == 2
    assert "target_episodes" not in plan
    assert "capacity" not in plan
    assert episode_plan.validate_plan(plan, text, strict=True)["ok"]


def test_semantic_model_plan_rejects_gaps_overlaps_and_invalid_refs():
    text = "第一行\n第二行\n第三行\n第四行"
    # 4 行章容忍 max(1, floor(4×5%)) = 1：重叠 1 行属于「单行边界误差」，按 R9-11
    # 只发 warning；本用例守的是「重叠必须判 error」，所以让重叠 2 行 > 容忍 1。
    output = {"episodes": [
        _semantic_episode(1, 1, 1, 3),
        _semantic_episode(2, 1, 2, 4),
    ]}
    output["episodes"][1]["source_spans"][0]["source_refs"] = ["CH-999"]

    plan = episode_plan.build_semantic_plan(text, output)

    assert plan["status"] == "draft"
    assert not plan["validation"]["ok"]
    assert any("重叠" in error for error in plan["validation"]["errors"])
    assert any("source_refs" in error for error in plan["validation"]["errors"])


def test_semantic_model_plan_rejects_missing_contract_and_non_contiguous_episode_ids():
    text = "第一行\n第二行"
    first = _semantic_episode(1, 1, 1, 1)
    second = _semantic_episode(3, 1, 2, 2)
    second["goal"] = ""

    plan = episode_plan.build_semantic_plan(text, {"episodes": [first, second]})

    assert plan["status"] == "draft"
    assert any("编号必须按顺序连续" in error for error in plan["validation"]["errors"])
    assert any("缺少 goal" in error for error in plan["validation"]["errors"])


def test_validation_uses_actual_source_chapters_instead_of_plan_supplied_index():
    text = "第一章 一\n甲\n\n第二章 二\n乙"
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 2),
        _semantic_episode(2, 2, 1, 2),
    ]})
    assert plan["status"] == "ready", plan

    plan["source_index"] = plan["source_index"][:1]
    plan["episodes"] = plan["episodes"][:1]

    validation = episode_plan.validate_plan(plan, text)
    assert not validation["ok"]
    assert any("第 2 章" in error for error in validation["errors"])


def test_character_based_fallback_is_never_marked_ready():
    plan = episode_plan.build_candidate_plan(_long_chapter(), target_seconds=60)

    assert plan["status"] == "draft"
    assert plan["planning_method"] == "offline_character_fallback"
    assert not episode_plan.validate_plan(plan, _long_chapter(), strict=True)["ok"]


def test_legacy_episode_count_metadata_does_not_change_offline_source_splitting():
    text = _long_chapter()

    plan = episode_plan.build_candidate_plan(text, target_seconds=60)

    assert plan["schema_version"] == 2
    assert plan["episode_count"] == len(plan["episodes"])
    assert "target_episodes" not in plan
    assert "capacity" not in plan


def test_append_plan_preserves_existing_episodes_and_plans_new_chapter_only():
    old_source = "第一章 旧章\n旧章第一行\n旧章第二行"
    new_source = old_source + "\n\n第二章 新章\n新章第一行\n新章第二行"
    existing = episode_plan.build_semantic_plan(old_source, {
        "episodes": [_semantic_episode(1, 1, 1, 3)]
    })

    plan = episode_plan.build_semantic_plan(new_source, {
        "episodes": [_semantic_episode(1, 2, 1, 3)]
    }, existing_plan=existing, append_only=True)

    assert plan["status"] == "ready"
    assert [item["ep"] for item in plan["episodes"]] == [1, 2]
    assert plan["episodes"][0]["source_spans"] == existing["episodes"][0]["source_spans"]
    assert [chapter["num"] for chapter in plan["source_index"]] == [1, 2]
    assert plan["episode_count"] == 2


def test_append_plan_rejects_changes_to_existing_source_chapters():
    old_source = "第一章 旧章\n旧章第一行\n旧章第二行"
    changed_source = "第一章 旧章\n旧章第一行已改\n旧章第二行\n\n第二章 新章\n新章"
    existing = episode_plan.build_semantic_plan(old_source, {
        "episodes": [_semantic_episode(1, 1, 1, 3)]
    })

    try:
        episode_plan.build_semantic_plan(changed_source, {
            "episodes": [_semantic_episode(1, 2, 1, 2)]
        }, existing_plan=existing, append_only=True)
    except ValueError as error:
        assert "既有章节" in str(error) and "全量重新规划" in str(error)
    else:
        raise AssertionError("既有章节变化时必须在模型规划前拒绝追加")


def test_validated_old_episodes_remain_valid_when_only_new_chapters_are_appended():
    old_source = "第一章 旧章\n甲\n乙"
    appended_source = old_source + "\n\n第二章 新章\n丙\n丁"
    plan = episode_plan.build_semantic_plan(old_source, {
        "episodes": [_semantic_episode(1, 1, 1, 3)]
    })

    result = episode_plan.validate_plan(plan, appended_source, strict=True, append_only=True)

    assert result["ok"], result
    assert result["unplanned_chapters"] == [2]


def test_legacy_plan_migration_derives_count_and_chapter_fingerprints():
    text = "第一章 标题\n甲\n乙"
    legacy = episode_plan.build_semantic_plan(text, {
        "episodes": [_semantic_episode(1, 1, 1, 3)]
    })
    legacy["schema_version"] = 1
    legacy["target_episodes"] = 90
    legacy.pop("episode_count", None)
    legacy.pop("capacity", None)
    for chapter in legacy["source_index"]:
        chapter.pop("source_hash", None)

    migrated = episode_plan.migrate_legacy_plan(legacy, text)

    assert migrated["schema_version"] == 2
    assert migrated["episode_count"] == 1
    assert "target_episodes" not in migrated
    assert "capacity" not in migrated
    assert migrated["source_index"][0]["source_hash"]


def test_planning_batches_keep_complete_chapters_and_reject_oversized_single_chapter():
    text = "第1章 一\n" + "甲" * 600 + "\n第2章 二\n" + "乙" * 600
    batches = episode_plan.planning_batches(text, max_chars=1000)
    assert len(batches) == 2
    assert [int(batch[0]["num"]) for batch in batches] == [1, 2]
    oversized = "第1章 一\n" + "甲" * 1001
    try:
        # T2：planning_batches 默认已改为「不跨章切批」（单章独占可超软上限），
        # 本用例测的是旧逐行切块契约，故显式传 split_chapters=True 保留被测行为。
        episode_plan.planning_batches(oversized, max_chars=1000, split_chapters=True)
    except ValueError as error:
        assert "超过单批语义规划上限" in str(error)
    else:
        raise AssertionError("超大单章必须返回可解释错误")


_PROBE_PREFIXES = ("count_split_", "episode_imbalance", "duration_chars_mismatch")


def _filler_source(body_lines):
    """约 20 字/行的可控原文，用于构造容量与均衡边界。"""
    return "第一章 测试\n" + "\n".join("主" * 19 + "。" for _ in range(body_lines))


def _probe_warnings(text, plan):
    result = episode_plan.validate_plan(plan, text, strict=True)
    return [w for w in result["warnings"] if w.startswith(_PROBE_PREFIXES)]


def test_count_advisory_flags_two_episodes_when_capacity_recommends_one():
    """原测什么：2626 字被容量算成「约 1 集」，实际 2 集 → count_split_over。

    改后怎么测到同一件事：集数**不再**由容量评判，所以同一份计划不再产出
    count_split_*，`count_status` 恒 "ok"（前端不再据此弹「容量对不上」）；但
    `capacity_hint` 仍留在计划里供内部诊断与前端自查——数据保留、结论不出。
    保护意图由「必须报 over」反转为「不许再报 over」。
    """
    text = _filler_source(130)  # 约 2605 字；容量诊断仍是约 1 集，但不再据此判集数
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 66),
        _semantic_episode(2, 1, 67, 131),
    ]})

    report = episode_plan.episode_capacity_report(plan, text)
    assert report["count_status"] == "ok"
    assert report["count_warning"] is None
    assert plan["capacity_hint"]["recommended"] == 1, "capacity_hint 仍需保留供自查"
    assert plan["capacity_hint"]["lo"] == 1
    assert not any(str(w).startswith("count_split_") for w in report["warnings"]), report
    hits = _probe_warnings(text, plan)
    assert not any(w.startswith("count_split_") for w in hits), hits
    assert not any(w.startswith("episode_imbalance") for w in hits), hits


def test_balance_advisory_flags_one_thin_episode_next_to_a_fat_one():
    """106/24 行的两集失衡（≈4.2 倍）只发加重 warning，不判死。

    2026-11-10 晚重构（学 laoli「时长是结果不是尺」）：断点依据是不可逆状态变化，
    字数比例只是切点质量信号。当天上午的 >3 倍硬门把 projects/6 的自然断点强合并
    成 1 集，整篇挤进一集反而更单薄——硬门已降为提示，结构化 `balance_detail` 与
    `balance_warning` 文案仍由 `episode_capacity_report` 给出（前端展示口径不变）。
    """
    text = _filler_source(130)
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 106),
        _semantic_episode(2, 1, 107, 131),
    ]})

    report = episode_plan.episode_capacity_report(plan, text)
    assert report["balance_ratio"] and report["balance_ratio"] > episode_plan.EPISODE_IMBALANCE_MAX
    assert "episode_imbalance" in (report["balance_warning"] or "")
    assert report["balance_detail"]["large_ep"] == 1
    assert report["balance_detail"]["small_ep"] == 2
    assert report["balance_detail"]["ratio"] > episode_plan.EPISODE_IMBALANCE_MAX

    result = episode_plan.validate_plan(plan, text, strict=True)
    assert result["ok"], result["errors"]
    assert not any(item.startswith("集间失衡：") for item in result["errors"]), result["errors"]
    warnings = [w for w in result["warnings"] if w.startswith("episode_imbalance")]
    assert warnings, result["warnings"]
    assert "失衡明显" in warnings[0], warnings[0]


def test_duration_advisory_cross_checks_declared_seconds_against_chars():
    text = _filler_source(130)
    episode = _semantic_episode(1, 1, 1, 131)
    episode["estimated_seconds"] = 180
    plan = episode_plan.build_semantic_plan(text, {"episodes": [episode]})

    hits = _probe_warnings(text, plan)
    duration = [w for w in hits if w.startswith("duration_chars_mismatch")]
    assert duration, hits
    assert "180.0s" in duration[0]
    assert "折算约" in duration[0]
    # 前端确认框用的结构化结果：与 validate_plan 同一判定，数字可直接展示
    report = episode_plan.episode_capacity_report(plan, text)
    assert report["duration_mismatch"], report
    assert report["duration_mismatch"][0]["warning"] == duration[0]
    assert report["duration_mismatch"][0]["declared_seconds"] == 180.0
    assert report["duration_mismatch"][0]["chars"] > 0


def test_capacity_probes_stay_silent_for_a_balanced_plan():
    text = _filler_source(130)
    episode = _semantic_episode(1, 1, 1, 131)
    episode["estimated_seconds"] = 60
    plan = episode_plan.build_semantic_plan(text, {"episodes": [episode]})

    assert _probe_warnings(text, plan) == []


# ────────── 2026-11-10：容量不再评判集数；集间失衡只提示不判死（0 字集除外） ──────────
#
# 用户实测 projects/6：2626 字被算成「容量建议 1~1 集」，前端渲染成弹窗标题
# 「分集结果和原文容量对不上」——容量结论已下线。当天上午曾把 >3 倍失衡升成硬门，
# 晚上又降回提示：2164/462=4.7 倍的自然断点被硬门强合并成 1 集，整篇挤进一集，
# 剧本反而更单薄。断点合不合法由七问与人工审核判；唯一保留的硬信号是「某集 0 字
# 原文」（存在性错误，不是比例判断）。下面用例全部真实调用 `validate_plan`。

_CAPACITY_BANNED = "容量建议"


def _all_validation_text(result):
    """errors + warnings 的全部字符串：对外文案的统一守门面。"""
    return [str(item) for item in (result.get("errors") or []) + (result.get("warnings") or [])]


def _two_episode_plan(ep1_lines, ep2_lines):
    """标题行归第 1 集：ep1 覆盖 1..(1+ep1_lines)，ep2 覆盖其余正文行。

    `_filler_source` 每行 20 字（标题行 5 字），所以字数可手算：
    ep1 = 5 + 20×ep1_lines，ep2 = 20×ep2_lines——倍数是现算的，不是抄来的。
    """
    text = _filler_source(ep1_lines + ep2_lines)
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 1 + ep1_lines),
        _semantic_episode(2, 1, 2 + ep1_lines, 1 + ep1_lines + ep2_lines),
    ]})
    return text, plan


def test_imbalance_over_three_times_is_a_strong_warning_not_an_error():
    """1. 两集 2285 字 / 320 字（7.1 倍）→ ok + 加重 warning，点名字数与倍数。"""
    text, plan = _two_episode_plan(114, 16)

    # 先证明夹具确实落在 7.1 倍上（不是靠文案字符串硬凑）。
    report = episode_plan.episode_capacity_report(plan, text)
    assert [row["chars"] for row in report["episodes"]] == [2285, 320], report["episodes"]

    result = episode_plan.validate_plan(plan, text)
    assert result["ok"], result["errors"]
    assert not any(item.startswith("集间失衡：") for item in result["errors"]), result["errors"]
    messages = [item for item in result["warnings"] if item.startswith("episode_imbalance")]
    assert messages, result["warnings"]
    assert "7.1 倍" in messages[0], messages[0]
    assert "第1集 2285 字 / 第2集 320 字" in messages[0], messages[0]
    assert "失衡明显" in messages[0], messages[0]
    assert "不拦截" in messages[0], messages[0]


def test_balanced_two_episodes_stay_ok():
    """2. 两集 905/700 字（≈1.29 倍）→ ok，不得误伤正常切分。"""
    text, plan = _two_episode_plan(45, 35)

    result = episode_plan.validate_plan(plan, text)
    assert result["ok"], result["errors"]
    assert not any(item.startswith("集间失衡：") for item in result["errors"]), result["errors"]
    assert not any(item.startswith("episode_imbalance") for item in result["warnings"]), \
        result["warnings"]


def test_two_and_a_half_times_is_a_warning_not_a_blocker():
    """3. 两集 1005/400 字（2.5 倍）→ ok + 普通 warning（未破 3 倍，不加重不拦）。"""
    text, plan = _two_episode_plan(50, 20)

    result = episode_plan.validate_plan(plan, text)
    assert result["ok"], result["errors"]
    assert not any(item.startswith("集间失衡：") for item in result["errors"]), result["errors"]
    warnings = [item for item in result["warnings"] if item.startswith("episode_imbalance")]
    assert warnings, result["warnings"]
    assert "失衡明显" not in warnings[0], warnings[0]


def test_single_episode_plan_is_never_judged_as_imbalance():
    """4. 只有 1 集时没有「集间」，不得判失衡。"""
    text = _filler_source(130)
    plan = episode_plan.build_semantic_plan(text, {
        "episodes": [_semantic_episode(1, 1, 1, 131)]})

    result = episode_plan.validate_plan(plan, text, strict=True)
    assert not any(item.startswith("集间失衡：") for item in result["errors"]), result["errors"]
    assert not any(item.startswith("episode_imbalance") for item in result["warnings"]), \
        result["warnings"]


def test_no_validation_text_mentions_capacity_episode_suggestion():
    """5. 带 capacity_hint 的计划跑完后，errors/warnings 都不含「容量建议」四字。"""
    text, plan = _two_episode_plan(114, 16)
    assert isinstance(plan.get("capacity_hint"), dict) and plan["capacity_hint"], plan

    result = episode_plan.validate_plan(plan, text)
    for message in _all_validation_text(result):
        assert _CAPACITY_BANNED not in message, message

    report = episode_plan.episode_capacity_report(plan, text)
    for message in report["warnings"]:
        assert _CAPACITY_BANNED not in str(message), message


def test_user_requested_three_episodes_are_not_misjudged_as_imbalance():
    """7. 用户指定 3 集 + 清单 3 条：三集 785/600/560 字（不极端）→ 仍 ok。

    指定集数路径有自己的一把尺子（恰好 N 集），失衡规则只在「切点真的极端」时
    才介入；本例倍数是 1.4，属于正常波动。
    """
    text = _filler_source(98)
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 40),
        _semantic_episode(2, 1, 41, 70),
        _semantic_episode(3, 1, 71, 98),
    ]})
    plan["requested_episode_count"] = 3
    plan["state_changes"] = [_change(index) for index in range(1, 4)]

    result = episode_plan.validate_plan(plan, text, strict=True, strict_count=True)
    assert result["ok"], result["errors"]
    report = episode_plan.episode_capacity_report(plan, text)
    assert [row["chars"] for row in report["episodes"]] == [785, 600, 560], report["episodes"]


def test_append_only_mode_does_not_rejudge_old_episode_balance():
    """例外：追加模式旧集已定，失衡不重判（否则旧计划会被新章拖成失败）。"""
    text, plan = _two_episode_plan(114, 16)

    result = episode_plan.validate_plan(plan, text, append_only=True)

    assert not any(item.startswith("集间失衡：") for item in result["errors"]), result["errors"]
    assert not any(item.startswith("episode_imbalance") for item in result["warnings"]), \
        result["warnings"]


def test_capacity_under_describes_facts_not_a_target_word_count():
    """4（措辞）：下限提醒只说事实与影响，不写「建议 3645 字」这种容量对比。"""
    text, plan = _two_episode_plan(114, 16)

    result = episode_plan.validate_plan(plan, text)
    under = [item for item in result["warnings"] if item.startswith("capacity_under:")]
    assert under, result["warnings"]
    assert "第2集只覆盖 320 字原文" in under[0], under[0]
    assert "约 8 秒" in under[0], under[0]
    assert "内容偏少" in under[0], under[0]
    assert "建议" not in under[0].replace("可考虑", ""), under[0]


def test_planning_batches_split_long_chapter_only_at_line_boundaries_and_preserve_offsets():
    text = "第1章 长章\n" + "甲" * 600 + "\n" + "乙" * 600 + "\n" + "丙" * 600

    # T2：本用例测的是「长章只在行边界切块」这一旧行为；新默认按章聚合、不在章内
    # 切块（R2 不跨章切批），故显式传 split_chapters=True 保留被测契约。
    batches = episode_plan.planning_batches(text, max_chars=1000, split_chapters=True)
    expected_line_count = episode_plan.chapter_index(text)[0]["line_count"]
    spans = [
        (int(chapter["_line_start"]), int(chapter["_line_end"]))
        for batch in batches for chapter in batch
    ]

    assert spans[0][0] == 1, spans
    assert spans[-1][1] == expected_line_count, spans
    assert all(previous[1] + 1 == following[0] for previous, following in zip(spans, spans[1:])), spans
    assert all(len(chapter["body"]) <= 1000 for batch in batches for chapter in batch)


def test_ensure_capacity_hint_derives_missing_value_without_mutating_plan():
    text = _filler_source(130)  # 约 2605 字 → 容量建议约 1 集
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 66),
        _semantic_episode(2, 1, 67, 131),
    ]})
    saved_hint = plan.pop("capacity_hint")
    snapshot = dict(plan)

    derived = episode_plan.ensure_capacity_hint(plan, text)

    assert "capacity_hint" not in plan, "读取侧派生不得修改入参"
    assert plan == snapshot
    assert derived["capacity_hint"]["recommended"] == saved_hint["recommended"] == 1
    assert derived["capacity_hint"]["lo"] == saved_hint["lo"] == 1
    # 原断言 hi == 2 是 60 秒夹具口径的历史值（2430 字/集 → 2605 字 = 1.07 集 → 1~2 集）；
    # 默认单集改为 90 秒后每集标称 3645 字 → 2605 字 = 0.71 集 → 1~1 集（plan §2.2 C-CAPACITY-HINT@2）。
    # 保护意图不变：派生值与计划落盘时的 hint 必须同源一致，且不改写入参。
    assert derived["capacity_hint"]["hi"] == saved_hint["hi"] == 1
    assert derived["capacity_hint"]["total_source_chars"] == saved_hint["total_source_chars"]
    # 新增字段只在「派生」出现：hint 由读取侧补齐时必须带单集秒数三件套
    assert derived["capacity_hint"]["seconds_per_episode"] == 90.0
    assert derived["capacity_hint"]["seconds_min"] == 60.0
    assert derived["capacity_hint"]["seconds_max"] == 180.0


def test_ensure_capacity_hint_keeps_existing_value():
    plan = {"capacity_hint": {"recommended": 99}, "source_index": [{"chars": 2626}]}

    assert episode_plan.ensure_capacity_hint(plan, "") is plan
    assert plan["capacity_hint"] == {"recommended": 99}


def test_capacity_report_warnings_stay_advisory_without_confirmation():
    """原测什么：自由生成的容量提示只进 warnings、不触发 409 闸门。

    改后怎么测到同一件事：集数建议已删除（`count_warning` 恒 None），
    `requires_confirmation` 仍为 False——「不因容量二次打扰」从「只提示」变成
    更强的保证：连提示都不再生成了。
    """
    text = _filler_source(130)
    plan = episode_plan.build_semantic_plan(text, {"episodes": [
        _semantic_episode(1, 1, 1, 66),
        _semantic_episode(2, 1, 67, 131),
    ]})
    plan.pop("capacity_hint", None)

    report = episode_plan.episode_capacity_report(plan, text)

    assert report["requires_confirmation"] is False, "自由生成不得触发 409 闸门"
    assert report["count_warning"] is None, report
    assert not any(str(w).startswith("count_split_") for w in report["warnings"]), report


# ───────────────── 计划层单集时长：默认 90 秒 + 60 秒旧口径兼容 ─────────────────

def _two_tiny_episodes():
    return [_semantic_episode(1, 1, 1, 2), _semantic_episode(2, 1, 3, 4)]


def test_plan_defaults_to_90_seconds_and_sets_every_episode_target():
    """R1：计划缺省按默认 90 秒，并把目标时长具名写到每集上（下游按集取值）。"""
    plan = episode_plan.build_semantic_plan("第一行\n第二行\n第三行\n第四行",
                                            {"episodes": _two_tiny_episodes()})

    assert plan["target_seconds"] == 90.0
    assert [item["target_seconds"] for item in plan["episodes"]] == [90.0, 90.0]


def test_plan_explicit_60_seconds_keeps_legacy_capacity_numbers():
    """R6：旧项目显式 60 秒时，容量数字与改前逐字一致（2430 字/集）。"""
    plan = episode_plan.build_semantic_plan("第一行\n第二行\n第三行\n第四行",
                                            {"episodes": _two_tiny_episodes()},
                                            target_seconds=60)

    assert plan["target_seconds"] == 60.0
    assert [item["target_seconds"] for item in plan["episodes"]] == [60.0, 60.0]
    assert plan["capacity_hint"]["per_ep_chars"] == 2430.0
    assert plan["capacity_hint"]["seconds_per_episode"] == 60.0


def test_plan_target_seconds_is_clamped_to_product_range():
    """越界值只在计算时归一，落盘的是区间内的值（60/180），不是原始 45/300。"""
    for requested, expected in ((45, 60.0), (300, 180.0), (None, 90.0)):
        plan = episode_plan.build_semantic_plan("第一行\n第二行\n第三行\n第四行",
                                                {"episodes": _two_tiny_episodes()},
                                                target_seconds=requested)
        assert plan["target_seconds"] == expected, (requested, plan["target_seconds"])


def test_build_entry_rejects_non_numeric_target_with_value_error():
    """build 入口是 HTTP 参数层：非数字显式值就地抛 ValueError（handler 回 400），
    不静默当成默认 90 秒——只有「读取旧计划」才必须吞脏值（R1）。"""
    try:
        episode_plan.build_semantic_plan("第一行\n第二行\n第三行\n第四行",
                                         {"episodes": _two_tiny_episodes()},
                                         target_seconds="x")
    except ValueError as error:
        assert "could not convert" in str(error)
    else:
        raise AssertionError("非数字 target_seconds 应抛 ValueError")

# ───────────────── 先列后拆：state_changes 清单与集数必须自洽 ─────────────────
# 背景（用户实测，连续三次）：智能推荐模式下提示词里的「5 步自查」被模型整段跳过，
# 2626 字原文只拆 1 集 100 秒。修法是把「状态变化清单」变成**输出结构里的必填事实**，
# 集数必须由它推出来；清单缺失 / 条目残缺 / 条数与集数不自洽，一律判错重跑。
# 下面每条用例对应一条硬门，全是真实构造的计划 + 真实 validate_plan 调用。


def _lines_source(count):
    """count 行的一章原文：每行一句，便于「一集覆盖一行」构造合法计划。"""
    return "第一章 测试\n" + "\n".join(
        "第%d行：主角推进目标，局势随之改变。" % i for i in range(1, count + 1))


def _change(ordinal):
    return {
        "ordinal": ordinal,
        "change": "第 %d 处状态发生了不可逆改变" % ordinal,
        "evidence": "第一章第 %d 行" % ordinal,
        "hook": "第 %d 个集尾钩子：新问题浮出水面" % ordinal,
    }


def _plan_with_changes(episodes, changes):
    """episodes 集（每集两行原文）+ 顶层清单 changes 条。

    每集给**两行**而不是一行：集间失衡硬门（>3 倍）会把「首集只拿到 5 字标题行、
    第二集拿到 19 字正文」判成 3.8 倍，而本组用例测的是 state_changes 与集数的
    自洽，不是切点质量。两行后各集 24/38/38 字，倍数 1.58——夹具落在新规则下
    仍然合法的形态，断言不动。
    """
    text = _lines_source(episodes * 2)
    plan = episode_plan.build_semantic_plan(text, {
        "episodes": [_semantic_episode(i, 1, 2 * i - 1, 2 * i)
                     for i in range(1, episodes + 1)]
    })
    plan["state_changes"] = [_change(i) for i in range(1, changes + 1)]
    return plan, text


def test_missing_state_changes_is_an_error_so_episode_count_has_no_basis():
    """模型漏清单（哪怕只拆 1 集）→ 判错：集数没有依据，必须重跑。"""
    text = _lines_source(1)
    episode = _semantic_episode(1, 1, 1, 1)
    episode.pop("state_changes")
    plan = episode_plan.build_semantic_plan(text, {"episodes": [episode]})
    plan.pop("state_changes", None)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("没有列出「不可逆状态变化」清单" in error
               for error in result["errors"]), result["errors"]
    assert plan["status"] == "draft"


def test_empty_state_changes_list_is_an_error_too():
    """空数组等于没列依据：不能因为「字段在」就放行。"""
    plan, text = _plan_with_changes(1, 0)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("没有列出「不可逆状态变化」清单" in error
               for error in result["errors"]), result["errors"]


def test_incomplete_state_change_entry_names_the_position_and_field():
    """条目缺字段要逐条点名（第几条缺什么），不能只说「清单不完整」。"""
    plan, text = _plan_with_changes(2, 2)
    plan["state_changes"][1]["hook"] = ""

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("state_changes 第 2 条缺少 hook" in error
               for error in result["errors"]), result["errors"]


def test_three_state_changes_but_one_episode_is_an_error():
    """清单 3 条、集数 1 集、无合并理由 → 判错（文案逐字点名两个数字）。"""
    plan, text = _plan_with_changes(1, 3)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("列出了 3 处不可逆状态变化，却只拆了 1 集" in error
               for error in result["errors"]), result["errors"]


def test_three_state_changes_and_three_episodes_passes():
    """清单 3 条、集数 3 集 → 通过（一集对应一处状态变化）。"""
    plan, text = _plan_with_changes(3, 3)

    result = episode_plan.validate_plan(plan, text)

    assert result["ok"], result["errors"]


def test_three_changes_into_two_episodes_requires_an_explicit_merge_reason():
    """清单 3 条、集数 2 集：warnings 说明「合并两处状态变化」才放行。"""
    plan, text = _plan_with_changes(2, 3)
    plan["warnings"] = ["把两处相邻的状态变化合并进一集：第二处单独撑不起等待问题"]

    merged = episode_plan.validate_plan(plan, text)
    assert merged["ok"], merged["errors"]

    plan["warnings"] = []          # 同样输入，去掉合并理由 → 仍然必须判错
    rejected = episode_plan.validate_plan(plan, text)
    assert not rejected["ok"]
    assert any("列出了 3 处不可逆状态变化，却只拆了 2 集" in error
               for error in rejected["errors"]), rejected["errors"]


def test_merge_reason_in_an_episode_warning_is_honored():
    """合并理由写在**该集 warnings**（模型输出就在这里）也算留痕。"""
    plan, text = _plan_with_changes(2, 3)
    plan["warnings"] = []
    plan["episodes"][0]["warnings"] = ["两处状态变化合并进本集，避免只演一半因果链"]

    result = episode_plan.validate_plan(plan, text)

    assert result["ok"], result["errors"]


def test_more_episodes_than_state_changes_is_always_an_error():
    """多拆也不许：合并理由救不了「集数 > 清单条数」（那说明清单漏数）。"""
    plan, text = _plan_with_changes(4, 3)
    plan["warnings"] = ["两处状态变化合并进一集"]   # 多拆没有合并豁免

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("列出了 3 处不可逆状态变化，却只拆了 4 集" in error
               for error in result["errors"]), result["errors"]


def test_user_requested_count_never_requires_equal_length_but_list_is_still_required():
    """指定 3 集、清单 5 条：用户指定优先，不判相等；但清单仍必填。"""
    plan, text = _plan_with_changes(3, 5)
    plan["requested_episode_count"] = 3

    result = episode_plan.validate_plan(plan, text, strict=True, strict_count=True)
    assert result["ok"], result["errors"]
    assert not any("却只拆了" in error for error in result["errors"]), result["errors"]
    assert any("用户指定集数优先" in warning for warning in result["warnings"]), result["warnings"]

    plan.pop("state_changes", None)
    for item in plan["episodes"]:
        item.pop("state_changes", None)
    missing = episode_plan.validate_plan(plan, text)
    assert not missing["ok"]
    assert any("没有列出「不可逆状态变化」清单" in error
               for error in missing["errors"]), missing["errors"]


def test_offline_candidate_plan_carries_one_state_row_per_episode():
    """离线草稿也遵守同一契约：一条派生清单/集（否则草稿永远缺依据）。"""
    plan = episode_plan.build_candidate_plan(_long_chapter(), target_seconds=60)

    assert len(plan["state_changes"]) == len(plan["episodes"])
    for entry in plan["state_changes"]:
        assert all(entry[field] not in (None, "") for field in
                   episode_plan.STATE_CHANGE_FIELDS), entry
# ───────── 断点审查：boundaries 候选清单与集数必须自洽（laoli §5.3 / §5.4）─────────
# 背景（用户实测 projects/6）：把「列不可逆状态变化」写成输出字段后，模型只列 1 条
# （拒丹→死斗→以命换命→开塔揉成一句），机制自洽放行 → 整篇拆 1 集 90 秒。
# laoli 的做法是**反过来**：先穷举候选断点，再对每一条逐条七问 + 三层理由，
# 通过的（accept）才是断点——集数 == accept 条数。下面每条用例都是真实构造的
# 计划 + 真实 validate_plan 调用，判据与 `episode_plan.boundary_report` 同源。


def _boundary(ordinal, chapter, at_line, decision="accept", **overrides):
    """一条候选断点：七问与三层理由都填成合法内容，再按用例覆盖个别字段。

    两段式下 `decision=accept` 还要带齐本集契约（代码按 accept 断点切完就直接落成
    这一集的内容）；`reject` 条目不需要，按 schema 给空值即可。
    """
    row = {
        "ordinal": ordinal,
        "chapter": chapter,
        "at_line": at_line,
        "story_reason": "第 %d 章第 %d 行：局部目标完成，局势发生不可逆改变" % (chapter, at_line),
        "audience_reason": "观众看到这一段的局部兑现，并等待下一个问题",
        "continuity_reason": "下一集可以从这个新局面的第一个动作开始",
        "q1": "观众能一句话说出本集主要发生了什么",
        "q2": "主角的目标、阻力、换策和结果都完整",
        "q3": "本集兑现了一次可见的局部结果",
        "q4": "与开场相比，主角的处境真实改变了",
        "q5": "断点之后出现的是新问题，不是同一动作被硬切",
        "q6": "观众想知道这个新问题怎么解决，所以现在就想看下一集",
        "q7": "下一集第一行动能直接承接并开始兑现",
        "decision": decision,
        "reject_reason": "" if decision == "accept" else "这一处与相邻目标属于同一动作，切开只会重复交代",
        "major_beats": [],
    }
    if decision == "accept":
        row.update({
            "title": "第 %d 个断点切出的这一集" % ordinal,
            "entering_state": "第 %d 集进入状态" % ordinal,
            "hook": "第 %d 集集尾钩子" % ordinal,
            "goal": "第 %d 集主角目标" % ordinal,
            "opposition": "第 %d 集具体阻力" % ordinal,
            "first_strategy": "第 %d 集首次策略" % ordinal,
            "turn": "第 %d 集反制与换策" % ordinal,
            "local_payoff": "第 %d 集局部兑现" % ordinal,
            "exit_state": "第 %d 集出口（不可逆状态变化）" % ordinal,
            "next_episode_first_action": "第 %d 集之后的第一个兑现动作" % ordinal,
            "major_beats": ["第 %d 集主事件" % ordinal, "第 %d 集反制" % ordinal],
        })
    row.update(overrides)
    return row


def _covered_boundaries(spread=("accept", "reject", "accept", "reject", "accept")):
    """5 条覆盖全文的候选（7 行原文：2/3/4/5/6 行），accept 3 条、reject 2 条。

    accept 落在 2/4/6：代码切分为 [1..2] / [3..4] / [5..7]（最后一集吸收尾部），
    三段字数 24/36/54（2.25 倍），不会误触集间失衡硬门（>3 倍）。
    """
    positions = (2, 3, 4, 5, 6)
    return [_boundary(index + 1, 1, line, decision)
            for index, (line, decision) in enumerate(zip(positions, spread))]


def _plan_from_boundaries(text, boundaries, episodes):
    return episode_plan.build_semantic_plan(text, {
        "boundaries": boundaries,
        "episodes": [_semantic_episode(i, 1, 2 * i - 1, 2 * i)
                     for i in range(1, episodes + 1)],
    })


def test_single_candidate_accepting_one_episode_is_rejected_for_not_covering_the_text():
    """只 1 个候选、accept 1 条、切 1 集 → 判错。

    这正是 projects/6 的现场形态：模型把整篇剧情揉成 1 条状态变化。两段式下切分/
    覆盖已由代码保证（1 条 accept 确实切出 1 集并覆盖全文），所以判错只能来自
    「审查没扫全篇」——分布不合规 + 被拒绝的候选不足 2 条。
    """
    text = _lines_source(100)          # 100 行正文，at_line=99 落在最后 1%
    boundaries = [_boundary(1, 1, 99, "accept")]
    plan = _plan_from_boundaries(text, boundaries, 1)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    # 原断言是「候选断点没有覆盖全文」；切分已由代码保证覆盖，判据改名为
    # 「候选断点分布不合规」（= 审查范围问题），措辞语义不变。
    distribution = [error for error in result["errors"] if "候选断点分布不合规" in error]
    assert distribution, result["errors"]
    assert "只挑一个点不算审查过全篇" in distribution[0]
    assert "最早的候选断点在全文第 99 行" in distribution[0]
    assert any("至少要有 2 个被拒绝的候选断点" in error
               for error in result["errors"]), result["errors"]


def test_full_coverage_three_accepts_and_three_episodes_pass():
    """覆盖全文、3 条 accept + 2 条 reject → 代码切 3 集，计划通过。

    原测什么：模型拆 3 集且 accept 也是 3 条才对得上。
    改后怎么测到同一件事：集数改由代码机械保证（= accept 条数），所以夹具即便仍写了
    3 集，真正的判据是 `episode_count == accept 条数` 且三段原文首尾相接。
    """
    text = _lines_source(6)
    plan = _plan_from_boundaries(text, _covered_boundaries(), 3)

    result = episode_plan.validate_plan(plan, text)

    assert result["ok"], result["errors"]
    # 这份夹具是 v2 形态（没有 state_from/state_to/state_rank）：契约版本由输入推断，
    # 不得给旧形态数据贴 v3 标签，否则 validate_plan 会按 v3 判「缺 v3 字段」。
    assert plan["planning_contract"] == "boundaries_v2"
    assert plan["episode_count"] == 3
    spans = [item["source_spans"][0] for item in plan["episodes"]]
    assert [(span["start_line"], span["end_line"]) for span in spans] == [(1, 2), (3, 4), (5, 7)], spans


def test_three_accepts_always_cut_three_episodes_and_ignore_model_count():
    """3 条 accept + 模型声称只拆 2 集 → 代码切 3 集，不报错，只留 warning。

    原测什么：模型自己切集时「accept 3 条却拆 2 集」必须判错，并同时点名两个数字。
    改后怎么测到同一件事：这个失败模式已被架构消除——集数 = accept 条数由
    `build_plan_from_boundaries` 机械保证，模型给的集数一律丢弃。断言因此从
    「必须报错」反转为「必须以代码结果为准，并在 warnings 说明已重新切分」。
    """
    text = _lines_source(6)
    plan = _plan_from_boundaries(text, _covered_boundaries(), 2)

    assert plan["episode_count"] == 3, plan["episodes"]
    assert [item.get("boundary_ordinal") for item in plan["episodes"]] == [1, 3, 5]
    assert any("已按断点审查结果重新切分，模型给出的集数不作为依据" in str(warning)
               for warning in plan["warnings"]), plan["warnings"]

    result = episode_plan.validate_plan(plan, text)

    assert result["ok"], result["errors"]
    assert not any("却拆了" in error for error in result["errors"]), result["errors"]


def test_rejection_reason_must_be_a_story_reason_not_seconds_or_chapters():
    """拒绝理由写「这一段够 90 秒」→ 判错并点名第几条（laoli §5.4 反例）。"""
    text = _lines_source(6)
    boundaries = _covered_boundaries()
    boundaries[1] = _boundary(2, 1, 2, "reject",
                              reject_reason="这一段够 90 秒，适合单独成一集")
    plan = _plan_from_boundaries(text, boundaries, 3)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("拒绝理由不能用『够 90 秒 / 换章 / 字数』这类非故事理由：第 2 条" in error
               for error in result["errors"]), result["errors"]


def test_legacy_plan_without_boundaries_keeps_the_old_state_change_rules():
    """旧计划（只有 state_changes、没有 boundaries）必须仍按 T20 旧规则可读。"""
    plan, text = _plan_with_changes(3, 3)
    assert "boundaries" not in plan
    assert not episode_plan.uses_boundary_contract(plan)

    passed = episode_plan.validate_plan(plan, text)
    assert passed["ok"], passed["errors"]

    mismatched, text = _plan_with_changes(2, 3)
    mismatched["warnings"] = ["把两处相邻的状态变化合并进一集"]
    assert episode_plan.validate_plan(mismatched, text)["ok"]

    mismatched["warnings"] = []
    rejected = episode_plan.validate_plan(mismatched, text)
    assert not rejected["ok"]
    assert any("列出了 3 处不可逆状态变化，却只拆了 2 集" in error
               for error in rejected["errors"]), rejected["errors"]


def test_empty_boundaries_array_is_missing_not_a_free_pass():
    """字段在但清单是空数组 = 没交依据，必须判错（不能因为「有字段」放行）。"""
    text = _lines_source(6)
    plan = _plan_from_boundaries(text, [], 3)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any(episode_plan.MISSING_BOUNDARIES in error
               for error in result["errors"]), result["errors"]


def test_incomplete_boundary_entry_names_the_position_and_every_missing_field():
    """七问/三层理由缺一个都要逐条点名（第几条缺哪个字段）。"""
    text = _lines_source(6)
    boundaries = _covered_boundaries()
    boundaries[2]["q2"] = ""
    boundaries[2]["continuity_reason"] = ""
    plan = _plan_from_boundaries(text, boundaries, 3)

    result = episode_plan.validate_plan(plan, text)

    assert not result["ok"]
    assert any("boundaries 第 3 条缺少 q2" in error for error in result["errors"])
    assert any("boundaries 第 3 条缺少 continuity_reason" in error
               for error in result["errors"]), result["errors"]
    # accept 的第 1—4 问答不出 → 该断点不成立（laoli：优先合并或重排）
    assert any("第 3 条 decision=accept，但第 2 问" in error
               for error in result["errors"]), result["errors"]


def test_boundaries_are_aggregated_from_episode_mirrors_for_the_rebuild_point():
    """落盘链路只保留 episodes：每集冗余副本必须能聚合回顶层（studio_server 重建点）。"""
    text = _lines_source(2)
    episode = dict(_semantic_episode(1, 1, 1, 2),
                   boundaries=[_boundary(1, 1, 1, "accept"),
                               _boundary(2, 1, 2, "reject")])

    plan = episode_plan.build_semantic_plan(text, {"episodes": [episode]})
    # build 侧已经聚合出顶层
    assert [row["ordinal"] for row in plan["boundaries"]] == [1, 2]
    assert plan["episodes"][0]["boundaries"][0]["ordinal"] == 1

    # 模拟 studio_server._rebuild_plan：只拿到 episodes → 显式搬运回顶层
    rebuilt = dict(plan)
    rebuilt.pop("boundaries")
    rebuilt.pop("planning_contract", None)
    rebuilt["boundaries"] = episode_plan.plan_boundaries(
        {"episodes": rebuilt.get("episodes") or []})
    rebuilt["planning_contract"] = episode_plan.BOUNDARY_CONTRACT_VERSION
    assert [row["ordinal"] for row in rebuilt["boundaries"]] == [1, 2]
    assert episode_plan.uses_boundary_contract(rebuilt)


def test_projects_six_real_source_is_rejected_by_the_boundary_rules():
    """projects/6 真实原文实跑纯函数校验：现场那份「只挑一个点」必须被拦下。

    不改任何模型结果，只把现场形态按新契约喂进来：1 个 accept 候选（第 139 行）、
    0 条 reject。旧规则会放行（清单 1 条 == 1 集）；两段式下切分与覆盖由代码保证
    （1 条 accept 切 1 集并覆盖全文），所以判错只能来自「审查没扫全篇」——
    候选分布不合规 + 被拒绝的候选不足 2 条。
    """
    path = os.path.join("projects", "6", "00-原著全文.txt")
    if not os.path.exists(path):
        import pytest

        pytest.skip("projects/6 原文不在当前工作区")
    with open(path, "r", encoding="utf-8") as stream:
        text = stream.read()
    total_lines = sum(int(row.get("line_count") or 0)
                      for row in episode_plan.source_index(episode_plan.chapter_index(text)))
    assert total_lines > 100, "projects/6 原文行数异常：%d" % total_lines

    # 现场那份 state_changes 只有 1 条（拒丹→死斗→以命换命→开塔全揉在一句里）
    legacy = {
        "episodes": [_semantic_episode(1, 1, 1, total_lines)],
        "state_changes": [{
            "ordinal": 1,
            "change": "叶飞拒绝交出凝气丹，与张超死斗后以命换命，被接引进古神塔",
            "evidence": "第 1 章第 115-169 行",
            "hook": "这座塔究竟是什么，为何出现在他梦中？",
        }],
    }
    legacy_plan = episode_plan.build_semantic_plan(text, legacy)
    assert legacy_plan["status"] == "ready", "旧口径下这份 1 集计划是放行的（现场事实）"

    live = _plan_from_boundaries(text, [_boundary(1, 1, 139, "accept")], 1)
    result = episode_plan.validate_plan(live, text)

    assert not result["ok"]
    assert any("候选断点分布不合规" in error for error in result["errors"]), result["errors"]
    assert any("至少要有 2 个被拒绝的候选断点" in error
               for error in result["errors"]), result["errors"]
    # accept 1 条 == 1 集，这一条本身不是错——错的是「只审查了一个点」
    assert not any("却拆了" in error for error in result["errors"]), result["errors"]


def test_boundary_coverage_tolerates_chapter_local_line_numbers():
    """多章时 at_line 按章内行号折算：第 2 章第 1 行 = 全文第 7 行（6+1）。"""
    text = ("第一章 一\n" + "\n".join("甲" for _ in range(6)) +
            "\n\n第二章 二\n" + "\n".join("乙" for _ in range(6)))
    boundaries = [
        _boundary(1, 1, 2, "accept"),
        _boundary(2, 1, 5, "reject"),
        _boundary(3, 2, 2, "accept"),
        _boundary(4, 2, 4, "reject"),
        _boundary(5, 2, 6, "accept"),
    ]
    plan = episode_plan.build_semantic_plan(text, {
        "boundaries": boundaries,
        "episodes": [_semantic_episode(1, 1, 1, 6),
                     _semantic_episode(2, 2, 1, 3),
                     _semantic_episode(3, 2, 4, 6)],
    })

    result = episode_plan.validate_plan(plan, text)

    assert not any("候选断点没有覆盖全文" in error for error in result["errors"]), \
        result["errors"]


def test_chapter_direct_plan_bypasses_imbalance_and_duration_warnings():
    """上传整本小说（章节直出规划）不得产生 episode_imbalance 与 duration_chars_mismatch 噪音告警。"""
    # 模拟章 1 极长（6000字），章 2 极短（600字）
    ch1 = "第一章 序幕\n" + "长段小说正文内容。\n" * 200
    ch2 = "第二章 尾声\n" + "短章节。\n" * 10
    novel_text = ch1 + "\n\n" + ch2

    direct_plan = episode_plan.build_chapter_direct_plan(novel_text)
    assert direct_plan["planning_method"] == "chapter_direct"
    assert direct_plan["episode_count"] == 2

    # 1. episode_capacity_report 必须无 balance_warning 与 duration_mismatch
    report = episode_plan.episode_capacity_report(direct_plan, novel_text)
    assert report["balance_warning"] is None
    assert not report["duration_mismatch"]
    assert not any("episode_imbalance" in w for w in report["warnings"])
    assert not any("duration_chars_mismatch" in w for w in report["warnings"])

    # 2. validate_plan 也必须无失衡与时长不匹配错误/警告
    val = episode_plan.validate_plan(direct_plan, novel_text)
    assert val["ok"]
    assert not any("episode_imbalance" in w for w in val["warnings"])
    assert not any("duration_chars_mismatch" in w for w in val["warnings"])

# ── 忠实转写模式（faithful）：模式常量、缺省回退与校验分支（R3） ─────────────


def test_plan_mode_falls_back_to_adapted_for_missing_or_dirty_values():
    """plan_mode 是唯一读取口径：缺字段/脏值/非 dict 一律按 adapted 读（旧计划零迁移）。"""
    assert episode_plan.PLAN_MODES == ("adapted", "faithful")
    assert episode_plan.PLAN_MODE_ADAPTED == "adapted"
    assert episode_plan.PLAN_MODE_FAITHFUL == "faithful"

    assert episode_plan.plan_mode({}) == "adapted"
    assert episode_plan.plan_mode({"mode": None}) == "adapted"
    assert episode_plan.plan_mode({"mode": ""}) == "adapted"
    assert episode_plan.plan_mode({"mode": "  "}) == "adapted"
    assert episode_plan.plan_mode({"mode": "bogus"}) == "adapted"
    assert episode_plan.plan_mode({"mode": " FAITHFUL "}) == "faithful"
    assert episode_plan.plan_mode(None) == "adapted"
    assert episode_plan.plan_mode("adapted") == "adapted"

    assert not episode_plan.is_faithful({})
    assert not episode_plan.is_faithful({"mode": "adapted"})
    assert episode_plan.is_faithful({"mode": "faithful"})


def _faithful_boundaries():
    """忠实转写的审查表：accept 条只带 title + 三层理由（无契约字段 / 无 major_beats）。

    accept 落在 2/4/6、reject 落在 3/5：代码切分为 [1..2] / [3..4] / [5..6]，
    候选分布与 reject 数量下限判据保持合规（faithful 下它们一条不松）。
    """
    rows = []
    for index, (line, decision) in enumerate(
            zip((2, 3, 4, 5, 6), ("accept", "reject", "accept", "reject", "accept")), 1):
        row = _boundary(index, 1, line, decision)
        if decision == "accept":
            for key in ("entering_state", "hook", "goal", "opposition", "first_strategy",
                        "turn", "local_payoff", "exit_state",
                        "next_episode_first_action", "major_beats"):
                row.pop(key, None)
        rows.append(row)
    return rows


def test_faithful_build_records_mode_and_dirty_mode_falls_back():
    text = _lines_source(6)
    faithful = episode_plan.build_semantic_plan(
        text, {"boundaries": _faithful_boundaries()}, mode="faithful")
    assert faithful["mode"] == "faithful"

    dirty = episode_plan.build_semantic_plan(
        text, {"boundaries": _faithful_boundaries()}, mode="bogus")
    assert dirty["mode"] == "adapted"
    default = episode_plan.build_semantic_plan(text, {"boundaries": _faithful_boundaries()})
    assert default["mode"] == "adapted"


def test_faithful_validation_skips_contract_fields_but_keeps_source_gates():
    """faithful 校验分支：每集与 accept 断点都只必查 title；来源覆盖与审查分布照旧。

    同一份缺契约的计划按 adapted 读回 → 十字段契约与 major_beats 判据全部回来，
    证明豁免来自 mode 而不是计划恰好碰巧合法。
    """
    text = _lines_source(6)
    plan = episode_plan.build_semantic_plan(
        text, {"boundaries": _faithful_boundaries()}, mode="faithful")

    result = episode_plan.validate_plan(plan, text)
    assert result["ok"], result["errors"]
    assert not any("缺少本集契约字段" in error for error in result["errors"])
    for key in ("entering_state", "goal", "exit_state", "next_episode_first_action"):
        assert not any("缺少 %s" % key in error for error in result["errors"])
    # 可追溯性是这个模式的立身之本：来源覆盖一条不松
    assert all(item["source_spans"] for item in plan["episodes"])

    plan["mode"] = "adapted"
    adapted = episode_plan.validate_plan(plan, text)
    assert not adapted["ok"]
    assert any("缺少本集契约字段" in error for error in adapted["errors"]), adapted["errors"]
    assert any("缺少 entering_state" in error for error in adapted["errors"]), adapted["errors"]


def test_prompt_rules_plan_staged_rules_faithful_branch():
    """分集 user 规则：faithful 只登记事实与来源追溯，九遍策划等戏剧模板不注入。"""
    faithful = prompt_rules.episode_plan_staged_rules(
        total_source_chars=100000, target_seconds=90, batch_index=1, batch_total=1,
        mode=episode_plan.PLAN_MODE_FAITHFUL)
    assert "忠实转写" in faithful
    assert "台词逐字保留" in faithful
    assert "source_trace" in faithful
    for banned in ("九遍策划", "因果与关系表", "情节点", "planning_rationale"):
        assert banned not in faithful, banned

    adapted = prompt_rules.episode_plan_staged_rules(
        total_source_chars=100000, target_seconds=90, batch_index=1, batch_total=1,
        mode=episode_plan.PLAN_MODE_ADAPTED)
    assert "九遍策划" in adapted
    assert "causality_table" in adapted


def test_prompt_rules_plan_system_prompt_faithful_branch():
    """分集 system 提示词：faithful 只转形态——不交 v3 状态台阶，防偷懒判据保留。"""
    faithful = prompt_rules.episode_plan_system_prompt(
        target_seconds=90, mode=episode_plan.PLAN_MODE_FAITHFUL)
    assert "只转形态，不改写剧情" in faithful
    assert "台词逐字保留" in faithful
    assert "reject_reason" in faithful
    for banned in ("state_from", "state_to", "state_rank", "counterfactual",
                   "one_sentence_recall", "major_beats"):
        assert banned not in faithful, banned

    adapted = prompt_rules.episode_plan_system_prompt(target_seconds=90)
    assert "state_from" in adapted

