#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：纯计算模块，判据由 tests/test_chapter_quota.py 覆盖
"""批次章数配额（C-CHAPTER-QUOTA@1）。

章节规划是**分批**跑的：每一批只看到本批原文，但过去每批都收到同一个全局 N，没有任何
「你该产出几章」的分配——于是指定 12 章却产出 11 章，且没有代码比对（R2 的成因）。
本模块只回答两件事：

1. ``allocate``  每批该产几章（指定模式下各批之和 == N，每项落在 1~10）；
2. ``rebalance`` 产出与目标差几章 → 该重跑哪一批、配额改成多少。

设计约束（逐条对应契约）：

- **纯计算**：无 IO、无模型调用、无文件写入、无全局状态；同参必同结果。
- **单一容量来源**：单章原文容量只从 ``chapter_budget.chars_for_seconds`` 派生；
  本模块不新造「字/秒」系数。
- **不静默凑数**：指定章数超出「批次数 × 每批上限/下限」时抛 ``ValueError``，
  文案点名数字，调用方直接把它变成任务失败文案（不落盘）。
- **空输入不抛错**：``batch_source_chars == []`` → ``[]``；调用方据
  ``len(batches) == 0`` 自行报错。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from studio_core import chapter_budget


QUOTA_MIN = 1     # 每批至少 1 章
QUOTA_MAX = 10    # 每批至多 10 章（与既有「完整章数不超过 10 章」提示一致）

# 单章原文容量下限（沿用旧 episode_plan.MIN_SOURCE_CHARS 的值 1400；
# 新 chapter_plan 契约不再导出该常量，故本地收口）。
MIN_CHAPTER_CHARS = 1400

_UPPER_ERROR = "指定 %d 章超出批次可承载上限（每批不超过 %d 章，共 %d 批）"
_LOWER_ERROR = "指定 %d 章少于批次数（共 %d 批，每批至少 %d 章）"
_REBALANCE_ERROR = "指定 %d 章，按批次最多只能产出 %d 章"


def _positive_int(value: Any) -> Optional[int]:
    """正整数 → int；其余（bool / 小数 / 字符串 / 非正数）→ None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    return None


def _clamp(value: int, low: int = QUOTA_MIN, high: int = QUOTA_MAX) -> int:
    return max(low, min(high, int(value)))


def per_chapter_source_chars(target_seconds: Any) -> int:
    """单章原文容量（唯一来源：``chapter_budget.chars_for_seconds``）。

    秒数先经 ``normalize_target_seconds`` 归一（纯数值清洗，非法值退 0）；
    归一后无有效秒数时直接落到单章容量下限 ``MIN_CHAPTER_CHARS``。
    """
    seconds = chapter_budget.normalize_target_seconds(target_seconds)
    if seconds <= 0:
        return MIN_CHAPTER_CHARS
    capacity = chapter_budget.chars_for_seconds(seconds)
    return max(MIN_CHAPTER_CHARS, int(round(capacity)))


def allocate(batch_source_chars: List[int], *, target_seconds: Any,
             target_chapters: Optional[int] = None) -> List[int]:
    """逐批章数配额。``len(返回值) == len(batch_source_chars)``，每项在 [1, 10]。

    smart（``target_chapters is None``）::

        q[i] = clamp(round(chars_i / per_ch), 1, 10)

    ``chars_i`` 为 0 时取 1（后续 ``count_invariants`` 会因空集报错）。

    custom（给了正整数 N）::

        raw_i = N * chars_i / sum(chars)
        q_i   = max(1, floor(raw_i))
        余量按小数余数轮流 ±1（上限 10 / 下限 1），仍凑不齐 → ValueError

    保证 ``sum(返回值) == target_chapters``。指定章数超出批次可承载范围时抛
    ``ValueError``，文案逐字对应契约两条。
    """
    chars = [max(0, int(value or 0)) for value in batch_source_chars]
    if not chars:
        return []

    per_ch = per_chapter_source_chars(target_seconds)
    if target_chapters is None:
        return [_clamp(int(round(chars_i / per_ch)) if per_ch else QUOTA_MIN)
                for chars_i in chars]

    total_target = _positive_int(target_chapters)
    if total_target is None:
        raise ValueError("章数必须是正整数")
    batch_total = len(chars)
    upper = QUOTA_MAX * batch_total
    lower = QUOTA_MIN * batch_total
    if total_target > upper:
        raise ValueError(_UPPER_ERROR % (total_target, QUOTA_MAX, batch_total))
    if total_target < lower:
        raise ValueError(_LOWER_ERROR % (total_target, batch_total, QUOTA_MIN))

    total_chars = sum(chars)
    if total_chars == 0:
        # 没有字数依据时按批平均分摊（上限/下限的不可行区间已在上面挡掉，
        # 所以 base ≥ 1、base + 1 ≤ 10 恒成立）。
        base, remainder = divmod(total_target, batch_total)
        return [base + 1 if index < remainder else base
                for index in range(batch_total)]

    raw = [total_target * value / total_chars for value in chars]
    # **先夹到 [1, 10]，再补/削**：按比例算出的单批值可能远超上限（例如
    # [1, 100000] 指定 20 章会算出 19 章），夹上限后 sum 可能小于 N——多出来
    # 的章数必须继续分给「未达上限」的批次。否则会返回 19 这种越界配额，并让
    # 提示词同时说「恰好 19 章」和「完整章数不超过 10 章」，自相矛盾。
    quotas = [_clamp(max(QUOTA_MIN, int(raw_i + 1e-9))) for raw_i in raw]
    rest = total_target - sum(quotas)

    if rest > 0:
        # 小数余数大的先加，已到上限的批跳过。
        order = sorted(range(batch_total),
                       key=lambda i: (-(raw[i] - int(raw[i] + 1e-9)), i))
        while rest > 0:
            progressed = False
            for index in order:
                if rest <= 0:
                    break
                if quotas[index] < QUOTA_MAX:
                    quotas[index] += 1
                    rest -= 1
                    progressed = True
            if not progressed:
                raise ValueError(_UPPER_ERROR % (total_target, QUOTA_MAX, batch_total))
    elif rest < 0:
        # 小数余数小的先减，已到下限的批跳过。
        order = sorted(range(batch_total),
                       key=lambda i: (raw[i] - int(raw[i] + 1e-9), i))
        deficit = -rest
        while deficit > 0:
            progressed = False
            for index in order:
                if deficit <= 0:
                    break
                if quotas[index] > QUOTA_MIN:
                    quotas[index] -= 1
                    deficit -= 1
                    progressed = True
            if not progressed:
                raise ValueError(_LOWER_ERROR % (total_target, batch_total, QUOTA_MIN))

    assert sum(quotas) == total_target, "配额之和必须等于指定章数"
    return quotas


def rebalance(quotas: List[int], actual: List[int], *,
              target_chapters: Optional[int] = None) -> Dict[str, Any]:
    """产出与目标的差额 → 需要重跑的批次与调整后的配额（C-CHAPTER-QUOTA@1）。

    - smart（``target_chapters is None``）：没有硬目标，恒 ``ok`` 且不重跑。
    - custom：差额只补在**最后一批**——它没有后继批次，补多补少不会连带把
      其它批次的配额顶穿；补不齐时返回 ``ok=False`` 且 ``quotas=None``，由调用方
      直接任务失败（不落盘、不提供「按实际章数继续」）。

    **自洽判据**：目标不是「配额之和等于 N」，而是
    「按这个新配额重跑最后一批后，最终能产出恰好 N 章」::

        new_last = clamp(N - sum(actual[:-1]), QUOTA_MIN, QUOTA_MAX)
        自洽     ⇔ sum(actual[:-1]) + new_last == N

    为什么不是 ``quotas[-1] + diff``：那会把最后一批的历史偏差**重复计一次**
    （``diff = N - sum(actual)`` 已包含最后一批的少产/多产），当最后一批实际产出
    与它的配额不等时会多算/少算，导致「首批少 1 章」这类偏差永远凑不齐——重排
    兜底形同虚设。``actual[-1]`` 只说明上一轮最后一批产了多少，新配额要回答的是
    「前批实际已定，最后一批还差几章才够 N」，所以直接由 ``N - sum(actual[:-1])``
    推出。``actual[-1]`` 与 ``quotas[-1]`` 相等时两种写法结果相同，不相等时只有
    本判据能让示例「首批少 1 章 → 重排 → 重跑最后一批 → 通过」可达。
    """
    plan_quotas = [int(value) for value in quotas]
    if target_chapters is None:
        return {"ok": True, "rerun": [], "quotas": plan_quotas, "error": ""}

    total_target = _positive_int(target_chapters)
    if total_target is None:
        raise ValueError("章数必须是正整数")
    counts = [int(value or 0) for value in actual]
    if sum(counts) == total_target:
        return {"ok": True, "rerun": [], "quotas": plan_quotas, "error": ""}

    if not plan_quotas:
        # 没有任何批次可重跑：前批实际就是全部产出。
        projected = sum(counts[:-1])
        return {"ok": False, "rerun": [], "quotas": None,
                "error": _REBALANCE_ERROR % (total_target, projected)}

    last = len(plan_quotas)          # 最后一批的 1 起索引
    prefix = sum(counts[:-1])
    new_last = _clamp(total_target - prefix)
    projected = prefix + new_last
    if projected != total_target:
        return {"ok": False, "rerun": [], "quotas": None,
                "error": _REBALANCE_ERROR % (total_target, projected)}
    return {"ok": True, "rerun": [last],
            "quotas": plan_quotas[:-1] + [new_last], "error": ""}