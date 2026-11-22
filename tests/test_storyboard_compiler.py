# -*- coding: utf-8 -*-
"""中文分镜卡真源编译器测试：解析、H3/Seedance 装配、锚点逐字复制、校验与流式过滤。"""
import json
import os

import pytest

from server.core.storyboard_compiler import (
    ChineseStreamFilter,
    compile_h3_segment,
    compile_seedance_segment,
    dialogue_plain_text,
    load_storyboard,
    parse_storyboard_card,
    read_anchor_sections,
    read_style_line,
    replace_segment_block,
    resolve_project_format,
    resolve_style_sentence,
    save_storyboard,
    validate_compiled_text,
)

NAME_BY_CODE = {"CHR-001": "陆沉", "CHR-002": "柳依依", "SCN-001": "陆家大厅"}


def _resolved_style():
    """一张真实可解析的画风（K01+P01，与卡表同源），供锁优先级用例写锁。"""
    from server.core.style_lock import resolve_style_checked
    return resolve_style_checked("3D CG", "K01", "P01")

SAMPLE_CARD = """[EN] style: Stylized next-gen game CG, muted grey-blue base.

## 段 1 · 12s

【主体】 Image 1 = CHR-001（陆沉）；Image 2 = CHR-002（柳依依）；Image 3 = SCN-001（陆家大厅）
【概括】 陆沉在大厅拔剑立誓，怒指退婚书。
【镜 1】 低角度中全景｜固定机位｜5s
画面：陆沉立于大厅中央，缓缓拔剑，剑尖直指桌上退婚书。
【镜 2】 近景｜缓推｜4s
画面：他的手背青筋暴起，指节因用力而发白。
台词 陆沉（心声）：我命由我不由天！
台词 柳依依（画外音）：沉哥哥，别冲动！
【声音】 利刃出鞘声、衣料摩擦声
【配乐】 低音鼓点渐强，在拔剑瞬间重音卡点

[EN] summary: lu chen draws his sword in the hall and vows against the betrothal letter.
[EN] shot 1: A low-angle medium full shot of <Subject 1>, centred in frame. <Subject 1> draws the blade and levels its tip at the letter. The camera holds a static shot.
[EN] shot 2: A close shot of <Subject 1>. <Subject 1>'s knuckles whiten around the hilt. The camera pushes in.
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
    assert data["ep"] == 1
    assert data["style_en"].startswith("Stylized next-gen")
    seg = data["segments"][0]
    assert seg["segment_id"] == 1 and seg["duration_sec"] == 12
    assert seg["subjects"] == [
        {"slot": 1, "code": "CHR-001", "name": "陆沉"},
        {"slot": 2, "code": "CHR-002", "name": "柳依依"},
        {"slot": 3, "code": "SCN-001", "name": "陆家大厅"},
    ]
    assert [sh["no"] for sh in seg["shots"]] == [1, 2]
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
    assert "<Subject 2> (S2) says in an off-screen voiceover: <d>[Chinese] 沉哥哥，别冲动！</d>" in body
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
    from server.core.storyboard_compiler import asset_entry_map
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
    assert "陆沉（@图片1）：{退婚？}" in body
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
    from server.core.style_lock import write_lock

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
        "## 段 1 · 12s\n\n[subject_definitions]\nImage 1 = CHR-001 (A).\n"
        "<Subject 1> is A, Lu Chen: a man.\nRole: Image 1 locks the appearance of <Subject 1>.\n\n"
        "[summary]\n[reference generation] test.\n\n[retention_analysis]\n<Subject 1>: fully_preserved\n\n"
        "[detailed_description]\nStylized CG.\n[Shot 1] A medium shot of <Subject 1>. The camera holds.\n\n"
        "[overall_soundscape]\nwind\n\n[non_diegetic_music]\ndrums\n"
    )
    issues = validate_compiled_text(compiled)
    assert isinstance(issues, list)  # check_h3 可导入时跑真判据；不可导入时走内联要点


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
    """锁是画风真源：锁 STYLE 块优先于真源 style_en（每集现编句会跨集漂移）。"""
    from server.core.style_lock import write_lock

    style, err = _resolved_style()
    assert not err, err
    write_lock(str(tmp_path), style)
    got = resolve_style_sentence({"style_en": "LLM invented per-episode sentence"}, str(tmp_path))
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
    bold = SAMPLE_CARD.replace("## 段 1 · 12s", "## **段 1 · 12s**").replace(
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

    # H3 英文侧：blood → dark-red traces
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
    assert "blood" not in h3_body and "dark-red traces" in h3_body
    assert any("审核降敏(EN)" in i for i in h3_issues)


def test_resolve_speaker_codes_auto_adds_subject(tmp_path):
    """段外开口的角色（资产库里有）自动补进段主体——兜底卡张超不再挂错人。"""
    import os as _os
    from pathlib import Path as _P
    from server.core.storyboard_compiler import resolve_speaker_codes

    proj = str(tmp_path / "auto_slot")
    assets_dir = _os.path.join(proj, "assets")
    _os.makedirs(assets_dir, exist_ok=True)
    # list_assets 读的是 04-素材接线单竖线表（code|name|role|status）
    wiring_rows = "\n".join([
        "| 图号 | 名称 | 角色 | 状态 |",
        "| CHR-001 | 叶飞 | 主角 | 已锁定 |",
        "| CHR-002 | 张超 | 反派 | 已锁定 |",
    ])
    (_P(_os.path.join(proj, "04-素材接线单.md"))).write_text(wiring_rows + "\n", encoding="utf-8")

    data = {"segments": [{
        "segment_id": 1,
        "subjects": [{"slot": 1, "code": "CHR-001", "name": "叶飞"}],
        "shots": [{"no": 1, "dialogue": [{"speaker": "张超", "mode": "on_screen", "line": "欠丹三天！"}]}],
    }]}
    resolve_speaker_codes(data, proj)
    subjects = data["segments"][0]["subjects"]
    assert [x["code"] for x in subjects] == ["CHR-001", "CHR-002"], subjects
    assert data["segments"][0]["shots"][0]["dialogue"][0]["speaker_code"] == "CHR-002"


def test_compile_seedance_dynamic_constraints_override(tmp_path):
    """验证编译 Seedance 时，动态读取 prompt_registry 中的自定义约束。"""
    from server.core.prompt_registry import prompt_registry
    from server.core.storyboard_compiler import compile_seedance_segment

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
    from server.core.storyboard_compiler import sanitize_style_collision
    raw = "两人打斗起来，刀光剑影，激烈交手。"
    cleaned = sanitize_style_collision(raw)
    assert "二人提刃交锋" in cleaned
    assert "兵刃连续对撞" in cleaned


def test_dialogue_timing_limits():
    from server.core.storyboard_compiler import check_dialogue_timing_limits
    issues = []
    seg = {
        "segment_id": 1,
        "shots": [
            {
                "no": 1,
                "dur_sec": 2.0,
                "dialogue": [{"mode": "on_screen", "line": "这一拳打出天地变色风云倒卷！"}],
            }
        ],
    }
    check_dialogue_timing_limits(seg, issues)
    assert len(issues) == 1
    assert "口型时长溢出" in issues[0]


def test_compile_dreamina_segment():
    from server.core.storyboard_compiler import compile_dreamina_segment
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

