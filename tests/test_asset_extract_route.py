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
from server.routers import assets as assets_router  # noqa: E402
from server.services import asset_service  # noqa: E402
from tests._stage_runner import run_stage_events  # noqa: E402

_REAL_FILL_PROMPTS = asset_service.fill_prompts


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

    monkeypatch.setattr(asset_service, "fill_prompts", fake_fill)
    monkeypatch.setattr(asset_service, "ProviderRouter", FakeRouter)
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
    # 双通道提取源（原著优先、剧本补白）都缺失时才报错
    assert "原著切片与剧本均未生成" in err_event["data"]["error"]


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


def test_fill_prompts_validates_retries_and_forwards_stream_events(tmp_path, monkeypatch):
    from studio_core import asset_store

    project_dir = str(tmp_path / "drama_prompt_stream")
    asset_store.mutate_batch(project_dir, expected_revision=0, ops=[
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "叶飞"},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1}, "design_text": "青衫少年"},
    ])
    data = {"items": [{"code": "CHR-001", "name": "叶飞", "kind": "character", "chapters": [1]}]}
    row = {
        "code": "CHR-001", "kind": "character",
        "appearance": [
            "① 脸型骨相：窄长脸", "② 眉形：剑眉", "③ 眼型眼窝：丹凤眼",
            "④ 瞳色反光：深黑", "⑤ 鼻梁山根：挺拔", "⑥ 唇形唇色：薄唇",
            "⑦ 下颌线：清晰", "⑧ 耳廓：贴颅", "⑨ 标志性特征：左眉尾小痣",
            "⑩ 面部肌肉与肤色：冷白",
        ],
        "costume": ["① 主色：月白", "② 材质：棉麻", "③ 层次：外袍/腰带",
                    "④ 纹样：袖口暗纹", "⑤ 配饰：木簪", "⑥ 磨损：袖口起毛"],
        "height_cm": 175, "head_ratio": 7.5, "age": 17,
        "appearance_lock": (
            "Ye Fei: a 17-year-old Chinese man, narrow face with a defined jawline, sword brows, "
            "almond eyes, deep black irises, straight nose, thin pale lips, close-set ears, "
            "a small mole at the end of his left brow, cool pale skin; moon-white cross-collar "
            "long robe, cotton-linen, outer robe over inner garment with a waist sash, dark "
            "embroidered cuffs, wooden hairpin, slightly frayed cuffs. 175cm."
        ),
        "short_lock": "Ye Fei: low black hair; narrow face; moon-white robe.",
        "voice": "Voice: low and clear; measured pace.",
    }
    captured = {}

    class FakeRouter:
        def __init__(self, **_kwargs):
            self.cfg = SimpleNamespace(
                models=SimpleNamespace(text="test-model"),
                model="test-model",
                script_reasoning_effort="medium",
            )

    def fake_build_agent(cfg, **kwargs):
        captured.update(kwargs)
        captured["cfg"] = cfg
        return SimpleNamespace(validate_fn=kwargs["validate_fn"])

    async def fake_stream(agent, _system, _user):
        invalid = dict(row, height_cm=None)
        ok, errors = agent.validate_fn(json.dumps(invalid, ensure_ascii=False))
        assert ok is False
        assert any("身高" in error for error in errors)
        valid_raw = json.dumps(row, ensure_ascii=False)
        assert agent.validate_fn(valid_raw) == (True, [])
        yield "thinking", "正在核对人物比例。"
        yield "notice", "正在写入提示词"
        yield "text", valid_raw
        await asyncio.sleep(0.1)

    monkeypatch.setattr(asset_service, "ProviderRouter", FakeRouter)
    monkeypatch.setattr(asset_service, "build_text_agent", fake_build_agent)
    monkeypatch.setattr(asset_service, "run_agent_stream", fake_stream)
    monkeypatch.setattr(asset_service, "PROMPT_HEARTBEAT_SECONDS", 0.01)
    events = []
    counts, notes = asyncio.run(_REAL_FILL_PROMPTS(
        project_dir, 1, data, force=True,
        on_event=lambda kind, payload: events.append((kind, payload)),
        reasoning_effort="high",
    ))

    assert counts == {"ok": 1, "failed": 0}, notes
    assert captured["trace_stage"] == "asset_prompt"
    assert captured["trace_gate_name"] == "asset_prompt_batch"
    assert captured["reasoning_effort"] == "high"
    kinds = [kind for kind, _payload in events]
    assert "thinking" in kinds
    assert "progress" in kinds
    assert "heartbeat" in kinds
    locks = asset_store.load_registry(project_dir, strict=True).identities["ENT-CHR-001"].prompt_locks
    assert locks.updated_at
    assert "叶飞" in locks.master_prompt and "17岁" in locks.master_prompt


def test_fill_prompts_uses_larger_budget_and_preserves_accepted_rows_after_final_retry(tmp_path, monkeypatch):
    from studio_core import asset_store

    project_dir = str(tmp_path / "drama_prompt_final_retry")
    asset_store.mutate_batch(project_dir, expected_revision=0, ops=[
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "叶飞"},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1}, "design_text": "青衫少年"},
        {"op": "add_identity", "entity_id": "ENT-CHR-002", "base_code": "CHR-002",
         "kind": "character", "canonical_name": "张超"},
        {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1}, "design_text": "灰衣少年"},
    ])
    data = {"items": [
        {"code": "CHR-001", "name": "叶飞", "kind": "character", "chapters": [1]},
        {"code": "CHR-002", "name": "张超", "kind": "character", "chapters": [1]},
    ]}

    def character_row(code, name, pinyin):
        return {
            "code": code, "kind": "character",
            "appearance": [
                "① 脸型骨相：窄长脸", "② 眉形：剑眉", "③ 眼型眼窝：丹凤眼",
                "④ 瞳色反光：深黑", "⑤ 鼻梁山根：挺拔", "⑥ 唇形唇色：薄唇",
                "⑦ 下颌线：清晰", "⑧ 耳廓：贴颅", "⑨ 标志性特征：左眉尾小痣",
                "⑩ 面部肌肉与肤色：冷白",
            ],
            "costume": ["① 主色：月白", "② 材质：棉麻", "③ 层次：外袍/腰带",
                        "④ 纹样：袖口暗纹", "⑤ 配饰：木簪", "⑥ 磨损：袖口起毛"],
            "height_cm": 175, "head_ratio": 7.5, "age": 17,
            "appearance_lock": (
                f"{pinyin}: a 17-year-old Chinese man, narrow face with a defined jawline, sword brows, "
                "almond eyes, deep black irises, straight nose, thin pale lips, close-set ears, "
                "a small mole at the end of his left brow, cool pale skin; moon-white cross-collar "
                "long robe, cotton-linen, outer robe over inner garment with a waist sash, dark "
                "embroidered cuffs, wooden hairpin, slightly frayed cuffs. 175cm."
            ),
            "short_lock": f"{pinyin}: low black hair; narrow face; moon-white robe.",
            "voice": "Voice: low and clear; measured pace.",
        }

    valid_first = character_row("CHR-001", "叶飞", "Ye Fei")
    invalid_second = character_row("CHR-002", "张超", "Zhang Chao")
    invalid_second["height_cm"] = None
    captured = {}

    class FakeRouter:
        def __init__(self, **_kwargs):
            self.cfg = SimpleNamespace(
                models=SimpleNamespace(text="test-model"),
                model="test-model",
                script_reasoning_effort="medium",
            )

    def fake_build_agent(cfg, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(validate_fn=kwargs["validate_fn"])

    async def fake_stream(agent, _system, _user):
        first_only = json.dumps(valid_first, ensure_ascii=False)
        assert agent.validate_fn(first_only)[0] is False
        both = "\n".join([
            first_only,
            json.dumps(invalid_second, ensure_ascii=False),
        ])
        assert agent.validate_fn(both)[0] is False
        final_invalid = json.dumps(invalid_second, ensure_ascii=False)
        assert agent.validate_fn(final_invalid) == (True, [])
        yield "text", final_invalid

    monkeypatch.setattr(asset_service, "ProviderRouter", FakeRouter)
    monkeypatch.setattr(asset_service, "build_text_agent", fake_build_agent)
    monkeypatch.setattr(asset_service, "run_agent_stream", fake_stream)
    counts, notes = asyncio.run(_REAL_FILL_PROMPTS(
        project_dir, 1, data, force=True,
    ))

    assert captured.get("max_tokens") is None, \
        "提示词补全不设限（C-BUDGET@4：不传 max_tokens，模型自然写完，避免小上限截断整批 JSONL）"
    assert captured["retries"] == 2
    assert counts == {"ok": 1, "failed": 1}, notes
    reg = asset_store.load_registry(project_dir, strict=True)
    assert reg.identities["ENT-CHR-001"].prompt_locks.master_prompt
    assert "叶飞" in reg.identities["ENT-CHR-001"].prompt_locks.master_prompt

