# -*- coding: utf-8 -*-
"""占位符分阶段判定：出骨架只提醒，编译/出片阶段 FAIL；preflight 全程只读零写盘。

旧的「以 04-素材接线单为真源自动补 assets/*提示词.md 骨架」链路已退役
（C-CLEANUP-SKELETON@1）：接线单由资产清单渲染，提示词真源是 registry + `asset_render`。
本文件只保留 registry v2 下的占位符阶段判定，不涉及任何提示词 MD 读写。
"""

import hashlib
import json
import os

from studio_core import gate_engine


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _digest(path):
    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


def _snapshot(root):
    """目录内容指纹：相对路径 → sha256（只比内容，不比 mtime）。"""
    out = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            out[rel] = _digest(path)
    return out


def _v2_preflight_project(root, *, with_placeholder: bool = True):
    from studio_core import asset_store, project_meta

    project = os.path.join(str(root), "drama_v2")
    os.makedirs(os.path.join(project, "scripts"), exist_ok=True)
    os.makedirs(os.path.join(project, "storyboard"), exist_ok=True)
    os.makedirs(os.path.join(project, "assets"), exist_ok=True)
    project_meta.update(project, {"asset_material_mode": "M1", "video_model": "seedance25", "aspect_ratio": "16:9"})
    _write(
        os.path.join(project, "03-画风锁.md"),
        "# 画风锁\n\n影像基底：3D CG\n\n画风卡：K01 3D 国漫半写实（参数组 P01）\n\n"
        "## 资产图画风句\n\n```\n3D CG stylized, 85mm compression, deep focus, bright even exposure, pure white seamless background, no fog.\n```\n\n"
        "## STYLE 块\n\n```\n3D CG stylized, soft frontal key light.\n```\n",
    )
    _write(
        os.path.join(project, "scripts", "ch-001.md"),
        "## 第 1 章 · 测试\n\n【场景】陆家祠堂 · 夜\n\n【镜 1】中景 ｜ 固定 ｜ 6s\n\n【动作】叶飞推门。\n\n叶飞：谁？\n\n【章末钩子】灯灭了。\n",
    )
    prompt_locks = (
        {"fact_status": "proposal"}
        if with_placeholder
        else {
            "face": "24岁男",
            "hair": "黑色短发",
            "body": "180cm",
            "outfit_form": "玄色长衫",
            "outfit_detail": "Ye Fei, 24-year-old man, black robe.",
            "silhouette": "tall robe silhouette",
            "voice": "low steady",
            "fact_status": "confirmed",
        }
    )
    asset_store.mutate_batch(
        project,
        expected_revision=0,
        ops=[
            {
                "op": "add_identity",
                "entity_id": "ENT-CHR-001",
                "base_code": "CHR-001",
                "kind": "character",
                "canonical_name": "叶飞",
                "cast_ref": "叶飞",
                "prompt_locks": prompt_locks,
            },
            {
                "op": "add_look",
                "entity_id": "ENT-CHR-001",
                "variant_type": "base",
                "label": "常服",
                "from": {"chapter": 1},
                "design_text": "玄色长衫",
            },
        ],
    )
    reg = asset_store.load_registry(project, strict=True)
    uid = next(iter(reg.looks))
    sb = {
        "chapter": 1,
        "segments": [
            {
                "segment_id": 1,
                "duration_sec": 6,
                "subjects": [{"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": uid, "name": "叶飞"}],
                "shots": [{"no": 1, "dur_sec": 6, "action_cn": "叶飞推门。", "action_en": "Ye Fei pushes door."}],
            }
        ],
    }
    _write(os.path.join(project, "storyboard", "ch-001.json"), json.dumps(sb, ensure_ascii=False))
    return project


def test_placeholder_severity_by_stage(tmp_path):
    project = _v2_preflight_project(tmp_path, with_placeholder=True)

    before = _snapshot(project)
    strict = gate_engine.preflight(project, 1, auto_stub=False)
    loose = gate_engine.preflight(project, 1, auto_stub=False, allow_placeholders=True)
    assert _snapshot(project) == before, "preflight 必须只读零写盘"

    strict_anchor = [d for d in strict if d["code"] == "preflight.anchor"]
    loose_anchor = [d for d in loose if d["code"] == "preflight.anchor"]

    assert strict_anchor, "默认（编译/出片阶段）必须把待填判 FAIL"
    assert loose_anchor, "骨架阶段也要给出提醒，不能静默"
    assert all(d["level"] == "FAIL" for d in strict_anchor), strict_anchor
    assert all(d["level"] == "WARN" for d in loose_anchor), loose_anchor
    assert all("待填" in d["message"] for d in loose_anchor), loose_anchor