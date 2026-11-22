# -*- coding: utf-8 -*-
"""tests/test_styles_registry.py — 画风卡中台与视觉风格注册表单元测试。"""

import os
from fastapi.testclient import TestClient
from server.app import create_app
from server.core.prompt_registry import prompt_registry


def test_styles_registry_model_and_listing(tmp_path):
    project_dir = str(tmp_path / "test_drama_styles")
    os.makedirs(project_dir, exist_ok=True)

    # 1. 列表获取
    res = prompt_registry.list_styles(project_dir)
    assert len(res["cards"]) == 5
    assert len(res["groups"]) == 14
    assert res["locked_card_code"] is None

    # 2. 获取单个卡与基线参数组
    style_k01 = prompt_registry.get_style("K01", "P01", project_dir)
    assert style_k01 is not None
    assert style_k01["card_code"] == "K01"
    assert style_k01["group_code"] == "P01"
    assert len(style_k01["merged_slots"]) == 11
    assert "character" in style_k01["asset_prompts"]
    assert "scene" in style_k01["asset_prompts"]
    assert "prop" in style_k01["asset_prompts"]
    assert len(style_k01["seedance_constraints"]) >= 3


def test_styles_registry_override_and_reset(tmp_path):
    project_dir = str(tmp_path / "test_drama_override")
    os.makedirs(project_dir, exist_ok=True)

    # 覆盖 K01 的 1 号槽位与 H3 句
    custom_slots = {"1": "次世代自定义电影级超写实 3D CG 渲染"}
    custom_h3 = "Ultra cinematic photo-real 3D render, dramatic lighting, 8k resolution"
    prompt_registry.save_style_override(
        card_code="K01",
        group_code="P01",
        slots=custom_slots,
        h3_opening=custom_h3,
        project_dir=project_dir,
    )

    overridden = prompt_registry.get_style("K01", "P01", project_dir)
    assert overridden["is_override"] is True
    assert overridden["merged_slots"]["1"] == "次世代自定义电影级超写实 3D CG 渲染"
    assert overridden["h3_opening"] == custom_h3

    # 重置恢复默认
    prompt_registry.reset_style_override("K01", "P01", project_dir)
    res_default = prompt_registry.get_style("K01", "P01", project_dir)
    assert res_default["is_override"] is False
    assert res_default["merged_slots"]["1"] != "次世代自定义电影级超写实 3D CG 渲染"


def test_styles_sandbox_compilation(tmp_path):
    project_dir = str(tmp_path / "test_drama_sandbox")
    os.makedirs(project_dir, exist_ok=True)

    sandbox_res = prompt_registry.compile_style_sandbox(
        card_code="K01",
        group_code="P01",
        character_desc="叶飞，身穿玄青色劲装，右手持断魂剑",
        scene_desc="残破荒庙，夜，暴雨倾盆",
        shot_action="镜头缓推，特写拔剑出鞘",
        project_dir=project_dir,
    )
    assert sandbox_res["ok"] is True
    assert "叶飞" in sandbox_res["character_master_prompt"]
    assert "纯白无缝背景" in sandbox_res["character_four_view_prompt"]
    assert "残破荒庙" in sandbox_res["scene_master_prompt"]
    assert "青竹蜂云剑" in sandbox_res["prop_master_prompt"]
    assert sandbox_res["h3_opening"] in sandbox_res["h3_compiled_shot"]
    assert "Seedance 2.0" in sandbox_res["seedance_protocol"] or "【官方硬约束】" in sandbox_res["seedance_protocol"]
    assert sandbox_res["tokens_est"] > 500


def test_api_styles_endpoints(tmp_path):
    project_dir = str(tmp_path / "test_api_drama")
    os.makedirs(project_dir, exist_ok=True)

    client = TestClient(create_app())

    # 1. GET /api/styles
    res_list = client.get(f"/api/styles?project_dir={project_dir}")
    assert res_list.status_code == 200
    data = res_list.json()
    assert data["ok"] is True
    assert len(data["styles"]["cards"]) == 5

    # 2. GET /api/styles/K01
    res_detail = client.get(f"/api/styles/K01?group_code=P01&project_dir={project_dir}")
    assert res_detail.status_code == 200
    assert res_detail.json()["style"]["card_code"] == "K01"

    # 3. POST /api/styles/test-run
    res_sandbox = client.post(
        "/api/styles/test-run",
        json={
            "card_code": "K01",
            "group_code": "P01",
            "character_desc": "主角测试",
            "project_dir": project_dir,
        },
    )
    assert res_sandbox.status_code == 200
    assert res_sandbox.json()["ok"] is True
    assert "主角测试" in res_sandbox.json()["character_master_prompt"]

    # 4. PUT /api/styles/K01 覆盖与重置
    res_put = client.put(
        "/api/styles/K01",
        json={
            "group_code": "P01",
            "h3_opening": "Cinematic Test Opening",
            "project_dir": project_dir,
        },
    )
    assert res_put.status_code == 200
    assert res_put.json()["style"]["h3_opening"] == "Cinematic Test Opening"

    res_reset = client.post(
        "/api/styles/K01/reset",
        json={"group_code": "P01", "project_dir": project_dir},
    )
    assert res_reset.status_code == 200
    assert res_reset.json()["style"]["is_override"] is False
