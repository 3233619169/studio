# -*- coding: utf-8 -*-
"""test_board_group.py — 故事板「群战 8/9 格」的真实稿端到端验证。

为什么单独一个文件：`board_tier(combat, chr_count)` 的 8/9 格此前只有纯函数断言
（`build_h3 --self-test`），金样例（golden）里没有群战稿，所以「打戏集 + 段内 3/4 人同框
→ 8/9 格」这条端到端链路从没被真稿跑过。本文件补的就是这段：

- fixture：`tests/fixtures/combat-group/`
  · 第 1 集标题「血战破门（打戏）」（`check_script.FIGHT_MARKER_RE` 同口径）；
  · 2 段 / 18 镜 / 52 秒；段 1 是 9 镜 3 个 CHR 主体（→ 群战 8 格），
    段 2 是 9 镜 4 个 CHR 主体（→ 群战 9 格）；
  · 契约由 `drama_core.scaffold_model` 走真实管线生成（preflight → plan_groups →
    validate_groups），判断位由 `make_fixture.py` 一次填满，并用
    `shot_contract.shot_issues` + `preflight` + `render()` 三重复查后才落盘。
- 断言：段 1 = 8 格 / 段 2 = 9 格；每格五要素；七态相位覆盖；段缝（出口帧→下段入口帧）
  与景别落差；故事板只落 `previs/`、不进 `prompts/`、不混进 `render()` 的投喂正文。

全程零模型、零网络、不写被比较的 golden 目录（需要落盘的用例都在临时副本里跑）。
"""

import json
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import build_h3          # noqa: E402
import drama_core        # noqa: E402
import shot_contract     # noqa: E402
import video_model       # noqa: E402

FIXTURE = os.path.join(_HERE, "fixtures", "combat-group")
GOLDEN = os.path.join(_HERE, "fixtures", "golden")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _board():
    text, notes, err = build_h3.render_board(FIXTURE, 1)
    assert err == "", err
    return text, notes


def _segment_block(text, gi):
    """取第 gi 段（1 基）的 markdown 块：从 `## 段 gi` 到下一个 `## 段` 或文末。"""
    blocks = re.split(r"(?m)^## 段 ", text)
    heads = re.findall(r"(?m)^## 段 (\d+)", text)
    assert heads == [str(i) for i in range(1, len(blocks))], heads
    return "## 段 " + blocks[gi]


def _panel_rows(block):
    """→ [[格, 相位, 镜, 景别, 机位, 主体, 画面基准], …]（只取故事板表格数据行）。"""
    rows = []
    for line in block.splitlines():
        if not line.startswith("| ") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 7 and cells[0].isdigit():
            rows.append(cells)
    return rows


# ───────────────────────── 夹具本身：真稿，不是手搓的假模型 ─────────────────────────

def test_combat_fixture_passes_real_pipeline_gates():
    """契约走 scaffold → plan_groups → validate_groups 的真实路径，且各门零 FAIL。"""
    shots, _place, err = build_h3.collect_shots(FIXTURE, 1)
    assert err == ""
    model, merr = drama_core.load_model(FIXTURE, 1)
    assert merr == "" and model["segments"] == [9, 9]

    rule = video_model.read_video_model(FIXTURE)
    groups, _notes, perr = build_h3.plan_groups(shots, model["segments"], rule)
    assert perr == ""
    assert [len(g) for g in groups] == [9, 9]
    hard, _soft = build_h3.validate_groups(groups, rule)
    assert hard == [], hard

    # 每镜契合规（段末镜必须填 end_frame；远景档不许写五官；start 必须动词开头）
    wiring, order = build_h3.parse_wiring(FIXTURE)
    bad = []
    for gi, group in enumerate(groups, 1):
        for si, s in enumerate(group, 1):
            slot = model["shots"].get(str(s["no"]))
            code = build_h3.resolve_code((slot or {}).get("subject"), wiring, order)
            person = None if not code else not code.startswith(("SCN", "PRP"))
            for level, msg in shot_contract.shot_issues(
                    s["no"], slot, s["facts"], seg_last=(si == len(group)), person=person):
                if level == "FAIL":
                    bad.append("[段 %d] %s" % (gi, msg))
    assert bad == [], "\n".join(bad)

    # preflight 零 FAIL（只读，auto_stub=False 不写盘）
    fails = [d for d in drama_core.preflight(
        FIXTURE, 1, model["segments"], auto_stub=False) if d["level"] == "FAIL"]
    assert fails == [], "\n".join(d["message"] for d in fails)

    # render() 能装配（它比 render_board 更严：逐镜契约 + 段末 end_frame 全查）
    _text, _notes, rerr = build_h3.render(FIXTURE, 1, allow_write=False)
    assert rerr == "", rerr


def test_fixture_is_combat_episode_with_3_and_4_char_subjects():
    """打戏判定同源，且两段的角色主体数正是 3 / 4——8/9 格的分支依据。"""
    from check_script import FIGHT_MARKER_RE
    assert FIGHT_MARKER_RE.search(build_h3.episode_title(FIXTURE, 1))

    contract, cerr = build_h3.load_contract(FIXTURE, 1)
    assert cerr == ""
    combat, why = build_h3.board_is_combat(FIXTURE, 1, contract)
    assert combat is True and "（打戏）" in why

    shots, _p, _e = build_h3.collect_shots(FIXTURE, 1)
    groups, _n, _e = build_h3.plan_groups(
        shots, contract["segments"], video_model.read_video_model(FIXTURE))
    wiring, order = build_h3.parse_wiring(FIXTURE)
    counts = []
    for group in groups:
        codes, _scene = build_h3.subjects_for(group, wiring, order, contract)
        counts.append(len([c for c in codes if c.startswith("CHR")]))
    assert counts == [3, 4], counts


# ───────────────────────── 格数与判类依据 ─────────────────────────

def test_segment_panel_counts_and_tier_reason_are_8_and_9():
    """段 1 = 8 格、段 2 = 9 格；判类依据文字与 board_tier 同一句。"""
    text, _notes = _board()
    seg1, seg2 = _segment_block(text, 1), _segment_block(text, 2)

    assert seg1.splitlines()[0] == "## 段 1 · 27s · 陆家祠堂 · 群战（3 人） · 8 格（2×4 八宫格）"
    assert seg2.splitlines()[0] == (
        "## 段 2 · 25s · 林宅院墙 · 群战（4 人） · 9 格（3×3 九宫格（故事板九格，不是场景九宫格））")

    assert len(_panel_rows(seg1)) == 8
    assert len(_panel_rows(seg2)) == 9

    assert "判类依据：%s；" % build_h3.board_tier(True, 3)[2] in seg1
    assert "判类依据：%s；" % build_h3.board_tier(True, 4)[2] in seg2
    assert build_h3.board_tier(True, 3)[1] == 8
    assert build_h3.board_tier(True, 4)[1] == 9


# ───────────────────────── 每格五要素 + 七态相位 ─────────────────────────

def test_every_panel_has_five_elements_and_phases_cover_seven_states():
    """每格都有 格号/相位/镜/景别/机位/主体；相位序列 = BOARD_PHASES 的群战序列。"""
    text, _notes = _board()
    for gi, kind in ((1, "群8"), (2, "群9")):
        rows = _panel_rows(_segment_block(text, gi))
        assert len(rows) == len(build_h3.BOARD_PHASES[kind]) == build_h3.board_tier(True, 2 + gi)[1]

        # 格号连续
        assert [int(r[0]) for r in rows] == list(range(1, len(rows) + 1))

        # 相位：中文 + 英文枚举成对出现，且顺序与 BOARD_PHASES 完全一致
        phases = [r[1].split()[0] for r in rows]
        assert phases == list(build_h3.BOARD_PHASES[kind]), phases
        for r in rows:
            cn, en = r[1].split()
            assert build_h3.BOARD_PHASE_EN[cn] == en

        # 七态动作相位全覆盖（8 格里有重复的「接触」，9 格里「接触/结果」各两次）
        assert set(phases) == set(build_h3.BOARD_PHASE_EN), sorted(set(phases))

        for r in rows:
            assert r[2].startswith("镜"), r            # 镜
            assert re.match(r"^\S.* / \S.*$", r[3]), r  # 景别（中文 / 英文）
            assert r[4], r                             # 机位（平视也给「平视（默认）」）
            assert r[5].startswith("CHR"), r           # 主体（人物主体优先，SCN 不冒人）
            assert r[6], r                             # 画面基准（契约原文，不空）


# ───────────────────────── 段缝：出口帧 → 下段首格 ─────────────────────────

def test_seam_links_seg1_exit_frame_to_seg2_entry_frame():
    """段 1 末格出口帧 = 段 2 首格入口帧，并写出景别落差。"""
    text, _notes = _board()
    seg1, seg2 = _segment_block(text, 1), _segment_block(text, 2)
    contract, _err = build_h3.load_contract(FIXTURE, 1)

    last1 = contract["shots"]["9"]
    first2 = contract["shots"]["10"]

    # 段 1 末格：出口 EXIT，且画面基准带契约 end_frame（末帧回流锚）
    exit_row = _panel_rows(seg1)[-1]
    assert exit_row[1] == "出口 EXIT"
    assert "末帧：" + last1["end_frame"] in exit_row[6]
    assert "未完成动作=" + last1["end_frame"] in seg1

    # 段 2 首格：入口帧声明承接段 1，首格画面基准 = 契约 shot10.start
    assert "**入口帧**：承接段 1 出口帧" in seg2
    entry_row = _panel_rows(seg2)[0]
    assert entry_row[1] == "起始 START"
    assert entry_row[6] == first2["start"]

    # 景别落差：段 1 末镜「中景」(中/2) → 段 2 首镜「全景」(全/1)，1 级
    assert ("**段缝（出口帧 → 段 2 首格）**：本段出口「中景」→ 下段首格「全景」；"
            "景别落差 **1 级（相邻档，常规）**。") in seg1
    assert "**段缝（剧终）**" in seg2

    # 与纯函数同源：同一个等级表算出来必须一样
    gap, gap_txt = build_h3.board_size_gap("中", "全")
    assert gap == 1 and "相邻档" in gap_txt


# ───────────────────────── 只落 previs/，不进 prompts/，不混进 render() ─────────────────────────

def test_board_writes_only_previs_and_never_into_prompts_or_render_output():
    """落盘只写 `previs/ep-001.md`；`render()` 正文里没有故事板（形态 E：不进投喂）。"""
    tmp = tempfile.mkdtemp()
    try:
        project = os.path.join(tmp, "combat-group")
        shutil.copytree(FIXTURE, project)
        shutil.rmtree(os.path.join(project, "previs"), ignore_errors=True)

        # 只读装配不落盘
        pre, _n, err = build_h3.render_board(project, 1, allow_write=False)
        assert err == ""
        assert not os.path.exists(os.path.join(project, build_h3.BOARD_DIR))

        path, notes, werr = build_h3.write_board(project, 1)
        assert werr == "" and notes == []
        assert path == build_h3.board_path(project, 1)
        assert _read(path) == pre

        # 只多 previs/ 一个目录，prompts/ 一个字节都没被创建
        assert not os.path.exists(os.path.join(project, "prompts"))
        assert os.path.exists(os.path.join(project, build_h3.BOARD_DIR, "ep-001.md"))

        # 投喂稿正文里没有故事板：既没有段级格表，也没有故事板标题
        rendered, _rn, rerr = build_h3.render(project, 1, allow_write=False)
        assert rerr == ""
        assert "故事板" not in rendered
        assert "| 格 | 相位 |" not in rendered
        assert "群战（3 人）" not in rendered
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_golden_render_is_byte_identical_after_board_feature():
    """回归护栏：故事板是并列产物，golden ep1-3 的编译结果必须逐字节不变。"""
    tmp = tempfile.mkdtemp()
    try:
        project = os.path.join(tmp, "golden")
        shutil.copytree(GOLDEN, project)
        for ep in (1, 2, 3):
            model, merr = drama_core.load_model(project, ep)
            assert merr == ""
            if "_context" not in model:
                # The third historical fixture predates source context; compile cannot invent it.
                before = _read(drama_core.model_path(project, ep))
                ok, diags, _ = drama_core.compile_model(project, ep, model)
                assert not ok and any(d.get("code") == "h3.stale" for d in diags), diags
                assert _read(drama_core.model_path(project, ep)) == before
                _, error, _ = drama_core.scaffold_model(project, ep, model["segments"])
                assert not error, error
                skeleton, error = drama_core.load_model(project, ep)
                assert not error
                model["_context"] = skeleton["_context"]
                model.setdefault("_meta", {})["segment_sources"] = skeleton["_meta"]["segment_sources"]
                drama_core.write_atomic(drama_core.model_path(project, ep),
                                        json.dumps(model, ensure_ascii=False))
            shots, _place, error = build_h3.collect_shots(project, ep)
            assert not error
            stale = drama_core.stale_model_fields(model, shots)
            assert all(field.startswith("_meta.segment_sources.") for field in stale), stale
            drama_core._stamp_segment_sources(model)
            drama_core.write_atomic(drama_core.model_path(project, ep), json.dumps(model, ensure_ascii=False))
            ok, diags, target = drama_core.compile_model(project, ep, model)
            fails = [d["message"] for d in diags if d["level"] == "FAIL"]
            assert ok, "\n".join(fails)
            with open(target, "rb") as f:
                new = f.read()
            with open(os.path.join(GOLDEN, "prompts", "ep-%03d.md" % ep), "rb") as f:
                old = f.read()
            assert new == old, "第 %d 集编译产物变了（故事板不得影响 render）" % ep
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

# ───────────────────────── 群像人数带：group_headcount（卡片 ⑤ 的下限，不是上限） ─────────────────────────

def test_group_headcount_takes_band_lower_bound():
    """「3~5 人」「同框 3~5 人，最多 10 人」都取下限 3；分隔符兼容 ~/～/-/至。"""
    cases = [
        ("3~5 人", 3),
        ("同框 3~5 人，最多 10 人，不许排成方阵。", 3),   # 上限是容量，不是在场人数
        ("同框 8～12 人", 8),                             # 全角波浪号
        ("5至9人", 5),                                    # 「至」
        ("6-10 人", 6),                                   # 半角连字符
        ("10 ~ 14 人", 10),                               # 两位数下限
    ]
    for raw, want in cases:
        assets = {build_h3.group_key("家丁"): {"kind": "group", "headcount": raw}}
        got = build_h3.group_headcount(assets, "家丁", "GRP-001")
        assert got == want, (raw, got, want)


def test_group_headcount_falls_back_when_band_missing_or_empty():
    """卡片残缺（缺 headcount / 空串 / 无人数带）→ GROUP_HEADCOUNT_FALLBACK，不退化成 0 人。"""
    fallback = build_h3.GROUP_HEADCOUNT_FALLBACK
    assert fallback == 3, fallback

    for entry in ({}, {"kind": "group", "headcount": ""},
                  {"kind": "group", "headcount": "⑤ 数量与密度基准：（未填）"}):
        assets = {build_h3.group_key("家丁"): entry}
        assert build_h3.group_headcount(assets, "家丁", "GRP-001") == fallback, entry


def test_group_headcount_zero_band_and_negative_band_follow_implementation():
    """锁定实现行为（不是理想语义）：

    - 「0~4 人」下限 0 → 返回 0（`board_tier` 随即按「没有额外在场人数」处理）；
    - 负数人数带不是合法卡片，`GROUP_HEADCOUNT_RE` 的 `\\d+` 认不出负数 → 落兜底 3。
    这里只锁定现状，避免以后改解析时悄悄漂移；负数「应该」算 0 是产品语义问题，
    由 group_headcount 的实现决定，测试不在生产逻辑未改前替它下结论。
    """
    zero = {build_h3.group_key("家丁"): {"kind": "group", "headcount": "0~4 人"}}
    assert build_h3.group_headcount(zero, "家丁", "GRP-001") == 0

    neg = {build_h3.group_key("家丁"): {"kind": "group", "headcount": "-3~-1 人"}}
    assert build_h3.group_headcount(neg, "家丁", "GRP-001") == build_h3.GROUP_HEADCOUNT_FALLBACK


def test_parse_assets_extracts_group_headcount_from_card_file(tmp_path):
    """真资产文件里 ⑤ 是裸行（不在 `###` 小节内），parse_assets 必须收进 headcount。"""
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "群像提示词.md").write_text(
        "# 群像提示词（群像格数样例）\n\n"
        "## 群像：家丁\n\n"
        "① 形态：横排三人一组，可扩为两排\n"
        "② 制式：玄黑短褂、同色头巾，制式统一\n"
        "⑤ 数量与密度基准：同框 3~5 人，最多 10 人，不排方阵\n\n"
        "### 短锁（英文，≤20 词：统一制式）\n"
        "Household guards in identical dark coats and headcloths.\n",
        encoding="utf-8")

    assets = build_h3.parse_assets(str(tmp_path))
    entry = assets[build_h3.group_key("家丁")]
    assert entry["kind"] == "group"
    assert "3~5 人" in entry["headcount"]
    assert build_h3.group_headcount(assets, "家丁", "GRP-001") == 3


# ───────────────────────── 判类：群像计入在场人数后的 8/9 格分支 ─────────────────────────

def test_board_tier_counters_group_as_present_people():
    """群像不是 1 个人：人数带下限计入 `people = chr_count + group_headcount`。"""
    # 群像单独成段（0 CHR）的打戏：3 人群像 → 8 格，而不是「打」6 格
    kind, panels, why = build_h3.board_tier(True, 0, 3)
    assert (kind, panels) == ("群8", 8)
    assert "群像 3 人" in why and "0 名角色主体" in why and "＝ 3 人同框" in why

    # 3 CHR + 3 人群像 = 6 人同框 → 9 格（不是 3 CHR 的 8 格）
    kind, panels, why = build_h3.board_tier(True, 3, 3)
    assert (kind, panels) == ("群9", 9)
    assert "群像 3 人" in why and "3 名角色主体" in why and "＝ 6 人同框" in why

    # 1 CHR + 2 人群像 = 3 人，刚好踩「≥3 人同框＝群戏」阈值
    kind, panels, why = build_h3.board_tier(True, 1, 2)
    assert (kind, panels) == ("群8", 8)
    assert "群像 2 人" in why and "＝ 3 人同框" in why


def test_board_tier_default_and_non_combat_branches_unchanged_by_group():
    """默认参数 / 文戏 / 人数不足 / 负数输入都不因群像参数而改变原有判类。"""
    # 纯 CHR 调用（老签名）逐字不变
    assert build_h3.board_tier(True, 3) == (
        "群8", 8, "打戏集 + 本段 3 名角色主体（≥3 人同框＝群戏）→ 群战 8 格")
    assert build_h3.board_tier(True, 4)[:2] == ("群9", 9)

    # 打戏但人数不足 3（0 CHR + 0 群像）→ 仍是「打」6 格；group_headcount 默认值不得破坏这条
    assert build_h3.board_tier(True, 0) == (
        "打", 6, "集标题带「（打戏）」→ 打戏 6 格，本段 0 名角色主体")
    assert build_h3.board_tier(True, 0, 0) == build_h3.board_tier(True, 0)
    assert build_h3.board_tier(True, 0, 2)[:2] == ("打", 6)   # 2 人不够群戏阈值

    # 文戏：即使有 3 人群像也不按动作相位拆 8 格，仍 4 格
    kind, panels, why = build_h3.board_tier(False, 0, 3)
    assert (kind, panels) == ("文", 4)
    assert "群像 3 人" in why and "非打戏不按动作相位拆格" in why

    # board_tier 对负数群像人数做 clamp：等价于 0（不因脏输入误升 8 格）
    assert build_h3.board_tier(True, 0, -3) == build_h3.board_tier(True, 0)
    assert build_h3.board_tier(True, 3, -3) == (
        "群8", 8, "打戏集 + 本段 3 名角色主体（≥3 人同框＝群戏）→ 群战 8 格")


# ───────────────────────── 端到端：真实 render_board 接线（方案 A：临时副本改造） ─────────────────────────

_ROLE_LINE_RE = re.compile(r"^(?:沈砺|林晚|陆时衍|唐九)[：:]")


def _group_fixture(tmp_path):
    """复制真实 fixture 到 tmp_path，只做「加一张群像卡 + 接线 + 改主体」的最小改造。

    改造点（全部在临时副本内，不动被金样例/其它用例共用的 `FIXTURE`）：
    1. 新增 `assets/群像提示词.md`（⑤：同框 3~5 人 → 人数带下限 3）；
    2. `04-素材接线单.md` 登记 GRP-001 家丁；
    3. 契约：第 1 段 9 镜全部主体 → GRP-001（群像单独成段）；第 2 段镜 14/16 → GRP-001
       （使第 2 段 = 3 CHR + 1 GRP）；
    4. 剧本：第 1 段台词说话人 → 家丁（群像单独成段的唯一主体）；镜 15 的沈砺台词 → 家丁
       （与契约把镜 14/16 改成群像配套，让第 2 段正好剩 3 个 CHR 主体）。
    段长/镜数/集标题都不动，所以 2 段 × 9 镜的段边界与原 fixture 完全一致。
    """
    project = str(tmp_path / "combat-group-groupcard")
    shutil.copytree(FIXTURE, project)
    shutil.rmtree(os.path.join(project, "previs"), ignore_errors=True)

    with open(os.path.join(project, "assets", "群像提示词.md"), "w", encoding="utf-8") as f:
        f.write("# 群像提示词（群战样例）\n\n"
                "## 群像：家丁\n\n"
                "① 形态：横排三人一组，可扩为两排\n"
                "② 制式：玄黑短褂、同色头巾，制式统一\n"
                "⑤ 数量与密度基准：同框 3~5 人，最多 10 人，不排方阵\n\n"
                "### 短锁（英文，≤20 词：统一制式）\n"
                "Household guards in identical dark coats and headcloths.\n")

    wiring_path = os.path.join(project, "04-素材接线单.md")
    wiring = _read(wiring_path)
    wiring = wiring.replace(
        "| PRP-001 | 断刃 |",
        "| GRP-001 | 家丁 | 投 H3：统一制式，不锁个体五官 | ✅ |\n| PRP-001 | 断刃 |", 1)
    wiring = wiring.replace(
        "| Image 7 | PRP-001 | 断刃 |",
        "| Image 7 | GRP-001 | 家丁 | 统一制式 | 个体五官 |\n"
        "| Image 8 | PRP-001 | 断刃 |", 1)
    assert wiring.count("GRP-001") == 2, wiring
    with open(wiring_path, "w", encoding="utf-8") as f:
        f.write(wiring)

    contract_path = os.path.join(project, "model", "ep-001.json")
    with open(contract_path, encoding="utf-8") as f:
        contract = json.load(f)
    for no in list(range(1, 10)) + [14, 16]:
        contract["shots"][str(no)]["subject"] = "GRP-001"
    with open(contract_path, "w", encoding="utf-8") as f:
        json.dump(contract, f, ensure_ascii=False, indent=2)

    script_path = os.path.join(project, "scripts", "ep-001.md")
    script = _read(script_path)
    rewritten, shot = [], None
    for line in script.splitlines():
        m = re.match(r"^【镜\s*(\d+)】", line.strip())
        if m:
            shot = int(m.group(1))
        if shot in set(range(1, 10)) | {15}:
            line = _ROLE_LINE_RE.sub("家丁：", line, count=1)
        rewritten.append(line)
    with open(script_path, "w", encoding="utf-8") as f:
        f.write("\n".join(rewritten) + "\n")
    return project


def test_group_only_combat_segment_renders_8_panels(tmp_path):
    """端到端：群像单独成段的打戏 = 0 CHR + 3 人群像 → 真实 render_board 出 8 格。

    区分度：若 `render_board` 没把群像人数接进 `board_tier`，0 CHR 会落到「打」6 格
    （见下方对照断言）。本用例走完整 `render_board` 路径，不依赖手写板面。
    """
    project = _group_fixture(tmp_path)
    text, notes, err = build_h3.render_board(project, 1)
    assert err == "" and notes == [], (err, notes)

    seg1 = _segment_block(text, 1)
    assert seg1.splitlines()[0] == "## 段 1 · 27s · 陆家祠堂 · 群战（3 人） · 8 格（2×4 八宫格）"

    rows = _panel_rows(seg1)
    assert len(rows) == 8
    assert all(r[5].startswith("GRP-001") for r in rows)   # 段内主体只有群像
    assert "判类依据：%s；" % build_h3.board_tier(True, 0, 3)[2] in seg1

    # 对照：没有群像人数时同一段只会是打戏 6 格 —— 说明这条断言确实在验证接线
    assert build_h3.board_tier(True, 0, 0)[:2] == ("打", 6)


def test_three_char_subjects_plus_group_renders_9_panels(tmp_path):
    """端到端：3 个 CHR 主体 + 1 张 3 人群像卡 → 真实 render_board 出 9 格（不是 8 格）。"""
    project = _group_fixture(tmp_path)
    text, notes, err = build_h3.render_board(project, 1)
    assert err == "" and notes == [], (err, notes)

    seg2 = _segment_block(text, 2)
    assert seg2.splitlines()[0] == (
        "## 段 2 · 25s · 林宅院墙 · 群战（6 人） · 9 格（3×3 九宫格（故事板九格，不是场景九宫格））")
    assert len(_panel_rows(seg2)) == 9
    assert "GRP-001" in "".join(r[5] for r in _panel_rows(seg2))
    assert "判类依据：%s；" % build_h3.board_tier(True, 3, 3)[2] in seg2

    # 直接核对接线点的输入：第 2 段确实是 3 个 CHR + 1 个 GRP（而不是 4 CHR 的旧口径）
    contract, cerr = build_h3.load_contract(project, 1)
    assert cerr == ""
    shots, _p, serr = build_h3.collect_shots(project, 1)
    assert serr == ""
    groups, _n, perr = build_h3.plan_groups(
        shots, contract["segments"], video_model.read_video_model(project))
    assert perr == ""
    wiring, order = build_h3.parse_wiring(project)
    codes, _scene = build_h3.subjects_for(groups[1], wiring, order, contract)
    chr_codes = [c for c in codes if c.startswith("CHR")]
    grp_codes = [c for c in codes if build_h3.image_kind_from_code(c) == "group"]
    assert (len(chr_codes), grp_codes) == (3, ["GRP-001"]), codes
    assert build_h3.board_tier(True, len(chr_codes), 3)[:2] == ("群9", 9)