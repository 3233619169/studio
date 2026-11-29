#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：静态检查器，判据由本文件的 main() 直接给出
"""check_import_layers.py — 后端模块分层检查（启动图 + 全量架构边）。

顶层 import 用于守卫 Web 启动图；函数内 import 用于守卫真实依赖方向，
避免延迟导入绕过 `studio_core → server`、`job_runners → routers` 等红线。
1. **模块级无环**：顶层 import 构成的图不能有强连通分量；
2. **叶子保持是叶子**：`fsio` / `hashutil` / `prompt_grammar` / `drama_format`
   只许依赖标准库与彼此，不许反向依赖业务枢纽；
3. **单向依赖红线**：全量 import（含函数内）禁止 `studio_core → server/scripts`、
   `job_runners/core/services → routers`、`routers → job_runners` 等反向边；
4. **门禁不进 Web 启动图**：`server/` 顶层不许 import 纯门禁/旧流水线模块
   （check_h3 / check_delivery / content_gate / gate_engine /
   ledger / cast_lock / stage_plan / work_locks 等）；需要时在函数内延迟 import。

用法：`python scripts/check_import_layers.py`；退出码 0 = 通过。
"""

import ast
import os
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CORE_DIR = os.path.join(ROOT, "studio_core")
LEAVES = {"fsio", "hashutil", "prompt_grammar", "drama_format", "limits"}
ENTRY_ONLY: set[str] = set()

# 纯门禁 / 旧流水线模块：Web 启动图只许函数内延迟 import，不许顶层拉进来。
GATE_ONLY = {
    "check_h3", "check_delivery", "content_gate", "gate_engine",
    "ledger", "cast_lock", "stage_plan", "work_locks",
    "check_seedance", "check_fidelity", "check_ref_manifest",
}


def module_names(root):
    if not os.path.isdir(root):
        return set()
    return {
        os.path.splitext(name)[0]
        for name in os.listdir(root)
        if name.endswith(".py") and name != "__init__.py"
    }


def top_level_imports(path, known, pkg_prefix=None, forbid_roots=()):
    """只读模块顶层（函数体内的延迟导入不算依赖边）。"""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = set()
    forbidden = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] in forbid_roots:
                    forbidden.add(parts[0])
                if pkg_prefix and parts[0] == pkg_prefix and len(parts) > 1:
                    if parts[1] in known:
                        found.add(parts[1])
                elif parts[0] in known:
                    found.add(parts[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if parts[0] in forbid_roots:
                forbidden.add(parts[0])
            if pkg_prefix and parts[0] == pkg_prefix:
                if len(parts) == 1:
                    for alias in node.names:
                        if alias.name in known:
                            found.add(alias.name)
                elif parts[1] in known:
                    found.add(parts[1])
            elif node.level == 0 and parts[0] in known:
                found.add(parts[0])
            elif node.level >= 1:
                if not parts[0]:
                    for alias in node.names:
                        if alias.name in known:
                            found.add(alias.name)
                elif parts[0] in known:
                    found.add(parts[0])
    return found, forbidden


def strongly_connected(adjacency):
    """Tarjan；返回所有大小 > 1 的强连通分量。"""
    index, low, stack, on_stack, result = {}, {}, [], set(), []
    counter = [0]

    def walk(node):
        index[node] = low[node] = counter[0]
        counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for neighbour in adjacency.get(node, ()):
            if neighbour not in index:
                walk(neighbour)
                low[node] = min(low[node], low[neighbour])
            elif neighbour in on_stack:
                low[node] = min(low[node], index[neighbour])
        if low[node] == index[node]:
            component = []
            while True:
                popped = stack.pop()
                on_stack.discard(popped)
                component.append(popped)
                if popped == node:
                    break
            result.append(component)

    for node in adjacency:
        if node not in index:
            walk(node)
    return [component for component in result if len(component) > 1]


def module_refs(path):
    """该文件顶层 import/from-import 的模块名（不展开 from x import y 的 y）。"""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    refs = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            refs.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            refs.add(node.module)
    return refs


def all_import_refs(path):
    """Return every import, including function-local imports hidden from startup graphs."""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    refs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            refs.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            refs.add(node.module)
    return refs


def architecture_violations(root=ROOT):
    """Enforce dependency direction independently from the top-level startup graph."""
    problems = []
    rules = (
        (Path(root) / "studio_core", ("server", "scripts"), "studio_core must not depend on server/scripts"),
        (Path(root) / "server" / "job_runners", ("server.routers",), "job_runners must not depend on routers"),
        (Path(root) / "server" / "core", ("server.routers",), "server.core must not depend on routers"),
        (Path(root) / "server" / "services", ("server.routers",), "services must not depend on routers"),
        (Path(root) / "server" / "routers", ("server.job_runners",), "routers must not depend on job_runners"),
        (Path(root) / "server" / "db", ("server.core", "server.routers", "server.services", "studio_core"), "db must remain an adapter leaf"),
    )
    for directory, forbidden_roots, message in rules:
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.py")):
            for ref in sorted(all_import_refs(path)):
                if any(ref == bad or ref.startswith(bad + ".") for bad in forbidden_roots):
                    problems.append("%s: %s" % (path.relative_to(root).as_posix(), message))
    return problems


def main():
    problems = []

    core_known = module_names(CORE_DIR)
    core_adj = {}
    for name in sorted(core_known):
        deps, forbidden = top_level_imports(
            os.path.join(CORE_DIR, name + ".py"),
            core_known,
            pkg_prefix="studio_core",
            forbid_roots=("server", "scripts"),
        )
        core_adj[name] = deps
        for bad in sorted(forbidden):
            problems.append("studio_core/%s 在顶层反向依赖了 %s" % (name, bad))

    for component in strongly_connected(core_adj):
        problems.append("studio_core 模块级循环依赖：%s" % " ↔ ".join(sorted(component)))

    # server/ 是 HTTP 适配层，只许调领域 API；产品没有 CLI 壳
    server_dir = Path(ROOT) / "server"
    if server_dir.is_dir():
        for path in sorted(server_dir.rglob("*.py")):
            deps, _forbidden = top_level_imports(
                path, core_known, pkg_prefix="studio_core",
            )
            for bad in sorted(deps & GATE_ONLY):
                problems.append(
                    "server/%s 在顶层 import 了纯门禁模块 %s——"
                    "改到函数内延迟 import，别让 API 启动图拖整条门禁链"
                    % (path.relative_to(server_dir).as_posix(), bad)
                )

    for leaf in sorted(LEAVES):
        if leaf in core_known:
            illegal = sorted(core_adj.get(leaf, ()) - LEAVES)
            if illegal:
                problems.append(
                    "studio_core/%s 是共享叶子，却依赖了业务模块：%s" % (leaf, ", ".join(illegal))
                )

    scripts_known = module_names(HERE)
    scripts_adj = {}
    for name in sorted(scripts_known):
        deps, _forbidden = top_level_imports(
            os.path.join(HERE, name + ".py"),
            scripts_known,
        )
        scripts_adj[name] = deps

    for component in strongly_connected(scripts_adj):
        problems.append("scripts 模块级循环依赖：%s" % " ↔ ".join(sorted(component)))

    problems.extend(architecture_violations(ROOT))

    if problems:
        sys.stdout.write("分层检查失败（%d 项）：\n" % len(problems))
        for problem in problems:
            sys.stdout.write("  - %s\n" % problem)
        return 1

    sys.stdout.write(
        "PASS 模块分层：studio_core %d 个模块 + scripts %d 个脚本无顶层环；"
        "共享叶子、全量 import 方向与隔离边界完好\n"
        % (len(core_known), len(scripts_known))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
