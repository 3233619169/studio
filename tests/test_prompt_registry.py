# -*- coding: utf-8 -*-
"""tests/test_prompt_registry.py — 提示词注册表单元测试。"""

import os
from server.core.prompt_registry import (
    PromptRegistry,
    extract_variables,
    render_template,
)


def test_extract_and_render_variables():
    tmpl = "第 {{ep}} 集：{{source_text}} (时长 {{target_seconds}}s) {{unknown}}"
    vars_found = extract_variables(tmpl)
    assert vars_found == ["ep", "source_text", "target_seconds", "unknown"]

    rendered = render_template(tmpl, {"ep": 1, "source_text": "雨夜对峙", "target_seconds": 90})
    assert rendered == "第 1 集：雨夜对峙 (时长 90s) {{unknown}}"


def test_registry_init_and_listing():
    reg = PromptRegistry()
    prompts = reg.list_prompts()
    assert len(prompts) >= 12

    # 包含关键提示词与新双轨指令
    p_ids = [p["id"] for p in prompts]
    assert "script_draft" in p_ids
    assert "script_refine" in p_ids
    assert "moderation_rules" in p_ids
    assert "moderation_physical" in p_ids
    assert "dialogue_spoken_refine" in p_ids
    assert "storyboard_card_director" in p_ids
    assert "segment_card_refine" in p_ids
    assert "seedance_compiler_rules" in p_ids
    assert "asset_image_prompt" in p_ids

    # 废弃旧指令已彻底删除，确保主库零垃圾
    assert "storyboard_compile" not in p_ids
    assert "segment_slots_fill" not in p_ids

    # 词典
    dicts = reg.list_dictionaries()
    assert len(dicts) >= 9
    d_ids = [d["id"] for d in dicts]
    assert "moderation_cn" in d_ids
    assert "moderation_en" in d_ids
    assert "seedance_constraints" in d_ids
    assert "dialogue_bookish" in d_ids
    assert "dialogue_tone" in d_ids
    assert "action_verbs_whitelist" in d_ids


def test_project_override_and_reset(tmp_path):
    project_dir = str(tmp_path / "test_drama")
    os.makedirs(project_dir, exist_ok=True)

    reg = PromptRegistry()
    draft = reg.get_prompt("script_draft", project_dir)
    assert draft["is_override"] is False

    # 写入覆盖
    reg.save_prompt_override(
        prompt_id="script_draft",
        system_prompt="自定义编剧提示词系统指令",
        user_template="自定义用户模板：{{source_text}}",
        project_dir=project_dir,
    )

    # 重新读取
    overridden = reg.get_prompt("script_draft", project_dir)
    assert overridden["is_override"] is True
    assert overridden["system_prompt"] == "自定义编剧提示词系统指令"
    assert overridden["user_template"] == "自定义用户模板：{{source_text}}"

    # 渲染测试
    sys_p, user_p = reg.render_prompt("script_draft", {"source_text": "片段A"}, project_dir)
    assert sys_p == "自定义编剧提示词系统指令"
    assert user_p == "自定义用户模板：片段A"

    # 词典覆盖测试
    reg.save_dictionary_override(
        dict_id="moderation_cn",
        items=[{"source": "测试敏感词", "target": "测试安全词", "note": "测试"}],
        project_dir=project_dir,
    )
    d = reg.get_dictionary("moderation_cn", project_dir)
    assert d["is_override"] is True
    assert len(d["items"]) == 1
    assert d["items"][0]["source"] == "测试敏感词"

    # 重置测试
    reg.reset_prompt("script_draft", project_dir)
    res_prompt = reg.get_prompt("script_draft", project_dir)
    assert res_prompt["is_override"] is False
    assert res_prompt["system_prompt"] == draft["default_system_prompt"]

    reg.reset_dictionary("moderation_cn", project_dir)
    res_dict = reg.get_dictionary("moderation_cn", project_dir)
    assert res_dict["is_override"] is False
    assert len(res_dict["items"]) > 1


def test_seedance_constraints_and_storyboard_overrides(tmp_path):
    project_dir = str(tmp_path / "drama_seedance")
    os.makedirs(project_dir, exist_ok=True)
    reg = PromptRegistry()

    # 默认 constraints
    c_default = reg.get_seedance_constraints(project_dir)
    assert len(c_default) == 3
    assert "全程无字幕" in c_default[0]

    # 保存剧目自定义约束
    custom_constraints = [
        "1. 全程无字幕无水印",
        "2. 禁止出现一致人物",
        "3. 保持角色面部一致",
        "4. 自定义约束：4K电影级胶片颗粒质感",
    ]
    reg.save_dictionary_override("seedance_constraints", custom_constraints, project_dir)
    c_overridden = reg.get_seedance_constraints(project_dir)
    assert len(c_overridden) == 4
    assert "4K电影级胶片颗粒质感" in c_overridden[3]

    # 测试 storyboard_card_director 覆盖与渲染
    reg.save_prompt_override(
        prompt_id="storyboard_card_director",
        system_prompt="自定义分镜导演系统指令",
        user_template="自定义第 {{ep}} 集分镜模板",
        project_dir=project_dir,
    )
    sys_p, user_p = reg.render_prompt("storyboard_card_director", {"ep": 2}, project_dir)
    assert sys_p == "自定义分镜导演系统指令"
    assert user_p == "自定义第 2 集分镜模板"

