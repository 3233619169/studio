# -*- coding: utf-8 -*-
"""资产提示词状态由 Registry v2 + asset_render 派生，不读提示词 MD。"""

from __future__ import annotations

import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from studio_core import asset_prompt, asset_render, asset_store


def _seed(project: str, rows) -> None:
    ops = []
    for code, kind, name, locks in rows:
        eid = "ENT-" + code
        ops.append({
            "op": "add_identity",
            "entity_id": eid,
            "base_code": code,
            "kind": kind,
            "canonical_name": name,
            "prompt_locks": locks,
        })
        ops.append({
            "op": "add_look",
            "entity_id": eid,
            "variant_type": "base",
            "label": "默认",
            "from": {"chapter": 1},
            "design_text": name,
        })
    asset_store.mutate_batch(project, expected_revision=0, ops=ops)


def _update_locks(project: str, code: str, locks: dict) -> None:
    reg = asset_store.load_registry(project, strict=True)
    asset_store.mutate_batch(
        project,
        expected_revision=reg.revision,
        ops=[{"op": "update_identity", "entity_id": "ENT-" + code, "patch": {"prompt_locks": locks}}],
    )


READY_LOCKS = {
    "face": "① 脸型骨相：瓜子脸\n② 眉形：细长眉\n③ 眼型眼窝：杏眼\n④ 瞳色反光：深黑\n"
            "⑤ 鼻梁山根：挺直\n⑥ 唇形唇色：薄唇\n⑦ 下颌线：清晰\n⑧ 耳廓：贴颅\n"
            "⑨ 标志性特征：左眉尾一颗小痣\n⑩ 面部肌肉与肤色：冷白",
    "hair": "黑色长发及腰，低盘发",
    "body": "175cm，修长",
    "outfit_form": "月白棉麻外袍，袖口暗纹",
    "outfit_detail": "Ye Fei: 26-year-old Chinese man, oval face, thin brows, moon-white robe.",
    "silhouette": "Ye Fei: low black bun; oval face; moon-white robe.",
    "voice": "Voice: low and dry; measured pace.",
    "fact_status": "confirmed",
}


def test_prompt_state_is_pending_until_registry_is_filled(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", {})])

    pending = asset_prompt.prompt_state(project, "CHR-001", "叶飞", "character")
    assert pending["state"] == "pending"

    _update_locks(project, "CHR-001", READY_LOCKS)
    ready = asset_prompt.prompt_state(project, "CHR-001", "叶飞", "character")
    assert ready["state"] == "ready"
    assert ready["master_prompt"]


def test_prompt_state_missing_identity_is_not_a_prompt(tmp_path):
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", READY_LOCKS)])

    state = asset_prompt.prompt_state(project, "CHR-002", "张超", "character")
    assert state["state"] == "missing"
    assert state["master_prompt"] == ""


def test_prompt_state_strips_markdown_code_fence(tmp_path):
    """API 返回的母图正文不能带 ```text 围栏；registry 渲染块仍保留围栏。"""
    project = str(tmp_path / "drama")
    char_locks = dict(READY_LOCKS)
    char_locks["outfit_form"] = "```text\n月白棉麻外袍，袖口暗纹\n```"
    _seed(project, [
        ("CHR-001", "character", "叶飞", char_locks),
        ("SCN-001", "scene", "紫竹林",
         {"outfit_form": "16:9 电影感场景母版", "fact_status": "confirmed"}),
        ("PRP-001", "prop", "断剑",
         {"outfit_form": "1:1 纯白背景单色道具", "fact_status": "confirmed"}),
    ])

    cases = [
        ("character", "CHR-001", "叶飞", "月白棉麻外袍，袖口暗纹"),
        ("scene", "SCN-001", "紫竹林", "16:9 电影感场景母版"),
        ("prop", "PRP-001", "断剑", "1:1 纯白背景单色道具"),
    ]
    for kind, code, name, body in cases:
        state = asset_prompt.prompt_state(project, code, name, kind)
        assert state["state"] == "ready"
        assert state["master_prompt"] == body
        assert "```" not in state["master_prompt"]


def test_prompt_state_never_uses_english_appearance_lock_as_master(tmp_path):
    """英文外观锁只喂 H3，不能冒充资产图母图提示词。"""
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", dict(READY_LOCKS))])

    state = asset_prompt.prompt_state(project, "CHR-001", "叶飞", "character")
    assert state["state"] == "ready"
    assert state["master_prompt"] == "月白棉麻外袍，袖口暗纹"
    assert "Ye Fei" not in state["master_prompt"]


def test_asset_style_reference_prefers_chinese_asset_sentence(tmp_path):
    """资产生图只取中文「资产图画风句」，不得回退英文 STYLE 块。"""
    project = str(tmp_path / "drama")
    os.makedirs(project, exist_ok=True)
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8") as fh:
        fh.write(
            "# 画风锁\n\n## 资产图画风句\n\n```\n"
            "国风玄幻游戏美术，深景深，明亮均匀曝光，纯白背景。\n"
            "```\n\n## STYLE 块\n\n```\n"
            "Stylized next-gen game CG, shallow depth of field, low-angle.\n"
            "```\n"
        )

    style = asset_prompt.asset_style_reference(project)
    assert style.startswith("国风玄幻游戏美术")
    assert "Stylized" not in style

    data = {"items": [{"code": "SCN-001", "name": "紫竹林", "kind": "scene", "chapters": [1]}]}
    user_prompt = asset_prompt._batch_user_prompt(
        project, 1, "scene_prop",
        [{"code": "SCN-001", "kind": "scene", "name": "紫竹林"}], data)
    assert "Stylized" not in user_prompt
    assert "国风玄幻游戏美术" in user_prompt


def test_strip_leading_english_style_keeps_chinese_prompt():
    assert asset_prompt.strip_leading_english_style(
        "Stylized next-gen game CG, muted grey-blue. 次世代国风玄幻游戏场景渲染，PBR 材质。"
    ) == "次世代国风玄幻游戏场景渲染，PBR 材质。"
    assert asset_prompt.strip_leading_english_style(
        "Stylized next-gen game CG, muted grey-blue. 1:1 纯白背景单件道具，无文字。"
    ) == "1:1 纯白背景单件道具，无文字。"
    assert asset_prompt.strip_leading_english_style("PBR 材质；紫竹林。") == "PBR 材质；紫竹林。"
    assert asset_prompt.strip_leading_english_style("16:9 横构图，深景深。") == "16:9 横构图，深景深。"


def test_fill_prompts_writes_registry_and_marks_ready(tmp_path):
    """提取后的提示词补全必须写回 registry prompt_locks，而不是 MD 文件。"""
    project = str(tmp_path / "drama")
    _seed(project, [("CHR-001", "character", "叶飞", {})])
    data = {
        "items": [{
            "code": "CHR-001", "name": "叶飞", "kind": "character",
            "chapters": [1], "first_chapter": 1, "role": "主角",
        }]
    }
    row = {
        "code": "CHR-001",
        "kind": "character",
        "appearance": [
            "① 脸型骨相：瓜子脸，下颌线清晰",
            "② 眉形：细长眉",
            "③ 眼型眼窝：杏眼，眼窝浅",
            "④ 瞳色反光：深黑，微反光",
            "⑤ 鼻梁山根：挺直",
            "⑥ 唇形唇色：薄唇，唇色偏淡",
            "⑦ 下颌线：清晰",
            "⑧ 耳廓：贴颅",
            "⑨ 标志性特征：左眉尾一颗小痣",
            "⑩ 面部肌肉与肤色：冷白，肌肉线条干净",
        ],
        "costume": [
            "① 主色：月白", "② 材质：棉麻", "③ 层次：外袍/里衣/腰带",
            "④ 纹样：袖口暗纹", "⑤ 配饰：木簪", "⑥ 磨损：袖口起毛",
        ],
        "height_cm": 175,
        "head_ratio": 7,
        "age": 26,
        "appearance_lock": (
            "Ye Fei: a 26-year-old Chinese man, oval face with a defined jawline, "
            "thin brows, almond eyes, deep black irises, straight nose, thin pale lips, "
            "close-set ears, a small mole at the end of his left brow, cool pale skin; "
            "moon-white cross-collar long robe, cotton-linen, outer robe over inner "
            "garment with a waist sash, dark embroidered cuffs, wooden hairpin, "
            "slightly frayed cuffs."
        ),
        "short_lock": "Ye Fei: low black bun; oval face; moon-white cross-collar robe.",
        "voice": "Voice: low and dry; speaks at a measured pace; blunt.",
    }
    raw = json.dumps(row, ensure_ascii=False)

    def fake_model(_info, _messages):
        return raw

    counts, notes = asset_prompt.fill_prompts(project, 1, data, fake_model)
    assert counts["ok"] == 1, notes
    state = asset_prompt.prompt_state(project, "CHR-001", "叶飞", "character")
    assert state["state"] == "ready"
    reg = asset_store.load_registry(project, strict=True)
    rendered = asset_render.render_asset_block(project, reg.identities["ENT-CHR-001"], registry=reg)
    assert "{{TODO_" not in rendered
    assert "左眉尾一颗小痣" in rendered
    assert not os.path.isfile(os.path.join(project, "assets", "人物提示词.md"))


def test_fill_prompts_writes_scene_block_with_structured_fields(tmp_path):
    """场景提取后的提示词补全写入原文依据、母版五件事表格、深景深无人母图与空间句。"""
    project = str(tmp_path / "drama_scene")
    _seed(project, [("SCN-001", "scene", "紫竹林", {})])
    data = {
        "items": [{
            "code": "SCN-001", "name": "紫竹林", "kind": "scene",
            "chapters": [1], "first_chapter": 1, "purpose": "练剑主场景",
        }]
    }
    row = {
        "code": "SCN-001",
        "kind": "scene",
        "source_basis": "第 1 章「浓雾弥漫的紫竹林」；方位、地面、固定物件为剧情调度定死。",
        "coordinate": "东西向竹坡，西侧上坡，东侧下坡；窄径自南向北",
        "scale": "竹高 8~12 米，人在林中占画面 1/5",
        "ground": "湿青苔与落叶铺底，踩出的一米宽石板窄径",
        "air": "贴地薄雾 1.5 米以下，逆光可见晨曦光柱",
        "fixed_objects": "径边青石（东侧径边）/ 枯倒断竹（中段北侧）/ 西坡歪颈老竹（西坡顶）",
        "master_prompt": (
            "Stylized next-gen game CG, muted grey-blue and ink-black base, shallow depth of field. "
            "次世代国风玄幻游戏场景渲染，PBR 材质；紫竹林，清晨，空场，"
            "画面只保留竹坡、窄径与固定陈设；东西向竹坡，西高东低；"
            "窄径宽约 1 米，两侧湿青苔与落叶；径边一块青石、一截枯倒断竹、"
            "西坡一株歪颈老竹，三者相对位置固定；贴地薄雾 1.5 米以下，逆光可见晨曦光柱；"
            "16:9 横构图，深景深，边缘到边缘清晰，明亮均匀曝光；画面绝对无人，不出现任何角色或人体；零文字、零标签、零水印。"
        ),
        "space": (
            "A mist-shrouded purple bamboo grove on a west-to-east slope: dense purple bamboo "
            "rows on both sides, a narrow mossy stone path winding center, a weathered bluestone "
            "at the east edge, a fallen broken bamboo at mid-path, and a crooked old bamboo at the west crest."
        ),
    }
    raw = json.dumps(row, ensure_ascii=False)

    def fake_model(_info, _messages):
        return raw

    counts, notes = asset_prompt.fill_prompts(project, 1, data, fake_model)
    assert counts["ok"] == 1, notes
    state = asset_prompt.prompt_state(project, "SCN-001", "紫竹林", "scene")
    assert state["state"] == "ready"
    assert state["master_prompt"].startswith("次世代国风玄幻游戏场景渲染")
    assert "Stylized" not in state["master_prompt"]
    reg = asset_store.load_registry(project, strict=True)
    rendered = asset_render.render_asset_block(project, reg.identities["ENT-SCN-001"], registry=reg)
    assert "{{TODO_" not in rendered
    assert "原文依据：第 1 章「浓雾弥漫的紫竹林」" in rendered
    assert "### 母版五件事" in rendered
    assert "| 坐标系 | 东西向竹坡" in rendered
    assert "| 固定物件 | 径边青石" in rendered
    assert "深景深，边缘到边缘清晰" in rendered
    assert "画面绝对无人" in rendered
    assert "### H3 空间句" in rendered


def test_prompt_state_prefers_same_kind_over_same_name(tmp_path):
    """同名不同类时，不能用退役/其它类别的身份遮蔽目标提示词。"""
    project = str(tmp_path / "drama_same_name")
    _seed(project, [
        ("CHR-001", "character", "古神塔", {}),
        ("SCN-001", "scene", "古神塔", {"outfit_form": "SCN 母图提示词", "fact_status": "confirmed"}),
    ])
    scene_state = asset_prompt.prompt_state(project, "SCN-001", "古神塔", "scene")
    assert scene_state["state"] == "ready"
    assert scene_state["master_prompt"] == "SCN 母图提示词"
    char_state = asset_prompt.prompt_state(project, "CHR-001", "古神塔", "character")
    assert char_state["state"] == "pending"


def test_render_scene_auto_fixes_shallow_focus_and_missing_no_people():
    """渲染器自动清洗浅景深为深景深，自动补齐无人与无文字声明。"""
    row = {
        "master_prompt": "8k 电影感紫竹林，低角度浅景深，微光浮尘",
        "space": "A purple bamboo grove with a winding path center and stone on the left.",
    }
    rendered, err = asset_prompt._render_scene("SCN-001", "紫竹林", "", row)
    assert not err
    assert "8k" not in rendered
    assert "浅景深" not in rendered
    assert "深景深" in rendered
    assert "画面绝对无人" in rendered
    assert "零文字、零标签、零水印" in rendered
    assert "### 母版五件事" in rendered
    assert "原文依据：" in rendered