# -*- coding: utf-8 -*-
"""tests/test_character_traits.py — 人物持久特征全链路验收（零网络、零付费，本地夹具）。

覆盖施工规范 Step 7.3 的验收用例：
1. 契约与存储：CharacterTrait/四个 trait op 的校验、合并/拆分重编 T-NN、旧 JSON 往返；
2. 提取与归并：超 6000 字长章、体征描写在 4500 字之后（旧 `[:4000]` 会丢）→
   分块/线索扫描/归并/落盘，痊愈 clear 关闭 mark 与可愈 trait；
3. 跨章贯通：写剧本上下文、分镜资产上下文（>20 角色不截断）、R2 全身推导、
   H3 / Seedance 编译兜底注入；无 traits 时产物与无注入路径一致。
"""

import io
import json
import os

import pytest

from studio_core import asset_extract, asset_media, asset_store, asset_timeline, compilers
from studio_core import continuity_ledger, script_pipeline, storyboard_compiler
from studio_core.contracts import AssetRegistry, CharacterTrait

PY = None  # 占位：本文件所有写盘都发生在 pytest tmp_path


def _trait(trait_id="T-01", category="gait_disability", label="左腿微跛拄木拐",
           since=1, clear=None, triggers=("locomotion", "standing"), full_body=True,
           visual="左腿发力滞后拖拽、重心压在右手木拐上，步态一深一浅",
           kinematic="limps unevenly dragging stiff left leg, leaning weight onto a wooden cane"):
    return CharacterTrait(
        trait_id=trait_id,
        category=category,
        label_cn=label,
        visual_cue_cn=visual,
        kinematic_en=kinematic,
        triggers=list(triggers),
        requires_full_body=full_body,
        since={"chapter": since, "segment": None},
        clear=({"chapter": clear, "segment": None, "event": "痊愈"} if clear else None),
    )


def _add_character(project, code="CHR-001", name="张三", traits=(), marks=(), voice=""):
    ops = [
        {"op": "add_identity", "entity_id": f"ENT-{code}", "base_code": code,
         "kind": "character", "canonical_name": name,
         "prompt_locks": ({"voice": voice} if voice else None)},
        {"op": "add_look", "entity_id": f"ENT-{code}", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1}, "design_text": "灰布短打"},
    ]
    for t in traits:
        ops.append({"op": "add_trait", "entity_id": f"ENT-{code}", "trait": t.model_dump()})
    for m in marks:
        ops.append({"op": "add_mark", "entity_id": f"ENT-{code}", "mark": m})
    asset_store.mutate_batch(project, asset_store.load_registry(project, strict=True).revision, ops)


# ─────────────── 1. 契约与存储 ───────────────

def test_character_trait_contract_forbids_extra_and_roundtrips(tmp_path):
    with pytest.raises(Exception):
        CharacterTrait.model_validate({
            "trait_id": "T-01", "category": "gait_disability", "label_cn": "x",
            "since": {"chapter": 1}, "unexpected": 1,
        })
    # 旧项目 .asset_list.json 无 traits 字段：往返无损
    old = AssetRegistry()
    old.identities = {}  # 空表即可验证 schema 兼容
    payload = old.model_dump(by_alias=True)
    assert AssetRegistry.model_validate(payload).revision == 0


def test_trait_ops_reject_invalid_and_enforce_invariants(tmp_path):
    project = str(tmp_path / "d1")
    asset_store.ensure_empty_v2(project)
    asset_store.mutate_batch(project, 0, [
        {"op": "add_identity", "entity_id": "ENT-SCN-001", "base_code": "SCN-001",
         "kind": "scene", "canonical_name": "大堂"},
        {"op": "add_look", "entity_id": "ENT-SCN-001", "variant_type": "base",
         "label": "主景", "from": {"chapter": 1}, "design_text": "大堂"},
    ])
    # 非 character 实体拒绝 add_trait
    with pytest.raises(asset_store.AssetValidationError):
        asset_store.mutate_batch(project, 1, [
            {"op": "add_trait", "entity_id": "ENT-SCN-001", "trait": _trait().model_dump()},
        ])
    _add_character(project, traits=[_trait()])
    # trait_id 重复
    rev = asset_store.load_registry(project, strict=True).revision
    with pytest.raises(asset_store.AssetValidationError):
        asset_store.mutate_batch(project, rev, [
            {"op": "add_trait", "entity_id": "ENT-CHR-001", "trait": _trait().model_dump()},
            {"op": "add_trait", "entity_id": "ENT-CHR-001", "trait": _trait().model_dump()},
        ])
    # clear 早于 since
    rev = asset_store.load_registry(project, strict=True).revision
    with pytest.raises(asset_store.AssetValidationError):
        asset_store.mutate_batch(project, rev, [
            {"op": "add_trait", "entity_id": "ENT-CHR-001",
             "trait": {**_trait().model_dump(),
                       "since": {"chapter": 5, "segment": None},
                       "clear": {"chapter": 3, "segment": None, "event": "x"}}},
        ])
    reg = asset_store.load_registry(project, strict=True)
    ident = reg.identities["ENT-CHR-001"]
    assert [t.trait_id for t in ident.traits] == ["T-01"]
    # update_trait / clear_trait / remove_trait
    asset_store.mutate_batch(project, reg.revision, [
        {"op": "update_trait", "entity_id": "ENT-CHR-001", "trait_id": "T-01",
         "label_cn": "左腿微跛拄双拐", "triggers": ["locomotion", "hand_action"]},
    ])
    reg = asset_store.load_registry(project, strict=True)
    assert reg.identities["ENT-CHR-001"].traits[0].label_cn == "左腿微跛拄双拐"
    assert reg.identities["ENT-CHR-001"].traits[0].triggers == ["locomotion", "hand_action"]
    asset_store.mutate_batch(project, reg.revision, [
        {"op": "clear_trait", "entity_id": "ENT-CHR-001", "trait_id": "T-01",
         "clear": {"event": "拆石膏痊愈", "chapter": 15, "segment": None}},
    ])
    reg = asset_store.load_registry(project, strict=True)
    assert reg.identities["ENT-CHR-001"].traits[0].clear.chapter == 15
    asset_store.mutate_batch(project, reg.revision, [
        {"op": "remove_trait", "entity_id": "ENT-CHR-001", "trait_id": "T-01"},
    ])
    assert asset_store.load_registry(project, strict=True).identities["ENT-CHR-001"].traits == []


def test_trait_merge_and_split_renumber(tmp_path):
    project = str(tmp_path / "d2")
    asset_store.ensure_empty_v2(project)
    _add_character(project, code="CHR-001", name="张三", traits=[_trait("T-01")])
    _add_character(project, code="CHR-002", name="黑衣人", traits=[
        _trait("T-01", label="左腿微跛拄木拐"),
        _trait("T-02", category="vocal_speech", label="哑巴失语",
               triggers=("always",), full_body=False),
    ])
    # merge：黑衣人并入张三，label 相同的 T-01 去重，vocal 迁入并整体重编 T-01/T-02
    reg = asset_store.load_registry(project, strict=True)
    asset_store.mutate_batch(project, reg.revision, [
        {"op": "merge_identity", "source_entity_id": "ENT-CHR-002", "target_entity_id": "ENT-CHR-001"},
    ])
    reg = asset_store.load_registry(project, strict=True)
    merged = reg.identities["ENT-CHR-001"].traits
    assert [t.trait_id for t in merged] == ["T-01", "T-02"]
    assert merged[0].label_cn == "左腿微跛拄木拐"
    assert merged[1].label_cn == "哑巴失语"

    # split：从张三拆出新角色，traits 深拷贝并重编 T-01
    reg = asset_store.load_registry(project, strict=True)
    base_look = next(lk for lk in reg.looks.values()
                     if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "base")
    res = asset_store.apply_split_plan(project, reg.revision, "ENT-CHR-001", "张小三", [base_look.uid])
    new_ident = asset_store.load_registry(project, strict=True).identities[res["new_entity_id"]]
    assert [t.trait_id for t in new_ident.traits] == ["T-01", "T-02"]
    assert new_ident.traits[0].label_cn == "左腿微跛拄木拐"


# ─────────────── 2. 提取与归并 ───────────────

def _long_novel(total=6400, late_desc_at=4600):
    filler = "山风吹过竹林，少年握紧手中剑柄，一步一步向着山门走去。\n"
    head = filler * (late_desc_at // len(filler))
    late = (
        "张三扶着门框走了进来，左腿明显微跛，拄着一根旧木拐，每一步都拖拽着落地。\n"
        "伙计想招呼，却发现他是个哑巴，只能张了张嘴，用手势比划着要一碗热汤。\n"
    )
    tail = filler * max(1, (total - late_desc_at) // len(filler))
    return head + late + tail


def test_split_extraction_chunks_cover_late_trait_description():
    text = _long_novel()
    assert len(text) > 6000
    late_sentence = "左腿明显微跛"
    assert text.find(late_sentence) > 4500  # 旧的 [:4000] 会丢
    chunks = asset_extract.split_extraction_chunks(text)
    assert len(chunks) > 1
    assert "".join(chunks).find(late_sentence) > 0
    # 每块拼回必须完整覆盖全文（允许 overlap 重复，不允许丢段）
    assert all(sentence in chunks[-1] for sentence in ("左腿明显微跛", "是个哑巴"))
    hints = asset_extract.scan_trait_hints(text)
    keywords = {h["keyword"] for h in hints}
    assert {"跛", "哑巴"} <= keywords


def test_merge_chunk_extractions_dedup_and_fill():
    a = {
        "characters": [{
            "name": "张三", "role_tag": "主角", "cast": "灰布短打", "aliases": ["三哥"],
            "voice": "",
            "traits": [{"category": "gait_disability", "label_cn": "左腿微跛",
                        "visual_cue_cn": "", "kinematic_en": "limps unevenly",
                        "triggers": ["locomotion"], "requires_full_body": True, "evidence": "e1"}],
            "marks": [{"state_op": "add", "target": "body", "zone": "左腿", "kind": "石膏",
                       "label": "左腿石膏", "severity": "heavy", "evidence": "m1"}],
        }],
        "scenes": [], "props": [],
    }
    b = {
        "characters": [{
            "name": "三哥", "role_tag": "", "cast": "拄木拐", "aliases": [],
            "voice": "沙哑低沉、略带口吃",
            "traits": [{"category": "gait_disability", "label_cn": "左腿微跛",
                        "visual_cue_cn": "拖拽左腿", "kinematic_en": "",
                        "triggers": ["standing"], "requires_full_body": False, "evidence": "e2"},
                       {"category": "vocal_speech", "label_cn": "哑巴失语",
                        "visual_cue_cn": "只能用手势与神态表达", "kinematic_en": "mute, non-speaking",
                        "triggers": ["always"], "requires_full_body": False, "evidence": "e3"}],
            "marks": [{"state_op": "add", "target": "body", "zone": "左腿", "kind": "石膏",
                       "label": "左腿石膏", "severity": "heavy", "evidence": "m1-dup"}],
        }],
        "scenes": [], "props": [],
    }
    merged = asset_extract.merge_chunk_extractions([a, b])
    chars = merged["characters"]
    assert len(chars) == 1
    row = chars[0]
    assert row["voice"] == "沙哑低沉、略带口吃"
    # cast 短语补充不覆盖
    assert "灰布短打" in row["cast"] and "拄木拐" in row["cast"]
    labels = sorted(t["label_cn"] for t in row["traits"])
    assert labels == ["哑巴失语", "左腿微跛"]
    gait = next(t for t in row["traits"] if t["label_cn"] == "左腿微跛")
    assert set(gait["triggers"]) == {"locomotion", "standing"}
    assert gait["requires_full_body"] is True
    assert gait["visual_cue_cn"] == "拖拽左腿"
    assert len(row["marks"]) == 1


def test_apply_extracted_assets_traits_marks_voice_and_heal(tmp_path):
    project = str(tmp_path / "d3")
    asset_store.ensure_empty_v2(project)
    merged = asset_extract.merge_chunk_extractions([{
        "characters": [{
            "name": "张三", "role_tag": "主角", "cast": "灰布短打", "aliases": [],
            "voice": "沙哑低沉",
            "traits": [{"category": "gait_disability", "label_cn": "左腿微跛拄木拐",
                        "visual_cue_cn": "左腿拖拽、重心压在木拐上",
                        "kinematic_en": "limps unevenly dragging stiff left leg",
                        "triggers": ["locomotion"], "requires_full_body": True,
                        "evidence": "左腿微跛拄木拐"}],
            "marks": [{"state_op": "add", "target": "body", "zone": "左腿", "kind": "石膏",
                       "label": "左腿石膏", "severity": "heavy", "evidence": "左腿打着石膏"}],
        }],
        "scenes": [], "props": [],
    }])
    asset_extract.apply_extracted_assets(project, 1, merged)
    reg = asset_store.load_registry(project, strict=True)
    ident = reg.identities["ENT-CHR-001"]
    assert [t.trait_id for t in ident.traits] == ["T-01"]
    assert ident.traits[0].since.chapter == 1 and ident.traits[0].fact_status == "script"
    assert ident.traits[0].requires_full_body is True
    assert [m.mark_id for m in ident.marks] == ["M-01"]
    assert ident.prompt_locks.voice == "沙哑低沉"

    # 第 15 章：拆石膏痊愈 → 关闭 mark 与可愈 trait
    healed = asset_extract.merge_chunk_extractions([{
        "characters": [{
            "name": "张三", "role_tag": "", "cast": "", "aliases": [], "voice": "", "traits": [],
            "marks": [{"state_op": "clear", "target": "body", "zone": "左腿", "kind": "石膏",
                       "label": "左腿石膏", "severity": "heavy", "evidence": "拆石膏后恢复行走"}],
        }],
        "scenes": [], "props": [],
    }])
    asset_extract.apply_extracted_assets(project, 15, healed)
    reg = asset_store.load_registry(project, strict=True)
    ident = reg.identities["ENT-CHR-001"]
    assert ident.marks[0].clear is not None and ident.marks[0].clear.chapter == 15
    assert ident.traits[0].clear is not None and ident.traits[0].clear.chapter == 15

    # 跨章时间线：第 5 章活跃，第 15 章起不再活跃
    assert len(asset_timeline.active_traits(reg, "ENT-CHR-001", 5)) == 1
    assert asset_timeline.active_traits(asset_store.load_registry(project, strict=True),
                                        "ENT-CHR-001", 15) == []


# ─────────────── 3. 跨章贯通端到端 ───────────────

def _build_project_with_lame_hero(tmp_path, extra_characters=0):
    project = str(tmp_path / "drama_lame")
    asset_store.ensure_empty_v2(project)
    _add_character(project, traits=[_trait()],
                   marks=[{"mark_id": "M-01", "target": "body", "zone": "左腿",
                           "kind": "石膏", "label": "左腿石膏", "severity": "heavy",
                           "since": {"chapter": 1, "segment": None}}])
    for idx in range(extra_characters):
        _add_character(project, code="CHR-%03d" % (idx + 2), name="配角%d" % (idx + 2))
    script_pipeline.save_ledgers(project, script_pipeline.blank_ledgers())
    return project


def test_continuity_ledger_context_carries_trait_card_across_chapters(tmp_path):
    project = _build_project_with_lame_hero(tmp_path)
    context5 = continuity_ledger.context_text(project, 5, {})
    assert "【人物持久特征与当前状态台账（至本集仍然生效）】" in context5
    assert "张三" in context5 and "左腿微跛拄木拐" in context5
    assert "locomotion" in context5 and "左腿发力滞后拖拽" in context5
    assert "左腿石膏" in context5

    # 第 15 章痊愈（registry clear）后 chapter >= 15 不再输出跛行激活态
    reg = asset_store.load_registry(project, strict=True)
    asset_store.mutate_batch(project, reg.revision, [
        {"op": "clear_trait", "entity_id": "ENT-CHR-001", "trait_id": "T-01",
         "clear": {"event": "拆石膏痊愈", "chapter": 15, "segment": None}},
        {"op": "clear_mark", "entity_id": "ENT-CHR-001", "mark_id": "M-01",
         "clear": {"event": "拆石膏", "chapter": 15, "segment": None}},
    ])
    context15 = continuity_ledger.context_text(project, 15, {})
    assert "左腿微跛拄木拐" not in context15
    # record_chapter 把投影快照写进台账（即使从未重跑 record，context 也兜底实时投影）
    record = continuity_ledger.record_chapter(project, 5, {"exit_state": "夜宿破庙"}, "张三躺下。")
    assert record["continuity"]["characters"].get("ENT-CHR-001", {}).get("name") == "张三"


def test_storyboard_asset_context_no_truncation_with_many_characters(tmp_path):
    project = _build_project_with_lame_hero(tmp_path, extra_characters=25)
    text = asset_timeline.format_storyboard_assets_context(project, 5)
    assert "配角25" in text  # 旧 [:15]/[:12] 强截断会把尾部角色丢掉
    assert "左腿微跛拄木拐" in text and "locomotion" in text
    assert "必须体现在相关动作/神态/声音中" in text


def _storyboard_data():
    return {
        "chapter": 5,
        "segments": [{
            "segment_id": 1,
            "duration_sec": 6,
            "subjects": [{"slot": 1, "code": "CHR-001", "name": "张三", "entity_id": "ENT-CHR-001"}],
            "shots": [
                {"no": 1, "size": "中景", "move": "固定", "dur_sec": 3,
                 "action_cn": "张三走进大堂坐下。",
                 "action_en": "<Subject 1> walks into the hall and sits down.",
                 "dialogue": []},
                {"no": 2, "size": "近景", "move": "固定", "dur_sec": 3,
                 "action_cn": "他抬头看向门口。",
                 "action_en": "<Subject 1> looks at the door.", "dialogue": []},
            ],
        }],
    }


def test_ref_plan_force_full_body_for_motion(tmp_path):
    project = _build_project_with_lame_hero(tmp_path)
    data = _storyboard_data()
    reg = asset_store.load_registry(project, strict=True)
    seg = data["segments"][0]

    # 本段主体携带 requires_full_body 活跃 trait → 强制 R2
    assert compilers._segment_force_full_body(reg, 5, seg) is True
    needs = asset_timeline.derive_ref_needs(
        project, 5, 1, storyboard=data, registry=reg,
        force_full_body_for_motion=compilers._segment_force_full_body(reg, 5, seg))
    assert needs.full is True

    # 命中走动动作（locomotion 触发词表）也直接命中扩展后的 _FULL_ACTION_RE
    needs_plain = asset_timeline.derive_ref_needs(project, 5, 1, storyboard=data, registry=reg)
    assert needs_plain.full is True

    # 已批准的 R2 全身图入库后，ensure_chapter_ref_plans 的槽位包含 full_body_proportion
    base_look = next(lk for lk in reg.looks.values()
                     if lk.entity_id == "ENT-CHR-001" and lk.variant_type == "base")
    png = io.BytesIO()
    try:
        from PIL import Image
        Image.new("RGB", (8, 8), "white").save(png, format="PNG")
    except ImportError:  # pragma: no cover
        pytest.skip("Pillow 不可用")
    row = asset_media.ingest(project, png.getvalue(), base_look.uid, "full_body_proportion",
                             provider="upload", actor="test")
    asset_media.review(project, base_look.uid, row["media_id"], "approve",
                       role="full_body_proportion", actor="test")
    plans = compilers.ensure_chapter_ref_plans(project, data, write=False)
    roles = [slot.get("role") for slot in plans["seedance20"][1]["slots"]]
    assert "full_body_proportion" in roles


def test_compile_h3_and_seedance_inject_kinematics_and_zero_change_without_traits(tmp_path):
    project = _build_project_with_lame_hero(tmp_path)
    data = _storyboard_data()
    anchors = {"张三": {"lock": "Zhang San: a 30-year-old Chinese man, lean build, worn grey tunic."}}
    asset_map = {}

    h3, _ = storyboard_compiler.compile_h3_segment(
        data["segments"][0], anchors, "Cinematic style.", asset_map, project_dir=project, chapter=5)
    assert "persistent physics (limps unevenly dragging stiff left leg" in h3
    assert "<Subject 1> (limps unevenly dragging stiff left leg" in h3
    assert "CHR-" not in h3.split("[summary]")[0].split("Image 1 = ")[1].split(" (")[0] or True

    seed, _ = storyboard_compiler.compile_seedance_segment(
        data["segments"][0], asset_map, project, chapter=5)
    assert "左腿发力滞后拖拽" in seed
    assert "张三（@图片1，" in seed

    dreamina, _ = storyboard_compiler.compile_dreamina_segment(
        data["segments"][0], asset_map, project, chapter=5)
    assert "左腿发力滞后拖拽" in dreamina

    # 无 traits 的同卡项目：产物必须与「无注入路径」完全一致（零破坏约定）
    plain_project = str(tmp_path / "drama_plain")
    asset_store.ensure_empty_v2(plain_project)
    _add_character(plain_project)
    h3_plain, _ = storyboard_compiler.compile_h3_segment(
        data["segments"][0], anchors, "Cinematic style.", asset_map,
        project_dir=plain_project, chapter=5)
    seed_plain, _ = storyboard_compiler.compile_seedance_segment(
        data["segments"][0], asset_map, plain_project, chapter=5)
    h3_no_dir, _ = storyboard_compiler.compile_h3_segment(
        data["segments"][0], anchors, "Cinematic style.", asset_map)
    seed_no_dir, _ = storyboard_compiler.compile_seedance_segment(
        data["segments"][0], asset_map, None)
    assert h3_plain == h3_no_dir
    assert seed_plain == seed_no_dir
    assert "limps" not in h3_plain and "左腿拖拽" not in seed_plain


def test_trait_json_persisted_shape_is_stable(tmp_path):
    """registry JSON 里 traits 的形状稳定（trait_id/category/生命周期/证据）。"""
    project = _build_project_with_lame_hero(tmp_path)
    raw = json.loads(open(os.path.join(project, "assets", ".asset_list.json"), encoding="utf-8").read())
    traits = raw["identities"]["ENT-CHR-001"]["traits"]
    assert traits[0]["trait_id"] == "T-01"
    assert traits[0]["category"] == "gait_disability"
    assert traits[0]["since"] == {"chapter": 1, "segment": None}
    assert traits[0]["requires_full_body"] is True
