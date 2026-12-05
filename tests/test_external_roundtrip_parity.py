# -*- coding: utf-8 -*-
"""外部模型往返与按钮提取/生成对齐回归测试（离线夹具，零付费模型调用）。

覆盖：
- 资产导出（extract/list）按章切片、真实体征线索扫描，两种 stage 批次一致；
- 资产导入提取 JSON：宗门制服建档 COS-NNN 并绑定 costume_look_uid，同名泛指称谓
  两个不同人不被静默合并，落 merge Proposal；非法 JSON 返回 422 且不污染注册表；
- 剧本导出读取目标章切片、真实字数预算与已建档资产名表；
- 剧本导入按章写盘、写前备份、下游标 stale、前情账入账。
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.services import script_service
from studio_core import (
    asset_extract,
    asset_list,
    asset_store,
    continuity_ledger,
)


def _character(name: str, **over):
    row = {
        "name": name,
        "role_tag": "",
        "age_hint": "",
        "gender": "",
        "height_hint": "",
        "hair_canonical": "",
        "appearance_canonical": "",
        "costume_canonical": "",
        "transient_states": [],
        "cast": "",
        "aliases": [],
        "voice": "",
        "affiliation": None,
        "traits": [],
        "marks": [],
    }
    row.update(over)
    return row


def _batch(characters=None, scenes=None, props=None, organizations=None):
    return {
        "characters": characters or [],
        "scenes": scenes or [],
        "props": props or [],
        "organizations": organizations or [],
    }


def _make_project(tmp_path, name: str = "drama") -> Path:
    proj = tmp_path / name
    (proj / "chapters").mkdir(parents=True)
    (proj / "scripts").mkdir(parents=True)
    (proj / "03-画风锁.md").write_text("STYLE: anime cel, 16:9\n", encoding="utf-8")
    return proj


def _user_messages(payload: dict) -> str:
    return "\n".join(
        message["content"]
        for batch in payload["batches"]
        for message in batch["messages"]
        if message.get("role") == "user"
    )


# --------------------------------------------------------------------------- #
# 资产外部往返
# --------------------------------------------------------------------------- #


def test_asset_export_extract_includes_hints_and_chapter_slice(tmp_path):
    proj = _make_project(tmp_path)
    (proj / "chapters" / "ch-001.txt").write_text(
        "第一章 旧文标记·叶飞入塔。", encoding="utf-8",
    )
    (proj / "chapters" / "ch-002.txt").write_text(
        "第二章 断臂少年走过山门，侧脸有一道伤疤。", encoding="utf-8",
    )
    (proj / "00-原著全文.txt").write_text(
        "简介：混沌古神\n第一章 旧文标记·叶飞入塔。\n第二章 断臂少年走过山门。",
        encoding="utf-8",
    )
    asset_store.ensure_empty_v2(str(proj))

    with TestClient(create_app()) as client:
        extract = client.get(
            "/api/assets/prompts/export",
            params={"project": str(proj), "chapter": 2, "stage": "extract"},
        )
        listing = client.get(
            "/api/assets/prompts/export",
            params={"project": str(proj), "chapter": 2, "stage": "list"},
        )

    assert extract.status_code == 200, extract.text
    assert listing.status_code == 200, listing.text
    extract_body, listing_body = extract.json(), listing.json()
    assert extract_body["chapter"] == 2 and listing_body["chapter"] == 2

    extract_user = _user_messages(extract_body)
    listing_user = _user_messages(listing_body)
    # 读取第 2 章切片，不回退第 1 章或书名简介
    assert "断臂少年走过山门" in extract_user
    assert "旧文标记" not in extract_user
    # 真实 scan_trait_hints 线索进入 hints_block，不是硬编码「无」
    assert "[关键词:伤疤]" in extract_user
    # extract 与 list 两个入口的批次消息完全一致
    assert [b["messages"] for b in extract_body["batches"]] == [
        b["messages"] for b in listing_body["batches"]
    ]
    assert extract_user == listing_user


def test_asset_export_prompt_stage_uses_ep_alias_for_target_chapter(tmp_path):
    """prompt 分支只传 ep=2 时也必须读第 2 章切片，不能回退默认的第 1 章。"""
    proj = _make_project(tmp_path, "prompt_ep")
    chapter_one = "第一章 叶飞入塔，旧文标记只在此处。"
    chapter_two = "第二章 叶飞立于山门，剑鞘有一道裂纹。"
    (proj / "chapters" / "ch-001.txt").write_text(chapter_one, encoding="utf-8")
    (proj / "chapters" / "ch-002.txt").write_text(chapter_two, encoding="utf-8")
    (proj / "00-原著全文.txt").write_text(
        "简介：混沌古神\n" + chapter_one, encoding="utf-8",
    )
    asset_store.ensure_empty_v2(str(proj))
    # 造一个待填提示词的资产，让 prompt 阶段真的产出批次消息
    asset_store.mutate_batch(str(proj), expected_revision=0, ops=[
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "叶飞", "prompt_locks": {}},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "默认", "from": {"chapter": 1}, "design_text": "叶飞"},
    ])

    with TestClient(create_app()) as client:
        resp = client.get(
            "/api/assets/prompts/export",
            params={"project": str(proj), "ep": 2, "stage": "prompt"},
        )

    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["chapter"] == 2
    # 章节切片长度按第 2 章原文计算，而不是默认第 1 章
    assert payload["source_chars"] == len(chapter_two)
    combined = _user_messages(payload)
    assert "第二章" in combined
    assert "旧文标记" not in combined


def test_asset_import_extract_parity_with_disambiguation_and_costume(tmp_path):
    proj = _make_project(tmp_path, "parity")
    (proj / "chapters" / "ch-001.txt").write_text(
        "第一章 陈平与张三入宗。", encoding="utf-8",
    )
    (proj / "chapters" / "ch-002.txt").write_text(
        "第二章 灰衣少年李四现身大殿。", encoding="utf-8",
    )
    asset_store.ensure_empty_v2(str(proj))

    org = {
        "name": "青云宗",
        "aliases": [],
        "category": "sect",
        "visual_palette": "青白",
        "insignia": "云纹玉佩",
        "rank_uniforms": [{
            "rank": "外门弟子",
            "palette": "青白交领",
            "fabric": "细麻布",
            "silhouette": "广袖长袍",
            "accessories": "云纹腰牌",
            "evidence": "第1章",
        }],
    }
    chenping = _character(
        "陈平",
        affiliation={
            "org_name": "青云宗", "rank": "外门弟子",
            "membership_status": "member", "evidence": "第1章",
        },
    )
    zhangsan = _character("张三", aliases=["灰衣少年"], costume_canonical="灰布短打")
    block_first = _batch([chenping, zhangsan], organizations=[org])

    lisi = _character("李四", aliases=["灰衣少年"], costume_canonical="灰衣短打")
    block_second = _batch([lisi])
    block_empty = _batch()  # 空块，走多块归并 merge_chunk_extractions 路径

    with TestClient(create_app()) as client:
        first = client.post(
            "/api/assets/prompts/import",
            json={
                "project": str(proj), "chapter": 1, "stage": "extract",
                "raw": json.dumps(block_first, ensure_ascii=False),
            },
        )
        assert first.status_code == 200, first.text

        raw_multi = (
            json.dumps(block_second, ensure_ascii=False) + "\n"
            + json.dumps(block_empty, ensure_ascii=False)
        )
        second = client.post(
            "/api/assets/prompts/import",
            json={
                "project": str(proj), "chapter": 2, "stage": "extract",
                "raw": raw_multi,
            },
        )
        assert second.status_code == 200, second.text
        assert second.json()["proposals_created"] >= 1

        # stage=list 与 extract 走同一条落盘链路（独立项目复验）
        proj_list = _make_project(tmp_path, "parity_list")
        asset_store.ensure_empty_v2(str(proj_list))
        listed = client.post(
            "/api/assets/prompts/import",
            json={
                "project": str(proj_list), "chapter": 1, "stage": "list",
                "raw": json.dumps(block_first, ensure_ascii=False),
            },
        )
        assert listed.status_code == 200, listed.text

    reg = asset_store.load_registry(str(proj), strict=True)
    chars = {i.canonical_name: i for i in reg.identities.values() if i.kind == "character"}
    # 两个同名「灰衣少年」是不同的人，绝不静默合并
    assert set(chars) == {"张三", "李四", "陈平"}
    assert chars["张三"].merged_into is None
    assert chars["李四"].merged_into is None

    costumes = [i for i in reg.identities.values() if i.kind == "costume"]
    assert len(costumes) == 1
    assert costumes[0].base_code == "COS-001"

    cos_look_uid = reg.organizations["ORG-001"].rank_uniforms[0].costume_look_uid
    assert cos_look_uid
    ping_look = next(
        lk for lk in reg.looks.values()
        if reg.identities[lk.entity_id].canonical_name == "陈平"
    )
    # member 身份绑定宗门制服造型
    assert ping_look.costume_look_uid == cos_look_uid

    merge_proposals = [p for p in reg.proposals if p.kind == "merge" and p.status == "proposed"]
    assert merge_proposals

    reg_list = asset_store.load_registry(str(proj_list), strict=True)
    assert any(i.kind == "costume" for i in reg_list.identities.values())
    list_ping = next(
        lk for lk in reg_list.looks.values()
        if reg_list.identities[lk.entity_id].canonical_name == "陈平"
    )
    assert list_ping.costume_look_uid is not None


def test_asset_import_extract_rejects_invalid_json_with_422(tmp_path):
    proj = _make_project(tmp_path, "invalid")
    asset_store.ensure_empty_v2(str(proj))
    before = asset_store.load_registry(str(proj), strict=True).revision

    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/assets/prompts/import",
            json={
                "project": str(proj), "chapter": 2, "stage": "extract",
                "raw": "{{not-valid-json",
            },
        )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "asset.extract_import.invalid"

    after = asset_store.load_registry(str(proj), strict=True)
    # 非法输入不落注册表、不推进 revision、不写提案
    assert after.revision == before
    assert not after.identities
    assert not after.proposals


# --------------------------------------------------------------------------- #
# 剧本外部往返
# --------------------------------------------------------------------------- #


def test_script_export_messages_uses_target_chapter_and_budget(tmp_path):
    proj = _make_project(tmp_path, "script_export")
    chapter_two_text = "第二章 陈平立在山门石阶前，目光凝视来者。"
    (proj / "chapters" / "ch-002.txt").write_text(chapter_two_text, encoding="utf-8")
    (proj / "00-原著全文.txt").write_text("简介：古神\n第一章 旧文标记。", encoding="utf-8")
    asset_store.ensure_empty_v2(str(proj))
    asset_extract.apply_extracted_assets(
        str(proj), 1,
        {"characters": [{"name": "陈平", "aliases": []}],
         "scenes": [], "props": [], "organizations": []},
    )

    with TestClient(create_app()) as client:
        resp = client.get(
            "/api/script/draft/export-messages",
            params={"project": str(proj), "chapter": 2},
        )

    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["ep"] == 2
    combined = "\n".join(message["content"] for message in payload["messages"])

    # 读取 chapters/ch-002.txt 切片，不是 00-原著全文.txt 的第 1 章段落
    assert chapter_two_text in combined
    assert "旧文标记" not in combined

    # 目标时长来自 chapter_target_seconds（字数折算），不是硬编码 90 秒
    expected_seconds = int(
        script_service.chapter_target_seconds(str(proj), 2, len(chapter_two_text))
    )
    assert str(expected_seconds) in combined

    # 已建档资产名表进入剧本提示词
    assert "陈平" in combined


def test_script_import_uses_chapter_backups_marks_stale_and_records_ledger(tmp_path):
    proj = _make_project(tmp_path, "script_import")
    (proj / "chapters" / "ch-002.txt").write_text("第二章 正文切片。", encoding="utf-8")
    (proj / "scripts" / "ch-002.md").write_text("# 旧稿\n旧内容。", encoding="utf-8")
    (proj / "storyboard").mkdir(parents=True, exist_ok=True)
    (proj / "storyboard" / "ch-002.json").write_text(
        json.dumps({
            "version": 1, "chapter": 2,
            "segments": [{"segment_id": 1, "shots": [{"no": 1}]}],
        }),
        encoding="utf-8",
    )
    asset_store.ensure_empty_v2(str(proj))

    new_body = "# 第 2 章\n陈平拔剑立于山门石阶前。\n"
    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/script/draft/import",
            json={
                "project": str(proj), "chapter": 2, "raw": new_body, "gate": False,
            },
        )

    assert resp.status_code == 200, resp.text

    # 写入第 2 章剧本，不误写第 1 章
    assert Path(proj, "scripts", "ch-002.md").read_text(encoding="utf-8") == new_body
    assert not Path(proj, "scripts", "ch-001.md").exists()

    # 写前旧稿进入 .versions 备份
    versions = list(
        Path(proj, "deliver", ".versions", "ch-002").glob("ch-002.md.scriptgen.*")
    )
    assert len(versions) == 1

    # 下游资产标 stale，原因 script_updated
    stale = asset_list.load_stale(str(proj))
    assert stale[2]["reason"] == "script_updated"

    # 前情账登记第 2 章
    ledger = continuity_ledger.load(str(proj))
    assert any(b.get("chapter") == 2 for b in ledger["continuity"]["batches"])
