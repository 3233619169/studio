#!/usr/bin/env python3
# no-self-test：库文件，段长规则为纯函数、无独立 CLI；判据由 tests/test_video_model_segrule.py 覆盖
"""video_model.py — 出片模型与段长规则的唯一派生根。

为什么单独一个模块：段长区间随出片模型变化（老李口径：Seedance 2.5 推荐 25~30 秒、
下限 12 秒、16~24 秒是碎段区；2.0 与 H3 都是 4~15 秒）。同组数字一旦在骨架生成、
分镜校验、出片前拦截、提示词教学里各写一遍，就必然出现「分镜说合规、出片前拦下」
这类自相矛盾。这里的 `SegmentRule` 是三档数值的**唯一来源**，其它模块只准调用
`segment_rule()`，不得复制 12/15/16/24/25/30 这组字面量做判定分支。

依赖边界（刻意收窄）：本模块只 import 标准库，**不得** import
`server` / `prompt_rules` / `build_h3`，否则会把规则内核拖进循环依赖。
落盘用的原子写与 `gate_engine.write_atomic` 同口径（临时文件 + `os.replace`），
为了不引入 `gate_engine` 回边，这里保留一份极小的等价实现。

持久化位置：项目根 `drama_meta.json` 的顶层键 `video_model`
（与 `script_reviews` 等其它既有顶层键平级）。只读写这一个键，其它键原样保留。
"""

import json
import math
import os
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from studio_core import fsio

VIDEO_MODEL_SEEDANCE25 = "seedance25"
VIDEO_MODEL_SEEDANCE20 = "seedance20"
VIDEO_MODEL_H3 = "h3"
# 顺序固定为 2.5 / 2.0 / H3：界面下拉与接口 options 都按这个顺序渲染。
VIDEO_MODELS = (VIDEO_MODEL_SEEDANCE25, VIDEO_MODEL_SEEDANCE20, VIDEO_MODEL_H3)
# 默认档：存量项目（没有 video_model 键）必须与改动前行为逐字一致，故取 2.0。
DEFAULT_VIDEO_MODEL = VIDEO_MODEL_SEEDANCE20

_MODEL_LABELS = {
    VIDEO_MODEL_SEEDANCE25: "Seedance 2.5",
    VIDEO_MODEL_SEEDANCE20: "Seedance 2.0",
    VIDEO_MODEL_H3: "H3",
}


@dataclass(frozen=True)
class SegmentRule:
    """一个出片模型的段长规则（三档数值的唯一真源，见 plan §2.2.1 表）。

    字段语义：
    - `min_seconds` / `max_seconds`：段长硬区间。低于下限 = 内容不足（errors）；
      高于上限 = 必须拆（warnings，出片前硬拦）。
    - `preferred_min_seconds` / `preferred_max_seconds`：推荐区间。2.0/H3 与硬区间
      相同；2.5 是 25~30 秒（吃满平台上限、段缝最少）。
    - `fragment_min_seconds` / `fragment_max_seconds`：碎段区（含端点）。只有 2.5
      有；命中只提示「偏碎，建议合并」，不拦。
    - `shot_min` / `shot_max`：段内镜数区间。
    - `target_seconds`：产品固定生成目标；`None` 表示只按区间/推荐区间执行。
      平台能力仍由 `min_seconds` / `max_seconds` 表达，不能把固定目标改写成平台下限。

    `shot_min/shot_max` 的推导（不是新门禁）：固定 15 秒档受单镜 1.5~6 秒约束，
    至少需 ceil(15/6)=3 镜，最多沿用 5 镜；2.5 的推荐区间 25~30 秒按
    ceil(25/6)=5 镜起、按每镜约 3 秒取 10 镜上限。两档都与单镜上限自洽，
    不会出现「2 镜凑 15 秒」这类数学上无解的指令。
    """

    model: str
    label: str
    min_seconds: float
    max_seconds: float
    preferred_min_seconds: float
    preferred_max_seconds: float
    fragment_min_seconds: Optional[float]
    fragment_max_seconds: Optional[float]
    shot_min: int
    shot_max: int
    target_seconds: Optional[float] = None


# ── 三档规则表：全仓库唯一一处段长数值 ──────────────────────────────────
_RULES: Dict[str, SegmentRule] = {
    VIDEO_MODEL_SEEDANCE25: SegmentRule(
        model=VIDEO_MODEL_SEEDANCE25,
        label=_MODEL_LABELS[VIDEO_MODEL_SEEDANCE25],
        min_seconds=12.0,
        max_seconds=30.0,
        preferred_min_seconds=25.0,
        preferred_max_seconds=30.0,
        fragment_min_seconds=16.0,
        fragment_max_seconds=24.0,
        shot_min=5,
        shot_max=10,
    ),
    VIDEO_MODEL_SEEDANCE20: SegmentRule(
        model=VIDEO_MODEL_SEEDANCE20,
        label=_MODEL_LABELS[VIDEO_MODEL_SEEDANCE20],
        min_seconds=4.0,
        max_seconds=15.0,
        preferred_min_seconds=4.0,
        preferred_max_seconds=15.0,
        fragment_min_seconds=None,
        fragment_max_seconds=None,
        shot_min=3,
        shot_max=5,
        target_seconds=15.0,
    ),
    VIDEO_MODEL_H3: SegmentRule(
        model=VIDEO_MODEL_H3,
        label=_MODEL_LABELS[VIDEO_MODEL_H3],
        min_seconds=4.0,
        max_seconds=15.0,
        preferred_min_seconds=4.0,
        preferred_max_seconds=15.0,
        fragment_min_seconds=None,
        fragment_max_seconds=None,
        shot_min=3,
        shot_max=5,
        target_seconds=15.0,
    ),
}


def normalize_video_model(value: object) -> str:
    """任意输入 → 三档枚举之一；非法值一律落默认档，不抛、不写盘。

    只做「去空白 + 小写后精确匹配」：`"Seedance-2.5"` / `"2.5"` / `"s25"` 都不做
    模糊匹配（模糊匹配会把用户手写的未知值悄悄解释成某一档，等于替用户改设置）。
    """
    if not isinstance(value, str):
        return DEFAULT_VIDEO_MODEL
    cleaned = value.strip().lower()
    return cleaned if cleaned in _RULES else DEFAULT_VIDEO_MODEL


def segment_rule(video_model: Optional[str] = None) -> SegmentRule:
    """模型值 → 该档的 `SegmentRule`；None / 非法值 → 默认档（2.0）。"""
    return _RULES[normalize_video_model(video_model)]


def segment_dur_range(video_model: Optional[str] = None) -> Tuple[float, float]:
    """段长硬区间 `(下限, 上限)`，等价于 `segment_rule(...)` 的前两项。"""
    rule = segment_rule(video_model)
    return rule.min_seconds, rule.max_seconds


def segment_shot_range(video_model: Optional[str] = None) -> Tuple[int, int]:
    """段内镜数区间 `(下限, 上限)`，直接取规则字段（不另写公式分支）。"""
    rule = segment_rule(video_model)
    return rule.shot_min, rule.shot_max


def duration_matches_rule(rule: SegmentRule, duration: float, *, is_final: bool = False,
                          epsilon: float = 1e-6) -> bool:
    if rule.target_seconds is None:
        return rule.min_seconds - epsilon <= duration <= rule.max_seconds + epsilon
    if is_final:
        return rule.min_seconds - epsilon <= duration <= rule.target_seconds + epsilon
    return abs(duration - rule.target_seconds) <= epsilon


def allocate_fixed_durations(weights: list[float], target: float, minimum: float,
                             maximum: float) -> Optional[list[float]]:
    """按原权重配平到精确目标；无法在单项上下限内配平时返回 None。"""
    if not weights or target <= 0 or minimum <= 0 or maximum < minimum:
        return None
    if any(not math.isfinite(value) or value <= 0 for value in weights):
        return None
    if target < minimum * len(weights) - 1e-9 or target > maximum * len(weights) + 1e-9:
        return None
    result = [0.0] * len(weights)
    active = set(range(len(weights)))
    remaining = float(target)
    while active:
        weight_sum = sum(weights[index] for index in active)
        if weight_sum <= 0:
            return None
        clamped = False
        for index in sorted(active):
            proposed = remaining * weights[index] / weight_sum
            if proposed < minimum - 1e-9:
                result[index] = minimum
                remaining -= minimum
                active.remove(index)
                clamped = True
                break
            if proposed > maximum + 1e-9:
                result[index] = maximum
                remaining -= maximum
                active.remove(index)
                clamped = True
                break
        if clamped:
            continue
        for index in active:
            result[index] = remaining * weights[index] / weight_sum
        largest = max(active, key=lambda index: weights[index])
        result[largest] += target - sum(result)
        return result
    return result


def video_model_options() -> Tuple[Dict[str, str], ...]:
    """界面下拉选项：顺序固定 2.5 / 2.0 / H3，label 与规则表同源。"""
    return tuple({"value": key, "label": _MODEL_LABELS[key]} for key in VIDEO_MODELS)


def _meta_path(project_dir: str) -> str:
    return os.path.join(project_dir, "drama_meta.json")


def _read_meta(project_dir: str) -> Dict[str, object]:
    """读 drama_meta.json：缺失 / 损坏 / 顶层非对象 → 干净空对象（仍不抛）。"""
    path = _meta_path(project_dir)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as stream:
            meta = json.load(stream)
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _write_atomic(path: str, text: str) -> None:
    """原子写：实现在 `fsio.write_atomic`（全项目唯一口径）。

    `newline="\\n"` 与 drama_meta.json 既有 meta 写入的字节口径一致。
    """
    fsio.write_atomic(path, text)


def read_video_model(project_dir: str) -> str:
    """项目当前出片模型（已归一）；无设置 / 损坏 → 默认档，永不抛。"""
    return normalize_video_model(_read_meta(project_dir).get("video_model"))


def write_video_model(project_dir: str, value: object) -> str:
    """归一后写入 `drama_meta.json.video_model`，返回归一值。

    只读改写这一个键，其它键原样保留；文件不存在时新建（仅含该键）。
    写盘失败（占用 / 无权限）抛 `OSError` 给 HTTP 层转 500，绝不写一半。
    """
    normalized = normalize_video_model(value)
    meta = _read_meta(project_dir)
    meta["video_model"] = normalized
    _write_atomic(_meta_path(project_dir),
                  json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return normalized


def rule_payload(rule: SegmentRule) -> Dict[str, object]:
    """`SegmentRule` → 接口响应里的 `segment_rule` 对象（字段名与契约逐字一致）。"""
    return {
        "model": rule.model,
        "label": rule.label,
        "min_seconds": rule.min_seconds,
        "max_seconds": rule.max_seconds,
        "preferred_min_seconds": rule.preferred_min_seconds,
        "preferred_max_seconds": rule.preferred_max_seconds,
        "fragment_min_seconds": rule.fragment_min_seconds,
        "fragment_max_seconds": rule.fragment_max_seconds,
        "shot_min": rule.shot_min,
        "shot_max": rule.shot_max,
        "target_seconds": rule.target_seconds,
    }