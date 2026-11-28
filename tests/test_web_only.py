# -*- coding: utf-8 -*-
"""Web-only 守卫：产品不再有 CLI 壳，也不再有模块级命令行入口。"""

import importlib.util
import os
import re
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_no_cli_package():
    assert importlib.util.find_spec("studio_core.cli") is None


def test_pyproject_has_no_studio_script():
    with open(os.path.join(ROOT, "pyproject.toml"), "rb") as handle:
        project = tomllib.load(handle)["project"]
    assert "studio" not in project.get("scripts", {})


def test_no_module_entry_blocks_in_core():
    offenders = []
    core = os.path.join(ROOT, "studio_core")
    for root, _dirs, files in os.walk(core):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            if "if __name__" in text or "studio_core.cli" in text:
                offenders.append(os.path.relpath(path, ROOT))
    assert not offenders, offenders


def test_core_has_no_legacy_model_io():
    """旧 model/ IR 的读写入口必须为零：路径字面量、装载器、脚手架都不许回流。"""
    pattern = re.compile(r"['\"]model/(?:ch-|ep-)|MODEL_DIR|def load_model\(")
    offenders = []
    core = os.path.join(ROOT, "studio_core")
    for name in sorted(os.listdir(core)):
        if not name.endswith(".py"):
            continue
        path = os.path.join(core, name)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        if pattern.search(text):
            offenders.append(os.path.relpath(path, ROOT))
    assert not offenders, offenders


GATE_MODULES = (
    "build_cast.py",
    "check_assets_lock.py",
    "check_script.py",
    "check_fidelity.py",
    "check_h3.py",
    "check_delivery.py",
    "content_gate.py",
    "ledger.py",
)


def test_gate_modules_have_no_cli_main():
    """八道门禁只暴露纯函数，不能再有 main()/argparse 入口。"""
    offenders = []
    for name in GATE_MODULES:
        path = os.path.join(ROOT, "studio_core", name)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        if re.search(r"^\s*def main\(", text, re.M):
            offenders.append(f"{name}: def main")
        if re.search(r"^\s*(import argparse|from argparse)", text, re.M):
            offenders.append(f"{name}: argparse")
    assert not offenders, offenders


def test_verify_all_calls_gate_functions_directly():
    """verify_all 不能再有模块 main 适配器 / 子进程 CLI 通路。"""
    path = os.path.join(ROOT, "scripts", "verify_all.py")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    for marker in ("_run_module_main", "child_cmd", "run_inproc", "subprocess"):
        assert marker not in text, f"verify_all 仍含 CLI 适配层：{marker}"

