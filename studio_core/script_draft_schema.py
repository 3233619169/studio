#!/usr/bin/env python3
"""script_draft_schema.py — 剧本整稿结构化输出 schema（tool-call 第 0 层约束，C-SCHEMA@1）。

ScriptDraftSchema 是剧本生成「生成期约束」的真源：Responses 通道 tool-call 模式下
作为 PydanticAI Agent 的 output_type，讯飞网关以 tools+tool_choice 强制模型按本
schema 的 JSON Schema 产出 function_call arguments——字段枚举（type 限定
action/dialogue、mark 限定口型白名单）在生成期不可表达；mark/tone 进字段面
（T1-R1）：模型按 prompt_rules 的 mark/tone 分工输出的口型注/语气注如实进入
拼装层（心声台词不退化为张嘴台词、语气注不消失）。

与 scripts/draft_to_text.py::_validate_structure 的共同必填一字不差：
title / scenes[].name / scenes[].beats[]（type/speaker/text）/ hook 两段式文案
由 model_validator 调用同一份 _validate_structure 复核（文案真源唯一，永不漂移）；
枚举与非声明字段由 Pydantic 字段层拦截。不含 schema_version 与台账键
（校验器本就不校验，传输形态保持最小）。

依赖方向（契约冻结）：本文件单向 import draft_to_text（取用其校验与文案），
draft_to_text 不 import 本文件（保持纯函数，反向依赖禁止）。

纯结构定义：不读盘、不调模型、不写盘。
"""

import os
import sys
from typing import List, Literal

from pydantic import BaseModel, ConfigDict, model_validator

# 同目录构件（draft_to_text）的导入保险：与 draft_to_text.py 顶部的做法一致。
from studio_core import draft_to_text # noqa: E402
from studio_core.drama_format import LIP_MARKER  # noqa: E402  口型注白名单唯一真源（8 词条）

__all__ = ["ScriptDraftSchema"]

# 口型注取值域 = 空串（正常开口说话）∪ LIP_MARKER 白名单词。用动态 Literal 保持
# 真源唯一：白名单增删词条时 schema 的 JSON Schema（单 enum）自动跟随，不另立第二份
# 白名单。白名单外的值（读法「咬牙」、近义写法「内心独白」）生成期结构性不可表达——
# 模型必须按 prompt_rules 的 mark/tone 分工直接给白名单原词。
_LIP_WORDS = tuple(w for w, _s in LIP_MARKER)
MarkValue = Literal["", *_LIP_WORDS]


class Beat(BaseModel):
    """单拍：type 枚举强制（第 0 层不可表达未知 type）；speaker/text 缺省空串，
    非空由 model_validator 以 draft_to_text 口径把关。

    mark/tone 进字段面（T1-R1 回归修复）：mark = 口型注白名单 Literal（含空串），
    拼装层 _render_beat 经 script_dialogue_line 产出心声前缀；tone = 语气注自由
    文本（≤12 字的超长拦截留在拼装层 normalize_dialogue_annotation 既有路径，
    schema 不另立阈值）。两字段缺省空串，既有不带注的整稿用例零改动兼容。
    extra="ignore" 只兜真正的杂散字段。
    """

    model_config = ConfigDict(extra="ignore")

    type: Literal["action", "dialogue"]
    speaker: str = ""
    text: str = ""
    mark: MarkValue = ""
    tone: str = ""


class Scene(BaseModel):
    """场景：name 必填非空、beats 至少一拍（model_validator 把关）。"""

    model_config = ConfigDict(extra="ignore")

    name: str
    beats: List[Beat]


class Hook(BaseModel):
    """章末钩子：question/trigger 至少一个非空（model_validator 把关）。"""

    model_config = ConfigDict(extra="ignore")

    question: str = ""
    trigger: str = ""


class ScriptDraftSchema(BaseModel):
    """剧本整稿 JSON 的生成期约束形态（模型 tool-call arguments 的目标类型）。

    字段级（类型/枚举/缺失）由 Pydantic 拦截；内容级（非空文本）经
    model_validator 复用 draft_to_text._validate_structure 的共同必填校验，
    违规 raise ValueError，错误文案与既有两段式口径一字不差（PydanticAI
    将其转 ModelRetry 回喂模型，重试语义 ≤2 次不变）。
    """

    model_config = ConfigDict(extra="ignore")

    title: str
    scenes: List[Scene]
    hook: Hook

    @model_validator(mode="after")
    def _common_required(self) -> "ScriptDraftSchema":
        errors = draft_to_text._validate_structure(self.model_dump())
        if errors:
            raise ValueError("；".join(errors))
        return self