# -*- coding: utf-8 -*-
"""资产提示词克隆根因回归（C-ASSET-STUB@1 + C-ASSET-CTX@1）。

旧链路的克隆机制：`build_assets._stub_char` 硬编码通用外观 10 项与 K01/P01 原文依据 →
`asset_prompt._render_character` 把占位/硬编码外观当「已定稿」逐字照抄 →
`_batch_user_prompt` 把同一套 stub 外观喂给每条资产且无原文上下文 →
每个角色都长同一张脸（projects/2 的叶飞/张超即此形态）。

本文件锁死根治后的四个不变量：
1. stub 占位化：外观是待填槽，不是定稿；原文依据不再引用画风卡编号；
2. 占位块只是填槽输入：结构门（`check_project`）不因占位外观新增 FAIL；
3. 填槽 user prompt 不再携带共享「已定稿外观」，并给出三路上下文
   （角色依据 / 兄弟特征禁重复 / 独有外观推导指令）；
4. 克隆输出仍被 A9 唯一性门拦截，互异输出通过——门在根治后无遮蔽。

全程使用假的 call_model：零网络、零真实模型调用、零费用，只碰临时目录。
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import asset_prompt  # noqa: E402
from studio_core import build_assets  # noqa: E402
from studio_core import check_assets_lock  # noqa: E402

# 三路上下文引导下的互异推导样例（叶飞 / 张超，外观 10 项与标志性特征互异）
YE_FEI_APPEARANCE = [
    "① 脸型骨相：窄长清瘦脸，下颌线锋利",
    "② 眉形：笔直利落剑眉",
    "③ 眼型眼窝：细长深邃丹凤眼，眼窝微陷",
    "④ 瞳色反光：深黑瞳仁带寒芒",
    "⑤ 鼻梁山根：挺拔直鼻，山根高直",
    "⑥ 唇形唇色：薄唇紧抿",
    "⑦ 下颌线：清晰如削，不圆钝",
    "⑧ 耳廓：小巧贴颅",
    "⑨ 标志性特征：左眉尾一道两厘米浅白旧疤",
    "⑩ 面部肌肉与肤色：苍白冷冽，带常年苦修坚毅感",
]
ZHANG_CHAO_APPEARANCE = [
    "① 脸型骨相：方正粗犷国字脸，下颌骨宽大",
    "② 眉形：粗平浓眉，眉尾略向下压",
    "③ 眼型眼窝：重眼睑细眼，眼角微耷",
    "④ 瞳色反光：浓墨黑瞳，缺乏反光",
    "⑤ 鼻梁山根：阔鼻扁平，鼻翼稍宽",
    "⑥ 唇形唇色：厚唇微撇，挂着轻蔑冷笑",
    "⑦ 下颌线：宽阔刚硬，线条粗重",
    "⑧ 耳廓：中等略张",
    "⑨ 标志性特征：左脸颊一道三厘米旧疤",
    "⑩ 面部肌肉与肤色：粗糙麦色皮肤，横肉微显",
]
CLONE_APPEARANCE = YE_FEI_APPEARANCE        # 克隆场景：两角色共用同一套外观

YE_FEI_LOCK = (
    "Ye Fei: a 17-year-old Chinese boy, long thin face with a sharp jawline, straight brows, "
    "narrow phoenix eyes, deep black irises, straight nose, thin pale lips, close-set ears, "
    "a pale scar at the end of his left brow, cool pale skin; grey cotton short robe, "
    "hemp cloth, outer robe over inner garment with a rope sash, a dark pattern at the cuffs, "
    "wrist wraps as ornaments, heavily frayed bindings.")
ZHANG_CHAO_LOCK = (
    "Zhang Chao: a 19-year-old Chinese man, square hard face with a heavy jaw, thick flat brows, "
    "drooping narrow eyes, dull black pupils, wide flat nose, thick sneering lips, wide ears, "
    "an old scar on his left cheek, rough tan skin; grey cotton work robe, leather weave, "
    "cross-collar inner layer with a wide belt and a brass buckle, collar piping motif, "
    "sturdy boots, neatly worn edges.")

YE_FEI_COSTUME = [
    "① 主色：粗布烟灰及膝短袍", "② 材质：粗麻棉布",
    "③ 层次：短打外袍/深色衬裤/麻绳束腰", "④ 纹样：无纹样素面多处磨损",
    "⑤ 配饰：小臂护腕绑带", "⑥ 磨损：袖口磨破、绷带渗血",
]
ZHANG_CHAO_COSTUME = [
    "① 主色：整洁烟灰杂役外袍", "② 材质：棉麻布料",
    "③ 层次：及膝短袍/交领里衣/宽腰带", "④ 纹样：领缘双道压线",
    "⑤ 配饰：深色宽腰带粗布短靴", "⑥ 磨损：整洁少褶皱",
]


def _jsonl(rows):
    return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"


class _FakeModel:
    """按批返回固定 JSONL（与 test_asset_prompt 同形的最小桩）。"""

    def __init__(self, payloads):
        self.payloads = payloads
        self.calls = []

    def __call__(self, batch_info, messages):
        self.calls.append({"batch": batch_info.get("batch"), "messages": messages})
        return self.payloads.get(batch_info.get("batch"), "")


def _write_two_placeholder_chars(project):
    """registry v2 seed：两个空 prompt_locks 的占位角色（render 出 `{{TODO_}}`）。"""
    from studio_core import asset_codes, asset_store

    os.makedirs(os.path.join(project, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(project)
    ops = []
    for code, name in (("CHR-001", "叶飞"), ("CHR-002", "张超")):
        eid = asset_codes.entity_id_for(code)
        ops.append({"op": "add_identity", "entity_id": eid, "base_code": code,
                    "kind": "character", "canonical_name": name})
        ops.append({"op": "add_look", "entity_id": eid, "variant_type": "base",
                    "label": "常服", "from": {"chapter": 1, "segment": 1},
                    "design_text": ""})
    asset_store.mutate_batch(project, expected_revision=0, ops=ops)


def _two_char_data():
    return {"items": [
        {"code": "CHR-001", "kind": "character", "name": "叶飞",
         "first_chapter": 1, "chapters": [1], "purpose": "主角"},
        {"code": "CHR-002", "kind": "character", "name": "张超",
         "first_chapter": 1, "chapters": [1], "purpose": "反派"},
    ]}


def _row(code, age, appearance, lock, costume, short_lock, voice):
    return {
        "code": code, "kind": "character",
        "appearance": appearance,
        "costume": costume,
        "height_cm": 175, "head_ratio": 7.5, "age": age,
        "appearance_lock": lock,
        "short_lock": short_lock,
        "voice": voice,
    }


def _fill_two_chars(project, rows):
    """两个占位角色块 + 两行模型输出 → 填槽写回；断言全部成功。"""
    _write_two_placeholder_chars(project)
    counts, notes = asset_prompt.fill_prompts(
        project, 1, _two_char_data(),
        _FakeModel({"character": _jsonl(rows)}))
    assert counts == {"ok": 2, "failed": 0}, notes


def _fail_issues(issues, gate=None):
    return [issue for issue in issues
            if issue[1] == "FAIL" and (gate is None or issue[0] == gate)]


# ---------------------------------------------------------------------------
# 1. stub 占位化（C-ASSET-STUB@1）
# ---------------------------------------------------------------------------

def test_stub_char_appearance_is_placeholder_not_finalized():
    """外观是待填槽；「通用脸」与画风卡编号不再出现在骨架里。"""
    stub = build_assets._stub_char("CHR-001", "叶飞")
    assert "待填槽：无原文，由填槽模型按角色身份推导" in stub, stub
    assert "标准鹅蛋脸" not in stub and "利落剑眉" not in stub, stub
    assert "K01" not in stub and "P01" not in stub, "原文依据不得硬编码画风卡编号"
    assert "按角色身份/年龄/剧本行为推导" in stub, stub
    assert check_assets_lock.is_placeholder_block("叶飞", stub)


def test_placeholder_blocks_pass_structure_gate(tmp_path):
    """占位块只是填槽输入：check_project 不因占位外观新增 FAIL。"""
    project = str(tmp_path / "drama")
    os.makedirs(os.path.join(project, "assets"))
    _write_two_placeholder_chars(project)
    issues, _err = check_assets_lock.check_project(project)
    assert not _fail_issues(issues), issues


# ---------------------------------------------------------------------------
# 2. 填槽三路上下文（C-ASSET-CTX@1）
# ---------------------------------------------------------------------------

def test_user_prompt_carries_no_shared_finalized_face(tmp_path):
    """根治点③：user prompt 不再携带共享「已定稿外观」，每条占位资产收到推导指令。"""
    project = str(tmp_path / "drama")
    os.makedirs(os.path.join(project, "assets"))
    _write_two_placeholder_chars(project)
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "叶飞"},
         {"code": "CHR-002", "kind": "character", "name": "张超"}],
        _two_char_data())[1]["content"]
    assert "已定稿外观 10 项" not in user, user
    assert user.count("外观 10 项尚无定稿") == 2, user
    assert "无原文描写" in user and "按角色身份/年龄/剧本行为推导" in user, user
    for glued in ("。，", "，。", "。。", "，，"):
        assert glued not in user, glued


def test_user_prompt_lists_sibling_signature_features(tmp_path):
    """根治点②：兄弟角色已占用特征清单 + 禁重复指令（有特征可对照时出现）。"""
    project = str(tmp_path / "drama")
    _write_two_placeholder_chars(project)
    from studio_core import asset_store

    reg = asset_store.load_registry(project, strict=True)
    asset_store.mutate_batch(
        project,
        expected_revision=reg.revision,
        ops=[{
            "op": "update_identity",
            "entity_id": "ENT-CHR-002",
            "patch": {"prompt_locks": {"face": "\n".join(ZHANG_CHAO_APPEARANCE)}},
        }],
    )
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "叶飞"}],
        _two_char_data())[1]["content"]
    assert "② 兄弟角色已占用特征" in user, user
    assert "标志性特征必须因人而异" in user, user
    assert "禁用与任何兄弟角色相同的表述" in user, user
    assert "左脸颊一道三厘米旧疤" in user, user
    assert "张超" in user, "特征清单要点名归属"


# ---------------------------------------------------------------------------
# 3. A9 唯一性门与根治链路（R4/R5 的门基座）
# ---------------------------------------------------------------------------

def test_cloned_output_still_fails_a9_gate(tmp_path):
    """即使模型输出逐字相同的 appearance，A9 门也必须拦截（根治不遮蔽门）。"""
    project = str(tmp_path / "clone")
    same_row = dict(_row("CHR-001", 17, CLONE_APPEARANCE, YE_FEI_LOCK, YE_FEI_COSTUME,
                         "Ye Fei: low tied hair; sharp thin face; grey cotton robe.",
                         "Voice: low and strained; speaks at a clipped pace; cold defiance."))
    rows = [same_row, dict(same_row, code="CHR-002")]
    _fill_two_chars(project, rows)
    issues, _err = check_assets_lock.check_project(project)
    assert any(issue[0] == "A9" and issue[1] == "FAIL" for issue in issues), issues


def test_distinct_output_passes_a9_gate(tmp_path):
    """正常路径：三路上下文引导的互异推导 → A9 门通过、无 FAIL。"""
    project = str(tmp_path / "distinct")
    rows = [
        _row("CHR-001", 17, YE_FEI_APPEARANCE, YE_FEI_LOCK, YE_FEI_COSTUME,
             "Ye Fei: low tied hair; sharp thin face; grey cotton robe.",
             "Voice: low and strained; speaks at a clipped pace; cold defiance."),
        _row("CHR-002", 19, ZHANG_CHAO_APPEARANCE, ZHANG_CHAO_LOCK, ZHANG_CHAO_COSTUME,
             "Zhang Chao: cropped hair; square face; grey work robe.",
             "Voice: rough and loud; speaks at a brisk pace; sneering menace."),
    ]
    _fill_two_chars(project, rows)
    issues, _err = check_assets_lock.check_project(project)
    assert not any(issue[0] == "A9" for issue in issues), issues
    assert not _fail_issues(issues), issues

# ---------------------------------------------------------------------------
# 提示词生成规则优化（T7 Part F2 画风瘦身 / F3 主体前置 / F4 负向清单）
# ---------------------------------------------------------------------------

def test_stub_char_style_is_one_line_reference():
    """F2：四格板/母图正文画风压缩为一行引用口径，完整画风留在 03-画风锁.md 唯一真源。"""
    stub = build_assets._stub_char("CHR-001", "叶飞")
    assert stub.count("画风：同 `03-画风锁.md`「资产图画风句」") == 2, \
        "四格板与母图各引用一次画风锁"
    assert "唯一真源" in stub and "勿在本块复制长文" in stub, stub
    # 200+ 字长画风不再整段复制进角色块
    assert "PBR" not in stub and "次表面散射" not in stub and "雕刻感" not in stub, stub
    assert "国漫半写实渲染，非照片" not in stub, "旧骨架画风长句已瘦身"


def test_stub_char_subject_first_order():
    """F3：句序主体前置——四格板/母图正文以「角色名+身份」开头。"""
    stub = build_assets._stub_char("CHR-001", "叶飞")
    plate_body = stub.split("### 四格板提示词")[1].split("```text")[1].strip()
    master_body = stub.split("### 母图提示词")[1].split("```text")[1].strip()
    plate_body = plate_body.split("}}", 1)[1].strip() if plate_body.startswith("{{TODO_") else plate_body
    master_body = master_body.split("}}", 1)[1].strip() if master_body.startswith("{{TODO_") else master_body
    assert plate_body.startswith("叶飞，身份/年龄按"), plate_body
    assert master_body.startswith("叶飞，身份/年龄按"), master_body
    # 发型 → 识别特征 → 服装 的顺序在画风引用行之前（画风收尾）
    for body in (plate_body, master_body):
        style_pos = body.find("画风：同")
        assert 0 < body.find("发型") < style_pos, body
        assert 0 < body.find("外观") < style_pos, body
        assert 0 < body.find("服装") < style_pos, body


def test_stub_char_negative_tail():
    """F4：四格板与母图尾部带题材派生负向清单（通用 + 玄幻/古风特例）。"""
    stub = build_assets._stub_char("CHR-001", "叶飞")
    plate = stub.split("### 四格板提示词")[1].split("### 母图提示词")[0]
    master = stub.split("### 母图提示词")[1]
    for part_name, part in (("四格板", plate), ("母图", master)):
        assert "负向：无多余人物、无画面文字" in part, part_name
        assert "禁现代短发与现代便服" in part, part_name
        assert "现代题材禁古装形制" in part, part_name


def test_stub_char_still_placeholder_and_gate_clean(tmp_path):
    """骨架改形后仍是占位块：appearance 待填槽保留，结构门不新增 FAIL。"""
    stub = build_assets._stub_char("CHR-001", "叶飞")
    assert "待填槽：无原文，由填槽模型按角色身份推导" in stub, stub
    assert "按角色身份/年龄/剧本行为推导" in stub, stub
    assert check_assets_lock.is_placeholder_block("叶飞", stub)
    project = str(tmp_path / "gate")
    os.makedirs(os.path.join(project, "assets"))
    with open(os.path.join(project, "assets", "人物提示词.md"), "w",
              encoding="utf-8", newline="\n") as handle:
        handle.write("# 人物提示词\n"
                     + build_assets._stub_char("CHR-001", "叶飞", pending=True)
                     + build_assets._stub_char("CHR-002", "张超", pending=True))
    issues, _err = check_assets_lock.check_project(project)
    assert not _fail_issues(issues), issues


# ---------------------------------------------------------------------------
# 题材设计语言（T7 Part F1：玄幻/古风男性默认长发）
# ---------------------------------------------------------------------------

def test_user_prompt_carries_genre_default(tmp_path):
    """F1：题材默认进三路上下文——无原文描写时按画风锁题材推导发型与服装形制。"""
    project = str(tmp_path / "genre")
    os.makedirs(os.path.join(project, "assets"))
    _write_two_placeholder_chars(project)
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n```\n国风玄幻游戏美术，纯白无缝背景。\n```\n")
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "叶飞"},
         {"code": "CHR-002", "kind": "character", "name": "张超"}],
        _two_char_data())[1]["content"]
    assert "题材默认（国风玄幻）" in user, user
    assert "男性角色默认长发" in user, user
    assert "短发仅限现代题材或原文写明" in user, user
    assert "禁现代便服" in user, user