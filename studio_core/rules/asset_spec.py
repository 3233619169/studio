"""交付判据的模块化入口（studio_core.rules.asset_spec）。

实现位于 `studio_core/check_delivery.py` 的 `asset_spec_impl`，这里通过延迟导入委托，
避免 `gate_engine` 与 `check_delivery` 顶层互相 import 形成环。
"""
from __future__ import annotations


def check_asset_spec(project):
    """资产卡 §〇 出图规格检查 → [(level, message), ...]。只读。"""
    from studio_core import check_delivery

    return check_delivery.asset_spec_impl(project)


def rule_ids():
    """本模块负责的规则 id（给 lint/报告登记用）。"""
    return ("asset.prompt.style_elements", "asset.prompt.anchor", "asset.prompt.source_basis")
