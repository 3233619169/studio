# -*- coding: utf-8 -*-
"""集数不变量与批次切分（契约 `C-PLAN-COUNT@1`）的验收测试。

三块被测行为：
1. `count_invariants` 的六类硬错误（少一集 / 多一集 / 集号断档 / 空集 /
   重复覆盖 / 漏行）+ hook 缺失统计；
2. `validate_plan(strict_count=True)` 把「指定 N 集」升级为硬失败，旧计划
   （无 `requested_episode_count`）行为零影响，`strict_count=False` 走宽松路径；
3. `planning_batches` 默认**不跨章切批**（单章独用允许超软上限），
   `split_chapters=True` 保持旧的逐行切块行为。

全部为纯函数断言，不读写 `projects/**`。
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan  # noqa: E402

# 三章 8 行：第 1 章 4 行、第 2 章 2 行、第 3 章 2 行。
SOURCE = (
    "第一章 祠堂\n"
    "叶飞走进祠堂。\n"
    "对手挡住他。\n"
    "证据落在石阶上。\n"
    "第二章 石阶\n"
    "他蹲下拾起证据。\n"
    "第三章 密信\n"
    "密信上写着一个名字。\n"
)

CONTRACT_TEXT = {
    "title": "祠堂印记",
    "entering_state": "叶飞走进祠堂",
    "hook": "密信上的名字是谁",
    "goal": "拿回证据",
    "opposition": "对手挡路",
    "first_strategy": "逼近石阶",
    "turn": "证据被抢走",
    "local_payoff": "看见证据上的名字",
    "exit_state": "名字指向熟人",
    "next_episode_first_action": "连夜查这个名字",
}

HOOK_TEXT = CONTRACT_TEXT["hook"]
EXIT_TEXT = CONTRACT_TEXT["exit_state"]


def _state_change(ep, evidence="来源区间"):
    """本集覆盖的一处不可逆状态变化（先列后拆契约的必填事实，一集一条）。"""
    return [{"ordinal": ep, "change": CONTRACT_TEXT["exit_state"],
             "evidence": evidence, "hook": CONTRACT_TEXT["hook"]}]


def _ep(ep, spans, **overrides):
    """构造一个分集条目：契约字段齐全，只有被测字段需要覆盖。"""
    item = dict(CONTRACT_TEXT, ep=ep, episode_id="EP-%03d" % ep,
                source_spans=list(spans), state_changes=_state_change(ep))
    item.update(overrides)
    return item


def _used(chapter, start, end):
    return {"chapter": chapter, "start_line": start, "end_line": end,
            "source_refs": ["CH-%03d" % chapter]}


def _deferred(chapter, start, end, reason="设定铺垫"):
    return {"chapter": chapter, "start_line": start, "end_line": end,
            "kind": "deferred", "reason": reason,
            "source_refs": ["CH-%03d" % chapter]}


def _full_coverage_spans():
    """覆盖全部 8 行的 used 区间（第 1 章 1-4、第 2 章 1-2、第 3 章 1-2）。"""
    return [_used(1, 1, 4), _used(2, 1, 2), _used(3, 1, 2)]


def _count_errors(report):
    return "\n".join(report["errors"])


# ─────────────────────────── count_invariants ──────────────────────────────

def test_count_invariants_accepts_matching_plan():
    """正例：集号连续、覆盖不重不漏、指定集数相等 → ok True、errors 为空。"""
    plan = {"episodes": [_ep(1, _full_coverage_spans())]}
    report = episode_plan.count_invariants(plan, SOURCE, requested=1)

    assert report["ok"] is True
    assert report["errors"] == []
    assert report["counts"]["episodes"] == 1
    assert report["counts"]["requested"] == 1
    assert report["counts"]["empty_episodes"] == []
    assert report["counts"]["duplicate_lines"] == 0
    assert report["counts"]["missing_lines"] == 0


def test_count_invariants_flags_fewer_episodes_than_requested():
    """少一集：指定 3 集、实际 2 集 → 点名两组数字。"""
    plan = {"episodes": [_ep(1, [_used(1, 1, 4)]), _ep(2, [_used(2, 1, 2)])]}
    report = episode_plan.count_invariants(plan, SOURCE, requested=3)

    assert report["ok"] is False
    assert "指定 3 集，实际 2 集" in _count_errors(report)
    assert report["counts"]["requested"] == 3
    assert report["counts"]["episodes"] == 2


def test_count_invariants_flags_more_episodes_than_requested():
    """多一集：指定 1 集、实际 2 集 → 同样硬失败（多拆也不允许）。"""
    plan = {"episodes": [_ep(1, [_used(1, 1, 4)]), _ep(2, [_used(2, 1, 2), _used(3, 1, 2)])]}
    report = episode_plan.count_invariants(plan, SOURCE, requested=1)

    assert report["ok"] is False
    assert "指定 1 集，实际 2 集" in _count_errors(report)


def test_count_invariants_flags_broken_episode_numbering():
    """集号断档：第 2 个分集写的是 EP-003 → 文案点名位置与实际集号。"""
    plan = {"episodes": [_ep(1, [_used(1, 1, 4)]),
                         _ep(3, [_used(2, 1, 2), _used(3, 1, 2)])]}
    report = episode_plan.count_invariants(plan, SOURCE)

    assert report["ok"] is False
    assert ("分集编号必须从 EP-001 连续：第 2 个分集写的是 EP-003"
            in _count_errors(report))


def test_count_invariants_flags_empty_episode_when_all_spans_deferred():
    """空集：第 2 集只有 deferred 区间 → 没有可演原文，硬失败并计入 counts。"""
    plan = {"episodes": [
        _ep(1, [_used(1, 1, 4)]),
        _ep(2, [_deferred(2, 1, 2), _deferred(3, 1, 2)]),
    ]}
    report = episode_plan.count_invariants(plan, SOURCE)

    assert report["ok"] is False
    assert "第 2 集没有可演的原文（source_spans 为空或全是 deferred）" \
        in _count_errors(report)
    assert report["counts"]["empty_episodes"] == [2]
    # deferred 仍是「已登记」：空集不会同时被算成漏行。
    assert report["counts"]["missing_lines"] == 0


def test_count_invariants_flags_duplicate_coverage_with_line_range():
    """重复覆盖：两集同时覆盖第 1 章 2-3 行 → 点名章号与行区间。"""
    plan = {"episodes": [
        _ep(1, [_used(1, 1, 3)]),
        _ep(2, [_used(1, 2, 4), _used(2, 1, 2), _used(3, 1, 2)]),
    ]}
    report = episode_plan.count_invariants(plan, SOURCE)

    assert report["ok"] is False
    assert ("第 1 章第 2-3 行同时属于两个分集（重复覆盖）"
            in _count_errors(report))
    assert report["counts"]["duplicate_lines"] == 2
    assert report["counts"]["missing_lines"] == 0


def test_count_invariants_flags_unassigned_lines():
    """**章内**漏行：第 1 章第 2-3 行没有归属任何分集 → 点名章与行区间。

    这里必须留一条**章内**的漏行：整章完全无 span 属于另一条恒为 error 的硬规则
    （见 `test_whole_chapter_missing_is_error_regardless_of_ratio`）。第 1 章只有
    4 行，容忍 = `max(1, floor(4×5%)) = 1`，所以要漏 **2 行**（2 > 1）才进 errors；
    漏 1 行的形态由 `test_very_short_chapter_single_line_gap_is_only_warning` 单独守。
    本用例保护的是「章内漏行能被按行点名并被拦下」，不是占比分级本身。
    """
    plan = {"episodes": [
        _ep(1, [_used(1, 1, 1), _used(1, 4, 4)]),
        _ep(2, [_used(2, 1, 2), _used(3, 1, 2)]),
    ]}
    report = episode_plan.count_invariants(plan, SOURCE)

    assert report["ok"] is False
    assert "第 1 章第 2-3 行没有归属任何分集（漏行）" in _count_errors(report)
    assert report["counts"]["missing_lines"] == 2
    # 三章都有登记，不触发「整章未分配」硬规则。
    assert "没有分配到任何分集" not in _count_errors(report)


def test_count_invariants_records_hook_missing_episodes():
    """hook / exit_state 为空的集只进 counts（契约字段缺失由 validate_plan 报）。"""
    # 第 1 集空 hook、第 2 集空 exit_state（只关心统计口径）。
    plan = {"episodes": [_ep(1, _full_coverage_spans(), hook=""),
                         _ep(2, [_used(1, 1, 4)], exit_state="")]}
    report = episode_plan.count_invariants(plan, SOURCE)

    assert report["counts"]["hook_missing_episodes"] == [1, 2]


def test_count_invariants_without_source_skips_coverage_judgement():
    """没有原文也没有 source_index 时不猜覆盖：不报漏行/重复，只报能确定的问题。"""
    plan = {"episodes": [_ep(1, []), _ep(3, [])]}
    report = episode_plan.count_invariants(plan, "")

    assert report["counts"]["missing_lines"] == 0
    assert report["counts"]["duplicate_lines"] == 0
    assert "没有归属任何分集" not in _count_errors(report)
    # 集号断档与空集仍照实报告。
    assert "分集编号必须从 EP-001 连续" in _count_errors(report)
    assert "第 1 集没有可演的原文" in _count_errors(report)


# ─────────────────────── validate_plan(strict_count) ──────────────────────

def _ready_plan(episode_count=1):
    """用 build_semantic_plan 造一份**真正可通过硬校验**的计划。"""
    episodes = []
    if episode_count >= 1:
        episodes.append(dict(CONTRACT_TEXT, ep=1, episode_id="EP-001",
                             source_spans=[_used(1, 1, 4)],
                             state_changes=_state_change(1)))
    if episode_count >= 2:
        episodes.append(dict(CONTRACT_TEXT, ep=2, episode_id="EP-002",
                             source_spans=[_used(2, 1, 2), _used(3, 1, 2)],
                             state_changes=_state_change(2)))
    elif episode_count == 1:
        # 单集也必须覆盖全文，否则 validate_plan 会因为漏章报错。
        episodes[0]["source_spans"] = _full_coverage_spans()
    plan = episode_plan.build_semantic_plan(SOURCE, {"episodes": episodes})
    assert plan["status"] == "ready", plan.get("validation")
    return plan


def test_validate_plan_strict_count_rejects_requested_mismatch():
    """指定 2 集但只产出 1 集 → ok=False，错误文案含「指定 2 集，实际 1 集」。"""
    plan = _ready_plan(1)
    plan["requested_episode_count"] = 2

    result = episode_plan.validate_plan(plan, SOURCE, strict=True, strict_count=True)

    assert result["ok"] is False
    assert "指定 2 集，实际 1 集" in "\n".join(result["errors"])


def test_validate_plan_strict_count_default_is_true():
    """`strict_count` 缺省即 True：不显式传参也会把集数不符判死。"""
    plan = _ready_plan(1)
    plan["requested_episode_count"] = 2

    result = episode_plan.validate_plan(plan, SOURCE, strict=True)
    assert result["ok"] is False
    assert "指定 2 集，实际 1 集" in "\n".join(result["errors"])


def test_validate_plan_strict_count_false_allows_mismatch():
    """宽松路径（仅供旧闸门/外部导入显式使用）：集数不符不并入 errors。"""
    plan = _ready_plan(1)
    plan["requested_episode_count"] = 2

    result = episode_plan.validate_plan(plan, SOURCE, strict=False, strict_count=False)
    assert result["ok"] is True
    assert "指定 2 集，实际 1 集" not in "\n".join(result["errors"])


def test_validate_plan_matching_requested_count_passes():
    """指定 2 集且实际 2 集 → ok=True（硬校验不是无条件报错）。"""
    plan = _ready_plan(2)
    plan["requested_episode_count"] = 2

    result = episode_plan.validate_plan(plan, SOURCE, strict=True, strict_count=True)
    assert result["ok"] is True, result["errors"]


def test_validate_plan_old_plan_without_requested_field_is_unchanged():
    """旧计划（无 `requested_episode_count`）：默认与宽松路径结果逐字相同。"""
    plan = _ready_plan(2)
    plan.pop("requested_episode_count", None)

    strict_result = episode_plan.validate_plan(plan, SOURCE, strict=True)
    loose_result = episode_plan.validate_plan(plan, SOURCE, strict=True,
                                              strict_count=False)
    assert strict_result == loose_result
    assert strict_result["ok"] is True


def test_validate_plan_warns_capacity_empty_without_blocking_old_plan():
    """空集在 validate_plan 里**不因 capacity_empty 本身**判死（旧计划可读性不变）。

    第 2 集 used 字数为 0 仍是硬错误，但判据是「存在性」（没米下锅）而不是
    「集间比例」：2026-11-10 晚失衡比例已降为提示，0 字集单独进 errors。
    所以本用例同一件事的两半同时断言（不是放松）：`capacity_empty` 仍只走
    warning 通道；`ok=False` 来自独立判据「第 2 集没有 used 原文」。
    """
    plan = episode_plan.build_semantic_plan(SOURCE, {"episodes": [
        dict(CONTRACT_TEXT, ep=1, episode_id="EP-001",
             source_spans=[_used(1, 1, 4)], state_changes=_state_change(1)),
        dict(CONTRACT_TEXT, ep=2, episode_id="EP-002",
             source_spans=[_deferred(2, 1, 2), _deferred(3, 1, 2)],
             state_changes=_state_change(2)),
    ]})
    plan.pop("requested_episode_count", None)

    result = episode_plan.validate_plan(plan, SOURCE, strict=True)
    assert "capacity_empty: 第 2 集没有 used 原文" in result["warnings"]
    assert not any("capacity_empty" in item for item in result["errors"]), result["errors"]
    assert any("第 2 集没有 used 原文" in item for item in result["errors"]), result["errors"]
    assert result["ok"] is False


# ───────────────────────────── planning_batches ────────────────────────────

LONG_LINES = ["这是第%d行剧情内容，用来把这一章撑长一些。" % index
              for index in range(1, 121)]
LONG_SOURCE = ("第一章 长章\n" + "\n".join(LONG_LINES) +
               "\n第二章 短章\n叶飞合上族谱。\n")


def _chunk_key(chunk):
    return (int(chunk["num"]), int(chunk["_line_start"]), int(chunk["_line_end"]))


def test_planning_batches_default_never_splits_a_chapter():
    """默认：单章独用时允许超软上限，但**绝不**把一章切成两块分进两个批次。"""
    batches = episode_plan.planning_batches(LONG_SOURCE, max_chars=1000)
    keys = [_chunk_key(chunk) for batch in batches for chunk in batch]

    # 每一章只出现一次，且行区间覆盖整章。
    assert sorted(set(num for num, _, _ in keys)) == [1, 2]
    assert len(keys) == 2
    for chapter in episode_plan.chapter_index(LONG_SOURCE):
        num = int(chapter["num"])
        matched = [(start, end) for candidate, start, end in keys if candidate == num]
        assert matched == [(1, int(chapter["line_count"]))]
    # 超长章单独成批：它的字数确实超过了软上限（这是有意允许的）。
    long_batch = next(chunk for batch in batches for chunk in batch
                      if int(chunk["num"]) == 1)
    assert int(long_batch["chars"]) > 1000


def test_planning_batches_split_chapters_true_keeps_old_line_split():
    """`split_chapters=True`：沿用旧行为，超长章按行切块，行区间首尾相接。"""
    batches = episode_plan.planning_batches(LONG_SOURCE, max_chars=1000,
                                            split_chapters=True)
    keys = [_chunk_key(chunk) for batch in batches for chunk in batch]
    long_chunks = [item for item in keys if item[0] == 1]

    assert len(long_chunks) > 1
    assert long_chunks[0][1] == 1
    assert long_chunks[-1][2] == 121
    for (_, _, previous_end), (_, next_start, _) in zip(long_chunks, long_chunks[1:]):
        assert next_start == previous_end + 1


def test_planning_batches_returns_chapter_dicts_in_both_modes():
    """两种模式返回结构一致：仍是 chapter dict（含 body/_line_start/_line_end）。"""
    for split in (False, True):
        batches = episode_plan.planning_batches(SOURCE, split_chapters=split)
        for batch in batches:
            for chunk in batch:
                for key in ("num", "body", "_line_start", "_line_end",
                            "line_count", "chars"):
                    assert key in chunk


def test_planning_batches_empty_text_returns_empty():
    """空原文 → []（调用方据 len(batches)==0 自行报错）。"""
    assert episode_plan.planning_batches("") == []
    assert episode_plan.planning_batches("   ") == []

# ══════════════════════ 覆盖分级（F6，COVERAGE_TOLERANCE_RATIO） ═══════════════
#
# 为什么分级：偏差重排只能重跑**最后一批**，改不到前批。若把章内一两行的边界误差
# 判死，「指定 N 集」在分批规划里几乎必然失败；但整章级遗漏必须拦（会直接缺剧情）。
#
# 口径（**逐章按行数**，不是全文按字数——不允许用大章的富余抵消小章的缺口）：
#   容忍行数_该章 = floor(该章总行数 × COVERAGE_TOLERANCE_RATIO)
#   问题行数_该章 = missing_该章 + duplicate_该章
#   问题行数 > 容忍行数 → errors；否则 → warnings
# 反例：6 行短章只分到 1 行（漏 5 行）在全文里可能只占 1%，但整段剧情已丢，必须拦。
#
# 构造口径：`chapter_index[].line_count` **含标题行**（标题「第X章 …」自身也占 1 行），
#   「第一章 长章」+ 19 行正文 + 1 行 = 21 行 → 容忍 floor(21×0.05) = 1
#   「第一章 长章」+ 99 行正文       = 100 行 → 容忍 floor(100×0.05) = 5
#   「第一章 短章」+ 5 行正文        = 6 行  → 容忍 floor(6×0.05)  = 0
# 行号：1 = 标题行，2 起是正文行。

TOLERANCE_LINE = "文" * 100


def _tolerance_source(body_lengths):
    return "第一章 长章\n" + "\n".join("文" * length for length in body_lengths)


SOURCE_EXACT_FIVE = _tolerance_source([100] * 19 + [94])   # 21 行，容忍 1 行
SOURCE_HUNDRED_LINES = "第一章 长章\n" + "\n".join(
    TOLERANCE_LINE for _ in range(99))                     # 100 行，容忍 5 行
SOURCE_SIX_LINES = "第一章 短章\n" + "\n".join(
    "短" * 20 for _ in range(5))                           # 6 行，容忍 max(1,0)=1
SOURCE_THREE_LINES = _tolerance_source([60, 60])           # 3 行，容忍 max(1,0)=1
SOURCE_TWENTY_LINES = _tolerance_source([100] * 19)        # 20 行，容忍 max(1,1)=1

# 21 行原文：漏第 3 行（容忍内，warning）。
MISSING_ONE_LINE_SPANS = [
    {"chapter": 1, "start_line": 1, "end_line": 2},
    {"chapter": 1, "start_line": 4, "end_line": 21},
]
# 21 行原文：漏第 3-4 行（2 > 容忍 1，error）。
MISSING_TWO_LINE_SPANS = [
    {"chapter": 1, "start_line": 1, "end_line": 2},
    {"chapter": 1, "start_line": 5, "end_line": 21},
]


def _spans_of_lines(lines):
    """把行号列表折成连续区间（同一集可以有多个不相邻区间）。"""
    spans = []
    for line in lines:
        if spans and line == spans[-1][1] + 1:
            spans[-1][1] = line
        else:
            spans.append([line, line])
    return [_used(1, start, end) for start, end in spans]


def _split_lines(lines, count):
    """把行号均分给 count 集（多的给前面的集，保持递增）。"""
    size, extra = divmod(len(lines), count)
    chunks, cursor = [], 0
    for position in range(count):
        take = size + (1 if position < extra else 0)
        chunks.append(lines[cursor:cursor + take])
        cursor += take
    return chunks


def test_count_invariants_tolerates_missing_coverage_within_ratio():
    """容差内漏行（21 行章漏 1 行，容忍 floor(21×0.05)=1）→ 只发 warning。"""
    plan = {"episodes": [_ep(1, MISSING_ONE_LINE_SPANS)]}
    report = episode_plan.count_invariants(plan, SOURCE_EXACT_FIVE)

    assert report["ok"] is True
    assert report["errors"] == []
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in report["warnings"]
    assert report["counts"]["missing_lines"] == 1


def test_count_invariants_rejects_missing_coverage_above_ratio():
    """超容差漏行（21 行章漏 2 行，2 > 容忍 1）→ 进 errors，warnings 为空。

    行数口径下「漏 1 行」恒等于容忍量（21×5%=1.05 → floor 1），所以触发 error
    必须是**漏 2 行**；这才是「章内边界误差可容忍、成段遗漏不可容忍」的分界。
    """
    plan = {"episodes": [_ep(1, MISSING_TWO_LINE_SPANS)]}
    report = episode_plan.count_invariants(plan, SOURCE_EXACT_FIVE)

    assert report["ok"] is False
    assert "第 1 章第 3-4 行没有归属任何分集（漏行）" in report["errors"]
    assert report["warnings"] == []
    assert report["counts"]["missing_lines"] == 2


def test_count_invariants_tolerates_duplicate_coverage_within_ratio():
    """容差内重复覆盖（重叠 1 行 = 容忍 1 行）→ 只发 warning。"""
    plan = {"episodes": [
        _ep(1, [_used(1, 1, 2)]),
        _ep(2, [_used(1, 2, 21)]),
    ]}
    report = episode_plan.count_invariants(plan, SOURCE_EXACT_FIVE)

    assert report["ok"] is True
    assert report["errors"] == []
    assert "第 1 章第 2-2 行同时属于两个分集（重复覆盖）" in report["warnings"]
    assert report["counts"]["duplicate_lines"] == 1
    assert report["counts"]["missing_lines"] == 0


def test_count_invariants_rejects_duplicate_coverage_above_ratio():
    """超容差重复覆盖（重叠 2 行 > 容忍 1 行）→ 进 errors，warnings 为空。"""
    plan = {"episodes": [
        _ep(1, [_used(1, 1, 3)]),
        _ep(2, [_used(1, 2, 21)]),
    ]}
    report = episode_plan.count_invariants(plan, SOURCE_EXACT_FIVE)

    assert report["ok"] is False
    assert "第 1 章第 2-3 行同时属于两个分集（重复覆盖）" in report["errors"]
    assert report["warnings"] == []
    assert report["counts"]["duplicate_lines"] == 2
    assert report["counts"]["missing_lines"] == 0


def test_coverage_tolerance_boundary_exact_five_percent_versus_slightly_over():
    """阈值边界（**逐章行数**口径）：漏 5 行 = 容忍量 → warning；漏 6 行 → error。

    100 行章（标题 + 99 行正文）容忍 `floor(100×5%) = 5`；两侧用同一章、只改漏的
    行数，所以差异只可能来自 `问题行数 > 容忍行数` 这一行比较（边界落在 `>`）。
    """
    assert episode_plan.COVERAGE_TOLERANCE_RATIO == 0.05
    assert int(100 * episode_plan.COVERAGE_TOLERANCE_RATIO) == 5

    tolerated_spans = [
        {"chapter": 1, "start_line": 1, "end_line": 2},
        {"chapter": 1, "start_line": 8, "end_line": 100},   # 漏 3..7 = 5 行
    ]
    rejected_spans = [
        {"chapter": 1, "start_line": 1, "end_line": 2},
        {"chapter": 1, "start_line": 9, "end_line": 100},   # 漏 3..8 = 6 行
    ]
    tolerated = episode_plan.count_invariants(
        {"episodes": [_ep(1, tolerated_spans)]}, SOURCE_HUNDRED_LINES)
    rejected = episode_plan.count_invariants(
        {"episodes": [_ep(1, rejected_spans)]}, SOURCE_HUNDRED_LINES)

    assert tolerated["ok"] is True and tolerated["warnings"] and not tolerated["errors"]
    assert "第 1 章第 3-7 行没有归属任何分集（漏行）" in tolerated["warnings"]
    assert rejected["ok"] is False and rejected["errors"] and not rejected["warnings"]
    assert "第 1 章第 3-8 行没有归属任何分集（漏行）" in rejected["errors"]
    assert tolerated["counts"]["missing_lines"] == 5
    assert rejected["counts"]["missing_lines"] == 6


def _eleven_episodes_with_missing_line():
    """11 集覆盖 20 行（第 3 行故意漏掉，21 行章的容忍量是 1 行），用于集数硬门用例。"""
    covered = [line for line in range(1, 22) if line != 3]
    return [_ep(index, _spans_of_lines(chunk))
            for index, chunk in enumerate(_split_lines(covered, 11), start=1)]


def test_episode_count_gate_is_not_diluted_by_tolerated_gap():
    """指定 12 集实际 11 集 + 5% 漏行：集数不符仍是 error，漏行仍在 warnings。"""
    plan = {"episodes": _eleven_episodes_with_missing_line()}
    report = episode_plan.count_invariants(plan, SOURCE_EXACT_FIVE, requested=12)

    assert report["ok"] is False
    assert "指定 12 集，实际 11 集" in report["errors"]
    # 漏行被容忍到 warnings，没有被顺带升级成 error。
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in report["warnings"]
    assert not any("没有归属任何分集" in item for item in report["errors"])


def _tolerance_plan(source, episodes):
    """造一份可通过硬校验的 plan 骨架（source_index / hash / capacity 齐全）后换集。"""
    base = episode_plan.build_semantic_plan(source, {"episodes": [
        dict(CONTRACT_TEXT, ep=1, episode_id="EP-001", source_spans=[_used(1, 1, 21)],
             state_changes=_state_change(1))]})
    assert base["status"] == "ready", base.get("validation")
    base["episodes"] = episodes
    base["episode_count"] = len(episodes)
    base["status"] = "ready"
    return base


def test_validate_plan_passes_tolerated_gap():
    """容差内漏行：validate_plan 把覆盖问题并入 warnings，ok 仍为 True。"""
    plan = _tolerance_plan(SOURCE_EXACT_FIVE, [_ep(1, MISSING_ONE_LINE_SPANS)])
    result = episode_plan.validate_plan(plan, SOURCE_EXACT_FIVE, strict=True)

    assert result["ok"] is True, result["errors"]
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in result["warnings"]
    # validate_plan 自身的未分配区间文案（两段式）同样降级为 warning。
    assert any("存在未分配区间" in item for item in result["warnings"])
    assert not any("漏行" in item or "未分配区间" in item for item in result["errors"])


def test_validate_plan_blocks_gross_gap():
    """超容差漏行（21 行章漏 2 行 > 容忍 1）→ 覆盖问题进 errors，ok 为 False。"""
    plan = _tolerance_plan(SOURCE_EXACT_FIVE, [_ep(1, MISSING_TWO_LINE_SPANS)])
    result = episode_plan.validate_plan(plan, SOURCE_EXACT_FIVE, strict=True)

    assert result["ok"] is False
    assert any("存在未分配区间" in item for item in result["errors"])
    assert not any("存在未分配区间" in item for item in result["warnings"])


def test_validate_plan_still_rejects_count_mismatch_with_tolerated_gap():
    """容差内漏行不豁免集数硬门：指定 12 集实际 11 集 → ok False 且文案逐字。"""
    plan = _tolerance_plan(SOURCE_EXACT_FIVE, _eleven_episodes_with_missing_line())
    plan["requested_episode_count"] = 12
    result = episode_plan.validate_plan(plan, SOURCE_EXACT_FIVE, strict=True,
                                        strict_count=True)

    assert result["ok"] is False
    assert "指定 12 集，实际 11 集" in "\n".join(result["errors"])
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in result["warnings"]

# ═══════════════ 整章未被分配：恒为 error，不参与 5% 容差 ═════════════════
#
# 为什么单列一条硬规则：短章被整章丢弃时，它的字数占比很容易小于 5%——
# 若跟着「章内边界误差」一起被容差放行，就会出现「任务成功落盘、整段剧情丢失」
# 的静默事故（实测 3 章 2050/40/2050 字、漏第 2 整章 = 0.99%）。因此
# 「第 N 章没有分配到任何分集」恒为 error；**章内**部分漏行/重复覆盖仍按
# COVERAGE_TOLERANCE_RATIO 分级（上一组用例保护的就是这件事）。

# 长 / 短 / 长：短章（40 字）远小于总字数 5%，用来证明判定与占比无关。
WHOLE_CHAPTER_SOURCE = (
    "第一章 长章\n" + "\n".join("文" * 100 for _ in range(20)) + "\n"
    "第二章 短章\n" + "短" * 34 + "\n"
    "第三章 长章\n" + "\n".join("文" * 100 for _ in range(20)) + "\n"
)


def test_whole_chapter_missing_is_error_regardless_of_ratio():
    """整章未分配 → error，即使该章字数占比 < 5%（不是靠大占比才被抓到）。"""
    chapters = episode_plan.chapter_index(WHOLE_CHAPTER_SOURCE)
    assert [int(row["num"]) for row in chapters] == [1, 2, 3]

    # 先把「<5%」这件事本身算出来并断言：占比口径与实现一致（逐行 len 求和）。
    def _chars(row):
        return sum(len(line) for line in str(row["body"]).splitlines())

    total_chars = sum(_chars(row) for row in chapters)
    dropped_chars = _chars(chapters[1])
    ratio = dropped_chars / total_chars
    assert ratio < episode_plan.COVERAGE_TOLERANCE_RATIO
    assert dropped_chars < sum(_chars(row) for row in (chapters[0], chapters[2]))

    # 计划只覆盖第 1、3 章；第 2 章完全没有任何 span（used / deferred 都没有）。
    plan = {"episodes": [
        _ep(1, [_used(1, 1, int(chapters[0]["line_count"]))]),
        _ep(2, [_used(3, 1, int(chapters[2]["line_count"]))]),
    ]}
    report = episode_plan.count_invariants(plan, WHOLE_CHAPTER_SOURCE)

    assert report["ok"] is False
    assert "第 2 章没有分配到任何分集" in "\n".join(report["errors"])


# 追加规划（append_only）：新章本来就不在旧计划的职责范围内，整章缺失规则
# 不得把它误报成 error——豁免与「新章未规划」的既有语义一致。
LONG_SOURCE_V1 = "第一章 旧章\n叶飞走进祠堂。\n对手挡住他。\n"
LONG_SOURCE_V2 = LONG_SOURCE_V1 + "第二章 新章\n密信上写着一个名字。\n"


def test_append_only_new_chapter_is_not_reported_as_whole_chapter_missing():
    """`append_only=True` + 新章未规划 → 放行（整章缺失规则不误伤追加模式）。"""
    plan = episode_plan.build_semantic_plan(LONG_SOURCE_V1, {"episodes": [
        dict(CONTRACT_TEXT, ep=1, episode_id="EP-001", source_spans=[_used(1, 1, 3)],
             state_changes=_state_change(1))]})
    assert plan["status"] == "ready", plan.get("validation")

    result = episode_plan.validate_plan(plan, LONG_SOURCE_V2, append_only=True)

    assert result["ok"] is True, result["errors"]
    assert result["errors"] == []
    assert not any("没有分配到任何分集" in item for item in result["errors"])
    # 新章照旧记账在 unplanned_chapters（有意豁免，不是漏检）。
    assert result["unplanned_chapters"] == [2]

# ─────────── 逐章容差：小章的缺口不得被大章的富余抵消（本次修复靶心） ──────────

def test_short_chapter_mostly_uncovered_is_error():
    """6 行短章只分到 1 行（漏 5 行）→ 必须 error，哪怕全文占比只有个位数。

    容忍行数是 `max(1, floor(章行数 × 5%))`：6 行章 → max(1, 0) = 1，所以漏 5 行
    远超容忍。这条是「不允许用大章富余抵消小章缺口」的最小复现——旧的全文字数
    口径下它的占比约 1.27%，会被放行。
    """
    tolerance = max(1, int(6 * episode_plan.COVERAGE_TOLERANCE_RATIO))
    assert tolerance == 1
    assert 5 > tolerance          # 漏 5 行仍超容忍 → error

    plan = {"episodes": [_ep(1, [_used(1, 1, 1)])]}      # 只登记标题行
    report = episode_plan.count_invariants(plan, SOURCE_SIX_LINES)

    assert report["ok"] is False
    assert "第 1 章第 2-6 行没有归属任何分集（漏行）" in report["errors"]
    assert report["warnings"] == []
    assert report["counts"]["missing_lines"] == 5


def test_multi_chapter_gap_errors_only_point_at_the_bad_chapter():
    """A 章 100 行漏 1 行（容忍 5 → warning）+ B 章 6 行漏 5 行（容忍 0 → error）。

    两章各自判定：B 章的 error 不得把 A 章的 warning 吞掉，也不得把 A 章写成 error
    ——否则「逐章分级」就退化回「整份计划一刀切」。
    """
    source = ("第一章 长章\n" + "\n".join(TOLERANCE_LINE for _ in range(99)) + "\n"
              "第二章 短章\n" + "\n".join("短" * 20 for _ in range(5)) + "\n")
    chapters = episode_plan.chapter_index(source)
    assert [int(row["num"]) for row in chapters] == [1, 2]
    assert [int(row["line_count"]) for row in chapters] == [100, 6]

    plan = {"episodes": [
        # A 章：漏第 3 行（1 ≤ 容忍 5）。
        _ep(1, [_used(1, 1, 2), _used(1, 4, 100)]),
        # B 章：只登记标题行，漏第 2-6 行（5 > 容忍 0）。
        _ep(2, [_used(2, 1, 1)]),
    ]}
    report = episode_plan.count_invariants(plan, source)

    assert report["ok"] is False
    # A 章留在 warning 通道（没被 B 章的错误吞掉）。
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in report["warnings"]
    assert not any("第 1 章" in item for item in report["errors"])
    # errors 只点 B 章。
    assert report["errors"] == ["第 2 章第 2-6 行没有归属任何分集（漏行）"]
    assert report["counts"]["missing_lines"] == 6

def test_very_short_chapter_single_line_gap_is_only_warning():
    """3 行极短章漏 1 行 → 只发 warning（`max(1,·)` 消除了「漏一行即判死」的假失败）。

    容忍 = `max(1, floor(3×5%)) = 1`，问题行数 1 **不大于** 容忍，所以留在 warning
    通道。没有 `max(1,·)` 时这里会是 1 > 0 → error，等于把正常行边界误差判死。
    """
    assert max(1, int(3 * episode_plan.COVERAGE_TOLERANCE_RATIO)) == 1

    plan = {"episodes": [_ep(1, [_used(1, 1, 2)])]}       # 覆盖前两行，漏第 3 行
    report = episode_plan.count_invariants(plan, SOURCE_THREE_LINES)

    assert report["ok"] is True
    assert report["errors"] == []
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in report["warnings"]
    assert report["counts"]["missing_lines"] == 1


def test_tolerance_is_continuous_across_nineteen_and_twenty_lines():
    """19→20 行不再跳变：20 行章漏 1 行 → warning，漏 2 行 → error。

    `floor(19×5%) = 0`、`floor(20×5%) = 1` 的旧写法会让容忍量在这里突变；改成
    `max(1, ·)` 后两档容忍都是 1，分界只由「问题行数 > 容忍」这一处决定。
    """
    assert max(1, int(19 * episode_plan.COVERAGE_TOLERANCE_RATIO)) == 1
    assert max(1, int(20 * episode_plan.COVERAGE_TOLERANCE_RATIO)) == 1

    one_line_gap = [_used(1, 1, 2), _used(1, 4, 20)]      # 漏第 3 行 = 1 行
    two_line_gap = [_used(1, 1, 2), _used(1, 5, 20)]      # 漏第 3-4 行 = 2 行
    tolerated = episode_plan.count_invariants(
        {"episodes": [_ep(1, one_line_gap)]}, SOURCE_TWENTY_LINES)
    rejected = episode_plan.count_invariants(
        {"episodes": [_ep(1, two_line_gap)]}, SOURCE_TWENTY_LINES)

    assert tolerated["ok"] is True and tolerated["warnings"] and not tolerated["errors"]
    assert "第 1 章第 3-3 行没有归属任何分集（漏行）" in tolerated["warnings"]
    assert rejected["ok"] is False and rejected["errors"] and not rejected["warnings"]
    assert "第 1 章第 3-4 行没有归属任何分集（漏行）" in rejected["errors"]
    assert tolerated["counts"]["missing_lines"] == 1
    assert rejected["counts"]["missing_lines"] == 2