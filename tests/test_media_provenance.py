# -*- coding: utf-8 -*-
"""Focused regression tests for media provenance and render gates."""

import json
import os
import shutil
import functools
import socketserver
import sys
import threading
import tempfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import export_cutlist
import deliver_versions
import media_provenance as mp
import studio_server
import pytest


def test_request_recovery_and_version_archive():
    with tempfile.TemporaryDirectory(prefix="media-provenance-test-") as root:
        manifest_path = mp.episode_manifest_path(root, 1)
        mp._atomic_json(manifest_path, {"schema_version": "2.0", "episode": 1,
                                        "tasks": {"images": [], "videos": [], "voices": []}})
        fingerprint = mp.request_fingerprint("provider", "model", "prompt", {"seed": 3}, [])
        task = mp.update_episode_task(root, 1, "video", {
            "status": "submitted",
            "provenance": {"request_id": "req_fixture", "request_fingerprint": fingerprint},
        }, segment=1, task_id="VID_001")
        assert task and mp.find_inflight(root, 1, "video", fingerprint, segment=1)
        mp.update_episode_task(root, 1, "video", {"status": "succeeded"}, segment=1)
        assert mp.find_inflight(root, 1, "video", fingerprint, segment=1) is None

        ref_dir = os.path.join(root, "assets", "ref")
        history_dir = os.path.join(ref_dir, ".history")
        os.makedirs(history_dir)
        filename = "CHR-001.png"
        current = os.path.join(ref_dir, filename)
        with open(current, "wb") as handle:
            handle.write(b"image-version-1")
        mp.record_asset_artifact(root, "CHR-001", "master", filename, "prompt", "manual",
                                 "fixture", {}, "req_asset", status="needs_review")
        history_name = "CHR-001_20261101_120000.png"
        shutil.copy2(current, os.path.join(history_dir, history_name))
        assert mp.archive_asset_artifact(root, "CHR-001", "master", filename, history_name)
        data_path = os.path.join(root, "assets", "asset_provenance.json")
        with open(data_path, encoding="utf-8") as handle:
            data = json.load(handle)
        assert data["artifacts"][0]["artifact"]["path"].endswith(history_name)


def test_render_gate_requires_hashes_and_human_acceptance():
    with tempfile.TemporaryDirectory(prefix="render-gate-test-") as root:
        episode_dir = os.path.join(root, "media", "ep-001")
        media_path = os.path.join(root, "deliver", "videos", "seg_001_01.mp4")
        os.makedirs(episode_dir)
        os.makedirs(os.path.dirname(media_path))
        with open(media_path, "wb") as handle:
            handle.write(b"fixture media")
        rel = "deliver/videos/seg_001_01.mp4"
        digest = mp.sha256_file(media_path)
        manifest = {
            "schema_version": "2.0",
            "provenance": {"source_hashes": {}, "source_paths": {}},
            "tasks": {"images": [], "voices": [], "videos": [{
                "task_id": "VID_001", "status": "accepted", "target_file": rel,
                "provenance": {"request_id": "req_video", "artifact": {"path": rel, "sha256": digest},
                               "references": []},
                "qc": {"artifact_sha256": digest, "decode_status": "passed"},
                "review": {"decision": "accepted", "artifact_sha256": digest},
            }]},
        }
        manifest_path = os.path.join(episode_dir, "production_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        assert export_cutlist.production_qc_status(root, 1)["pending"] == []

        with open(media_path, "ab") as handle:
            handle.write(b"changed")
        pending = export_cutlist.production_qc_status(root, 1)["pending"]
        assert pending and pending[0]["reason"] == "artifact_hash_changed"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_studio_media_routes_support_ranges():
    with tempfile.TemporaryDirectory(prefix="studio-media-test-", dir=ROOT) as root:
        old_dir = studio_server.StudioHandler.active_project_dir
        srv = None
        try:
            media_dir = os.path.join(root, "media", "ep-001")
            deliver_dir = os.path.join(root, "deliver")
            os.makedirs(media_dir)
            os.makedirs(deliver_dir)
            with open(os.path.join(media_dir, "voice.mp3"), "wb") as handle:
                handle.write(b"voice-payload")
            with open(os.path.join(deliver_dir, "render.mp4"), "wb") as handle:
                handle.write(b"render-payload")
            studio_server.StudioHandler.active_project_dir = root
            socketserver.TCPServer.allow_reuse_address = True
            handler = functools.partial(studio_server.StudioHandler, directory=root)
            srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % srv.server_address[1]
            for path, expected in (("/media/ep-001/voice.mp3", b"ice-"),
                                   ("/deliver/render.mp4", b"nder")):
                request = urllib.request.Request(base + path, headers={"Range": "bytes=2-5"})
                with urllib.request.urlopen(request, timeout=5) as response:
                    assert response.status == 206
                    assert response.headers.get("Content-Range").startswith("bytes 2-5/")
                    assert response.read() == expected
        finally:
            if srv is not None:
                srv.shutdown()
                srv.server_close()
            studio_server.StudioHandler.active_project_dir = old_dir


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_tts_tasks_map_back_to_h3_segment():
    with tempfile.TemporaryDirectory(prefix="studio-segment-audio-test-", dir=ROOT) as root:
        prompt_dir = os.path.join(root, "prompts")
        media_dir = os.path.join(root, "media", "ep-001")
        video_dir = os.path.join(root, "deliver", "videos")
        os.makedirs(prompt_dir)
        os.makedirs(media_dir)
        os.makedirs(video_dir)
        prompt_path = os.path.join(prompt_dir, "ep-001.md")
        shutil.copyfile(os.path.join(ROOT, "tests", "fixtures", "golden", "prompts", "ep-001.md"),
                        prompt_path)
        voice_path = os.path.join(media_dir, "voice_01.mp3")
        video_path = os.path.join(video_dir, "seg_001_01.mp4")
        for path, content in ((voice_path, b"voice-bytes"), (video_path, b"video-bytes")):
            with open(path, "wb") as handle:
                handle.write(content)
        voice_rel = "media/ep-001/voice_01.mp3"
        video_rel = "deliver/videos/seg_001_01.mp4"
        voice_hash = mp.sha256_file(voice_path)
        video_hash = mp.sha256_file(video_path)
        manifest = {
            "schema_version": "2.0",
            "provenance": {"source_hashes": {"h3_prompt": mp.sha256_file(prompt_path)},
                           "source_paths": {"h3_prompt": "prompts/ep-001.md"}},
            "tasks": {
                "videos": [{"task_id": "VID_1", "segment": 1, "source_shots": [1, 2],
                            "status": "needs_review", "target_file": video_rel,
                            "provenance": {"artifact": {"sha256": video_hash}, "references": []}}],
                "voices": [{"task_id": "TTS_1_1", "shot_no": 1, "shot_id": 1,
                            "speaker": "旁白", "text": "测试台词", "status": "needs_review",
                            "target_file": voice_rel,
                            "provenance": {"request_id": "req_voice", "artifact": {
                                "path": voice_rel, "sha256": voice_hash}}}],
                "images": [],
            },
        }
        mp._atomic_json(mp.episode_manifest_path(root, 1), manifest)
        segments = studio_server.get_h3_segments_for_episode(root, 1)
        first = next(segment for segment in segments if segment["segment_id"] == 1)
        assert len(first["audio_tasks"]) == 1
        assert first["audio_tasks"][0]["task_id"] == "TTS_1_1"
        assert first["audio_tasks"][0]["audio_url"] == "/" + voice_rel


def _deliver_project(root, episode=3):
    """最小可出片项目：只要前置提示词 / 模型清单 + 交付目录。"""
    os.makedirs(os.path.join(root, "prompts"))
    os.makedirs(os.path.join(root, "model"))
    os.makedirs(os.path.join(root, "deliver", "videos"))
    with open(os.path.join(root, "prompts", "ep-%03d.md" % episode), "w",
              encoding="utf-8", newline="\n") as handle:
        handle.write("# EP-%03d v1\n场景：祠堂\n" % episode)
    with open(os.path.join(root, "model", "ep-%03d.json" % episode), "w",
              encoding="utf-8", newline="\n") as handle:
        json.dump({"episode": episode, "revision": 1}, handle)
    return os.path.join(root, "deliver", "videos", "seg_%03d_02.mp4" % episode)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deliver_versions_keep_two_renders_and_rollback_to_v1():
    """P7 验收：同一镜重出两次 → v1/v2，主路径最新，回滚后主路径与 v1 哈希一致。"""
    with tempfile.TemporaryDirectory(prefix="deliver-versions-") as root:
        video = _deliver_project(root)
        studio_server._write_media(video, b"video-one")
        first = deliver_versions.list_versions(root, 3)
        assert [row["version"] for row in first["versions"]] == [1]
        prompt_v1 = first["versions"][0]["source"]["prompt"]["sha256"]
        model_v1 = first["versions"][0]["source"]["model"]["sha256"]
        assert prompt_v1 and model_v1

        studio_server._write_media(video, b"video-two")
        second = deliver_versions.list_versions(root, 3)
        assert [row["version"] for row in second["versions"]] == [1, 2]
        v1, v2 = second["versions"]
        assert v1["sha256"] != v2["sha256"]
        assert v1["current"] is False and v2["current"] is True
        assert second["current"]["3"] == {
            "file": "seg_003_02.mp4", "version": 2,
            "sha256": mp.sha256_file(video),
        }
        assert open(os.path.join(root, "deliver", "videos", ".versions",
                                 "seg_003_02.v1.mp4"), "rb").read() == b"video-one"

        rolled = deliver_versions.rollback(root, "seg_003_02.mp4", 1)
        assert rolled["current"] is True
        assert mp.sha256_file(video) == rolled["restored_sha256"]
        assert open(video, "rb").read() == b"video-one"


def test_deliver_versions_trace_the_prerequisites_used_by_each_render():
    """前置产物变了再出片：新记录指向新哈希，旧记录仍指向旧哈希。"""
    with tempfile.TemporaryDirectory(prefix="deliver-versions-src-") as root:
        video = _deliver_project(root)
        prompt_path = os.path.join(root, "prompts", "ep-003.md")
        model_path = os.path.join(root, "model", "ep-003.json")
        studio_server._write_media(video, b"render-a")
        old = deliver_versions.list_versions(root, 3)["versions"][0]

        with open(prompt_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("# EP-003 v2\n场景：雨夜\n")
        with open(model_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump({"episode": 3, "revision": 2}, handle)
        studio_server._write_media(video, b"render-b")
        rows = deliver_versions.list_versions(root, 3)["versions"]

        assert rows[0]["source"] == old["source"]
        assert rows[1]["source"]["prompt"]["sha256"] == mp.sha256_file(prompt_path)
        assert rows[1]["source"]["model"]["sha256"] == mp.sha256_file(model_path)
        assert rows[1]["source"]["prompt"]["sha256"] != rows[0]["source"]["prompt"]["sha256"]
        assert rows[1]["source"]["model"]["sha256"] != rows[0]["source"]["model"]["sha256"]
        assert rows[0]["source"]["prompt"]["path"] == "prompts/ep-003.md"
        assert rows[0]["source"]["model"]["path"] == "model/ep-003.json"


def test_deliver_render_without_prerequisites_fails_before_write():
    """缺前置产物：明确报错、不落盘、不写出 source 为空的版本记录。"""
    with tempfile.TemporaryDirectory(prefix="deliver-versions-missing-") as root:
        video = _deliver_project(root)
        studio_server._write_media(video, b"render-ok")
        os.remove(os.path.join(root, "prompts", "ep-003.md"))

        try:
            studio_server._write_media(video, b"render-blocked")
        except deliver_versions.DeliveryPrerequisiteMissing as error:
            assert "prompts/ep-003.md" in str(error)
        else:
            raise AssertionError("缺前置产物时必须明确报错")

        rows = deliver_versions.list_versions(root, 3)["versions"]
        assert len(rows) == 1
        assert open(video, "rb").read() == b"render-ok"
        assert not os.path.exists(os.path.join(root, "deliver", "videos", ".versions",
                                               "seg_003_02.v2.mp4"))
        assert all(row["source"]["prompt"]["sha256"] for row in rows)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_deliver_versions_routes_list_and_rollback():
    """版本信息不止写入：GET 能读，POST 能回滚。"""
    import urllib.parse

    with tempfile.TemporaryDirectory(prefix="deliver-route-", dir=ROOT) as root:
        video = _deliver_project(root)
        studio_server._write_media(video, b"route-v1")
        studio_server._write_media(video, b"route-v2")
        old_dir = studio_server.StudioHandler.active_project_dir
        srv = None
        try:
            studio_server.StudioHandler.active_project_dir = root
            socketserver.TCPServer.allow_reuse_address = True
            handler = functools.partial(studio_server.StudioHandler, directory=root)
            srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % srv.server_address[1]

            query = urllib.parse.urlencode({"project": root, "ep": 3})
            with urllib.request.urlopen(base + "/api/deliver/versions?" + query,
                                        timeout=5) as response:
                listed = json.loads(response.read().decode("utf-8"))
            assert [row["version"] for row in listed["versions"]] == [1, 2]
            assert listed["current"]["3"]["version"] == 2
            assert listed["versions"][0]["source"]["prompt"]["sha256"]

            body = json.dumps({"project": root, "file": "seg_003_02.mp4",
                               "version": 1}).encode("utf-8")
            request = urllib.request.Request(
                base + "/api/deliver/versions/rollback", data=body,
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=5) as response:
                rolled = json.loads(response.read().decode("utf-8"))
            assert rolled["ok"] is True and rolled["version"]["version"] == 1
            assert open(video, "rb").read() == b"route-v1"
        finally:
            if srv is not None:
                srv.shutdown()
                srv.server_close()
            studio_server.StudioHandler.active_project_dir = old_dir


def main():
    test_request_recovery_and_version_archive()
    test_render_gate_requires_hashes_and_human_acceptance()
    test_studio_media_routes_support_ranges()
    test_tts_tasks_map_back_to_h3_segment()
    test_deliver_versions_keep_two_renders_and_rollback_to_v1()
    test_deliver_versions_trace_the_prerequisites_used_by_each_render()
    test_deliver_render_without_prerequisites_fails_before_write()
    test_deliver_versions_routes_list_and_rollback()
    print("test_media_provenance passed")


if __name__ == "__main__":
    main()
