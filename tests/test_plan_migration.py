# -*- coding: utf-8 -*-
"""C-MIGRATE@1：plan_migration.ensure_migrated 惰性迁移编排测试。"""

import glob
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import drama_format  # noqa: E402
from server.core import plan_migration  # noqa: E402


def _write(path: str, text: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _script_text(ep: int, title: str, hook: str) -> str:
    """旧集口径剧本样张（与存量产物同形）：集标题行 + 场景/旁白/台词 + 集末钩子。
    旁白行含「第 N 集」字样，用于验证行首标题模式不伤正文。"""
    return (
        "## 第 %d 集 · %s\n\n【场景】竹林 · 日 · 外\n\n"
        "（旁白）这是第 %d 集的开场。\n\n林晚：拔剑。\n\n"
        "【集末钩子】%s\n" % (ep, title, ep, hook)
    )


def _chapter_script_text(ep: int, title: str, hook: str) -> str:
    """内容裁决后的章口径形态：仅标题行「集→章」与钩子标记替换，其余逐字保留。"""
    return (
        "## 第 %d 章 · %s\n\n【场景】竹林 · 日 · 外\n\n"
        "（旁白）这是第 %d 集的开场。\n\n林晚：拔剑。\n\n"
        "【章末钩子】%s\n" % (ep, title, ep, hook)
    )


def _ep(ep: int, chapters=None, chapter=None) -> dict:
    """旧 v2 计划条目最小形状：默认带 source_spans 归组；chapter 非空时走
    条目级 chapter 字段归组（无 source_spans 的旧集口径）。"""
    item = {"ep": ep, "episode_id": "EP-%03d" % ep, "title": "旧第 %d 集" % ep}
    if chapter is not None:
        item["chapter"] = chapter
    else:
        item["source_spans"] = [
            {"chapter": ch, "start_line": 1, "end_line": 2} for ch in (chapters or [])
        ]
    return item


def _legacy_plan(episodes) -> dict:
    return {
        "schema_version": 2,
        "plan_id": "legacy",
        "revision": 1,
        "status": "approved",
        "episodes": episodes,
    }


def _project_with_plan(tmp_path, episodes, with_source=True) -> str:
    project = str(tmp_path)
    if with_source:
        _write(os.path.join(project, "00-原著全文.txt"),
               "第一章 试炼\n少年出门。\n第二章 出山\n少年下山。\n")
    _write(os.path.join(project, "episode_plan.json"),
           json.dumps(_legacy_plan(episodes), ensure_ascii=False))
    return project


# 规则 1：chapter_plan.json 已存在 → already 短路，旧产物不被触碰
def test_already_migrated_short_circuit(tmp_path):
    project = str(tmp_path)
    _write(os.path.join(project, "chapter_plan.json"), "{}")
    _write(os.path.join(project, "scripts", "ep-001.md"), "旧剧本")

    result = plan_migration.ensure_migrated(project)

    assert result == {"migrated": False, "renamed": [], "archived": [],
                      "skipped": "already"}
    assert os.path.isfile(os.path.join(project, "scripts", "ep-001.md"))
    assert not os.path.exists(os.path.join(project, ".archive"))


# 规则 2：无旧计划且无旧剧本产物 → no_plan 短路
def test_no_plan_no_artifacts_short_circuit(tmp_path):
    result = plan_migration.ensure_migrated(str(tmp_path))

    assert result == {"migrated": False, "renamed": [], "archived": [],
                      "skipped": "no_plan"}
    assert not os.path.exists(os.path.join(str(tmp_path), ".archive"))


def test_utf8_bom_inputs_migrate_without_poisoning_new_artifacts(tmp_path):
    project = str(tmp_path)
    plan = json.dumps(_legacy_plan([_ep(1, chapter=1)]), ensure_ascii=False)
    source = "第一章 试炼\n少年出门。\n"
    script = _script_text(1, "试炼", "门开了")
    for rel, text in (
        ("episode_plan.json", plan),
        ("00-原著全文.txt", source),
        ("scripts/ep-001.md", script),
    ):
        path = os.path.join(project, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
            f.write(text)

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    assert os.path.isfile(os.path.join(project, "chapter_plan.json"))
    assert _read_text(os.path.join(project, "scripts", "ch-001.md")) == _chapter_script_text(1, "试炼", "门开了")
    with open(os.path.join(project, "chapter_plan.json"), "rb") as f:
        assert not f.read(3) == b"\xef\xbb\xbf"



# 规则 5：一章多集取最小集号改名迁移；剧本内容裁决为章口径；storyboard 同理
def test_min_episode_per_chapter_renamed(tmp_path):
    project = _project_with_plan(tmp_path, [_ep(1, [1]), _ep(2, [1]), _ep(3, [2])])
    _write(os.path.join(project, "scripts", "ep-001.md"),
           _script_text(1, "雨夜夺钥", "剑停在竹前。"))
    _write(os.path.join(project, "scripts", "ep-002.md"),
           _script_text(2, "竹影藏锋", "刀落在她肩头。"))
    _write(os.path.join(project, "scripts", "ep-003.md"),
           _script_text(3, "出山", "他停了。"))
    _write(os.path.join(project, "storyboard", "ep-001.json"), '{"ep": 1}')

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    assert result["skipped"] == ""
    assert "scripts/ch-001.md" in result["renamed"]
    assert "scripts/ch-002.md" in result["renamed"]
    assert "storyboard/ch-001.json" in result["renamed"]
    # ① 改名剧本为章口径：标题行「集→章」+ 钩子标记「集→章」，其余逐字保留
    # （正文旁白里的「第 N 集」字样不动）
    assert _read_text(os.path.join(project, "scripts", "ch-001.md")) == \
        _chapter_script_text(1, "雨夜夺钥", "剑停在竹前。")
    assert _read_text(os.path.join(project, "scripts", "ch-002.md")) == \
        _chapter_script_text(3, "出山", "他停了。")
    # ③ 内容裁决后的章标题可被 drama_format.CH_RE 解析（新链路入口）
    m = drama_format.CH_RE.match(
        _read_text(os.path.join(project, "scripts", "ch-001.md")).splitlines()[0])
    assert m is not None
    assert m.group("num") == "1"
    assert m.group("title") == "雨夜夺钥"
    assert os.path.isfile(os.path.join(project, "storyboard", "ch-001.json"))
    # 章 2 无分镜产物：不造 storyboard/ch-002.json
    assert not os.path.exists(os.path.join(project, "storyboard", "ch-002.json"))
    # scripts/ 下不再残留旧集文件
    assert not glob.glob(os.path.join(project, "scripts", "ep-*.md"))
    # ② 改名剧本的集口径原件归档原样（不替换）
    assert _read_text(os.path.join(project, ".archive", "pre-ch", "ep-001.md")) == \
        _script_text(1, "雨夜夺钥", "剑停在竹前。")
    # 同章其余集产物（章 1 的集 2）归档
    assert ".archive/pre-ch/ep-002.md" in result["archived"]
    # 新计划已落盘且为合法 JSON 对象（结构由 chapter_plan.migrate_legacy_plan 保证）
    with open(os.path.join(project, "chapter_plan.json"), encoding="utf-8") as f:
        assert isinstance(json.load(f), dict)


# 规则 5：同章其余集产物（文件与整目录）copy2/移动归档后进 .archive/pre-ch/，
# 原件 episode_plan.json 保留
def test_same_chapter_other_episodes_archived(tmp_path):
    project = _project_with_plan(tmp_path, [_ep(1, [1]), _ep(2, [1])])
    _write(os.path.join(project, "scripts", "ep-001.md"),
           _script_text(1, "雨夜夺钥", "剑停在竹前。"))
    _write(os.path.join(project, "scripts", "ep-002.md"),
           _script_text(2, "竹影藏锋", "刀落在她肩头。"))
    _write(os.path.join(project, "storyboard", "ep-002.json"), '{"segments": []}')
    _write(os.path.join(project, "media", "ep-002", "key.png"), "PNG")

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    assert ".archive/pre-ch/ep-002.md" in result["archived"]
    assert os.path.isfile(os.path.join(project, ".archive", "pre-ch", "ep-002.md"))
    # ② 归档副本保持集口径原样（不替换）
    assert _read_text(os.path.join(project, ".archive", "pre-ch", "ep-002.md")) == \
        _script_text(2, "竹影藏锋", "刀落在她肩头。")
    assert not os.path.exists(os.path.join(project, "scripts", "ep-002.md"))
    # 同章其余集的 storyboard 文件与 media 整目录均归档且内容不丢
    assert ".archive/pre-ch/ep-002.json" in result["archived"]
    assert os.path.isfile(os.path.join(project, ".archive", "pre-ch", "ep-002.json"))
    assert ".archive/pre-ch/ep-002" in result["archived"]
    assert os.path.isfile(os.path.join(project, ".archive", "pre-ch", "ep-002", "key.png"))
    assert not os.path.exists(os.path.join(project, "storyboard", "ep-002.json"))
    assert not os.path.exists(os.path.join(project, "media", "ep-002"))
    assert ".archive/pre-ch/episode_plan.json" in result["archived"]
    assert os.path.isfile(os.path.join(project, "episode_plan.json"))


# 规则 5 扩展形态：storyboard/ 与 prompts/fidelity/previs 文件改名；
# media/ 与 deliver/ 整目录 os.replace 改名
def test_extended_artifact_shapes_renamed(tmp_path):
    project = _project_with_plan(tmp_path, [_ep(1, [1]), _ep(2, [2])])
    _write(os.path.join(project, "scripts", "ep-001.md"),
           _script_text(1, "雨夜夺钥", "剑停在竹前。"))
    _write(os.path.join(project, "scripts", "ep-002.md"),
           _script_text(2, "竹影藏锋", "刀落在她肩头。"))
    _write(os.path.join(project, "storyboard", "ep-001.json"), '{"segments": []}')
    _write(os.path.join(project, "prompts", "ep-001.md"), "提示词骨架")
    _write(os.path.join(project, "fidelity", "ep-001.json"), "{}")
    _write(os.path.join(project, "previs", "ep-001.md"), "预演稿")
    _write(os.path.join(project, "media", "ep-001", "key.png"), "PNG")
    _write(os.path.join(project, "deliver", "ep-001_jianying", "draft_info.json"), "{}")

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    for rel in ("storyboard/ch-001.json", "prompts/ch-001.md",
                "fidelity/ch-001.json", "previs/ch-001.md"):
        assert rel in result["renamed"]
        assert os.path.isfile(os.path.join(project, *rel.split("/")))
    assert "media/ch-001" in result["renamed"]
    assert "deliver/ch-001_jianying" in result["renamed"]
    # 整目录改名后新目录内容完整、原目录不存在
    assert os.path.isfile(os.path.join(project, "media", "ch-001", "key.png"))
    assert os.path.isfile(os.path.join(project, "deliver", "ch-001_jianying",
                                       "draft_info.json"))
    assert not os.path.exists(os.path.join(project, "media", "ep-001"))
    assert not os.path.exists(os.path.join(project, "deliver", "ep-001_jianying"))


# 无 source_spans 的旧集按条目自身 chapter 字段归组
def test_no_source_spans_grouped_by_item_chapter(tmp_path):
    project = _project_with_plan(
        tmp_path, [_ep(1, chapter=1), _ep(2, chapter=1), _ep(3, chapter=2)])
    _write(os.path.join(project, "scripts", "ep-001.md"),
           _script_text(1, "雨夜夺钥", "剑停在竹前。"))
    _write(os.path.join(project, "scripts", "ep-002.md"),
           _script_text(2, "竹影藏锋", "刀落在她肩头。"))
    _write(os.path.join(project, "scripts", "ep-003.md"),
           _script_text(3, "出山", "他停了。"))

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    assert "scripts/ch-001.md" in result["renamed"]
    assert "scripts/ch-002.md" in result["renamed"]
    assert _read_text(os.path.join(project, "scripts", "ch-001.md")) == \
        _chapter_script_text(1, "雨夜夺钥", "剑停在竹前。")
    assert _read_text(os.path.join(project, "scripts", "ch-002.md")) == \
        _chapter_script_text(3, "出山", "他停了。")
    assert ".archive/pre-ch/ep-002.md" in result["archived"]


# 幂等重入：第二次触发 already 短路，归档目录与新计划均无二次改动
def test_idempotent_reentry(tmp_path):
    project = _project_with_plan(tmp_path, [_ep(1, [1]), _ep(2, [1])])
    _write(os.path.join(project, "scripts", "ep-001.md"),
           _script_text(1, "雨夜夺钥", "剑停在竹前。"))
    _write(os.path.join(project, "scripts", "ep-002.md"),
           _script_text(2, "竹影藏锋", "刀落在她肩头。"))

    first = plan_migration.ensure_migrated(project)
    assert first["migrated"] is True
    archive_before = sorted(os.listdir(os.path.join(project, ".archive", "pre-ch")))
    plan_before = _read_text(os.path.join(project, "chapter_plan.json"))

    second = plan_migration.ensure_migrated(project)

    assert second == {"migrated": False, "renamed": [], "archived": [],
                      "skipped": "already"}
    assert sorted(os.listdir(os.path.join(project, ".archive", "pre-ch"))) == archive_before
    assert _read_text(os.path.join(project, "chapter_plan.json")) == plan_before


# 规则 4 分支：00-原著全文.txt 缺失 → source_text 用空串，迁移照常完成
def test_missing_source_text_still_migrates(tmp_path):
    project = _project_with_plan(tmp_path, [_ep(1, [1])], with_source=False)
    _write(os.path.join(project, "scripts", "ep-001.md"), "EP1 剧本")

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    assert "scripts/ch-001.md" in result["renamed"]
    assert os.path.isfile(os.path.join(project, "chapter_plan.json"))


# 无旧计划的散落旧产物：全形态保护性归档，不写计划（fallback 交调用方兜底）
def test_orphan_artifacts_archived_without_plan(tmp_path):
    project = str(tmp_path)
    _write(os.path.join(project, "scripts", "ep-001.md"), "孤儿剧本")
    _write(os.path.join(project, "storyboard", "ep-001.json"), "{}")
    _write(os.path.join(project, "media", "ep-001", "key.png"), "PNG")

    result = plan_migration.ensure_migrated(project)

    assert result["migrated"] is True
    assert result["skipped"] == ""
    assert ".archive/pre-ch/ep-001.md" in result["archived"]
    assert ".archive/pre-ch/ep-001.json" in result["archived"]
    assert ".archive/pre-ch/ep-001" in result["archived"]
    assert os.path.isfile(os.path.join(project, ".archive", "pre-ch", "ep-001.md"))
    assert os.path.isfile(os.path.join(project, ".archive", "pre-ch", "ep-001.json"))
    assert os.path.isfile(os.path.join(project, ".archive", "pre-ch", "ep-001", "key.png"))
    assert not os.path.exists(os.path.join(project, "chapter_plan.json"))