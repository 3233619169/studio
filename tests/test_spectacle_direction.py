# -*- coding: utf-8 -*-
"""tests/test_spectacle_direction.py — 奇观调度模块、路由与指令中心接入的回归测试。"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def test_spectacle_doc_has_routable_sections():
    doc = _read("references/spectacle-direction.md")
    headings = [
        "一、天地异象四等存在方式",
        "二、强者出场三拍",
        "三、人物比例锁定与同框合同",
        "四、双角色六维色彩映射合同",
        "五、六构图与机位配对",
        "六、空间合同",
    ]
    for h in headings:
        assert f"## {h}" in doc, f"spectacle-direction.md 缺小节：{h}"

    # 路由表与 stage_plan 的锚点必须真的能切到，不是只写在文档里
    for spec in (
        "references/spectacle-direction.md#一、天地异象四等存在方式",
        "references/spectacle-direction.md#二、强者出场三拍",
        "references/spectacle-direction.md#三、人物比例锁定与同框合同",
        "references/spectacle-direction.md#四、双角色六维色彩映射合同",
        "references/spectacle-direction.md#五、六构图与机位配对",
        "references/spectacle-direction.md#六、空间合同",
    ):
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "stage_plan.py"), "--section", spec],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        )
        assert proc.returncode == 0, f"{spec} 切片失败：{proc.stdout}{proc.stderr}"
        assert "——" in proc.stdout and "字符" in proc.stdout


def test_action_craft_has_afterimage_and_act_quota():
    doc = _read("references/action-craft.md")
    assert "## 五之六、残影四要素与 ACT 配额" in doc
    for word in ("形状", "数量", "颜色", "存续", "A · Action", "C · Close", "T · Track"):
        assert word in doc, f"残影/ACT 小节缺：{word}"


def test_combat_index_and_stage_plan_route_spectacle():
    idx = _read("references/combat-index.md")
    assert "spectacle-direction.md#一、天地异象四等存在方式" in idx
    assert "action-craft.md#五之六、残影四要素与 ACT 配额" in idx
    plan = _read("scripts/stage_plan.py")
    assert "spectacle-direction.md#" in plan
    assert "残影四要素与 ACT 配额" in plan


def test_combat_router_spectacle_card():
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "combat_router.py"),
         "--query", "法相降临，天地异象，神兽俯视", "--spectacle"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0, f"combat_router --spectacle 失败：{proc.stdout}{proc.stderr}"
    assert "[XUANHUAN]" in proc.stdout, "法相/神兽/天地异象应归入玄幻域"
    for label in ("异象存在方式", "强者出场三拍", "比例锁定", "六维色彩", "构图与空间锚点"):
        assert label in proc.stdout, f"五栏奇观卡缺：{label}"


def test_check_dialogue_inner_person_self_test():
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "check_dialogue.py"), "--self-test"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0, f"check_dialogue --self-test 失败：{proc.stdout}{proc.stderr}"
    assert "A/B/C/D/F" in proc.stdout and "心声第一人称" in proc.stdout, "台词探针自检未覆盖 F 类"


def test_prompt_registry_exposes_spectacle_addon():
    from server.core.prompt_registry import prompt_registry

    items = prompt_registry.list_prompts()
    ids = {item["id"] for item in items}
    assert "spectacle_storyboard_addon" in ids, "指令中心提示词列表没有奇观增强指令"

    item = prompt_registry.get_prompt("spectacle_storyboard_addon")
    assert item and item["category"] == "storyboard"
    for word in ("异象四等", "强者出场三拍", "六维色彩", "六构图", "残影四要素"):
        assert word in item["system_prompt"], f"奇观指令缺规则：{word}"
