#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：静态检查器，判据由本文件的 main() 直接给出
"""check_import_layers.py — 后端模块分层检查（模块顶层 import 才算边）。

审查时看到的「模块环」多数是函数内延迟导入造成的假象；真正要守的是三件事：
1. **模块级无环**：顶层 import 构成的图不能有强连通分量（否则任何 import 顺序调整
   都可能变成 ImportError，且两个模块的初始化顺序互相绑架）。
2. **叶子保持是叶子**：`fsio` / `hashutil` / `prompt_grammar` / `drama_format`
   是全项目的共享底座，只许依赖标准库与彼此，不许反向依赖业务枢纽——一旦它们
   开始 import `prompt_rules` / `ledger`，共享底座就变成了新的耦合中心。
3. **入口不被反向依赖**：`studio_server` 是进程入口，任何模块在顶层 import 它都会
   把「库」和「应用」绑死（历史上只有 `studio_contract` 用函数内延迟导入绕开）。

用法：`python scripts/check_import_layers.py`；退出码 0 = 通过。
"""

import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LEAVES = {"fsio", "hashutil", "prompt_grammar", "drama_format"}
ENTRY_ONLY = {"studio_server"}


def module_names(root):
    return {os.path.splitext(name)[0] for name in os.listdir(root) if name.endswith(".py")}


def top_level_imports(path, known):
    """只读模块顶层（函数体内的延迟导入不算依赖边）。"""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    return {name for name in found if name in known}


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


def main():
    known = module_names(HERE)
    adjacency = {
        name: top_level_imports(os.path.join(HERE, name + ".py"), known)
        for name in sorted(known)
    }
    problems = []

    for component in strongly_connected(adjacency):
        problems.append("模块级循环依赖：%s" % " ↔ ".join(sorted(component)))

    for leaf in sorted(LEAVES):
        illegal = sorted(adjacency.get(leaf, ()) - LEAVES)
        if illegal:
            problems.append(
                "%s 是共享叶子，却依赖了业务模块：%s" % (leaf, ", ".join(illegal))
            )

    for name, imports in sorted(adjacency.items()):
        if name in ENTRY_ONLY:
            continue
        for entry in sorted(imports & ENTRY_ONLY):
            problems.append("%s 在顶层 import 了进程入口 %s" % (name, entry))

    if problems:
        sys.stdout.write("分层检查失败（%d 项）：\n" % len(problems))
        for problem in problems:
            sys.stdout.write("  - %s\n" % problem)
        return 1

    sys.stdout.write(
        "PASS 模块分层：%d 个模块无顶层环，共享叶子未被业务模块反向依赖\n" % len(known)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
