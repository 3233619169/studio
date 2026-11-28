#!/usr/bin/env python3
"""draft_to_text.py — 模型整稿 JSON → 剧本正文（确定性拼装，零 LLM 依赖）

写剧本整稿（schema_version=2 带台账键）与精修净稿（无 schema_version/台账键）两种
JSON 形态共用同一套共同必填（title / scenes / hook），不校验 schema_version 与台账键。
拼行真源复用 check_script.py：场景行（时间/内外去重）、对白行（口型注白名单归一）
与【动作】/【章末钩子】标记——JSON 只是模型↔后端的传输形态，落盘与返回一律是正文。

纯函数：不读盘、不调模型、不写盘，同输入同输出。
"""

import json
import os
import sys
from typing import List, Tuple

# 同目录构件（check_script.py）的导入保险：脚本模式 sys.path 不含脚本目录时自己补上，
# 与 check_script.py 顶部的做法一致。
from studio_core import check_script # noqa: E402
from studio_core import chapter_budget # noqa: E402  语速真源（下限门文案只转引，不另写系数）

__all__ = ["DraftFormatError", "DraftRenderValidator", "draft_json_to_script_text"]

# 解析失败的固定两段式文案（契约唯一口径）。
_JSON_FAIL_ERRORS = [
    "模型返回的不是合法 JSON，无法拼装剧本正文",
    "请重试；若连续失败请在设置中换用别的文本模型",
]


class DraftFormatError(RuntimeError):
    """整稿 JSON 结构非法。errors 逐条为两段式文案（缺什么 + 改法）。"""

    def __init__(self, errors: List[str]) -> None:
        super().__init__("；".join(str(e) for e in errors))
        self.errors: List[str] = [str(e) for e in errors]


def _load_json_object(raw: str) -> object:
    """剥 ```json 围栏与首尾杂散文本：截取首个 `{` 到末个 `}` 后解析；失败抛 ValueError。"""
    text = str(raw or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    return json.loads(text[start:end + 1])


def _beat_type(beat: dict) -> str:
    return str(beat.get("type") or "").strip().lower()


def _beat_text(beat: dict) -> str:
    return str(beat.get("text") or "").strip()


def _scene_label(scenes: list, si: int) -> str:
    """错误文案里的场景定位：name 缺失时退化为序号。"""
    scene = scenes[si]
    name = scene.get("name") if isinstance(scene, dict) else None
    name = str(name or "").strip()
    return "第 %d 个场景%s" % (si + 1, "（%s）" % name if name else "")


def _validate_structure(data: object) -> List[str]:
    """共同必填校验（兼容整稿/净稿）：空列表 = 通过，否则逐条两段式错误文案。"""
    if not isinstance(data, dict):
        return ["整稿 JSON 的顶层不是对象（{}）"
                "：请把整稿写成 {\"title\": …, \"scenes\": …, \"hook\": …} 的 JSON 对象"]
    errors: List[str] = []

    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append("整稿 JSON 缺少 title（本章标题）：请在顶层补上非空字符串 title")

    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append("整稿 JSON 缺少 scenes（场次列表）或 scenes 为空"
                      "：请至少给出一个场景，每个场景含非空 name 与非空 beats")
        scenes = []
    for si, scene in enumerate(scenes):
        label = _scene_label(scenes, si)
        if not isinstance(scene, dict):
            errors.append("%s不是对象（{}）：请把每个场景写成 {\"name\": …, \"beats\": […]}" % label)
            continue
        name = scene.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append("%s缺少 name（场景名）：请给该场景补上非空字符串 name" % label)
        beats = scene.get("beats")
        if not isinstance(beats, list) or not beats:
            errors.append("%s缺少 beats（逐拍列表）或 beats 为空"
                          "：请给该场景补上至少一拍，每拍 type 为 action 或 dialogue" % label)
            continue
        for bi, beat in enumerate(beats):
            where = "%s第 %d 拍" % (label, bi + 1)
            if not isinstance(beat, dict):
                errors.append("%s不是对象（{}）：请把每一拍写成 {\"type\": \"action\"|\"dialogue\", …}" % where)
                continue
            btype = _beat_type(beat)
            text = _beat_text(beat)
            if btype == "dialogue":
                if not str(beat.get("speaker") or "").strip():
                    errors.append("%s是对白（dialogue）但缺少 speaker（说话人）：请补上角色名" % where)
                if not text:
                    errors.append("%s是对白（dialogue）但缺少 text（台词内容）：请补上台词" % where)
            elif btype == "action":
                if not text:
                    errors.append("%s是动作（action）但缺少 text（动作描述）：请补上动作内容" % where)
            # 未知 type 不在结构校验层拦：由拼装层跳过并计 warning（防御规则）。

    hook = data.get("hook")
    if not isinstance(hook, dict):
        errors.append("整稿 JSON 缺少 hook（章末钩子）或 hook 不是对象"
                      "：请补上 {\"question\": …, \"trigger\": …}，两者至少一个非空")
    else:
        question = str(hook.get("question") or "").strip()
        trigger = str(hook.get("trigger") or "").strip()
        if not question and not trigger:
            errors.append("hook 的 question（留给观众的悬念）与 trigger（下一章触发点）都为空"
                          "：请至少把其中一个写成非空字符串")
    return errors


def _render_beat(beat: object, label: str, bi: int) -> Tuple[str, str]:
    """→ (正文行, warning)。行空 = 该拍被防御跳过，warning 说明原因。"""
    if not isinstance(beat, dict):
        return "", "%s第 %d 拍不是对象（{}），已跳过" % (label, bi + 1)
    where = "%s第 %d 拍" % (label, bi + 1)
    btype = _beat_type(beat)
    text = _beat_text(beat)
    if btype == "action":
        if not text:  # 结构校验已拦；到这里仍遇到则按防御跳过
            return "", "%s是动作（action）但没有 text，已跳过" % where
        return check_script.ACTION_MARK + text, ""
    if btype == "dialogue":
        speaker = str(beat.get("speaker") or "").strip()
        if not speaker or not text:  # 校验已拦的防御兜底
            return "", "%s是对白（dialogue）但缺 speaker 或 text，已跳过" % where
        try:
            return check_script.script_dialogue_line(
                speaker, text,
                str(beat.get("mark") or "").strip(),
                str(beat.get("tone") or "").strip(),
            ), ""
        except ValueError as exc:
            # 口型注白名单冲突等拼行门既有错误：不判死整稿，跳过该拍并留痕。
            return "", "%s台词行拼装被拒（%s），已跳过" % (where, exc)
    return "", "%s type=%r 不是 action/dialogue，已跳过" % (where, beat.get("type"))


def _assemble(data: dict, ep: int) -> Tuple[str, List[str]]:
    """校验通过后的确定性拼装：标题 / 场景块 / 章末钩子，块间空行分隔。

    标题行与 `check_script.script_chapter_text` / `drama_format.CH_RE` 严格同口径
    （「## 第 N 章 · 标题」）；钩子标记直接取 check_script.HOOK_MARK（【章末钩子】）——
    落盘稿必须能被剧本门 parse_chapters 解析回章条目。ep 参数名保留：T5 以
    `DraftRenderValidator(ep=…)` keyword 调用（契约冻结的公共面，值语义即章号）。
    """
    warnings: List[str] = []
    blocks = ["## 第 %d 章 · %s" % (ep, str(data["title"]).strip())]
    for si, scene in enumerate(data["scenes"]):
        label = _scene_label(data["scenes"], si)
        lines = [check_script.script_scene_line(str(scene["name"]).strip())]
        for bi, beat in enumerate(scene["beats"]):
            line, warning = _render_beat(beat, label, bi)
            if warning:
                warnings.append(warning)
            if line:
                lines.append(line)
        blocks.append("\n".join(lines))
    hook = data["hook"]
    hook_text = (str(hook.get("question") or "").strip()
                 or str(hook.get("trigger") or "").strip())
    blocks.append(check_script.HOOK_MARK + hook_text)
    return "\n\n".join(blocks), warnings


def draft_json_to_script_text(raw: str, ep: int) -> Tuple[str, List[str]]:
    """整稿 JSON 文本 → (剧本正文, warnings)。结构非法抛 DraftFormatError。

    独立入口（不依赖 validator）：解析（剥围栏）→ 共同必填校验 → 拼装。
    warnings 是防御跳过的提示性信息，不影响通过与否。
    """
    try:
        data = _load_json_object(raw)
    except ValueError:
        raise DraftFormatError(list(_JSON_FAIL_ERRORS)) from None
    errors = _validate_structure(data)
    if errors:
        raise DraftFormatError(errors)
    text, warnings = _assemble(data, ep)
    if not text.strip():
        raise DraftFormatError(["拼装后的剧本正文为空"
                                "：请检查 scenes[].beats 是否给出了 action/dialogue 内容"])
    return text, warnings


class DraftRenderValidator:
    """挂 structured_llm.build_text_agent(validate_fn=…) 的 output_validator。

    校验通过时把拼好的正文暂存进 rendered（每轮覆盖；失败/未调用为 ""），
    失败时 errors 回喂 PydanticAI 触发 ModelRetry（agent 内建重试 ≤2 次），
    last_errors 供失败路径取末条摘要。纯内存，无任何落盘副作用。

    字数下限门（C-FLOOR@1）：min_chars > 0 时启用——拼装成功后正文 strip 长度
    低于阈值判本次校验失败，errors 带固定文案回喂重试（ModelRetry ≤2 次），
    重试耗尽由运行原语转显式失败、不落盘；min_chars == 0（缺省）不加门，
    行为与无门完全一致。阈值由调用方用 ``chapter_budget.script_body_floor``
    （秒×5.6÷2 与原文÷2 取大）派生后传入，本类保持纯函数语义。
    """

    # 下限门回喂文案（契约唯一口径，勿改字面）。只说清「差多少、按什么折算」：
    # ⛔ 不许再写「思考挤占输出预算」——script_max_tokens 不设上限时思考不会挤占
    # 输出，这句话会把人引去调低思考档位，而真正该做的是补写原文覆盖的段落。
    _FLOOR_MESSAGE = (
        "剧本正文 {actual} 字低于下限 {min_chars} 字（{basis}），"
        "请按原文逐段覆盖重写，不要注水"
    )

    def __init__(self, ep: int, min_chars: int = 0, target_seconds: float = 0.0) -> None:
        self._ep = int(ep)
        self._min_chars = max(int(min_chars), 0)
        self._target_seconds = max(float(target_seconds or 0.0), 0.0)
        self._rendered = ""
        self._last_errors: List[str] = []

    @property
    def rendered(self) -> str:
        return self._rendered

    @property
    def last_errors(self) -> List[str]:
        return self._last_errors

    def __call__(self, raw: str) -> Tuple[bool, List[str]]:
        try:
            text, _warnings = draft_json_to_script_text(raw, self._ep)
        except DraftFormatError as exc:
            self._rendered = ""
            self._last_errors = list(exc.errors)
            return False, self._last_errors
        if self._min_chars > 0:
            actual = len(text.strip())
            if actual < self._min_chars:
                self._rendered = ""
                basis = (
                    "按本章 %.0f 秒 × %g 字/秒折算"
                    % (self._target_seconds, chapter_budget.SPEECH_RATE)
                    if self._target_seconds > 0
                    else "正文内容不足"
                )
                self._last_errors = [
                    self._FLOOR_MESSAGE.format(
                        actual=actual, min_chars=self._min_chars, basis=basis)
                ]
                return False, self._last_errors
        self._rendered = text
        return True, []