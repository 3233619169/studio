# -*- coding: utf-8 -*-
"""test_build_h3_group.py — 群像卡（GRP）在装配器里的三件事。

为什么单独一个文件：`GRP-` 是「一群人」，不是一个人。装配器此前只认 CHR/SCN/PRP 三种前缀，
GRP 会掉进「不是 SCN/PRP 就当 CHR」的兜底：
  · 要求它补英文外观锁 + 音色三元组（群像卡没有这两栏），还会往 `人物提示词.md` 补脚手架；
  · 闭口证据句套 `her/his/the boy's` 这类个体所有格；
  · `parse_assets` 里 `## 群像：林晚` 会把同名 `## 角色：林晚` 覆盖掉（kind 变 group、lock 清空）。
本文件的三条用例分别盯住：①不报锚点、按群体描述；②同名并存、角色锁不被清空；③既有
character/scene/prop 的解析结果一个字节都不变。

全程零模型、零网络；所有落盘都在 `tmp_path` 的 golden 副本里，不写被比较的金样例。
"""

import hashlib
import json
import os
import shutil
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import build_assets   # noqa: E402
import build_h3       # noqa: E402

GOLDEN = os.path.join(_HERE, "fixtures", "golden")

# golden ep1-3 的投喂基线（`render()` 对无 GRP 的稿子必须逐字节不变）
GOLDEN_SHA = {
    1: "116a4470da745187363393e73ea9084009f71592367bd0eb1785eb585b8e242c",
    2: "0f17b0bda9f66528647be18f9952558de794778094a635f6b7377d3e25f70408",
    3: "52e4d66ee08987a1262cf0df3f244073035d84d8708c493369d1108da90fe359",
}


def _copy_golden(tmp_path):
    dst = str(tmp_path / "drama")
    shutil.copytree(GOLDEN, dst)
    return dst


def _add_group(project, name="宋府家丁", code="GRP-001"):
    """在项目里补一张填好的群像卡 + 接线单登记（模拟 build_assets 的补块产物）。"""
    block = build_assets._stub_group(code, name).replace(
        "{{TODO_GROUP_%s}}" % code,
        "合影与远景格不刻画个体五官；零文字、零标签、零水印。")
    with open(os.path.join(project, "assets", "群像提示词.md"), "w",
              encoding="utf-8", newline="\n") as handle:
        handle.write("# 群像提示词\n" + block)
    with open(os.path.join(project, "04-素材接线单.md"), "a",
              encoding="utf-8", newline="\n") as handle:
        handle.write("\n| %s | %s | 群像卡：锁统一制式与人数带 | ⏳ 待出 | | | "
                     "统一制式、人数带 | 个体长相 |\n" % (code, name))


def _set_subject(project, ep, shot_no, code):
    """把某镜的主体改成群像图号，并把动作位换成中性群像句（原句是主角的 her/她）。"""
    path = os.path.join(project, "model", "ep-%03d.json" % ep)
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    shot = data["shots"][str(shot_no)]
    shot["subject"] = code
    shot["start"] = "advance up the stone steps in one line"
    shot["change"] = "the front rank halts and the line compresses shoulder to shoulder"
    shot["stop"] = "halt below the open hall doors"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# ① 群像当主体：不报英文锚点、按群体描述、不往人物卡补脚手架
# ---------------------------------------------------------------------------

def test_grp_subject_renders_without_character_anchors(tmp_path):
    project = _copy_golden(tmp_path)
    _add_group(project)
    person_path = os.path.join(project, "assets", "人物提示词.md")
    with open(person_path, encoding="utf-8") as handle:
        person_before = handle.read()

    _set_subject(project, 1, 1, "GRP-001")
    text, _notes, err = build_h3.render(project, 1, allow_write=False)

    assert err == "", "群像当主体不该装配失败：%s" % err
    assert "英文锚点" not in err, "群像卡没有英文外观锁/音色句，不该报缺锚"
    # 定义行按「群体」写：一句确定性英文，不读 lock/voice
    assert "a uniform group whose members share one costume" in text, text[:800]
    # Role 行说清这张参考图锁的是制式，不是个体脸
    assert "locks the uniform of" in text
    assert "locks the appearance of <Subject 4>" not in text
    # 不往人物提示词里补群像脚手架（群像走独立文件）
    with open(person_path, encoding="utf-8") as handle:
        person_after = handle.read()
    assert person_after == person_before, "群像不该改写 assets/人物提示词.md"
    assert "{{TODO_LOCK_GRP-001}}" not in person_after

    # 闭口证据句用群体所有格，不套个体性别
    assets = build_h3.parse_assets(project)
    name_of = {"GRP-001": "宋府家丁"}
    assert build_h3._onscreen_possessive("GRP-001", name_of, assets) == "the group's"
    assert build_h3._onscreen_possessive("CHR-001", {"CHR-001": "林晚"}, assets) in (
        "her", "his", "their"), "角色的所有格行为必须保持不变"


# ---------------------------------------------------------------------------
# ② 同名群像 + 角色：两个条目都在，角色锁不被清空
# ---------------------------------------------------------------------------

def test_group_and_character_can_share_a_name(tmp_path):
    project = _copy_golden(tmp_path)
    _add_group(project, name="林晚")          # 与 golden 的角色「林晚」同名

    assets = build_h3.parse_assets(project)
    assert "林晚" in assets and "群像:林晚" in assets, sorted(assets)
    assert assets["林晚"]["kind"] == "person"
    assert assets["林晚"]["lock"].strip().startswith("Lin Wan:"), assets["林晚"]["lock"][:80]
    assert assets["群像:林晚"]["kind"] == "group"

    # 分镜没引用群像 → 投喂仍与基线逐字节一致（同名不覆盖的直接证据）
    text, _notes, err = build_h3.render(project, 1, allow_write=False)
    assert err == "", err
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == GOLDEN_SHA[1]


# ---------------------------------------------------------------------------
# ③ 加群像文件不改变既有 character/scene/prop 的解析结果
# ---------------------------------------------------------------------------

def test_adding_group_file_keeps_existing_entries_identical(tmp_path):
    project = _copy_golden(tmp_path)
    before = build_h3.parse_assets(project)
    _add_group(project)
    after = build_h3.parse_assets(project)

    for key, value in before.items():
        assert key in after, "加群像后丢了既有条目：%s" % key
        assert after[key] == value, "既有条目被群像改动：%s" % key
    # 新增的键只允许是群像的独立命名空间
    added = set(after) - set(before)
    assert added == {"群像:宋府家丁"}, added

    for ep in (1, 2, 3):
        text, _notes, err = build_h3.render(project, ep, allow_write=False)
        assert err == "", err
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == GOLDEN_SHA[ep]