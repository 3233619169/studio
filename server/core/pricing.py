# -*- coding: utf-8 -*-
"""server/core/pricing.py — deterministic paid-action quotes backed by env settings."""

from __future__ import annotations

from typing import Any

from server.settings import get_settings

PAID_ACTIONS = ("asset-image", "shot-video", "segment-video", "tts", "asset-prompts-batch")


def _count(params: dict[str, Any], default: int = 1) -> int:
    raw = params.get("count", default)
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return default


def quote(action: str, params: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, str]]]:
    """Return (work_order, cost, problems). `estimated_cny=None` means token-priced."""
    settings = get_settings()
    count = _count(params)
    problems: list[dict[str, str]] = []

    if action == "asset-image":
        unit = "image"
        estimated = round(settings.price_asset_image_cny * count, 4)
        basis = f"¥{settings.price_asset_image_cny:.2f}/张 × {count}"
    elif action in {"shot-video", "segment-video"}:
        unit = "second"
        seconds = params.get("seconds") or params.get("duration")
        if seconds is None:
            seconds = 5 * count
        try:
            seconds = max(1, int(seconds))
        except (TypeError, ValueError):
            seconds = 5 * count
        estimated = round(settings.price_video_second_cny * seconds, 4)
        basis = f"¥{settings.price_video_second_cny:.2f}/秒 × {seconds} 秒"
    elif action == "tts":
        unit = "100_chars"
        text = str(params.get("text") or "")
        chars = max(len(text), 100 * count)
        estimated = round(settings.price_tts_100_chars_cny * (chars / 100), 4)
        basis = f"¥{settings.price_tts_100_chars_cny:.2f}/百字 × {chars} 字"
    elif action == "asset-prompts-batch":
        unit = "token"
        estimated = None
        basis = "token 计费，未配置单价（不编造）"
    else:
        unit = "unknown"
        estimated = None
        basis = "未知动作，未报价"
        problems.append(
            {
                "code": "unknown-action",
                "message": f"不支持的付费动作：{action}",
                "fix": "使用 asset-image / shot-video / segment-video / tts / asset-prompts-batch",
            }
        )

    if estimated is not None and estimated > settings.episode_cost_cap_cny:
        problems.append(
            {
                "code": "cost-cap",
                "message": f"预估 ¥{estimated:.2f} 超过单章上限 ¥{settings.episode_cost_cap_cny:.2f}",
                "fix": "减少数量/秒数，或调整 STUDIO_EPISODE_COST_CAP_CNY",
            }
        )

    work_order = {"kind": action, "unit": unit, "count": count, "items": params.get("items", [])}
    cost = {"estimated_cny": estimated, "basis": basis}
    return work_order, cost, problems
