# -*- coding: utf-8 -*-
"""tests/test_prompts_router.py — 提示词与词典 API 接口测试。"""

import os
from fastapi.testclient import TestClient
from server.app import create_app


def test_api_prompts_list_and_detail(tmp_path):
    project_dir = str(tmp_path / "test_drama")
    os.makedirs(project_dir, exist_ok=True)

    client = TestClient(create_app())

    # 1. 获取全量提示词与词典
    res = client.get(f"/api/prompts?project_dir={project_dir}")
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert len(data["prompts"]) >= 10
    assert len(data["dictionaries"]) >= 8

    # 2. 获取单个提示词
    res_single = client.get(f"/api/prompts/script_draft?project_dir={project_dir}")
    assert res_single.status_code == 200
    p_data = res_single.json()["prompt"]
    assert p_data["id"] == "script_draft"
    assert "detected_variables" in p_data

    # 3. 更新提示词覆盖
    res_update = client.put(
        "/api/prompts/script_draft",
        json={
            "system_prompt": "自定义编剧人设",
            "user_template": "自定义剧本模板：{{source_text}}",
            "project_dir": project_dir,
        },
    )
    assert res_update.status_code == 200
    assert res_update.json()["prompt"]["is_override"] is True
    assert res_update.json()["prompt"]["system_prompt"] == "自定义编剧人设"

    # 4. 再次获取确认生效
    res_check = client.get(f"/api/prompts/script_draft?project_dir={project_dir}")
    assert res_check.json()["prompt"]["system_prompt"] == "自定义编剧人设"

    # 5. 重置提示词
    res_reset = client.post(
        "/api/prompts/script_draft/reset",
        json={"project_dir": project_dir},
    )
    assert res_reset.status_code == 200
    assert res_reset.json()["prompt"]["is_override"] is False

    # 6. 获取词典详情与更新
    res_dict = client.get(f"/api/dictionaries/moderation_cn?project_dir={project_dir}")
    assert res_dict.status_code == 200
    d_data = res_dict.json()["dictionary"]
    assert d_data["type"] == "mapping"

    res_dict_update = client.put(
        "/api/dictionaries/moderation_cn",
        json={
            "items": [{"source": "高危词", "target": "安全词", "note": "测试"}],
            "project_dir": project_dir,
        },
    )
    assert res_dict_update.status_code == 200
    assert res_dict_update.json()["dictionary"]["is_override"] is True

    # 7. 重置词典
    res_dict_reset = client.post(
        "/api/dictionaries/moderation_cn/reset",
        json={"project_dir": project_dir},
    )
    assert res_dict_reset.status_code == 200
    assert res_dict_reset.json()["dictionary"]["is_override"] is False


def test_api_prompt_test_run(tmp_path):
    project_dir = str(tmp_path / "test_drama")
    os.makedirs(project_dir, exist_ok=True)
    client = TestClient(create_app())

    # 沙箱运行
    res = client.post(
        "/api/prompts/test-run",
        json={
            "prompt_id": "script_draft",
            "system_prompt": "测试系统人设",
            "user_template": "测试章号 {{chapter}} 文本 {{source_text}}",
            "variables": {"ep": "1", "source_text": "片段内容"},
            "project_dir": project_dir,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["rendered_system_prompt"] == "测试系统人设"
    assert data["rendered_user_prompt"] == "测试章号 1 文本 片段内容"
    assert "tokens_est" in data
    assert "duration_ms" in data


def test_api_preview_compiled_prompt(tmp_path):
    project_dir = str(tmp_path / "test_drama")
    os.makedirs(project_dir, exist_ok=True)
    import shutil
    os.makedirs(os.path.join(project_dir, "prompts"), exist_ok=True)
    shutil.copy(os.path.join(os.path.dirname(__file__), "..", "projects", "2", "prompts", "ch-001.md"),
                os.path.join(project_dir, "prompts", "ch-001.md"))
    client = TestClient(create_app())

    # 验证 preview-compiled 不会被 /api/prompts/{prompt_id} 劫持导致 HTTP 422
    for target in ["seedance25", "seedance20", "h3"]:
        for scene in ["combat", "dialogue"]:
            res = client.post(
                "/api/prompts/preview-compiled",
                json={
                    "target_model": target,
                    "scene_type": scene,
                    "style_card": "K01",
                    "style_group": "P15",
                    "project_dir": project_dir,
                },
            )
            assert res.status_code == 200, f"{target}-{scene} preview-compiled 失败: {res.text}"
            data = res.json()
            assert data["ok"] is True
            # combat 多一层「奇观调度」；dialogue 保持 6 层。层号按最终顺序重排。
            expected_layers = 7 if scene == "combat" else 6
            assert len(data["layers"]) == expected_layers
            layer_ids = [layer["layer_id"] for layer in data["layers"]]
            assert layer_ids.count("spectacle_rules") == (1 if scene == "combat" else 0)
            assert [layer["layer_no"] for layer in data["layers"]] == list(range(1, expected_layers + 1))
            assert len(data["final_prompt"]) > 50
            assert "audit_logs" in data
            assert data["stats"]["target_model"] == target
            assert "sections" in data and len(data["sections"]) >= 2
            assert "ref_plan" in [s["id"] for s in data["sections"]]

    # 测试转剧本真实链路
    res_script = client.post(
        "/api/prompts/preview-compiled",
        json={
            "stage": "script",
            "ep": 1,
            "project_dir": project_dir,
        },
    )
    assert res_script.status_code == 200
    data_script = res_script.json()
    assert data_script["ok"] is True
    assert data_script["stage"] == "script"
    assert len(data_script["layers"]) == 5
    assert len(data_script["sections"]) == 2
    assert "大模型系统提示词" in data_script["final_prompt"]

    # 测试资产提取与设定真实链路
    res_assets = client.post(
        "/api/prompts/preview-compiled",
        json={
            "stage": "assets",
            "ep": 1,
            "style_card": "K01",
            "style_group": "P01",
            "project_dir": project_dir,
        },
    )
    assert res_assets.status_code == 200
    data_assets = res_assets.json()
    assert data_assets["ok"] is True
    assert data_assets["stage"] == "assets"
    assert len(data_assets["layers"]) == 5
    assert len(data_assets["sections"]) >= 3
    assert "母图提示词" in data_assets["final_prompt"]
    assert "{{" not in data_assets["final_prompt"]
    assert "四视图" not in data_assets["final_prompt"]
    assert any("asset_only" in s.get("title", "") for s in data_assets["sections"])

