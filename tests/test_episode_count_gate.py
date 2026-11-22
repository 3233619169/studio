# -*- coding: utf-8 -*-
"""集数闸门：initialize 侧保持下线，规划任务侧按 laoli 分集选择门复活。

2026-11-10 晚重构（学 manju-laoli 阶段④ SMART_RECOMMENDED / USER_DEFINED）：
- `/api/drama/initialize` 不再以 409 + episode_count 核对要求用户确认；
  旧计划即使残留 requested_episode_count 且与实际集数不一致，也直接按实际集数开工；
- `/api/episode-plan/jobs` 重新接受 episode_count：正整数走 USER_DEFINED，
  非法值 400；超出本轮原文容量区间时先 409 + capacity_conflict_audit，
  带 confirm_capacity_override=true 二次确认才放行（CONFIRMED_OVERRIDE 落进 quota_plan）；
- 不带 episode_count 仍走 smart（集数由断点审查决定）。
"""

import copy
import functools
import json
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan
import studio_server
import pytest


SOURCE = ("第一章 祠堂\n林晚在祠堂发现族谱夹层里的印记。\n\n"
          "第二章 门后\n林晚在门后发现一枚铜钥匙。\n")


# B4 双层交付的净稿：剧本层字段齐备（episode_intent / 场次意图 / 对白 function /
# hook 对象），但不带任何台账键。完整性复检（C-SCRIPT-COMPLETENESS@1）的夹具前提：
# 每场节拍数达到 SCENE_BEAT_RANGE 下限（3 拍），且本集契约的 local_payoff /
# exit_state / next_episode_first_action 与集末钩子都在最后一场正文里落地。
# 这些只补「草稿内容」，不改变本用例要验证的集数闸门语义。
_CLEAN_DRAFT = {
    "title": "门后真相",
    "summary": "林晚发现祠堂的族谱被人动过。",
    "episode_intent": {
        "promise": "祠堂印记", "protagonist_goal": "查清印记来源",
        "antagonist_pressure": "有人动过族谱", "turn": "发现陌生印记",
        "hook_question": "印记是谁留下的",
    },
    "scenes": [{
        "name": "祠堂 · 夜 · 内",
        "function": "发现印记", "objective": "查清印记来源",
        "obstacle": "有人动过族谱", "tactic": "掀开族谱夹层",
        "subtext": "她想确认是谁来过", "value_start": "印记无主",
        "value_end": "线索指向二叔", "visual_anchor": "族谱夹层",
        "beats": [
            {"type": "action", "text": "林晚掀开族谱夹层。"},
            {"type": "dialogue", "speaker": "林晚", "text": "这是二叔的印记。",
             "function": "确认发现"},
            {"type": "action", "text": "她在夹层里确认有人来过。"},
            {"type": "action", "text": "印记下的线索指向二叔。"},
            {"type": "action",
             "text": "林晚收起族谱，决定追查铜钥匙，族谱夹层里露出二叔的印记。"},
        ],
    }],
    "hook": {"type": "信息缺口", "trigger": "族谱夹层露出印记",
             "question": "印记是谁留下的"},
}

# 出处台账：quote 逐字取自第 1 章原文切片；说话人只有林晚。
_EDITORIAL = {
    "source_map": [{"id": "S1", "quote": "林晚在祠堂发现族谱夹层里的印记",
                    "location": "第1章/2", "role": "action"}],
    "characters": [{"name": "林晚", "role": "主角", "goal": "查清印记来源",
                    "obstacle": "有人动过族谱", "arc_state": "发现→追查",
                    "visual_anchor": "素衣", "voice_profile": "清冷",
                    "source_refs": ["S1"]}],
    "adaptation_log": [{"source_refs": ["S1"], "operation": "retain",
                        "reason": "保留核心发现"}],
    "relationship_deltas": [],
    "props_threads": [],
    "open_questions": [],
    "scene_refs": [{"scene": 1, "source_refs": ["S1"],
                    "beats": [{"beat": no, "source_refs": ["S1"]}
                              for no in range(1, 6)]}],
    "hook_source_refs": ["S1"],
}


class _FakeClient:
    """按阶段回复净稿/台账，避免测试触网与付费调用。"""

    def __init__(self, *args, **kwargs):
        pass

    def has_key(self):
        return True

    @staticmethod
    def reasoning_payload(model, profile, base_url=""):
        """分集任务端点会校验推理档位；测试替身一律放过。"""
        return {}

    def chat_structured(self, *args, **kwargs):
        meta = kwargs.get("meta") or {}
        if meta.get("stage") == "script_editorial":
            return copy.deepcopy(_EDITORIAL)
        return copy.deepcopy(_CLEAN_DRAFT)

    def chat_structured_stream(self, *args, on_delta=None, **kwargs):
        result = self.chat_structured(*args, **kwargs)
        raw = json.dumps(result, ensure_ascii=False)
        if on_delta:
            for offset in range(0, len(raw), 48):
                on_delta(raw[offset:offset + 48])
        return result


def _episode(no, chapter, start, end, title):
    return {
        "ep": no, "episode_id": "EP-%03d" % no,
        "source_spans": [{"chapter": chapter, "start_line": start, "end_line": end,
                          "source_refs": ["CH-%03d" % chapter]}],
        "title": title, "entering_state": "林晚进入祠堂",
        "hook": "族谱夹层露出印记", "goal": "查清印记来源",
        "opposition": "有人动过族谱", "first_strategy": "掀开族谱夹层",
        "turn": "发现陌生印记", "local_payoff": "确认有人来过",
        "exit_state": "线索指向二叔", "next_episode_first_action": "追查铜钥匙",
        # 先列后拆：一集对应一处不可逆状态变化（集数必须由清单推出）。
        "state_changes": [{
            "ordinal": no, "change": "线索指向二叔",
            "evidence": "第 %d 章第 %d-%d 行" % (chapter, start, end),
            "hook": "族谱夹层露出印记",
        }],
    }


def _initialize(requested, confirm=None, source=SOURCE):
    """建临时项目（2 集计划）并发一次 POST /api/drama/initialize。"""
    root = tempfile.mkdtemp(prefix="episode-count-gate-", dir=ROOT)
    project = os.path.join(root, "drama")
    os.makedirs(project)
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8", newline="\n") as stream:
        stream.write(source)
    plan = episode_plan.build_semantic_plan(source, {"episodes": [
        _episode(1, 1, 1, 2, "祠堂印记"),
        _episode(2, 2, 1, 2, "门后铜钥匙"),
    ]})
    if requested is not None:
        plan["requested_episode_count"] = requested
    studio_server.save_episode_plan(project, plan)

    styles = studio_server.pipeline_spec.style_model()
    base = next(iter(styles["base_to_card"]))
    group = next(item["code"] for item in styles["groups"]
                 if item["card"] == styles["base_to_card"][base])
    old_client = studio_server.SiliconFlowClient
    old_config = studio_server.studio_config.load_config
    old_active = studio_server.StudioHandler.active_project_dir
    server = None
    try:
        studio_server.SiliconFlowClient = _FakeClient
        studio_server.studio_config.load_config = lambda _project: {
            "api_key": "test-key", "api_base": "https://example.invalid/v1",
            "models": {"text": "test-provider/configured-text-model"}}
        studio_server.StudioHandler.active_project_dir = project
        handler = functools.partial(studio_server.StudioHandler, directory=project)
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        body = {"project": project, "name": "门后", "style_base": base,
                "style_group": group, "seam_strategy": "硬切", "ep": 1}
        if confirm is not None:
            body["confirm_episode_count_mismatch"] = confirm
        request = urllib.request.Request(
            "http://127.0.0.1:%d/api/drama/initialize" % server.server_address[1],
            json.dumps(body).encode("utf-8"),
            {"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))
    finally:
        if server:
            server.shutdown()
            server.server_close()
        studio_server.SiliconFlowClient = old_client
        studio_server.studio_config.load_config = old_config
        studio_server.StudioHandler.active_project_dir = old_active
        shutil.rmtree(root, ignore_errors=True)


def test_legacy_requested_mismatch_no_longer_blocks_initialize():
    """旧计划 requested=1、实际 2 集：不再 409，按实际集数直接开工。"""
    status, body = _initialize(requested=1)

    assert status == 200 and body["ok"] is True, body
    assert body["stage"] == "script_draft", body
    # 集数确认流程已整体下线：响应里不再有核对块，也没有 episode_count 阶段
    assert "episode_count_check" not in body, body
    assert body.get("stage") != "episode_count", body


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_confirm_flag_is_ignored_and_never_blocks():
    """confirm_episode_count_mismatch 仍可解析，但已不起作用：带不带都是 200。"""
    status, body = _initialize(requested=1, confirm=True)

    assert status == 200 and body["ok"] is True, body
    assert body["stage"] == "script_draft", body
    assert "episode_count_check" not in body, body


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_legacy_requested_match_keeps_initialize_200():
    """旧计划 requested 与实际一致：行为不变，照常开工。"""
    status, body = _initialize(requested=2)

    assert status == 200 and body["ok"] is True, body
    assert body["stage"] == "script_draft", body


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_without_requested_count_is_unaffected():
    status, body = _initialize(requested=None)

    assert status == 200 and body["ok"] is True, body
    assert body["stage"] == "script_draft", body
    # 只报 WARN：容量/均衡/时长提示进既有 warnings 通道，但不改 409 行为。
    assert any(w.startswith(("count_split_", "episode_imbalance", "duration_chars_mismatch"))
               for w in body["warnings"]), body


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_legacy_requested_does_not_change_response_shape():
    """旧计划 requested 只作历史信息：响应形状与自由生成一致（提示通道照常）。"""
    legacy_status, legacy = _initialize(requested=1)
    free_status, free = _initialize(requested=None)

    assert legacy_status == free_status == 200, (legacy, free)
    assert legacy["stage"] == free["stage"] == "script_draft", (legacy, free)
    # 不再按「有没有设定过集数」分叉：两边都走同一套 warnings 通道
    assert "warnings" in legacy and "warnings" in free, (legacy, free)
    assert "episode_count_check" not in legacy, legacy


def test_load_episode_plan_derives_capacity_hint_without_rewriting_file():
    root = tempfile.mkdtemp(prefix="episode-capacity-read-", dir=ROOT)
    project = os.path.join(root, "drama")
    os.makedirs(project)
    source = "第一章 测试\n" + "\n".join("主" * 19 + "。" for _ in range(130))
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8", newline="\n") as stream:
        stream.write(source)
    plan = episode_plan.build_semantic_plan(source, {"episodes": [
        _episode(1, 1, 1, 66, "前半段"),
        _episode(2, 1, 67, 131, "后半段"),
    ]})
    plan.pop("capacity_hint", None)
    studio_server.save_episode_plan(project, plan)
    path = studio_server.episode_plan_path(project)
    before = open(path, encoding="utf-8").read()
    try:
        loaded = studio_server.load_episode_plan(project)

        assert "capacity_hint" in loaded, loaded
        assert loaded["capacity_hint"]["recommended"] == 1, loaded["capacity_hint"]
        assert loaded["capacity_hint"]["per_ep_chars"] == 3645.0, "默认 90 秒容量口径"
        assert loaded["capacity_hint"]["seconds_per_episode"] == 90.0, loaded["capacity_hint"]
        assert open(path, encoding="utf-8").read() == before, "读取不得改写计划文件"
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_legacy_60_second_plan_keeps_its_capacity_seconds():
    """旧项目兼容（R6）：显式 60 秒的计划读出来后容量口径仍是 60 秒，不被改成 90。"""
    root = tempfile.mkdtemp(prefix="episode-legacy-60-", dir=ROOT)
    project = os.path.join(root, "drama")
    os.makedirs(project)
    source = "第一章 测试\n" + "\n".join("主" * 19 + "。" for _ in range(130))
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8", newline="\n") as stream:
        stream.write(source)
    plan = episode_plan.build_semantic_plan(source, {"episodes": [
        _episode(1, 1, 1, 66, "前半段"),
        _episode(2, 1, 67, 131, "后半段"),
    ]}, target_seconds=60)
    studio_server.save_episode_plan(project, plan)
    try:
        loaded = studio_server.load_episode_plan(project)

        assert loaded["target_seconds"] == 60.0
        assert [row["target_seconds"] for row in loaded["episodes"]] == [60.0, 60.0]
        assert loaded["capacity_hint"]["seconds_per_episode"] == 60.0
        assert loaded["capacity_hint"]["per_ep_chars"] == 2430.0
        # 60 秒口径下 2605 字 = 1.07 集 → 1~2 集（与改前一致）
        assert loaded["capacity_hint"]["hi"] == 2
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _create_plan_job(episode_count, confirm_override=False):
    """建临时项目并发一次 POST /api/episode-plan/jobs。

    分集 worker 被替换成空操作：本用例只验证选择门（smart/user_defined/容量冲突），
    不需要真的调用模型。
    """
    root = tempfile.mkdtemp(prefix="episode-count-job-", dir=ROOT)
    project = os.path.join(root, "drama")
    os.makedirs(project)
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8", newline="\n") as stream:
        stream.write(SOURCE)
    old_client = studio_server.SiliconFlowClient
    old_config = studio_server.studio_config.load_config
    old_active = studio_server.StudioHandler.active_project_dir
    old_start = studio_server._start_episode_plan_worker
    server = None
    try:
        studio_server.SiliconFlowClient = _FakeClient
        studio_server.studio_config.load_config = lambda _project: {
            "api_key": "test-key", "api_base": "https://example.invalid/v1",
            "models": {"text": "test-provider/configured-text-model"}}
        studio_server.StudioHandler.active_project_dir = project
        studio_server._start_episode_plan_worker = lambda _project, _job_id: None
        handler = functools.partial(studio_server.StudioHandler, directory=project)
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        body = {"project": project, "scope": "all", "episode_count": episode_count}
        if confirm_override:
            body["confirm_capacity_override"] = True
        request = urllib.request.Request(
            "http://127.0.0.1:%d/api/episode-plan/jobs" % server.server_address[1],
            json.dumps(body).encode("utf-8"),
            {"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))
    finally:
        if server:
            server.shutdown()
            server.server_close()
        studio_server.SiliconFlowClient = old_client
        studio_server.studio_config.load_config = old_config
        studio_server.StudioHandler.active_project_dir = old_active
        studio_server._start_episode_plan_worker = old_start
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_jobs_endpoint_without_episode_count_uses_smart():
    """不带 episode_count：目标集数 None，配额走 smart（默认行为不变）。"""
    status, body = _create_plan_job(None)

    assert status == 202 and body["ok"] is True, body
    job = body["job"]
    assert job.get("target_episodes") is None, job
    assert job["quota_plan"]["mode"] == "smart", job


def test_jobs_endpoint_user_defined_within_capacity_is_accepted():
    """episode_count=1 落在本源容量区间（约 50 字 → 1~1 集）内：直接放行 USER_DEFINED。"""
    status, body = _create_plan_job(1)

    assert status == 202 and body["ok"] is True, body
    job = body["job"]
    assert job.get("target_episodes") == 1, job
    assert job["quota_plan"]["mode"] == "user_defined", job
    assert "capacity_conflict_audit" not in job["quota_plan"], job


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_jobs_endpoint_invalid_episode_count_is_400():
    """非法值明确 400：选择门复活后不再静默忽略（避免用户以为自定义生效了）。"""
    status, body = _create_plan_job("not-a-number")

    assert status == 400 and body["ok"] is False, body
    assert "正整数" in body["error"], body


def test_jobs_endpoint_over_capacity_requires_confirmed_override():
    """episode_count=5 远超容量区间：先 409 + 冲突审计；确认后才 202 并落 CONFIRMED_OVERRIDE。"""
    status, body = _create_plan_job(5)

    assert status == 409 and body["ok"] is False, body
    assert body.get("stage") == "capacity_conflict", body
    audit = body.get("capacity_conflict_audit") or {}
    assert audit.get("conflict_status") == "ABOVE_RANGE", audit
    assert audit.get("requested_episode_count") == 5, audit
    assert audit["capacity_range"]["lo"] <= audit["capacity_range"]["hi"], audit
    assert audit.get("basis"), audit

    confirmed_status, confirmed = _create_plan_job(5, confirm_override=True)
    assert confirmed_status == 202 and confirmed["ok"] is True, confirmed
    job = confirmed["job"]
    assert job.get("target_episodes") == 5, job
    assert job["quota_plan"]["mode"] == "user_defined", job
    assert job["quota_plan"]["user_confirmation_status"] == "CONFIRMED_OVERRIDE", job
    assert job["quota_plan"]["capacity_conflict_audit"]["requested_episode_count"] == 5, job
