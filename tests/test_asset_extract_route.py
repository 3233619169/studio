# -*- coding: utf-8 -*-
"""tests/test_asset_extract_route.py — /api/assets/list/extract 路由端到端提取流契约测试。"""

import asyncio
import json
import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from studio_core import asset_list  # noqa: E402
from server.core.db import get_job  # noqa: E402
from tests._stage_runner import run_stage_events  # noqa: E402


async def _run_extract(payload):
    events, _result, _job = await run_stage_events("asset_extract", payload)
    return [{"event": name, "data": data} for name, data in events]


@pytest.fixture(autouse=True)
def _no_real_model(monkeypatch):
    """提取路由测试不碰真实文本模型；规则提取路径本身就是被测兜底。"""
    async def fake_fill(project, ep, data, force=False):
        return {"ok": 0, "failed": 0}, ["测试环境跳过真实提示词模型调用"]

    async def fake_stream(self, **_kwargs):
        raise RuntimeError("test model disabled")
        yield  # pragma: no cover

    class FakeRouter:
        def __init__(self, **_kwargs):
            self.cfg = SimpleNamespace(
                models=SimpleNamespace(text="test-model"),
                model="test-model",
            )

        stream_reasoning_and_text = fake_stream

    monkeypatch.setattr("server.routers.assets._fill_prompts", fake_fill)
    monkeypatch.setattr("server.routers.assets.ProviderRouter", FakeRouter)
    monkeypatch.setattr("server.core.provider_router.ProviderRouter", FakeRouter)
    yield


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

    events = asyncio.run(_run_extract({
        "project": project_dir,
        "ep": 1,
    }))
    names = [e["event"] for e in events]

    assert "request_started" in names
    assert "error" in names
    err_event = next(e for e in events if e["event"] == "error")
    assert "剧本尚未生成" in err_event["data"]["error"]


def test_single_chapter_extraction_success(tmp_path):
    project_dir = str(tmp_path / "drama_ok")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)
    
    script_text = """## 第 1 章 · 灵剑初现

【场景】青云宗 · 后山紫竹林 · 晨 · 外

【动作】林渊擦去嘴角血迹，紧握手中的生锈铁剑。

林渊：三百年了，我终于重修归来！

【动作】苏清雪推开竹门走入。

苏清雪：林渊，你果然还在这里。
"""
    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write(script_text)

    events = asyncio.run(_run_extract({
        "project": project_dir,
        "chapter": 1,
        "force": True,
    }))
    names = [e["event"] for e in events]

    assert "request_started" in names
    assert "progress" in names
    assert "request_finished" in names
    assert names[-1] == "done"

    done_payload = events[-1]["data"]["payload"]
    assert done_payload["ok"] is True
    assert done_payload["chapter"] == 1
    assert done_payload["count"] >= 2
    job_id = events[-1]["data"].get("job_id")
    assert job_id
    job = get_job(str(job_id))
    assert job is not None
    assert job["status"] == "done"
    assert job["type"] == "asset_extract"
    assert job["payload"]["stage"] == "assets"
    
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


def test_multi_chapter_extraction_success(tmp_path):
    project_dir = str(tmp_path / "drama_multi")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)

    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 章\n\n【场景】大殿 · 日 · 内\n\n楚阳：出发！")
    with open(os.path.join(project_dir, "scripts", "ch-002.md"), "w", encoding="utf-8") as f:
        f.write("## 第 2 章\n\n【场景】山谷 · 夜 · 外\n\n楚阳：小心敌袭！\n\n黑袍人：纳命来！")

    events = asyncio.run(_run_extract({
        "project": project_dir,
        "chapters": [1, 2],
    }))
    names = [e["event"] for e in events]

    assert names[-1] == "done"
    done_payload = events[-1]["data"]["payload"]
    assert "chapters" in done_payload
    assert len(done_payload["chapters"]) == 2
    assert done_payload["summary"]["succeeded"] == 2


def test_force_re_extract_clears_old_assets(tmp_path):
    """重新提取必须清掉本章旧资产，而不是把新结果 merge 进旧清单。"""
    project_dir = str(tmp_path / "drama_rebuild")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)
    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 章 · 灵剑初现\n\n【场景】青云宗 · 后山紫竹林 · 晨 · 外\n\n"
                "【动作】林渊擦去嘴角血迹，紧握手中的生锈铁剑。\n\n"
                "林渊：三百年了，我终于重修归来！\n\n"
                "苏清雪：林渊，你果然还在这里。\n")

    from studio_core import asset_store

    asset_store.ensure_empty_v2(project_dir)
    asset_store.mutate_batch(
        project_dir,
        expected_revision=0,
        ops=[
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "旧角色"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "旧外观"},
            {"op": "add_identity", "entity_id": "ENT-SCN-001", "base_code": "SCN-001", "kind": "scene", "canonical_name": "旧场景"},
            {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base", "label": "默认", "from": {"chapter": 1}, "design_text": "旧光"},
            {"op": "add_identity", "entity_id": "ENT-PRP-001", "base_code": "PRP-001", "kind": "prop", "canonical_name": "旧道具"},
            {"op": "add_look", "entity_id": "ENT-PRP-001", "variant_type": "base", "label": "默认", "from": {"chapter": 1}, "design_text": "旧材质"},
        ],
    )
    asset_list.render_wiring_sheet(project_dir, asset_list._project_registry(project_dir))

    events = asyncio.run(_run_extract({
        "project": project_dir,
        "ep": 1,
        "force": True,
    }))
    done = events[-1]["data"]["payload"]
    names = {item["name"] for item in done["items"]}

    assert "旧角色" not in names
    assert "旧场景" not in names
    assert "旧道具" not in names
    assert "林渊" in names
    assert any("已清除旧资产" in note for note in done["notes"])


def test_force_re_extract_archives_old_image_and_drops_manifest_entry(tmp_path):
    project_dir = str(tmp_path / "drama_rebuild_image")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)
    os.makedirs(os.path.join(project_dir, "assets", "ref"), exist_ok=True)
    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 章\n\n【场景】青云宗 · 后山 · 晨 · 外\n\n"
                "林渊：我终于回来了。\n")

    from studio_core import asset_store

    asset_store.ensure_empty_v2(project_dir)
    asset_store.mutate_batch(
        project_dir,
        expected_revision=0,
        ops=[
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "旧角色"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "旧外观"},
        ],
    )
    asset_list.render_wiring_sheet(project_dir, asset_list._project_registry(project_dir))
    image = os.path.join(project_dir, "assets", "ref", "CHR-001.png")
    with open(image, "wb") as f:
        f.write(b"old-image")
    from studio_core import fsio, ref_manifest
    fsio.atomic_json(ref_manifest.manifest_path(project_dir), {
        "schema": ref_manifest.SCHEMA_MANIFEST,
        "project": "drama_rebuild_image",
        "assets": {"CHR-001": {"master": {"file": "assets/ref/CHR-001.png"}}},
    })

    events = asyncio.run(_run_extract({
        "project": project_dir, "ep": 1, "force": True,
    }))
    done = events[-1]["data"]["payload"]

    assert not os.path.exists(image)
    backups = os.path.join(project_dir, ".tmp", "backups")
    moved = [os.path.join(root, fn) for root, _dirs, files in os.walk(backups)
             for fn in files if fn == "CHR-001.png"]
    assert moved
    assert ref_manifest.load_manifest(project_dir)["assets"] == {}
    assert any("已清除旧图" in note for note in done["notes"])


def test_unexpected_failure_emits_error_event(tmp_path, monkeypatch):
    project_dir = str(tmp_path / "drama_stream_error")
    os.makedirs(os.path.join(project_dir, "scripts"), exist_ok=True)
    with open(os.path.join(project_dir, "scripts", "ch-001.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 章\n\n林渊：我终于回来了。\n")

    def fail_signature(*_args):
        raise RuntimeError("测试：资产签名计算失败")

    monkeypatch.setattr(asset_list, "chapter_signature", fail_signature)

    events = asyncio.run(_run_extract({
        "project": project_dir,
        "chapter": 1,
        "force": True,
    }))

    kinds = [event["event"] for event in events]
    assert "request_started" in kinds
    assert "progress" in kinds
    assert "error" in kinds
    assert kinds[-1] == "error", "失败终态只能是 error，不得再补 done"
    error_event = events[-1]["data"]
    assert "测试：资产签名计算失败" in error_event["error"]
    job = get_job(str(error_event["job_id"]))
    assert job is not None
    assert job["status"] == "failed"
    assert "测试：资产签名计算失败" in (job["error"] or "")
