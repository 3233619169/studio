# -*- coding: utf-8 -*-
"""全链路消歧、COS-NNN 服饰资产化、剧本/分镜修复回归测试（零付费调用）。"""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from server.core import db
from server.core.structured_llm import _prev_batch_tail_anchor
from server.job_runners.asset_runner import run_asset_extract
from server.job_runners.base import JobContext
from server.job_runners.image_runner import _resolve_reference_data_uris, run_asset_image
from server.job_runners.script_runner import run_script_generation, run_script_refine
from server.job_runners.storyboard_runner import run_storyboard_stream
from server.services import script_service
from studio_core import (
    asset_codes,
    asset_extract,
    asset_list,
    asset_media,
    asset_names,
    asset_prompt,
    asset_store,
    asset_timeline,
    compilers,
    continuity_ledger,
    storyboard_compiler,
)


def _png_bytes(color=(180, 180, 190)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format="PNG")
    return buf.getvalue()


def test_generic_epithet_and_resolve_name_classification():
    assert asset_names.is_generic_epithet("灰衣少年")
    assert asset_names.is_generic_epithet("青袍长老")
    assert asset_names.is_generic_epithet("蒙面黑衣人")
    assert asset_names.is_generic_epithet("杂役弟子")
    assert not asset_names.is_generic_epithet("张三")
    assert not asset_names.is_generic_epithet("灰衣少年甲")

    reg = asset_store.AssetRegistry(
        revision=1,
        identities={
            "ENT-CHR-001": asset_store.Identity(
                entity_id="ENT-CHR-001",
                base_code="CHR-001",
                kind="character",
                canonical_name="张三",
                names=[
                    asset_store.NameEntry(text="张三", kind="canonical", chapter=1, confirmed=True),
                    asset_store.NameEntry(text="灰衣少年", kind="epithet", chapter=1, confirmed=True),
                    asset_store.NameEntry(text="三少", kind="alias", chapter=1, confirmed=True),
                ],
            )
        },
    )
    assert asset_names.resolve_name(reg, "三少", "character")["status"] == "exact"
    res_ep = asset_names.resolve_name(reg, "灰衣少年", "character")
    assert res_ep["status"] == "ambiguous_epithet"
    assert res_ep["entity_id"] is None
    assert res_ep["candidates"] == ["ENT-CHR-001"]


def test_two_named_characters_sharing_epithet_never_merge_and_emit_proposal(tmp_path):
    proj = str(tmp_path / "epithet_named")
    asset_store.ensure_empty_v2(proj)

    r1 = asset_extract.apply_extracted_assets(
        proj,
        1,
        {
            "characters": [
                {
                    "name": "张三",
                    "aliases": ["灰衣少年"],
                    "costume_canonical": "灰衣粗布",
                    "evidence": "第1章灰衣少年张三登场",
                }
            ],
            "scenes": [],
            "props": [],
        },
    )
    assert len(r1["created"]) == 1

    r2 = asset_extract.apply_extracted_assets(
        proj,
        2,
        {
            "characters": [
                {
                    "name": "李四",
                    "aliases": ["灰衣少年"],
                    "costume_canonical": "灰衣短打",
                    "evidence": "第2章灰衣少年李四现身",
                }
            ],
            "scenes": [],
            "props": [],
        },
    )
    assert len(r2["created"]) == 1
    reg = asset_store.load_registry(proj, strict=True)
    chars = sorted(
        (i for i in reg.identities.values() if i.kind == "character"),
        key=lambda i: i.base_code,
    )
    assert [c.canonical_name for c in chars] == ["张三", "李四"]
    assert any(n.text == "灰衣少年" and n.kind == "epithet" for n in chars[0].names)
    assert any(n.text == "灰衣少年" and n.kind == "epithet" for n in chars[1].names)
    assert len(r2["pending_proposals"]) == 1
    prop = r2["pending_proposals"][0]
    assert prop.kind == "merge"
    assert prop.payload["source_entity_id"] == "ENT-CHR-002"
    assert prop.payload["target_entity_id"] == "ENT-CHR-001"


def test_two_unnamed_epithets_stay_independent_and_emit_proposal(tmp_path):
    proj = str(tmp_path / "epithet_unnamed")
    asset_store.ensure_empty_v2(proj)

    asset_extract.apply_extracted_assets(
        proj,
        1,
        {"characters": [{"name": "灰衣少年", "costume_canonical": "灰衣"}], "scenes": [], "props": []},
    )
    r2 = asset_extract.apply_extracted_assets(
        proj,
        2,
        {"characters": [{"name": "灰衣少年", "costume_canonical": "灰衣"}], "scenes": [], "props": []},
    )
    reg = asset_store.load_registry(proj, strict=True)
    chars = [i for i in reg.identities.values() if i.kind == "character"]
    assert len(chars) == 2
    assert len(r2["pending_proposals"]) == 1
    assert r2["pending_proposals"][0].kind == "merge"


def test_add_and_remove_distinct_from_symmetry_and_blocks_future_merge(tmp_path):
    proj = str(tmp_path / "distinct_from")
    asset_store.ensure_empty_v2(proj)

    asset_extract.apply_extracted_assets(
        proj,
        1,
        {"characters": [{"name": "张三", "aliases": ["老三"]}], "scenes": [], "props": []},
    )
    asset_extract.apply_extracted_assets(
        proj,
        2,
        {"characters": [{"name": "李四", "aliases": ["老三"]}], "scenes": [], "props": []},
    )
    reg = asset_store.load_registry(proj, strict=True)
    assert len(reg.identities) == 2

    res = asset_store.mutate_batch(
        proj,
        expected_revision=reg.revision,
        ops=[
            {
                "op": "add_distinct_from",
                "entity_id": "ENT-CHR-001",
                "other_entity_id": "ENT-CHR-002",
                "reason": "confirmed distinct",
            }
        ],
    )
    reg_after = asset_store.load_registry(proj, strict=True)
    assert "ENT-CHR-002" in reg_after.identities["ENT-CHR-001"].distinct_from
    assert "ENT-CHR-001" in reg_after.identities["ENT-CHR-002"].distinct_from

    # 后续再次提取张三（带同名别名老三），绝不合并进李四
    asset_extract.apply_extracted_assets(
        proj,
        3,
        {"characters": [{"name": "张三", "aliases": ["老三"]}], "scenes": [], "props": []},
    )
    reg_ch3 = asset_store.load_registry(proj, strict=True)
    assert reg_ch3.identities["ENT-CHR-001"].merged_into is None
    assert reg_ch3.identities["ENT-CHR-002"].merged_into is None

    # 对称移除 distinct_from
    asset_store.mutate_batch(
        proj,
        expected_revision=reg_ch3.revision,
        ops=[
            {
                "op": "remove_distinct_from",
                "entity_id": "ENT-CHR-001",
                "other_entity_id": "ENT-CHR-002",
            }
        ],
    )
    reg_removed = asset_store.load_registry(proj, strict=True)
    assert reg_removed.identities["ENT-CHR-001"].distinct_from == []
    assert reg_removed.identities["ENT-CHR-002"].distinct_from == []
    assert res.revision > 0


def test_asset_runner_upserts_disambiguation_proposals(tmp_path, monkeypatch):
    proj = str(tmp_path / "runner_prop")
    Path(proj, "chapters").mkdir(parents=True)
    Path(proj, "chapters", "ch-002.txt").write_text("第2章\n灰衣少年李四走入大殿。", encoding="utf-8")
    asset_store.ensure_empty_v2(proj)
    asset_extract.apply_extracted_assets(
        proj,
        1,
        {"characters": [{"name": "张三", "aliases": ["灰衣少年"]}], "scenes": [], "props": []},
    )

    class FakeRouter:
        def __init__(self, project_dir=None):
            self.cfg = SimpleNamespace(models=SimpleNamespace(text="fake"), script_reasoning_effort="")

    async def fake_stream(agent, system_prompt, user_prompt):
        payload = json.dumps(
            {
                "characters": [
                    {
                        "name": "李四",
                        "aliases": ["灰衣少年"],
                        "costume_canonical": "灰衣",
                        "voice": "",
                        "affiliation": {},
                        "traits": [],
                        "marks": [],
                        "transient_states": [],
                    }
                ],
                "scenes": [],
                "props": [],
                "organizations": [],
            },
            ensure_ascii=False,
        )
        if getattr(agent, "validate_fn", None):
            ok, errs = agent.validate_fn(payload)
            assert ok, errs
        yield "text", payload

    async def fake_fill(*args, **kwargs):
        return {"ok": 0, "failed": 0}, []

    monkeypatch.setattr("server.core.provider_router.ProviderRouter", FakeRouter)
    monkeypatch.setattr(
        "server.core.structured_llm.build_text_agent",
        lambda *a, **k: SimpleNamespace(validate_fn=k.get("validate_fn")),
    )
    monkeypatch.setattr("server.core.structured_llm.run_agent_stream", fake_stream)
    monkeypatch.setattr("server.state.get_active_project_dir", lambda _v=None: proj)
    monkeypatch.setattr("server.services.asset_service.fill_prompts", fake_fill)

    db_path = str(tmp_path / "jobs.db")
    job = db.create_job("asset_extract", payload={"project": proj, "chapter": 2}, db_path=db_path)
    ctx = JobContext(job["id"], payload=job["payload"], db_path=db_path, job_type="asset_extract", project=proj)
    try:
        asyncio.run(run_asset_extract(ctx))
    finally:
        ctx.close()

    reg = asset_store.load_registry(proj, strict=True)
    assert any(p.kind == "merge" and p.status == "proposed" for p in reg.proposals)


def test_resolve_speaker_codes_ignores_epithets_and_ambiguity(tmp_path):
    proj = str(tmp_path / "speaker")
    asset_store.ensure_empty_v2(proj)
    asset_extract.apply_extracted_assets(
        proj, 1, {"characters": [{"name": "张三", "aliases": ["灰衣少年"]}], "scenes": [], "props": []}
    )
    asset_extract.apply_extracted_assets(
        proj, 2, {"characters": [{"name": "李四", "aliases": ["灰衣少年"]}], "scenes": [], "props": []}
    )

    data = {
        "segments": [
            {
                "segment_id": 1,
                "subjects": [],
                "shots": [
                    {
                        "no": 1,
                        "dialogue": [
                            {"speaker": "灰衣少年", "speaker_code": "", "line": "站住！"},
                            {"speaker": "张三", "speaker_code": "", "line": "你是谁？"},
                        ],
                    }
                ],
            }
        ]
    }
    storyboard_compiler.resolve_speaker_codes(data, proj)
    dlg = data["segments"][0]["shots"][0]["dialogue"]
    assert dlg[0]["speaker_code"] == ""
    assert dlg[1]["speaker_code"] == "CHR-001"


def test_costume_asset_generation_binding_ref_injection_and_timeline_deps(tmp_path):
    proj = str(tmp_path / "costume")
    asset_store.ensure_empty_v2(proj)

    res = asset_extract.apply_extracted_assets(
        proj,
        1,
        {
            "organizations": [
                {
                    "name": "青云宗",
                    "aliases": [],
                    "category": "sect",
                    "visual_palette": "青白",
                    "insignia": "云纹玉佩",
                    "rank_uniforms": [
                        {
                            "rank": "外门弟子",
                            "palette": "青白交领",
                            "fabric": "细麻布",
                            "silhouette": "广袖长袍",
                            "accessories": "云纹腰牌",
                            "evidence": "第1章",
                        }
                    ],
                }
            ],
            "characters": [
                {
                    "name": "陈平",
                    "costume_canonical": "青白交领，腰悬私家黑铁牌",
                    "affiliation": {
                        "org_name": "青云宗",
                        "rank": "外门弟子",
                        "membership_status": "member",
                    },
                },
                {
                    "name": "疑客",
                    "costume_canonical": "青色粗布短衣",
                    "affiliation": {
                        "org_name": "青云宗",
                        "rank": "外门弟子",
                        "membership_status": "unknown",
                    },
                },
                {
                    "name": "异客",
                    "costume_canonical": "玄黑披风",
                    "affiliation": {
                        "org_name": "青云宗",
                        "rank": "外门弟子",
                        "membership_status": "outsider",
                    },
                },
            ],
            "scenes": [],
            "props": [],
        },
    )
    assert any(item["kind"] == "costume" for item in res["created"])
    reg = asset_store.load_registry(proj, strict=True)

    cos_idents = [i for i in reg.identities.values() if i.kind == "costume"]
    assert len(cos_idents) == 1
    cos_ident = cos_idents[0]
    assert cos_ident.base_code == "COS-001"
    assert asset_codes.kind_for_code(cos_ident.base_code) == "costume"

    org = reg.organizations["ORG-001"]
    assert org.rank_uniforms[0].costume_entity_id == cos_ident.entity_id
    cos_look_uid = org.rank_uniforms[0].costume_look_uid
    assert cos_look_uid is not None

    # member 绑定 costume_look_uid 且保留个人配饰；unknown / outsider 不绑定
    look_by_name = {
        reg.identities[lk.entity_id].canonical_name: lk
        for lk in reg.looks.values()
        if lk.variant_type == "base"
    }
    assert look_by_name["陈平"].costume_look_uid == cos_look_uid
    assert "黑铁牌" in look_by_name["陈平"].design_text
    assert look_by_name["疑客"].costume_look_uid is None
    assert look_by_name["异客"].costume_look_uid is None

    # 校验服饰提示词规范与上下文注入
    views = asset_prompt.build_view_prompts_for_costume(
        reg.looks[cos_look_uid].design_text, name=cos_ident.canonical_name, project=proj
    )
    assert asset_prompt.hero_role_for_kind("costume") == "appearance"
    assert "3:4" in views["appearance"] and "纯平白底" in views["appearance"]
    assert "背面" in views["back"] and "1:1" in views["detail"]

    sb_ctx = asset_timeline.format_storyboard_assets_context(proj, 1)
    assert "COS-001" in sb_ctx
    assert "青云宗/外门弟子/member" in sb_ctx

    # 模拟分镜使用陈平，检查 RefPlan 元数据与 chapter_asset_deps 哈希随 COS-NNN 变更而变化
    Path(proj, "storyboard").mkdir(parents=True, exist_ok=True)
    sb_data = {
        "version": 1,
        "chapter": 1,
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 5,
                "subjects": [
                    {
                        "slot": 1,
                        "entity_id": "ENT-CHR-001",
                        "look_uid": look_by_name["陈平"].uid,
                        "look_id": "CHR-001",
                        "name": "陈平",
                    }
                ],
                "shots": [{"no": 1, "dur_sec": 5}],
            }
        ],
    }
    Path(proj, "storyboard", "ch-001.json").write_text(
        json.dumps(sb_data, ensure_ascii=False), encoding="utf-8"
    )
    # 给陈平与 COS-001 分别入库模拟图（零付费调用）
    asset_media.ingest(proj, _png_bytes((20, 40, 80)), look_by_name["陈平"].uid, "appearance", auto_approve=True)
    deps_before = asset_timeline.chapter_asset_deps(proj, 1)

    asset_media.ingest(proj, _png_bytes((100, 200, 120)), cos_look_uid, "appearance", auto_approve=True)
    deps_after_media = asset_timeline.chapter_asset_deps(proj, 1)
    assert deps_after_media["asset_digest"] != deps_before["asset_digest"]

    # 修改 COS-001 design_text 后依赖哈希再次变化
    reg_now = asset_store.load_registry(proj, strict=True)
    asset_store.mutate_batch(
        proj,
        expected_revision=reg_now.revision,
        ops=[{"op": "update_look", "look_uid": cos_look_uid, "patch": {"design_text": "墨青云纹深衣"}}],
    )
    deps_after_design = asset_timeline.chapter_asset_deps(proj, 1)
    assert deps_after_design["asset_digest"] != deps_after_media["asset_digest"]

    # image_runner._resolve_reference_data_uris 自动把已出图的 COS-001 母图注入参考图
    ref_uris = _resolve_reference_data_uris(proj, look_by_name["陈平"].uid, "appearance", "character")
    assert len(ref_uris) == 1
    assert ref_uris[0].startswith("data:image/png;base64,")

    # RefPlan 槽位携带 costume_look_uid 且不占额外槽位数
    ref_plan = compilers.resolve_segment_ref_plan(proj, 1, 1, "seedance20", data=sb_data, persist=False)
    assert len(ref_plan["slots"]) == 1
    assert ref_plan["slots"][0]["costume_look_uid"] == cos_look_uid


def test_script_runner_dynamic_format_and_refine_context_backup_stale(tmp_path, monkeypatch):
    for ratio, expected_token in (("16:9", "16:9 (横屏)"), ("9:16", "9:16 (竖屏)")):
        proj = str(tmp_path / f"fmt_{ratio.replace(':', '_')}")
        Path(proj, "chapters").mkdir(parents=True)
        Path(proj, "scripts").mkdir(parents=True)
        Path(proj, "studio_config.json").write_text(
            json.dumps({"format": {"ratio": ratio, "resolution": "720p"}}), encoding="utf-8"
        )
        Path(proj, "chapters", "ch-001.txt").write_text("第一章\n张三在山门前迎战强敌。", encoding="utf-8")
        asset_store.ensure_empty_v2(proj)
        asset_extract.apply_extracted_assets(
            proj, 1, {"characters": [{"name": "张三"}], "scenes": [], "props": []}
        )
        # 已有分镜以便验证 script_updated 标 stale
        Path(proj, "storyboard").mkdir(parents=True)
        Path(proj, "storyboard", "ch-001.json").write_text(
            json.dumps({"version": 1, "chapter": 1, "segments": [{"segment_id": 1, "shots": [{"no": 1}]}]}),
            encoding="utf-8",
        )

        captured_prompts = []

        class FakeRouter:
            def __init__(self, project_dir=None):
                self.cfg = SimpleNamespace(
                    models=SimpleNamespace(script="mock", text="mock"),
                    model="mock",
                    script_max_tokens=4000,
                    script_reasoning_effort="",
                    script_output_mode="text",
                )

        async def fake_stream(agent, system_prompt, user_prompt):
            captured_prompts.append((system_prompt, user_prompt))
            script_payload = json.dumps(
                {
                    "title": "山门交锋",
                    "scenes": [
                        {
                            "name": "山门 · 日 · 外",
                            "beats": [
                                {"type": "action", "text": "张三拔剑立于山门石阶前，目光凝视前方。"},
                                {"type": "dialogue", "speaker": "张三", "text": "来者何人，报上名来！"},
                            ],
                        }
                    ],
                    "hook": {"question": "石阶尽头的来客究竟是谁？", "trigger": "来人揭下斗笠"},
                },
                ensure_ascii=False,
            )
            if getattr(agent, "validate_fn", None):
                ok, errs = agent.validate_fn(script_payload)
                assert ok, errs
            yield "text", script_payload

        monkeypatch.setattr("server.core.provider_router.ProviderRouter", FakeRouter)
        monkeypatch.setattr(
            "server.core.structured_llm.build_text_agent",
            lambda *a, **k: SimpleNamespace(validate_fn=k.get("validate_fn")),
        )
        monkeypatch.setattr("server.core.structured_llm.run_agent_stream", fake_stream)
        monkeypatch.setattr("server.state.get_active_project_dir", lambda _v=None: proj)
        monkeypatch.setattr("studio_core.chapter_budget.script_body_floor", lambda *a, **k: 20)

        db_path = str(tmp_path / f"jobs_{ratio.replace(':', '_')}.db")
        job1 = db.create_job("script_generation", payload={"project": proj, "ep": 1}, db_path=db_path)
        ctx1 = JobContext(job1["id"], payload=job1["payload"], db_path=db_path, job_type="script_generation", project=proj)
        try:
            res1 = asyncio.run(run_script_generation(ctx1))
        finally:
            ctx1.close()
        assert res1["ok"] is True
        base_md = Path(proj, "01-影像基底.md").read_text(encoding="utf-8")
        assert expected_token in base_md
        # script_draft 注入了已建档核心资产名表
        assert "张三" in captured_prompts[-1][1]
        assert "已建档核心资产名表" in captured_prompts[-1][1]
        # 即使无 chapter_plan.json 也能正常记录前情账
        ledgers = continuity_ledger.load(proj)
        assert any(b.get("chapter") == 1 for b in ledgers["continuity"]["batches"])
        # 写盘后标记下游 stale
        stale_1 = asset_list.load_stale(proj)
        assert stale_1[1]["reason"] == "script_updated"

        # 精修分支测试（只验证一次）
        if ratio == "16:9":
            asset_list.clear_stale(proj, 1)
            job2 = db.create_job(
                "script_refine",
                payload={"project": proj, "ep": 1, "notes": "强化对白张力"},
                db_path=db_path,
            )
            ctx2 = JobContext(job2["id"], payload=job2["payload"], db_path=db_path, job_type="script_refine", project=proj)
            try:
                res2 = asyncio.run(run_script_refine(ctx2))
            finally:
                ctx2.close()
            assert res2["ok"] is True
            # 精修注入原著切片与已建档资产名表
            assert "张三在山门前迎战强敌" in captured_prompts[-1][1]
            assert "已建档核心资产名表" in captured_prompts[-1][1]
            # 精修写前备份生效
            versions = list(Path(proj, "deliver", ".versions", "ch-001").glob("ch-001.md.scriptgen.*"))
            assert len(versions) == 1
            # 精修写盘后重新标 stale
            assert asset_list.load_stale(proj)[1]["reason"] == "script_updated"

    # 直接调用 record_chapter_ledger 在无 chapter_plan.json 时也安全入账
    no_plan_proj = str(tmp_path / "no_plan")
    Path(no_plan_proj).mkdir(parents=True)
    script_service.record_chapter_ledger(no_plan_proj, 3)
    assert any(b.get("chapter") == 3 for b in continuity_ledger.load(no_plan_proj)["continuity"]["batches"])


def test_storyboard_runner_fails_explicitly_when_script_missing(tmp_path, monkeypatch):
    proj = str(tmp_path / "sb_missing")
    Path(proj, "scripts").mkdir(parents=True)
    monkeypatch.setattr("server.state.get_active_project_dir", lambda _v=None: proj)
    monkeypatch.setattr(
        "server.core.script_state.require_ready",
        lambda _p, _c: {"ok": True, "record": {}},
    )

    db_path = str(tmp_path / "sb_jobs.db")
    job = db.create_job("storyboard_stream", payload={"project": proj, "chapter": 1}, db_path=db_path)
    ctx = JobContext(job["id"], payload=job["payload"], db_path=db_path, job_type="storyboard_stream", project=proj)
    try:
        res = asyncio.run(run_storyboard_stream(ctx))
    finally:
        ctx.close()
    assert res["ok"] is False
    assert res["code"] == "script.missing"


def test_split_script_into_batches_splits_oversized_single_scene_and_tail_anchor():
    shots = "\n".join(
        f"【镜 {i}】近景 · 固定 ｜ 2.0s\n【动作】张三向前迈出第 {i} 步并挥剑格挡来袭。\n"
        for i in range(1, 26)
    )
    script = "## 第 1 章\n\n【场景】古神殿 · 夜 · 内\n\n" + shots
    batches = storyboard_compiler.split_script_into_batches(script, max_chars=800, max_shots=10)
    assert len(batches) >= 3
    for b in batches:
        assert "【场景】古神殿 · 夜 · 内" in b

    anchor = _prev_batch_tail_anchor(
        {
            "segments": [
                {
                    "subjects": [{"name": "张三"}],
                    "shots": [
                        {"size": "特写", "move": "推镜", "script_action": "张三长剑归鞘，目光冷峻", "emotion": "警觉"}
                    ],
                }
            ]
        }
    )
    assert anchor.startswith("【上批尾镜承接】")
    assert len(anchor) <= 120
    assert "张三" in anchor


def test_image_runner_blocks_derived_view_when_only_costume_exists(tmp_path):
    """角色 Look 已绑定有主图的 COS-NNN，但角色自身尚无 appearance 母图时，
    衍生视角 / 非 base 变体不得仅凭 costume_uris 绕过无母图拦截（返回 []，runner 显式失败）。"""
    proj = str(tmp_path / "guard_costume_only")
    Path(proj, "chapters").mkdir(parents=True)
    Path(proj, "scripts").mkdir(parents=True)
    asset_store.ensure_empty_v2(proj)

    asset_store.mutate_batch(proj, expected_revision=0, ops=[
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "陈平"},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "默认", "from": {"chapter": 1}, "design_text": "陈平"},
        {"op": "add_identity", "entity_id": "ENT-COS-001", "base_code": "COS-001",
         "kind": "costume", "canonical_name": "宗门制服"},
        {"op": "add_look", "entity_id": "ENT-COS-001", "variant_type": "base",
         "label": "制服主图", "from": {"chapter": 1}, "design_text": "青白广袖长袍"},
    ])
    reg = asset_store.load_registry(proj, strict=True)
    char_base = next(
        lk for lk in reg.looks.values()
        if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "base"
    )
    cos_look = next(lk for lk in reg.looks.values() if lk.entity_id == "ENT-COS-001")

    asset_store.mutate_batch(proj, expected_revision=reg.revision, ops=[
        {"op": "update_look", "look_uid": char_base.uid,
         "patch": {"costume_look_uid": cos_look.uid}},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "outfit",
         "label": "变体造型", "from": {"chapter": 1}, "parent_uid": char_base.uid,
         "costume_look_uid": cos_look.uid, "design_text": "变体"},
    ])
    reg = asset_store.load_registry(proj, strict=True)
    outfit_look = next(
        lk for lk in reg.looks.values()
        if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "outfit"
    )

    # 仅 COS 制服槽位有已入库主图；角色母图槽位全空
    asset_media.ingest(proj, _png_bytes(), cos_look.uid, "appearance",
                      provider_policy="anime")
    cos_entry = asset_media.index(proj).get(cos_look.uid, {}).get("appearance", [])[0]
    asset_media.review(proj, cos_look.uid, cos_entry["media_id"], "approved")

    # 全身比例 / 四分之三侧 / 非 base 变体 appearance：一律 []，不得回拼制服参考图
    assert _resolve_reference_data_uris(proj, char_base.uid, "full_body_proportion", "character") == []
    assert _resolve_reference_data_uris(proj, char_base.uid, "three_quarter", "character") == []
    assert _resolve_reference_data_uris(proj, outfit_look.uid, "appearance", "character") == []

    # runner 在缺母图时显式拦截，不触碰付费模型
    db_path = str(tmp_path / "guard_costume_only.db")
    job = db.create_job("asset_image", payload={
        "handler": "asset_image", "project_dir": proj, "look_uid": outfit_look.uid,
        "role": "appearance", "prompt": "陈平半身像，国风玄幻", "model": "", "attempt": 1,
        "provider_policy": "trusted_model_output",
    }, db_path=db_path)
    ctx = JobContext(job["id"], payload=job["payload"], db_path=db_path,
                     job_type="asset_image", project=proj)
    try:
        result = asyncio.run(run_asset_image(ctx))
    finally:
        ctx.close()
    assert result["ok"] is False
    assert result["stage"] == "asset_image"
    assert "母图" in result["error"]


def test_prev_batch_tail_anchor_reads_action_cn():
    """尾镜锚点优先读取 action_cn；镜头只含 action_cn 时不得漏成空落点。"""
    anchor = _prev_batch_tail_anchor({
        "segments": [{
            "subjects": [{"name": "陈平"}],
            "shots": [{
                "size": "中景", "move": "推",
                "action_cn": "陈平拔剑立于山门石阶前，目光锁住来者",
                "emotion": "紧绷",
            }],
        }],
    })
    assert anchor.startswith("【上批尾镜承接】")
    assert "陈平拔剑立于山门石阶前" in anchor
    assert "落点:" in anchor
    assert len(anchor) <= 120
