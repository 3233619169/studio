# -*- coding: utf-8 -*-
"""tests/test_asset_extract_route.py — /api/assets/list/extract 路由端到端提取流契约测试。"""

import asyncio
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.routers.assets import extract_assets_stream


async def _consume_stream(response):
    events = []
    async for chunk in response.body_iterator:
        for block in chunk.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            name = ""
            data_str = ""
            for line in block.splitlines():
                if line.startswith("event:"):
                    name = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    data_str = line.split(":", 1)[1].strip()
            if name and data_str:
                events.append({"event": name, "data": json.loads(data_str)})
    return events


def test_missing_script_emits_error(tmp_path):
    project_dir = str(tmp_path / "drama_empty")
    os.makedirs(project_dir, exist_ok=True)

    resp = asyncio.run(extract_assets_stream({
        "project": project_dir,
        "ep": 1,
    }))
    events = asyncio.run(_consume_stream(resp))
    names = [e["event"] for e in events]

    assert "request_started" in names
    assert "error" in names
    err_event = next(e for e in events if e["event"] == "error")
    assert "剧本尚未生成" in err_event["data"]["error"]


def test_single_episode_extraction_success(tmp_path):
    project_dir = str(tmp_path / "drama_ok")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)
    
    script_text = """## 第 1 集 · 灵剑初现

【场景】青云宗 · 后山紫竹林 · 晨 · 外

【动作】林渊擦去嘴角血迹，紧握手中的生锈铁剑。

林渊：三百年了，我终于重修归来！

【动作】苏清雪推开竹门走入。

苏清雪：林渊，你果然还在这里。
"""
    with open(os.path.join(project_dir, "scripts", "ep-001.md"), "w", encoding="utf-8") as f:
        f.write(script_text)

    resp = asyncio.run(extract_assets_stream({
        "project": project_dir,
        "ep": 1,
        "force": True,
    }))
    events = asyncio.run(_consume_stream(resp))
    names = [e["event"] for e in events]

    assert names[0] == "request_started"
    assert "progress" in names
    assert "request_finished" in names
    assert names[-1] == "done"

    done_payload = events[-1]["data"]["payload"]
    assert done_payload["ok"] is True
    assert done_payload["ep"] == 1
    assert done_payload["count"] >= 2
    
    # 验证提取出的角色和场景
    item_names = {item["name"] for item in done_payload["items"]}
    assert "林渊" in item_names
    assert "苏清雪" in item_names

    # 验证资产持久化文件
    wiring_file = os.path.join(project_dir, "04-素材接线单.md")
    assert os.path.isfile(wiring_file)
    with open(wiring_file, "r", encoding="utf-8") as f:
        wiring_content = f.read()
    assert "林渊" in wiring_content
    assert "苏清雪" in wiring_content

    asset_list_file = os.path.join(project_dir, "assets", ".asset_list.json")
    assert os.path.isfile(asset_list_file)


def test_multi_episode_extraction_success(tmp_path):
    project_dir = str(tmp_path / "drama_multi")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)

    with open(os.path.join(project_dir, "scripts", "ep-001.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 集\n\n【场景】大殿 · 日 · 内\n\n楚阳：出发！")
    with open(os.path.join(project_dir, "scripts", "ep-002.md"), "w", encoding="utf-8") as f:
        f.write("## 第 2 集\n\n【场景】山谷 · 夜 · 外\n\n楚阳：小心敌袭！\n\n黑袍人：纳命来！")

    resp = asyncio.run(extract_assets_stream({
        "project": project_dir,
        "eps": [1, 2],
    }))
    events = asyncio.run(_consume_stream(resp))
    names = [e["event"] for e in events]

    assert names[-1] == "done"
    done_payload = events[-1]["data"]["payload"]
    assert "episodes" in done_payload
    assert len(done_payload["episodes"]) == 2
    assert done_payload["summary"]["succeeded"] == 2
