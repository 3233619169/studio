"""build_seedance 测试：seedance20 官方中文协议字面结构 + seedance25 逐字回归。"""

import re
import sys


from studio_core import build_seedance


H3_SAMPLE = """## 段 1 · 15s

[subject_definitions]
Image 1 = CHR-001 (A); Image 2 = SCN-001 (B).
<Subject 1> is A, Ye Fei: a young man with a short black hair.
<Subject 2> is B, The location: a bamboo grove in morning mist.
Role: Image 1 locks the appearance of <Subject 1>.

[summary]
[reference generation] ye fei trains.

[retention_analysis]
<Subject 1>: fully_preserved

[detailed_description]
Stylized game CG.
Staged in <Subject 2>.
[Shot 1] A medium shot of <Subject 1>, standing in mist.
<Picture 1> is the first frame of [Shot 1], from the previous segment's last frame.
[Shot 2] At 00:05.000, the camera cuts to a close shot of <Subject 1>, gripping a sword. He says: <d>[Chinese] 签了它，我们两清。</d>
[Shot 3] At 00:10.000, the camera cuts to a close shot of <Subject 1>, lowering the blade.

[overall_soundscape]
wind and distant bamboo rustling

[non_diegetic_music]
sparse low strings
"""

H3_SAMPLE_NA = H3_SAMPLE.replace("sparse low strings", "N/A")
H3_SAMPLE_EMPTY_MUSIC = H3_SAMPLE.replace("sparse low strings", "")

H3_TWO_SEG = H3_SAMPLE + """
## 段 2 · 15s

[subject_definitions]
Image 1 = CHR-001 (A).
<Subject 1> is A, Ye Fei: a young man with a short black hair.
Role: Image 1 locks the appearance of <Subject 1>.

[summary]
[reference generation] ye fei rests.

[retention_analysis]
<Subject 1>: fully_preserved

[detailed_description]
Stylized game CG.
Staged in <Subject 2>.
[Shot 1] A close shot of <Subject 1>, sheathing the sword.
[Shot 2] At 00:05.000, the camera cuts to a medium shot of <Subject 1>, turning away.
[Shot 3] At 00:10.000, the camera cuts to a wide shot of <Subject 1>, leaving the grove.

[overall_soundscape]
wind

[non_diegetic_music]
strings
"""

# 与 build_seedance._selftest 同款样例：seedance25 档输出必须与既有自检断言逐字一致。
H3_25_SAMPLE = """# H3
## 段 1 · 8s

[subject_definitions]
Image 1 = CHR-001 (A); Image 2 = SCN-001 (B).
<Subject 1> is A, Ye Fei: a young man.
<Subject 2> is B, The location: a bamboo grove.
Role: Image 1 locks the appearance of <Subject 1>.

[summary]
[reference generation] ye fei trains.

[retention_analysis]
<Subject 1>: fully_preserved

[detailed_description]
Stylized game CG.
Staged in <Subject 2>.
[Shot 1] A medium shot of <Subject 1>, standing in mist.
[Shot 2] At 00:04.000, the camera cuts to a close shot of <Subject 1>, gripping a sword.

[overall_soundscape]
wind

[non_diegetic_music]
strings
"""


def _adapt20(text=H3_SAMPLE, **kw):
    return build_seedance.adapt(text, 7, "seedance20", **kw)


def test_seedance20_header_and_usage_block():
    text, err = _adapt20()
    assert not err, err
    assert "# 第 7 章 · Seedance 2.0 提示词（由 H3 编译稿确定性适配）" in text
    assert "> 用法：按段复制 `### 提示词` 下的正文到 Seedance 2.0；参考图按 `@图片N` 顺序上传，" in text
    assert "> 全部走参考图（全模态参考）模式，不要标首帧/尾帧；每段时长按段头 Xs 填写接口 duration 参数。" in text
    assert "## 段 1 · 15s" in text


def test_seedance20_reference_section_literal():
    text, err = _adapt20()
    assert not err, err
    assert "### 参考图" in text
    assert "@图片1 = Ye Fei（a young man with a short black hair.）" in text
    assert "@图片2 = The location（a bamboo grove in morning mist.）" in text
    # 资产映射行与 Subject 行同号 → 不重复渲染，H3 内部资产号不外泄
    assert "CHR-001" not in text and "SCN-001" not in text
    assert "Role:" not in text


def test_seedance20_prompt_section_literal():
    text, err = _adapt20()
    assert not err, err
    assert "### 提示词" in text
    assert "Stylized game CG." in text
    assert "Staged in @图片2." in text
    assert "镜头1：A medium shot of Ye Fei（@图片1）, standing in mist." in text
    assert "镜头2：a close shot of Ye Fei（@图片1）, gripping a sword. " \
           "He says: {签了它，我们两清。}" in text
    assert "<wind and distant bamboo rustling>" in text
    assert "（sparse low strings）" in text


def test_seedance20_dialogue_braces_verbatim():
    text, err = _adapt20()
    assert not err, err
    m = re.search(r"\{([^{}]*)\}", text)
    assert m, text
    assert m.group(1).strip() == "签了它，我们两清。"


def test_seedance20_quoted_dialogue_converted_to_braces():
    quoted = H3_SAMPLE.replace(
        "He says: <d>[Chinese] 签了它，我们两清。</d>",
        'He says: "签了它，我们两清。"')
    text, err = _adapt20(quoted)
    assert not err, err
    assert 'says: {签了它，我们两清。}' in text


def test_seedance20_at_cut_prefix_stripped_variants():
    variant = H3_SAMPLE.replace(
        "At 00:05.000, the camera cuts to a close shot",
        "At 00:05.000, the shot cuts to a close shot")
    text, err = _adapt20(variant)
    assert not err, err
    assert "At 00:" not in text
    assert "镜头2：a close shot of Ye Fei（@图片1）" in text


def test_seedance20_constraints_section_and_separator():
    text, err = _adapt20()
    assert not err, err
    assert "【约束】" in text
    assert "1. 全程无字幕、无文字叠加、无水印" in text
    assert "2. 禁止出现外形、着装、配饰完全一致的人物" in text
    assert "3. 人物与 @图片N 形象保持一致，不得变形" in text
    assert text.rstrip().endswith("---")


def test_seedance20_multi_segment():
    text, err = _adapt20(H3_TWO_SEG)
    assert not err, err
    assert "## 段 1 · 15s" in text and "## 段 2 · 15s" in text
    assert text.count("\n---\n") == 2


def test_seedance20_forbidden_h3_elements():
    text, err = _adapt20(H3_TWO_SEG)
    assert not err, err
    for forbidden in ("<d>", "</d>", "<Subject", "<Picture", "@Image",
                      "At 00:", "Shot 1 [", "Shot 2 [", "Total duration",
                      "Aspect ratio", "first frame"):
        assert forbidden not in text, forbidden
    assert not re.search(r"\(S\d", text), text


def test_seedance20_names_param_overrides_inner_names():
    text, err = _adapt20(names={1: "叶飞"})
    assert not err, err
    assert "@图片1 = 叶飞（a young man with a short black hair.）" in text
    assert "镜头1：A medium shot of 叶飞（@图片1）, standing in mist." in text


def test_seedance20_names_none_falls_back_to_inner_names():
    text, err = _adapt20()
    assert not err, err
    assert "@图片1 = Ye Fei（a young man with a short black hair.）" in text


def test_seedance20_music_na_or_empty_not_rendered():
    text, err = _adapt20(H3_SAMPLE_NA)
    assert not err, err
    assert not re.search(r"(?m)^（.+）$", text), text
    assert "<wind and distant bamboo rustling>" in text
    text2, err2 = _adapt20(H3_SAMPLE_EMPTY_MUSIC)
    assert not err2, err2
    assert not re.search(r"(?m)^（.+）$", text2), text2


def test_seedance20_error_paths():
    text, err = build_seedance.adapt("没有段头", 1, "seedance20")
    assert text == "" and "没有 `## 段 N · Xs` 段头" in err
    seg_no_shot = "## 段 1 · 8s\n\n[subject_definitions]\nImage 1 = CHR-001 (A).\n"
    text, err = build_seedance.adapt(seg_no_shot, 1, "seedance20")
    assert text == "" and "段 1 没有 `[Shot N]` 镜头行" in err
    text, err = build_seedance.adapt(H3_SAMPLE, 1, "seedance30")
    assert text == "" and err == "只支持 Seedance 2.5 / 2.0（收到 'seedance30'）"


def test_seedance25_regression_verbatim():
    text, err = build_seedance.adapt(H3_25_SAMPLE, 1)
    assert not err, err
    assert "# 第 1 章 · Seedance 2.5 提示词（由 H3 编译稿确定性适配）" in text
    assert "Shot 1 [0:00-0:04]" in text
    assert "Shot 2 [0:04-0:08]" in text
    assert "@Image1" in text and "@Image2" in text
    assert "Ye Fei (@Image1)" in text
    assert "Scene: " in text
    assert "Sound: wind" in text
    assert "Music: strings" in text
    assert "Total duration: 8 seconds. Aspect ratio: 16:9." in text
    assert "Role:" not in text


def test_seedance25_ignores_names_param():
    base, err1 = build_seedance.adapt(H3_25_SAMPLE, 1)
    with_names, err2 = build_seedance.adapt(
        H3_25_SAMPLE, 1, "seedance25", "16:9", {1: "叶飞"})
    assert not err1 and not err2
    assert with_names == base