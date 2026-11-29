# -*- coding: utf-8 -*-
"""tests/test_spectacle_direction.py — 奇观调度模块、路由与指令中心接入的回归测试。"""

import contextlib
import importlib
import inspect
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run_module(name, args):
    """进程内调用领域模块 main()；产品没有 CLI，测试也不需要子进程壳。"""
    module = importlib.import_module("studio_core." + name)
    main = module.main
    old_argv = sys.argv
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                if len(inspect.signature(main).parameters) > 0:
                    rc = main(list(args))
                else:
                    sys.argv = [name] + list(args)
                    rc = main()
            except SystemExit as exc:
                rc = exc.code
    finally:
        sys.argv = old_argv
    return int(rc or 0), buf.getvalue()


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()



def test_action_craft_has_afterimage_and_act_quota():
    doc = _read("references/action-craft.md")
    assert "## 五之六、残影四要素与 ACT 配额" in doc
    for word in ("形状", "数量", "颜色", "存续", "A · Action", "C · Close", "T · Track"):
        assert word in doc, f"残影/ACT 小节缺：{word}"



def test_combat_router_spectacle_card():
    rc, out = _run_module(
        "combat_router", ["--query", "法相降临，天地异象，神兽俯视", "--spectacle"]
    )
    assert rc == 0, f"combat_router --spectacle 失败：{out}"
    assert "[XUANHUAN]" in out, "法相/神兽/天地异象应归入玄幻域"
    for label in ("异象存在方式", "强者出场三拍", "比例锁定", "六维色彩", "构图与空间锚点"):
        assert label in out, f"五栏奇观卡缺：{label}"


def test_check_dialogue_inner_person_self_test():
    rc, out = _run_module("check_dialogue", ["--self-test"])
    assert rc == 0, f"check_dialogue --self-test 失败：{out}"
    assert "A/B/C/D/F" in out and "心声第一人称" in out, "台词探针自检未覆盖 F 类"


def test_prompt_registry_exposes_spectacle_addon():
    from server.core.prompt_registry import prompt_registry

    items = prompt_registry.list_prompts()
    ids = {item["id"] for item in items}
    assert "spectacle_storyboard_addon" in ids, "指令中心提示词列表没有奇观增强指令"

    item = prompt_registry.get_prompt("spectacle_storyboard_addon")
    assert item and item["category"] == "storyboard"
    for word in ("异象四等", "强者出场三拍", "六维色彩", "六构图", "残影四要素"):
        assert word in item["system_prompt"], f"奇观指令缺规则：{word}"
