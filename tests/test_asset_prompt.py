# -*- coding: utf-8 -*-
"""资产提示词写回（`C-ASSET-PROMPT@1`）的契约测试。

覆盖施工图 §3.1 T1 的本地验收 6、9~12：
1. 目标筛选：本集出现 + 块仍含 `{{TODO_`；已填好的块不重复生成；
   未在本集出现的资产不生成；资产文件不存在时不创建文件；
2. 两批调用（人物一批、场景与道具一批），某类无目标则跳过，每集提示词调用 ≤2 次；
3. JSONL 逐行解析：截断只丢尾部未完成行，前面的行照常可用；
4. 整块替换后块内不再有 `{{TODO_`，且小节齐全（角色 / 场景 / 道具）；
5. 写回后的资产文件跑 `check_assets_lock.check_project`，FAIL 数不高于基线；
6. 某条资产锁预校验 FAIL → 该块保持占位、note 点名到图号，其它块照常写回。

全程使用假的 call_model：零网络、零真实模型调用、零图片费用，只碰临时目录。
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_prompt  # noqa: E402
import build_assets  # noqa: E402
import check_assets_lock  # noqa: E402


CHAR_APPEARANCE_LOCK = (
    "Lin Wan: a 26-year-old Chinese woman, oval face with a defined jawline, thin brows, "
    "almond eyes, deep black irises, straight nose, thin pale lips, close-set ears, "
    "a small mole at the end of her left brow, cool pale skin; moon-white cross-collar "
    "long dress, cotton-linen, outer robe over inner garment with a waist sash, "
    "dark embroidered cuffs, wooden hairpin, slightly frayed cuffs."
)
CHAR_SHORT_LOCK = "Lin Wan: low black bun; oval face; moon-white cross-collar robe."
CHAR_VOICE = "Voice: low and dry; speaks at a measured pace; blunt."

# 占位块（stub 骨架）填槽时外观 10 项来自模型 appearance 字段（克隆根治，R4）
APPEARANCE_10 = [
    "① 脸型骨相：窄长清瘦脸，下颌线锋利",
    "② 眉形：笔直剑眉",
    "③ 眼型眼窝：细长丹凤眼，眼窝微陷",
    "④ 瞳色反光：深黑瞳仁带寒芒",
    "⑤ 鼻梁山根：挺拔直鼻",
    "⑥ 唇形唇色：薄唇微抿",
    "⑦ 下颌线：清晰如削",
    "⑧ 耳廓：小巧贴颅",
    "⑨ 标志性特征：左眉尾一道两厘米浅白旧疤",
    "⑩ 面部肌肉与肤色：苍白冷冽",
]

SIBLING_APPEARANCE = [
    "① 脸型骨相：方正粗犷国字脸",
    "② 眉形：粗平浓眉",
    "③ 眼型眼窝：重眼睑细眼",
    "④ 瞳色反光：浓墨黑瞳",
    "⑤ 鼻梁山根：阔鼻扁平",
    "⑥ 唇形唇色：厚唇微撇",
    "⑦ 下颌线：宽阔刚硬",
    "⑧ 耳廓：中等略张",
    "⑨ 标志性特征：左脸颊一道三厘米旧疤",
    "⑩ 面部肌肉与肤色：粗糙麦色皮肤",
]


def _character_row(code="CHR-001"):
    return {
        "code": code, "kind": "character",
        "appearance": APPEARANCE_10,
        "costume": ["① 主色：月白", "② 材质：棉麻", "③ 层次：外裙/里衣/腰带",
                    "④ 纹样：袖口暗纹", "⑤ 配饰：木簪", "⑥ 磨损：袖口起毛"],
        "height_cm": 165, "head_ratio": 7, "age": 26,
        "appearance_lock": CHAR_APPEARANCE_LOCK,
        "short_lock": CHAR_SHORT_LOCK,
        "voice": CHAR_VOICE,
    }


def _scene_row(code="SCN-001"):
    # 新形态（R1）：场景行只含 master_prompt + space，无 grid/lock_ref/focal
    return {
        "code": code, "kind": "scene",
        "master_prompt": "16:9 电影感场景母版，平视机位，35mm，冷灰蓝主调，无人无字。",
        "space": "The entrance: steps on the left, glass doors centre, a counter on the right.",
    }


def _prop_row(code="PRP-001"):
    return {
        "code": code, "kind": "prop",
        "material": "牛皮纸，浅棕", "size_ref": "A4 大小", "wear": "折角、边沿起毛",
        "unique": "正面盖红色民政局章",
        "prompt": "1:1 纯白背景单件道具，柔光，无投影。",
        "form": "A worn brown kraft-paper envelope, A4 size, with a red stamp on the front.",
    }


def _jsonl(rows):
    return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"


class _FakeModel:
    """按批返回固定 JSONL；记录每批的 batch 与消息，验证调用次数。"""

    def __init__(self, payloads=None, errors=None):
        self.payloads = payloads or {}
        self.errors = errors or {}
        self.calls = []

    def __call__(self, batch_info, messages):
        self.calls.append({"batch": batch_info.get("batch"),
                           "items": batch_info.get("items"), "messages": messages})
        batch = batch_info.get("batch")
        if batch in self.errors:
            raise self.errors[batch]
        return self.payloads.get(batch, "")


def _write_assets(project, chars="", scenes="", props="", skip=()):
    """写三份资产提示词文件；`skip` 里的文件名不创建。"""
    payloads = {
        "人物提示词.md": chars, "场景提示词.md": scenes, "道具提示词.md": props,
    }
    for filename, text in payloads.items():
        if filename in skip:
            continue
        path = os.path.join(project, "assets", filename)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "drama"
    (root / "assets" / "ref").mkdir(parents=True)
    (root / "model").mkdir()
    return str(root)


def _stub_project(project):
    """用 build_assets 的真实骨架块建三份文件（与生产补块同形，标题带「待填」）。"""
    _write_assets(
        project,
        chars="# 人物提示词\n" + build_assets._stub_char("CHR-001", "林晚", pending=True),
        scenes="# 场景提示词\n" + build_assets._stub_scene("SCN-001", "民政局门口",
                                                         pending=True),
        props="# 道具提示词\n" + build_assets._stub_prop("PRP-001", "牛皮纸袋",
                                                        pending=True),
    )
    return {"items": [
        {"code": "CHR-001", "kind": "character", "name": "林晚",
         "first_ep": 1, "episodes": [1], "purpose": "主角", "description": "清瘦"},
        {"code": "SCN-001", "kind": "scene", "name": "民政局门口",
         "first_ep": 1, "episodes": [1], "purpose": "场景"},
        {"code": "PRP-001", "kind": "prop", "name": "牛皮纸袋",
         "first_ep": 1, "episodes": [1], "purpose": "道具"},
    ]}


def _read(project, filename):
    with open(os.path.join(project, "assets", filename), encoding="utf-8") as handle:
        return handle.read()


# ---------------------------------------------------------------------------
# 1. 目标筛选
# ---------------------------------------------------------------------------

def test_prompt_targets_selects_by_episode_and_todo_mark(project):
    data = _stub_project(project)
    # 第 3 集出现的资产：在本集（第 1 集）不应被选中
    data["items"].append({"code": "CHR-002", "kind": "character", "name": "陆时衍",
                          "first_ep": 3, "episodes": [3]})
    _write_assets(project,
                  chars=("# 人物提示词\n"
                         + build_assets._stub_char("CHR-001", "林晚", pending=True)
                         + build_assets._stub_char("CHR-002", "陆时衍", pending=True)),
                  scenes=build_assets._stub_scene("SCN-001", "民政局门口", pending=True),
                  props=build_assets._stub_prop("PRP-001", "牛皮纸袋", pending=True))

    targets = asset_prompt.prompt_targets(project, data, 1)
    assert [t["code"] for t in targets] == ["CHR-001", "PRP-001", "SCN-001"]
    assert {t["kind"] for t in targets} == {"character", "prop", "scene"}

    # first_ep == ep 也算本集出现
    data_ep3 = {"items": [{"code": "CHR-002", "kind": "character", "name": "陆时衍",
                           "first_ep": 3, "episodes": [3]}]}
    assert [t["code"] for t in asset_prompt.prompt_targets(project, data_ep3, 3)] == [
        "CHR-002"]


def test_prompt_targets_skips_filled_block_and_missing_file(project):
    """已填好的块不重复生成；文件不存在时不创建文件。"""
    filled = build_assets._stub_char("CHR-001", "林晚", pending=True)
    filled = filled.replace("{{TODO_APPEARANCE_CHR-001}}", CHAR_APPEARANCE_LOCK)
    filled = filled.replace("{{TODO_VOICE_CHR-001}}", CHAR_VOICE)
    filled = filled.replace("## 角色：林晚（待填）", "## 角色：林晚")
    _write_assets(project, chars="# 人物提示词\n" + filled, skip=("场景提示词.md",
                                                                "道具提示词.md"))
    data = {"items": [
        {"code": "CHR-001", "kind": "character", "name": "林晚",
         "first_ep": 1, "episodes": [1]},
        {"code": "SCN-001", "kind": "scene", "name": "民政局门口",
         "first_ep": 1, "episodes": [1]},
    ]}

    assert asset_prompt.prompt_targets(project, data, 1) == []
    counts, notes = asset_prompt.fill_prompts(project, 1, data, _FakeModel())
    assert counts == {"ok": 0, "failed": 0}
    assert any("assets/场景提示词.md 不存在" in note for note in notes), notes
    assert not os.path.isfile(os.path.join(project, "assets", "场景提示词.md")), \
        "文件不存在时不得创建骨架（由 build_assets 负责）"


def test_prompt_targets_matches_title_with_pending_suffix(project):
    """补块标题带「（待填）」，清单名不带：仍要认成同一块。"""
    _stub_project(project)
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    assert [t["name"] for t in asset_prompt.prompt_targets(project, data, 1)] == ["林晚"]


# ---------------------------------------------------------------------------
# 2. 分批、3. JSONL 解析、4. 写回、5. 资产锁
# ---------------------------------------------------------------------------

def test_fill_prompts_writes_two_batches_and_clears_todo(project):
    data = _stub_project(project)
    baseline_fails = len([i for i in check_assets_lock.check_project(project)[0]
                          if i[1] == "FAIL"])

    model = _FakeModel({
        "character": _jsonl([_character_row()]),
        "scene_prop": _jsonl([_scene_row(), _prop_row()]),
    })
    counts, notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert [call["batch"] for call in model.calls] == ["character", "scene_prop"]
    assert counts == {"ok": 3, "failed": 0}, notes
    assert any("✓ 已生成 3 条提示词" in note for note in notes), notes

    chars = _read(project, "人物提示词.md")
    scenes = _read(project, "场景提示词.md")
    props = _read(project, "道具提示词.md")
    for text in (chars, scenes, props):
        assert "{{TODO_" not in text, "写回后块内不得残留占位"
    # 角色块小节齐全
    for heading in ("### 外观 10 项", "### 服装 6 项", "### 英文外观锁（Appearance Lock）",
                    "### 短锁", "### H3 音色句", "体型锚：身高约 165cm，头身比 7"):
        assert heading in chars, heading
    assert "## 角色：林晚" in chars and "（待填）" not in chars
    assert "### 母图提示词（16:9 · 1920×1080 · 场景母版）" in scenes
    assert "### 九宫格" not in scenes, "批量提取不再产出九宫格小节"
    assert "九宫格契约" not in scenes and "lock_ref" not in scenes, "九宫格契约行不落盘"
    assert "### H3 空间句" in scenes
    assert "### H3 形制句（英文，一句：形制与材质）" in props
    assert "- 唯一识别点（必填）：正面盖红色民政局章" in props

    after_fails = len([i for i in check_assets_lock.check_project(project)[0]
                       if i[1] == "FAIL"])
    assert after_fails <= baseline_fails, "写回不得新增 FAIL（基线被打破）"


def test_fill_prompts_parses_truncated_jsonl_keeps_earlier_lines(project):
    """截断只丢尾部未完成行：前两条照常写回，第三条保持占位。"""
    data = _stub_project(project)
    # 只留场景与道具目标：本用例只验证「同批内截断」
    data = {"items": [it for it in data["items"] if it["kind"] in ("scene", "prop")]}
    truncated = _jsonl([_scene_row(), _prop_row()])[:-40]     # 截断最后一行
    model = _FakeModel({"scene_prop": truncated})

    counts, notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert [call["batch"] for call in model.calls] == ["scene_prop"]
    assert counts == {"ok": 1, "failed": 1}, notes
    assert "{{TODO_" not in _read(project, "场景提示词.md")
    assert "{{TODO_FORM_PRP-001}}" in _read(project, "道具提示词.md")
    assert any("本集场景与道具提示词只生成了前 1 条" in note for note in notes), notes


def test_fill_prompts_keeps_placeholder_when_lock_check_fails(project):
    """英文锁不合格 → 该块保持原占位，其它块照常写回，note 点名到图号。"""
    data = _stub_project(project)
    broken = _character_row()
    broken["appearance_lock"] = "Lin Wan: a woman with nice hair."   # 覆盖 16 类不达标
    model = _FakeModel({
        "character": _jsonl([broken]),
        "scene_prop": _jsonl([_scene_row(), _prop_row()]),
    })

    counts, notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert counts == {"ok": 2, "failed": 1}, notes
    assert "{{TODO_APPEARANCE_CHR-001}}" in _read(project, "人物提示词.md")
    assert "{{TODO_" not in _read(project, "场景提示词.md")
    assert "{{TODO_" not in _read(project, "道具提示词.md")
    assert any("第 CHR-001 条提示词没生成" in note for note in notes), notes
    assert any("资产锁自检没通过" in note for note in notes), notes


def test_fill_prompts_batch_error_does_not_touch_other_batch(project):
    """某批抛错只影响该批；另一批照常写回，也不抛异常。"""
    data = _stub_project(project)
    model = _FakeModel({"scene_prop": _jsonl([_scene_row(), _prop_row()])},
                       errors={"character": RuntimeError("网关超时")})

    counts, notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert counts == {"ok": 2, "failed": 1}, notes
    assert "{{TODO_APPEARANCE_CHR-001}}" in _read(project, "人物提示词.md")
    assert "{{TODO_" not in _read(project, "场景提示词.md")
    assert any("本批提示词生成失败" in note and "网关超时" in note for note in notes), notes


def test_fill_prompts_skips_batch_without_targets(project):
    """某类无待生成条目 → 跳过该批，调用次数下降（每集提示词 ≤2 次）。"""
    data = _stub_project(project)
    only_char = {"items": [it for it in data["items"] if it["kind"] == "character"]}
    model = _FakeModel({"character": _jsonl([_character_row()])})

    counts, _notes = asset_prompt.fill_prompts(project, 1, only_char, model)

    assert counts == {"ok": 1, "failed": 0}
    assert [call["batch"] for call in model.calls] == ["character"]
    assert len(model.calls) <= 2, "每集提示词调用不得超过 2 次"


def test_fill_prompts_never_calls_model_more_than_twice(project):
    data = _stub_project(project)
    model = _FakeModel({
        "character": _jsonl([_character_row()]),
        "scene_prop": _jsonl([_scene_row(), _prop_row()]),
    })
    asset_prompt.fill_prompts(project, 1, data, model)
    assert len(model.calls) <= 2, model.calls


# ---------------------------------------------------------------------------
# JSONL 解析细节
# ---------------------------------------------------------------------------

def test_parse_jsonl_drops_only_broken_tail_lines():
    raw = ("```\n"
           '{"code":"CHR-001"}\n'
           "  \n"
           '{"code":"SCN-001"}\n'
           '{"code":"PRP-0')
    rows = asset_prompt.parse_jsonl(raw)
    assert [row["code"] for row in rows] == ["CHR-001", "SCN-001"]


def test_parse_jsonl_ignores_non_object_and_garbage():
    raw = '[{"code":"CHR-001"}]\n"text"\n{"code":"SCN-001"}\n'
    rows = asset_prompt.parse_jsonl(raw)
    assert [row["code"] for row in rows] == ["SCN-001"]


def test_render_block_rejects_incomplete_costume(project):
    _stub_project(project)
    text = _read(project, "人物提示词.md")
    block = asset_prompt._find_block(text, "角色", "林晚")
    row = _character_row()
    row["costume"] = row["costume"][:3]
    rendered, reason = asset_prompt.render_block(
        "character", "CHR-001", "林晚", block["block"], row)
    assert rendered is None and "服装 6 项" in reason, reason


def test_render_block_rejects_block_without_static_sections(project):
    block = "## 角色：林晚\n\n> 图号 CHR-001\n\n### 英文外观锁（Appearance Lock）\n{{TODO_X}}\n"
    rendered, reason = asset_prompt.render_block(
        "character", "CHR-001", "林晚", block, _character_row())
    assert rendered is None and "静态小节" in reason, reason


def test_render_scene_grid_fields_optional(project):
    """九宫格降级（R1）：场景行只须 master_prompt + space，grid 缺失不再判失败，
    渲染产物零九宫格内容（无九宫格小节、无 v2 契约行）。"""
    _stub_project(project)
    block = asset_prompt._find_block(_read(project, "场景提示词.md"), "场景", "民政局门口")

    rendered, reason = asset_prompt.render_block(
        "scene", "SCN-001", "民政局门口", block["block"], _scene_row())
    assert rendered and not reason, reason
    assert "### 母图提示词（16:9 · 1920×1080 · 场景母版）" in rendered
    assert "### H3 空间句" in rendered
    for banned in ("### 九宫格", "九宫格契约", "lock_ref", "50mm"):
        assert banned not in rendered, banned


def test_render_scene_ignores_legacy_grid_fields(project):
    """row 带 grid/lock_ref/focal（旧模型行 / 外部导入）：不读、不报错，产物零九宫格内容。"""
    _stub_project(project)
    block = asset_prompt._find_block(_read(project, "场景提示词.md"), "场景", "民政局门口")
    row = _scene_row()
    row["grid"] = ["① 门厅", "② 台阶", "③ 玻璃门", "④ 前台", "⑤ 等候座椅",
                   "⑥ 顶灯", "⑦ 地面", "⑧ 指示牌", "⑨ 窗外街景"]
    row["lock_ref"] = "on"
    row["focal"] = "85mm"

    rendered, reason = asset_prompt.render_block(
        "scene", "SCN-001", "民政局门口", block["block"], row)
    assert rendered and not reason, reason
    assert "九宫格" not in rendered, rendered
    assert "85mm" not in rendered, rendered


def test_render_scene_missing_required_fields_still_fails(project):
    """缺 master 或 space → 保持占位并点名（既有失败语义不变）。"""
    _stub_project(project)
    block = asset_prompt._find_block(_read(project, "场景提示词.md"), "场景", "民政局门口")

    no_master, master_reason = asset_prompt.render_block(
        "scene", "SCN-001", "民政局门口", block["block"],
        {"space": "The entrance: steps on the left, glass doors centre."})
    assert no_master is None and "缺场景母图提示词" in master_reason, master_reason
    no_space, space_reason = asset_prompt.render_block(
        "scene", "SCN-001", "民政局门口", block["block"],
        {"master_prompt": "16:9 电影感场景母版"})
    assert no_space is None and "缺英文空间句" in space_reason, space_reason

# ---------------------------------------------------------------------------
# 克隆根治（C-ASSET-STUB@1 / C-ASSET-CTX@1）
# ---------------------------------------------------------------------------

def test_render_derives_appearance_for_placeholder_block(project):
    """占位外观：模型行缺 appearance → 保持占位；给了 → 推导内容进成品且预校验全过。"""
    _stub_project(project)
    block = asset_prompt._find_block(_read(project, "人物提示词.md"), "角色", "林晚")

    row = _character_row()
    row.pop("appearance")
    rendered, reason = asset_prompt.render_block(
        "character", "CHR-001", "林晚", block["block"], row)
    assert rendered is None and "appearance" in reason, reason

    rendered2, reason2 = asset_prompt.render_block(
        "character", "CHR-001", "林晚", block["block"], _character_row())
    assert rendered2 and not reason2, reason2
    assert "待填槽" not in rendered2, "占位文字不得抄进成品块"
    assert "① 脸型骨相：窄长清瘦脸" in rendered2
    assert asset_prompt._validate_block("character", "林晚", rendered2) is None, \
        asset_prompt._validate_block("character", "林晚", rendered2)


def test_render_keeps_finalized_face_from_block(project):
    """旧项目已定稿外观：照抄块内，不要求模型重推（import_rows 兼容）。"""
    finalized = build_assets._stub_char("CHR-001", "林晚", pending=True).replace(
        "待填槽：无原文，由填槽模型按角色身份推导", "\n".join(APPEARANCE_10))
    _write_assets(project, chars="# 人物提示词\n" + finalized)
    block = asset_prompt._find_block(_read(project, "人物提示词.md"), "角色", "林晚")
    row = _character_row()
    row.pop("appearance")
    rendered, reason = asset_prompt.render_block(
        "character", "CHR-001", "林晚", block["block"], row)
    assert rendered and not reason, reason
    assert "① 脸型骨相：窄长清瘦脸" in rendered, "已定稿外观照抄块内"


def test_batch_user_prompt_three_contexts(project):
    """三路上下文：① 人物表行 + 原著片段；② 兄弟特征禁重复；③ 独有外观推导指令。"""
    _stub_project(project)
    data = {"items": [
        {"code": "CHR-001", "kind": "character", "name": "林晚",
         "first_ep": 1, "episodes": [1], "purpose": "主角", "description": "清瘦"},
        {"code": "CHR-002", "kind": "character", "name": "陆时衍",
         "first_ep": 1, "episodes": [1], "purpose": "反派"},
    ]}
    sibling = build_assets._stub_char("CHR-002", "陆时衍", pending=True).replace(
        "待填槽：无原文，由填槽模型按角色身份推导", "\n".join(SIBLING_APPEARANCE))
    _write_assets(project, chars="# 人物提示词\n"
                  + build_assets._stub_char("CHR-001", "林晚", pending=True) + sibling)
    with open(os.path.join(project, "02-人物表.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 人物表\n\n- **林晚**｜主角｜清瘦坚韧\n")
    with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("第一章\n\n林晚推开庙门，袖口沾着香灰。\n")

    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert "① 身份/行为依据" in user
    assert "人物表：林晚" in user
    assert "原著片段" in user and "推开庙门" in user
    assert "② 兄弟角色已占用特征" in user
    assert "标志性特征必须因人而异" in user
    assert "禁用与任何兄弟角色相同的表述" in user
    assert "左脸颊一道三厘米旧疤" in user
    assert "③ 外观 10 项尚无定稿" in user
    assert "已定稿外观 10 项" not in user, "占位外观不得再表述为已定稿"


def test_batch_user_prompt_finalized_face_still_fed(project):
    """已定稿外观（旧块）保持原回喂行为：英文锁覆盖口径不变。"""
    finalized = build_assets._stub_char("CHR-001", "林晚", pending=True).replace(
        "待填槽：无原文，由填槽模型按角色身份推导", "\n".join(APPEARANCE_10))
    _write_assets(project, chars="# 人物提示词\n" + finalized)
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert "已定稿外观 10 项（英文锁必须覆盖这些特征）" in user
    assert "① 脸型骨相：窄长清瘦脸" in user


def test_batch_user_prompt_no_sibling_section_for_single_character(project):
    """单角色项目：第②路整段跳过；第①路走「无原文描写」回退指令。"""
    _stub_project(project)
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert "兄弟角色已占用特征" not in user
    assert "① 身份/行为依据" in user
    assert "无原文描写" in user and "按角色身份/年龄/剧本行为推导" in user


def test_batch_user_prompt_style_once_and_glue_free(project):
    """画风锁 STYLE 块单次注入；分段拼接不产生「。，」类标点粘连。"""
    _stub_project(project)
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n## STYLE 块\n\n```\n"
                     "3D CG stylized, soft frontal key light.\n```\n\n"
                     "## 资产图画风句\n\n```\n纯白背景，深景深。\n```\n")
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert user.count("3D CG stylized") == 1, "STYLE 块在单个提示词内只注入一次"
    assert "纯白背景，深景深" not in user, "注入的是 STYLE 块，不是资产图画风句"
    for glued in ("。，", "，。", "。。", "，，", "、、", "；；"):
        assert glued not in user, glued


def test_strip_punct_glue_normalizes():
    assert asset_prompt._strip_punct_glue("压平光影。，她转身") == "压平光影。她转身"
    assert asset_prompt._strip_punct_glue("他停住，。转身") == "他停住。转身"
    assert asset_prompt._strip_punct_glue("深景深，，明亮曝光") == "深景深，明亮曝光"
    assert asset_prompt._strip_punct_glue("干净文本，无粘连") == "干净文本，无粘连"

# ---------------------------------------------------------------------------
# 账户级错误快速中止（T7 Part A）
# ---------------------------------------------------------------------------

_BALANCE_ERROR = RuntimeError(
    'API HTTP 402: {"code":20012,"message":"account balance is insufficient"}')


def test_fill_prompts_aborts_remaining_batches_on_balance_error(project):
    """HTTP 402 余额不足：立即中止剩余批次（不重试不继续），notes 给人话。"""
    data = _stub_project(project)
    _write_provenance(project, recorded_at="2026-01-01T00:00:00+08:00")
    model = _FakeModel({}, errors={"character": _BALANCE_ERROR})

    counts, notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert [call["batch"] for call in model.calls] == ["character"], \
        "余额不足后不得再发起后续批次"
    assert counts == {"ok": 0, "failed": 0}, notes
    assert any("SiliconFlow 账户余额不足，请充值后重新提取" in note for note in notes), notes
    assert "{{TODO_APPEARANCE_CHR-001}}" in _read(project, "人物提示词.md")
    assert "{{TODO_SCENE_SCN-001}}" in _read(project, "场景提示词.md"), "后续批次保持占位"
    # 整体失败（ok=0）不动 provenance：避免伪造「已更新」假象
    prov = _read_provenance(project)
    assert prov["regeneration"]["recorded_at"] == "2026-01-01T00:00:00+08:00"


def test_fill_prompts_balance_error_keeps_written_blocks(project):
    """第一批成功 + 第二批 402：已写回块保留，provenance 只记真实写回的资产。"""
    data = _stub_project(project)
    _write_provenance(project)
    model = _FakeModel({"character": _jsonl([_character_row()])},
                       errors={"scene_prop": _BALANCE_ERROR})

    counts, notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert [call["batch"] for call in model.calls] == ["character", "scene_prop"]
    assert counts == {"ok": 1, "failed": 0}, notes
    assert any("SiliconFlow 账户余额不足" in note for note in notes), notes
    assert "{{TODO_" not in _read(project, "人物提示词.md")
    assert "{{TODO_SCENE_SCN-001}}" in _read(project, "场景提示词.md")
    prov = _read_provenance(project)
    assert prov["regeneration"]["recorded_at"] != "2026-01-01T00:00:00+08:00"
    assert prov["regeneration"]["scope"] == ["CHR-001 林晚"]


def test_is_account_balance_error_matches_gateway_wording():
    """402 / balance 文案识别；普通网关错误不误判。"""
    assert asset_prompt.is_account_balance_error(_BALANCE_ERROR)
    assert asset_prompt.is_account_balance_error(RuntimeError("账户余额不足"))
    assert not asset_prompt.is_account_balance_error(RuntimeError("API HTTP 500: bad gateway"))
    assert not asset_prompt.is_account_balance_error(RuntimeError("网关超时"))


# ---------------------------------------------------------------------------
# provenance 时间戳（T7 Part D）
# ---------------------------------------------------------------------------

def _write_provenance(project, recorded_at="2026-01-01T00:00:00+08:00"):
    path = os.path.join(project, "assets", "asset_provenance.json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({
            "artifacts": [],
            "regeneration": {
                "recorded_at": recorded_at,
                "scope": ["CHR-000 旧记录"],
                "trigger": "check_assets_lock A9",
                "method": "manual_regression_rewrite",
                "model_available": False,
            },
            "schema_version": "1.0",
        }, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _read_provenance(project):
    with open(os.path.join(project, "assets", "asset_provenance.json"),
              encoding="utf-8") as handle:
        return json.load(handle)


def test_fill_prompts_updates_provenance_recorded_at_on_success(project):
    """成功路径：recorded_at 刷新为当前时间，scope 按写回资产更新，schema 其余字段原样。"""
    data = _stub_project(project)
    _write_provenance(project)
    model = _FakeModel({
        "character": _jsonl([_character_row()]),
        "scene_prop": _jsonl([_scene_row(), _prop_row()]),
    })

    counts, _notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert counts == {"ok": 3, "failed": 0}
    prov = _read_provenance(project)
    assert prov["regeneration"]["recorded_at"] != "2026-01-01T00:00:00+08:00"
    # scope 按写回顺序：人物批在前，场景/道具批内按 code 升序（PRP < SCN）
    assert prov["regeneration"]["scope"] == ["CHR-001 林晚", "PRP-001 牛皮纸袋",
                                             "SCN-001 民政局门口"]
    assert prov["regeneration"]["trigger"] == "check_assets_lock A9"
    assert prov["regeneration"]["method"] == "manual_regression_rewrite"
    assert prov["schema_version"] == "1.0"
    assert prov["artifacts"] == []


def test_fill_prompts_partial_failure_scopes_only_written_assets(project):
    """部分失败：只有真实写回的资产进 scope；整体失败（ok=0）时 provenance 不动。"""
    data = _stub_project(project)
    _write_provenance(project)
    model = _FakeModel({"character": _jsonl([_character_row()])})

    counts, _notes = asset_prompt.fill_prompts(project, 1, data, model)

    assert counts == {"ok": 1, "failed": 2}
    prov = _read_provenance(project)
    assert prov["regeneration"]["scope"] == ["CHR-001 林晚"]


def test_update_provenance_ignores_missing_or_broken_file(project):
    """provenance 文件缺失 / 无 regeneration 节点 / JSON 损坏：一律不动、不抛异常。"""
    assert asset_prompt._update_provenance_recorded_at(project, ["CHR-001 林晚"]) is False
    _write_provenance(project)
    os.remove(os.path.join(project, "assets", "asset_provenance.json"))
    assert asset_prompt._update_provenance_recorded_at(project, ["CHR-001"]) is False
    _write_provenance(project)
    broken = os.path.join(project, "assets", "asset_provenance.json")
    with open(broken, "w", encoding="utf-8") as handle:
        handle.write("{not-json")
    assert asset_prompt._update_provenance_recorded_at(project, ["CHR-001"]) is False


# ---------------------------------------------------------------------------
# 题材设计语言（T7 Part F1）
# ---------------------------------------------------------------------------

def test_batch_user_prompt_genre_constraint_without_source(project):
    """题材层：无原文描写时按 03-画风锁.md 题材默认推导（玄幻/古风男性默认长发）。"""
    _stub_project(project)
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n## 资产图画风句\n\n```\n"
                     "国风玄幻游戏美术，纯白无缝背景。\n```\n")
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert "题材默认（国风玄幻）" in user, user
    assert "男性角色默认长发" in user and "短发仅限现代题材或原文写明" in user, user
    assert "禁现代便服" in user, user


def test_batch_user_prompt_genre_skipped_when_source_exists(project):
    """有原文描写（人物表行）：题材默认不追加——原文 > 题材默认。"""
    _stub_project(project)
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n```\n国风玄幻游戏美术。\n```\n")
    with open(os.path.join(project, "02-人物表.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 人物表\n\n- **林晚**｜主角｜清瘦坚韧\n")
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert "题材默认" not in user, user
    assert "处境表达原则" not in user, "有原文描写时处境表达原则也不追加（原文 > 题材默认）"


def test_genre_of_project_reads_style_lock(project):
    """题材词从画风锁全文推导（最多取前两个命中词）；无画风锁返回空串。"""
    assert asset_prompt._genre_of_project(project) == ""
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n```\n国风玄幻游戏美术，风格化 CGI。\n```\n")
    assert asset_prompt._genre_of_project(project) == "国风玄幻"
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n```\n都市职场现实题材。\n```\n")
    assert asset_prompt._genre_of_project(project) == "都市职场"


# ---------------------------------------------------------------------------
# 审美重校：落魄不丑化（T8）
# ---------------------------------------------------------------------------

def test_batch_user_prompt_genre_carries_condition_principle(project):
    """题材约束段统一追加处境表达原则：落魄/劳作不丑化五官骨相、禁怪异化。"""
    _stub_project(project)
    with open(os.path.join(project, "03-画风锁.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 画风锁\n\n## 资产图画风句\n\n```\n"
                     "国风玄幻游戏美术，纯白无缝背景。\n```\n")
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}
    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]
    assert "处境表达原则" in user, user
    assert "不得丑化五官骨相" in user, user
    assert "五官按题材审美基线保持俊逸有辨识度" in user, user
    assert "禁止怪异化描述" in user, user
    assert "外翻耳、凸眼、病态肤色" in user, user
    # T9 反派句：凶悍倨傲走神态不走横肉骨相
    assert "反派角色同样适用" in user, user
    assert "不由横肉骨相与怪异五官承担" in user, user
    assert "反派也要五官端正俊朗" in user, user


def test_batch_user_prompt_sibling_tri_tier_diversity_and_uniform(project):
    """兄弟段升级为三档多样性矩阵（骨相+五官/服饰/标志性特征）+ 组织制服统一规则（T10）。"""
    data = _stub_project(project)
    data["items"].append({"code": "CHR-002", "kind": "character", "name": "陆时衍",
                          "first_ep": 1, "episodes": [1]})
    sibling_block = build_assets._stub_char("CHR-002", "陆时衍", pending=True).replace(
        "待填槽：无原文，由填槽模型按角色身份推导", "\n".join(SIBLING_APPEARANCE))
    with open(os.path.join(project, "assets", "人物提示词.md"), "a", encoding="utf-8",
              newline="\n") as handle:
        handle.write(sibling_block)
    with open(os.path.join(project, "02-人物表.md"), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write("# 人物表\n\n- **林晚**｜主角｜清瘦坚韧，替父守庙\n")

    user = asset_prompt.build_messages(
        project, 1, asset_prompt.PROMPT_BATCH_CHARACTER,
        [{"code": "CHR-001", "kind": "character", "name": "林晚"}], data)[1]["content"]

    assert "② 兄弟角色已占用特征" in user, user
    # 三档多样性矩阵：骨相+五官组合 / 服饰形制与主色 / 标志性特征
    assert "角色间多样性三档" in user, user
    assert "骨相+五官组合必须互异" in user, user
    assert "服饰形制与主色必须互异" in user, user
    assert "标志性特征必须因人而异" in user, user
    assert "禁用与任何兄弟角色相同的表述" in user, user
    # 组织制服统一规则段：同组织制式复用、阶层差异允许
    assert "组织制服统一" in user, user
    assert "制服形制、主色与标识配饰" in user, user
    assert "须与组织制式一致" in user, user
    assert "不同阶层" in user, user
    # 兄弟已占用特征清单仍回喂
    assert "左脸颊一道三厘米旧疤" in user, user


def test_condition_principle_has_diversity_and_uniform_clauses():
    """处境表达原则尾部追加人物多样性与组织统一性两句（T10）。"""
    principle = asset_prompt.CONDITION_PRINCIPLE
    assert "人物多样性" in principle, principle
    assert "骨相、五官、服饰三档在兄弟角色间必须互异" in principle, principle
    assert "组织统一性" in principle, principle
    assert "同宗门/家族成员共享制服元素" in principle, principle


def test_stub_negative_list_bans_uglified_features():
    """stub 骨架四格板/母图负向清单都带丑化禁止词（T8 F4 口径）。"""
    stub = build_assets._stub_char("CHR-001", "林晚")
    assert stub.count("丑化五官") == 2, "四格板与母图负向清单各一处：\n%s" % stub
    assert "病态面容" in stub
    assert "怪异五官比例" in stub


# ---------------------------------------------------------------------------
# 兜底尊重人工稿 + 兜底文案区分（T7 Part B / Part C）
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_baseline_placeholder_respects_manual_block(tmp_path):
    """块已有完整内容（无 TODO 占位）：不盖标记，返回「跳过：已有内容不覆盖」。"""
    import studio_server
    root = tmp_path / "drama"
    (root / "assets").mkdir(parents=True)
    project = str(root)
    filled = build_assets._stub_char("CHR-001", "林晚", pending=True)
    filled = filled.replace("{{TODO_APPEARANCE_CHR-001}}", CHAR_APPEARANCE_LOCK)
    filled = filled.replace("{{TODO_VOICE_CHR-001}}", CHAR_VOICE)
    filled = filled.replace("## 角色：林晚（待填）", "## 角色：林晚")
    with open(os.path.join(project, "assets", "人物提示词.md"), "w",
              encoding="utf-8", newline="\n") as handle:
        handle.write("# 人物提示词\n" + filled)

    note = studio_server._mark_baseline_placeholder(project, "character", "林晚")

    assert "跳过：已有内容不覆盖" in note, note
    text = _read(project, "人物提示词.md")
    assert "BASELINE-PLACEHOLDER" not in text, "人工定稿块不得被兜底盖标记"
    assert CHAR_APPEARANCE_LOCK in text, "已有内容一字不动"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_baseline_placeholder_marks_real_stub_block(tmp_path):
    """占位块（仍有 TODO 槽）：照旧盖基线占位标记。"""
    import studio_server
    root = tmp_path / "drama"
    (root / "assets").mkdir(parents=True)
    project = str(root)
    with open(os.path.join(project, "assets", "人物提示词.md"), "w",
              encoding="utf-8", newline="\n") as handle:
        handle.write("# 人物提示词\n"
                     + build_assets._stub_char("CHR-001", "林晚", pending=True))

    note = studio_server._mark_baseline_placeholder(project, "character", "林晚")

    assert "已标记基线占位" in note, note
    assert "BASELINE-PLACEHOLDER" in _read(project, "人物提示词.md")


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_asset_prompt_phase_no_model_note_distinct(tmp_path):
    """无配置路径：说明写「未配置大模型（基线占位）」，不再写「基线规则自动生成」。"""
    import asset_list
    import studio_server
    root = tmp_path / "drama"
    (root / "assets").mkdir(parents=True)
    project = str(root)
    with open(os.path.join(project, "assets", "人物提示词.md"), "w",
              encoding="utf-8", newline="\n") as handle:
        handle.write("# 人物提示词\n"
                     + build_assets._stub_char("CHR-001", "林晚", pending=True))
    asset_list.save_list(project, {"version": 1, "items": [
        {"code": "CHR-001", "kind": "character", "name": "林晚",
         "first_ep": 1, "episodes": [1]}]})
    data = {"items": [{"code": "CHR-001", "kind": "character", "name": "林晚",
                       "first_ep": 1, "episodes": [1]}]}

    counts, notes = studio_server._asset_prompt_phase(project, 1, {}, "", data=data)

    assert any("未配置大模型（基线占位）" in note for note in notes), notes
    assert not any("基线规则自动生成" in note for note in notes), notes
    assert any("已标记基线占位" in note for note in notes), notes
    assert "BASELINE-PLACEHOLDER" in _read(project, "人物提示词.md")


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_prompt_call_failure_reason_prefers_balance_wording():
    """失败原因摘要：余额不足优先，其次批次失败原文。"""
    assert studio_server_failure_reason(
        ["SiliconFlow 账户余额不足，请充值后重新提取"]) == "余额不足"
    assert studio_server_failure_reason(
        ["本批提示词生成失败：API HTTP 503: bad gateway；可重新提取补全"]) == \
        "API HTTP 503: bad gateway"
    assert studio_server_failure_reason(["无关说明"]) == ""


def studio_server_failure_reason(notes):
    import studio_server
    return studio_server._prompt_call_failure_reason(notes)
