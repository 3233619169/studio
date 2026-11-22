"""回归：``_do_post_request`` 里用到的模块必须在函数顶部绑定。

2026-11-06 事故：``/api/novel/parse-chapters`` 分支（约 11104 行）使用
``episode_budget``，而 ``import episode_budget`` 只写在后面的「写剧本」分支
（约 13547 行）。Python 因此把该名字当局部变量，走章节解析分支时直接抛
``UnboundLocalError: local variable 'episode_budget' referenced before assignment``，
前端表现为「章节数没读出来」，并连带「剧本管理」卡不渲染。

判据（与事故同源）：同一函数内，名字的首次 Load 行号必须大于首次绑定
（import / 赋值）行号。不要靠人工读代码，改成可执行的守卫。
"""

import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "scripts", "studio_server.py")
FUNC = "_do_post_request"


def _module_names_imported_at_top_level(tree):
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.update((a.asname or a.name.split(".")[0]) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update((a.asname or a.name) for a in node.names)
    return names


def _module_bind_positions(tree, module_names):
    """函数内某模块被 import / 赋值的位置，以及被使用的位置。"""
    fn = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == FUNC
    )
    loads, binds = {}, {}
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and node.id in module_names:
            target = loads if isinstance(node.ctx, ast.Load) else binds
            target.setdefault(node.id, []).append(node.lineno)
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                if name in module_names:
                    binds.setdefault(name, []).append(node.lineno)
    return loads, binds


def test_every_module_used_in_do_post_request_is_bound_before_first_use():
    tree = ast.parse(open(SERVER, encoding="utf-8").read())
    module_names = _module_names_imported_at_top_level(tree)
    loads, binds = _module_bind_positions(tree, module_names)

    problems = []
    for name, use_lines in loads.items():
        if name not in binds:
            # 顶层已 import，正常情况不会进这里；留作提示而非误报。
            continue
        if min(use_lines) < min(binds[name]):
            problems.append(
                "%s：第 %d 行就使用，但直到第 %d 行才绑定"
                % (name, min(use_lines), min(binds[name]))
            )

    assert not problems, (
        "%s 内存在「先使用、后绑定」的模块名，会在对应分支抛 UnboundLocalError。"
        "把 import 移到函数顶部：\n  %s" % (FUNC, "\n  ".join(problems))
    )


def test_episode_budget_specifically_regression():
    """事故原文守卫：章节解析分支必须能用 episode_budget。"""
    tree = ast.parse(open(SERVER, encoding="utf-8").read())
    loads, binds = _module_bind_positions(tree, {"episode_budget"})
    assert loads.get("episode_budget"), "测试需要随代码更新：函数内已不再使用 episode_budget"
    assert binds.get("episode_budget"), "episode_budget 必须是函数级绑定"
    assert min(binds["episode_budget"]) < min(loads["episode_budget"]), (
        "/api/novel/parse-chapters 分支会再抛 "
        "local variable 'episode_budget' referenced before assignment"
    )