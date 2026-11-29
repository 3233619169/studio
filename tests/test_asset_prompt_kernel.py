import pytest

from studio_core import asset_facts, asset_prompt_kernel as kernel, asset_prompt_migrate as migrate, asset_store
from studio_core.contracts import AssetRegistry, FromPoint, Identity, Look, PromptLocks


def _registry(identity: Identity, look: Look | None = None) -> AssetRegistry:
    looks = {look.uid: look} if look else {}
    return AssetRegistry(revision=1, identities={identity.entity_id: identity}, looks=looks)


def _character() -> tuple[AssetRegistry, Identity]:
    face = "\n".join([
        "① 脸型骨相：清瘦冷峻的少年骨相，颧骨微突，下颌窄而锋利，眉骨高耸凌厉",
        "② 眉形眉势：浓黑斜飞入鬓，眉峰压眼",
        "③ 眼型眼窝：眼窝深陷，眼裂狭长",
        "④ 瞳色眼神：深赤色瞳孔",
        "⑤ 鼻型鼻梁：鼻梁高挺，山根窄直",
        "⑥ 唇形唇色：薄唇，唇色偏暗",
        "⑦ 下颌轮廓：下颌线清晰利落，转折干脆",
        "⑧ 耳型耳廓：耳廓薄而略长，耳轮外展",
        "⑨ 唯一标志性特征：掌心与指节布满练剑崩裂的旧伤",
        "⑩ 面部肌肉与肤色：肤色偏冷白，额角与颧侧带青筋",
    ])
    outfit = "\n".join([
        "① 主色：灰褐色", "② 材质：粗布", "③ 层次：简陋灰衣",
        "④ 纹样：无纹饰", "⑤ 配饰：无", "⑥ 磨损：衣身与袖口磨白、起毛与破口",
    ])
    pl = PromptLocks(
        hair="年龄锚：18 岁\n体型锚：身高约 170cm，头身比 7，修长挺拔\n发型锚：黑色束发，碎发自然垂落，粗布束带",
        face=face,
        outfit_form=outfit,
        outfit_detail="Ye Fei, an 18-year-old Chinese male disciple, height 170 cm: signature: old callus and split wounds across palms and knuckles from sword practice; accessories: none.",
    )
    ident = Identity(
        entity_id="ENT-CHR-001", base_code="CHR-001", kind="character",
        canonical_name="叶飞", prompt_locks=pl,
    )
    look = Look(
        uid="LK-000001", entity_id=ident.entity_id, look_id="CHR-001",
        variant_type="base", label="常服", design_text="底层凡人少年", from_point=FromPoint(chapter=1, segment=1),
    )
    return _registry(ident, look), ident


def test_character_facts_and_prompt_are_clean():
    reg, ident = _character()
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻，低饱和")
    assert facts.kind == "character"
    assert facts.missing == []
    packs = kernel.compile_all(facts)
    text = packs["appearance"].text
    assert "身高，身高" not in text
    assert "面部肌肉与肤色：" not in text
    assert "掌心与指节" in packs["full_body_proportion"].text
    assert len(text) <= 420
    assert "以图 1（CHR-001 母图）" in packs["full_body_proportion"].text
    assert packs["full_body_proportion"].issues == []
    from studio_core import asset_prompt
    for role, pack in packs.items():
        assert asset_prompt.validate_view_prompt_quality("character", role, pack.text)[0], (role, pack.text)


def test_scene_variant_uses_parent_and_kills_readable_text():
    pl = PromptLocks(
        face="| 坐标系 | 南北向中轴，主殿入口朝南 |\n| 固定物件 | 金色光柱、石雕神柱 |",
        outfit_detail="A hall with the floating text 'Ancient God Tower' at its top.",
    )
    ident = Identity(
        entity_id="ENT-SCN-004", base_code="SCN-004", kind="scene",
        canonical_name="古神塔前", prompt_locks=pl,
    )
    parent = Identity(
        entity_id="ENT-SCN-003", base_code="SCN-003", kind="scene", canonical_name="古神塔",
        prompt_locks=PromptLocks(
            face="| 坐标系 | 南北向中轴 |\n| 固定物件 | 金色光柱、石雕神柱 |",
            outfit_detail="A hall with a central golden light column.",
        ),
    )
    look = Look(
        uid="LK-000001", entity_id=ident.entity_id, look_id="SCN-004",
        variant_type="base", label="前", design_text="塔门外", from_point=FromPoint(chapter=1, segment=1),
    )
    reg = AssetRegistry(
        revision=1, identities={ident.entity_id: ident, parent.entity_id: parent},
        looks={look.uid: look},
    )
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻")
    assert facts.kind == "scene"
    assert facts.parent_code == "SCN-003"
    packs = kernel.compile_all(facts)
    text = packs["location"].text
    assert "古神塔三字" not in text
    assert "入口外侧正面低机位" in text
    assert "画面无人、无人体" in text
    from studio_core import asset_prompt
    for role, pack in packs.items():
        assert asset_prompt.validate_view_prompt_quality("scene", role, pack.text)[0], (role, pack.text)


def test_vfx_prop_uses_dark_background_and_no_empty_slot():
    pl = PromptLocks(
        prop_kind="vfx_energy_sigil",
        outfit_detail="\n".join([
            "- 材质/颜色：无色能量符文",
            "- 尺寸参照：掌心大小",
            "- 磨损状态：无磨损，能量形态",
            "- 唯一识别点（必填）：无色印诀，流转黑色光辉",
        ]),
    )
    ident = Identity(
        entity_id="ENT-PRP-004", base_code="PRP-004", kind="prop",
        canonical_name="古神印", prompt_locks=pl,
    )
    look = Look(
        uid="LK-000001", entity_id=ident.entity_id, look_id="PRP-004",
        variant_type="base", label="符印", design_text="无色能量符文", from_point=FromPoint(chapter=1, segment=1),
    )
    reg = _registry(ident, look)
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻")
    assert facts.prop_kind == "vfx_energy_sigil"
    packs = kernel.compile_all(facts)
    text = packs["prop_form"].text
    assert "纯黑哑光" in text and "#0E1116" in text
    assert "唯一识别点：；" not in text
    assert "抽象几何" in text
    from studio_core import asset_prompt
    for role, pack in packs.items():
        assert asset_prompt.validate_view_prompt_quality("prop", role, pack.text)[0], (role, pack.text)


def test_registry_kind_is_only_runtime_truth_until_explicit_rekind(tmp_path):
    ident = Identity(
        entity_id="ENT-CHR-007", base_code="CHR-007", kind="character",
        canonical_name="杂役弟子",
        prompt_locks=PromptLocks(face="① 统一制式：普通灰衣少年，灰褐色粗布简陋灰衣\n⑤ 数量与密度基准：同框 3~5 人"),
    )
    look = Look(
        uid="LK-000001", entity_id=ident.entity_id, look_id="CHR-007",
        variant_type="base", label="常服", design_text="普通灰衣少年，灰褐色，粗布，简陋灰衣",
        from_point=FromPoint(chapter=1, segment=1),
    )
    reg = _registry(ident, look)
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻")
    assert facts.kind == facts.registry_kind == "character"
    assert "人数" not in facts.missing  # 不再按名字/设计文案猜测群像
    assert migrate.suggest_rekind(ident)["to_kind"] == "group"

    project = str(tmp_path / "drama")
    asset_store.ensure_empty_v2(project)
    asset_store.mutate_batch(project, 0, [
        {"op": "add_identity", "entity_id": ident.entity_id, "base_code": ident.base_code,
         "kind": "character", "canonical_name": ident.canonical_name, "prompt_locks": ident.prompt_locks},
        {"op": "add_look", "entity_id": ident.entity_id, "variant_type": "base", "label": "常服",
         "from": {"chapter": 1}, "design_text": look.design_text},
    ])
    asset_store.mutate_batch(project, 1, [{"op": "rekind_identity", "entity_id": ident.entity_id, "kind": "group"}])
    migrated = asset_store.load_registry(project, strict=True).identities[ident.entity_id]
    group_facts = asset_facts.resolve_facts(asset_store.load_registry(project, strict=True), migrated)
    assert group_facts.kind == "group"
    assert group_facts.group_count == 3
    text = kernel.compile_group(group_facts, "crowd_uniform").text
    assert "0 人" not in text
    assert "3~5 人" in text


def test_runtime_migrate_module_has_no_cli_entry():
    from studio_core import asset_prompt_migrate

    assert not hasattr(asset_prompt_migrate, "main")
    assert "argparse" not in asset_prompt_migrate.__dict__


def test_group_without_count_says_number_not_zero():
    ident = Identity(
        entity_id="ENT-GRP-001", base_code="GRP-001", kind="group", canonical_name="路人",
        prompt_locks=PromptLocks(face="① 统一制式：灰布衣"),
    )
    look = Look(
        uid="LK-000001", entity_id=ident.entity_id, look_id="GRP-001", variant_type="base",
        label="默认", from_point=FromPoint(chapter=1),
    )
    facts = asset_facts.resolve_facts(_registry(ident, look), ident)
    assert "人数" in facts.missing
    text = kernel.compile_group(facts, "crowd_uniform").text
    assert "0 人" not in text
    assert "数名" in text


def test_pack_needs_facts_and_style_are_part_of_persistent_summary():
    reg, ident = _character()
    facts = asset_facts.resolve_facts(reg, ident, style_zh="国风玄幻，低饱和")
    pack = kernel.compile_pack(facts, "appearance")
    pack.needs_facts = True
    summary = kernel.compilation_summary(facts, {"appearance": pack})
    assert "appearance: PromptPack.needs_facts" in summary["needs_facts"]
    changed_style = asset_facts.resolve_facts(reg, ident, style_zh="现代都市，高饱和")
    assert changed_style.to_json() != facts.to_json()


def test_compile_status_unknown_success_and_issues_only_are_distinct():
    unknown = PromptLocks(prompt_version="kernel-v2")
    assert unknown.compile_status == "unknown"
    assert kernel.compile_blockers(unknown)
    success = PromptLocks(prompt_version="kernel-v2", compile_status="success")
    assert kernel.compile_blockers(success) == []
    issues = PromptLocks(prompt_version="kernel-v2", compile_status="success", issues=["appearance: QA"])
    assert issues.fact_status == "script"
    assert kernel.compile_blockers(issues) == ["appearance: QA"]


def test_registry_kind_wins_over_legacy_name_and_design_across_runtime():
    from studio_core import asset_media, asset_render

    ident = Identity(
        entity_id="ENT-CHR-008", base_code="CHR-008", kind="character",
        canonical_name="古神塔",
        prompt_locks=PromptLocks(face="① 脸型骨相：窄长脸"),
    )
    look = Look(
        uid="LK-000008", entity_id=ident.entity_id, look_id="CHR-008",
        variant_type="base", label="默认", design_text="星河中的塔门，群像弟子", from_point=FromPoint(chapter=1),
    )
    reg = _registry(ident, look)
    facts = asset_facts.resolve_facts(reg, ident)
    assert facts.kind == "character"
    assert "## 角色：古神塔" in asset_render.render_asset_block("", ident, [look], registry=reg)
    assert "## 场景：古神塔" not in asset_render.render_prompt_md("", "scene", registry=reg)
    with pytest.raises(asset_media.AssetMediaError) as exc:
        asset_media._validate_look_and_role(reg, look.uid, "location")
    assert exc.value.code == "asset.media.role_kind"


def test_project_specific_names_do_not_leak_into_domain_rules():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "studio_core"
    names = ("古神塔", "叶飞", "张超", "紫竹林", "星河", "玄天宗", "杂役峰", "凝气丹")
    for filename in (
        "asset_facts.py", "asset_prompt.py", "asset_prompt_kernel.py", "asset_prompt_migrate.py",
        "asset_render.py", "asset_media.py", "check_assets_lock.py", "contracts.py",
    ):
        text = (root / filename).read_text(encoding="utf-8")
        assert not [name for name in names if name in text], filename


def test_rekind_conflict_is_atomic_and_does_not_change_runtime_kind(tmp_path):
    project = str(tmp_path / "conflict")
    asset_store.ensure_empty_v2(project)
    asset_store.mutate_batch(project, 0, [
        {"op": "add_identity", "entity_id": "ENT-CHR-007", "base_code": "CHR-007",
         "kind": "character", "canonical_name": "杂役弟子",
         "prompt_locks": {"face": "① 统一制式：灰衣\n⑤ 数量与密度基准：同框 3~5 人"}},
        {"op": "add_look", "entity_id": "ENT-CHR-007", "variant_type": "base", "label": "常服",
         "from": {"chapter": 1}},
        {"op": "add_identity", "entity_id": "ENT-GRP-001", "base_code": "GRP-001",
         "kind": "group", "canonical_name": "杂役弟子"},
        {"op": "add_look", "entity_id": "ENT-GRP-001", "variant_type": "base", "label": "默认",
         "from": {"chapter": 1}},
    ])
    before = asset_store.load_registry(project, strict=True)
    with pytest.raises(asset_store.AssetValidationError, match="名称冲突"):
        asset_store.mutate_batch(project, before.revision, [
            {"op": "rekind_identity", "entity_id": "ENT-CHR-007", "kind": "group"},
        ])
    after = asset_store.load_registry(project, strict=True)
    assert after.revision == before.revision
    assert after.identities["ENT-CHR-007"].kind == "character"
