# -*- coding: utf-8 -*-
"""中文分镜卡真源编译器测试：解析、H3/Seedance 装配、锚点逐字复制、校验与流式过滤。"""
import json
import os

import pytest

import studio_core.storyboard_compiler as storyboard_compiler
from studio_core.storyboard_compiler import (
    ChineseStreamFilter,
    _MODERATION_REPLACEMENTS_EN,
    _SEEDANCE20_CONSTRAINTS,
    compile_h3_segment,
    compile_chapter_text,
    compile_seedance_segment,
    detect_dialogue_moderation_hits,
    dialogue_plain_text,
    chapter_card_sys_prompt,
    load_storyboard,
    parse_storyboard_card,
    read_anchor_sections,
    read_style_line,
    replace_segment_block,
    resolve_project_format,
    resolve_style_sentence,
    sanitize_dialogue_text,
    save_storyboard,
    segment_card_sys_prompt,
    seg_duration_range_for,
    split_oversized_segments,
    storyboard_source_issues,
    prompt_override_issues,
    storyboard_business_issues,
    validate_compiled_text,
)

NAME_BY_CODE = {"CHR-001": "陆沉", "CHR-002": "柳依依", "SCN-001": "陆家大厅"}


def _resolved_style():
    """一张真实可解析的画风（K01+P01，与卡表同源），供锁优先级用例写锁。"""
    from studio_core.style_lock import resolve_style_checked
    return resolve_style_checked("3D CG", "K01", "P01")

SAMPLE_CARD = """[EN] style: Stylized next-gen game CG, muted grey-blue base.

## 段 1 · 15s

【主体】 Image 1 = CHR-001（陆沉）；Image 2 = CHR-002（柳依依）；Image 3 = SCN-001（陆家大厅）
【概括】 陆沉在大厅拔剑立誓，怒指退婚书。
【镜 1】 低角度中全景｜固定机位｜5s
画面：陆沉立于大厅中央，缓缓拔剑，剑尖直指桌上退婚书。
【镜 2】 近景｜缓推｜5s
画面：他的手背青筋暴起，指节因用力而发白。
台词 陆沉（心声）：我命由我不由天！
台词 柳依依（画外音）：沉哥哥，别冲动！
【镜 3】 特写｜固定机位｜5s
画面：退婚书被剑尖挑开，纸页在灯下微微颤动。
【声音】 利刃出鞘声、衣料摩擦声
【配乐】 低音鼓点渐强，在拔剑瞬间重音卡点

[EN] summary: lu chen draws his sword in the hall and vows against the betrothal letter.
[EN] shot 1: A low-angle medium full shot of <Subject 1>, centred in frame. <Subject 1> draws the blade and levels its tip at the letter. The camera holds a static shot.
[EN] shot 2: A close shot of <Subject 1>. <Subject 1>'s knuckles whiten around the hilt. The camera pushes in.
[EN] shot 3: A close shot of <Subject 1>. The blade tip parts the pages of the letter. The camera holds.
[EN] soundscape: blade unsheathing, fabric rustle
[EN] music: a rising low drum pulse accented on the draw
"""


@pytest.fixture
def tmp_anchors(tmp_path):
    """带英文外观锁/空间句/画风锁的临时项目目录。"""
    p_dir = tmp_path / "anchor_drama"
    (p_dir / "assets").mkdir(parents=True)
    (p_dir / "assets" / "人物提示词.md").write_text(
        "## 角色：陆沉\n\n### 英文外观锁（Appearance Lock）\n\n"
        "Lu Chen: a 24-year-old Chinese man, sharp jawline, black hair in a high ponytail, cold pale skin.\n\n"
        "### H3 音色句（英文，一句：音色、语速、气质）\n\nHis voice is low and cold, clipped sentences.\n\n"
        "## 角色：柳依依\n\n### 英文外观锁（Appearance Lock）\n\n"
        "Liu Yiyi: a 20-year-old Chinese woman, soft oval face, ribbon-tied hair.\n",
        encoding="utf-8",
    )
    (p_dir / "assets" / "场景提示词.md").write_text(
        "## 场景：陆家大厅\n\n### H3 空间句（英文，一句：空间结构与固定物件）\n"
        "A grand ancestral hall with vermilion pillars and a central offering table.\n",
        encoding="utf-8",
    )
    (p_dir / "03-画风锁.md").write_text(
        "# 画风锁\n\n## STYLE 块\n\n```\nStylized next-gen game CG, muted grey-blue and ink-black base.\n```\n",
        encoding="utf-8",
    )
    return str(p_dir)


def test_parse_storyboard_card_fields():
    data, issues = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    assert issues == []
    assert data["chapter"] == 1
    assert "ep" not in data
    assert data["style_en"].startswith("Stylized next-gen")
    seg = data["segments"][0]
    assert seg["segment_id"] == 1 and seg["duration_sec"] == 15
    assert seg["subjects"] == [
        {"slot": 1, "entity_id": "ENT-CHR-001", "look_uid": None, "look_id": "CHR-001", "name": "陆沉", "casting_evidence": {"source": "llm_card"}},
        {"slot": 2, "entity_id": "ENT-CHR-002", "look_uid": None, "look_id": "CHR-002", "name": "柳依依", "casting_evidence": {"source": "llm_card"}},
        {"slot": 3, "entity_id": "ENT-SCN-001", "look_uid": None, "look_id": "SCN-001", "name": "陆家大厅", "casting_evidence": {"source": "llm_card"}},
    ]
    assert [sh["no"] for sh in seg["shots"]] == [1, 2, 3]
    assert seg["shots"][0]["size"] == "低角度中全景"
    assert seg["shots"][0]["dur_sec"] == 5.0
    assert "拔剑" in seg["shots"][0]["action_cn"]
    assert seg["shots"][1]["action_en"].startswith("A close shot of <Subject 1>")
    modes = [d["mode"] for d in seg["shots"][1]["dialogue"]]
    assert modes == ["inner", "voiceover"]
    assert seg["soundscape_en"] == "blade unsheathing, fabric rustle"
    assert seg["music_cn"].startswith("低音鼓点")


def test_parse_storyboard_card_rejects_garbage():
    data, issues = parse_storyboard_card("这是一段和分镜无关的输出", 1, NAME_BY_CODE)
    assert data == {}
    assert any(i.startswith("ERROR") for i in issues)


def test_storyboard_business_gate_rejects_hygiene_defects(tmp_path):
    data, issues = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    assert issues == []
    assert storyboard_business_issues(data, str(tmp_path)) == []

    seg = data["segments"][0]
    seg["shots"][0]["action_cn"] = "陆沉CHR-001拔剑。"
    seg["shots"][0]["action_en"] = "Lu Chen CHR-001 draws his blade. [EN] shot 1"
    seg["summary_en"] = "陆沉拔剑。"
    seg["soundscape_en"] = ""
    seg["music_en"] = "{{TODO_music}}"
    errors = storyboard_business_issues(data, str(tmp_path))
    assert any("action_cn 泄漏内部资产编号" in issue for issue in errors)
    assert any("action_en 泄漏内部资产编号" in issue for issue in errors)
    assert any("action_en 混入分镜卡控制标记" in issue for issue in errors)
    assert any("summary_en 含中文" in issue for issue in errors)
    assert any("soundscape_en 不能为空" in issue for issue in errors)
    assert any("music_en 含未完成占位符" in issue for issue in errors)
    with pytest.raises(ValueError, match="泄漏内部资产编号"):
        compile_chapter_text(data, str(tmp_path))


def test_storyboard_business_gate_checks_registered_asset_completion(tmp_path, monkeypatch):
    data, _ = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    (tmp_path / "04-素材接线单.md").write_text("registry", encoding="utf-8")
    monkeypatch.setattr(storyboard_compiler, "asset_entry_map", lambda _project: {
        "CHR-001": {"code": "CHR-001", "name": "陆沉", "kind": "character",
                    "description": "{{TODO_character}}", "video_ready": False},
        "CHR-002": {"code": "CHR-002", "name": "柳依依", "kind": "character",
                    "description": "完整", "video_ready": True},
        "SCN-001": {"code": "SCN-001", "name": "陆家大厅", "kind": "scene",
                    "description": "完整", "video_ready": True},
    })
    monkeypatch.setattr(storyboard_compiler, "read_anchor_sections", lambda _project: {
        "陆沉": {"lock": "Lu Chen in a black robe."},
        "柳依依": {"lock": "Liu Yiyi in a pale robe."},
        "陆家大厅": {"space": "A grand hall."},
    })
    errors = storyboard_business_issues(data, str(tmp_path))
    assert any("资产 CHR-001 仍是 TODO" in issue for issue in errors)
    assert any("资产 CHR-001 没有 approved/video_ready 参考图" in issue for issue in errors)
    data["segments"][0]["subjects"].append({"slot": 4, "code": "PRP-999", "name": "未知"})
    assert any("未知资产 PRP-999" in issue for issue in storyboard_business_issues(data, str(tmp_path)))


def test_authoring_allows_incomplete_fields_and_unready_assets(tmp_path, monkeypatch):
    data, _ = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    segment = data["segments"][0]
    segment["summary_en"] = ""
    segment["soundscape_en"] = ""
    segment["music_cn"] = ""
    segment["music_en"] = ""
    segment["shots"][0]["action_en"] = ""
    (tmp_path / "04-素材接线单.md").write_text("registry", encoding="utf-8")
    monkeypatch.setattr(storyboard_compiler, "asset_entry_map", lambda _project: {
        "CHR-001": {"code": "CHR-001", "name": "陆沉", "kind": "character",
                    "description": "", "video_ready": False},
        "CHR-002": {"code": "CHR-002", "name": "柳依依", "kind": "character",
                    "description": "", "video_ready": False},
        "SCN-001": {"code": "SCN-001", "name": "陆家大厅", "kind": "scene",
                    "description": "", "video_ready": False},
    })

    assert storyboard_business_issues(data, str(tmp_path), stage="authoring") == []
    delivery_issues = storyboard_business_issues(data, str(tmp_path))
    assert any("summary_en 不能为空" in issue for issue in delivery_issues)
    assert any("music_cn 不能为空" in issue for issue in delivery_issues)
    assert any("action_en 不能为空" in issue for issue in delivery_issues)
    assert any("没有 approved/video_ready 参考图" in issue for issue in delivery_issues)

    path = save_storyboard(str(tmp_path), 1, data, stage="authoring")
    assert os.path.isfile(path)
    assert load_storyboard(str(tmp_path), 1)["segments"][0]["summary_en"] == ""
    with pytest.raises(ValueError, match="summary_en 不能为空"):
        save_storyboard(str(tmp_path), 1, data)


def test_authoring_still_rejects_hygiene_and_language_defects(tmp_path):
    data, _ = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    segment = data["segments"][0]
    segment["shots"][0]["action_cn"] = "陆沉CHR-001拔剑。"
    segment["shots"][0]["action_en"] = ""
    segment["summary_en"] = "陆沉拔剑。"
    errors = storyboard_business_issues(data, str(tmp_path), stage="authoring")
    assert any("action_cn 泄漏内部资产编号" in issue for issue in errors)
    assert any("summary_en 含中文" in issue for issue in errors)
    assert not any("action_en 不能为空" in issue for issue in errors)

def test_prompt_override_and_compiled_hygiene_gates():
    assert prompt_override_issues("## 段 1 · 15s\n\n手改稿内容") == []
    assert any("泄漏内部资产编号" in issue for issue in prompt_override_issues("陆沉CHR-001拔剑"))
    assert any("占位符" in issue for issue in prompt_override_issues("{{TODO_action}}"))
    mapping = "[subject_definitions]\nImage 1 = CHR-001 (A).\n"
    assert not any("内部资产编号" in message for _level, message in validate_compiled_text(mapping))
    named_mapping = "[subject_definitions]\nImage 1 = CHR-001 (陆沉).\n"
    assert not any("内部资产编号" in message for _level, message in validate_compiled_text(named_mapping))
    assert prompt_override_issues(named_mapping) == []
    leaked = mapping + "<Subject 1> is A, CHR-001 draws a blade.\n"
    assert any("内部资产编号" in message for _level, message in validate_compiled_text(leaked))


def test_required_content_rejects_na_but_optional_sound_allows_it():
    data, _ = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    seg = data["segments"][0]
    seg["summary_en"] = "N/A"
    seg["shots"][0]["action_en"] = "N/A"
    seg["soundscape_en"] = "N/A"
    seg["music_en"] = "N/A"
    errors = storyboard_business_issues(data)
    assert any("summary_en 不能填写 N/A" in issue for issue in errors)
    assert any("action_en 不能填写 N/A" in issue for issue in errors)
    assert not any("soundscape_en" in issue or "music_en" in issue for issue in errors)


def test_business_gate_rejects_unbound_dialogue_speaker():
    data, _ = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    dialogue = data["segments"][0]["shots"][1]["dialogue"][0]
    dialogue["speaker"] = "未登记角色"
    dialogue["speaker_code"] = None
    dialogue["mode"] = "on_screen"
    errors = storyboard_business_issues(data)
    assert any("说话人未解析到资产代码" in issue for issue in errors)


def test_compile_h3_lock_verbatim_and_dialogue_templates(tmp_anchors):
    data, issues = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    seg = data["segments"][0]
    seg["shots"][1]["dialogue"][0]["speaker_code"] = "CHR-001"
    seg["shots"][1]["dialogue"][1]["speaker_code"] = "CHR-002"
    anchors = read_anchor_sections(tmp_anchors)
    body, compile_issues = compile_h3_segment(seg, anchors, data["style_en"], {})

    assert compile_issues == []
    # 外观锁逐字复制（唯一真源纪律）
    assert "Lu Chen: a 24-year-old Chinese man, sharp jawline, black hair in a high ponytail, cold pale skin." in body
    assert "Liu Yiyi: a 20-year-old Chinese woman" in body
    assert "A grand ancestral hall with vermilion pillars" in body
    # 六段顺序
    assert body.index("[subject_definitions]") < body.index("[summary]") < body.index(
        "[retention_analysis]") < body.index("[detailed_description]") < body.index("[overall_soundscape]")
    # 切点时间码由代码生成（镜 2 起点 = 镜 1 的 5s）
    assert "[Shot 2] At 00:05.000, the camera cuts to" in body
    # (Sx) 按开口顺序：陆沉 S1、柳依依 S2；台词保 [Chinese] 原文
    assert "<Subject 1> (S1) says in an off-screen voiceover as an inner monologue: <d>[Chinese] 我命由我不由天！</d>" in body
    assert "while their lips remain completely closed, no mouth movement." in body
    assert "<Subject 2> (S2) says in an off-screen voiceover: <d>[Chinese] 沉哥哥，别冲动！</d>" in body
    assert "while their lips remain completely closed." in body
    assert "[reference generation] lu chen draws his sword" in body


def test_compile_h3_fallback_when_action_en_missing():
    seg = {
        "segment_id": 1, "duration_sec": 6,
        "summary_cn": "", "summary_en": "",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}],
        "shots": [{"no": 1, "size": "全景", "move": "缓推", "dur_sec": 6, "action_cn": "主角登场", "action_en": "", "dialogue": []}],
        "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
    }
    body, issues = compile_h3_segment(seg, {}, "Stylized CG.", {})
    assert any("缺英文外观锁" in i for i in issues)
    assert "a full shot" in body  # 中文景别兜底转写
    assert "[Shot 1]" in body


def test_compile_seedance_chinese_protocol():
    from studio_core.storyboard_compiler import asset_entry_map
    seg = {
        "segment_id": 1, "duration_sec": 12,
        "summary_cn": "陆沉拔剑立誓。",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}, {"slot": 2, "code": "SCN-001", "name": "陆家大厅"}],
        "shots": [{"no": 1, "size": "近景", "move": "缓推", "dur_sec": 4,
                   "action_cn": "陆沉拔剑直指退婚书。",
                   "dialogue": [{"speaker": "陆沉", "speaker_code": "CHR-001", "mode": "on_screen", "line": "退婚？"}]}],
        "soundscape_cn": "利刃出鞘声", "music_cn": "鼓点渐强",
    }
    body, _ = compile_seedance_segment(seg, {})
    assert "### 参考图" in body
    assert "@图片1 = 陆沉" in body
    # 行内绑定：引用贴着主体名（不再堆句尾）
    assert "镜头1：陆沉（@图片1）拔剑直指退婚书。" in body
    assert "（@图片1）（@图片2）" not in body, "禁止句尾堆叠绑定"
    assert "陆沉（@图片1）口型同步：{退婚？}" in body
    assert "<利刃出鞘声>" in body and "（鼓点渐强）" in body
    # 2.0 官方纪律：场景主体显式绑定、正文零时间码、【约束】三行齐备
    assert "场景与站位：陆家大厅（@图片2）" in body
    assert "陆沉居画面中心" in body
    assert "s 起" not in body and "00:" not in body
    assert "【约束】" in body and "全程无字幕、无文字叠加、无水印" in body
    # 段首格式行与画风行：各一次，画幅只在格式行出现
    assert "格式：12 秒｜16:9 横构图｜720p" in body
    assert body.count("画风：") == 1
    assert body.count("16:9") == 1
    assert body.splitlines()[body.splitlines().index("### 提示词") + 1] == "格式：12 秒｜16:9 横构图｜720p"


def test_project_format_reads_studio_config(tmp_path):
    (tmp_path / "studio_config.json").write_text(
        json.dumps({"format": {"ratio": "9:16", "resolution": "1080p"}}), encoding="utf-8")
    assert resolve_project_format(str(tmp_path)) == {"ratio": "9:16", "resolution": "1080p"}


def test_project_format_invalid_values_fall_back(tmp_path):
    (tmp_path / "studio_config.json").write_text(
        json.dumps({"format": {"ratio": "17:9", "resolution": "8k"}}), encoding="utf-8")
    assert resolve_project_format(str(tmp_path)) == {"ratio": "16:9", "resolution": "720p"}
    assert resolve_project_format("") == {"ratio": "16:9", "resolution": "720p"}
    """画幅切换必须改站位组织：横屏左右并置，竖屏前后错开。"""
    seg = {
        "segment_id": 1, "duration_sec": 12, "summary_cn": "两人对峙。",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "叶飞"},
                     {"slot": 2, "code": "CHR-002", "name": "张超"}],
        "shots": [{"no": 1, "size": "中景", "move": "缓推", "dur_sec": 4,
                   "action_cn": "叶飞握剑。", "dialogue": []}],
        "soundscape_cn": "", "music_cn": "",
    }
    wide, _ = compile_seedance_segment(
        seg, {}, fmt={"ratio": "16:9", "resolution": "720p"}, style_zh="风格化CG")
    vertical, _ = compile_seedance_segment(
        seg, {}, fmt={"ratio": "9:16", "resolution": "720p"}, style_zh="风格化CG")
    assert "16:9 横构图" in wide and "叶飞居画面左侧，张超居画面右侧" in wide
    assert "9:16 竖构图" in vertical
    assert "叶飞居画面前景偏左，张超居后景偏右" in vertical
    assert "居画面左侧" not in vertical


def test_seedance_blocking_skips_when_shots_have_staging():
    """镜头正文已写死左右站位时，不再追加全局站位句（避免方向相反打架）。"""
    seg = {
        "segment_id": 1, "duration_sec": 10, "summary_cn": "两人对峙。",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "叶飞"},
                     {"slot": 2, "code": "CHR-002", "name": "张超"}],
        "shots": [{"no": 1, "size": "中景", "move": "缓推", "dur_sec": 4,
                   "action_cn": "张超在画面左侧，叶飞在画面右侧。", "dialogue": []}],
        "soundscape_cn": "", "music_cn": "",
    }
    body, _ = compile_seedance_segment(
        seg, {}, fmt={"ratio": "16:9", "resolution": "720p"}, style_zh="风格化CG")
    assert "张超（@图片2）在画面左侧" in body and "叶飞（@图片1）在画面右侧" in body
    assert "居画面左侧" not in body


def test_seedance_style_line_comes_from_lock(tmp_path):
    """有画风锁时画风行逐字来自 video_style_zh，不是分镜自编。"""
    from studio_core.style_lock import write_lock

    style, err = _resolved_style()
    assert not err, err
    write_lock(str(tmp_path), style)
    seg = {"segment_id": 1, "duration_sec": 8, "summary_cn": "",
           "subjects": [], "shots": [{"no": 1, "action_cn": "挥剑。", "dialogue": []}]}
    body, _ = compile_seedance_segment(seg, {}, project_dir=str(tmp_path))
    assert f"画风：{style['video_style_zh']}" in body


def test_compile_seedance_defaults_when_card_empty():
    """兜底卡的声音/配乐缺省给通用值（不空缺），元文案不泄漏。"""
    seg = {
        "segment_id": 1, "duration_sec": 10, "summary_cn": "清晨薄雾笼罩紫竹林，叶飞挥剑斩竹。",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "叶飞"}],
        "shots": [{"no": 1, "size": "全景", "move": "缓推", "dur_sec": 4, "action_cn": "挥剑斩竹。",
                   "dialogue": [{"speaker": "叶飞", "speaker_code": None, "mode": "voiceover", "line": "只剩一个月！"}]}],
        "soundscape_cn": "", "music_cn": "",
    }
    body, _ = compile_seedance_segment(seg, {})
    assert "<环境音为主" in body and "（情绪化配乐" in body


def test_replace_segment_block(tmp_path):
    base = "## 段 1 · 12s\n\n旧内容 A\n\n## 段 2 · 10s\n\n旧内容 B\n"
    out = replace_segment_block(base, 2, "## 段 2 · 12s\n\n新内容")
    assert "新内容" in out and "旧内容 B" not in out and "旧内容 A" in out
    out2 = replace_segment_block(base, 3, "## 段 3 · 15s\n\n追加段")
    assert "追加段" in out2 and "旧内容 A" in out2


def test_storyboard_json_roundtrip(tmp_path):
    data, _ = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    path = save_storyboard(str(tmp_path), 1, data, model="spark-x2.6")
    assert os.path.isfile(path)
    loaded = load_storyboard(str(tmp_path), 1)
    assert loaded["segments"][0]["segment_id"] == 1
    assert load_storyboard(str(tmp_path), 2) is None
    # 产物自描述溯源：落盘自动盖 generated_at（ISO 带时区）+ model
    assert loaded["generated_at"], "save_storyboard 必须盖生成时间"
    assert "T" in loaded["generated_at"] and ("+" in loaded["generated_at"][10:] or "Z" in loaded["generated_at"][10:])
    assert loaded["model"] == "spark-x2.6"
    # 再存不传 model：保留已有溯源不抹掉，时间刷新
    save_storyboard(str(tmp_path), 1, loaded)
    reloaded = load_storyboard(str(tmp_path), 1)
    assert reloaded["model"] == "spark-x2.6"
    assert reloaded["generated_at"]


def test_stream_filter_suppresses_en_slots_chunked():
    text = ("[EN] style: stylized cg\n\n## 段 1 · 12s\n\n【主体】 Image 1 = CHR-001（陆沉）\n"
            "[EN] summary: hidden slot\n[EN] shot 1: hidden line\n【声音】 风声\n"
            "[EN] music: hidden\n## 段 2 · 10s\n\n【概括】 第二段\n[EN] summary: x")
    f = ChineseStreamFilter()
    out = ""
    for i in range(0, len(text), 3):  # 3 字符分片，覆盖标记跨 chunk 场景
        out += f.feed(text[i:i + 3])
    out += f.flush()
    assert "hidden" not in out and "[EN]" not in out
    assert "【主体】" in out and "【声音】" in out and "第二段" in out


def test_validate_compiled_text_runs_check_h3():
    compiled = (
        "## 段 1 · 15s\n\n[subject_definitions]\nImage 1 = CHR-001 (A).\n"
        "<Subject 1> is A, Lu Chen: a man.\nRole: Image 1 locks the appearance of <Subject 1>.\n\n"
        "[summary]\n[reference generation] test.\n\n[retention_analysis]\n<Subject 1>: fully_preserved\n\n"
        "[detailed_description]\nStylized CG.\n[Shot 1] A medium shot of <Subject 1>. The camera holds.\n\n"
        "[overall_soundscape]\nwind\n\n[non_diegetic_music]\ndrums\n"
    )
    issues = validate_compiled_text(compiled)
    assert isinstance(issues, list)  # check_h3 可导入时跑真判据；不可导入时走内联要点
    assert not any(lv == "FAIL" for lv, _msg in issues), issues  # 15s 命中固定目标，真判据零 FAIL


_COMPILED_25S = (
    "## 段 1 · 25s\n\n[subject_definitions]\nImage 1 = CHR-001 (A).\n"
    "<Subject 1> is A, Lu Chen: a man.\nRole: Image 1 locks the appearance of <Subject 1>.\n\n"
    "[summary]\n[reference generation] test.\n\n[retention_analysis]\n<Subject 1>: fully_preserved\n\n"
    "[detailed_description]\nStylized CG.\n[Shot 1] A medium shot of <Subject 1>. The camera holds.\n\n"
    "[overall_soundscape]\nwind\n\n[non_diegetic_music]\ndrums\n"
)


def test_validate_compiled_text_tier25_allows_preferred_range(tmp_seedance25_project):
    """R1 收口：2.5 档项目 25~30s 推荐段不被默认档 4~15s 判段长越界，且真判据确已接通。"""
    issues = validate_compiled_text(_COMPILED_25S, project_dir=tmp_seedance25_project)
    assert not any("4-15 秒" in msg for _lv, msg in issues), issues
    # 真判据分支在跑（非内联降级）：碎段区 18s 只 WARN「偏碎」不 FAIL
    frag = validate_compiled_text(
        _COMPILED_25S.replace("## 段 1 · 25s", "## 段 1 · 18s"), project_dir=tmp_seedance25_project)
    assert not any(lv == "FAIL" for lv, _msg in frag), frag
    assert any(lv == "WARN" and "偏碎" in msg for lv, msg in frag), frag


def test_validate_compiled_text_tier20_requires_exact_fixed_target(tmp_path):
    """2.0/默认档：25s 非尾段违反精确 15 秒目标（显式 2.0 项目与无 project_dir 同判）。"""
    from studio_core import video_model
    video_model.write_video_model(str(tmp_path), "seedance20")
    for proj in (str(tmp_path), None):
        issues = validate_compiled_text(_COMPILED_25S, project_dir=proj)
        assert any(lv == "FAIL" and "固定目标 15 秒" in msg for lv, msg in issues), (proj, issues)


def test_dialogue_plain_text_modes():
    shots = [{"dialogue": [
        {"speaker": "陆沉", "mode": "inner", "line": "我命由我"},
        {"speaker": "柳依依", "mode": "on_screen", "line": "别冲动"},
    ]}]
    text = dialogue_plain_text(shots)
    assert "陆沉（心声）：我命由我" in text
    assert "柳依依：别冲动" in text


def test_read_style_line_empty_without_lock(tmp_path):
    """无画风锁：read_style_line 如实返回空串，兜底句只由 resolve_style_sentence 统一给。"""
    assert read_style_line(str(tmp_path)) == ""


def test_style_sentence_priority_lock_wins(tmp_path):
    """锁是画风真源：锁 STYLE 块优先于真源 style_en（每章现编句会跨章漂移）。"""
    from studio_core.style_lock import write_lock

    style, err = _resolved_style()
    assert not err, err
    write_lock(str(tmp_path), style)
    got = resolve_style_sentence({"style_en": "LLM invented per-chapter sentence"}, str(tmp_path))
    assert got == style["h3_opening"]


def test_style_sentence_falls_back_to_source_en(tmp_path):
    """老项目真源有 style_en 但锁还没升级（base/group 三行旧格式）：按真源句走。"""
    (tmp_path / "03-画风锁.md").write_text(
        "# 画风锁\n\nbase: 3D CG\ngroup: P01\n", encoding="utf-8")
    got = resolve_style_sentence({"style_en": "Stylized from source."}, str(tmp_path))
    assert got == "Stylized from source."


def test_style_sentence_generic_fallback(tmp_path):
    """两头都没有：给通用兜底句，绝不返回空串（H3 正文首句必须存在）。"""
    assert resolve_style_sentence({}, str(tmp_path)) == \
        "Stylized cinematic CG, high contrast, shallow depth of field."
    assert resolve_style_sentence({"style_en": ""}, str(tmp_path)) != ""


def test_parse_tolerates_markdown_bold_structural_lines():
    """LLM 爱给结构行加粗（**【镜 1】**/**段头**）：剥掉后必须正常解析。"""
    bold = SAMPLE_CARD.replace("## 段 1 · 15s", "## **段 1 · 15s**").replace(
        "【镜 1】 低角度中全景｜固定机位｜5s", "**【镜 1】 低角度中全景｜固定机位｜5s**"
    ).replace("台词 陆沉（心声）：", "台词 陆沉（心声）：**").replace(
        "我命由我不由天！", "我命由我不由天！**", 1
    )
    data, issues = parse_storyboard_card(bold, 1, NAME_BY_CODE)
    assert data.get("segments"), f"加粗行应可解析: {issues}"
    seg = data["segments"][0]
    assert seg["shots"][0]["size"] == "低角度中全景"
    assert seg["shots"][1]["dialogue"][0]["line"] == "我命由我不由天！"


def test_parse_and_compile_emotion_label():
    """台词标注支持情绪段：「心声，压抑」→ inner + emotion，Seedance 编译带情绪括注。"""
    card = SAMPLE_CARD.replace(
        "台词 陆沉（心声）：我命由我不由天！",
        "台词 陆沉（心声，压抑）：我命由我不由天！",
    )
    data, issues = parse_storyboard_card(card, 1, NAME_BY_CODE)
    seg = data["segments"][0]
    dlg = seg["shots"][1]["dialogue"][0]
    assert dlg["mode"] == "inner" and dlg["emotion"] == "压抑"

    seg["shots"][1]["dialogue"][0]["speaker_code"] = "CHR-001"
    body, _ = compile_seedance_segment(seg, {})
    assert "陆沉（@图片1）心声，口型不动（压抑）：{我命由我不由天！}" in body
    # 无情绪时不加空括注
    assert "（）" not in body


def test_dialogue_plain_text_with_emotion_round_trip():
    """dialogue_plain_text 带情绪输出的格式可被前端 parseDialogueText 同构解析。"""
    shots = [{"dialogue": [{"speaker": "陆沉", "mode": "inner", "emotion": "压抑", "line": "我命由我"}]}]
    text = dialogue_plain_text(shots)
    assert text == "陆沉（心声，压抑）：我命由我"


def test_moderation_sanitize_seedance_and_h3():
    """审核降敏层：动作/声音行血腥词→氛围词，台词不动，issues 可见。"""
    card = SAMPLE_CARD.replace(
        "画面：陆沉立于大厅中央，缓缓拔剑，剑尖直指桌上退婚书。",
        "画面：陆沉立于大厅中央，缓缓拔剑，脚下一滩血泊，鲜血溅上退婚书。",
    )
    data, parse_issues = parse_storyboard_card(card, 1, NAME_BY_CODE)
    seg = data["segments"][0]
    seg["shots"][1]["dialogue"][0]["speaker_code"] = "CHR-001"
    seg["shots"][1]["dialogue"][1]["speaker_code"] = "CHR-002"
    anchors = read_anchor_sections(tmp_anchors_fix := __import__("contextlib").nullcontext() or "" ) if False else {}
    body, issues = compile_seedance_segment(seg, {})
    assert "血" not in body.replace("血泊", "").replace("鲜血", ""), "动作行应无血字"
    assert "尘埃" in body and "深色痕迹" in body
    # 台词不降敏（剧情语义自决）
    assert "我命由我不由天！" in body
    # issues 有替换记录
    assert any("审核降敏替换" in i for i in issues)

    # H3 英文侧：blood → 不可数暗红痕迹表达
    seg_h3 = {
        "segment_id": 1, "duration_sec": 6,
        "summary_cn": "", "summary_en": "test.",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}],
        "shots": [{"no": 1, "size": "特写", "move": "缓推", "dur_sec": 6,
                   "action_cn": "拔剑", "action_en": "A close shot of <Subject 1>, blood on his knuckles.",
                   "dialogue": []}],
        "soundscape_cn": "", "soundscape_en": "low wind, blood dripping", "music_cn": "", "music_en": "",
    }
    h3_body, h3_issues = compile_h3_segment(seg_h3, {}, "", {})
    assert "blood" not in h3_body and "dark-red staining" in h3_body
    assert any("审核降敏(EN)" in i for i in h3_issues)


def test_seedance25_split_keeps_required_fields_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(storyboard_compiler.video_model, "read_video_model", lambda *_args: "seedance25")
    data, parse_issues = parse_storyboard_card(SAMPLE_CARD, 1, NAME_BY_CODE)
    assert parse_issues == []
    seg = data["segments"][0]
    extra = dict(seg["shots"][2])
    extra["no"] = 4
    extra["action_cn"] = "剑尖压住退婚书。"
    extra["action_en"] = "The blade tip presses against the letter."
    fifth = dict(extra)
    fifth["no"] = 5
    fifth["action_cn"] = "柳依依后退半步。"
    fifth["action_en"] = "Liu Yiyi steps backward."
    seg["shots"].extend([extra, fifth])
    for shot in seg["shots"]:
        shot["dur_sec"] = 8.0
    seg["duration_sec"] = 40

    split_data, issues = split_oversized_segments(data, str(tmp_path))
    assert len(split_data["segments"]) == 2
    assert any("已按镜头边界拆成 2 段" in issue for issue in issues)
    assert [len(part["shots"]) for part in split_data["segments"]] == [3, 2]
    assert split_data["segments"][1]["summary_en"] == extra["action_en"]
    assert all(part["soundscape_en"] == seg["soundscape_en"] for part in split_data["segments"])
    assert all(part["music_en"] == seg["music_en"] for part in split_data["segments"])
    assert storyboard_source_issues(split_data, str(tmp_path)) == []


def test_resolve_speaker_codes_auto_adds_subject(tmp_path):
    """段外开口的角色（registry v2 里有）自动补进段主体——兜底卡张超不再挂错人。"""
    import os as _os
    from studio_core import asset_store
    from studio_core.storyboard_compiler import resolve_speaker_codes

    proj = str(tmp_path / "auto_slot")
    _os.makedirs(_os.path.join(proj, "assets"), exist_ok=True)
    asset_store.ensure_empty_v2(proj)
    asset_store.mutate_batch(
        proj,
        expected_revision=0,
        ops=[
            {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001", "kind": "character", "canonical_name": "叶飞"},
            {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "主角"},
            {"op": "add_identity", "entity_id": "ENT-CHR-002", "base_code": "CHR-002", "kind": "character", "canonical_name": "张超"},
            {"op": "add_look", "entity_id": "ENT-CHR-002", "variant_type": "base", "label": "常服", "from": {"chapter": 1}, "design_text": "反派"},
        ],
    )

    data = {"segments": [{
        "segment_id": 1,
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "叶飞"}],
        "shots": [{"no": 1, "dialogue": [{"speaker": "张超", "mode": "on_screen", "line": "欠丹三天！"}]}],
    }]}
    resolve_speaker_codes(data, proj)
    subjects = data["segments"][0]["subjects"]
    assert [(x.get("look_id") or x.get("code")) for x in subjects] == ["CHR-001", "CHR-002"], subjects
    assert data["segments"][0]["shots"][0]["dialogue"][0]["speaker_code"] == "CHR-002"


def test_compile_seedance_dynamic_constraints_override(tmp_path):
    """验证编译 Seedance 时，动态读取 prompt_registry 中的自定义约束。"""
    from server.core.prompt_registry import prompt_registry
    from studio_core.storyboard_compiler import compile_seedance_segment

    proj = str(tmp_path / "custom_seedance_proj")
    os.makedirs(proj, exist_ok=True)

    # 写入自定义约束
    custom_constraints = [
        "1. 全程无字幕",
        "2. 自定义约束：全局采用黑金色调赛博风格",
    ]
    prompt_registry.save_dictionary_override("seedance_constraints", custom_constraints, proj)

    seg = {
        "segment_id": 1,
        "summary_cn": "雨夜破庙对决",
        "shots": [{"no": 1, "action_cn": "剑光一闪", "dialogue": []}],
    }
    body, _ = compile_seedance_segment(seg, {}, project_dir=proj)
    assert "【约束】" in body
    assert "全局采用黑金色调赛博风格" in body


def test_anti_collision_sanitizer():
    from studio_core.storyboard_compiler import sanitize_style_collision
    raw = "两人打斗起来，刀光剑影，激烈交手。"
    cleaned = sanitize_style_collision(raw)
    assert "二人提刃交锋" in cleaned
    assert "兵刃连续对撞" in cleaned


def test_dialogue_timing_limits():
    from studio_core.storyboard_compiler import check_dialogue_timing_limits
    issues = []
    seg = {
        "segment_id": 1,
        "shots": [
            {
                "no": 1,
                "dur_sec": 2.0,
                # 16 字 > limit=int((2.0+0.5)*5.6)=14（与机检真源同源），必须告警
                "dialogue": [{"mode": "on_screen", "line": "这一拳打出天地变色风云倒卷万里！"}],
            }
        ],
    }
    check_dialogue_timing_limits(seg, issues)
    assert len(issues) == 1
    assert "口型时长溢出" in issues[0]


def test_dialogue_timing_limits_tolerates_edge():
    """2.0 秒镜 14 字贴边台词（limit=int((2.0+0.5)*5.6)=14）不误报。"""
    from studio_core.storyboard_compiler import check_dialogue_timing_limits
    issues = []
    seg = {
        "segment_id": 1,
        "shots": [
            {
                "no": 1,
                "dur_sec": 2.0,
                "dialogue": [{"mode": "on_screen", "line": "仇还没报，我绝不能停下脚步！"}],
            }
        ],
    }
    check_dialogue_timing_limits(seg, issues)
    assert issues == []


def test_compile_dreamina_segment():
    from studio_core.storyboard_compiler import compile_dreamina_segment
    seg = {
        "segment_id": 1,
        "summary_cn": "紫竹林巅峰对决",
        "subjects": [
            {"slot": 1, "code": "CHR-001", "name": "韩立"},
            {"slot": 2, "code": "CHR-002", "name": "墨蛟"},
        ],
        "shots": [
            {
                "no": 1,
                "dur_sec": 3.0,
                "size": "中景",
                "move": "快速跟拍",
                "action_cn": "韩立提剑直刺，墨蛟甩尾扫击",
                "dialogue": [],
            }
        ],
    }
    body, issues = compile_dreamina_segment(seg, {"CHR-001": {"kind": "character"}, "CHR-002": {"kind": "character"}})
    assert "画风定位：" in body
    assert "空间锚点：韩立居画面左侧，墨蛟居画面右侧" in body
    assert "【纯净画面与最高优先级负向】" in body
    assert "绝对禁止出现任何文字" in body

# =====================================================================
# R1 段长参数化（C-SEG-RULE）
# =====================================================================

@pytest.fixture
def tmp_seedance25_project(tmp_path):
    """video_model=seedance25 的临时项目目录（drama_meta.json 真源写点）。"""
    from studio_core import video_model
    video_model.write_video_model(str(tmp_path), "seedance25")
    return str(tmp_path)


_SEG25_CARD = """[EN] style: Stylized next-gen game CG.

## 段 1 · 25s

【主体】 Image 1 = CHR-001（陆沉）；Image 2 = SCN-001（陆家大厅）
【概括】 陆沉在大厅拔剑立誓。
【镜 1】 中景｜缓推｜13s
画面：陆沉缓缓拔剑。
【镜 2】 近景｜固定机位｜12s
画面：他的眼神冷厉。
台词 陆沉（电话，急促）：你到底在哪里？
【声音】 风声
【配乐】 鼓点

[EN] summary: lu chen draws his sword and vows.
[EN] shot 1: A medium shot of <Subject 1>. The camera pushes in.
[EN] shot 2: A close shot of <Subject 1>. The camera holds a static shot.
[EN] soundscape: wind
[EN] music: drums
"""


def test_seg_duration_range_by_project_tier(tmp_seedance25_project):
    """2.5 档项目取 12~30s，无 project_dir / 2.0 档取 4~15s（真源 = video_model.segment_rule）。"""
    assert seg_duration_range_for(tmp_seedance25_project) == (12.0, 30.0)
    assert seg_duration_range_for(None) == (4.0, 15.0)


def test_parse_tier25_long_segments_pass_validation(tmp_seedance25_project):
    """2.5 档项目 25s 段（推荐区间）不触发超区间 WARN。"""
    data, issues = parse_storyboard_card(_SEG25_CARD, 1, NAME_BY_CODE, project_dir=tmp_seedance25_project)
    assert not any("超出" in i for i in issues), issues
    dlg = data["segments"][0]["shots"][1]["dialogue"][0]
    assert dlg["mode"] == "media" and dlg["media"] == "电话" and dlg["emotion"] == "急促"


def test_parse_tier20_long_final_segment_fails_fixed_target():
    """2.0/默认档 25s 尾段违反 4~15 秒目标，单镜超 6 秒也必须报错。"""
    data, issues = parse_storyboard_card(_SEG25_CARD, 1, NAME_BY_CODE)
    assert any("尾段 4~15 秒" in issue for issue in issues), issues
    assert any("单镜须在 1.5~6 秒内" in issue for issue in issues), issues
    dlg = data["segments"][0]["shots"][1]["dialogue"][0]
    assert dlg["mode"] == "media"


def test_chapter_card_teaching_line_tier25(tmp_seedance25_project):
    """2.5 教学行保留推荐/硬区间/碎段区。"""
    p25 = chapter_card_sys_prompt(tmp_seedance25_project)
    assert "每段 25~30 秒（推荐，硬区间 12~30 秒）" in p25
    assert "避免 16~24 秒的碎段" in p25 and "每段 5~10 镜" in p25


def test_chapter_card_teaching_line_tier20_uses_fixed_target():
    """2.0 教固定目标而非把平台下限误写成每段目标。"""
    p20 = chapter_card_sys_prompt(None)
    assert "非尾段每段精确 15 秒" in p20
    assert "尾段允许 4~15 秒" in p20
    assert "平台硬区间仍为 4~15" in p20
    assert "每段 4~15 秒" not in p20
    assert "10~15 秒" not in p20 and "10~15秒" not in p20, "禁止写死的 10~15 旧口径"


def test_segment_card_hint_tier25(tmp_seedance25_project):
    """2.5 单段精修指令的段长提示。"""
    assert "每段 25~30 秒（推荐，硬区间 12~30 秒）" in segment_card_sys_prompt(1, project_dir=tmp_seedance25_project)


def test_segment_card_hint_tier20_uses_fixed_target():
    """2.0 单段精修指令提示固定 15 秒。"""
    assert "非尾段每段精确 15 秒" in segment_card_sys_prompt(1)
    assert "尾段允许 4~15 秒" in segment_card_sys_prompt(1)
    assert "约4~15秒" not in segment_card_sys_prompt(1)
    assert "约10~15秒" not in segment_card_sys_prompt(1)


def test_seedance_constraints_single_source():
    """R2：compiler 约束三行与 build_seedance 真源是同一对象，且第 3 条为「@图片N」版。"""
    from studio_core import build_seedance
    assert _SEEDANCE20_CONSTRAINTS is build_seedance._SEEDANCE20_CONSTRAINTS
    assert _SEEDANCE20_CONSTRAINTS[2] == "3. 人物与 @图片N 形象保持一致，不得变形"


# =====================================================================
# R8 media 口型态（C-MEDIA-MODE）
# =====================================================================

_MEDIA_SEG = {
    "segment_id": 1, "duration_sec": 8, "summary_cn": "", "summary_en": "",
    "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}],
    "shots": [{"no": 1, "size": "近景", "move": "固定机位", "dur_sec": 4,
               "action_cn": "陆沉接起电话。", "action_en": "A close shot of <Subject 1>.",
               "dialogue": [{"speaker": "陆沉", "speaker_code": "CHR-001",
                             "mode": "media", "media": "广播", "line": "通知全军集合。"}]}],
    "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
}


def test_media_mode_priority_inner_over_media():
    """标注同时含心声与介质词时 inner 优先（心声 > 画外 > media）。"""
    data, _ = parse_storyboard_card(
        SAMPLE_CARD.replace("台词 陆沉（心声）：", "台词 陆沉（心声，电话）："), 1, NAME_BY_CODE)
    assert data["segments"][0]["shots"][1]["dialogue"][0]["mode"] == "inner"


def test_media_mode_h3_uses_media_surface_with_closed_lips():
    """H3 编译 media 态：`through the N speaker` 官方公式 + 闭口证据（广播 → radio）。"""
    body, _ = compile_h3_segment(_MEDIA_SEG, {}, "", {})
    assert "<Subject 1> (S1) says through the radio speaker: <d>[Chinese] 通知全军集合。</d>" in body
    assert "while their lips remain completely closed." in body


def test_media_mode_seedance_closed_annotation():
    """Seedance 编译 media 态：说话人标注加「N中，口型不动」闭口锚点。"""
    body, _ = compile_seedance_segment(_MEDIA_SEG, {})
    assert "陆沉（@图片1）广播中，口型不动：{通知全军集合。}" in body


def test_media_mode_dialogue_plain_text_roundtrip():
    """dialogue_plain_text media 态回填真实介质词，可被前端按同一标注解析。"""
    text = dialogue_plain_text(_MEDIA_SEG["shots"])
    assert text == "陆沉（广播）：通知全军集合。"


# =====================================================================
# R7 台词敏感词：检测（默认开）+ 等义改写（开关控制）
# =====================================================================

def _registry():
    from server.core.prompt_registry import prompt_registry
    return prompt_registry


def test_detect_dialogue_moderation_hits_default_on():
    """默认配置下编译即检测：命中词记 WARN，格式含段号/镜号/台词样例，同段按词去重。"""
    issues = []
    seg = {
        "segment_id": 3,
        "shots": [{"no": 2, "dialogue": [
            {"mode": "on_screen", "line": "我敢割喉！"},
            {"mode": "inner", "line": "尸体就躺在那里。"},
        ]}],
    }
    detect_dialogue_moderation_hits(seg, issues, 3)
    hits = [i for i in issues if "[台词敏感词]" in i]
    assert hits and all(i.startswith("WARN:") for i in hits)
    assert any("段3 镜2" in i and "割喉" in i for i in hits)
    assert any("镜2" in i and "尸体" in i for i in hits)
    # 编译链默认执行：compile_seedance_segment 的 issues 里能看到同一检测
    seg2 = {
        "segment_id": 1, "summary_cn": "",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}],
        "shots": [{"no": 1, "dur_sec": 4, "action_cn": "持剑。",
                   "dialogue": [{"speaker": "陆沉", "speaker_code": "CHR-001", "mode": "on_screen",
                                 "line": "我敢割喉！"}]}],
        "soundscape_cn": "", "music_cn": "",
    }
    _, compile_issues = compile_seedance_segment(seg2, {})
    assert any("[台词敏感词]" in i for i in compile_issues)
    # 台词本体不被改写（真源逐字保留）
    assert "我敢割喉！" in compile_seedance_segment(seg2, {})[0]


def test_detect_dialogue_moderation_hits_dedup_and_cap():
    """同段同词只记一次，最多记 4 条。"""
    issues = []
    seg = {"segment_id": 1, "shots": [{"no": 1, "dialogue": [
        {"mode": "on_screen", "line": w} for w in
        ["尸体", "残肢", "砍杀", "斩杀", "杀戮", "割喉"]
    ]}]}
    detect_dialogue_moderation_hits(seg, issues, 1)
    hits = [i for i in issues if "[台词敏感词]" in i]
    assert len(hits) == 4


def test_sanitize_dialogue_text_disabled_by_default(tmp_path):
    """开关默认关：逐字还原，无 issues；registry 缺失/空表同样原样返回。"""
    issues = []
    out = sanitize_dialogue_text("我敢杀你！", issues, 1, 1, project_dir=str(tmp_path))
    assert out == "我敢杀你！" and issues == []


def test_sanitize_dialogue_text_with_switch(tmp_path, monkeypatch):
    """开关开启 + registry 提供映射：等义替换 + issues 记录（label=审核降敏(台词)）。"""
    (tmp_path / "studio_config.json").write_text(
        json.dumps({"moderation": {"dialogue_rewrite": True}}), encoding="utf-8")
    monkeypatch.setattr(_registry(), "get_dialogue_moderation_replacements",
                        lambda pd: [("我敢杀你", "我敢取你性命"), ("血债血偿", "以血还血")], raising=False)
    issues = []
    out = sanitize_dialogue_text("我敢杀你！血债血偿。", issues, 1, 2, project_dir=str(tmp_path))
    assert out == "我敢取你性命！以血还血。"
    assert issues == ["WARN: 审核降敏(台词)替换 ×2（我敢杀你→我敢取你性命、血债血偿→以血还血）"]


def test_sanitize_dialogue_text_studio_dir_config(tmp_path, monkeypatch):
    """契约字面的 .studio/studio_config.json 位置同样能读开关。"""
    studio = tmp_path / ".studio"
    studio.mkdir()
    (studio / "studio_config.json").write_text(
        json.dumps({"moderation": {"dialogue_rewrite": True}}), encoding="utf-8")
    monkeypatch.setattr(_registry(), "get_dialogue_moderation_replacements",
                        lambda pd: [("我敢杀你", "我敢取你性命")], raising=False)
    assert sanitize_dialogue_text("我敢杀你！", [], 1, 1, project_dir=str(tmp_path)) == "我敢取你性命！"


def test_compile_seedance_dialogue_rewrite_wired(tmp_path, monkeypatch):
    """Seedance 编译台词区在开关开启时产出改写版台词（真源分镜卡不写入）。"""
    (tmp_path / "studio_config.json").write_text(
        json.dumps({"moderation": {"dialogue_rewrite": True}}), encoding="utf-8")
    monkeypatch.setattr(_registry(), "get_dialogue_moderation_replacements",
                        lambda pd: [("我敢杀你", "我敢取你性命")], raising=False)
    seg = {
        "segment_id": 1, "summary_cn": "",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}],
        "shots": [{"no": 1, "dur_sec": 4, "action_cn": "持剑。",
                   "dialogue": [{"speaker": "陆沉", "speaker_code": "CHR-001", "mode": "on_screen",
                                 "line": "我敢杀你！"}]}],
        "soundscape_cn": "", "music_cn": "",
    }
    body, issues = compile_seedance_segment(seg, {}, project_dir=str(tmp_path))
    assert "陆沉（@图片1）口型同步：{我敢取你性命！}" in body
    assert any("审核降敏(台词)" in i for i in issues)


# =====================================================================
# R9/R10 降敏补漏（C-MOD-EN）
# =====================================================================

def test_moderation_en_fallback_matches_registry():
    """EN fallback 与 registry moderation_en 逐条一致（含词形与复合词顺序）。"""
    reg = _registry()
    items = reg.get_dictionary("moderation_en")["items"]
    expected = [(it["source"], it["target"]) for it in items]
    assert _MODERATION_REPLACEMENTS_EN == expected
    pairs_index = {src: i for i, (src, _tgt) in enumerate(expected)}
    assert pairs_index[r"\bbl[o|0]{2}d\s+stains\b"] < pairs_index[r"\bbl[o|0]{2}d\b"]
    assert pairs_index[r"\bbl[o|0]{2}d\s+stain\b"] < pairs_index[r"\bbl[o|0]{2}d\s+stains\b"]
    assert pairs_index[r"\bcorpses\b"] < pairs_index[r"\bcorpse\b"]
    assert pairs_index[r"\bsplatter\s+marks?\b"] < pairs_index[r"\bsplatter\b"]


@pytest.mark.parametrize("source,expected", [
    ("a small blood cut", "a small dark-red staining cut"),
    ("a blood stain", "a dark-red stain"),
    ("a bloody wound", "a dark-red-streaked wound"),
    ("blood-soaked cloth", "dark-red-soaked cloth"),
    ("a corpse", "a fallen figure"),
    ("two corpses", "two fallen figures"),
    ("splatter marks nearby", "dark droplet marks nearby"),
    ("splattered cloth", "dark-droplet-spattered cloth"),
    ("blood splattered across the floor", "dark-red staining spattered with dark droplets across the floor"),
    ("cloth splattered with blood", "cloth spattered with dark-red staining"),
])
def test_moderation_en_preserves_grammatical_shape(source, expected):
    issues = []
    assert storyboard_compiler.sanitize_moderation_text(source, issues, 1) == expected
    assert issues


def test_h3_compiles_splatter_to_fallback_target():
    """splatter 命中 EN 降敏（R9 补漏词在 H3 英文链生效；target 与 registry 真源一致）。"""
    seg = {
        "segment_id": 1, "duration_sec": 6, "summary_cn": "", "summary_en": "",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "陆沉"}],
        "shots": [{"no": 1, "size": "特写", "move": "缓推", "dur_sec": 6,
                   "action_cn": "拔剑", "action_en": "A close shot of <Subject 1>, splatter marks nearby.",
                   "dialogue": []}],
        "soundscape_cn": "", "soundscape_en": "", "music_cn": "", "music_en": "",
    }
    body, issues = compile_h3_segment(seg, {}, "", {})
    assert "splatter" not in body and "dark droplet marks" in body
    assert any("审核降敏" in i for i in issues)


def test_dreamina_soundscape_music_sanitize():
    """R10：Dreamina 音效/配乐行过审核降敏层（血迹 → 暗红痕迹），issues 可见。"""
    from studio_core.storyboard_compiler import compile_dreamina_segment
    seg = {
        "segment_id": 1, "summary_cn": "夜色对峙。",
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "韩立"}],
        "shots": [{"no": 1, "dur_sec": 3.0, "size": "中景", "move": "快速跟拍",
                   "action_cn": "韩立提剑直刺", "dialogue": []}],
        "soundscape_cn": "血迹斑斑的地面传来摩擦声", "music_cn": "血痕般的暗涌鼓点",
    }
    body, issues = compile_dreamina_segment(seg, {"CHR-001": {"kind": "character"}})
    assert "血迹" not in body and "血痕" not in body
    assert "暗红痕迹" in body
    assert any("审核降敏替换" in i for i in issues)

# =====================================================================
# C-BATCH@1 场次切批 / 批覆盖门 / 批合并
# =====================================================================

def _batch_script(n_scenes: int) -> str:
    """测试剧本：章头 + n_scenes 个【场景】块（每块 1 镜）。"""
    lines = ["## 第 1 章 · 试炼", ""]
    for i in range(1, n_scenes + 1):
        lines.append(f"【场景】演武场{i} · 日 · 外")
        lines.append("【镜 1】全景 ｜ 缓推 ｜ 5s")
        lines.append("")
    return "\n".join(lines)


def test_split_script_small_chapter_single_batch():
    """≤4 场次整章单批（原文原样返回）；无场景行同样单批。"""
    from studio_core.storyboard_compiler import split_script_into_batches
    script = _batch_script(3)
    assert split_script_into_batches(script) == [script]
    head_only = "## 第 1 章 · 试炼\n\n【动作】叶飞扫叶。\n"
    assert split_script_into_batches(head_only) == [head_only]


def test_split_script_splits_by_scene_with_head_in_first():
    """6 场次切 3 批（每批 2 场景）：章头归第 1 批，各批场景不丢不重。"""
    from studio_core.storyboard_compiler import split_script_into_batches
    script = _batch_script(6)
    batches = split_script_into_batches(script)
    assert len(batches) == 3
    assert batches[0].startswith("## 第 1 章")
    assert [b.count("【场景】") for b in batches] == [2, 2, 2]
    assert "【场景】演武场3" in batches[1] and "【场景】演武场6" in batches[2]
    assert "".join(batches) == script, "各批拼回应还原完整剧本"


def test_split_script_caps_batches_and_merges_tail():
    """批数上限：20 场次 → 8 批，前 7 批各 2 场景、末批并入剩余 6 场景。"""
    from studio_core.storyboard_compiler import split_script_into_batches
    batches = split_script_into_batches(_batch_script(20))
    assert len(batches) == 8
    assert [b.count("【场景】") for b in batches] == [2, 2, 2, 2, 2, 2, 2, 6]


def test_batch_coverage_gate_error_and_pass():
    """0.75 阈值门：产出低于下限 ERROR（文案逐字按契约），铺到下限通过。"""
    from studio_core.storyboard_compiler import batch_coverage_gate
    script = "【镜 1】全景 ｜ 缓推 ｜ 5s\n【镜 2】近景 ｜ 固定机位 ｜ 5s\n"
    low = {"segments": [{"shots": [{"dur_sec": 4.0}]}]}
    assert batch_coverage_gate(low, script) == [
        ("ERROR", "本批分镜总时长 4s 低于该批剧本镜头时长下限 7.5s，疑似漏拍")]
    ok = {"segments": [{"shots": [{"dur_sec": 4.0}, {"dur_sec": 4.0}]}]}
    assert batch_coverage_gate(ok, script) == []


def test_batch_coverage_gate_estimates_missing_shot_durations():
    """镜行无时长按 4s 估：3 镜无时长 → 下限 12×0.75=9s。"""
    from studio_core.storyboard_compiler import batch_coverage_gate
    script = "【镜 1】全景 ｜ 缓推\n【镜 2】近景\n【镜 3】特写\n"
    issues = batch_coverage_gate({"segments": [{"shots": [{"dur_sec": 8.0}]}]}, script)
    assert issues == [("ERROR", "本批分镜总时长 8s 低于该批剧本镜头时长下限 9s，疑似漏拍")]
    assert batch_coverage_gate({"segments": [{"shots": [{"dur_sec": 10.0}]}]}, script) == []


def test_batch_coverage_gate_warns_without_shot_lines():
    """批剧本无镜行 → 仅 WARN 不拦。"""
    from studio_core.storyboard_compiler import batch_coverage_gate
    issues = batch_coverage_gate({"segments": []}, "## 第 1 章\n\n【动作】叶飞扫叶。\n")
    assert len(issues) == 1 and issues[0][0] == "WARN"


def test_merge_batch_cards_renumbers_and_dedups():
    """合并重编 1..N、issues 去重保序、model/generated_at 取末批。"""
    from studio_core.storyboard_compiler import merge_batch_cards

    def fixed_segment(segment_id):
        return {
            "segment_id": segment_id,
            "duration_sec": 15,
            "shots": [{"no": no, "dur_sec": 5.0} for no in range(1, 4)],
        }

    b1 = {"model": "m1", "generated_at": "t1", "ep": 1,
          "segments": [fixed_segment(1), fixed_segment(2)],
          "issues": ["WARN: a", "WARN: b"]}
    b2 = {"model": "m2", "generated_at": "t2", "ep": 1,
          "segments": [fixed_segment(1)],
          "issues": ["WARN: b", "ERROR: c"]}
    merged, issues = merge_batch_cards([b1, b2])
    assert [s["segment_id"] for s in merged["segments"]] == [1, 2, 3]
    assert merged["model"] == "m2" and merged["generated_at"] == "t2"
    assert issues == ["WARN: a", "WARN: b", "ERROR: c"]
    assert "issues" not in merged


def test_merge_batch_cards_empty_list():
    """空批列表 → 空集 + 契约 ERROR 文案。"""
    from studio_core.storyboard_compiler import merge_batch_cards
    data, issues = merge_batch_cards([])
    assert data == {"model": "", "segments": []}
    assert issues == ["ERROR: 没有任何批次产出"]


def test_build_fallback_storyboard_json_seg_id_offset():
    """批级兜底续段号（C-BATCH@1）：offset=3 时段号 4..N+3；缺省 0 行为不变。"""
    from server.routers.storyboard import build_fallback_storyboard_json
    script = "【镜 1】全景 ｜ 缓推 ｜ 4s\n【动作】叶飞扫叶。\n"
    base = build_fallback_storyboard_json(script, 1, [])
    shifted = build_fallback_storyboard_json(script, 1, [], seg_id_offset=3)
    assert [s["segment_id"] for s in base["segments"]] == [1]
    assert [s["segment_id"] for s in shifted["segments"]] == [4]

_SEG25_SOURCE_SEG = {
    "segment_id": 1,
    "duration_sec": 25,
    "summary_cn": "陆沉在大厅拔剑立誓。",
    "summary_en": "lu chen draws his sword and vows.",
    "subjects": [
        {"slot": 1, "look_id": "CHR-001", "name": "陆沉"},
        {"slot": 2, "look_id": "SCN-001", "name": "陆家大厅"},
    ],
    "shots": [
        {"no": 1, "size": "中景", "move": "缓推", "dur_sec": 13,
         "action_cn": "陆沉缓缓拔剑。", "action_en": "A medium shot of <Subject 1>. The camera pushes in.",
         "dialogue": []},
        {"no": 2, "size": "近景", "move": "固定机位", "dur_sec": 12,
         "action_cn": "他的眼神冷厉。", "action_en": "A close shot of <Subject 1>. The camera holds a static shot.",
         "dialogue": [{"speaker": "陆沉", "mode": "media", "media": "电话",
                       "emotion": "急促", "line": "你到底在哪里？"}]},
    ],
    "soundscape_cn": "风声", "soundscape_en": "wind",
    "music_cn": "鼓点", "music_en": "drums",
    "compile_issues": [],
    "prompt_override": None,
    "seedance_override": None,
}

_SEG25_REF_PLAN = {
    "schema": "ref-plan@2",
    "route": "reference",
    "slots": [
        {"slot": 1, "look_uid": "LK-TEST-1", "name": "陆沉", "role": "full_body"},
        {"slot": 2, "look_uid": "LK-TEST-2", "name": "陆家大厅", "role": "location"},
    ],
}


def test_compile_chapter_seedance_accepts_prebuilt_ref_plans(tmp_seedance25_project):
    """2.5 项目整章编译传入预取 ref_plans：产物按计划槽位绑定参考图（@图片N）；不传时行为不变。"""
    from studio_core.storyboard_compiler import compile_chapter_seedance

    data = {"version": 1, "chapter": 1, "style_en": "test style",
            "segments": [dict(_SEG25_SOURCE_SEG)]}

    text = compile_chapter_seedance(data, tmp_seedance25_project, ref_plans={1: _SEG25_REF_PLAN})
    assert "## 段 1 · 25s" in text
    assert "@图片1" in text and "陆沉" in text
    assert "@图片2" in text and "陆家大厅" in text

    legacy = compile_chapter_seedance(data, tmp_seedance25_project)
    assert "## 段 1 · 25s" in legacy

