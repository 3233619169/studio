# -*- coding: utf-8 -*-
"""server/state.py — 全局工作区与剧目状态管理。"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional

_DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_workspace_root() -> str:
    root = os.environ.get("STUDIO_WORKSPACE_ROOT") or _DEFAULT_ROOT
    return os.path.realpath(os.path.abspath(root))


def get_state_file_path() -> str:
    return os.path.join(get_workspace_root(), ".studio_workspace_state.json")


def get_active_project_dir(drama_param: Optional[str] = None) -> str:
    """解析当前生效的剧目绝对路径。"""
    ws = get_workspace_root()
    if drama_param:
        clean = drama_param.strip()
        # 允许直接传路径
        if os.path.isabs(clean) and os.path.isdir(clean):
            return os.path.realpath(clean)
        # 允许传 projects 下的剧目名称
        cand = os.path.join(ws, "projects", clean)
        if os.path.isdir(cand):
            return os.path.realpath(cand)

    # 查全局持久化状态
    state_file = get_state_file_path()
    if os.path.isfile(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            path = data.get("active_project")
            if path and os.path.isdir(path) and os.path.realpath(path).lower() != ws.lower():
                return os.path.realpath(path)
        except Exception:
            pass

    # 默认寻找 projects 目录下的第一个剧目
    proj_dir = os.path.join(ws, "projects")
    if os.path.isdir(proj_dir):
        subdirs = [os.path.join(proj_dir, d) for d in sorted(os.listdir(proj_dir))
                   if os.path.isdir(os.path.join(proj_dir, d)) and not d.startswith(".")]
        if subdirs:
            return os.path.realpath(subdirs[0])

    return ws


def set_active_project_dir(project_path: str) -> None:
    abs_path = os.path.realpath(os.path.abspath(project_path))
    state_file = get_state_file_path()
    tmp = state_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"active_project": abs_path}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, state_file)


def list_projects() -> List[Dict[str, Any]]:
    ws = get_workspace_root()
    proj_dir = os.path.join(ws, "projects")
    active_dir = get_active_project_dir()
    results: List[Dict[str, Any]] = []

    if not os.path.isdir(proj_dir):
        return results

    for d in sorted(os.listdir(proj_dir)):
        if d.startswith("."):
            continue
        p_path = os.path.join(proj_dir, d)
        if not os.path.isdir(p_path):
            continue

        real_p = os.path.realpath(p_path)
        source_txt = os.path.join(real_p, "00-原著全文.txt")
        plan_json = os.path.join(real_p, "episode_plan.json")
        has_source = os.path.isfile(source_txt) and os.path.getsize(source_txt) > 0
        
        ep_count = 0
        if os.path.isfile(plan_json):
            try:
                with open(plan_json, "r", encoding="utf-8") as pf:
                    p_data = json.load(pf)
                ep_count = len(p_data.get("episodes") or [])
            except Exception:
                pass

        results.append({
            "name": d,
            "path": real_p,
            "has_source": has_source,
            "episodes": ep_count,
            "is_active": (real_p.lower() == active_dir.lower())
        })

    return results
