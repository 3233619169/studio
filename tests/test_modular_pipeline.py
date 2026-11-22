#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_modular_pipeline.py — 模块化解耦与端到端闭环核心功能回归测试套件

测试范围：
1. 子技能完整性：验证 7 个子技能目录及 SKILL.md 存在且定义合规；
2. 剪映工程与 FCPXML 导出：验证 export_jianying.py 的数据结构、微秒时间轴与 XML 规范；
3. 生产调度与安全门禁：验证 producer.py 的预览费用计算与工单落盘机制；
4. drama.py 统一命令行入口：验证 jianying 与 produce 子命令。
"""

import os
import sys
import json
import tempfile
import shutil
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJ_ROOT = os.path.dirname(_HERE)
_SCRIPTS_DIR = os.path.join(_PROJ_ROOT, "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import export_jianying as ej
import producer as pr
import export_cutlist as ec


def test_subskills_manifest():
    """验证 7 个子技能完整性 + 命令/门禁/槽位契约可执行。

    只查"文件存在、含输入契约字样"会给出虚假安全感：B01/B02/B03 三条悬空命令
    在旧测试里全绿。这里改为逐条核对真实契约。
    """
    import re
    import drama_core
    subskills = [
        "drama-planner",
        "drama-writer",
        "drama-assets",
        "drama-storyboard",
        "drama-producer",
        "drama-editor",
        "drama-reviewer",
    ]
    subs = {"preflight", "scaffold", "compile", "check", "package", "cutlist",
            "render", "delivery", "jianying", "produce", "next", "stats", "auto", "apply",
            "scenes", "payload"}
    # 白名单不能比真入口旧：`drama.py` 里注册了却没登记在这里的子命令，会让文档引用
    # 静默失效（新增子命令时这份集合必须同步，否则下面那条断言就会挂）。
    with open(os.path.join(_PROJ_ROOT, "scripts", "drama.py"), encoding="utf-8") as f:
        registered = set(re.findall(r'add_parser\("([\w-]+)"', f.read()))
    assert registered == subs, "子命令白名单与 drama.py 注册项不一致：%s" % (
        sorted(registered ^ subs),)
    docs = [os.path.join(_PROJ_ROOT, "SKILL.md")] + [
        os.path.join(_PROJ_ROOT, "skills", sk, "SKILL.md") for sk in subskills]
    for sk in subskills:
        sk_path = os.path.join(_PROJ_ROOT, "skills", sk, "SKILL.md")
        assert os.path.isfile(sk_path), f"缺少子技能定义文件: {sk_path}"
        with open(sk_path, "r", encoding="utf-8") as f:
            content = f.read()
        assert f"name: {sk}" in content, f"{sk_path} name 字段不匹配"
        assert "输入契约" in content and "输出契约" in content, f"{sk_path} 缺少契约声明"
        assert "硬输入" in content and "停止条件" in content, (
            f"{sk_path} 未声明硬输入/停止条件：缺输入时模型只能自行猜")
    for path in docs:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        for m in re.finditer(r"python\s+(?:<技能目录>/)?scripts/([\w./-]+\.py)", text):
            target = os.path.join(_PROJ_ROOT, "scripts", m.group(1))
            assert os.path.isfile(target), f"{path} 引用了不存在的脚本: {m.group(1)}"
        for m in re.finditer(r"scripts/drama\.py\s+([a-z][a-z-]*)", text):
            assert m.group(1) in subs, f"{path} 引用了未知子命令: {m.group(1)}"
        for m in re.finditer(r"--gates\s+([\w,，]+)", text):
            for gate in re.split(r"[,，]", m.group(1)):
                if gate:
                    assert gate in drama_core.GATE_ORDER, (
                        f"{path} 引用了未注册门禁: {gate}")
    root = open(os.path.join(_PROJ_ROOT, "SKILL.md"), encoding="utf-8").read()
    for legacy in ("composition_blocking", "subject_pose", "image_prompt_en",
                   "action_trajectory", "video_prompt_en"):
        assert legacy not in root, f"根 SKILL 仍在使用旧槽位字段名: {legacy}"
    print("✓ [Test 1/4] 7 个子技能契约与命令/门禁/槽位一致性检验通过")


def test_jianying_and_fcpxml_export():
    """验证剪映与 FCPXML 导出核心逻辑"""
    mock_ep = {
        "num": 2,
        "title": "决战光明顶",
        "hook": "张无忌挺身而出",
        "scenes": [
            {
                "head": "日 外 光明顶大殿",
                "shots": [
                    {
                        "no": 1,
                        "segs": ["全景", "俯拍", "3.5s"],
                        "actions": ["六大门派合围大殿，剑拔弩张"],
                        "lines": []
                    },
                    {
                        "no": 2,
                        "segs": ["中景", "推镜头", "4.0s"],
                        "actions": ["灭绝师太倚天剑出鞘"],
                        "lines": ["灭绝师太: 今日魔教在劫难逃！"]
                    }
                ]
            }
        ]
    }
    cutlist_data = ec.build_cutlist_data(mock_ep)
    draft_name, draft_id, content, meta = ej.build_jianying_draft(cutlist_data)

    # 验证剪映数据
    assert draft_name == "EP002_决战光明顶"
    assert len(content["tracks"]) == 2, "应包含视频主轨和对白字幕轨"
    # 验证微秒换算：3.5s = 3500000us
    assert content["tracks"][0]["segments"][0]["target_timerange"]["duration"] == 3500000
    # 验证字幕
    sub_seg = content["tracks"][1]["segments"][0]
    assert sub_seg["target_timerange"]["start"] == 3500000
    assert sub_seg["target_timerange"]["duration"] == 4000000

    # 验证 FCPXML
    fcpxml = ej.build_fcpxml(cutlist_data)
    assert 'name="EP002_决战光明顶"' in fcpxml
    assert "今日魔教在劫难逃" in fcpxml
    print("✓ [Test 2/4] 剪映草稿微秒时间轴与 FCPXML 导出校验通过")


def test_cutlist_resolves_studio_segment_media():
    """Segment-level Studio outputs map to source ranges without fake shot files."""
    project = tempfile.mkdtemp(prefix="ntsd-segment-cutlist-")
    try:
        model_dir = os.path.join(project, "model")
        videos_dir = os.path.join(project, "deliver", "videos")
        os.makedirs(model_dir)
        os.makedirs(videos_dir)
        model = {
            "_context": {
                "segments": [
                    {"index": 1, "shots": [
                        {"no": 1, "dur": 2.0}, {"no": 2, "dur": 3.5},
                    ]},
                    {"index": 2, "shots": [{"no": 3, "dur": 2.5}]},
                ]
            }
        }
        with open(os.path.join(model_dir, "ep-007.json"), "w", encoding="utf-8") as f:
            json.dump(model, f)
        for name in ("seg_007_01.mp4", "seg_007_02.mp4"):
            with open(os.path.join(videos_dir, name), "wb") as f:
                f.write(b"synthetic segment media".ljust(2048, b"\0"))

        episode = {
            "num": 7,
            "title": "段级接线",
            "hook": "",
            "scenes": [{
                "head": "室内",
                "shots": [
                    {"no": 1, "segs": ["中景", "固定", "2s"], "actions": ["动作一"]},
                    {"no": 2, "segs": ["近景", "推", "3.5s"], "actions": ["动作二"]},
                    {"no": 3, "segs": ["全景", "拉", "2.5s"], "actions": ["动作三"]},
                ],
            }],
        }
        data = ec.build_cutlist_data(episode, project)
        rows = data["shots"]
        assert [r["video_file"] for r in rows] == [
            "deliver/videos/seg_007_01.mp4",
            "deliver/videos/seg_007_01.mp4",
            "deliver/videos/seg_007_02.mp4",
        ]
        assert [(r["source_in_seconds"], r["source_out_seconds"]) for r in rows] == [
            (0.0, 2.0), (2.0, 5.5), (0.0, 2.5),
        ]
        assert [r["source_segment"] for r in rows] == [1, 1, 2]
        assert all(r["media_source"] == "segment" for r in rows)
        assert all(not os.path.exists(os.path.join(project, f"media/ep-007/shot_{n:02d}.mp4"))
                   for n in range(1, 4))

        concat, _bat, _sh = ec.generate_ffmpeg_scripts(data, project)
        with open(concat, "r", encoding="utf-8") as f:
            contents = f.read()
        assert contents.count("file 'deliver/videos/seg_007_01.mp4'") == 2
        assert "inpoint 2.000\noutpoint 5.500" in contents
        assert "file 'deliver/videos/seg_007_02.mp4'\ninpoint 0.000\noutpoint 2.500" in contents
        rendered_md = ec.render_cutlist_md(data)
        assert "`00:02.000–00:05.500`" in rendered_md
        assert "段级 Studio 输出无需拆成逐镜文件" in rendered_md

        # Jianying/FCPXML must reuse the segment source and preserve source offsets.
        _draft_name, _draft_id, draft_content, _draft_meta = ej.build_jianying_draft(data, project)
        video_materials = draft_content["materials"]["videos"]
        video_segments = draft_content["tracks"][0]["segments"]
        assert len(video_materials) == 2, "同一段源片不应被登记为多个剪映素材"
        assert len(video_segments) == 3
        assert video_segments[0]["material_id"] == video_segments[1]["material_id"]
        assert video_materials[0]["media_path"].endswith("seg_007_01.mp4")
        assert video_materials[0]["duration"] == 5500000
        assert video_segments[0]["source_timerange"] == {"duration": 2000000, "start": 0}
        assert video_segments[1]["source_timerange"] == {"duration": 3500000, "start": 2000000}

        fcpxml = ej.build_fcpxml(data, project)
        xml_root = ET.fromstring(fcpxml)
        assets = xml_root.findall("./resources/asset")
        clips = xml_root.findall("./library/event/project/sequence/spine/asset-clip")
        assert len(assets) == 2, "同一段源片不应被登记为多个 FCPXML asset"
        assert len(clips) == 3
        assert assets[0].attrib["src"].endswith("seg_007_01.mp4")
        assert assets[0].attrib["duration"] == "132/24s"
        assert clips[0].attrib["ref"] == clips[1].attrib["ref"]
        assert clips[0].attrib["start"] == "0/24s"
        assert clips[1].attrib["start"] == "48/24s"

        # Async output may not have landed yet: keep the canonical segment URI,
        # never fall back to a fabricated per-shot clip path.
        os.remove(os.path.join(videos_dir, "seg_007_02.mp4"))
        pending = ec.build_cutlist_data(episode, project)
        assert pending["shots"][2]["media_source"] == "segment"
        assert pending["shots"][2]["source_media_uri"] == "deliver/videos/seg_007_02.mp4"
        assert not pending["shots"][2]["source_media_uri"].endswith("shot_03.mp4")

        qc_dir = os.path.join(project, "media", "ep-007")
        os.makedirs(qc_dir)
        manifest = {"tasks": {
            "images": [],
            "videos": [{"task_id": "VID_1", "target_file": "deliver/videos/seg_007_01.mp4", "status": "needs_review"}],
        }}
        with open(os.path.join(qc_dir, "production_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f)
        qc_status = ec.production_qc_status(project, 7)
        assert [item["task_id"] for item in qc_status["pending"]] == ["VID_1"], qc_status
        ok, reason = ec.execute_render_job(data, project)
        assert not ok and reason == "production_qc_pending"
    finally:
        shutil.rmtree(project, ignore_errors=True)
    print("✓ [Test 2.5/4] Studio 段级素材直连剪辑单并保留源片区间")


def test_producer_preview_and_confirm():
    """验证生产调度器的安全预览与工单落盘"""
    mock_ep = {
        "num": 3,
        "title": "黑木崖风云",
        "hook": "绣花针破空而来",
        "scenes": [
            {
                "head": "日 内 闺房",
                "shots": [
                    {
                        "no": 1,
                        "segs": ["特写", "移镜头", "3.0s"],
                        "actions": ["东方不败拈针冷笑"],
                        "lines": ["东方不败: 天下风云出我辈。"]
                    }
                ]
            }
        ]
    }
    manifest = pr.build_production_manifest(mock_ep)
    assert len(manifest["tasks"]["images"]) == 1
    assert len(manifest["tasks"]["videos"]) == 1
    assert len(manifest["tasks"]["voices"]) == 1

    voice = manifest["tasks"]["voices"][0]
    assert voice["speaker"] == "东方不败"
    assert voice["char_count"] == len("天下风云出我辈。")
    cost = manifest["summary"]["cost_estimation"]
    assert cost["total_estimated_rmb"] > 0

    # 验证 Preview-Gate Markdown
    preview_md = pr.render_preview_markdown(manifest)
    assert "安全预览门禁" in preview_md
    assert "东方不败" in preview_md
    print("✓ [Test 3/4] 生产工单 Preview-Gate 预览与费用核算校验通过")


def test_compiled_h3_production_mapping():
    """Compiled H3 sections retain their IDs and produce separate static/video prompts."""
    import producer

    prompt_path = os.path.join(os.path.dirname(__file__), "fixtures", "golden", "prompts", "ep-001.md")
    segments = producer.parse_prompt_file(prompt_path)
    assert [seg["segment_index"] for seg in segments] == [1, 2, 3, 4, 5, 6]
    assert all(seg["source_prompt"].startswith("## 段 ") for seg in segments)
    assert all(seg["keyframe_prompt"] for seg in segments)

    ep = {
        "num": 1,
        "title": "H3 段号与首帧提示词",
        "hook": "",
        "scenes": [{"head": "室内", "shots": [
            {"no": no, "segs": ["中景", "固定", "%ss" % duration], "actions": ["动作"]}
            for no, duration in enumerate(
                [5] * 8 + [6] * 2 + [5] * 3 + [5.5] * 2, 1
            )
        ]}],
    }
    manifest = producer.build_production_manifest(ep, prompts_map=segments)
    images = manifest["tasks"]["images"]
    videos = manifest["tasks"]["videos"]
    assert [task["segment"] for task in videos] == [1, 2, 3, 4, 5, 6]
    assert [task["target_file"] for task in videos] == [
        "deliver/videos/seg_001_%02d.mp4" % n for n in range(1, 7)
    ]
    assert all(task["source_in"] == "00:00.000" for task in videos)
    assert [task["source_out"] for task in videos] == [
        "00:15.000", "00:10.000", "00:15.000", "00:12.000", "00:15.000", "00:11.000"
    ]
    assert all(img["prompt"] != vid["prompt"] for img, vid in zip(images, videos))
    assert all(img["status"] == "planned" for img in images)
    assert all(vid["status"] == "planned" for vid in videos)
    assert manifest["summary"]["total_shots"] == 15
    assert manifest["summary"]["total_segments"] == 6
    assert manifest["summary"]["cost_estimation"]["image_cost_rmb"] == 0.9
    print("✓ [Test 3.5/4] H3 段号、段内源时间与静态首帧提示词分层")


def test_cli_integration():
    """验证 drama.py 统一命令行调度的子解析器集成"""
    import drama
    parser = drama.build_parser()
    
    # 验证 jianying 命令解析
    args1 = parser.parse_args(["jianying", "--project", ".", "--episode", "1", "--install"])
    assert args1.func == drama.cmd_jianying
    assert args1.install is True

    # 验证 produce 命令解析
    args2 = parser.parse_args(["produce", "--project", ".", "--episode", "1", "--confirm"])
    assert args2.func == drama.cmd_produce
    assert args2.confirm is True
    print("✓ [Test 4/4] drama.py 命令行子系统集成校验通过")


def main():
    print("==================================================")
    print("🚀 开始运行模块化解耦与端到端闭环自动化测试套件")
    print("==================================================")
    test_subskills_manifest()
    test_jianying_and_fcpxml_export()
    test_cutlist_resolves_studio_segment_media()
    test_producer_preview_and_confirm()
    test_compiled_h3_production_mapping()
    test_cli_integration()
    print("==================================================")
    print("🎉 全部 4 组回归测试 100% 绿色通过！系统状态极佳！")
    print("==================================================")


if __name__ == "__main__":
    main()
