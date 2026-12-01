#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scene_layout.py — 场景空间布局的结构化真源与机位几何（纯函数，零 IO）。

为什么要有这一层：
- 提取指令早就要求「spatial_layout 写清方位轴线、入口朝向」，但落盘是自由文本，
  编译层按「含光→空气介质；含、→固定物件」的启发式切分，轴线信息在切分时丢失；
- 反打/俯拍提示词因此只能说「只改变机位」，图像编辑模型最省力的解法是把母版
  水平镜像——这正是反打图镜像的根因；
- 本模块把布局收敛为结构化字段（主视角朝向 / 入口方位 / 固定物件方位），
  并按「相机绕场景中心公转、世界不动」的几何生成机位 delta 句：
  左右互换是相机绕行的结果，不是图像翻转；光源与物件的世界位置保持不变。

对标（AGENTS.md §3）：
- Toonflow `packages/nodes/imageNode/src/imageMultiAngle.ts`（master@2026-11-27）：
  以参考图为坐标基准给出相机位置、显式禁止 mirror / 左右互换；
- fal `Qwen-Image-Edit-2511-Multiple-Angles-LoRA`：azimuth/elevation 离散机位
  （front/back/… × eye-level/high-angle），用 3D 一致数据训练机位控制。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 八方位顺时针序（北=0），与罗盘一致；相机方位角按此序每 45° 一档。
COMPASS_DIRS: Tuple[str, ...] = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")
_DIR_INDEX = {d: i for i, d in enumerate(COMPASS_DIRS)}
# 画面相对方位（母版画面内左右/纵深），与罗盘并列支持；反打时左右互换、前后互换。
_FRAME_POSITIONS = ("画面左侧", "画面右侧", "前景", "中景", "远景", "中央")
_FRAME_SWAP = {"画面左侧": "画面右侧", "画面右侧": "画面左侧", "前景": "远景", "远景": "前景"}

_POSITION_RE = re.compile(
    r"(东北|东南|西北|西南|北|东|南|西)(?:侧|边|面|端|部|方|坡|缘)"
    r"|画面(左|右)侧|(前景|中景|远景|中央)"
)
# 「在/位于/朝 + 方位」前缀形（入口朝南、石狮在东）；与后缀形互为补充。
_POSITION_PREFIX_RE = re.compile(r"(?:位于|在|朝向?|面向)(东北|东南|西北|西南|北|东|南|西)(?![侧边面端部方坡缘])")
_CAMERAFacing_RE = re.compile(
    r"(?:相机|镜头|主视角|机位|视点)(?:位于[^，。；]{0,8})?(?:朝|面向|朝向|对准|看向)(东北|东南|西北|西南|北|东|南|西)"
    r"|自(东北|东南|西北|西南|北|东|南|西)向(?:东北|东南|西北|西南|北|东|南|西)(?:观察|看|拍摄)"
    r"|(?:朝|面向)(东北|东南|西北|西南|北|东|南|西)(?:拍摄|观察|取景)"
)
_ENTRANCE_RE = re.compile(
    r"(?:入口|大门|正门|门楼|塔门|殿门|山门)(?:朝|朝向|面向|位于|在)(东北|东南|西北|西南|北|东|南|西)"
    r"|(东北|东南|西北|西南|北|东|南|西)(?:侧|边|面)?(?:的)?(?:入口|大门|正门|门楼)"
)


def _norm_dir(text: str) -> str:
    t = str(text or "").strip()
    return t if t in _DIR_INDEX else ""


class SceneAnchor(BaseModel):
    """一处固定物件的世界方位（罗盘或母版画面相对方位，二者取一）。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    position: str = ""

    @field_validator("position")
    @classmethod
    def _check_position(cls, v: str) -> str:
        t = str(v or "").strip()
        if not t or t in _DIR_INDEX or t in _FRAME_POSITIONS:
            return t
        raise ValueError(f"非法方位: {v!r}（须为八方位或 画面左侧/画面右侧/前景/中景/远景/中央）")


class SceneLayout(BaseModel):
    """场景空间布局结构化契约：提取、编译、门禁共用同一形状。"""

    model_config = ConfigDict(extra="forbid")

    camera_facing: str = ""
    entrance_direction: str = ""
    layout_text: str = ""
    anchors: List[SceneAnchor] = Field(default_factory=list)

    @field_validator("camera_facing", "entrance_direction")
    @classmethod
    def _check_dir(cls, v: str) -> str:
        t = str(v or "").strip()
        if t and t not in _DIR_INDEX:
            raise ValueError(f"非法罗盘方位: {v!r}")
        return t

    @property
    def complete(self) -> bool:
        """可几何编译的最低配置：主视角朝向 + 至少一处带方位的固定物件。"""
        return bool(self.camera_facing) and any(a.position for a in self.anchors)

    def to_json(self) -> Dict[str, Any]:
        return self.model_dump()


def parse_compass_direction(text: str) -> str:
    """从自由文本里取第一个罗盘方位词（长词优先）；无则空串。"""
    m = re.search(r"东北|东南|西北|西南|北|东|南|西", str(text or ""))
    return m.group(0) if m else ""


def parse_layout_text(text: str) -> SceneLayout:
    """确定性解析既有 spatial_layout/坐标系自由文本；只认明确写出的方位，不猜。"""
    raw = str(text or "").strip()
    layout = SceneLayout(layout_text=raw)
    if not raw:
        return layout
    m = _CAMERAFacing_RE.search(raw)
    if m:
        layout.camera_facing = next((g for g in m.groups() if g), "")
    m = _ENTRANCE_RE.search(raw)
    if m:
        layout.entrance_direction = next((g for g in m.groups() if g), "")
    return layout


def merge_layout(base: Optional[SceneLayout], extra: Optional[SceneLayout]) -> SceneLayout:
    """补空合并：base 已有字段不覆盖；anchors 按归一名去重追加。"""
    out = (base or SceneLayout()).model_copy(deep=True)
    if extra is None:
        return out
    if not out.camera_facing and extra.camera_facing:
        out.camera_facing = extra.camera_facing
    if not out.entrance_direction and extra.entrance_direction:
        out.entrance_direction = extra.entrance_direction
    if not out.layout_text and extra.layout_text:
        out.layout_text = extra.layout_text
    seen = {a.name for a in out.anchors}
    for anchor in extra.anchors:
        if anchor.name not in seen:
            out.anchors.append(anchor.model_copy(deep=True))
            seen.add(anchor.name)
    return out


def layout_from_extraction(entry: Dict[str, Any]) -> SceneLayout:
    """提取候选 → 结构化布局：显式字段优先，spatial_layout 文本只做确定性兜底。"""
    layout = parse_layout_text(str(entry.get("spatial_layout") or ""))
    facing = _norm_dir(entry.get("camera_facing"))
    if facing:
        layout.camera_facing = facing
    entrance = _norm_dir(entry.get("entrance_direction"))
    if entrance:
        layout.entrance_direction = entrance
    anchors: List[SceneAnchor] = []
    for item in entry.get("fixed_objects_hint") or []:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            position = str(item.get("position") or "").strip() or _position_in_text(name)
        else:
            name = str(item or "").strip()
            position = _position_in_text(name)
        if not name:
            continue
        if position and position not in _DIR_INDEX and position not in _FRAME_POSITIONS:
            position = ""
        anchors.append(SceneAnchor(name=name, position=position))
    layout.anchors = anchors
    return layout


def _position_in_text(text: str) -> str:
    """从物件名里提取显式方位（后缀形「东侧」优先，其次前缀形「在东」）。"""
    m = _POSITION_RE.search(text)
    if m:
        if m.group(1):
            return m.group(1)
        if m.group(2):
            return f"画面{m.group(2)}侧"
        return m.group(3)
    m = _POSITION_PREFIX_RE.search(text)
    return m.group(1) if m else ""


def anchors_from_objects_text(objects_text: str) -> List[SceneAnchor]:
    """「西坡歪颈老竹、东侧径边青石」→ 带方位锚点；方位词在物件名内时原位提取。"""
    out: List[SceneAnchor] = []
    for part in re.split(r"[／/、，,]|以及", str(objects_text or "")):
        name = part.strip()
        if not name:
            continue
        out.append(SceneAnchor(name=name, position=_position_in_text(name)))
    return out


def _opposite(direction: str) -> str:
    idx = _DIR_INDEX.get(direction)
    return COMPASS_DIRS[(idx + 4) % 8] if idx is not None else ""


def _rotate(direction: str, steps: int) -> str:
    """罗盘方位顺时针旋转 steps×45°（供未来 45°/90° 机位扩展）。"""
    idx = _DIR_INDEX.get(direction)
    return COMPASS_DIRS[(idx + steps) % 8] if idx is not None else ""


def anchor_screen_side(anchor_position: str, camera_facing: str) -> str:
    """罗盘方位 → 母版画面左右（相机朝北时东在右）；画面相对方位原样返回。"""
    if anchor_position in _FRAME_POSITIONS:
        return anchor_position
    ai, ci = _DIR_INDEX.get(anchor_position), _DIR_INDEX.get(camera_facing)
    if ai is None or ci is None:
        return ""
    delta = (ai - ci) % 8
    if delta in (1, 2, 3):
        return "画面右侧"
    if delta in (5, 6, 7):
        return "画面左侧"
    return "画面中央"  # 0=正前纵深 / 4=正后


def _swap_screen(position: str) -> str:
    if position in _FRAME_SWAP:
        return _FRAME_SWAP[position]
    side = _FRAME_SWAP.get(position, "")
    return side or position


def reverse_delta_sentences(layout: SceneLayout) -> List[str]:
    """180° 反打机位 delta：相机绕场景中心公转半周，世界与光源不动。

    返回可直接拼进提示词的句子列表；布局不完整时返回纯几何约束句（无锚点断言）。
    """
    facing = layout.camera_facing
    if facing:
        new_facing = _opposite(facing)
        head = (
            f"180度反打：相机绕场景中心公转到正对面，站在场景{new_facing}侧朝{facing}观察，"
            f"机位高度与母版一致。"
        )
    else:
        head = "180度反打：相机绕场景中心公转到母版正对面观察，机位高度与母版一致。"
    anchor_bits: List[str] = []
    for anchor in layout.anchors:
        if not anchor.position:
            continue
        if anchor.position in _DIR_INDEX and facing:
            master_side = anchor_screen_side(anchor.position, facing)
            reverse_side = _swap_screen(master_side)
            if master_side and reverse_side and master_side != reverse_side:
                anchor_bits.append(
                    f"{anchor.name}（世界{anchor.position}侧）由母版{master_side}转到{reverse_side}"
                )
        elif anchor.position in _FRAME_POSITIONS:
            swapped = _swap_screen(anchor.position)
            if swapped != anchor.position:
                anchor_bits.append(f"{anchor.name}由母版{anchor.position}转到{swapped}")
    if layout.entrance_direction and facing:
        master_side = anchor_screen_side(layout.entrance_direction, facing)
        if master_side == "画面中央":
            anchor_bits.append("母版正对的入口转为反打远景背景")
    geometry = (
        "左右互换是相机绕行的结果：世界坐标、固定物件与光源位置全部不动，"
        "禁止把母版水平镜像翻转，禁止挪动或增删物件。"
    )
    anchors_sentence = ("反打后画面方位：" + "；".join(anchor_bits) + "。") if anchor_bits else ""
    return [s for s in (head, anchors_sentence, geometry) if s]


def high_angle_delta_sentences(layout: SceneLayout) -> List[str]:
    """高机位俯瞰 delta：只抬相机，方位角不变——与反打是正交的两个自由度。"""
    facing = layout.camera_facing
    head = (
        "高位全景俯瞰：相机抬升至母版视平面约60度上方，镜头向下对准场景中心"
        + (f"，方位角不变（仍朝{facing}观察）" if facing else "，方位角与母版一致")
        + "；只改俯仰角，不是反打。"
    )
    geometry = (
        "地面布局与固定物件平面关系和母版完全一致，画面左右不互换；"
        "禁止镜像翻转，禁止挪动或增删物件。"
    )
    return [head, geometry]