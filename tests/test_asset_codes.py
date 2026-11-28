# -*- coding: utf-8 -*-
"""tests/test_asset_codes.py — Task 0.2 asset_codes 文法与分配测试。"""

from __future__ import annotations

import pytest

from studio_core import asset_codes


def test_normalize_valid_codes():
    assert asset_codes.normalize("CHR-001") == (None, "CHR-001", "base", None)
    assert asset_codes.normalize("CHR-001-O1") == (None, "CHR-001", "outfit", 1)
    assert asset_codes.normalize("CHR-001-S1") == (None, "CHR-001", "state", 1)
    assert asset_codes.normalize("CHR-001-D2") == (None, "CHR-001", "disguise", 2)
    assert asset_codes.normalize("CHR-001-F3") == (None, "CHR-001", "form", 3)
    assert asset_codes.normalize("PROP-001") == (None, "PRP-001", "base", None)
    assert asset_codes.normalize("ENT-CHR-001") == ("ENT-CHR-001", "CHR-001", "base", None)
    assert asset_codes.normalize("ENT-PROP-002") == ("ENT-PRP-002", "PRP-002", "base", None)
    assert asset_codes.normalize("VOICE-001") == (None, "VOICE-001", "base", None)


@pytest.mark.parametrize(
    "bad_code",
    [
        "CHR-001-O1B",
        "O1B",
        "CHR-001-O100",
        "CHR-001-O0",
        "VOICE-001-S1",
        "GRP-001-D1",
        "GRP-001-F1",
        "ENT-CHR-001-O1",
        "",
        "CHR-1",
    ],
)
def test_normalize_rejects_invalid_codes(bad_code):
    with pytest.raises(asset_codes.InvalidAssetCode):
        asset_codes.normalize(bad_code)


def test_parse_look_id_suffix_variant_and_base():
    parsed = asset_codes.parse_look_id("CHR-001-O2", expected_variant="outfit", expected_base="CHR-001")
    assert parsed.base_code == "CHR-001"
    assert parsed.variant_type == "outfit"
    assert parsed.n == 2

    parsed_base = asset_codes.parse_look_id("CHR-001", expected_variant="base", expected_base="CHR-001")
    assert parsed_base == ("CHR-001", "base", None)

    with pytest.raises(asset_codes.InvalidAssetCode):
        asset_codes.parse_look_id("CHR-001-O1B")
    with pytest.raises(asset_codes.InvalidAssetCode):
        asset_codes.parse_look_id("CHR-001-O1", expected_variant="state")
    with pytest.raises(asset_codes.InvalidAssetCode):
        asset_codes.parse_look_id("CHR-001-O1", expected_variant="base")
    with pytest.raises(asset_codes.InvalidAssetCode):
        asset_codes.parse_look_id("CHR-001-O1", expected_base="CHR-002")
    with pytest.raises(asset_codes.InvalidAssetCode):
        asset_codes.parse_look_id("CHR-001-O01")


def test_alloc_look_id_and_exhaustion():
    assert asset_codes.alloc_look_id("CHR-001", "base", []) == "CHR-001"
    assert asset_codes.alloc_look_id("CHR-001", "outfit", ["CHR-001"]) == "CHR-001-O1"
    assert asset_codes.alloc_look_id({"base_code": "CHR-001"}, "outfit", ["CHR-001", "CHR-001-O1", "CHR-001-O3"]) == "CHR-001-O2"

    full = [f"CHR-001-S{i}" for i in range(1, 100)]
    with pytest.raises(asset_codes.LookIdExhausted):
        asset_codes.alloc_look_id("ENT-CHR-001", "state", full)


def test_entity_id_and_uid_helpers():
    assert asset_codes.entity_id_for("CHR-001") == "ENT-CHR-001"
    assert asset_codes.entity_id_for("PROP-005") == "ENT-PRP-005"
    assert asset_codes.alloc_uid(1) == "LK-000001"
    assert asset_codes.kind_for_code("ENT-GRP-001") == "group"
    assert asset_codes.kind_for_code("VOICE-001") == "voice"
