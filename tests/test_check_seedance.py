"""check_seedance 机检用例：干净稿零告警 + 七项检查逐项命中正反例 + 降级/边界/CLI 退出码。

样例稿复用 check_seedance.GOOD（Studio 中文卡编译产物字面结构），
机检判据以 docs/seedance-protocol.md §四「交付级机检（七项）」为准。
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_seedance as cs  # noqa: E402


# ---------- 干净稿：零 FAIL 零 WARN ----------

def test_clean_draft_no_issues():
    assert cs.seedance_issues(cs.GOOD, cs.DIALOGUES) == []


def test_clean_draft_without_dialogues_skips_reconciliation():
    assert cs.seedance_issues(cs.GOOD) == []


def test_empty_dialogue_list_skips_reconciliation():
    assert cs.seedance_issues(cs.GOOD, []) == []


# ---------- 检查 1：H3 标记残留（FAIL，逐模式命中） ----------

@pytest.mark.parametrize("residue, expect", [
    ("<d>回家</d>", "<d>"),
    ("</d>", "</d>"),
    ("<Subject 1>", "<Subject"),
    ("<Picture 2>", "<Picture"),
    ("(S1)", "(S1)"),
    ("(S12)", "(S12)"),
    ("@Image1", "@Image1"),
    ("At 00:04.500", "At 00:0"),
    ("Shot 1 [00:00-00:04]", "Shot 1 ["),
])
def test_h3_residue_each_pattern_fails(residue, expect):
    text = cs.GOOD.replace("Cut to the courtyard gate",
                           "Cut to the courtyard gate " + residue)
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    fails = [m for lv, m in issues if lv == "FAIL"]
    assert len(fails) == 1, f"残留应恰好一条 FAIL，实际：{issues}"
    assert expect in fails[0]


# ---------- 检查 2：台词逐字对账（FAIL，双向） ----------

def test_dialogue_not_in_list_fails_both_directions():
    issues = cs.seedance_issues(cs.GOOD, ["她回来了"])
    fails = " ".join(m for lv, m in issues if lv == "FAIL")
    assert "台词对账失败" in fails and "她终于回来了" in fails
    assert "漏台词" in fails and "她回来了" in fails


def test_missing_entry_in_list_fails():
    issues = cs.seedance_issues(cs.GOOD, ["她终于回来了", "谁在那里"])
    fails = " ".join(m for lv, m in issues if lv == "FAIL")
    assert "漏台词" in fails and "谁在那里" in fails
    assert "台词对账失败" not in fails


# ---------- 检查 3：引用未声明图号（FAIL） ----------

def test_undeclared_image_fails():
    text = cs.GOOD.replace("moss creeping over the stone lintel",
                           "moss creeping over the stone lintel @图片3")
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    fails = " ".join(m for lv, m in issues if lv == "FAIL")
    assert "@图片3" in fails and "参考图" in fails


def test_all_declared_images_pass():
    # 正文引用的编号全部在 ### 参考图 声明 → 不报
    assert cs.seedance_issues(cs.GOOD, cs.DIALOGUES) == []


# ---------- 检查 4：「【」字幕风险（WARN） ----------

def test_bracket_outside_constraint_head_warns_only():
    text = cs.GOOD.replace("Cut to the courtyard gate",
                           "Cut to the courtyard gate, a wet sign reads 【危险】")
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    assert not [m for lv, m in issues if lv == "FAIL"]
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "字幕风险" in warns and "【" in warns


# ---------- 检查 5：字数双口径（WARN，分别计数） ----------

def test_chinese_chars_over_500_warns():
    text = cs.GOOD.replace("（low cello theme, melancholic, sparse）",
                           "雨夜长街灯影摇曳" * 75 + "\n（low cello theme, melancholic, sparse）")
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    assert not [m for lv, m in issues if lv == "FAIL"]
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "中文字符" in warns and "500" in warns
    assert "英文词" not in warns


def test_english_words_over_1000_warns():
    text = cs.GOOD.replace("Cinematic urban drama",
                           " ".join(["word"] * 1001) + " Cinematic urban drama")
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    assert not [m for lv, m in issues if lv == "FAIL"]
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "英文词" in warns and "1000" in warns
    assert "中文字符" not in warns


# ---------- 检查 6：约束段（WARN） ----------

def test_missing_constraint_section_warns():
    text = cs.GOOD[:cs.GOOD.index(cs.CONSTRAINT_HEAD)] + "\n---\n"
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    assert not [m for lv, m in issues if lv == "FAIL"]
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "缺【约束】段" in warns


def test_constraint_without_no_subtitle_warns():
    text = cs.GOOD.replace("1. 全程无字幕、无文字叠加、无水印", "1. 全程无文字叠加、无水印")
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    assert not [m for lv, m in issues if lv == "FAIL"]
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "无字幕" in warns


# ---------- 检查 7：格式行/画风行与项目配置 ----------

def test_missing_style_row_fails():
    issues = cs.seedance_issues(cs.GOOD.replace("画风：", "风格："), cs.DIALOGUES)
    fails = " ".join(m for lv, m in issues if lv == "FAIL")
    assert "缺「画风：" in fails


def test_format_ratio_must_match_config():
    issues = cs.seedance_issues(cs.GOOD, cs.DIALOGUES, expected_ratio="9:16")
    fails = " ".join(m for lv, m in issues if lv == "FAIL")
    assert "项目配置" in fails and "9:16" in fails


def test_format_resolution_must_match_config():
    issues = cs.seedance_issues(cs.GOOD, cs.DIALOGUES, expected_resolution="1080p")
    fails = " ".join(m for lv, m in issues if lv == "FAIL")
    assert "分辨率" in fails


def test_ratio_outside_format_row_warns():
    text = cs.GOOD.replace("moss creeping over the stone lintel",
                           "moss creeping over the stone lintel, 9:16 竖构图")
    issues = cs.seedance_issues(text, cs.DIALOGUES)
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "格式行之外" in warns


def test_format_duration_mismatch_warns():
    issues = cs.seedance_issues(cs.GOOD.replace("格式：8 秒", "格式：9 秒"), cs.DIALOGUES)
    warns = " ".join(m for lv, m in issues if lv == "WARN")
    assert "与段头" in warns


# ---------- 检查 3 多段口径：每段各自核对参考图声明 ----------

def test_multi_segment_image_scope_is_per_segment():
    text = cs.GOOD + "\n## 段 2 · 6s\n\n### 参考图\n@图片3 = 群演\n\n### 提示词\n格式：6 秒｜16:9 横构图｜720p\n画风：风格化CG。\n镜头1：@图片3 入画。\n<脚步>\n\n【约束】\n1. 全程无字幕\n\n---\n"
    assert cs.seedance_issues(text, cs.DIALOGUES) == []


# ---------- 非 2.0 档降级：仅 H3 残留 WARN ----------

def test_degraded_model_clean_draft_is_empty():
    assert cs.seedance_issues(cs.GOOD, cs.DIALOGUES, "seedance25") == []


def test_degraded_model_residue_warns_but_no_fail():
    issues = cs.seedance_issues("Night rain. <d>回家吧</d> The man (S1) turns around.",
                                None, "seedance25")
    assert issues and all(lv == "WARN" for lv, _ in issues)
    warns = " ".join(m for _, m in issues)
    assert "<d>" in warns and "(S1)" in warns


# ---------- 输入非法：空 issues，不抛异常 ----------

@pytest.mark.parametrize("bad_text", [None, "", "   \n\t", 12345])
def test_invalid_text_returns_empty(bad_text):
    assert cs.seedance_issues(bad_text) == []


def test_unknown_model_and_bad_dialogues_type_returns_empty():
    assert cs.seedance_issues(cs.GOOD, None, "minimax") == []
    assert cs.seedance_issues(cs.GOOD, "not-a-list") == []


# ---------- 内置自检与 CLI 退出码 ----------

def test_self_test_passes(capsys):
    assert cs.main(["--self-test"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_main_exit_codes(tmp_path, capsys):
    good = tmp_path / "ep-001.seedance.md"
    good.write_text(cs.GOOD, encoding="utf-8")
    assert cs.main([str(good)]) == 0

    bad = tmp_path / "bad.seedance.md"
    bad.write_text(cs.GOOD.replace("镜头1：", "镜头1：Shot 1 [00:00-00:04] "),
                   encoding="utf-8")
    assert cs.main([str(bad)]) == 1
    assert "[FAIL]" in capsys.readouterr().out

    assert cs.main([str(tmp_path / "missing.md")]) == 2
    assert "读文件失败" in capsys.readouterr().err


def test_main_clean_draft_prints_ok(tmp_path, capsys):
    f = tmp_path / "ep-002.seedance.md"
    f.write_text(cs.GOOD, encoding="utf-8")
    assert cs.main([str(f), "--video-model", "seedance20"]) == 0
    assert "OK" in capsys.readouterr().out


def test_main_warn_only_returns_zero(tmp_path):
    f = tmp_path / "warn-only.seedance.md"
    f.write_text(cs.GOOD[:cs.GOOD.index(cs.CONSTRAINT_HEAD)] + "\n---\n", encoding="utf-8")
    assert cs.main([str(f)]) == 0