# -*- coding: utf-8 -*-
"""tests/test_prompt_registry.py — 提示词注册表单元测试。"""

import os
import sys


from studio_core import check_dialogue  # noqa: E402
from studio_core import check_script  # noqa: E402
from studio_core import prompt_rules  # noqa: E402
import pytest  # noqa: E402
from studio_core.build_seedance import _SEEDANCE20_CONSTRAINTS  # noqa: E402

from server.core.prompt_registry import (
    PromptRegistry,
    extract_variables,
    render_template,
)
from studio_core.storyboard_compiler import (
    _MODERATION_REPLACEMENTS_CN,
    _MODERATION_REPLACEMENTS_EN,
)


def test_extract_and_render_variables():
    tmpl = "第 {{ep}} 章：{{source_text}} (时长 {{target_seconds}}s) {{unknown}}"
    vars_found = extract_variables(tmpl)
    assert vars_found == ["ep", "source_text", "target_seconds", "unknown"]

    rendered = render_template(tmpl, {"ep": 1, "source_text": "雨夜对峙", "target_seconds": 90})
    assert rendered == "第 1 章：雨夜对峙 (时长 90s) {{unknown}}"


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
        user_template="自定义第 {{ep}} 章分镜模板",
        project_dir=project_dir,
    )
    sys_p, user_p = reg.render_prompt("storyboard_card_director", {"ep": 2}, project_dir)
    assert sys_p == "自定义分镜导演系统指令"
    assert user_p == "自定义第 2 章分镜模板"

# ═══════════════════════════════════════════════════════════════════════════
# C-DICT-SRC / C-SEED-CONST：词典真源化（运行时派生，不许手抄第二份词表）
# ═══════════════════════════════════════════════════════════════════════════

def test_dialogue_dictionaries_derive_from_check_dialogue():
    """C-DICT-SRC/C-DOC-CONFLICTS 双保险：台词三词典默认 items 与机检真源逐条相等。"""
    reg = PromptRegistry()
    assert reg.get_dictionary("dialogue_bookish")["items"] == list(check_dialogue.BOOKISH_WORDS)
    assert reg.get_dictionary("dialogue_tone")["items"] == list(check_dialogue.TONE_WORDS)
    fixes = reg.get_dictionary("dialogue_spoken_fixes")["items"]
    assert fixes == [
        {"source": word, "target": " / ".join(candidates),
         "note": "机检 A 类处方（check_dialogue.SPOKEN_FIXES）"}
        for word, candidates in check_dialogue.SPOKEN_FIXES.items()
    ]


def test_cinematography_sizes_derive_from_check_script():
    """C-DICT-SRC：景别词表 12 档与机检真源 check_script.SIZE_TO_CLASS 键序逐条相等。"""
    reg = PromptRegistry()
    assert reg.get_dictionary("cinematography_sizes")["items"] == list(check_script.SIZE_TO_CLASS.keys())


def test_lip_sync_limits_formula_derivation():
    """C-DICT-SRC：秒数-字数上限由机检真源公式派生（int((dur+0.5)*5.6)）。"""
    reg = PromptRegistry()
    items = {d["source"]: d["target"] for d in reg.get_dictionary("lip_sync_timing_limits")["items"]}
    for dur in (2, 3, 4):
        cap = int((dur + check_script.DIALOGUE_TOLERANCE_SEC) * check_script.CHARS_PER_SECOND_MAX)
        assert items["%d秒镜头" % dur] == "对白≤%d字" % cap
    # 公式锚点：2s≤14、3s≤19、4s≤25（与 Seedance 台词口径一致）
    assert items["2秒镜头"] == "对白≤14字"
    assert items["3秒镜头"] == "对白≤19字"
    assert items["4秒镜头"] == "对白≤25字"


def test_seedance_constraints_derive_from_true_source():
    """C-SEED-CONST：registry 词典 items 与唯一真源 _SEEDANCE20_CONSTRAINTS 逐条相等。"""
    reg = PromptRegistry()
    assert reg.get_dictionary("seedance_constraints")["items"] == list(_SEEDANCE20_CONSTRAINTS)
    assert reg.get_seedance_constraints() == list(_SEEDANCE20_CONSTRAINTS)
    # 第 3 条由此自动变为「人物与 @图片N 形象保持一致，不得变形」版
    assert reg.get_seedance_constraints()[2] == "3. 人物与 @图片N 形象保持一致，不得变形"


def test_action_verbs_whitelist_derives_from_prompt_rules():
    """C-DICT-SRC：动作动词白名单与 prompt_rules.ACTION_VERBS 真源逐条相等。"""
    reg = PromptRegistry()
    assert reg.get_dictionary("action_verbs_whitelist")["items"] == list(prompt_rules.ACTION_VERBS)


def test_dead_dictionaries_marked_display_only():
    """C-DICT-SRC：无运行时实现的条目必须在 description 显式标注，不删除任何条目。"""
    reg = PromptRegistry()
    for dict_id in ("action_verbs_blacklist", "blocking_spatial_rules", "combat_physics_rules"):
        assert dict_id in {d["id"] for d in reg.list_dictionaries()}
        assert "展示用，未接入生成链" in reg.get_dictionary(dict_id)["description"]
    moves = reg.get_dictionary("cinematography_moves")["description"]
    assert "展示用" in moves and "三套词汇系统并存" in moves
    for pid in ("combat_storyboard_addon", "spectacle_storyboard_addon"):
        assert reg.get_prompt(pid)["description"].startswith("预览层装配展示，主生成链当前不挂载")


def test_style_visual_director_k01_only():
    """R12：画风描述与 list_styles 现状（仅 K01）一致，K01~K05/P01~P14 旧措辞不再出现。"""
    reg = PromptRegistry()
    sp = reg.get_prompt("style_visual_director")["system_prompt"]
    assert "K01~K05" not in sp and "P01~P14" not in sp
    assert "K01" in sp


# ═══════════════════════════════════════════════════════════════════════════
# C-MOD-EN / R9：moderation 词典与 compiler fallback 逐条一致（对账双保险）
# ═══════════════════════════════════════════════════════════════════════════

def test_moderation_cn_matches_compiler_fallback():
    """registry moderation_cn 与 compiler 内置 CN fallback 逐条（含顺序）一致。"""
    reg = PromptRegistry()
    pairs = [(d["source"], d["target"]) for d in reg.get_dictionary("moderation_cn")["items"]]
    assert pairs == list(_MODERATION_REPLACEMENTS_CN)
    # T2 实证漏网词 9 组必须在表
    for src, tgt in (("血珠", "暗红溅点"), ("渗血", "渗出暗色痕迹"), ("浑身是血", "满身暗色痕迹"),
                     ("血丝", "细红痕迹"), ("血肉", "躯体"), ("杀意", "凌厉敌意"),
                     ("濒死", "气息奄奄"), ("咽喉", "颈侧"), ("要害", "关键部位")):
        assert (src, tgt) in pairs, "moderation_cn 缺 T2 漏网词 %r" % (src,)
    # 嵌套词顺序约束：血肉在「刺穿血肉/血肉模糊」之后（否则抢先改写长词）、
    # 咽喉在割喉之前（割喉的替换结果含「咽喉」二字，不能被二次改写）
    pairs_index = {src: i for i, (src, _t) in enumerate(pairs)}
    assert pairs_index["血肉"] > pairs_index["刺穿血肉"]
    assert pairs_index["血肉"] > pairs_index["血肉模糊"]
    assert pairs_index["咽喉"] < pairs_index["割喉"]


def test_moderation_en_matches_compiler_fallback():
    """R9/C-DOC-CONFLICTS：EN fallback 与 registry 版逐条一致。"""
    reg = PromptRegistry()
    pairs = [(d["source"], d["target"]) for d in reg.get_dictionary("moderation_en")["items"]]
    assert pairs == list(_MODERATION_REPLACEMENTS_EN)
    assert (r"\bsplatter\b", "dark droplets") in pairs
    assert (r"\bcorpse\b", "fallen figure") in pairs
    assert (r"\bcorpses\b", "fallen figures") in pairs


# ═══════════════════════════════════════════════════════════════════════════
# C-DIALOGUE-MOD：moderation_dialogue_cn 词典 + get_dialogue_moderation_replacements API
# ═══════════════════════════════════════════════════════════════════════════

def test_dialogue_moderation_replacements_api(tmp_path):
    """新 API 与 get_moderation_replacements_cn 同构：默认映射 + 项目覆盖级联。"""
    reg = PromptRegistry()
    reps = reg.get_dialogue_moderation_replacements()
    assert ("我敢杀你", "我敢取你性命") in reps
    assert ("杀了你", "取你性命") in reps
    assert ("血债血偿", "以血还血") in reps
    assert 5 <= len(reps) <= 10, "台词改写词典保守候选应控制在 5~10 条：%d" % len(reps)

    # 项目级覆盖生效
    project_dir = str(tmp_path / "dlg_mod")
    os.makedirs(project_dir, exist_ok=True)
    reg.save_dictionary_override(
        dict_id="moderation_dialogue_cn",
        items=[{"source": "格杀勿论", "target": "一律处置", "note": "覆盖"}],
        project_dir=project_dir,
    )
    assert reg.get_dialogue_moderation_replacements(project_dir) == [("格杀勿论", "一律处置")]
    # 无覆盖目录仍取 Built-in 默认（级联不串台）
    assert len(reg.get_dialogue_moderation_replacements()) == 6


# ═══════════════════════════════════════════════════════════════════════════
# C-SCRIPT-DRAFT / C-SKILL：script_draft / chapter_plan 指令外壳化（真源派生）
# ═══════════════════════════════════════════════════════════════════════════

def test_script_draft_system_prompt_derives_from_prompt_rules():
    """R6：script_draft 条目注册形态与净稿真源一致（插槽模板），调用时才渲染真实秒数。"""
    reg = PromptRegistry()
    info = reg.get_prompt("script_draft")
    assert info["system_prompt"] == prompt_rules.chapter_script_clean_system_prompt()
    # 净稿形态标志：不写景别/运镜/镜号（无【镜 N】镜头行）
    assert "不写景别、运镜、镜号与出处台账键" in info["system_prompt"]
    # 台词纪律随净稿继承（LINE_CHAR_MAX / mark 白名单 / 语气占比）
    assert "单句台词不超过 %d 字" % prompt_rules.LINE_CHAR_MAX in info["system_prompt"]
    for lip in prompt_rules.LIP_MARKS:
        assert lip in info["system_prompt"]
    # user_template / variables 保留现状
    assert "{{source_text}}" in info["user_template"]
    assert any(v["name"] == "target_seconds" for v in info["variables"])
    # script.py 现有消费方式（render_prompt + 变量字典）零改动兼容：
    # 注册形态是插槽模板，调用时才按本章秒数渲染（0 秒固化已被禁止）
    sys_p, user_p = reg.render_prompt(
        "script_draft", {"chapter": 1, "source_text": "雨夜对峙片段", "target_seconds": 90})
    assert "{{" not in sys_p, "调用后不得残留占位符"
    assert "本章参考时长 90 秒" in sys_p, "旧入口也必须渲染出真实秒数"
    assert "雨夜对峙片段" in user_p


def test_chapter_plan_prompt_derives_from_prompt_rules():
    """registry 侧：planner_plan 条目真源派生，user_template 交付章节原文。"""
    reg = PromptRegistry()
    info = reg.get_prompt("planner_plan")
    assert info["system_prompt"] == prompt_rules.chapter_plan_system_prompt()
    # user_template 保留原文占位；旧集契约措辞不再出现在条目元信息
    assert "{{chapter_text}}" in info["user_template"]
    assert "source_spans 等关键契约字段" not in info["description"]
    assert "包含 episodes 数组" not in info["description"]

