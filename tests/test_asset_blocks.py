# -*- coding: utf-8 -*-
"""T8 资产块自动补齐：以 04-素材接线单 为真源，CHR/SCN/PRP 缺块即补骨架。

要解决的现场（第 12 号项目第 1 集）：出分镜时接线单登记了 6 个图号
（CHR-001 叶飞 / CHR-002 张超 / CHR-003 两名灰衣弟子 / SCN-001 紫竹林 · 破晓 · 外 /
SCN-002 紫竹林空地 · 破晓 · 外 / PRP-001 长剑），但 assets 三个提示词文件里只有模板块，
于是 `drama_core.preflight` 判 6 条 FAIL「对不上 assets 里的任何块」，整份骨架被挡掉。

补块不是放宽校验，而是「缺块就补块」；补出来的 `{{TODO_*}}` 是**待填**标记，
所以再按阶段分档：
  · 出骨架（scaffold_model）→ allow_placeholders=True：待填只提醒，不拦骨架；
  · 生成视频提示词 / 编译 / 交付 → 默认 False：待填仍 FAIL。

本文件覆盖：
  A1  6 个缺块全部补出、只追加不覆盖、重复跑零写盘（函数级 + `_run` 级）；
  A2  已有同名实体不重复追加；
  A3  VOICE- / GRP- 之类不建图块；
  A4  补块后 preflight FAIL 总数为 0、WARN 出现「提示词待填」；只读预检零写盘；
  A5  场景提取读镜头 `place`，旧「action 里带【场景】」回退仍保留；
  另加：占位符分阶段（True→WARN / False→FAIL）、同一字段只报一条、
        同一角色两种写法不重复补块、补块角色块内不出现两个年龄、
        check_assets_lock 不因补块新增 FAIL、整份资产文件缺失不凭空造文件。

全程只碰临时目录，零真实模型调用、零真实子进程。
"""

import hashlib
import os
import re
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import build_assets  # noqa: E402
import build_h3  # noqa: E402
import check_assets_lock  # noqa: E402
import drama_core  # noqa: E402

GOLDEN = os.path.join(ROOT, "tests", "fixtures", "golden")
ASSET_FILES = ("人物提示词.md", "场景提示词.md", "道具提示词.md")
STUB_MARK = "（待填）"

CHAR_TEMPLATE = """# 人物提示词（所有角色都写在这一个文件里）

---

## 角色：示例角色（照它填，填完改名字和内容，或直接删掉）

原文依据：原著无外形描写，按画风卡 K01 3D 国漫半写实（参数组 P01）默认骨相补全

### 英文外观锁（Appearance Lock）

Ye Fei: a 24-year-old Chinese man, long black hair in a high ponytail.
"""

SCENE_TEMPLATE = """# 场景提示词（所有场景都写在这一个文件里）

---

## 场景：示例场景（照它填，填完改名字和内容，或直接删掉）

原文依据：原著无空间描写，五件事按剧情调度定死

### H3 空间句（英文，一句：空间结构与固定物件）

A narrow path runs east to west between two bamboo slopes.
"""

PROP_TEMPLATE = """# 道具提示词（所有关键道具都写在这一个文件里）

---

## 道具：示例道具（照它填，填完改名字和内容，或直接删掉）

### 提示词（1:1 · 1024×1024 · 纯白）

```text
dull silver ring on a pure white seamless background, 1:1
```

### H3 形制句（英文，一句：形制与材质）

A dull silver ring with a worn engraved character on its face.
"""

WIRING = """# 04-素材接线单（测试）

素材形态：M1

## ① 图号台账

| 图号 | 名称 | 用途 | 状态 | 别名 |
|---|---|---|---|---|
| CHR-001 | 叶飞 | 主角 | 待出图 | |
| CHR-002 | 张超 | 反派 | 待出图 | |
| CHR-003 | 两名灰衣弟子 | 群像 | 待出图 | |
| SCN-001 | 紫竹林 · 破晓 · 外 | 场景 | 待出图 | |
| SCN-002 | 紫竹林空地 · 破晓 · 外 | 场景 | 待出图 | |
| PRP-001 | 长剑 | 道具 | 待出图 | |
"""

EMPTY_WIRING = """# 04-素材接线单（测试）

素材形态：M1

## ① 图号台账

| 图号 | 名称 | 用途 | 状态 | 别名 |
|---|---|---|---|---|
"""


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------

def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _read(path):
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def _digest(path):
    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


def _snapshot(root):
    """目录内容指纹：相对路径 → sha256（只比内容，不比 mtime）。"""
    out = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            out[rel] = _digest(path)
    return out


def _make_project(root, wiring=WIRING):
    """最小项目：接线单 + 三个只有模板块的资产文件。"""
    project = os.path.join(str(root), "drama")
    _write(os.path.join(project, "04-素材接线单.md"), wiring)
    _write(os.path.join(project, "assets", "人物提示词.md"), CHAR_TEMPLATE)
    _write(os.path.join(project, "assets", "场景提示词.md"), SCENE_TEMPLATE)
    _write(os.path.join(project, "assets", "道具提示词.md"), PROP_TEMPLATE)
    return project


def _asset_paths(project):
    return {name: os.path.join(project, "assets", name) for name in ASSET_FILES}


def _block_text(text, kind, name):
    """按 `## 角色：名（待填）` 切出块正文（块名允许带注，比较时去掉括号）。"""
    heads = list(re.finditer(r"(?m)^##\s*(?:角色|场景|道具)[：:]\s*(.+?)\s*$", text))
    for i, m in enumerate(heads):
        clean = re.sub(r"[（(].*?[)）]", "", m.group(1)).strip()
        if clean != name:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        return text[m.start():end]
    return ""


def _anchor_fields(items):
    """anchor 诊断 → [(块名, 字段)]，用来查「同一字段是否只报一条」。"""
    out = []
    for d in items:
        m = re.search(r"(?:提示词待填：|缺 )([^（\n]+)", d["message"])
        field = (m.group(1) if m else d["message"]).strip()
        out.append(((d.get("location") or {}).get("block"), field))
    return out


def _wiring_fails(items):
    return [d for d in items if "对不上 assets 里的任何块" in d["message"]]


@pytest.fixture
def project(tmp_path):
    return _make_project(tmp_path)


@pytest.fixture
def golden_without_prop_block():
    """golden 完整项目，但删掉 PRP-001「半张旧字条」的块，制造「接线单有条目、assets 无块」。"""
    with tempfile.TemporaryDirectory(prefix="asset-blocks-golden-") as tmp:
        project = os.path.join(tmp, "drama")
        shutil.copytree(GOLDEN, project)
        path = os.path.join(project, "assets", "道具提示词.md")
        text = _read(path)
        _write(path, text[:text.find("## 道具：")])
        yield project


@pytest.fixture
def golden_without_scene_blocks():
    """golden 删掉全部场景块：SCN 在 used 里，补块后才会走到锚点门的占位符分支。"""
    with tempfile.TemporaryDirectory(prefix="asset-blocks-scene-") as tmp:
        project = os.path.join(tmp, "drama")
        shutil.copytree(GOLDEN, project)
        path = os.path.join(project, "assets", "场景提示词.md")
        text = _read(path)
        _write(path, text[:text.find("## 场景：")])
        yield project


# ---------------------------------------------------------------------------
# A1：6 个缺块全部补出，只追加、不覆盖；重复跑零写盘
# ---------------------------------------------------------------------------

def test_a1_stub_all_missing_blocks_append_only_and_idempotent(project):
    wiring_path = os.path.join(project, "04-素材接线单.md")
    paths = _asset_paths(project)
    originals = {name: _read(path) for name, path in paths.items()}
    wiring_before = _digest(wiring_path)

    entries = build_h3.parse_wiring_entries(project)
    assets = build_h3.parse_assets(project)

    added = build_assets._ensure_asset_blocks(project, entries, assets)

    codes = ["CHR-001", "CHR-002", "CHR-003", "SCN-001", "SCN-002", "PRP-001"]
    assert [code for code, _label in added] == codes, added

    char_text = _read(paths["人物提示词.md"])
    scene_text = _read(paths["场景提示词.md"])
    prop_text = _read(paths["道具提示词.md"])

    # 标题正确：主体名 + 待填标记（标记让 check_assets_lock 把补块识别为占位块）
    for head in ("## 角色：叶飞" + STUB_MARK, "## 角色：张超" + STUB_MARK,
                 "## 角色：两名灰衣弟子" + STUB_MARK):
        assert "\n" + head + "\n" in char_text, head
    for head in ("## 场景：紫竹林 · 破晓 · 外" + STUB_MARK,
                 "## 场景：紫竹林空地 · 破晓 · 外" + STUB_MARK):
        assert "\n" + head + "\n" in scene_text, head
    assert "\n## 道具：长剑" + STUB_MARK + "\n" in prop_text

    # 沿用已有图号，不新发号、不占号
    for code in codes:
        assert code in char_text + scene_text + prop_text, code
    assert "CHR-004" not in char_text and "SCN-003" not in scene_text
    assert "PRP-002" not in prop_text

    # 三个文件的模板块与说明原样保留：新文件必须以原文为前缀（只追加，不重写）
    assert char_text.startswith(originals["人物提示词.md"]), "人物提示词.md 的原有内容被改写了"
    assert scene_text.startswith(originals["场景提示词.md"]), "场景提示词.md 的原有内容被改写了"
    assert prop_text.startswith(originals["道具提示词.md"]), "道具提示词.md 的原有内容被改写了"
    assert "## 角色：示例角色" in char_text
    assert "## 场景：示例场景" in scene_text
    assert "## 道具：示例道具" in prop_text
    assert _digest(wiring_path) == wiring_before, "补块不该动接线单"

    # 补完能用与 preflight 同一个判据匹配上（块名带注，norm_name 会去掉括号）
    refreshed = build_h3.parse_assets(project)
    for code, label in entries:
        assert build_h3.match_key(label, refreshed), (code, label)

    # 幂等：第二次什么都不加、什么都不写
    hashes = {name: _digest(path) for name, path in paths.items()}
    second = build_assets._ensure_asset_blocks(
        project, build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))
    assert second == [], "第二次补块必须返回空"
    assert {name: _digest(path) for name, path in paths.items()} == hashes, \
        "第二次补块改动了资产文件"
    assert _digest(wiring_path) == wiring_before


def test_a1_run_path_stubs_and_reports(tmp_path):
    """走 `auto_stub_assets`（_run）也补得出来，并在 notes 里报出来。"""
    project = _make_project(tmp_path)
    entries = build_h3.parse_wiring_entries(project)
    assets = build_h3.parse_assets(project)

    notes = build_assets.auto_stub_assets(project, 1, [], entries, assets)

    assert any(note.startswith("已按接线单补齐资产块：") for note in notes), notes
    joined = "".join(_read(os.path.join(project, "assets", name)) for name in ASSET_FILES)
    for head in ("## 角色：叶飞", "## 角色：张超", "## 角色：两名灰衣弟子",
                 "## 场景：紫竹林 · 破晓 · 外", "## 场景：紫竹林空地 · 破晓 · 外",
                 "## 道具：长剑"):
        assert head + STUB_MARK in joined, (head, notes)

    # 再跑一次：不再报补块，文件内容不变
    before = {name: _digest(os.path.join(project, "assets", name)) for name in ASSET_FILES}
    notes = build_assets.auto_stub_assets(
        project, 1, [], build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))
    assert not any(note.startswith("已按接线单补齐资产块：") for note in notes), notes
    assert {name: _digest(os.path.join(project, "assets", name))
            for name in ASSET_FILES} == before


# ---------------------------------------------------------------------------
# A2：已有同名实体不重复追加
# ---------------------------------------------------------------------------

def test_a2_existing_block_is_not_duplicated(tmp_path):
    wiring = EMPTY_WIRING + "| CHR-001 | 叶飞 | 主角 | 待出图 | |\n"
    project = _make_project(tmp_path, wiring=wiring)
    char_path = os.path.join(project, "assets", "人物提示词.md")
    text = _read(char_path) + "\n## 角色：叶飞\n\n已有块，别再补。\n"
    _write(char_path, text)
    before = _digest(char_path)

    added = build_assets._ensure_asset_blocks(
        project, build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))

    assert added == []
    assert _read(char_path).count("## 角色：叶飞") == 1
    assert _digest(char_path) == before


# ---------------------------------------------------------------------------
# A3：VOICE- / GRP- 不生成图块
# ---------------------------------------------------------------------------

def test_a3_voice_and_group_entries_get_no_blocks(tmp_path):
    wiring = EMPTY_WIRING + (
        "| VOICE-001 | 叶飞 | assets/ref/voice-CHR-001.m4a | low, hoarse | 待录 |\n"
        "| GRP-001 | 灰衣弟子群 | 群像 | 待出图 | |\n")
    project = _make_project(tmp_path, wiring=wiring)
    before = {name: _digest(os.path.join(project, "assets", name)) for name in ASSET_FILES}

    # `VOICE-` 是 5 个字母，`build_h3.CODE_RE`（2~4 个字母）本来就不收它；
    # 这里再显式喂一遍，锁死「前缀白名单」这条判据（接线单脏数据/旧格式也不许建块）。
    entries = [("VOICE-001", "叶飞"), ("GRP-001", "灰衣弟子群")]
    parsed = build_h3.parse_wiring_entries(project)
    assert all(code in ("VOICE-001", "GRP-001") for code, _ in parsed), parsed

    added = build_assets._ensure_asset_blocks(project, entries, build_h3.parse_assets(project))

    assert added == []
    joined = "".join(_read(os.path.join(project, "assets", name)) for name in ASSET_FILES)
    assert "## 角色：叶飞" not in joined
    assert "## 角色：灰衣弟子群" not in joined
    assert {name: _digest(os.path.join(project, "assets", name))
            for name in ASSET_FILES} == before


def test_missing_asset_file_is_not_stubbed_into_existence(tmp_path):
    """整份资产文件不存在 = assets 还没开始：补块不得凭空造文件（assets 门必须保持 skipped）。"""
    project = _make_project(tmp_path)
    prop_path = os.path.join(project, "assets", "道具提示词.md")
    os.remove(prop_path)

    added = build_assets._ensure_asset_blocks(
        project, build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))

    assert not os.path.exists(prop_path), "整份文件缺失时不许补块造文件"
    assert ("PRP-001", "长剑") not in added
    assert ("CHR-001", "叶飞") in added, "已存在的文件照常补块"


# ---------------------------------------------------------------------------
# 同一角色两种写法（叶飞 / 叶飞 母图）不得补成两个块
# ---------------------------------------------------------------------------

def test_entity_core_dedup_keeps_one_block_per_identity(tmp_path):
    wiring = EMPTY_WIRING + (
        "| CHR-001 | 叶飞 | 主角 | 待出图 | |\n"
        "| CHR-004 | 叶飞 母图 | 主角母图 | 待出图 | |\n"
        "| CHR-002 | 张超 | 反派 | 待出图 | |\n")
    project = _make_project(tmp_path, wiring=wiring)

    added = build_assets._ensure_asset_blocks(
        project, build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))

    assert added == [("CHR-001", "叶飞"), ("CHR-002", "张超")], added
    text = _read(os.path.join(project, "assets", "人物提示词.md"))
    assert text.count("## 角色：叶飞" + STUB_MARK) == 1, "同一实体补出了两个块"
    assert "## 角色：张超" + STUB_MARK in text
    assert "叶飞 母图" not in text


# ---------------------------------------------------------------------------
# 补块角色块内不出现两个年龄（check_assets_lock 不因年龄判 FAIL）
# ---------------------------------------------------------------------------

def test_stub_char_blocks_have_single_age_and_no_age_fail(tmp_path):
    project = _make_project(tmp_path)
    build_assets.auto_stub_assets(
        project, 1, [],
        build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))

    text = _read(os.path.join(project, "assets", "人物提示词.md"))
    for name in ("叶飞", "张超", "两名灰衣弟子"):
        block = _block_text(text, "角色", name)
        assert block, name
        ages = set(re.findall(r"(\d{1,2})\s*岁", block))
        assert len(ages) <= 1, "%s 的块里出现多个年龄：%s" % (name, sorted(ages))

    # 骨架不编年龄：非特化角色不写具体数字；叶飞有原文依据（17 岁），也不与 20 岁并存
    assert "17 岁" in _block_text(text, "角色", "叶飞")
    assert "20 岁" not in _block_text(text, "角色", "叶飞")
    assert not re.search(r"\d{1,2}\s*岁", _block_text(text, "角色", "两名灰衣弟子"))

    issues = check_assets_lock.check_text(text, "人物提示词.md")
    age_fails = [msg for _code, level, msg in issues
                 if level == "FAIL" and ("多个年龄" in msg or "中英年龄" in msg)]
    assert not age_fails, age_fails


# ---------------------------------------------------------------------------
# 占位符分阶段：True → WARN，False → FAIL；同一字段只报一条
# ---------------------------------------------------------------------------

def test_placeholder_severity_by_stage(golden_without_scene_blocks):
    project = golden_without_scene_blocks

    before = _snapshot(project)
    drama_core.preflight(project, 1, auto_stub=True, allow_placeholders=True)
    assert _snapshot(project) != before, "auto_stub=True 必须把补块写进磁盘"

    strict = drama_core.preflight(project, 1, auto_stub=False)
    loose = drama_core.preflight(project, 1, auto_stub=False, allow_placeholders=True)

    strict_anchor = [d for d in strict if d["code"] == "preflight.anchor"]
    loose_anchor = [d for d in loose if d["code"] == "preflight.anchor"]

    assert strict_anchor, "默认（编译/出片阶段）必须把待填判 FAIL"
    assert loose_anchor, "骨架阶段也要给出提醒，不能静默"
    assert all(d["level"] == "FAIL" for d in strict_anchor), strict_anchor
    assert all(d["level"] == "WARN" for d in loose_anchor), loose_anchor
    assert all("提示词待填" in d["message"] for d in loose_anchor), loose_anchor

    # 同一字段只报一条：不得「缺 英文外观锁」+「还是占位符」双报
    for items in (strict_anchor, loose_anchor):
        fields = _anchor_fields(items)
        assert len(fields) == len(set(fields)), fields
        assert not any("还是占位符" in d["message"] for d in items), items


# ---------------------------------------------------------------------------
# A4：补块后 preflight FAIL 总数为 0；只读预检零写盘
# ---------------------------------------------------------------------------

def test_a4_auto_stub_clears_wiring_and_zero_fail(golden_without_scene_blocks):
    project = golden_without_scene_blocks

    read_only = drama_core.preflight(project, 1, auto_stub=False)
    assert _wiring_fails(read_only), \
        [d["message"] for d in read_only if d["level"] == "FAIL"]
    assert any(d["message"].startswith("接线单 SCN-001") for d in _wiring_fails(read_only))

    before = _snapshot(project)
    drama_core.preflight(project, 1, auto_stub=False)
    assert _snapshot(project) == before, "auto_stub=False 的只读预检不得写任何文件"

    after = drama_core.preflight(project, 1, auto_stub=True, allow_placeholders=True)
    assert not _wiring_fails(after), [d["message"] for d in _wiring_fails(after)]
    fails = [d for d in after if d["level"] == "FAIL"]
    assert fails == [], "补块 + 骨架阶段后不应再有 FAIL：%s" % [d["message"] for d in fails]
    assert any(d["level"] == "WARN" and "提示词待填" in d["message"] for d in after), \
        [d["message"] for d in after if d["level"] == "WARN"]
    assert any(d["level"] == "INFO" and "已按接线单补齐资产块" in d["message"]
               for d in after)

    text = _read(os.path.join(project, "assets", "场景提示词.md"))
    assert "## 场景：陆家祠堂" + STUB_MARK in text


def test_a4_prop_only_project_clears_wiring(golden_without_prop_block):
    """道具块缺失（PRP 不在本集 used）同样能被补掉，且不新增 FAIL。"""
    project = golden_without_prop_block

    read_only = drama_core.preflight(project, 1, auto_stub=False)
    assert any(d["message"].startswith("接线单 PRP-001") for d in _wiring_fails(read_only))

    after = drama_core.preflight(project, 1, auto_stub=True, allow_placeholders=True)
    assert not _wiring_fails(after)
    assert not [d for d in after if d["level"] == "FAIL"], \
        [(d["code"], d["message"]) for d in after if d["level"] == "FAIL"]
    assert "## 道具：半张旧字条" + STUB_MARK in _read(
        os.path.join(project, "assets", "道具提示词.md"))


# ---------------------------------------------------------------------------
# check_assets_lock：补块前后不得新增 FAIL（补块是占位，不是「已填好」）
# ---------------------------------------------------------------------------

def test_check_assets_lock_adds_no_fail_for_stub_blocks(project):
    before, _err = check_assets_lock.check_project(project)
    assert not [row for row in before if row[1] == "FAIL"], before

    build_assets.auto_stub_assets(
        project, 1, [],
        build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))

    after, _err = check_assets_lock.check_project(project)
    fails = [row for row in after if row[1] == "FAIL"]
    assert not fails, "补块不得让 check_assets_lock 新增 FAIL：%s" % (fails,)


def _golden_copy(tmp_path):
    project = os.path.join(str(tmp_path), "drama")
    shutil.copytree(GOLDEN, project)
    return project


def _remove_section(block, keyword):
    """删掉 `### 含 keyword` 的整节，制造一个真实块缺陷（A4/A6 都用得上）。"""
    match = re.search(r"(?m)^###[^\n]*" + re.escape(keyword) + r"[^\n]*\n[\s\S]*?(?=^###|\Z)",
                      block)
    assert match, "找不到节：%s" % keyword
    return block[:match.start()] + block[match.end():]


def test_check_assets_lock_ignores_stub_next_to_real_but_reports_real_fail(tmp_path):
    """真实块 + 骨架块共存：骨架块零贡献；真实块的缺陷仍然要报（两个方向各断一次）。"""
    project = _golden_copy(tmp_path)
    char_path = os.path.join(project, "assets", "人物提示词.md")
    text = _read(char_path)
    # 骨架块由 `_ensure_asset_blocks` 同款函数产出：标题「（待填）」+ 满篇 {{TODO_}}
    text = text.rstrip() + "\n" + build_assets._stub_char("CHR-009", "神秘人", pending=True)
    _write(char_path, text)

    issues, _err = check_assets_lock.check_project(project)
    assert not [row for row in issues if row[1] == "FAIL"], \
        "骨架块不得贡献 FAIL：%s" % (issues,)
    assert not any("神秘人" in msg for _code, _level, msg in issues)

    # 真实块造一个明确缺陷：删掉「林晚」的短锁（A4）
    start = text.find("## 角色：林晚")
    end = text.find("\n## ", start + 5)
    block = text[start:end if end != -1 else len(text)]
    broken = _remove_section(block, "短锁")
    _write(char_path, text[:start] + broken + (text[end:] if end != -1 else ""))

    issues, _err = check_assets_lock.check_project(project)
    fails = [row for row in issues if row[1] == "FAIL"]
    assert any("林晚" in msg and "短锁" in msg for _code, _level, msg in fails), fails
    assert not any("神秘人" in msg for _code, _level, msg in issues), "骨架块必须保持静默"


def test_stub_block_enters_check_after_todos_filled_without_renaming(tmp_path):
    """占位符全部换成真实内容后进入检查——判定看内容，不看标题「（待填）」。"""
    project = _make_project(tmp_path)
    char_path = os.path.join(project, "assets", "人物提示词.md")
    stub = build_assets._stub_char("CHR-001", "叶飞", pending=True)
    _write(char_path, _read(char_path).rstrip() + "\n" + stub)

    issues, _err = check_assets_lock.check_project(project)
    assert not any(code != "A7" and "叶飞" in msg
                   for code, _level, msg in issues), \
        "还有 {{TODO_ 时该块不判：%s" % (issues,)

    filled = re.sub(r"\{\{TODO_[^}]*\}\}", "filled real content", stub)
    assert "{{TODO_" not in filled
    text = _read(char_path).replace(stub, filled)
    _write(char_path, text)
    assert "## 角色：叶飞（待填）" in text, "本用例不允许靠改标题放行"

    issues, _err = check_assets_lock.check_project(project)
    assert any("叶飞（待填）" in msg for _code, _level, msg in issues), \
        "填完占位符后必须进入检查：%s" % (issues,)


def test_ensure_asset_blocks_stub_does_not_change_asset_gate_result(tmp_path):
    """入口一：`_ensure_asset_blocks` 补出的骨架块不改变 `check_project` 的 FAIL 数。"""
    project = _golden_copy(tmp_path)
    char_path = os.path.join(project, "assets", "人物提示词.md")
    text = _read(char_path)
    start = text.find("## 角色：陆时衍")
    nxt = text.find("\n## ", start + 5)
    _write(char_path, text[:start] + (text[nxt + 1:] if nxt != -1 else ""))

    before, _err = check_assets_lock.check_project(project)
    before_fails = [row for row in before if row[1] == "FAIL"]

    added = build_assets._ensure_asset_blocks(
        project, build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))
    assert ("CHR-002", "陆时衍") in added, added

    after, _err = check_assets_lock.check_project(project)
    after_fails = [row for row in after if row[1] == "FAIL"]
    assert len(after_fails) == len(before_fails), (before_fails, after_fails)
    assert not any("陆时衍（待填）" in msg for _code, _level, msg in after)


def test_mint_stub_does_not_change_asset_gate_result(tmp_path, monkeypatch):
    """入口二：`_mint` 补出的骨架块（标题不带「待填」）同样不改变 FAIL 数。"""
    project = _golden_copy(tmp_path)
    monkeypatch.setattr(build_assets, "auto_format_asset_files", lambda _project: [])

    before, _err = check_assets_lock.check_project(project)
    before_fails = [row for row in before if row[1] == "FAIL"]

    shots = [{"lines": [("神秘人", "平", "你是谁")], "place": "客厅 · 日 · 内"}]
    notes = build_assets.auto_stub_assets(
        project, 1, shots,
        build_h3.parse_wiring_entries(project), build_h3.parse_assets(project))
    assert any("＋ CHR-003" in note for note in notes), notes
    char_text = _read(os.path.join(project, "assets", "人物提示词.md"))
    assert "## 角色：神秘人\n" in char_text, "`_mint` 的块标题不带「待填」"

    after, _err = check_assets_lock.check_project(project)
    after_fails = [row for row in after if row[1] == "FAIL"]
    assert len(after_fails) == len(before_fails), (before_fails, after_fails)
    assert not any("神秘人" in msg for _code, _level, msg in after)


# ---------------------------------------------------------------------------
# A5：场景提取改读镜头 `place` 字段；旧 action 回退仍保留
# ---------------------------------------------------------------------------

def test_a5_scene_extracted_from_place_field(tmp_path):
    project = _make_project(tmp_path, wiring=EMPTY_WIRING)
    shots = [
        {"no": 1, "dur": 4.0, "place": "紫竹林",
         "action": "叶飞拔剑指向张超", "lines": [("张超", "", "让开")]},
    ]

    build_assets.auto_stub_assets(project, 1, shots,
                                  build_h3.parse_wiring_entries(project),
                                  build_h3.parse_assets(project))

    scene_text = _read(os.path.join(project, "assets", "场景提示词.md"))
    wiring_text = _read(os.path.join(project, "04-素材接线单.md"))
    assert "\n## 场景：紫竹林\n" in scene_text, scene_text
    assert "| SCN-001 | 紫竹林 |" in wiring_text, wiring_text


def test_a5_action_fallback_still_works(tmp_path):
    """没有 place 的旧格式（action 里带【场景】）仍能补出台账——旧回退不许删。"""
    project = _make_project(tmp_path, wiring=EMPTY_WIRING)
    shots = [
        {"no": 1, "dur": 4.0, "action": "【场景】藏经阁 · 夜 · 内\n叶飞翻书",
         "lines": [("张超", "", "谁在那里")]},
    ]

    build_assets.auto_stub_assets(project, 1, shots,
                                  build_h3.parse_wiring_entries(project),
                                  build_h3.parse_assets(project))

    assert "\n## 场景：藏经阁\n" in _read(os.path.join(project, "assets", "场景提示词.md"))