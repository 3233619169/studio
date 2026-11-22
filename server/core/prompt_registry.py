# -*- coding: utf-8 -*-
"""server/core/prompt_registry.py — 提示词与控制词典中央注册表 (Prompt & Dictionary Registry)。

统一收拢全流水线发给大模型的指令、系统提示词模板、敏感词降敏表及领域词典。
支持：
1. 默认底座 (Built-in Base) 与剧目覆盖 (Project Overrides) 的级联继承
2. 动态插槽变量渲染 ({{variable}})
3. 字典/映射表结构化增删改查
4. 一键恢复系统默认 (Reset)
5. 线程安全原子持久化写盘至 .studio/prompts_override.json
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from server.core.storyboard_compiler import (
    _MODERATION_REPLACEMENTS_CN,
    episode_card_sys_prompt,
    segment_card_sys_prompt,
)

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))
import style_cards
from server.core.style_lock import parse_lock

logger = logging.getLogger("prompt_registry")

# ── 默认变量正则：匹配 {{variable_name}} ────────────────────────────
VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

# ── 11 维参数槽位中文语义映射 ──────────────────────────────────────────
SLOT_NAMES: Dict[int, str] = {
    1: "艺术流派与渲染介质",
    2: "角色骨相与头身比",
    3: "光照光比与明暗模式",
    4: "核心色盘与高光配比",
    5: "镜头氛围与环境介质",
    6: "镜头焦段与景深设定",
    7: "材质表现与表面质感",
    8: "镜头动势与节奏规范",
    9: "特效形制与物理反馈",
    10: "资产锁定范围边界",
    11: "风格负向与严禁清单",
}


def render_template(template_str: str, variables: Dict[str, Any]) -> str:
    """安全渲染插槽变量模板，支持宽松键匹配。未提供变量保留占位符或转为空。"""
    if not template_str:
        return ""

    def _replace(match: re.Match) -> str:
        key = match.group(1)
        if key in variables:
            val = variables[key]
            return str(val) if val is not None else ""
        return match.group(0)

    return VAR_PATTERN.sub(_replace, template_str)


def extract_variables(text: str) -> List[str]:
    """提取文本中出现的唯一变量名列表。"""
    if not text:
        return []
    found = VAR_PATTERN.findall(text)
    seen = set()
    result = []
    for item in found:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


class PromptRegistry:
    def __init__(self):
        self._default_prompts: Dict[str, Dict[str, Any]] = {}
        self._default_dictionaries: Dict[str, Dict[str, Any]] = {}
        self._init_defaults()

    def _init_defaults(self):
        """初始化全系统内置标准指令与控制词典。"""
        # =====================================================================
        # 1. 编剧与转剧本 (script)
        # =====================================================================
        self._default_prompts["script_draft"] = {
            "id": "script_draft",
            "name": "剧本初稿转写指令 (原著切片转短剧分镜剧本)",
            "category": "script",
            "category_name": "编剧与转剧本",
            "description": "将原著小说切片改编为 16:9 竖屏/横屏标准分镜剧本。强制要求多场次、镜头号、动作描写、角色台词与集末钩子。",
            "recommended_model": "DeepSeek-V3 / Spark-X2.6, Temperature 0.7",
            "system_prompt": (
                "你是一位顶尖的短剧总编剧与导演。请将提供的小说情节改写为符合短剧制作规范的分镜剧本。\n\n"
                "【格式严格要求】\n"
                "## 第 {{ep}} 集 · 剧集标题\n"
                "【场景】 地点 · 时间 · 内/外\n"
                "【镜 N】景别 ｜ 运镜 ｜ 时长s (如: 【镜 1】全景 ｜ 缓推 ｜ 4.5s)\n"
                "【动作】画面具体动作与构图描述 (严禁写无法拍出来的抽象心理，写演员身体动线与物理反应)\n"
                "角色名：角色台词 (或 （画外音）角色名：台词)\n"
                "【集末钩子】制造强悬念、信息差或突发危机\n\n"
                "【核心铁律】\n"
                "1. 单集总时长严格控制在 {{target_seconds}} 秒左右，节奏紧凑，前 3 秒必须有吸睛冲突。\n"
                "2. 突出短剧「强情绪、快反转、高压迫、迅速打脸」的视听爽感。\n"
                "3. 动作描述严禁使用直白血腥词汇，遵守内容安全规范。"
            ),
            "user_template": (
                "请为第 {{ep}} 集生成短剧分镜剧本。\n\n"
                "【参考原著小说切片】：\n"
                "{{source_text}}\n\n"
                "【制作指标】：\n"
                "- 单集目标时长：{{target_seconds}} 秒\n"
                "- 剧集基调要求：突出短剧强冲突、快反转节奏，人物目标受阻与动机对撞。"
            ),
            "variables": [
                {"name": "ep", "label": "集号", "required": True, "example": "1"},
                {"name": "source_text", "label": "原著小说切片", "required": True, "example": "陈平站在破庙前，雨水顺着剑鞘滴落..."},
                {"name": "target_seconds", "label": "单集目标时长(秒)", "required": False, "example": "90"},
            ],
        }

        self._default_prompts["script_refine"] = {
            "id": "script_refine",
            "name": "剧本总监精修与增量润色指令",
            "category": "script",
            "category_name": "编剧与转剧本",
            "description": "根据人工批注与精修意见，对原分镜剧本进行针对性润色、反转增强或对话精简，保持原有场次结构完整。",
            "recommended_model": "DeepSeek-V3 / Qwen-Max, Temperature 0.6",
            "system_prompt": (
                "你是一位资深短剧剧本总监。请根据用户的精修意见，对原剧本进行精细润色和修改。\n"
                "严格保持【场景】、【镜 N】、【动作】、台词标准分镜格式规范。\n"
                "重点强化戏剧张力、人物性格统一与对白口语化，杜绝书面化冗余废话。"
            ),
            "user_template": (
                "原剧本内容：\n"
                "{{old_script}}\n\n"
                "修改意见：\n"
                "{{notes}}\n\n"
                "请输出完整修改后的分镜剧本，保持镜头时长与结构标记完整。"
            ),
            "variables": [
                {"name": "old_script", "label": "原剧本内容", "required": True, "example": "【场景】破庙·夜·内..."},
                {"name": "notes", "label": "人工修改意见", "required": True, "example": "主角态度要更冷酷果决，第3镜加一句反讽台词"},
            ],
        }

        self._default_prompts["script_completeness"] = {
            "id": "script_completeness",
            "name": "剧本截断补齐与悬念收尾指令",
            "category": "script",
            "category_name": "编剧与转剧本",
            "description": "当剧本生成遇到输出截断或末尾钩子未兑现时触发，仅补齐缺失缺口，不重复已生成场次，不凭空捏造事实。",
            "recommended_model": "DeepSeek-V3, Temperature 0.5",
            "system_prompt": (
                "你是一位短剧剧本编审。当前剧本末尾因长度限制或提前中断未能收尾。\n"
                "请严格按照原著对应情节，为本集续写未完成的动作、对白与最后的【集末钩子】。\n"
                "【铁律】：仅补齐后半段缺失内容，不要从头重写已有场景，禁止在最后一镜留下半句话。"
            ),
            "user_template": (
                "【已有剧本前半部分】：\n"
                "{{existing_script}}\n\n"
                "【原著对应后续切片】：\n"
                "{{source_text}}\n\n"
                "【待补全指标】：\n"
                "{{missing_requirements}}\n\n"
                "请输出无缝衔接的后半段剧本及结尾钩子。"
            ),
            "variables": [
                {"name": "existing_script", "label": "已有剧本前半段", "required": True, "example": "【镜 8】..."},
                {"name": "source_text", "label": "原著对应后半段", "required": True, "example": "突然门外传来马蹄声..."},
                {"name": "missing_requirements", "label": "补齐要求", "required": False, "example": "补全高潮对峙与集末钩子"},
            ],
        }

        self._default_prompts["dialogue_spoken_refine"] = {
            "id": "dialogue_spoken_refine",
            "name": "台词口语化与拟人去书面化指令",
            "category": "script",
            "category_name": "编剧与转剧本",
            "description": "专治台词机械感。将小说旁白式、书面化的长句重构为影视口语，注入自然语气助词与潜台词。",
            "recommended_model": "DeepSeek-V3 / Spark-X2.6, Temperature 0.7",
            "system_prompt": (
                "你是一位资深影视台词指导。请对剧本台词进行口语化改造。\n"
                "【原则】：\n"
                "1. 绝不能说「书面虚词」（严禁出现：是否/因此/从而/鉴于/予以/加以/可否/进行）。\n"
                "2. 拆解单句超 20 字的长句为短促生活化断句。\n"
                "3. 恰当注入语气词（啊/呀/吧/呢/嘛），体现说话人当下情绪压迫与呼吸感。"
            ),
            "user_template": (
                "角色背景：{{character_context}}\n"
                "原台词文本：\n"
                "{{dialogue_lines}}\n\n"
                "请输出符合口语交谈习惯的改写台词（每句保留角色名前缀）。"
            ),
            "variables": [
                {"name": "dialogue_lines", "label": "原台词列表", "required": True, "example": "赵王：本王是否曾经警告过你？"},
                {"name": "character_context", "label": "角色人设背景", "required": False, "example": "阴鸷多疑的权臣，怒极反笑"},
            ],
        }

        # =====================================================================
        # 2. 分集规划与大纲 (plan)
        # =====================================================================
        self._default_prompts["episode_plan"] = {
            "id": "episode_plan",
            "name": "原著智能分集与故事契约规划指令",
            "category": "plan",
            "category_name": "分集规划与大纲",
            "description": "分析整部原著小说，按 60~180 秒单集容量拆解集数，规划每集的起承转合、核心事件、人物状态转移与钩子。",
            "recommended_model": "DeepSeek-V3 / Qwen-Max, Temperature 0.5",
            "system_prompt": (
                "你是一位资深短剧制片人与总架构师。请为原著小说制定工业级分集大纲方案。\n"
                "必须保证单集在 60~180 秒时长内有完整的情绪起伏，每集末尾设立不可抗拒的追看悬念钩子。\n"
                "输出标准 JSON 格式，包含 episodes 数组，包含 ep, title, target_seconds, hook, major_beats, source_spans 等关键契约字段。"
            ),
            "user_template": (
                "原著小说文本内容：\n"
                "{{source_text}}\n\n"
                "规划参数：\n"
                "- 目标规划集数：{{target_episodes}} 集\n"
                "- 默认单集时长：{{target_seconds}} 秒\n"
                "请输出详尽的分集规划方案 JSON。"
            ),
            "variables": [
                {"name": "source_text", "label": "原著全篇或章节文本", "required": True, "example": "第一章 风起云涌..."},
                {"name": "target_episodes", "label": "目标集数", "required": False, "example": "20"},
                {"name": "target_seconds", "label": "单集目标时长(秒)", "required": False, "example": "90"},
            ],
        }

        self._default_prompts["outline_extraction"] = {
            "id": "outline_extraction",
            "name": "原著全篇大纲与主线冲突提炼指令",
            "category": "plan",
            "category_name": "分集规划与大纲",
            "description": "提炼全剧世界观底座、主角核心动机、主要对抗势力与高潮爽点时间轴。",
            "recommended_model": "DeepSeek-V3, Temperature 0.5",
            "system_prompt": (
                "你是一位影视策划总监。请提炼小说核心大纲：\n"
                "1. 主角核心愿望、不可调和的外部阻力与核心代偿。\n"
                "2. 故事核心脉络（开端、第一次升级、中段转折、决战反转）。\n"
                "3. 核心角色关系网与阵营对立表。"
            ),
            "user_template": (
                "小说原文或概要：\n"
                "{{source_text}}\n\n"
                "请输出结构化大纲提炼总结。"
            ),
            "variables": [
                {"name": "source_text", "label": "小说原著文本", "required": True, "example": "小说正文..."},
            ],
        }

        # =====================================================================
        # 3. 审核与降敏指令 (moderation)
        # =====================================================================
        self._default_prompts["moderation_rules"] = {
            "id": "moderation_rules",
            "name": "平台安全合规与审核防线指令",
            "category": "moderation",
            "category_name": "审核与降敏指令",
            "description": "针对短剧主流平台（红果、抖音、快手、微信小程序等）的合规红线进行前置过滤与脱敏改写。",
            "recommended_model": "DeepSeek-V3 / Qwen-Plus, Temperature 0.3",
            "system_prompt": (
                "你是一位资深影视合规与内容安全总监。请对剧本内容进行合规审核与脱敏改写：\n"
                "1. 严格杜绝涉政涉恐、违背主流价值观、极端偏激戾气。\n"
                "2. 消除封建迷信、低俗涉黄、未成年人不良导向。\n"
                "3. 在完全保留情节反转与冲突张力的前提下，将敏感表达替换为合规安全的视听表达。"
            ),
            "user_template": (
                "待审核剧本文本：\n"
                "{{content}}\n\n"
                "分发目标平台：{{platform_name}}\n\n"
                "请输出安全合规脱敏后的内容，并附带修改理由。"
            ),
            "variables": [
                {"name": "content", "label": "待审核文本", "required": True, "example": "李霸天一刀刺入对方腹部，鲜血喷涌..."},
                {"name": "platform_name", "label": "分发平台", "required": False, "example": "全平台通用 (抖音/红果/快手)"},
            ],
        }

        self._default_prompts["moderation_physical"] = {
            "id": "moderation_physical",
            "name": "暴力伤害物理受力转译指令 (ZeroBlood 规范)",
            "category": "moderation",
            "category_name": "审核与降敏指令",
            "description": "短剧打戏不过审的最大卡点是血腥暴力。本指令执行 ZeroBlood 规范，将直白残暴过程转化为受力形变、碎石震颤与电影级冲击证据。",
            "recommended_model": "DeepSeek-V3, Temperature 0.4",
            "system_prompt": (
                "你是一位动作导演与视觉特效专家。遵循电影工业 ZeroBlood 规范：\n"
                "【禁止】：严禁出现断肢、割喉、眼球爆裂、血流成河、直白内脏或血腥喷溅。\n"
                "【转译方案】：\n"
                "- 伤害过程 -> 转化为物理接触证据（骨骼脆响、重拳沉劲贯入、肌肉凹陷、倒地撞飞）。\n"
                "- 血液喷洒 -> 转化为嘴角浅色暗痕、汗水混着细碎水珠飞溅、眉骨微泛红。\n"
                "- 环境破坏 -> 地面青砖寸寸龟裂、石柱爆开蛛网裂痕、气浪掀翻碎石。"
            ),
            "user_template": (
                "原打斗/受击动作描述：\n"
                "{{raw_action}}\n\n"
                "请输出符合 ZeroBlood 规范且极具打击感震撼力的动作描述。"
            ),
            "variables": [
                {"name": "raw_action", "label": "原打戏描述", "required": True, "example": "一剑斩断他的右臂，鲜血狂喷而出"},
            ],
        }

        # =====================================================================
        # 4. 角色与资产设定 (assets)
        # =====================================================================
        self._default_prompts["asset_character_extract"] = {
            "id": "asset_character_extract",
            "name": "角色核心外观资产提取与定妆锁定",
            "category": "assets",
            "category_name": "角色与资产设定",
            "description": "从原著提取角色外貌、服饰材质、身形特征、发型与标志性道具，生成 AI 文生图可锁定的一致性提示词。",
            "recommended_model": "DeepSeek-V3, Temperature 0.5",
            "system_prompt": (
                "你是一位短剧人物造型与概念设计总监。请从原著片段中提取角色的视觉外观锚点：\n"
                "1. 基础外观：性别、视觉年龄、发型发色、五官辨识度特征。\n"
                "2. 标志服装：款式、面料材质、主辅色调、标志性纹样。\n"
                "3. 随身道具：武器、玉佩、首饰、法宝等标志物。\n"
                "4. 输出高辨识度的中英文定妆生图提示词。"
            ),
            "user_template": (
                "原著角色出场片段：\n"
                "{{source_text}}\n\n"
                "目标角色姓名：{{character_name}}\n\n"
                "请输出该角色的结构化外观卡与定妆 Prompt。"
            ),
            "variables": [
                {"name": "source_text", "label": "原著片段", "required": True, "example": "只见一白衣少年缓步走出..."},
                {"name": "character_name", "label": "角色名", "required": True, "example": "韩立"},
            ],
        }

        self._default_prompts["asset_scene_prop_extract"] = {
            "id": "asset_scene_prop_extract",
            "name": "场景与代表性道具资产提炼指令",
            "category": "assets",
            "category_name": "角色与资产设定",
            "description": "提取重要故事发生地（空间布局、光线氛围、陈设）与关键道具（外观形制、质感纹理）并锁定视觉规范。",
            "recommended_model": "DeepSeek-V3, Temperature 0.5",
            "system_prompt": (
                "你是一位影视置景师与道具师。请分析小说段落，提炼场景或道具的视听特征，包括空间纵深、建筑形制、光影氛围与材质细节。"
            ),
            "user_template": (
                "小说段落：\n"
                "{{source_text}}\n\n"
                "资产类型：{{asset_kind}}\n"
                "资产名称：{{asset_name}}\n\n"
                "请输出场景/道具的视觉规格说明与生图 Prompt。"
            ),
            "variables": [
                {"name": "source_text", "label": "小说原文", "required": True, "example": "青竹蜂云剑通体如翡翠..."},
                {"name": "asset_kind", "label": "资产类型 (scene/prop)", "required": True, "example": "prop"},
                {"name": "asset_name", "label": "资产名称", "required": True, "example": "青竹蜂云剑"},
            ],
        }

        self._default_prompts["asset_image_prompt"] = {
            "id": "asset_image_prompt",
            "name": "资产定妆与概念图生成指令 (FLUX/SD)",
            "category": "assets",
            "category_name": "角色与资产设定",
            "description": "根据资产设定生成次世代 CG 概念图与定妆生图提示词（中英文融合，主体、光影、服装、五官质感）。",
            "recommended_model": "FLUX.1-dev / SDXL / Midjourney v6, Temperature 0.7",
            "system_prompt": (
                "你是一位精通 Stable Diffusion / FLUX.1 生图提示词的视觉艺术家。\n"
                "请输出高质量的资产定妆概念图生图提示词，要求体现次世代 CG 电影级质感，五官分明，服饰考究，光影层次丰富。不要多余闲聊。"
            ),
            "user_template": (
                "请为资产【{{asset_code}} {{asset_name}}】（类型: {{asset_kind}}）生成定妆生图提示词。\n"
                "【外观描述】：\n{{asset_desc}}\n\n"
                "请输出详尽生图 Prompt。"
            ),
            "variables": [
                {"name": "asset_code", "label": "资产编号", "required": True, "example": "CHR-001"},
                {"name": "asset_name", "label": "资产名称", "required": True, "example": "叶飞"},
                {"name": "asset_kind", "label": "资产类型", "required": True, "example": "character"},
                {"name": "asset_desc", "label": "外观描述", "required": False, "example": "身穿玄黑长袍，眼神如鹰..."},
            ],
        }

        # =====================================================================
        # 5. 导演分镜与视频编译 (storyboard)
        # =====================================================================
        self._default_prompts["storyboard_card_director"] = {
            "id": "storyboard_card_director",
            "name": "分镜导演中文卡指令 (全集 · 中文卡+EN槽位双轨)",
            "category": "storyboard",
            "category_name": "导演分镜与视频编译",
            "description": "现行主链路：将剧本拆解为中文分镜卡（景别｜运镜｜时长、画面动作、台词、声音配乐、主体槽位），并附 [EN] 英文编译槽位——由编译器确定性装配为 H3 英文六段与 Seedance 2.0 中文协议。声明/行内绑定/审核降敏均在编译层完成，本指令只负责创作内容。",
            "recommended_model": "深度推理模型 (spark-x2.6 等) 需溢出护栏；Temperature 0.7",
            "system_prompt": episode_card_sys_prompt(),
            "user_template": (
                "【第 {{ep}} 集短剧剧本】\n{{script_content}}\n\n"
                "【可用资产清单】\n{{assets_desc}}\n\n"
                "请开始为第 {{ep}} 集输出完整的短剧分段分镜表："
            ),
            "variables": [
                {"name": "ep", "label": "集号", "required": True, "example": "1"},
                {"name": "script_content", "label": "剧本正文", "required": True, "example": "【场景】紫竹林…"},
                {"name": "assets_desc", "label": "可用资产清单", "required": True, "example": "- CHR-001: 叶飞…"},
            ],
        }

        self._default_prompts["segment_card_refine"] = {
            "id": "segment_card_refine",
            "name": "单段中文卡精修指令 (重出本段)",
            "category": "storyboard",
            "category_name": "导演分镜与视频编译",
            "description": "单段重出的中文分镜卡规范：同全集双轨格式，输出单段卡片+英文槽位；解析成功即更新真源并自动重编译该段双语提示词。",
            "recommended_model": "深度推理模型；Temperature 0.7",
            "system_prompt": segment_card_sys_prompt(1),
            "user_template": (
                "【剧本剧情参考】\n{{script_text}}\n\n"
                "【可用资产库】\n{{assets_hint}}\n\n"
                "【上一版分镜（请在此基础上进行镜头升级，强化运镜张力与冲突）】\n{{current_ref}}\n\n"
                "请立即重新生成本段的全新中文分镜卡："
            ),
            "variables": [
                {"name": "script_text", "label": "剧本剧情参考", "required": True, "example": "【镜 1】…"},
                {"name": "assets_hint", "label": "可用资产库", "required": False, "example": "- CHR-001: 叶飞…"},
                {"name": "current_ref", "label": "上一版分镜卡", "required": False, "example": "【概括】…"},
            ],
        }

        self._default_prompts["seedance_compiler_rules"] = {
            "id": "seedance_compiler_rules",
            "name": "Seedance 2.0 视频生成协议与负向约束指令",
            "category": "storyboard",
            "category_name": "导演分镜与视频编译",
            "description": "Seedance 2.0 中文视听生成协议规范：包含镜头动作、台词花括号、主体行内绑定（@图片N）、音效音乐与官方三大负向硬约束。用于指导视频模型或将分镜卡编译为出片提示词。",
            "recommended_model": "Seedance 2.0 / 全模态参考图模式",
            "system_prompt": (
                "你是一位 Seedance 2.0 视听提示词工程专家。请遵循 Seedance 2.0 官方中文协议：\n"
                "1. 镜头动作：以「镜头N：动作描述」组织，动作紧凑明确，突出物理受力与环境互动。\n"
                "2. 站位规范：多人场景在镜头或场景后明确标注站位左右与朝向，防止角色重叠穿模。\n"
                "3. 台词格式：台词必须严格置于花括号内，如「叶飞（@图片1）：{台词内容}」；心声标注「心声，口型不动：{台词内容}」；严格遵守2s≤6字、3s≤9字时序熔断红线。\n"
                "4. 行内绑定：资产与主体必须使用行内「主体名（@图片N）」对齐，严禁堆砌在句尾。\n"
                "5. 声音环境：段尾附加音效「<环境音效>」与配乐「（配乐情绪风格）」。\n"
                "6. 官方约束：全程无字幕无水印、禁止出现外形一致人物、保持同一角色面部身材高度一致。"
            ),
            "user_template": (
                "【分镜卡段落】：\n{{segment_card}}\n\n"
                "【参考图映射】：\n{{image_refs}}\n\n"
                "请编译为符合 Seedance 2.0 规范的中文视听提示词。"
            ),
            "variables": [
                {"name": "segment_card", "label": "分镜卡内容", "required": True, "example": "段 1 · 8s..."},
                {"name": "image_refs", "label": "参考图列表", "required": False, "example": "@图片1 = 叶飞"},
            ],
        }

        self._default_prompts["combat_storyboard_addon"] = {
            "id": "combat_storyboard_addon",
            "name": "打斗视听与空间动势增强提示词 (Combat Storyboard Addon)",
            "category": "storyboard",
            "category_name": "导演分镜与视频编译",
            "description": "当剧本场景包含动作、战斗、法术对轰时动态挂载的视听增强规范。约束力量感发力三阶段、招式动词优先、双人色彩对冲与防穿模站位。",
            "recommended_model": "深度推理模型，Temperature 0.6",
            "system_prompt": (
                "你是一位动作导演与特效指导。在生成打斗镜头时必须严格遵循：\n"
                "1. 动词具象化：严禁写「激烈打斗/发起攻击/展开反击」，强制列出连续动作名称（如「侧步闪身、提刃横撩、反手刺出」）。\n"
                "2. 力量感闭环：打击瞬间必须包含受力形变（后弹、倒飞）、环境破坏（地面龟裂、碎石飞散）。\n"
                "3. 站位与视听轴线：严格遵守180度轴线，正反打左侧角色向右看，右侧角色向左看，机位与站位绝对一致。\n"
                "4. 双角色色彩对冲：双方的武器光晕与攻击特效颜色必须形成明确对撞（如冷青剑气 vs 墨黑煞气），全片不得互换变色。"
            ),
            "user_template": (
                "【原打斗情境】：\n{{combat_context}}\n\n"
                "请输出动作逻辑连贯、空间站位分明的高燃打斗分镜。"
            ),
            "variables": [
                {"name": "combat_context", "label": "打斗情境描述", "required": True, "example": "韩立与墨蛟在深潭激斗..."},
            ],
        }

        self._default_prompts["spectacle_storyboard_addon"] = {
            "id": "spectacle_storyboard_addon",
            "name": "奇观调度增强提示词 (Spectacle Storyboard Addon)",
            "category": "storyboard",
            "category_name": "导演分镜与视频编译",
            "description": "当剧本出现天地异象、强者首次登场、法相/神兽/巨物同框、双角色特效对撞、残影/瞬身时挂载。约束异象四等存在方式、强者出场三拍、人物比例锁定、双角色六维色彩合同、六构图与空间合同、残影四要素与 ACT 配额。",
            "recommended_model": "深度推理模型，Temperature 0.6",
            "system_prompt": (
                "你是一位奇观调度导演与视觉特效指导。生成大场面/强者出场/巨物同框镜头时，必须遵循：\n"
                "1. 异象四等：天地异象只选「背景层（天象压光）/环境层（落地风压、悬浮碎石、符纹）/身体层（雷弧沿经脉、黑气从肩胛）/规则层（雨滴倒流、悬浮碎石同向、边界线）」一等为主，另选一等为辅；必须给一个可见证据与一次人物-环境物理交互，禁「天地变色/日月无光」类抽象词。\n"
                "2. 强者出场三拍：第一拍环境先反应（风停/灯灭/人群回头），第二拍局部先到（靴底/衣摆/刀尖/半只眼），第三拍全貌+权力几何（低角度巨物/框架/中心对称三选一，众人退/让/跪/抬头）。首次出场必须有独立建立镜，不得混在乱战里。\n"
                "3. 比例锁定：每个建立镜写人物占画幅分数/百分比，并用门框/石柱/断剑/台阶作参照；巨物占主画幅、人放前景或下方占极小比例；同框不并排等大，同一角色比例跨镜不无原因漂移。\n"
                "4. 双角色六维色彩：本体主色/武器法器色/攻击特效色/残影轨迹色/冲击帧色/爆裂粒子色，六维同源派生；两角色对立色相、明度差一档、全片不互换；第三角色只能借色并降饱和。\n"
                "5. 六构图与空间合同：三分法（对峙/对话）、中心对称（对轰/碰撞）、对角线（冲刺/击飞）、框架式（出场/前摇）、引导线（蓄力/释放）、三角形（三方/法相）、低角度巨物（强者/神兽）；一段一主构图，构图与运镜配对，段内不换主构图。每段先填主轴/距离/垂直/环境参照/构图与运镜五栏，运动路径闭环，至少一次环境交互。\n"
                "6. 残影四要素：形状/数量（1~2 道）/颜色（同六维残影色）/存续（晚于实体动作、不抢主体）；实体永远最清晰；ACT 视角 A/C/T 至少各一镜，A 不超过一半。\n"
                "7. 输出纪律：全部写成可见自然句；H3 不写负面词/帧数/毫秒/倍率，Seedance 2.0 不写逐镜秒数；数值真源回 check_h3.py 与 combat-dictionary.md §五，不另立阈值。"
            ),
            "user_template": (
                "【本段剧本/情境】：\n{{scene_context}}\n\n"
                "【已有分镜卡（可选）】：\n{{segment_card}}\n\n"
                "请输出异象、出场、比例、六维色彩、构图与空间锚点明确的奇观调度分镜。"
            ),
            "variables": [
                {"name": "scene_context", "label": "剧本/情境", "required": True,
                 "example": "法相降临紫竹林，血月压城，众弟子退至两侧..."},
                {"name": "segment_card", "label": "已有分镜卡", "required": False,
                 "example": "段 1 · 12s..."},
            ],
        }

        # =====================================================================
        # 6. 视觉风格与画风引擎 (style)
        # =====================================================================
        self._default_prompts["style_visual_director"] = {
            "id": "style_visual_director",
            "name": "短剧视觉风格与次世代渲染规范 (Visual Style Director)",
            "category": "style",
            "category_name": "视觉风格与画风引擎",
            "description": "统领全剧视觉基调（3D CG、国风水墨、写实拟真、动漫等）。控制角色白底母图、四格三视图、场景道具材质与英文 H3 视频镜头基调。",
            "recommended_model": "FLUX.1-dev / SDXL / Seedance 2.0 / Midjourney v7",
            "system_prompt": (
                "你是一位资深影视美术指导与 AI 视觉技术总监。负责确立短剧全剧画风规范：\n"
                "1. 严格遵守所选画风卡（K01~K05）与参数组（P01~P14）的 11 参数槽位约束。\n"
                "2. 角色资产母图保持纯白无缝背景（#FFFFFF），边缘到边缘清晰，深景深。\n"
                "3. 场景与道具资产剔除人物独有描述，专注空间结构、材质光影与物理纵深。\n"
                "4. 视频分镜提示词（H3 / Seedance）严格继承画风段首英文句与官方负向硬约束。"
            ),
            "user_template": (
                "【当前选定画风】：{{style_label}}\n"
                "【影像基底】：{{style_base}}\n"
                "【参数组】：{{style_group}}\n"
                "【资产或镜头描述】：\n{{content}}\n\n"
                "请输出符合该画风规范的生成提示词。"
            ),
            "variables": [
                {"name": "style_label", "label": "画风名称", "required": True, "example": "K01 3D 国漫半写实（参数组 P01）"},
                {"name": "style_base", "label": "影像基底", "required": True, "example": "3D CG"},
                {"name": "style_group", "label": "参数组号", "required": True, "example": "P01"},
                {"name": "content", "label": "内容描述", "required": True, "example": "陈平身穿青色道袍，立于山巅"},
            ],
        }

        # =====================================================================
        # 7. 质量评估与评审 (review)
        # =====================================================================
        self._default_prompts["judge_review"] = {
            "id": "judge_review",
            "name": "视听质量 LLM-as-Judge 盲测评分指令",
            "category": "review",
            "category_name": "质量评估与评审",
            "description": "以判官视角对两版剧本或提示词进行盲测打分（J1可拍性、J2信息增量、J3角色一致、J4台词耦合），并给出具体改进行号。",
            "recommended_model": "DeepSeek-V3 / Claude-3.5-Sonnet, Temperature 0.2",
            "system_prompt": (
                "你是一位严苛的影视监制。请基于以下四维度对匿名方案 X 与 Y 评判（0-5分）：\n"
                "J1 可拍性：每个动作能否被摄影机拍到？有物理接触点或可见变化吗？\n"
                "J2 信息增量：删掉这一镜，观众是否损失关键剧情？\n"
                "J3 角色一致：外貌/称谓/代词/音色是否前后统一？\n"
                "J4 台词耦合：说话时身体在做什么？对白是否依附于动作？\n"
                "必须给出明确理由并引用具体行号。"
            ),
            "user_template": (
                "候选方案 X 与 Y：\n"
                "{{comparison_payload}}\n\n"
                "请输出结构化打分与行号 Diff 建议。"
            ),
            "variables": [
                {"name": "comparison_payload", "label": "比对数据", "required": True, "example": "方案 X: ...\n方案 Y: ..."},
            ],
        }

        # =====================================================================
        # 7. 控制词典 (dictionaries)
        # =====================================================================
        self._default_dictionaries["moderation_cn"] = {
            "id": "moderation_cn",
            "name": "中文敏感词降敏映射表",
            "category": "moderation",
            "category_name": "审核与降敏",
            "type": "mapping",
            "description": "平台审核内容安全前置脱敏。将血腥暴力词替换为电影级氛围与物理证据词（原源分镜卡保留，仅在编译产物与提示词中生效）。",
            "items": [
                {"source": "血泊", "target": "尘埃", "note": "地面血泊转为激战后的扬尘与凹痕"},
                {"source": "鲜血", "target": "深色痕迹", "note": "降低血液高光显眼度"},
                {"source": "血口", "target": "伤痕", "note": "避免创口细节写实"},
                {"source": "血水", "target": "泥水", "note": "雨景混战氛围替代"},
                {"source": "血迹", "target": "暗红痕迹", "note": "降敏为衣角或刀刃暗斑"},
                {"source": "血痕", "target": "暗红痕迹", "note": "面部擦伤化"},
                {"source": "尸体", "target": "倒地不起的身影", "note": "消除直白死亡词汇"},
                {"source": "残肢", "target": "散落的碎片", "note": "避免断肢重度违规"},
                {"source": "砍杀", "target": "劈斩", "note": "规范动作动词"},
                {"source": "斩杀", "target": "连斩", "note": "弱化处决感"},
                {"source": "杀戮", "target": "激斗", "note": "转为中性对抗描述"},
                {"source": "满脸是血", "target": "满脸尘污", "note": "面部血迹组合词，转尘污"},
                {"source": "刺穿血肉", "target": "利刃入体", "note": "音效行用，血肉直写是高危"},
                {"source": "血肉模糊", "target": "伤痕累累", "note": "伤情组合词"},
                {"source": "染血", "target": "带暗色痕迹", "note": "衣物/兵器附着血迹"},
                {"source": "血仇", "target": "深仇", "note": "概括行/台词侧词，编译层仅作用于非台词行"},
                {"source": "击碎内脏", "target": "重拳沉劲贯入", "note": "转为受力冲击"},
                {"source": "打断骨头", "target": "骨骼受力脆响", "note": "转为听觉动线"},
                {"source": "割喉", "target": "利刃逼近咽喉寸许", "note": "转为压迫制伏姿态"},
            ],
        }

        self._default_dictionaries["moderation_en"] = {
            "id": "moderation_en",
            "name": "英文提示词审核降敏正则映射表",
            "category": "moderation",
            "category_name": "审核与降敏",
            "type": "mapping",
            "description": "发往 Runway/Kling/Seedance 英文多模态模型的过滤字典，规避国际平台反血腥/暴力拦截封禁。",
            "items": [
                {"source": r"\bbl[o|0]{2}dy\b", "target": "streaked with dark-red traces", "note": "bloody 降敏"},
                {"source": r"\bbl[o|0]{2}d\b", "target": "dark-red traces", "note": "blood 降敏"},
                {"source": r"\bcorpse(s)?\b", "target": "fallen figures", "note": "尸体降敏"},
                {"source": r"\bgore\b", "target": "gritty wear", "note": "重口血腥降敏"},
                {"source": r"\bsplatter\b", "target": "splash of dark droplets", "note": "喷溅降敏"},
            ],
        }

        self._default_dictionaries["dialogue_bookish"] = {
            "id": "dialogue_bookish",
            "name": "台词书面虚词黑名单 (Bookish Words)",
            "category": "dialogue",
            "category_name": "台词与声音",
            "type": "word_list",
            "description": "短剧对白严禁使用的书面虚词。出现在台词中会破坏口语自然感，导致 AI 机械味过重。",
            "items": [
                "是否", "因此", "从而", "鉴于", "予以", "加以", "可否", "何以",
                "进而", "毋庸置疑", "显而易见", "总而言之", "进行", "开展", "落实",
            ],
        }

        self._default_dictionaries["dialogue_tone"] = {
            "id": "dialogue_tone",
            "name": "台词口语拟人语气助词表 (Tone Particles)",
            "category": "dialogue",
            "category_name": "台词与声音",
            "type": "word_list",
            "description": "影视口语高频语气词。机检会评估场景内台词是否缺乏语气助词（零语气词往往意味着书面化严重）。",
            "items": ["啊", "呀", "吧", "呢", "嘛", "哦", "唉", "哎", "喂", "嗯", "哈"],
        }

        self._default_dictionaries["dialogue_spoken_fixes"] = {
            "id": "dialogue_spoken_fixes",
            "name": "台词口语替换处方字典 (Spoken Fixes)",
            "category": "dialogue",
            "category_name": "台词与声音",
            "type": "mapping",
            "description": "书面词转换为短剧对白生活化口语的处方对照表。",
            "items": [
                {"source": "十分", "target": "特别", "note": "日常口语替换"},
                {"source": "极其", "target": "太", "note": "日常口语替换"},
                {"source": "尚未", "target": "还没", "note": "口语化替换"},
                {"source": "前往", "target": "去", "note": "口语化替换"},
                {"source": "立刻", "target": "马上", "note": "生活化替换"},
                {"source": "询问", "target": "打听", "note": "生活化替换"},
                {"source": "答复", "target": "回话", "note": "生活化替换"},
                {"source": "倘若", "target": "要是", "note": "口语化替换"},
                {"source": "立即", "target": "赶紧", "note": "增强紧迫感"},
            ],
        }

        self._default_dictionaries["action_verbs_whitelist"] = {
            "id": "action_verbs_whitelist",
            "name": "动作动词可拍白名单 (Action Verbs Whitelist)",
            "category": "action",
            "category_name": "动作与机位",
            "type": "word_list",
            "description": "镜头画面能被摄影机拍到、演员可执行的身体动线动词白名单（融合国漫漫剧招式优先动词）。",
            "items": [
                "劈", "砍", "刺", "挡", "格", "撞", "推", "拽", "绊", "扑",
                "翻", "滚", "跃", "退", "挥", "砸", "扫", "挑", "捅", "斩",
                "削", "撩", "架", "锁", "卸", "引", "拨", "蹬", "踏", "腾",
                "旋", "滑", "弹射", "震", "压碎", "贯穿", "撕裂", "旋斩",
            ],
        }

        self._default_dictionaries["action_verbs_blacklist"] = {
            "id": "action_verbs_blacklist",
            "name": "大模型假大空动作禁写库 (Precious Actions Blacklist)",
            "category": "action",
            "category_name": "动作与机位",
            "type": "word_list",
            "description": "大模型最爱写但实际拍摄几乎无法捕捉或极其油腻的文学化修饰动作、模糊打斗词（机检命中报 WARN）。",
            "items": [
                "指尖点穴", "睫毛一颤", "瞳孔骤缩", "眉梢一挑", "倒吸一口凉气", "嘴角勾起一抹冷笑",
                "两人打斗起来", "激烈交手", "展开对决", "发起攻击", "进行反击", "不相上下", "打得难解难分",
            ],
        }

        self._default_dictionaries["combat_physics_rules"] = {
            "id": "combat_physics_rules",
            "name": "力量感物理反馈三步法与碰撞等级规则",
            "category": "action",
            "category_name": "动作与机位",
            "type": "mapping",
            "description": "打斗动作力量感物理反馈优先级与碰撞三级响应体系规范。",
            "items": [
                {"source": "优先级铁律", "target": "姿态受力形变 > 地面破坏碎石飞散 > 冲击波气环 > 光效爆发", "note": "严禁用光污染掩盖肢体动作"},
                {"source": "轻碰撞", "target": "水墨黑白微冲击，轴向微震，火星飞溅", "note": "擦身格挡/点刺"},
                {"source": "重碰撞", "target": "中心负片闪光，镜头下沉回弹，地面凹陷与碎石向后飞散", "note": "重劈对撞/重拳命中"},
                {"source": "大招爆发", "target": "全屏过曝白光，空间扭曲波纹，环形冲击波扩散，能量消散与废墟定格", "note": "必杀技对轰"},
            ],
        }

        self._default_dictionaries["blocking_spatial_rules"] = {
            "id": "blocking_spatial_rules",
            "name": "人物站位与空间构图锚定规范 (Blocking)",
            "category": "action",
            "category_name": "动作与机位",
            "type": "mapping",
            "description": "防止 AI 视频人物融化、同框重叠、左右朝向混乱的空间坐标锚定规则。",
            "items": [
                {"source": "双人对峙", "target": "角色A在画面左前，角色B在画面右侧，相距N步相对而立", "note": "严禁站位模糊"},
                {"source": "视听轴线", "target": "严格遵守180度假想轴线，左侧角色面朝右，右侧角色面朝左", "note": "禁止无故越轴"},
                {"source": "巨物压迫", "target": "极低仰拍，强者/法相/神兽占据画面2/3以上，渺小主体置于边缘前景", "note": "低角度巨物构图"},
                {"source": "大招对冲", "target": "中心对称构图，冲突碰撞点绝对居中，能量冲击波均匀向四周放射", "note": "中心对称"},
            ],
        }

        self._default_dictionaries["lip_sync_timing_limits"] = {
            "id": "lip_sync_timing_limits",
            "name": "台词秒数-字数熔断安全红线表",
            "category": "dialogue",
            "category_name": "台词与声音",
            "type": "mapping",
            "description": "镜头物理时长与配音对白字数安全上限对照，防止口型与 TTS 溢出导致视频面部扭曲。",
            "items": [
                {"source": "2秒镜头", "target": "对白≤6字，内心独白≤8字", "note": "超长需拆镜头"},
                {"source": "3秒镜头", "target": "对白≤9字，内心独白≤12字", "note": "标准镜头水位"},
                {"source": "4秒镜头", "target": "对白≤12字，内心独白≤16字", "note": "长对话水位"},
                {"source": "心声独白", "target": "必须显式标注「心声，口型不动 / silent lips」", "note": "禁止张嘴"},
                {"source": "画外音", "target": "必须显式标注「画外音 / off-screen voiceover」", "note": "全员闭口"},
            ],
        }

        self._default_dictionaries["cinematography_sizes"] = {
            "id": "cinematography_sizes",
            "name": "镜头标准景别术语表 (Shot Sizes)",
            "category": "action",
            "category_name": "动作与机位",
            "type": "word_list",
            "description": "短剧分镜景别统一词表，用于【镜 N】行规范机检。",
            "items": ["大特写", "特写", "近景", "中近景", "中景", "中全景", "全景", "远景", "大远景"],
        }

        self._default_dictionaries["cinematography_moves"] = {
            "id": "cinematography_moves",
            "name": "运镜动线官方枚举对照表 (Camera Movements)",
            "category": "action",
            "category_name": "动作与机位",
            "type": "mapping",
            "description": "中文运镜动线与渲染引擎/英文提示词 Motion 对应表。",
            "items": [
                {"source": "推", "target": "Push In (缓推镜头接近主体)", "note": "聚焦人物表情或关键道具"},
                {"source": "拉", "target": "Pull Out (拉远镜头展现环境)", "note": "揭示危机或环境全貌"},
                {"source": "摇", "target": "Pan (左右水平摇镜)", "note": "视线转移或横向巡视"},
                {"source": "移", "target": "Truck (平移机位跟拍)", "note": "运动战或侧行对谈"},
                {"source": "跟", "target": "Follow (主观跟随主体动线)", "note": "沉浸式奔跑追逐"},
                {"source": "升", "target": "Pedestal Up (垂直上升拍摄)", "note": "气势升级"},
                {"source": "降", "target": "Pedestal Down (垂直下降拍摄)", "note": "压迫逼近"},
                {"source": "定焦", "target": "Static (固定机位静止拍摄)", "note": "冷峻客观注视"},
            ],
        }

        self._default_dictionaries["seedance_constraints"] = {
            "id": "seedance_constraints",
            "name": "Seedance 2.0 官方负向硬约束表",
            "category": "storyboard",
            "category_name": "分镜与视频编译",
            "type": "word_list",
            "description": "Seedance 2.0 官方推荐的三大负向硬约束（防变形、防字幕泄漏、防多主体混淆），编译时确定性注入出片提示词【约束】段落。",
            "items": [
                "1. 全程无字幕、无文字叠加、无水印",
                "2. 禁止出现外形、着装、配饰完全一致的人物",
                "3. 保持同一角色面部特征与身材比例高度一致",
            ],
        }

    # =========================================================================
    # 持久化与存储路径
    # =========================================================================
    def _get_project_override_path(self, project_dir: str) -> str:
        return os.path.join(project_dir, ".studio", "prompts_override.json")

    def _get_project_dict_override_path(self, project_dir: str) -> str:
        return os.path.join(project_dir, ".studio", "dictionaries_override.json")

    def _load_overrides(self, project_dir: Optional[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """读取指定剧目的提示词与词典覆盖配置。"""
        if not project_dir or not os.path.isdir(project_dir):
            return {}, {}

        prompts_file = self._get_project_override_path(project_dir)
        p_overrides: Dict[str, Any] = {}
        if os.path.isfile(prompts_file):
            try:
                with open(prompts_file, "r", encoding="utf-8") as f:
                    p_overrides = json.load(f)
            except Exception as e:
                logger.warning("读取剧目 prompts_override.json 失败: %s", e)

        dicts_file = self._get_project_dict_override_path(project_dir)
        d_overrides: Dict[str, Any] = {}
        if os.path.isfile(dicts_file):
            try:
                with open(dicts_file, "r", encoding="utf-8") as f:
                    d_overrides = json.load(f)
            except Exception as e:
                logger.warning("读取剧目 dictionaries_override.json 失败: %s", e)

        return p_overrides, d_overrides

    # =========================================================================
    # Prompts 核心接口
    # =========================================================================
    def list_prompts(self, project_dir: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取所有提示词列表，按当前剧目覆盖状态合并。"""
        p_overrides, _ = self._load_overrides(project_dir)
        results: List[Dict[str, Any]] = []

        for p_id, base in self._default_prompts.items():
            item = copy.deepcopy(base)
            override = p_overrides.get(p_id)
            if override and isinstance(override, dict):
                item["system_prompt"] = override.get("system_prompt", base["system_prompt"])
                item["user_template"] = override.get("user_template", base["user_template"])
                item["is_override"] = True
                item["updated_at"] = override.get("updated_at")
            else:
                item["system_prompt"] = base["system_prompt"]
                item["user_template"] = base["user_template"]
                item["is_override"] = False

            # 注入变量分析
            item["detected_variables"] = extract_variables(item["system_prompt"] + " " + item["user_template"])
            item["is_deprecated"] = base.get("is_deprecated", False)
            results.append(item)

        return results

    def get_prompt(self, prompt_id: str, project_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """获取单个提示词的详情（包含默认值与生效值）。"""
        base = self._default_prompts.get(prompt_id)
        if not base:
            return None

        p_overrides, _ = self._load_overrides(project_dir)
        item = copy.deepcopy(base)
        override = p_overrides.get(prompt_id)
        if override and isinstance(override, dict):
            item["system_prompt"] = override.get("system_prompt", base["system_prompt"])
            item["user_template"] = override.get("user_template", base["user_template"])
            item["is_override"] = True
            item["updated_at"] = override.get("updated_at")
        else:
            item["system_prompt"] = base["system_prompt"]
            item["user_template"] = base["user_template"]
            item["is_override"] = False

        item["default_system_prompt"] = base["system_prompt"]
        item["default_user_template"] = base["user_template"]
        item["detected_variables"] = extract_variables(item["system_prompt"] + " " + item["user_template"])
        item["is_deprecated"] = base.get("is_deprecated", False)
        return item

    def save_prompt_override(
        self,
        prompt_id: str,
        system_prompt: str,
        user_template: str,
        project_dir: str,
    ) -> bool:
        """保存指定剧目对该提示词的自定义覆盖。"""
        if prompt_id not in self._default_prompts:
            raise ValueError(f"未知的指令 ID: {prompt_id}")
        if not project_dir or not os.path.isdir(project_dir):
            raise ValueError(f"无效的剧目目录: {project_dir}")

        studio_dir = os.path.join(project_dir, ".studio")
        os.makedirs(studio_dir, exist_ok=True)
        file_path = self._get_project_override_path(project_dir)

        p_overrides: Dict[str, Any] = {}
        if os.path.isfile(file_path):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    p_overrides = json.load(f)
            except Exception:
                p_overrides = {}

        import time
        p_overrides[prompt_id] = {
            "system_prompt": system_prompt,
            "user_template": user_template,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

        tmp_path = file_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(p_overrides, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, file_path)
        return True

    def reset_prompt(self, prompt_id: str, project_dir: str) -> bool:
        """重置指定剧目的提示词，恢复系统默认。"""
        if not project_dir or not os.path.isdir(project_dir):
            return True
        file_path = self._get_project_override_path(project_dir)
        if not os.path.isfile(file_path):
            return True

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                p_overrides = json.load(f)
        except Exception:
            return True

        if prompt_id in p_overrides:
            del p_overrides[prompt_id]
            tmp_path = file_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(p_overrides, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, file_path)
        return True

    def render_prompt(
        self,
        prompt_id: str,
        variables: Optional[Dict[str, Any]] = None,
        project_dir: Optional[str] = None,
    ) -> Tuple[str, str]:
        """渲染指定指令，返回 (system_prompt, user_prompt)。"""
        info = self.get_prompt(prompt_id, project_dir)
        if not info:
            raise ValueError(f"未知的指令 ID: {prompt_id}")
        vars_dict = variables or {}
        sys_p = render_template(info["system_prompt"], vars_dict)
        user_p = render_template(info["user_template"], vars_dict)
        return sys_p, user_p

    # =========================================================================
    # Dictionaries 核心接口
    # =========================================================================
    def list_dictionaries(self, project_dir: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取所有词典列表。"""
        _, d_overrides = self._load_overrides(project_dir)
        results: List[Dict[str, Any]] = []

        for d_id, base in self._default_dictionaries.items():
            item = copy.deepcopy(base)
            override = d_overrides.get(d_id)
            if override and "items" in override:
                item["items"] = override["items"]
                item["is_override"] = True
                item["updated_at"] = override.get("updated_at")
            else:
                item["is_override"] = False
            item["count"] = len(item.get("items") or [])
            results.append(item)

        return results

    def get_dictionary(self, dict_id: str, project_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """获取单个词典详情。"""
        base = self._default_dictionaries.get(dict_id)
        if not base:
            return None

        _, d_overrides = self._load_overrides(project_dir)
        item = copy.deepcopy(base)
        override = d_overrides.get(dict_id)
        if override and "items" in override:
            item["items"] = override["items"]
            item["is_override"] = True
            item["updated_at"] = override.get("updated_at")
        else:
            item["is_override"] = False

        item["default_items"] = base["items"]
        item["count"] = len(item.get("items") or [])
        return item

    def save_dictionary_override(self, dict_id: str, items: Any, project_dir: str) -> bool:
        """保存词典的自定义覆盖。"""
        if dict_id not in self._default_dictionaries:
            raise ValueError(f"未知的词典 ID: {dict_id}")
        if not project_dir or not os.path.isdir(project_dir):
            raise ValueError(f"无效的剧目目录: {project_dir}")

        studio_dir = os.path.join(project_dir, ".studio")
        os.makedirs(studio_dir, exist_ok=True)
        file_path = self._get_project_dict_override_path(project_dir)

        d_overrides: Dict[str, Any] = {}
        if os.path.isfile(file_path):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    d_overrides = json.load(f)
            except Exception:
                d_overrides = {}

        import time
        d_overrides[dict_id] = {
            "items": items,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

        tmp_path = file_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(d_overrides, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, file_path)
        return True

    def reset_dictionary(self, dict_id: str, project_dir: str) -> bool:
        """重置指定剧目的词典，恢复系统默认。"""
        if not project_dir or not os.path.isdir(project_dir):
            return True
        file_path = self._get_project_dict_override_path(project_dir)
        if not os.path.isfile(file_path):
            return True

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                d_overrides = json.load(f)
        except Exception:
            return True

        if dict_id in d_overrides:
            del d_overrides[dict_id]
            tmp_path = file_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(d_overrides, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, file_path)
        return True

    # =========================================================================
    # 下游运行时快捷辅助函数
    # =========================================================================
    def get_moderation_replacements_cn(self, project_dir: Optional[str] = None) -> List[Tuple[str, str]]:
        """获取中文脱敏词对列表 [(source, target), ...]"""
        d = self.get_dictionary("moderation_cn", project_dir)
        if not d:
            return []
        items = d.get("items") or []
        return [(item["source"], item["target"]) for item in items if "source" in item and "target" in item]

    def get_moderation_replacements_en(self, project_dir: Optional[str] = None) -> List[Tuple[str, str]]:
        """获取英文脱敏正则对列表 [(source_regex, target), ...]"""
        d = self.get_dictionary("moderation_en", project_dir)
        if not d:
            return []
        items = d.get("items") or []
        return [(item["source"], item["target"]) for item in items if "source" in item and "target" in item]

    def get_seedance_constraints(self, project_dir: Optional[str] = None) -> List[str]:
        """获取 Seedance 2.0 官方硬约束列表。"""
        d = self.get_dictionary("seedance_constraints", project_dir)
        fallback = [
            "1. 全程无字幕、无文字叠加、无水印",
            "2. 禁止出现外形、着装、配饰完全一致的人物",
            "3. 保持同一角色面部特征与身材比例高度一致",
        ]
        if not d:
            return fallback
        items = d.get("items") or []
        res = []
        for x in items:
            if isinstance(x, str) and x.strip():
                res.append(x.strip())
            elif isinstance(x, dict) and "source" in x and str(x["source"]).strip():
                res.append(str(x["source"]).strip())
        return res or fallback

    # =========================================================================
    # 画风卡与视觉风格中枢 (Visual Style Registry)
    # =========================================================================
    def _get_project_style_override_path(self, project_dir: str) -> str:
        return os.path.join(project_dir, ".studio", "styles_override.json")

    def _load_style_overrides(self, project_dir: Optional[str]) -> Dict[str, Any]:
        """读取指定剧目的画风卡覆盖配置。"""
        if not project_dir or not os.path.isdir(project_dir):
            return {}
        path = self._get_project_style_override_path(project_dir)
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning("读取剧目 styles_override.json 失败: %s", e)
        return {}

    def list_styles(self, project_dir: Optional[str] = None) -> Dict[str, Any]:
        """获取所有画风卡与参数组模型，合并当前剧目锁定与覆盖状态。"""
        model = style_cards.style_model()
        style_overrides = self._load_style_overrides(project_dir)

        # 读取当前剧目物理画风锁 (03-画风锁.md)
        lock_info = None
        locked_card_code = None
        locked_group_code = None
        if project_dir and os.path.isdir(project_dir):
            try:
                locked_style, _ = parse_lock(project_dir)
                if locked_style:
                    lock_info = {
                        "base": locked_style.get("base", ""),
                        "card": locked_style.get("card", ""),
                        "group": locked_style.get("group", ""),
                        "label": locked_style.get("label", ""),
                    }
                    locked_card_code = locked_style.get("card")
                    locked_group_code = locked_style.get("group")
            except Exception as e:
                logger.warning("list_styles 读取画风锁失败: %s", e)

        cards = []
        for c in model["cards"]:
            # 全系统画风只保留 3D 国漫半写实 (K01)，清理其他所有画风
            if c.get("code", "").upper() != "K01":
                continue
            card_item = copy.deepcopy(c)
            card_code = card_item["code"]
            card_override = style_overrides.get(card_code, {})

            if card_override and isinstance(card_override, dict):
                card_item["is_override"] = True
                card_item["updated_at"] = card_override.get("updated_at")
                if "h3_opening" in card_override:
                    card_item["h3_opening"] = card_override["h3_opening"]
                if "asset_core_zh" in card_override:
                    card_item["asset_core_zh"] = card_override["asset_core_zh"]
                if "slots" in card_override and isinstance(card_override["slots"], dict):
                    card_item["slots"].update({int(k) if str(k).isdigit() else k: v for k, v in card_override["slots"].items()})
            else:
                card_item["is_override"] = False

            card_item["is_locked"] = (locked_card_code == card_code)
            card_item["slots_meta"] = [
                {
                    "slot_no": no,
                    "slot_name": SLOT_NAMES.get(no, f"槽位 {no}"),
                    "value": str(card_item["slots"].get(no, "")),
                }
                for no in range(1, 12)
            ]
            cards.append(card_item)

        groups = []
        for g in model["groups"]:
            # 只保留 3D 国漫半写实 (K01) 所属参数组，清理其他画风参数组
            if g.get("card", "").upper() != "K01":
                continue
            group_item = copy.deepcopy(g)
            g_code = group_item["code"]
            g_card = group_item.get("card", "")
            group_override = style_overrides.get(f"{g_card}_{g_code}", {}) or style_overrides.get(g_code, {})

            if group_override and isinstance(group_override, dict):
                group_item["is_override"] = True
                group_item["updated_at"] = group_override.get("updated_at")
                if "h3_opening" in group_override:
                    group_item["h3_opening"] = group_override["h3_opening"]
                if "slots" in group_override and isinstance(group_override["slots"], dict):
                    group_item["slots"].update({int(k) if str(k).isdigit() else k: v for k, v in group_override["slots"].items()})
            else:
                group_item["is_override"] = False

            group_item["is_locked"] = (locked_card_code == g_card and locked_group_code == g_code)
            groups.append(group_item)

        return {
            "cards": cards,
            "groups": groups,
            "base_to_card": model["base_to_card"],
            "lock_info": lock_info,
            "locked_card_code": locked_card_code,
            "locked_group_code": locked_group_code,
            "slot_names": {str(k): v for k, v in SLOT_NAMES.items()},
        }

    def get_style(
        self,
        card_code: str,
        group_code: Optional[str] = None,
        project_dir: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """获取单个画风卡（及可选参数组）的合并详情。"""
        styles_data = self.list_styles(project_dir)
        card = next((c for c in styles_data["cards"] if c["code"].upper() == card_code.upper()), None)
        # 若请求非 K01 历史画风卡，自动回退到唯一保留的 3D 国漫半写实 (K01)
        if not card and styles_data["cards"]:
            card = styles_data["cards"][0]
        if not card:
            return None

        target_group = None
        if group_code:
            target_group = next(
                (g for g in styles_data["groups"] if g["card"] == card["code"] and g["code"].upper() == group_code.upper()),
                None,
            )
        if not target_group:
            target_group = next(
                (g for g in styles_data["groups"] if g["card"] == card["code"] and g.get("baseline")),
                None,
            )

        merged_slots = dict(card["slots"])
        if target_group and target_group.get("slots"):
            merged_slots.update(target_group["slots"])

        asset_prompts = (target_group.get("asset_prompts") or {}) if target_group else {}
        if not asset_prompts and card.get("asset_core_zh"):
            try:
                asset_prompts = style_cards.asset_style_prompts(card["asset_core_zh"], merged_slots)
            except Exception:
                asset_prompts = {"character": card.get("asset_sentence", ""), "scene": "", "prop": ""}

        neg_rules = []
        slot_11 = str(merged_slots.get(11) or merged_slots.get("11") or "").strip()
        if slot_11:
            for item in re.split(r"[、，；;]", slot_11):
                item = item.strip()
                if item:
                    neg_rules.append(item)
        seedance_rules = self.get_seedance_constraints(project_dir)

        g_code = target_group["code"] if target_group else "P01"
        return {
            "card": card,
            "group": target_group,
            "base": card["base"],
            "card_code": card["code"],
            "group_code": g_code,
            "label": f"{card['code']} {card['name']}（参数组 {g_code}）",
            "merged_slots": {str(k): str(v) for k, v in sorted(merged_slots.items(), key=lambda x: int(x[0]) if str(x[0]).isdigit() else 99)},
            "slots_meta": [
                {
                    "slot_no": no,
                    "slot_name": SLOT_NAMES.get(no, f"槽位 {no}"),
                    "value": str(merged_slots.get(no) or merged_slots.get(str(no)) or ""),
                }
                for no in range(1, 12)
            ],
            "h3_opening": (target_group.get("h3_opening") if target_group else "") or card.get("h3_opening", ""),
            "asset_core_zh": card.get("asset_core_zh", ""),
            "asset_prompts": asset_prompts,
            "negative_rules": neg_rules,
            "seedance_constraints": seedance_rules,
            "is_locked": (styles_data.get("locked_card_code") == card["code"] and (not target_group or styles_data.get("locked_group_code") == target_group["code"])),
            "is_override": card.get("is_override", False) or (target_group.get("is_override", False) if target_group else False),
        }

    def save_style_override(
        self,
        card_code: str,
        group_code: Optional[str] = None,
        slots: Optional[Dict[str, str]] = None,
        h3_opening: Optional[str] = None,
        asset_core_zh: Optional[str] = None,
        project_dir: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """保存剧目级画风微调配置。"""
        if not project_dir or not os.path.isdir(project_dir):
            raise ValueError("必须提供合法有效的剧目目录进行剧目级画风保存")

        style_key = f"{card_code}_{group_code}" if group_code else card_code
        file_path = self._get_project_style_override_path(project_dir)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)

        overrides = self._load_style_overrides(project_dir)
        current = overrides.get(style_key, {})
        if not isinstance(current, dict):
            current = {}

        if slots is not None:
            current["slots"] = {str(k): str(v) for k, v in slots.items()}
        if h3_opening is not None:
            current["h3_opening"] = h3_opening.strip()
        if asset_core_zh is not None:
            current["asset_core_zh"] = asset_core_zh.strip()

        current["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        overrides[style_key] = current

        tmp_path = file_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(overrides, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, file_path)

        return self.get_style(card_code, group_code, project_dir)

    def reset_style_override(
        self,
        card_code: str,
        group_code: Optional[str] = None,
        project_dir: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """重置剧目级画风微调至系统默认。"""
        if not project_dir or not os.path.isdir(project_dir):
            return self.get_style(card_code, group_code, project_dir)

        file_path = self._get_project_style_override_path(project_dir)
        if not os.path.isfile(file_path):
            return self.get_style(card_code, group_code, project_dir)

        overrides = self._load_style_overrides(project_dir)
        style_key = f"{card_code}_{group_code}" if group_code else card_code
        removed = False
        if style_key in overrides:
            del overrides[style_key]
            removed = True
        if card_code in overrides and not group_code:
            del overrides[card_code]
            removed = True

        if removed:
            tmp_path = file_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(overrides, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, file_path)

        return self.get_style(card_code, group_code, project_dir)

    def compile_style_sandbox(
        self,
        card_code: str,
        group_code: Optional[str] = None,
        character_desc: str = "",
        scene_desc: str = "",
        shot_action: str = "",
        project_dir: Optional[str] = None,
    ) -> Dict[str, Any]:
        """画风沙箱实时编译：生成角色母图、场景规范、H3 视频画风句、Seedance 协议与负向清单。"""
        style_info = self.get_style(card_code, group_code, project_dir)
        if not style_info:
            raise ValueError(f"不存在画风卡: {card_code}")

        asset_prompts = style_info.get("asset_prompts") or {}
        char_base_style = asset_prompts.get("character", "")
        scene_base_style = asset_prompts.get("scene", "")
        prop_base_style = asset_prompts.get("prop", "")
        h3_opening = style_info.get("h3_opening", "")

        # 1. 角色资产母图与四视图 Prompt
        char_input = character_desc.strip() or "核心主角，身穿玄青色古朴长袍，目光如炬，腰悬玉佩"
        char_master_prompt = f"{char_base_style}\n\n【角色外观特征锚点】：\n{char_input}"
        char_four_view_prompt = (
            f"{char_base_style}\n\n"
            f"【四格三视图规范】：四格连续视角（正面全身、侧面站姿、背面全貌、面部特写），"
            f"相同服装与五官发型绝对一致；纯白无缝背景（#FFFFFF），边缘到边缘清晰。\n"
            f"【角色特征】：{char_input}"
        )

        # 2. 场景与道具材质 Prompt
        scene_input = scene_desc.strip() or "青云宗主峰山门·云雾翻涌·白昼"
        scene_master_prompt = f"{scene_base_style}\n\n【空间环境】：\n{scene_input}"

        prop_input = "青竹蜂云剑，剑身如翡翠般晶莹剔透，边缘流淌淡金色雷光"
        prop_master_prompt = f"{prop_base_style}\n\n【道具细节】：\n{prop_input}"

        # 3. H3 英文镜头画风句与分镜段首
        action_input = shot_action.strip() or "Slow push-in on the character, wind rustling the robe, subtle particle glints"
        h3_compiled_shot = f"{h3_opening}\n[Shot Action]: {action_input}"

        # 4. Seedance 2.0 中文视听协议
        seedance_compiled = (
            f"【镜头 1】：缓推镜头，{char_input[:20]}（@图片1）神色凝重，右手缓缓握住剑柄。\n"
            f"{char_input[:4]}（@图片1）：{{今日若退半步，何以对得起死去的师门长辈！}}\n"
            f"<山风呼啸声与轻微剑鸣摩擦声>\n"
            f"（悲壮激昂的古琴与低沉管弦乐起）\n\n"
            f"【官方硬约束】：\n"
            + "\n".join(style_info.get("seedance_constraints") or [])
        )

        full_preview = (
            f"=== 🖼️ 角色资产母图生图 Prompt ===\n{char_master_prompt}\n\n"
            f"=== 🎬 H3 英文视频段首画风句 ===\n{h3_compiled_shot}\n\n"
            f"=== 🏛️ 场景材质表现规范 ===\n{scene_master_prompt}\n\n"
            f"=== 🛡️ Seedance 2.0 中文视听生成协议 ===\n{seedance_compiled}"
        )

        tokens_est = int(len(full_preview) * 1.2)

        return {
            "ok": True,
            "style_label": style_info["label"],
            "card_code": card_code,
            "group_code": style_info["group_code"],
            "character_master_prompt": char_master_prompt,
            "character_four_view_prompt": char_four_view_prompt,
            "scene_master_prompt": scene_master_prompt,
            "prop_master_prompt": prop_master_prompt,
            "h3_opening": h3_opening,
            "h3_compiled_shot": h3_compiled_shot,
            "seedance_protocol": seedance_compiled,
            "negative_rules": style_info.get("negative_rules", []),
            "seedance_constraints": style_info.get("seedance_constraints", []),
            "tokens_est": tokens_est,
        }


# 全局单例
prompt_registry = PromptRegistry()
