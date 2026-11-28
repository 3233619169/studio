# -*- coding: utf-8 -*-
"""tests/test_asset_upsert.py — 资产提示词 upsert：一个资产只有一个块。"""
import json
import os
import sys

from fastapi.testclient import TestClient

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import asset_prompt  # noqa: E402
from server.app import create_app  # noqa: E402
from server.core.asset_prompt_spec import validate_asset_prompt  # noqa: E402


def _project(tmp_path, with_anchors=True):
    root = tmp_path / "drama"
    (root / "assets").mkdir(parents=True)
    (root / "scripts").mkdir()
    from studio_core import asset_store

    asset_store.ensure_empty_v2(str(root))
    design_text = "第 1 章「少年眉目清冷」" if with_anchors else ""
    locks = {}
    if with_anchors:
        # 原文依据 / 年龄锚是资产卡的来源字段，落 registry prompt_locks（单一真源）。
        locks = {
            "face": "### 外观 10 项\n"
                    "原文依据：第 1 章「少年眉目清冷」\n"
                    "年龄锚：18 岁\n"
                    "① 脸型骨相：窄长清瘦脸",
            "outfit_form": "旧提示词正文",
            "fact_status": "confirmed",
        }
    ops = [
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "叶飞",
         **({"prompt_locks": locks} if locks else {})},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1, "segment": 1}, "design_text": design_text},
    ]
    asset_store.mutate_batch(str(root), expected_revision=0, ops=ops)
    (root / "studio_config.json").write_text(
        json.dumps({"gates": {"script": "warn"}}), encoding="utf-8"
    )
    return str(root)


def test_upsert_replaces_section_and_keeps_card_fields(tmp_path):
    p = _project(tmp_path)
    from studio_core import asset_render, asset_store
    for i in range(10):
        asset_prompt.write_prompt_section(p, "character", "叶飞", "CHR-001",
                                          f"第 {i} 版母图提示词：深景深，纯白，3:4。")
    reg = asset_store.load_registry(p, strict=True)
    assert len(reg.identities) == 1
    assert "第 9 版母图提示词" in (reg.identities["ENT-CHR-001"].prompt_locks.master_prompt or "")
    rendered = asset_render.render_prompt_md(p, "character", registry=reg, write=False)
    assert rendered.count("## 角色：叶飞") == 1


def test_update_prompt_api_autofills_and_upserts(tmp_path):
    p = _project(tmp_path)
    client = TestClient(create_app())
    res = client.post("/api/assets/update_prompt", json={
        "project": p,
        "code": "CHR-001",
        "prompt": "叶飞半身像，纯白背景",
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert any("深景深" in x for x in body["validation"]["auto_fixed"])
    from studio_core import asset_store
    reg = asset_store.load_registry(p, strict=True)
    assert "叶飞半身像" in (reg.identities["ENT-CHR-001"].prompt_locks.master_prompt or "")


def test_update_prompt_api_422_when_source_fields_missing(tmp_path):
    p = _project(tmp_path, with_anchors=False)
    client = TestClient(create_app())
    res = client.post("/api/assets/update_prompt", json={
        "project": p,
        "code": "CHR-001",
        "prompt": "叶飞半身像，纯白背景",
    })
    assert res.status_code == 422
    detail = res.json()["detail"]
    assert detail["code"] == "asset.needs_input"
    assert "原文依据" in detail["fields"]
    assert "年龄锚" in detail["fields"]


def test_validate_strips_8k_and_adds_safety_lines(tmp_path):
    p = _project(tmp_path)
    result = validate_asset_prompt(
        p, "CHR-001", "叶飞", "character", "Master shot, ultra detailed 8K, UE5"
    )
    assert "8k" not in result["text"].lower()
    assert "ue5" not in result["text"].lower()
    assert "深景深" in result["text"]
    assert "零文字" in result["text"]
