# no-self-test：库文件，剧目生命周期无独立 CLI；判据由 tests/test_studio_drama_lifecycle.py 覆盖
"""Local drama lifecycle: strict identities and recoverable deletion."""

import json
import os
import re
import time
import uuid

import drama_core as core


def key(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def projects_dir(root):
    target = os.path.join(root, "projects")
    if os.path.dirname(key(target)) != key(root):
        raise ValueError("剧目目录必须位于工作区的 projects 内")
    return target


def new_project_path(root, name):
    if (not name or name in (".", "..") or name.startswith(".") or
            name != name.strip(" .") or len(name) > 80 or
            re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or
            re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.I)):
        raise ValueError("请输入有效的剧目名称（最多 80 字，不含路径或特殊字符）")
    target = os.path.join(projects_dir(root), name)
    if os.path.dirname(key(target)) != key(projects_dir(root)):
        raise ValueError("剧目目录无效")
    return target


def existing_project(root, path):
    # Never resolve an unknown path to the active project for a destructive action.
    if not path or not os.path.isabs(path):
        raise ValueError("请选择要删除的剧目")
    target = os.path.abspath(path)
    if (os.path.dirname(key(target)) != key(projects_dir(root)) or
            os.path.islink(target) or key(target) != os.path.normcase(target)):
        raise ValueError("只能删除 projects 中的独立剧目目录")
    if not os.path.isdir(target):
        raise FileNotFoundError("剧目已不存在，请刷新列表")
    return target


def trash_dir(root):
    target = os.path.join(root, ".studio-trash")
    if os.path.dirname(key(target)) != key(root) or os.path.islink(target):
        raise ValueError("本地回收目录无效")
    return target


def recycle(root, path, confirm_name):
    target = existing_project(root, path)
    name = os.path.basename(target)
    if confirm_name != name:
        raise ValueError("输入的剧目名称不匹配")
    trash_id = uuid.uuid4().hex
    item = os.path.join(trash_dir(root), trash_id)
    os.makedirs(item)
    metadata = {"id": trash_id, "name": name, "original_path": target, "deleted_at": time.time()}
    metadata_path = os.path.join(item, "manifest.json")
    core.write_atomic(metadata_path, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    try:
        os.rename(target, os.path.join(item, "project"))
    except OSError:
        os.remove(metadata_path)
        os.rmdir(item)
        raise
    return metadata


def recycle_many(root, paths, confirm_count):
    """{"requested": int, "deleted": [{"path","name","trash_id"}],
        "skipped": [{"path","error"}]}"""
    if not isinstance(paths, list) or not paths:
        raise ValueError("请选择要删除的剧目")
    for path in paths:
        if not isinstance(path, str) or not path:
            raise ValueError("剧目路径无效")
    unique = []
    seen = set()
    for path in paths:
        identity = key(path)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(path)
    if not unique:
        raise ValueError("请选择要删除的剧目")
    if isinstance(confirm_count, bool) or not isinstance(confirm_count, int) or confirm_count != len(unique):
        raise ValueError("确认数量与所选剧目数量不一致")

    deleted = []
    skipped = []
    # A single bad item must not abort the batch: every failure degrades to skipped.
    for path in unique:
        try:
            target = existing_project(root, path)
            metadata = recycle(root, path, os.path.basename(target))
        except Exception as error:
            skipped.append({"path": path, "error": str(error)})
            continue
        deleted.append({"path": target, "name": metadata["name"], "trash_id": metadata["id"]})
    return {"requested": len(unique), "deleted": deleted, "skipped": skipped}


def restore(root, trash_id):
    if not re.fullmatch(r"[0-9a-f]{32}", str(trash_id or "")):
        raise ValueError("回收记录无效")
    item = os.path.join(trash_dir(root), trash_id)
    source = os.path.join(item, "project")
    if (os.path.dirname(key(item)) != key(trash_dir(root)) or
            os.path.dirname(key(source)) != key(item) or os.path.islink(source)):
        raise ValueError("回收记录目录无效")
    if not os.path.isdir(source):
        raise FileNotFoundError("剧目已恢复或回收记录不存在")
    metadata_path = os.path.join(item, "manifest.json")
    with open(metadata_path, "r", encoding="utf-8") as stream:
        metadata = json.load(stream)
    target = new_project_path(root, metadata["name"])
    if key(target) != key(metadata["original_path"]):
        raise ValueError("回收记录的原始目录无效")
    if os.path.lexists(target):
        raise FileExistsError("已有同名剧目，请先处理同名剧目后恢复")
    os.rename(source, target)
    # Retain the receipt so an interrupted response remains auditable.
    return target
