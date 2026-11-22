# -*- coding: utf-8 -*-
"""单集一键编排（pipeline_run）状态机测试。

覆盖：
1. 正常五段推进（episodes → script → storyboard → render → delivery）；
2. 四类 needs_input：SOURCE_COVERAGE / BUDGET / ASSET_MISSING / GATE_FAILED；
3. 服务重启：running → interrupted → resume 从当前段继续；
4. 重复启动复用同一 run_id。

LLM / 付费全部 stub 掉（FakeBackend），不触网络、不写真实项目产物。
"""

import functools
import json
import os
import socketserver
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pipeline_run  # noqa: E402
import studio_server  # noqa: E402

STAGE_KEYS = ["episodes", "script", "storyboard", "render", "delivery"]

# 正常路径的编译链决策：ledger → chapters → manifest → script → model → prompts → done
NORMAL_DECISIONS = [
    {"stage": "episodes", "layer": "ledger", "action": "init", "human": "初始化台账"},
    {"stage": "episodes", "layer": "chapters", "action": "slice", "human": "切原文"},
    {"stage": "script", "layer": "manifest", "action": "fill", "human": "写保真清单"},
    {"stage": "script", "layer": "script", "action": "write", "human": "写剧本"},
    {"stage": "storyboard", "layer": "model", "action": "scaffold", "human": "生成模型"},
    {"stage": "storyboard", "layer": "prompts", "action": "apply", "human": "编译提示词"},
]


class FakeBackend:
    """把 next 与执行结果脚本化，验证编排器而不是现有生成能力。"""

    def __init__(self, decisions=None, results=None, preview=None):
        self.decisions = [dict(d) for d in (decisions or [])]
        self.results = list(results or [])
        self.preview = preview or {"ok": True, "estimated_cny": 12.5,
                                   "unknown_pricing": False, "details": {}}
        self.executed = []
        self.auto_fix_calls = []
        self.replan_calls = 0
        self.preview_calls = 0

    def next_step(self, project, ep):
        if self.decisions:
            return dict(self.decisions.pop(0))
        return {"stage": "storyboard", "layer": "done", "action": "record",
                "human": "三层产物齐", "blocking": "", "ep": ep}

    def execute(self, project, ep, action, stage):
        self.executed.append((stage, action))
        if self.results:
            return dict(self.results.pop(0))
        return {"ok": True, "kind": "none", "retryable": False,
                "reason": "", "progress": 0.95}

    def preview_paid(self, project, ep):
        self.preview_calls += 1
        return dict(self.preview)

    def auto_fix(self, project, ep, stage):
        self.auto_fix_calls.append(stage)
        return True

    def replan(self, project, ep):
        self.replan_calls += 1
        return True


@pytest.fixture()
def project():
    with tempfile.TemporaryDirectory(prefix="pipeline-run-test-") as root:
        work = os.path.join(root, "projects", "demo")
        os.makedirs(work, exist_ok=True)
        yield work


def _start(project, ep=1, style="K03"):
    result = pipeline_run.start(project, ep, style)
    assert result["ok"] and not result["reused"]
    return result["run"]


def _stage_by_key(run, key):
    return next(s for s in run.stages if s["key"] == key)


def test_normal_five_stage_run(project):
    backend = FakeBackend(NORMAL_DECISIONS)
    run = _start(project)

    # 启动即排队，五段恒定待定。
    assert run.status == "queued"
    assert [s["key"] for s in run.stages] == STAGE_KEYS
    assert all(s["state"] == "pending" for s in run.stages)

    pipeline_run.advance(run, backend)

    # 编译链全部完成，出片前必须停一次预算确认。
    assert run.status == "needs_input"
    assert run.needs_input["code"] == pipeline_run.INTERRUPT_BUDGET
    assert run.needs_input["action"] == "approve_budget"
    assert _stage_by_key(run, "episodes")["state"] == "done"
    assert _stage_by_key(run, "script")["state"] == "done"
    assert _stage_by_key(run, "storyboard")["state"] == "done"
    assert _stage_by_key(run, "render")["state"] == "needs_input"
    assert _stage_by_key(run, "delivery")["state"] == "pending"
    assert backend.preview_calls == 1
    assert ("render", "render") not in backend.executed, "确认前不得执行出片"

    token = str(run.budget["confirm_token"])
    with pytest.raises(pipeline_run.PipelineError) as denied:
        pipeline_run.resume(run.id, "wrong-token", backend=backend, project=project)
    assert denied.value.status_code == 409
    assert ("render", "render") not in backend.executed

    final = pipeline_run.resume(run.id, token, backend=backend, project=project)
    assert final.status == "done"
    assert [s["state"] for s in final.stages] == ["done"] * 5
    assert final.progress == pytest.approx(1.0)
    assert ("render", "render") in backend.executed
    assert ("delivery", "delivery") in backend.executed
    assert final.needs_input is None
    assert final.budget["approved"] is True

    # 落盘可重新读回（前端轮询读的就是这份快照）。
    reloaded = pipeline_run.load_run(project, run.id)
    assert reloaded.status == "done"
    assert reloaded.to_dict()["stages"] == final.to_dict()["stages"]


def test_needs_input_source_coverage(project):
    backend = FakeBackend([
        {"stage": "episodes", "layer": "chapters", "action": "slice",
         "blocking": pipeline_run.INTERRUPT_SOURCE,
         "reason": "第 1 集缺少原文切片，继续会丢失这部分剧情。"},
    ])
    run = _start(project)
    pipeline_run.advance(run, backend)

    assert run.status == "needs_input"
    assert run.needs_input["code"] == "SOURCE_COVERAGE"
    assert run.needs_input["action"] == "replan"
    assert run.needs_input["stage"] == "episodes"
    assert "原文切片" in run.needs_input["reason"]

    # 解除后调用 replan，再从当前段继续（后续交给下一类打断，不重复来源打断）。
    after = pipeline_run.resume(run.id, backend=backend, project=project)
    assert backend.replan_calls == 1
    assert not (after.status == "needs_input"
                and after.needs_input["code"] == "SOURCE_COVERAGE")


def test_needs_input_budget_over_limit(project):
    backend = FakeBackend(
        NORMAL_DECISIONS,
        preview={"ok": True, "estimated_cny": 62.0,
                 "unknown_pricing": False, "details": {}},
    )
    result = pipeline_run.start(project, 1, "K03", budget_limit_cny=50)
    run = result["run"]
    pipeline_run.advance(run, backend)

    assert run.status == "needs_input"
    assert run.needs_input["code"] == "BUDGET"
    assert run.needs_input["action"] == "approve_budget"
    assert run.needs_input["details"]["estimated_cny"] == 62.0
    assert run.needs_input["details"]["limit_cny"] == 50.0
    assert run.budget["over_limit"] is True
    assert "超过" in run.needs_input["reason"]
    # 一行只确认报价，不额外要求"逐项重试"之类的动作。
    assert run.needs_input["action_label"]


def test_needs_input_asset_missing(project):
    backend = FakeBackend(
        [{"stage": "episodes", "layer": "ledger", "action": "init"}],
        results=[{"ok": False, "kind": "asset", "retryable": False,
                  "reason": "缺主角参考图 3 张"}],
    )
    run = _start(project)
    pipeline_run.advance(run, backend)

    assert run.status == "needs_input"
    assert run.needs_input["code"] == "ASSET_MISSING"
    assert run.needs_input["action"] == "open_assets"
    assert _stage_by_key(run, "episodes")["state"] == "needs_input"


def test_needs_input_gate_failed_after_autofix(project):
    backend = FakeBackend(
        [{"stage": "episodes", "layer": "ledger", "action": "init"}],
        results=[
            {"ok": False, "kind": "gate", "retryable": True,
             "reason": "结构 FAIL：场次号缺失"},
            {"ok": False, "kind": "gate", "retryable": True,
             "reason": "结构 FAIL：场次号仍缺失"},
        ],
    )
    run = _start(project)
    pipeline_run.advance(run, backend)

    assert run.status == "needs_input"
    assert run.needs_input["code"] == "GATE_FAILED"
    assert run.needs_input["action"] == "open_repair"
    assert "自动重试后仍未通过" in run.needs_input["reason"]
    # 格式/结构类失败：auto_fix 一次，再复查一次（不无限重试）。
    assert backend.auto_fix_calls == ["episodes"]
    assert backend.executed == [("episodes", "init"), ("episodes", "init")]


def test_restart_marks_interrupted_then_resumes(project):
    backend = FakeBackend(NORMAL_DECISIONS)
    run = _start(project)

    # 模拟服务已在执行中被杀：磁盘上留下 running。
    run.status = "running"
    run.pid = 424242
    pipeline_run.save_run(run)
    assert pipeline_run.load_run(project, run.id).status == "running"

    # 新进程启动扫描：running → interrupted。
    assert pipeline_run.recover_all(project) == [run.id]
    interrupted = pipeline_run.load_run(project, run.id)
    assert interrupted.status == "interrupted"
    assert interrupted.needs_input is None

    # resume 从当前段继续（本测试里会推进到出片前的预算确认）。
    resumed = pipeline_run.resume(run.id, backend=backend, project=project)
    assert resumed.status == "needs_input"
    assert resumed.needs_input["code"] == "BUDGET"
    assert _stage_by_key(resumed, "episodes")["state"] == "done"
    assert _stage_by_key(resumed, "script")["state"] == "done"
    assert _stage_by_key(resumed, "storyboard")["state"] == "done"
    assert ("episodes", "init") in backend.executed


def test_start_reuses_run_id(project):
    first = pipeline_run.start(project, 3, "K01")
    second = pipeline_run.start(project, 3, "K02")

    assert first["reused"] is False
    assert second["reused"] is True
    assert second["run_id"] == first["run_id"]
    # 复用不覆盖已写入的画风与队列状态。
    stored = pipeline_run.load_run(project, first["run_id"])
    assert stored.style == "K01"
    assert stored.status == "queued"

    # 不同集不复用。
    other = pipeline_run.start(project, 4, "K01")
    assert other["run_id"] != first["run_id"]


def test_run_requires_style_and_project(project):
    with pytest.raises(pipeline_run.PipelineError) as missing_style:
        pipeline_run.start(project, 1, "")
    assert missing_style.value.status_code == 422

    with pytest.raises(pipeline_run.PipelineError) as missing_project:
        pipeline_run.start(os.path.join(project, "nope"), 1, "K01")
    assert missing_project.value.status_code == 404


def test_public_run_has_cost_result_eta_keys(project):
    """结果页扩展字段：空项目也要带键，值为 None（省略键=前端恒空）。"""
    run = _start(project)
    payload = pipeline_run.public_run(run)

    assert "cost" in payload and "result" in payload and "eta_minutes" in payload
    assert payload["cost"] == {"estimated": None, "used": None,
                              "limit": None, "currency": "CNY"}
    assert payload["result"] == {"final_video": None, "jianying_dir": None,
                                 "delivery_dir": None}
    assert payload["eta_minutes"] is None

    # 产物落盘后才回填路径；未落盘保持 None，不伪造。
    deliver = os.path.join(project, "deliver")
    os.makedirs(os.path.join(deliver, "ep-001_jianying"), exist_ok=True)
    with open(os.path.join(deliver, "ep-001_roughcut.mp4"), "wb") as handle:
        handle.write(b"\x00" * 32)
    filled = pipeline_run.public_run(run)["result"]
    assert filled["final_video"] == "/deliver/ep-001_roughcut.mp4"
    assert filled["jianying_dir"] == os.path.join(deliver, "ep-001_jianying")
    assert filled["delivery_dir"] == deliver


def _rewrite_updated_at(project, run, updated_at):
    """绕过 save_run 改时间戳：列表排序测的是快照里的 updated_at 本身。"""
    run.updated_at = updated_at
    with open(pipeline_run.run_path(project, run.id), "w", encoding="utf-8") as handle:
        handle.write(json.dumps(run.to_dict(), ensure_ascii=False, indent=2))


def test_list_runs_filters_running(project):
    queued = _start(project, ep=1)
    running = _start(project, ep=2)
    running.status = "running"
    pipeline_run.save_run(running)
    interrupted = _start(project, ep=3)
    interrupted.status = "interrupted"
    pipeline_run.save_run(interrupted)
    done = _start(project, ep=4)
    done.status = "done"
    pipeline_run.save_run(done)
    failed = _start(project, ep=5)
    failed.status = "failed"
    pipeline_run.save_run(failed)

    listing = pipeline_run.list_runs(project, status="running", limit=20)
    assert listing["ok"] is True
    ids = {row["id"] for row in listing["runs"]}
    statuses = {row["status"] for row in listing["runs"]}
    assert queued.id in ids and running.id in ids and interrupted.id in ids
    assert done.id not in ids and failed.id not in ids
    assert statuses <= set(pipeline_run.RUNNING_STATUSES)
    # 摘要必备键（前端「继续上次」只读这一行）。
    for key in ("id", "drama", "episode", "status", "current_ep",
                "progress", "updated_at", "label"):
        assert key in listing["runs"][0]

    everything = pipeline_run.list_runs(project, status="all", limit=20)
    all_ids = {row["id"] for row in everything["runs"]}
    assert {queued.id, running.id, interrupted.id, done.id, failed.id} <= all_ids


def test_list_runs_limit(project):
    runs = [_start(project, ep=ep) for ep in range(1, 7)]
    for index, run in enumerate(runs, 1):
        # 时间戳逐条递增，确保排序可验证（同一秒创建会并列）。
        _rewrite_updated_at(project, run, "2026-01-0%dT10:00:00+08:00" % index)

    limited = pipeline_run.list_runs(project, status="running", limit=2)
    assert len(limited["runs"]) == 2
    assert [row["id"] for row in limited["runs"]] == [runs[-1].id, runs[-2].id]

    # 上限 20：超过上限不放大，非法值退回默认 5。
    assert len(pipeline_run.list_runs(project, status="all", limit=99)["runs"]) == 6
    assert len(pipeline_run.list_runs(project, status="all", limit="abc")["runs"]) == 5


def test_public_run_cost_has_limit(project):
    """费用行必须带 limit：设过预算回填数字，没设过回 None（不能省略键）。"""
    run = _start(project)
    plain = pipeline_run.public_run(run)["cost"]
    assert set(plain) == {"estimated", "used", "limit", "currency"}
    assert plain["limit"] is None and plain["currency"] == "CNY"

    # 用户在闸门填过上限：limit 原样回填，estimated/used/currency 仍在。
    capped = pipeline_run.start(project, 2, "K03", budget_limit_cny=50)["run"]
    cost = pipeline_run.public_run(capped)["cost"]
    assert cost["limit"] == pytest.approx(50.0)
    assert "estimated" in cost and "used" in cost and cost["currency"] == "CNY"

    # 闸门批准的金额落进 budget 后，limit 不跟着变成报价。
    capped.budget["estimated_cny"] = 62.0
    assert pipeline_run.public_run(capped)["cost"]["limit"] == pytest.approx(50.0)


def test_run_summary_has_drama_name_not_path(project):
    """摘要里的 drama_name 是给人看的书名，绝不能是绝对路径。"""
    _start(project)
    player = _start(project, ep=2)
    player.updated_at = "2099-01-01T00:00:00+08:00"
    pipeline_run.save_run(player)

    row = pipeline_run.list_runs(project, status="all", limit=1)["runs"][0]
    assert "drama_name" in row
    # 没有 drama_meta.json 时退回项目目录名，而不是 run.project 的完整路径。
    assert row["drama_name"] == os.path.basename(project)
    assert os.path.isabs(row["drama_name"]) is False
    assert row["drama_name"] != project
    assert os.sep not in str(row["drama_name"])
    assert "/" not in str(row["drama_name"])

    # 写了 drama_meta.json 的 name 就优先用它。
    with open(os.path.join(project, "drama_meta.json"), "w", encoding="utf-8") as handle:
        json.dump({"name": "长夜无声"}, handle, ensure_ascii=False)
    named = pipeline_run.list_runs(project, status="all", limit=1)["runs"][0]
    assert named["drama_name"] == "长夜无声"
    assert named["drama"] != named["drama_name"]


def test_run_summary_drama_name_none_without_project(project):
    """project 为空/不可解析时是 None，而不是空串或 cwd 路径。"""
    run = _start(project)
    run.project = ""
    assert pipeline_run._run_summary(run)["drama_name"] is None

# ───────────────────────── resume_async（HTTP 入口异步化） ─────────────────────────


def _wait_status(project, run_id, expected, timeout=10.0):
    """轮询磁盘快照直到进入预期状态：resume_async 的 advance 在后台线程。"""
    deadline = time.time() + timeout
    snapshot = pipeline_run.load_run(project, run_id)
    while snapshot.status not in expected and time.time() < deadline:
        time.sleep(0.01)
        snapshot = pipeline_run.load_run(project, run_id)
    return snapshot


def _stop_at_budget(project, backend):
    """跑完编译链，停在出片前的预算确认，返回 (run, token)。"""
    run = _start(project)
    pipeline_run.advance(run, backend)
    assert run.status == "needs_input"
    assert run.needs_input["code"] == pipeline_run.INTERRUPT_BUDGET
    return run, str(run.budget["confirm_token"])


def test_resume_async_token_mismatch_is_sync_409(project):
    """token 不匹配必须在请求线程内抛 409（不能退化成后台 failed）。"""
    backend = FakeBackend(NORMAL_DECISIONS)
    run, token = _stop_at_budget(project, backend)

    with pytest.raises(pipeline_run.PipelineError) as denied:
        pipeline_run.resume_async(run.id, "wrong-token", project=project,
                                  backend=backend)
    assert denied.value.status_code == 409

    # 状态没被推进，也没触发任何后台执行。
    stored = pipeline_run.load_run(project, run.id)
    assert stored.status == "needs_input"
    assert stored.needs_input["code"] == pipeline_run.INTERRUPT_BUDGET
    assert ("render", "render") not in backend.executed
    # 错误文案不含真实 token（PipelineError 无 .message，文案即 args[0]）。
    assert token not in str(denied.value)
    assert token not in str(denied.value.args[0])
    # payload 按既有契约回传 needs_input（前端重试要读 confirm_token），不改该契约。
    assert "needs_input" in denied.value.payload


def test_resume_async_returns_running_then_finishes_in_background(project):
    """同步段返回 running（不是 done），advance 在后台跑到终态。"""
    backend = FakeBackend(NORMAL_DECISIONS)
    run, token = _stop_at_budget(project, backend)
    last_seq = max((int(e.get("seq") or 0) for e in run.events), default=0)

    resumed = pipeline_run.resume_async(run.id, token, project=project,
                                       backend=backend)
    # 同步段已完成的推进：清打断、批准报价、token 用后即弃。
    assert resumed.status == "running"
    assert resumed.needs_input is None
    assert resumed.budget["approved"] is True
    assert "confirm_token" not in resumed.budget
    # token 只用于比对：resume 新增的事件里不出现明文。
    new_events = [e for e in resumed.events if int(e.get("seq") or 0) > last_seq]
    assert new_events, "同步段应记录 interrupt.resolved"
    assert token not in json.dumps(new_events, ensure_ascii=False)

    final = _wait_status(project, run.id, ("done", "needs_input", "failed"))
    assert final.status == "done"
    assert [s["state"] for s in final.stages] == ["done"] * 5
    assert ("render", "render") in backend.executed
    assert ("delivery", "delivery") in backend.executed


def test_resume_async_done_run_does_not_start_thread(project, monkeypatch):
    """已 done 的 run 直接返回：不起线程、不重复执行、不改快照。"""
    backend = FakeBackend(NORMAL_DECISIONS)
    run, token = _stop_at_budget(project, backend)
    done = pipeline_run.resume(run.id, token, backend=backend, project=project)
    assert done.status == "done"
    executed_before = len(backend.executed)

    started = []

    class _RecordingThread:
        def __init__(self, *args, **kwargs):
            started.append(kwargs.get("target"))
            self.daemon = bool(kwargs.get("daemon"))

        def start(self):
            pass

    monkeypatch.setattr(pipeline_run.threading, "Thread", _RecordingThread)

    again = pipeline_run.resume_async(run.id, project=project, backend=backend)

    assert again.status == "done"
    assert started == [], "done 的 run 不应启动后台线程"
    assert len(backend.executed) == executed_before
    assert pipeline_run.load_run(project, run.id).status == "done"


def test_resume_async_source_interrupt_replans_before_return(project):
    """SOURCE_COVERAGE 的 replan 属于同步段：返回时已完成，之后才后台推进。"""
    backend = FakeBackend([
        {"stage": "episodes", "layer": "chapters", "action": "slice",
         "blocking": pipeline_run.INTERRUPT_SOURCE,
         "reason": "第 1 集缺少原文切片，继续会丢失这部分剧情。"},
    ])
    run = _start(project)
    pipeline_run.advance(run, backend)
    assert run.needs_input["code"] == pipeline_run.INTERRUPT_SOURCE

    resumed = pipeline_run.resume_async(run.id, project=project, backend=backend)
    assert backend.replan_calls == 1, "replan 必须在请求线程内完成"
    assert resumed.status == "running"
    assert resumed.needs_input is None

    final = _wait_status(project, run.id, ("needs_input", "done", "failed"))
    assert final.status == "needs_input"
    assert final.needs_input["code"] == pipeline_run.INTERRUPT_BUDGET

# ───────────────────────── 费用归集（任务台账 → cost.used / budget.spent_cny） ─────────────────────────


@pytest.fixture()
def clean_tasks():
    """任务台账是进程级单例：用例前后各清一次，避免用例之间互相串账。"""
    import task_tracker

    task_tracker.reset()
    try:
        yield task_tracker
    finally:
        task_tracker.reset()


def _record_paid(tracker, run_id, amount, **extra):
    """模拟一条已结算的付费任务：费用写在 meta，归属写在 meta.run_id。"""
    meta = {"run_id": run_id, "cost_cny": amount}
    meta.update(extra)
    return tracker.start("image", "付费出图", meta=meta)


def test_cost_used_sums_only_same_run(project, clean_tasks):
    """同一 run 的多笔累加；其他 run 与无归属任务一律不计。"""
    first = _start(project, ep=1)
    second = _start(project, ep=2)

    _record_paid(clean_tasks, first.id, 0.15)
    _record_paid(clean_tasks, first.id, 0.25)
    _record_paid(clean_tasks, second.id, 9.9)
    _record_paid(clean_tasks, "", 5.0)          # 无 run_id：不能算进任何 run

    assert pipeline_run.public_run(first)["cost"]["used"] == pytest.approx(0.40)
    assert pipeline_run.public_run(second)["cost"]["used"] == pytest.approx(9.9)


def test_cost_used_none_without_paid_records(project, clean_tasks):
    """没有付费记录时 used 必须是 None（前端显示「暂无」），不能被 0 冒充。"""
    run = _start(project)

    assert pipeline_run.public_run(run)["cost"]["used"] is None
    # 预算里的 spent_cny 仍是初始化值（未花过钱），不等于「已花费」。
    assert run.budget["spent_cny"] == pytest.approx(0.0)


def test_save_run_persists_spent_cny(project, clean_tasks):
    """落盘快照带上已花费；任务淘汰后也不能归零（同一口径兜底）。"""
    run = _start(project)
    _record_paid(clean_tasks, run.id, 1.2)

    pipeline_run.save_run(run)
    stored = pipeline_run.load_run(project, run.id)
    assert stored.budget["spent_cny"] == pytest.approx(1.2)
    assert pipeline_run.public_run(stored)["cost"]["used"] == pytest.approx(1.2)

    # 台账淘汰/重启后任务消失：已计入快照的金额保持，不回到 None。
    clean_tasks.reset()
    assert pipeline_run.public_run(stored)["cost"]["used"] == pytest.approx(1.2)


# ───────────────────────── 取消（cancelled 终态，§P4） ─────────────────────────


def test_cancel_during_advance_is_terminal_and_keeps_done_stages(project):
    """取消落 cancelled：不是 failed，已完成阶段保留，不再开新阶段。"""
    warm = FakeBackend(NORMAL_DECISIONS)
    run, token = _stop_at_budget(project, warm)
    assert [s["state"] for s in run.stages[:3]] == ["done"] * 3

    started, release = threading.Event(), threading.Event()

    class BlockingRenderBackend(FakeBackend):
        """把 render 卡住，模拟「推进线程正在跑」时收到取消。"""

        def execute(self, project, ep, action, stage):
            if stage == "render":
                started.set()
                release.wait(5)
            return super().execute(project, ep, action, stage)

    pipeline_run.resume_async(run.id, token, project=project,
                              backend=BlockingRenderBackend())
    assert started.wait(3), "render 阶段应已开始执行"

    requested = pipeline_run.request_cancel(run.id, project=project)
    assert requested["cancel_requested"] is True
    release.set()

    final = _wait_status(project, run.id, ("cancelled", "done", "failed"), timeout=2.0)
    assert final.status == "cancelled"
    assert final.last_error == ""
    types = [event["type"] for event in final.events]
    assert "run.cancelled" in types
    assert "run.failed" not in types
    # render 在取消到达前已经跑完，属于既成事实；delivery 不再开始。
    assert [s["state"] for s in final.stages[:4]] == ["done"] * 4
    assert final.stages[4]["state"] == "cancelled"
    assert final.needs_input is None
    assert pipeline_run._run_label(final) == "第 %d 集已取消" % run.ep


def test_cancel_without_advance_writes_terminal_and_is_not_resumable(project):
    """没有推进线程时，取消请求自己写终态，不留悬空 running。"""
    run = _start(project)
    assert run.status == "queued"

    first = pipeline_run.request_cancel(run.id, project=project)
    assert first["status"] == "cancelled"

    stored = pipeline_run.load_run(project, run.id)
    assert stored.status == "cancelled"
    assert stored.needs_input is None
    assert stored.stages[0]["state"] == "cancelled"
    assert [s["state"] for s in stored.stages[1:]] == ["pending"] * 4

    # 幂等：重复取消不报错、不改成 failed。
    again = pipeline_run.request_cancel(run.id, project=project)
    assert again["status"] == "cancelled"

    # 终态：不进「继续上次」，也不能续跑。
    running_ids = [row["run_id"] for row in
                   pipeline_run.list_runs(project, status="running")["runs"]]
    assert run.id not in running_ids
    all_ids = [row["run_id"] for row in
               pipeline_run.list_runs(project, status="all")["runs"]]
    assert run.id in all_ids

    with pytest.raises(pipeline_run.PipelineError) as denied:
        pipeline_run.resume(run.id, project=project, backend=FakeBackend(NORMAL_DECISIONS))
    assert denied.value.status_code == 409


def test_failed_and_cancelled_records_are_distinguishable(project):
    """失败留 last_error + run.failed；取消清空并记 run.cancelled；成功不受影响。"""

    class ExplodingBackend(FakeBackend):
        def execute(self, project, ep, action, stage):
            raise RuntimeError("上游 502")

    failing = _start(project)
    pipeline_run.advance(failing, ExplodingBackend(NORMAL_DECISIONS))
    failed = pipeline_run.load_run(project, failing.id)
    assert failed.status == "failed"
    assert "上游 502" in failed.last_error
    assert "run.failed" in [e["type"] for e in failed.events]

    class InterruptedBackend(FakeBackend):
        def execute(self, project, ep, action, stage):
            raise InterruptedError("大模型请求已取消")

    cancelled_run = _start(project)
    assert cancelled_run.id != failing.id
    pipeline_run.advance(cancelled_run, InterruptedBackend(NORMAL_DECISIONS))
    cancelled = pipeline_run.load_run(project, cancelled_run.id)
    assert cancelled.status == "cancelled"
    assert cancelled.last_error == ""
    assert "run.cancelled" in [e["type"] for e in cancelled.events]
    assert "run.failed" not in [e["type"] for e in cancelled.events]
    assert pipeline_run._run_label(cancelled) == "第 %d 集已取消" % cancelled.ep

    # 成功路径不被新状态影响：照常推进到 done。
    ok_run, token = _stop_at_budget(project, FakeBackend(NORMAL_DECISIONS))
    done = pipeline_run.resume(ok_run.id, token, project=project, backend=FakeBackend())
    assert done.status == "done"
    assert [s["state"] for s in done.stages] == ["done"] * 5


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_http_cancel_route_reports_terminal_status(project):
    """HTTP 入口如实回报 cancelled；已结束的 run 不能取消。"""
    projects_root = os.path.join(ROOT, "projects")
    old_active = studio_server.StudioHandler.active_project_dir
    server = None
    try:
        with tempfile.TemporaryDirectory(prefix="pipeline-cancel-http-",
                                         dir=projects_root) as work:
            run = _start(work)
            studio_server.StudioHandler.active_project_dir = work
            handler = functools.partial(studio_server.StudioHandler, directory=work)
            server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % server.server_address[1]
            url = base + "/api/pipeline/run/%s/cancel" % run.id

            status, payload = _post_json(url, {"project": work})
            assert status == 200, payload
            assert payload["status"] == "cancelled", payload
            assert payload["cancel_requested"] is True

            # 已 cancelled：幂等 200，不是 409。
            status, payload = _post_json(url, {"project": work})
            assert status == 200 and payload["status"] == "cancelled", payload

            # done 是另一个终态：显式 409，不假装成功。
            stored = pipeline_run.load_run(work, run.id)
            stored.status = "done"
            pipeline_run.save_run(stored)
            status, payload = _post_json(url, {"project": work})
            assert status == 409, payload

            status, payload = _post_json(
                base + "/api/pipeline/run/run_missing/cancel", {"project": work})
            assert status == 404, payload
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        studio_server.StudioHandler.active_project_dir = old_active


def _post_json(url, body):
    request = urllib.request.Request(
        url, json.dumps(body).encode("utf-8"),
        {"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.getcode(), json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


# ───────────────────────── 快照版本与迁移（§P5） ─────────────────────────


def _write_snapshot(project, run, mutate):
    """按 mutate 改写 run 的快照文件（造旧版 / 伪造高版本用）。"""
    payload = run.to_dict()
    mutate(payload)
    path = pipeline_run.run_path(project, run.id)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def _file_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def test_legacy_snapshot_without_version_reads_with_full_fields(project):
    """无版本字段的旧快照：能读出，字段齐全，且读取不改原文件。"""
    run = _start(project)
    path = _write_snapshot(project, run, lambda raw: raw.pop("schema_version"))
    before = _file_bytes(path)

    loaded = pipeline_run.load_run(project, run.id)
    assert loaded.schema_version == pipeline_run.RUN_SCHEMA_VERSION
    assert (loaded.id, loaded.status, loaded.ep) == (run.id, "queued", run.ep)
    assert [s["key"] for s in loaded.stages] == STAGE_KEYS
    assert [s["state"] for s in loaded.stages] == ["pending"] * 5
    assert loaded.created_at and loaded.updated_at
    assert isinstance(loaded.attempts, dict) and isinstance(loaded.budget, dict)
    assert isinstance(loaded.events, list) and isinstance(loaded.last_error, str)
    assert set(loaded.to_dict()) == set(run.to_dict())
    # 版本号被读取侧真正用上：列表摘要回的是当前版本，不是旧值。
    row = pipeline_run.list_runs(project, status="running", limit=20)["runs"][0]
    assert row["run_id"] == run.id and row["schema_version"] == pipeline_run.RUN_SCHEMA_VERSION
    assert _file_bytes(path) == before


def test_migrate_snapshot_twice_is_byte_identical(project):
    """同一份旧快照迁移两次逐字节相同；显式升级也只写一次。"""
    run = _start(project)
    raw = run.to_dict()
    for key in ("schema_version", "pid", "last_error", "attempts", "events",
                "created_at", "updated_at"):
        raw.pop(key, None)
    first = json.dumps(pipeline_run.migrate_snapshot(raw), ensure_ascii=False, indent=2)
    second = json.dumps(pipeline_run.migrate_snapshot(json.loads(first)),
                        ensure_ascii=False, indent=2)
    assert first == second
    assert json.loads(first)["schema_version"] == pipeline_run.RUN_SCHEMA_VERSION

    path = _write_snapshot(project, run, lambda payload: payload.pop("schema_version"))
    assert pipeline_run.upgrade_run_file(path) is True
    upgraded = _file_bytes(path)
    assert pipeline_run.upgrade_run_file(path) is False, "已是当前版本不得再写盘"
    assert _file_bytes(path) == upgraded


def test_higher_schema_version_is_unreadable_and_file_untouched(project):
    """高版本快照明确报错，列表标 unreadable，绝不静默降级、不改文件。"""
    run = _start(project)

    def _bump(raw):
        raw["schema_version"] = 9
        raw["status"] = "running"

    path = _write_snapshot(project, run, _bump)
    before = _file_bytes(path)

    with pytest.raises(pipeline_run.UnsupportedRunSnapshot) as raised:
        pipeline_run.load_run(project, run.id)
    assert raised.value.status_code == 409
    assert raised.value.payload["schema_version"] == 9
    assert "9" in str(raised.value) and "2" in str(raised.value), str(raised.value)

    with pytest.raises(pipeline_run.UnsupportedRunSnapshot):
        pipeline_run.find_run(run.id, root=project)

    # running 过滤也藏不住它：升级提示必须能被看到。
    row = next(item for item in
               pipeline_run.list_runs(project, status="running", limit=20)["runs"]
               if item["run_id"] == run.id)
    assert row["status"] == "unreadable"
    assert row["schema_version"] == 9
    assert row["supported_schema_version"] == pipeline_run.RUN_SCHEMA_VERSION
    assert "9" in row["error"] and "2" in row["error"]

    # 启动恢复不崩、不按低版本改成 interrupted；start 也不拿它复用。
    assert pipeline_run.recover_all(project) == []
    restarted = pipeline_run.start(project, 1, "K03")
    assert restarted["reused"] is False and restarted["run"].id != run.id
    assert _file_bytes(path) == before


def test_new_snapshot_carries_current_version(project):
    """新写盘必须带当前版本号（写盘侧，不是只读侧）。"""
    run = _start(project)
    with open(pipeline_run.run_path(project, run.id), encoding="utf-8") as handle:
        stored = json.load(handle)
    assert stored["schema_version"] == pipeline_run.RUN_SCHEMA_VERSION
    assert pipeline_run.load_run(project, run.id).schema_version == \
        pipeline_run.RUN_SCHEMA_VERSION
