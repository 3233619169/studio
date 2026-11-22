#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_style_lock.py — 画风锁唯一读写口（server/core/style_lock.py）的契约矩阵。

历史包袱：这套契约原本长在旧巨石 studio_server.py 里（locked_style_of /
_style_lock_text / hub_style_lock），巨石拆 FastAPI 时被一起删掉，
server/routers 的 /api/style/set 与 hub-data 退化成注水桩——本文件按原契约
在新模块上重建，并补上「写读分叉」事故的 round-trip 门：

- parse_lock：有效锁解析、「待填」半成品=未成立、坏卡号/坏配对如实报错、
  只写卡号回基线组；
- resolve_style_for_set：卡号优先、基底推卡、非法配对/半套参数报错；
- lock_text / write_lock：写出的锁能原样读回同一画风（round-trip 不回归），
  且逐条过 check_delivery 画风三层门的解析口径（基底/卡行、两大画风段）；
- read_style_block：STYLE 块正文提取，缺失/待填返回空串；
- EMPTY_LOCK_TEXT：初始化骨架必须是「待填」空壳——让既有 FAIL 门拦住未锁，
  任何写方不得再自带格式（词面注水回归由桩词面断言拦住）。

用例只用本地临时目录，不写真实 projects/，不发起任何模型请求。
"""

import os
import re
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SCRIPTS = os.path.join(_ROOT, "scripts")
for _p in (_SCRIPTS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import style_cards  # noqa: E402
from server.core import style_lock as sl  # noqa: E402

LOCK_FILE = "03-画风锁.md"

# 与 style_cards._selftest 同源的已知配对：3D CG → K01，P01 是 K01 的组
BASE = "3D CG"
CARD = "K01"
GROUP = "P01"


@pytest.fixture
def project_dir(tmp_path):
    d = str(tmp_path / "demo-剧")
    os.makedirs(d, exist_ok=True)
    return d


def _write_lock(project_dir, text):
    with open(os.path.join(project_dir, LOCK_FILE), "w", encoding="utf-8") as f:
        f.write(text)


def _locked_style():
    """一张真实可解析的画风（同时是 write_lock 的输入形状）。"""
    return style_cards.resolve_style(BASE, CARD, GROUP)


def _write_valid_lock(project_dir):
    """按唯一写入口的真实路径构造一把有效锁。"""
    style = _locked_style()
    sl.write_lock(project_dir, style)
    return style


# ───────────────────────── parse_lock：锁的解析 ─────────────────────────────

def test_missing_lock_is_not_an_error(project_dir):
    assert sl.parse_lock(project_dir) == (None, "")


def test_todo_lock_is_treated_as_unset(project_dir):
    # 「待填」骨架（初始化兜底产物）：锁从未成立，不算损坏
    _write_lock(project_dir, sl.EMPTY_LOCK_TEXT)
    assert sl.parse_lock(project_dir) == (None, "")


def test_partly_filled_lock_is_unset(project_dir):
    # 有 codes 但两大画风段还是「待填」：锁只成立了一半，按未成立走
    _write_lock(
        project_dir,
        "# 画风锁\n\n影像基底：%s\n\n画风卡：%s\n\n"
        "## 资产图画风句\n\n```text\n%s\n```\n\n"
        "## STYLE 块\n\n```text\n%s\n```\n"
        % (BASE, _locked_style()["label"], _locked_style()["asset_sentence"], sl.TODO_FILL),
    )
    assert sl.parse_lock(project_dir) == (None, "")


def test_valid_lock_resolves_to_same_style(project_dir):
    style = _write_valid_lock(project_dir)
    got, err = sl.parse_lock(project_dir)
    assert err == ""
    assert got == style


def test_lock_with_only_card_code_falls_back_to_baseline(project_dir):
    # 画风卡只写 K0x 不写参数组：落回该卡基线组（与 build_assets 同口径）
    _write_lock(
        project_dir,
        "# 画风锁\n\n影像基底：%s\n\n画风卡：%s\n\n"
        "## 资产图画风句\n\n```text\n风格句\n```\n\n## STYLE 块\n\n```text\n风格句\n```\n"
        % (BASE, CARD),
    )
    got, err = sl.parse_lock(project_dir)
    assert err == ""
    baseline = next(g for g in style_cards.style_model()["groups"]
                    if g["card"] == CARD and g["baseline"])
    assert got["group"] == baseline["code"]


def test_broken_card_format_reports_error(project_dir):
    # 锁写坏了（卡号不是 K0x）：必须如实报错，不得静默当没锁
    _write_lock(
        project_dir,
        "# 画风锁\n\n影像基底：%s\n\n画风卡：K1 3D（P1）\n\n"
        "## 资产图画风句\n\n```text\n风格句\n```\n\n## STYLE 块\n\n```text\n风格句\n```\n" % BASE,
    )
    got, err = sl.parse_lock(project_dir)
    assert got is None
    assert "画风锁配置无效" in err


def test_broken_pair_reports_error(project_dir):
    # 基底与卡/组不配对（P12 不属于 K01）：resolve_style 会拒绝
    _write_lock(
        project_dir,
        "# 画风锁\n\n影像基底：%s\n\n画风卡：%s 3D 国漫半写实（参数组 P12）\n\n"
        "## 资产图画风句\n\n```text\n风格句\n```\n\n## STYLE 块\n\n```text\n风格句\n```\n"
        % (BASE, CARD),
    )
    got, err = sl.parse_lock(project_dir)
    assert got is None
    assert "画风锁配置无效" in err


def test_unknown_base_reports_error(project_dir):
    _write_lock(
        project_dir,
        "# 画风锁\n\n影像基底：二次元\n\n画风卡：%s 3D 国漫半写实（参数组 %s）\n\n"
        "## 资产图画风句\n\n```text\n风格句\n```\n\n## STYLE 块\n\n```text\n风格句\n```\n"
        % (CARD, GROUP),
    )
    got, err = sl.parse_lock(project_dir)
    assert got is None
    assert "画风锁配置无效" in err


def test_parse_lock_never_writes(project_dir):
    # 纯只读：解析过程本身不得改动锁文件
    style = _write_valid_lock(project_dir)
    before = open(os.path.join(project_dir, LOCK_FILE), encoding="utf-8").read()
    sl.parse_lock(project_dir)
    after = open(os.path.join(project_dir, LOCK_FILE), encoding="utf-8").read()
    assert before == after
    assert style["label"] in before


# ───────────────────────── resolve_style_for_set：确认卡请求 ────────────────

def test_set_with_card_code_resolves(project_dir):
    got, err = sl.resolve_style_for_set(BASE, CARD, GROUP)
    assert err == ""
    assert got["card"] == CARD and got["group"] == GROUP and got["base"] == BASE


def test_set_with_base_only_resolves_via_unique_map(project_dir):
    got, err = sl.resolve_style_for_set(BASE, "", GROUP)
    assert err == ""
    assert got["card"] == CARD


def test_set_with_bad_card_format_reports(project_dir):
    got, err = sl.resolve_style_for_set(BASE, "K1", GROUP)
    assert got is None
    assert "K0x" in err


def test_set_with_unknown_base_reports(project_dir):
    got, err = sl.resolve_style_for_set("油画", "", GROUP)
    assert got is None
    assert "画风配置无效" in err


def test_set_with_half_params_reports(project_dir):
    # 只给一半（缺组）不算可落锁：半套参数必须报错，不许静默补默认
    got, err = sl.resolve_style_for_set(BASE, CARD, "")
    assert got is None
    assert err


def test_set_with_mismatched_pair_reports(project_dir):
    # 基底配别家的卡（3D CG 配 K02）：三方配对校验必须拒绝
    model = style_cards.style_model()
    other_card = next(c for c in model["cards"] if c["code"] != CARD)
    other_group = next(g["code"] for g in model["groups"] if g["card"] == other_card["code"])
    got, err = sl.resolve_style_for_set(BASE, other_card["code"], other_group)
    assert got is None
    assert "画风锁配置无效" in err


# ───────────────────────── 写读往返：写锁路径不回归 ──────────────────────────

def test_lock_roundtrip_preserves_style(project_dir):
    style = _write_valid_lock(project_dir)
    got, err = sl.parse_lock(project_dir)
    assert err == ""
    for key in ("base", "card", "group", "label", "h3_opening", "asset_sentence"):
        assert got[key] == style[key], key


def test_written_lock_feeds_compiler_style_block(project_dir):
    # 「写 → 读 → 编译器取句」全链：锁句必须原样到达 H3 编译层
    from server.core.storyboard_compiler import read_style_line, resolve_style_sentence

    style = _write_valid_lock(project_dir)
    assert sl.read_style_block(project_dir) == style["h3_opening"]
    assert read_style_line(project_dir) == style["h3_opening"]
    assert resolve_style_sentence({"style_en": "LLM invented"}, project_dir) == style["h3_opening"]


def test_written_lock_has_unix_newlines(project_dir):
    # 行尾漂移会被 drama_core 的 stale 判定误伤（autocrlf 纪律）
    _write_valid_lock(project_dir)
    raw = open(os.path.join(project_dir, LOCK_FILE), "rb").read()
    assert b"\r" not in raw


def test_empty_lock_skeleton_is_todo_shell(project_dir):
    # 初始化骨架必须是「待填」空壳：parse=未成立，且既有门禁能按词面拦住
    assert sl.TODO_FILL in sl.EMPTY_LOCK_TEXT
    _write_lock(project_dir, sl.EMPTY_LOCK_TEXT)
    assert sl.parse_lock(project_dir) == (None, "")


# ───────────────── check_delivery 画风三层门的解析口径兼容 ───────────────────

def _delivery_gate_views(text):
    """用 check_delivery 的同一套正则切 lock_text 产物（不跑全项目门禁）。"""
    sys.path.insert(0, _SCRIPTS)
    import check_delivery

    base_m = re.search(r"(?m)^\s*(?:-\s*)?影像基底\s*[:：]\s*(.+?)\s*$", text)
    card_m = re.search(r"(?m)^\s*(?:-\s*)?画风卡\s*[:：]\s*(.+?)\s*$", text)
    asset_head = check_delivery.ASSET_HEAD_RE.search(text)
    asset_sentence = check_delivery._fenced_after(text, asset_head.end()) if asset_head else ""
    heading = re.search(r"^#{1,6}[^\n]*STYLE[^\n]*$", text, re.M | re.I)
    style_block = ""
    if heading:
        fm = re.search(r"```[^\n]*\n(.*?)```", text[heading.end():], re.S)
        style_block = fm.group(1) if fm else ""
    return {
        "base": base_m.group(1).strip().strip("*") if base_m else "",
        "card": card_m.group(1).strip().strip("*") if card_m else "",
        "asset_sentence": asset_sentence,
        "style_block": style_block,
        "asset_leaks": check_delivery._positive_leaks(asset_sentence, check_delivery.ASSET_LEAK_RE),
        "style_leaks": check_delivery._positive_leaks(style_block, check_delivery.STYLE_ASSET_LEAK_RE),
        "deep_focus": bool(check_delivery.DEEP_FOCUS_RE.search(asset_sentence)),
        "even_exposure": bool(check_delivery.EVEN_EXPOSURE_RE.search(asset_sentence)),
        "zh_name": bool(check_delivery.ZH_NAME_RE.search(style_block)),
        "ue": bool(check_delivery.UE_RE.search(style_block)),
    }


def test_lock_text_passes_delivery_gate_parsing():
    """5 张原型卡 × 各自基线组写出的锁，逐条过画风三层门的解析口径。"""
    model = style_cards.style_model()
    problems = []
    for card in model["cards"]:
        baseline = next(g for g in model["groups"]
                        if g["card"] == card["code"] and g["baseline"])
        text = sl.lock_text(style_cards.resolve_style(card["base"], card["code"], baseline["code"]))
        view = _delivery_gate_views(text)
        if view["base"] != card["base"]:
            problems.append("%s 基底行解析不符: %r" % (card["code"], view["base"]))
        if not re.search(r"K\d{2}", view["card"]) or not re.search(r"P\d{2}", view["card"]):
            problems.append("%s 画风卡行缺卡号/参数组: %r" % (card["code"], view["card"]))
        if not view["asset_sentence"] or sl.TODO_FILL in view["asset_sentence"]:
            problems.append("%s 资产句缺失/待填" % card["code"])
        if not view["style_block"] or sl.TODO_FILL in view["style_block"]:
            problems.append("%s STYLE 块缺失/待填" % card["code"])
        if not view["deep_focus"] or not view["even_exposure"]:
            problems.append("%s 资产句缺深景深/明亮均匀曝光" % card["code"])
        if view["asset_leaks"]:
            problems.append("%s 资产句泄漏空气项: %s" % (card["code"], view["asset_leaks"]))
        if view["style_leaks"]:
            problems.append("%s STYLE 块泄漏资产参数: %s" % (card["code"], view["style_leaks"]))
        if view["zh_name"] or view["ue"]:
            problems.append("%s STYLE 块出现人名/引擎名" % card["code"])
    assert not problems, "lock_text 未过门禁口径：%s" % problems


# ───────────────────────── 写方纪律：桩词面不得回归 ───────────────────────────

def test_style_writers_all_route_through_style_lock():
    """三处历史写方（/api/style/set、script.py 初始化 ×2）必须走唯一读写口：
    词面注水（旧桩的 base:/group: 行与硬编码卡名）一旦回归即刻 FAIL。"""
    banned = ["next-gen-game-cg", "次世代游戏 CG", 'base: {', "updated_at:"]
    for rel in ("server/routers/dramas.py", "server/routers/script.py"):
        src = open(os.path.join(_ROOT, rel), encoding="utf-8").read()
        hits = [w for w in banned if w in src]
        assert not hits, "%s 仍带注水词面：%s" % (rel, hits)


def test_hub_data_uses_real_parse():
    """hub-data 摘要走 parse_lock（真解析 codes），不再硬编码返回词面。"""
    src = open(os.path.join(_ROOT, "server/routers/dramas.py"), encoding="utf-8").read()
    assert "parse_lock(abs_dir)" in src
    assert '"card": "next-gen-game-cg"' not in src
