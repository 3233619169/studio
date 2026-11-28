# -*- coding: utf-8 -*-
"""旧「集」口径产物 → 新「章」口径的读路径惰性迁移（C-MIGRATE@1，R4）。

三个读路径入口（chapter-plan 读端点、script 剧本列表端点、chapter_catalog.load_catalog）
在返回前调用 ensure_migrated(project_dir)；调用点以 try/except Exception 包裹——迁移
失败只记 warning，不阻断读路径（契约冻结语义）。

红线：全程 shutil.copy2 归档 + os.replace 原子改名/原子写盘，绝不 unlink 用户产物；
幂等策略 = chapter_plan.json 存在即短路，重复触发无副作用。改名剧本附带内容格式裁决
（集口径标题行/钩子标记 → 章口径，其余逐字保留），归档副本一律集口径原样。改名产物
形态全表见 _LEGACY_SHAPES（scripts/storyboard 含 prompts/fidelity/previs
及 media/、deliver/ 整目录 os.replace 改名）。旧 model/ 已整体下线，本迁移不再认它。
"""

import glob
import json
import os
import re
import shutil

from studio_core import chapter_plan  # C-CHAPTER-PLAN@1 migrate_legacy_plan

CHAPTER_PLAN_FILE = "chapter_plan.json"
LEGACY_PLAN_FILE = "episode_plan.json"
SOURCE_FILE = "00-原著全文.txt"
ARCHIVE_REL = ".archive/pre-ch"
SCRIPTS_DIR = "scripts"
STORYBOARD_DIR = "storyboard"

# 内容格式裁决（C-MIGRATE@1 补充）：drama_format.CH_RE 只认「## 第 N 章」标题，
# 改名剧本不同步改口径就无法被新链路解析。仅两处确定性替换（标题行取行首模式，
# 正文「第 N 集」字样不动）；归档副本一律集口径原样。分镜 JSON 内容不做裁决。
_EPISODE_TITLE_RE = re.compile(r"(?m)^(\s*##\s*第\s*\d+\s*)集")
_EP_HOOK_MARK = "【集末钩子】"
_CH_HOOK_MARK = "【章末钩子】"

# 规则 5（冻结扩展版）：旧集号产物形态全表 (目录名, 散落 glob 模式, 改名源格式,
# 改名目标格式)。剧本 scripts/ep-NNN.md 改名时做内容格式裁决，其余形态纯改名；
# 同章其余集产物与映射外孤儿产物经同一张表散落归档。media/ 与 deliver/ 为整目录
# os.replace 改名/移动。
_LEGACY_SHAPES = (
    ("scripts", "ep-*.md", "scripts/ep-%03d.md", "scripts/ch-%03d.md"),
    ("storyboard", "ep-*.json", "storyboard/ep-%03d.json", "storyboard/ch-%03d.json"),
    ("prompts", "ep-*.md", "prompts/ep-%03d.md", "prompts/ch-%03d.md"),
    ("fidelity", "ep-*.json", "fidelity/ep-%03d.json", "fidelity/ch-%03d.json"),
    ("previs", "ep-*.md", "previs/ep-%03d.md", "previs/ch-%03d.md"),
    ("media", "ep-*", "media/ep-%03d", "media/ch-%03d"),
    ("deliver", "ep-*_jianying", "deliver/ep-%03d_jianying", "deliver/ch-%03d_jianying"),
)
# 整目录改名形态的源路径前缀（os.replace 目录移动，Windows 上同卷原子）
_DIR_SHAPE_PREFIXES = ("media/", "deliver/")


def _result(migrated, renamed, archived, skipped=""):
    return {
        "migrated": bool(migrated),
        "renamed": list(renamed),
        "archived": list(archived),
        "skipped": skipped,
    }


def _episode_chapters(item: dict) -> list:
    """旧集条目关联的章号（C-CHAPTER-PLAN@1 归组口径）：有 source_spans 取
    spans[].chapter（跨章集返回多个章号）；无 source_spans 按条目自身 chapter
    字段归组。"""
    chapters = []
    for span in item.get("source_spans") or []:
        if not isinstance(span, dict):
            continue
        try:
            chapter = int(span.get("chapter"))
        except (TypeError, ValueError):
            continue
        if chapter > 0 and chapter not in chapters:
            chapters.append(chapter)
    if chapters:
        return chapters
    try:
        chapter = int(item.get("chapter"))
    except (TypeError, ValueError):
        return []
    return [chapter] if chapter > 0 else []


def _copy_to_archive(path: str, archive_dir: str, archived: list) -> str:
    """shutil.copy2 保真复制进归档；归档副本已存在时跳过（迁移重入幂等）。"""
    name = os.path.basename(path)
    dest = os.path.join(archive_dir, name)
    if not os.path.isfile(dest):
        shutil.copy2(path, dest)
    archived.append(ARCHIVE_REL + "/" + name)
    return dest


def _move_to_archive(path: str, archive_dir: str, archived: list) -> None:
    """保真归档后原产物移入归档目录：文件走 copy2 + os.replace（同卷原子移动）；
    目录整目录 os.replace 移动即归档（原子、无丢失窗口，绝不 unlink 用户产物）。
    归档已有同名目录且源仍在时抛错交调用点 warning——那是人工异常态，不能装成功。"""
    name = os.path.basename(path)
    dest = os.path.join(archive_dir, name)
    if os.path.isdir(path) and not os.path.isfile(path):
        if os.path.exists(dest):
            raise OSError("归档目录已存在同名目录，无法移入归档：%s" % dest)
        os.replace(path, dest)
        archived.append(ARCHIVE_REL + "/" + name)
        return
    _copy_to_archive(path, archive_dir, archived)
    os.replace(path, dest)


def _write_plan(project_dir: str, plan: dict) -> None:
    """C-STORE@1：计划落盘一律临时文件 + os.replace 原子替换。"""
    path = os.path.join(project_dir, CHAPTER_PLAN_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _retitle_script_text(text: str) -> str:
    """集口径剧本 → 章口径的确定性内容裁决：标题行 `## 第 N 集` → `## 第 N 章`
    （仅行首标题模式）与 `【集末钩子】` → `【章末钩子】`；其余内容逐字保留。"""
    text = _EPISODE_TITLE_RE.sub(r"\g<1>章", text)
    return text.replace(_EP_HOOK_MARK, _CH_HOOK_MARK)


def _write_script(path: str, text: str) -> None:
    """迁移改写的剧本写盘走临时文件 + os.replace 原子替换（与 _write_plan 同纪律）。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def _scan_legacy_artifacts(project_dir: str) -> list:
    """项目里现存全部旧集号产物（文件与目录），按形态全表扫描并排序。"""
    found = set()
    for dir_name, pattern, _src_fmt, _dst_fmt in _LEGACY_SHAPES:
        for path in glob.glob(os.path.join(project_dir, dir_name, pattern)):
            if os.path.isdir(path) or os.path.isfile(path):
                found.add(path)
    return sorted(found)


def _renaming_shapes(head: int, chapter: int) -> list:
    """章产物改名映射（规则 5 冻结扩展版）：旧集号 head 的全部形态 → 章号 chapter。
    产出 (旧相对路径, 新相对路径) 列表；media/ 与 deliver/ 为整目录改名。"""
    return [(src_fmt % head, dst_fmt % chapter)
            for _dir_name, _pattern, src_fmt, dst_fmt in _LEGACY_SHAPES]


def _migrate_artifacts(project_dir: str, legacy_plan: dict, archive_dir: str,
                       renamed: list, archived: list) -> None:
    """规则 5（冻结扩展版）：章 N 取最小集号的全部旧集产物 ep-NNN → ch-NNN 改名
    （NNN=章号，文件与整目录同表），剧本 scripts/ep-NNN.md 在改名时做内容格式裁决
    （标题行/钩子标记改章口径，集口径原件原样归档）；同章其余集产物与映射外的散落
    旧产物按形态全表归档后移入 .archive/pre-ch/。目标 ch-NNN 已存在（半迁移残留）
    时先归档目标再改名，保证任何内容不丢。"""
    episodes_by_chapter: dict = {}
    for item in legacy_plan.get("episodes") or []:
        if not isinstance(item, dict):
            continue
        try:
            ep = int(item.get("ep"))
        except (TypeError, ValueError):
            continue
        if ep <= 0:
            continue
        for chapter in _episode_chapters(item):
            episodes_by_chapter.setdefault(chapter, []).append(ep)

    for chapter in sorted(episodes_by_chapter):
        head = min(episodes_by_chapter[chapter])
        for src_rel, dst_rel in _renaming_shapes(head, chapter):
            src = os.path.join(project_dir, *src_rel.split("/"))
            is_dir_shape = src_rel.startswith(_DIR_SHAPE_PREFIXES)
            if is_dir_shape:
                if not os.path.isdir(src):
                    continue
            elif not os.path.isfile(src):
                continue
            dst = os.path.join(project_dir, *dst_rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                # 半迁移残留的章产物也是用户产物：先归档再被改名件覆盖
                _move_to_archive(dst, archive_dir, archived)
            if not is_dir_shape and src_rel.startswith(SCRIPTS_DIR + "/"):
                # 剧本改名 = 内容裁决 + 归档：先写替换后的章口径新文件，再把集口径
                # 原件 copy2 归档后移入归档（副本原样可追溯）。先写后移——中途失败
                # 重入时源仍在原名，改名流程可自愈。
                with open(src, "r", encoding="utf-8-sig") as f:
                    text = f.read()
                _write_script(dst, _retitle_script_text(text))
                _move_to_archive(src, archive_dir, archived)
            else:
                os.replace(src, dst)
            renamed.append(dst_rel)

    # 已改名/已消费集的源产物已被移走；剩余的 ep-* 即同章其余集产物与映射外
    # 孤儿产物（多集文件变体等），按形态全表保护性归档
    for path in _scan_legacy_artifacts(project_dir):
        _move_to_archive(path, archive_dir, archived)


def ensure_migrated(project_dir: str) -> dict:
    """读路径惰性迁移入口（C-MIGRATE@1，规则顺序执行）。

    规则 1 chapter_plan.json 已存在 → skipped="already" 短路；
    规则 2 旧计划与旧剧本产物双缺 → skipped="no_plan"；
    规则 3-6 归档旧计划 → chapter_plan.migrate_legacy_plan 生成新计划 → 章产物
    改名/其余集产物归档 → 原子写 chapter_plan.json。

    任何一步失败抛异常，由调用点 try/except 吞掉并记 warning；下次重入从规则 1/2
    重新判定。返回 {"migrated", "renamed", "archived", "skipped"}。
    """
    # 规则 1
    if os.path.isfile(os.path.join(project_dir, CHAPTER_PLAN_FILE)):
        return _result(False, [], [], "already")

    legacy_plan_path = os.path.join(project_dir, LEGACY_PLAN_FILE)
    legacy_scripts = sorted(glob.glob(os.path.join(project_dir, SCRIPTS_DIR, "ep-*.md")))

    # 规则 2
    if not os.path.isfile(legacy_plan_path) and not legacy_scripts:
        return _result(False, [], [], "no_plan")

    archive_dir = os.path.join(project_dir, *ARCHIVE_REL.split("/"))
    os.makedirs(archive_dir, exist_ok=True)
    renamed: list = []
    archived: list = []

    if os.path.isfile(legacy_plan_path):
        with open(legacy_plan_path, "r", encoding="utf-8-sig") as f:
            legacy_plan = json.load(f)
        if not isinstance(legacy_plan, dict):
            raise ValueError("episode_plan.json 顶层必须是 JSON 对象")

        # 规则 3：只复制归档，episode_plan.json 原件保留（R4 绝不物理删除用户产物）
        _copy_to_archive(legacy_plan_path, archive_dir, archived)

        # 规则 4：原著缺失时用空串，要素字段由 migrate_legacy_plan 留空
        source_text = ""
        source_path = os.path.join(project_dir, SOURCE_FILE)
        if os.path.isfile(source_path):
            with open(source_path, "r", encoding="utf-8-sig") as f:
                source_text = f.read()
        new_plan = chapter_plan.migrate_legacy_plan(legacy_plan, source_text)

        # 规则 5
        _migrate_artifacts(project_dir, legacy_plan, archive_dir, renamed, archived)

        # 规则 6
        _write_plan(project_dir, new_plan)
    else:
        # 无旧计划的散落旧产物无法映射章号：全形态保护性归档；计划缺失交给读路径
        # compute_or_load_chapter_plan 的 build_fallback_plan 兜底（C-API@1）
        for path in _scan_legacy_artifacts(project_dir):
            _move_to_archive(path, archive_dir, archived)

    return _result(True, renamed, archived)