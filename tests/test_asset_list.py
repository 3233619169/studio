# -*- coding: utf-8 -*-
"""资产清单内核（C-ASSET-LIST@1）与剧本提取（C-ASSET-EXTRACT@1）的契约测试。

覆盖施工图 §3.1 T1 的本地验收 1~8：
1. `load_list` 缺失/损坏返回空清单不抛；`save_list` 原子写且 revision +1；
2. `next_code` 接续最大号（`-S1` 不占基态号但占号段）；
3. `merge_extracted` 对同一 core 的三种写法只留一条；重复提取幂等、不覆盖描述；
4. `asset_state_of` 三态；
5. `guard_edit` 拒绝删除被锁定集引用的图号；
6. `render_wiring_sheet` 只改 ① 表体、其余章节逐字保留、内容不变不落盘；
7. `extract_rule_assets` 场景去重数、需出卡说话人、道具恒空；
8. 无模型 Key 时的降级链路（模块级；接口层分支见文末「待 T2」用例）。

**本文件不 import `studio_server`**：分镜 handler 的接入用例（验收 9）需要 T2 的
`scripts/asset_gate.py`，交付后再补。全程只碰临时目录，零真实模型调用、零子进程。
"""

import copy
import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_extract  # noqa: E402
import asset_list  # noqa: E402


SAMPLE_SCRIPT = """## 第 1 集 · 雨夜归人

【场景】民政局门口 · 夜 · 外

【动作】林晚把一个牛皮纸袋塞进包里，指节发白。

【动作】林晚月站在台阶上，冷冷看着她。

林晚（低声）：字我签了，你也该放手了。

陆时衍：等等。

【场景】民政局门口 · 日 · 内

【动作】叶飞推门进来。

旁白：多年以后，她仍记得那场雨。
"""


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------

@pytest.fixture
def project():
    """空剧目目录（含 assets/ref 与 model/），测试结束自动清理。"""
    with tempfile.TemporaryDirectory(prefix="asset-list-") as tmp:
        root = os.path.join(tmp, "drama")
        os.makedirs(os.path.join(root, "assets", "ref"), exist_ok=True)
        os.makedirs(os.path.join(root, "model"), exist_ok=True)
        yield root


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _item(code, kind, name, *, first_ep=1, episodes=None, aliases=(), **extra):
    return dict({
        "code": code,
        "kind": kind,
        "name": name,

        "aliases": list(aliases),
        "purpose": asset_list.DEFAULT_PURPOSE[kind],
        "description": "",
        "first_ep": first_ep,
        "episodes": list(episodes or [first_ep]),
        "source": "manual",
    }, **extra)


def _save(project, items, locked_eps=()):
    data = asset_list.empty_list()
    data["items"] = list(items)
    data["locked_eps"] = list(locked_eps)
    asset_list.save_list(project, data)
    return asset_list.load_list(project)


# ---------------------------------------------------------------------------
# 验收 1：读写与原子落盘
# ---------------------------------------------------------------------------

def test_load_missing_and_corrupt_returns_empty(project):
    """清单缺失 / JSON 损坏 / 形状不对 → 空清单，绝不抛异常。"""
    assert asset_list.load_list(project) == asset_list.empty_list()

    path = os.path.join(project, "assets", ".asset_list.json")
    _write(path, "{ 这不是 JSON")
    assert asset_list.load_list(project) == asset_list.empty_list()

    _write(path, json.dumps({"version": 1, "items": "坏形状"}))
    loaded = asset_list.load_list(project)
    assert loaded["version"] == 1 and loaded["items"] == []
    assert any("items" in note for note in loaded.get("_notes") or [])

    _write(path, json.dumps({"version": 2, "items": []}))
    loaded = asset_list.load_list(project)
    assert loaded["items"] == []
    assert any("版本" in note for note in loaded.get("_notes") or [])


def test_save_list_is_atomic_and_increments_revision(project):
    """写盘走同目录临时文件 + replace；revision 每次 +1，磁盘上不留临时文件。"""
    data = asset_list.empty_list()
    data["items"] = [_item("CHR-001", "character", "林晚")]
    first = asset_list.save_list(project, data)
    assert first == 1

    path = os.path.join(project, "assets", ".asset_list.json")
    assert os.path.isfile(path)
    assert not [name for name in os.listdir(os.path.dirname(path))
                if name.startswith(".tmp-")], "原子写不得留下临时文件"

    stored = json.loads(open(path, encoding="utf-8").read())
    assert stored["version"] == 1 and stored["revision"] == 1
    assert stored["items"][0]["core"] == "林晚"
    assert "_notes" not in stored, "内部键不得写进磁盘"

    second = asset_list.save_list(project, asset_list.load_list(project))
    assert second == 2


# ---------------------------------------------------------------------------
# 验收 2：发号
# ---------------------------------------------------------------------------

def test_next_code_continues_max_number_including_derived():
    """`CHR-001` + `CHR-002-S1` 存在时下一次是 `CHR-003`（派生行占号段）。"""
    data = {"items": [{"code": "CHR-001"}, {"code": "CHR-002-S1"}]}
    assert asset_list.next_code(data, "character") == "CHR-003"
    assert asset_list.next_code(data, "scene") == "SCN-001"
    assert asset_list.next_code(data, "prop") == "PRP-001"


# ---------------------------------------------------------------------------
# 验收 3：合并与幂等
# ---------------------------------------------------------------------------

def test_merge_extracted_keeps_one_entry_for_three_writeups():
    """「林晚」「林晚（哭）」「小晚」归一到同一条，不新发号。"""
    merged, notes = asset_list.merge_extracted(asset_list.empty_list(), 1, {
        "characters": [
            {"name": "林晚", "role_tag": "主角", "appearance": "清瘦", "aliases": ["小晚"]},
            {"name": "林晚（哭）", "role_tag": "", "appearance": "", "aliases": []},
            {"name": "小晚", "role_tag": "", "appearance": "", "aliases": []},
        ],
        "scenes": [],
        "props": [],
    })
    chars = [it for it in merged["items"] if it["kind"] == "character"]
    assert len(chars) == 1, chars
    assert chars[0]["code"] == "CHR-001"
    assert chars[0]["description"] == "清瘦"
    assert chars[0]["episodes"] == [1]


def test_merge_extracted_second_pass_is_idempotent():
    """同集再提取：不新增条目、不改描述、集号去重。"""
    first, _ = asset_list.merge_extracted(asset_list.empty_list(), 1, {
        "characters": [{"name": "林晚", "role_tag": "主角", "appearance": "清瘦",
                        "aliases": []}],
        "scenes": [{"name": "民政局门口", "lighting": "阴天", "mood": "压抑"}],
        "props": [{"name": "户口本", "material": "纸质"}],
    })
    second, notes = asset_list.merge_extracted(first, 1, {
        "characters": [{"name": "林晚", "role_tag": "", "appearance": "不该覆盖",
                        "aliases": []}],
        "scenes": [], "props": [],
    })
    assert len(second["items"]) == len(first["items"]), second["items"]
    lin = [it for it in second["items"] if it["code"] == "CHR-001"][0]
    assert lin["description"] == "清瘦"
    assert lin["episodes"] == [1]
    assert notes == [], notes


def test_merge_extracted_derives_state_variant_without_new_base_code():
    """「叶飞·重伤」→ `CHR-001-S1`，不新发基态号；基态描述不被覆盖。"""
    base, _ = asset_list.merge_extracted(asset_list.empty_list(), 1, {
        "characters": [{"name": "叶飞", "role_tag": "主角", "appearance": "青衫",
                        "aliases": []}],
        "scenes": [], "props": [],
    })
    varied, _ = asset_list.merge_extracted(base, 2, {
        "characters": [{"name": "叶飞·重伤", "role_tag": "", "appearance": "满脸血污",
                        "aliases": []}],
        "scenes": [], "props": [],
    })
    codes = {it["code"] for it in varied["items"]}
    assert codes == {"CHR-001", "CHR-001-S1"}, codes
    steady = [it for it in varied["items"] if it["code"] == "CHR-001"][0]
    assert steady["description"] == "青衫" and steady["episodes"] == [1]
    variant = [it for it in varied["items"] if it["code"] == "CHR-001-S1"][0]
    assert variant["first_ep"] == 2 and variant["episodes"] == [2]
    assert variant["core"] == "叶飞"


# ---------------------------------------------------------------------------
# 验收 4：状态派生
# ---------------------------------------------------------------------------

def test_asset_state_of():
    assert asset_list.asset_state_of(True, 1, 3) == "inherited"
    assert asset_list.asset_state_of(True, 3, 3) == "ready"
    assert asset_list.asset_state_of(False, 1, 3) == "pending"
    assert asset_list.asset_state_of(False, 3, 3) == "pending"


# ---------------------------------------------------------------------------
# 验收 5：锁定守卫
# ---------------------------------------------------------------------------

def test_guard_edit_blocks_deleting_locked_reference():
    before = {"locked_eps": [1], "items": [
        _item("CHR-001", "character", "林晚"),
        _item("SCN-001", "scene", "民政局门口"),
    ]}
    after = {"locked_eps": [1], "items": [_item("SCN-001", "scene", "民政局门口")]}
    reason = asset_list.guard_edit(after, before)
    assert reason is not None
    assert "CHR-001" in reason and "第 1 集" in reason

    after_desc = {"locked_eps": [1], "items": [
        dict(_item("CHR-001", "character", "林晚"), description="改描述"),
        _item("SCN-001", "scene", "民政局门口"),
    ]}
    assert asset_list.guard_edit(after_desc, before) is None


def test_apply_edit_rejects_new_and_unknown_code(project):
    """R1-AC3：空 code / 未知 code 整体拒绝，文案逐字一致，磁盘不变。

    这条取代了旧的「空 code 由后端发号新增」断言——清单的新增入口只剩提取
    （`merge_extracted`），update 只做改名、描述、删除与合并。
    """
    data = _save(project, [_item("CHR-001", "character", "林晚")])
    revision_before = asset_list.load_list(project)["revision"]

    for bad in (
        {"code": "", "kind": "prop", "name": "户口本", "episodes": [1]},
        {"code": "PRP-009", "kind": "prop", "name": "户口本", "episodes": [1]},
        {"kind": "prop", "name": "户口本", "episodes": [1]},
    ):
        new_data, notes, error = asset_list.apply_edit(copy.deepcopy(data), 1, [
            {"code": "CHR-001", "kind": "character", "name": "林晚", "episodes": [1]},
            bad,
        ])
        assert new_data is None, bad
        assert notes == [], notes
        assert error == asset_list.EDIT_NO_MANUAL_MSG, error

    stored = asset_list.load_list(project)
    assert stored["revision"] == revision_before, "拒绝时不得写盘"
    assert [it["code"] for it in stored["items"]] == ["CHR-001"]


def test_apply_edit_rejects_item_without_code(project):
    """成对用例：无 code 条目单独进来也拒绝（不靠「另一条合法」才失败）。"""
    data = _save(project, [_item("CHR-001", "character", "林晚")])
    new_data, notes, error = asset_list.apply_edit(data, 1, [
        {"code": "", "kind": "character", "name": "林晚（哭）", "episodes": [1]},
    ])
    assert new_data is None and notes == []
    assert error == ("资产清单只由提取生成，不支持手动新增；"
                     "要补一条请确认剧本里有它再重新提取")


def test_apply_edit_rejects_unknown_code_alone(project):
    """成对用例：未知图号（想手填一个新号）同样拒绝。"""
    data = _save(project, [_item("CHR-001", "character", "林晚")])
    new_data, _notes, error = asset_list.apply_edit(data, 1, [
        {"code": "CHR-002", "kind": "character", "name": "陆时衍", "episodes": [1]},
    ])
    assert new_data is None and error == asset_list.EDIT_NO_MANUAL_MSG


def test_apply_edit_still_rejects_two_base_rows_for_one_entity(project):
    """既有保护不能丢：两个已有图号改成同一实体，仍报「同一个实体」。"""
    data = _save(project, [
        _item("CHR-001", "character", "林晚"),
        _item("CHR-002", "character", "小晚"),
    ])
    new_data, _notes, error = asset_list.apply_edit(data, 1, [
        {"code": "CHR-001", "kind": "character", "name": "林晚"},
        {"code": "CHR-002", "kind": "character", "name": "林晚"},
    ])
    assert new_data is None
    assert error and "同一个实体" in error, error


def test_apply_edit_keeps_rename_description_delete_and_merge(project):
    """R1-AC4：改名 / 描述 / 删除 / 合并（删一条、另一条加别名）仍可用。"""
    data = _save(project, [
        _item("CHR-001", "character", "林晚"),
        _item("SCN-001", "scene", "民政局门口"),
        _item("PRP-001", "prop", "户口本"),
    ])
    new_data, notes, error = asset_list.apply_edit(data, 1, [
        {"code": "CHR-001", "kind": "character", "name": "林晚月",
         "description": "清瘦，深灰风衣", "aliases": ["小晚"], "episodes": [1, 2]},
        {"code": "SCN-001", "kind": "scene", "name": "民政局门口",
         "episodes": [1]},
        # PRP-001 不出现 = 删除（合并进 CHR-001 的别名时也是这条路径）
    ])
    assert error is None, error
    assert [it["code"] for it in new_data["items"]] == ["CHR-001", "SCN-001"]

    merged = [it for it in new_data["items"] if it["code"] == "CHR-001"][0]
    assert merged["name"] == "林晚月"
    assert merged["description"] == "清瘦，深灰风衣"
    assert merged["aliases"] == ["小晚"]
    assert merged["episodes"] == [1, 2]
    assert any("改名 CHR-001" in note for note in notes), notes
    assert any("删除 PRP-001" in note for note in notes), notes


# ---------------------------------------------------------------------------
# 验收 6：接线单投影
# ---------------------------------------------------------------------------

WIRING = """# 04-素材接线单 · 《测试剧》

素材形态：M1

## ① 图号台账

| 图号 | 名称 | 用途 | 状态 |
|---|---|---|---|
| CHR-001 | 旧名字 | 旧用途 | 待出图 |

## ①b 音色锚

| 编号 | 角色 | 音色词 |
|---|---|---|
| VOICE-001 | 林晚 | clear, calm |

## ② 每段投喂清单

| 顺序 | 图号 | 名称 |
|---|---|---|
| Image 1 | CHR-001 | 林晚 |
"""


def test_render_wiring_sheet_replaces_only_ledger_body(project, monkeypatch):
    wiring_path = os.path.join(project, "04-素材接线单.md")
    _write(wiring_path, WIRING)
    _write(os.path.join(project, "assets", "ref", "CHR-001_master.png"), "fake")

    data = {"locked_eps": [3], "items": [
        _item("CHR-001", "character", "林晚", aliases=["小晚"]),
        _item("SCN-001", "scene", "民政局门口"),
    ]}
    changes = asset_list.render_wiring_sheet(project, data)
    assert changes, "首次渲染应有变更说明"
    text = open(wiring_path, encoding="utf-8").read()

    # ① 表体被替换：新名字、新状态、备注列
    assert "| CHR-001 | 林晚 | 角色 | ✅ 已出图 | 小晚 | 沿用第 1 集 |" in text, text
    assert "旧名字" not in text
    # 其余章节逐字保留
    assert "## ①b 音色锚" in text and "| VOICE-001 | 林晚 | clear, calm |" in text
    assert "## ② 每段投喂清单" in text and "| Image 1 | CHR-001 | 林晚 |" in text

    # 内容不变不落盘
    calls = []
    monkeypatch.setattr(asset_list, "_write_atomic",
                        lambda path, value: calls.append(path))
    assert asset_list.render_wiring_sheet(project, data) == []
    assert calls == [], "内容未变不应再写盘"


def test_render_wiring_sheet_creates_minimal_skeleton(project):
    """文件不存在时写最小骨架：标题 + 素材形态 + 表头，不凭空造其它章节。"""
    data = {"locked_eps": [1], "items": [_item("PRP-001", "prop", "户口本")]}
    asset_list.render_wiring_sheet(project, data)
    text = open(os.path.join(project, "04-素材接线单.md"), encoding="utf-8").read()
    assert text.startswith("# 04-素材接线单 · 《")
    assert "素材形态：M1" in text
    assert asset_list.WIRING_HEADER in text
    assert "| PRP-001 | 户口本 | 道具 | ⏳ 待出图 |  | 首见本集 |" in text


# ---------------------------------------------------------------------------
# 验收 7：规则提取
# ---------------------------------------------------------------------------

def test_extract_rule_assets_scene_dedupe_and_speakers():
    rule = asset_extract.extract_rule_assets(
        SAMPLE_SCRIPT, 1, known_names={"林晚", "林晚月", "陆时衍", "叶飞"})
    scenes = [x["name"] for x in rule["scenes"]]
    assert scenes == ["民政局门口"], scenes          # 两行场景去重
    chars = [x["name"] for x in rule["characters"]]
    assert "林晚" in chars and "陆时衍" in chars and "叶飞" in chars, chars
    assert "旁白" not in chars, "画外音不出角色卡"
    assert chars.count("林晚") == 1, "动作行里的「林晚月」不得把「林晚」再算一遍"
    assert "林晚月" in chars, chars


def test_extract_rule_assets_props_always_empty_and_missing_episode():
    rule = asset_extract.extract_rule_assets(
        SAMPLE_SCRIPT, 1, known_names={"林晚", "林晚月", "陆时衍", "叶飞"})
    assert rule["props"] == [], "道具规则不猜，恒为空"
    assert asset_extract.extract_rule_assets(SAMPLE_SCRIPT, 99) == {
        "characters": [], "scenes": [], "props": []}
    assert asset_extract.extract_rule_assets("", 1) == {
        "characters": [], "scenes": [], "props": []}


def test_merge_candidates_fills_empty_and_appends_model_only():
    rule = asset_extract.extract_rule_assets(
        SAMPLE_SCRIPT, 1, known_names={"林晚", "林晚月", "陆时衍", "叶飞"})
    merged = asset_extract.merge_candidates(rule, {
        "characters": [
            {"name": "林晚", "role_tag": "主角", "appearance": "清瘦，深灰风衣",
             "aliases": ["小晚"]},
            {"name": "神秘人", "role_tag": "反派", "appearance": "看不清脸", "aliases": []},
        ],
        "scenes": [{"name": "民政局门口", "lighting": "冷白路灯", "mood": "压抑"}],
        "props": [{"name": "户口本", "material": "纸质"}],
    })
    by_name = {x["name"]: x for x in merged["characters"]}
    assert by_name["林晚"]["role_tag"] == "主角"
    assert by_name["林晚"]["aliases"] == ["小晚"]
    assert by_name["林晚"]["source"] == "rule"
    assert by_name["神秘人"]["source"] == "model"
    assert merged["scenes"][0]["lighting"] == "冷白路灯"
    assert [x["name"] for x in merged["props"]] == ["户口本"]


def test_merge_candidates_bad_shape_does_not_raise():
    rule = asset_extract.extract_rule_assets(SAMPLE_SCRIPT, 1)
    assert asset_extract.merge_candidates(rule, None)["characters"]
    assert asset_extract.merge_candidates(rule, {"characters": "坏形状"})["characters"]
    assert asset_extract.merge_candidates({}, {"props": [{"name": "钥匙"}]})["props"] == [
        {"name": "钥匙", "material": "", "source": "model"}]


# ---------------------------------------------------------------------------
# 验收 8：无 Key 的降级链路（模块级）
# ---------------------------------------------------------------------------

def test_extract_degrades_without_model_key_keeps_rule_result(project):
    """无 Key：只用规则结果落盘，说明「道具与少数人物需手动补充」。

    接口层的同一分支（`/api/assets/list/extract`）依赖 `studio_server`，见文末待 T2 用例。
    """
    rule = asset_extract.extract_rule_assets(
        SAMPLE_SCRIPT, 1, known_names={"林晚", "林晚月", "陆时衍", "叶飞"})
    merged = asset_extract.merge_candidates(rule, {})       # 无模型结果
    data, notes = asset_list.merge_extracted(asset_list.empty_list(), 1, merged)
    asset_list.save_list(project, data)
    views = asset_list.list_item_views(project, asset_list.load_list(project), 1)

    assert {v["name"] for v in views} >= {"林晚", "陆时衍", "叶飞"}
    assert not [v for v in views if v["kind"] == "prop"], "无 Key 时道具为空，等用户手动补"
    assert "手动补充" in asset_extract.DEGRADED_NOTE
    assert "未配置大模型" in asset_extract.DEGRADED_NO_KEY
    assert notes, "首次合并应有新增说明"


# ---------------------------------------------------------------------------
# 存量迁移与读取视图（R8）
# ---------------------------------------------------------------------------

def test_migrate_from_wiring_skips_dirty_rows_and_locks_existing_storyboards(project):
    _write(os.path.join(project, "04-素材接线单.md"),
           "# 04-素材接线单 · 《存量》\n\n素材形态：M1\n\n## ① 图号台账\n\n"
           "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
           "| CHR-001 | 叶飞 | 主角 | ✅ |\n"
           "| SCN-001 |  | 场景 | ✅ |\n"
           "| XXX-001 | 坏号 | 场景 | ✅ |\n")
    _write(os.path.join(project, "model", "ep-001.json"), "{}\n")
    _write(os.path.join(project, "assets", "ref", "CHR-001_master.png"), "fake")

    data, migrated, notes = asset_list.migrate_from_wiring(project)
    assert migrated is True
    assert [it["code"] for it in data["items"]] == ["CHR-001"]
    assert data["referenced_eps"] == [1], "有分镜的集应视为已被下游引用"
    assert any("名称为空" in note for note in notes), notes
    assert any("不合规" in note for note in notes), notes
    assert any("迁移" in note for note in notes), notes

    # 已有非空清单时不再迁移
    asset_list.save_list(project, data)
    again, migrated_again, _ = asset_list.migrate_from_wiring(project)
    assert migrated_again is False
    assert len(again["items"]) == 1


def test_migrate_notes_have_no_table_header_noise(project):
    """D4：迁移说明不能把 ①c/② 的表头与 Image 行报成「图号不合规」。"""
    _write(os.path.join(project, "04-素材接线单.md"),
           "# 04-素材接线单 · 《存量》\n\n素材形态：M1\n\n## ① 图号台账\n\n"
           "| 图号 | 名称 | 用途 | 状态 |\n|---|---|---|---|\n"
           "| CHR-001 | 林晚 | 主角 | ✅ |\n\n"
           "## ①c 参考图档位\n\n| 集 | 角色档 | 场景档 | 触发原因 |\n|---|---|---|---|\n"
           "| 1 | R1 | S1 | 默认 |\n\n"
           "## ② 每段投喂清单\n\n| 顺序 | 图号 | 名称 | 控制什么 | 不控制什么 |\n"
           "|---|---|---|---|---|\n"
           "| Image 1 | CHR-001 | 林晚 | 脸型服制 | 表情 |\n")
    _write(os.path.join(project, "model", "ep-001.json"), "{}\n")

    data, migrated, notes = asset_list.migrate_from_wiring(project)
    assert migrated is True
    assert [it["code"] for it in data["items"]] == ["CHR-001"], data["items"]
    assert notes[0] == "已从接线单迁移 1 条资产", notes
    assert not [note for note in notes if "不合规" in note], notes
    assert not [note for note in notes if "图号 '图号'" in note], notes
    assert not [note for note in notes if "Image" in note], notes


def test_list_item_views_state_derivation(project):
    _write(os.path.join(project, "assets", "ref", "CHR-001_master.png"), "fake")
    data = _save(project, [
        _item("CHR-001", "character", "林晚", first_ep=1, episodes=[1, 3]),
        _item("SCN-001", "scene", "民政局门口", first_ep=1, episodes=[1]),
    ])
    views = asset_list.list_item_views(project, data, 3)
    by_code = {v["code"]: v for v in views}
    assert by_code["CHR-001"]["state"] == "inherited"
    assert by_code["CHR-001"]["inherit_from_ep"] == 1
    assert by_code["CHR-001"]["has_image"] is True
    assert by_code["SCN-001"]["state"] == "pending"
    assert by_code["SCN-001"]["inherit_from_ep"] is None


def test_mark_episode_appearances_only_appends(project):
    data = _save(project, [_item("CHR-001", "character", "林晚", description="清瘦")])
    changes = asset_list.mark_episode_appearances(project, 2, ["林晚", "没登记的人"])
    assert changes and "出场集 += 2" in changes[0], changes

    loaded = asset_list.load_list(project)
    item = loaded["items"][0]
    assert item["episodes"] == [1, 2]
    assert item["description"] == "清瘦" and item["name"] == "林晚"
    assert asset_list.mark_episode_appearances(project, 2, ["林晚"]) == [], "重复登记幂等"


