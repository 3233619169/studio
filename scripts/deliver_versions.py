#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_media_provenance.py 覆盖
"""交付成片版本：主路径不变，另存 ``deliver/videos/.versions``，并在清单里留痕。

设计口径：
- 主路径 ``deliver/videos/seg_003_02.mp4`` 仍是前端唯一引用，重出照旧覆盖它；
- 每次真正写盘成功，另存 ``.versions/seg_003_02.v{n}.mp4``，版本号只增不减；
- ``media/ep-XXX/production_manifest.json`` 增加 ``deliver.versions[]``，
  每条记录带成片哈希，以及生成时 ``prompts/ep-XXX.md`` / ``model/ep-XXX.json``
  的路径与哈希，保证从成片能回溯到前置产物；
- 缺前置产物时抛 ``DeliveryPrerequisiteMissing``，调用方据此明确报错，
  不写出 source 为空或哈希为 null 的版本记录；
- 列表与回滚只读/只改这些新增位置，不参与门禁阈值与编译路径。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from typing import Any, Callable, Dict, List, Optional

import media_provenance


VERSION_DIR_NAME = ".versions"
VIDEO_NAME_RE = re.compile(r"^(seg_\d{3}_\d{2}|shot_\d{3}_\d{3})\.mp4$")
VERSION_FILE_RE = re.compile(r"^(.+)\.[v](\d+)\.mp4$")
_LOCK = threading.RLock()


class DeliveryPrerequisiteMissing(ValueError):
    """成片的前置产物（分集提示词 / 模型清单）缺失。"""


def parse_video_name(filename: str) -> Optional[Dict[str, Any]]:
    """``seg_003_02.mp4`` / ``shot_003_002.mp4`` → 集号与镜头号。"""
    name = os.path.basename(str(filename or ""))
    match = VIDEO_NAME_RE.match(name)
    if not match:
        return None
    stem = match.group(1)
    parts = stem.split("_")
    return {"file": name, "stem": stem, "ep": int(parts[1]), "shot": int(parts[2])}


def project_of_target(target_path: str) -> Optional[str]:
    """只认 ``<project>/deliver/videos/<name>.mp4``，避免误伤图片/音频落盘。"""
    target = os.path.realpath(str(target_path or ""))
    if not VIDEO_NAME_RE.match(os.path.basename(target)):
        return None
    video_dir = os.path.dirname(target)
    if os.path.basename(video_dir) != "videos":
        return None
    if os.path.basename(os.path.dirname(video_dir)) != "deliver":
        return None
    return os.path.dirname(os.path.dirname(video_dir))


def versions_dir(project_dir: str) -> str:
    return os.path.join(project_dir, "deliver", "videos", VERSION_DIR_NAME)


def prerequisite_refs(project_dir: str, episode: int) -> Dict[str, Dict[str, str]]:
    """生成成片所依据的前置产物：分集提示词与模型清单，各带 sha256。

    两者都必须是真实存在的文件；缺一即抛错，绝不返回空标识。
    """
    refs = []
    for rel in ("prompts/ep-%03d.md" % int(episode),
                "model/ep-%03d.json" % int(episode)):
        absolute = os.path.join(project_dir, rel)
        if not os.path.isfile(absolute):
            refs.append(rel)
    if refs:
        raise DeliveryPrerequisiteMissing(
            "缺少前置产物：%s；已拒绝写入成片版本记录（请先完成拆集与剧本编译）"
            % "、".join(refs))
    return {
        "prompt": {
            "path": "prompts/ep-%03d.md" % int(episode),
            "sha256": media_provenance.sha256_file(
                os.path.join(project_dir, "prompts/ep-%03d.md" % int(episode))),
        },
        "model": {
            "path": "model/ep-%03d.json" % int(episode),
            "sha256": media_provenance.sha256_file(
                os.path.join(project_dir, "model/ep-%03d.json" % int(episode))),
        },
    }


def _manifest(project_dir: str, episode: int) -> Dict[str, Any]:
    path = media_provenance.episode_manifest_path(project_dir, int(episode))
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("production manifest 格式错误: " + path)
        if not isinstance(data.get("tasks"), dict):
            data["tasks"] = {"images": [], "videos": [], "voices": []}
        return data
    return {
        "schema_version": "2.0",
        "episode": int(episode),
        "tasks": {"images": [], "videos": [], "voices": []},
    }


def _deliver_versions(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    deliver = manifest.get("deliver")
    if not isinstance(deliver, dict):
        deliver = {}
        manifest["deliver"] = deliver
    versions = deliver.get("versions")
    if not isinstance(versions, list):
        versions = []
        deliver["versions"] = versions
    return versions


def _file_versions(project_dir: str, stem: str) -> List[int]:
    directory = versions_dir(project_dir)
    numbers = []
    if os.path.isdir(directory):
        for name in os.listdir(directory):
            match = VERSION_FILE_RE.match(name)
            if match and match.group(1) == stem:
                numbers.append(int(match.group(2)))
    return numbers


def prepare(target_path: str) -> Optional[Dict[str, Any]]:
    """写盘前调用：校验前置产物并给出待写入的版本计划；非交付视频返回 None。

    只做读取与校验，不改主路径、不落任何文件。
    """
    parsed = parse_video_name(target_path)
    project = project_of_target(target_path)
    if not parsed or not project:
        return None
    source = prerequisite_refs(project, parsed["ep"])
    return {
        "project_dir": project,
        "target": os.path.realpath(target_path),
        "file": parsed["file"],
        "stem": parsed["stem"],
        "ep": parsed["ep"],
        "source": source,
    }


def commit(plan: Dict[str, Any]) -> Dict[str, Any]:
    """主路径写成功后调用：另存一份到 .versions 并追加清单记录。"""
    if not plan:
        raise ValueError("缺少版本计划")
    target = plan["target"]
    project = plan["project_dir"]
    if not os.path.isfile(target):
        raise ValueError("成片不存在，无法登记版本: " + target)

    with _LOCK:
        manifest = _manifest(project, plan["ep"])
        versions = _deliver_versions(manifest)
        seen = {int(item.get("version") or 0) for item in versions
                if item.get("file") == plan["file"]}
        number = max(seen | set(_file_versions(project, plan["stem"])), default=0) + 1
        directory = versions_dir(project)
        os.makedirs(directory, exist_ok=True)
        version_name = "%s.v%d.mp4" % (plan["stem"], number)
        version_path = os.path.join(directory, version_name)
        tmp = version_path + ".part"
        shutil.copy2(target, tmp)
        os.replace(tmp, version_path)

        digest = media_provenance.sha256_file(target)
        record = {
            "file": plan["file"],
            "version": number,
            "version_file": os.path.join(VERSION_DIR_NAME, version_name).replace("\\", "/"),
            "sha256": digest,
            "size_bytes": os.path.getsize(target),
            "created_at": media_provenance.now_iso(),
            "current": True,
            "source": plan["source"],
        }
        for item in versions:
            item["current"] = False
        versions.append(record)
        deliver = manifest["deliver"]
        deliver["current"] = plan["file"]
        deliver["current_version"] = number
        deliver["updated_at"] = media_provenance.now_iso()
        media_provenance._atomic_json(
            media_provenance.episode_manifest_path(project, plan["ep"]), manifest)
        return record


def list_versions(project_dir: str, episode: Optional[int] = None) -> Dict[str, Any]:
    """读出所有交付版本；每条都带成片哈希与前置产物哈希。"""
    project = os.path.abspath(str(project_dir or ""))
    if not os.path.isdir(project):
        raise ValueError("项目目录不存在: " + project)
    episodes = []
    if episode is not None:
        if int(episode) <= 0:
            raise ValueError("ep 必须是正整数")
        episodes = [int(episode)]
    else:
        media_root = os.path.join(project, "media")
        if os.path.isdir(media_root):
            for name in sorted(os.listdir(media_root)):
                match = re.match(r"^ep-(\d+)$", name)
                if match and os.path.isfile(
                        media_provenance.episode_manifest_path(project, int(match.group(1)))):
                    episodes.append(int(match.group(1)))

    rows: List[Dict[str, Any]] = []
    currents: Dict[str, Any] = {}
    for ep in episodes:
        path = media_provenance.episode_manifest_path(project, ep)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        if not isinstance(manifest, dict):
            raise ValueError("production manifest 格式错误: " + path)
        deliver = manifest.get("deliver") if isinstance(manifest.get("deliver"), dict) else {}
        for item in deliver.get("versions") or []:
            if not isinstance(item, dict):
                continue
            version_path = os.path.join(
                project, "deliver", "videos", VERSION_DIR_NAME,
                os.path.basename(str(item.get("version_file") or "")))
            rows.append({
                "ep": ep,
                "file": item.get("file"),
                "version": item.get("version"),
                "version_file": item.get("version_file"),
                "sha256": item.get("sha256"),
                "size_bytes": item.get("size_bytes"),
                "created_at": item.get("created_at"),
                "current": bool(item.get("current")),
                "exists": os.path.isfile(version_path),
                "source": item.get("source") or {},
            })
        if deliver.get("current"):
            current_path = os.path.join(project, "deliver", "videos",
                                        os.path.basename(str(deliver["current"])))
            currents[str(ep)] = {
                "file": deliver.get("current"),
                "version": deliver.get("current_version"),
                "sha256": (media_provenance.sha256_file(current_path)
                           if os.path.isfile(current_path) else None),
            }
    rows.sort(key=lambda row: (int(row.get("ep") or 0), str(row.get("file") or ""),
                               int(row.get("version") or 0)))
    return {"ok": True, "project": project, "versions": rows, "current": currents}


def rollback(project_dir: str, target_file: str, version: Any,
             backup: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """把某个历史版本写回主路径（P7 验收：主路径内容与所选版本哈希一致）。"""
    parsed = parse_video_name(target_file)
    if not parsed:
        raise ValueError("非法成片文件名: %s" % target_file)
    try:
        number = int(version)
    except (TypeError, ValueError):
        raise ValueError("version 必须是正整数")
    if number <= 0:
        raise ValueError("version 必须是正整数")

    project = os.path.abspath(str(project_dir or ""))
    if not os.path.isdir(project):
        raise ValueError("项目目录不存在: " + project)
    path = media_provenance.episode_manifest_path(project, parsed["ep"])
    if not os.path.isfile(path):
        raise ValueError("找不到该集的 production manifest: ep-%03d" % parsed["ep"])
    with open(path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    if not isinstance(manifest, dict):
        raise ValueError("production manifest 格式错误: " + path)
    versions = _deliver_versions(manifest)
    record = next((item for item in versions
                   if item.get("file") == parsed["file"]
                   and int(item.get("version") or 0) == number), None)
    if not record:
        raise ValueError("找不到版本记录: %s v%d" % (parsed["file"], number))

    version_path = os.path.join(
        project, "deliver", "videos", VERSION_DIR_NAME,
        os.path.basename(str(record.get("version_file") or "")))
    if not os.path.isfile(version_path):
        raise ValueError("版本文件已丢失: " + str(record.get("version_file")))
    target_path = os.path.join(project, "deliver", "videos", parsed["file"])
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    if backup:
        backup(target_path)
    tmp = target_path + ".rollback.part"
    shutil.copy2(version_path, tmp)
    os.replace(tmp, target_path)

    digest = media_provenance.sha256_file(target_path)
    for item in versions:
        item["current"] = bool(item.get("file") == parsed["file"]
                               and int(item.get("version") or 0) == number)
    deliver = manifest.setdefault("deliver", {})
    deliver["current"] = parsed["file"]
    deliver["current_version"] = number
    deliver["updated_at"] = media_provenance.now_iso()
    deliver["rolled_back_at"] = media_provenance.now_iso()
    media_provenance._atomic_json(path, manifest)
    result = dict(record)
    result.update({"current": True, "restored_sha256": digest})
    return result
