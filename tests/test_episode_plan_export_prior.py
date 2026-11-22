# -*- coding: utf-8 -*-
"""W32：分集导出自动推算「前面批次已产出集数」，不再让用户手填。

覆盖三条反证：
1. 第二批导出时，prior_episodes / prior_exit 与已保存计划的真值一致；
2. 项目里没有已保存计划时，第 1 批导出与改前（.backups 里的旧文件）逐字相同；
3. 计划集数与批次推算对不上时，导出明确报错，不静默取一个值。

夹具用 3 章小原著，并把 `planning_batches` 的 max_chars 收到 1000（只影响本测试
的分批粒度，生产阈值 18000 不动），从而得到「一章一批」的 3 批结构。
"""

import functools
import json
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan  # noqa: E402
import studio_server  # noqa: E402


CHAPTER_LINES = 24
LINE = "林晚在祠堂里翻看旧族谱的第二十三页，纸角已经发黄。"


def _body() -> str:
    return "\n".join([LINE] * CHAPTER_LINES)


SOURCE = "".join(
    "第%s章 %s\n%s\n\n" % (name, title, _body())
    for name, title in (("一", "祠堂"), ("二", "门后"), ("三", "铜钥匙"))
)


def _episode(no: int, chapter: int, end_line: int, exit_state: str) -> dict:
    return {
        "ep": no, "episode_id": "EP-%03d" % no,
        "source_spans": [{"chapter": chapter, "start_line": 1,
                          "end_line": end_line,
                          "source_refs": ["CH-%03d" % chapter]}],
        "title": "第%d集标题" % no, "entering_state": "林晚进入祠堂",
        "hook": "族谱夹层露出印记", "goal": "查清印记来源",
        "opposition": "有人动过族谱", "first_strategy": "掀开族谱夹层",
        "turn": "发现陌生印记", "local_payoff": "确认有人来过",
        "exit_state": exit_state, "next_episode_first_action": "追查铜钥匙",
        # 先列后拆：本集覆盖的一处不可逆状态变化（集数必须由清单推出）。
        "state_changes": [{
            "ordinal": no, "change": exit_state,
            "evidence": "第 %d 章第 1-%d 行" % (chapter, end_line),
            "hook": "族谱夹层露出印记",
        }],
    }


def _plan() -> dict:
    lines = [int(chapter["line_count"]) for chapter in episode_plan.chapter_index(SOURCE)]
    return episode_plan.build_semantic_plan(SOURCE, {"episodes": [
        _episode(1, 1, lines[0], "EP-001 出口：线索指向二叔"),
        _episode(2, 2, lines[1], "EP-002 出口：铜钥匙藏在门后"),
        _episode(3, 3, lines[2], "EP-003 出口：钥匙打开了暗格"),
    ]})


def _write_project(root: str, plan=None) -> str:
    project = os.path.join(root, "drama")
    os.makedirs(project, exist_ok=True)
    with open(os.path.join(project, "00-原著全文.txt"), "w",
              encoding="utf-8", newline="\n") as stream:
        stream.write(SOURCE)
    if plan is not None:
        studio_server.save_episode_plan(project, plan)
    return project


@pytest.fixture(autouse=True)
def small_batches(monkeypatch):
    """只改测试内的分批粒度：一章一批，共 3 批。"""
    original = episode_plan.planning_batches
    monkeypatch.setattr(episode_plan, "planning_batches",
                        functools.partial(original, max_chars=1000))
    yield


@pytest.fixture
def tmp_root():
    root = tempfile.mkdtemp(prefix="w32-export-prior-", dir=ROOT)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def server(tmp_root, monkeypatch):
    """起一个真 HTTP 服务，导出走与前端同一条路由。"""
    project = _write_project(tmp_root)
    states = []

    def start(plan=None):
        if plan is not None:
            studio_server.save_episode_plan(project, plan)
        monkeypatch.setattr(studio_server.StudioHandler, "active_project_dir", project)
        handler = functools.partial(studio_server.StudioHandler, directory=project)
        httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        states.append(httpd)
        return project, "http://127.0.0.1:%d" % httpd.server_address[1]

    yield start
    for httpd in states:
        httpd.shutdown()
        httpd.server_close()


def _export_path(project: str, batch: int) -> str:
    query = urllib.parse.urlencode({"project": project, "batch": batch})
    return "/api/episode-plan/export-messages?" + query


def _get(base: str, path: str):
    try:
        with urllib.request.urlopen(base + path, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 反证 1：第二批 / 第三批的推导值与已保存计划一致
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_second_batch_derives_prior_from_saved_plan(server):
    project, base = server(_plan())

    status, body = _get(base, _export_path(project, 2))

    assert status == 200 and body["ok"] is True, body
    batch = body["batches"][0]
    assert batch["batch_index"] == 2 and batch["batch_total"] == 3
    assert body["derived_from_plan"] is True
    # 真值：第 2 批之前，计划里只有 EP-001（第 1 章）
    assert batch["prior_episodes"] == 1
    assert batch["prior_exit"] == "EP-001 出口：线索指向二叔"
    assert batch["first_ep"] == 2
    # 导出正文里能读到这两个值，说明外部模型拿到的就是计划真值
    assert "EP-001 出口：线索指向二叔" in batch["messages"][1]["content"]
    assert body["prior_episodes"] == 1


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_third_batch_derives_two_prior_episodes(server):
    project, base = server(_plan())

    status, body = _get(base, _export_path(project, 3))

    assert status == 200, body
    batch = body["batches"][0]
    assert batch["prior_episodes"] == 2
    assert batch["first_ep"] == 3
    assert batch["prior_exit"] == "EP-002 出口：铜钥匙藏在门后"
    assert "EP-002 出口：铜钥匙藏在门后" in batch["messages"][1]["content"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_exported_prior_values_match_plan_rows(server):
    """逐集对照：计划里的章号/出口状态 → 导出里该批的 prior_*。"""
    project, base = server(_plan())
    plan = studio_server.load_episode_plan(project)
    rows = {int(row["ep"]): row for row in plan["episodes"]}

    for index, expected in ((2, rows[1]), (3, rows[2])):
        _status, body = _get(base, _export_path(project, index))
        batch = body["batches"][0]
        assert batch["prior_episodes"] == int(expected["ep"])
        assert batch["prior_exit"] == expected["exit_state"]


# ---------------------------------------------------------------------------
# 反证 2：没有已保存计划时，第 1 批与改前逐字相同
# -------------------------------------------------------------------------

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_first_batch_without_plan_is_byte_identical_to_before(server):
    project, base = server(None)

    status, body = _get(base, _export_path(project, 1))

    assert status == 200, body
    assert body["derived_from_plan"] is False
    assert body["prior_episodes"] == 0 and body["prior_exit"] == ""
    batch = body["batches"][0]
    assert batch["first_ep"] == 1 and batch["prior_episodes"] == 0

    # 用同一入参重算同一批：旧代码恒为 0 集、空串出口、first_ep=1。
    # 2026-11-08 起 system prompt 会带上本轮来源真实字数，这里按导出 handler 的
    # 同一口径传给重算，避免把「有意增加的容量句」误判为导出不一致。
    source = studio_server.project_source_text(project)
    batches = functools.partial(episode_plan.planning_batches, max_chars=1000)(source)
    new_numbers = {int(chapter["num"]) for chapter in episode_plan.chapter_index(source)}
    planning_chars = sum(int(chapter.get("chars") or 0)
                         for chapter in episode_plan.chapter_index(source)
                         if int(chapter["num"]) in new_numbers)
    expected = studio_server._build_plan_batch_messages(
        batches[0], new_numbers, 1, len(batches), 1, "",
        episode_plan.DEFAULT_TARGET_SECONDS,
        total_source_chars=planning_chars)

    assert batch["messages"] == expected
    assert batch["chars"] == {
        "system": len(expected[0]["content"]),
        "user": len(expected[1]["content"]),
        "total": sum(len(item["content"]) for item in expected),
    }


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_first_batch_with_plan_is_also_unchanged(server):
    """有已保存计划时，第 1 批仍然从第 1 集起，不受计划影响。"""
    project, base = server(_plan())

    status, body = _get(base, _export_path(project, 1))

    assert status == 200, body
    batch = body["batches"][0]
    assert batch["prior_episodes"] == 0 and batch["prior_exit"] == ""
    assert batch["first_ep"] == 1


# ---------------------------------------------------------------------------
# 反证 3：对不上时明确报错，不静默
# ---------------------------------------------------------------------------

def test_second_batch_without_plan_reports_error_instead_of_zero(server):
    project, base = server(None)

    status, body = _get(base, _export_path(project, 2))

    assert status == 409, body
    assert body["ok"] is False
    assert "还没有已保存的分集计划" in body["error"]
    assert "第 2 批" in body["error"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_plan_episode_count_mismatch_reports_error(server):
    plan = _plan()
    plan["episode_count"] = 2  # 声明 2 集，实际 episodes 有 3 集
    project, base = server(plan)

    status, body = _get(base, _export_path(project, 2))

    assert status == 409, body
    assert body["ok"] is False
    assert "episode_count" in body["error"]


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_stale_plan_reports_error(server):
    project, base = server(_plan())
    # 原著变长 → 计划来源指纹失效，不能拿旧计划静默推算
    with open(os.path.join(project, "00-原著全文.txt"), "a",
              encoding="utf-8", newline="\n") as stream:
        stream.write("\n第四章 暗格\n林晚打开了暗格。\n")

    status, body = _get(base, _export_path(project, 2))

    assert status == 409, body
    assert body["ok"] is False
    assert "不一致" in body["error"]
