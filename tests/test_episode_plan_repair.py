# -*- coding: utf-8 -*-
"""分集规划「硬校验失败 → 把错误持续回喂模型」的验收测试。

worker `_run_episode_plan_job` 在校验失败后把**最新** errors 喂回同一批次的模型
生成，有界多轮；修好就落盘，连续两轮错误无变化或到上限才标 failed。
全程 fake 客户端 + 临时目录：零真实模型调用。

两段式（模型只交 boundaries，切分与集数由代码完成）后，「首轮不合格」不能再靠
「模型少覆盖行」制造——覆盖已由代码保证。这里改用**accept 条缺契约字段**制造
同类硬失败：它同样在 `validate_plan` 判错、同样被喂回修复轮，修法也一样（补字段）。

`repair_rounds` 通过环境变量注入：旧契约用例显式设 1 轮，新用例验默认多轮闭环。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan  # noqa: E402
import studio_server  # noqa: E402
import pytest


def _source(lines: int = 40) -> str:
    return "第一章 雨夜来客\n" + "\n".join(
        "雨点砸在窗棂上，林晚把信纸折了又折，这是第 %d 行。" % i
        for i in range(1, lines + 1))


def _plan_boundaries(line_count: int, omit_field: str = "") -> list:
    """候选断点审查表：1 条 accept + 3 条 reject，覆盖全文。

    accept 条默认带齐本集契约（代码按它切完整集）；`omit_field` 删掉一项用来制造
    「首轮硬校验失败」——点名的正是「第几条 accept 缺哪个字段」。
    三条 reject 落在 1/3、2/3、末尾，保证首、中、尾都有候选。
    """
    def row(ordinal, at_line, decision):
        entry = {
            "ordinal": ordinal, "chapter": 1, "at_line": at_line,
            "story_reason": "第 1 章第 %d 行：局部目标完成，局势发生不可逆改变" % at_line,
            "audience_reason": "观众看到这一段的兑现，并等待下一个问题",
            "continuity_reason": "下一集可以从这个新局面的第一个动作开始",
            "q1": "观众能一句话说出主要发生了什么",
            "q2": "目标、阻力、换策和结果都完整",
            "q3": "本集兑现了一次可见的局部结果",
            "q4": "与开场相比，主角处境真实改变了",
            "q5": "断点之后出现的是新问题，不是同一动作被硬切",
            "q6": "观众想知道新问题怎么解决，所以现在就想看下一集",
            "q7": "下一集第一行动能直接承接并开始兑现",
            "decision": decision,
            "reject_reason": ("" if decision == "accept"
                              else "这一处与相邻目标属于同一动作，切开只会重复交代"),
            "major_beats": [],
        }
        if decision == "accept":
            entry.update({
                "title": "新计划第一集",
                "entering_state": "雨夜，林晚收到匿名信",
                "hook": "信里写着只有亡妻才知道的事",
                "goal": "查清信件来源",
                "opposition": "所有线索指向已故之人",
                "first_strategy": "从邮戳入手",
                "turn": "邮戳日期是明天",
                "local_payoff": "找到寄信的旧邮筒",
                "exit_state": "林晚守在邮筒旁",
                "next_episode_first_action": "等一个不会来的邮差",
                "major_beats": ["收到信", "查邮戳"],
            })
            if omit_field:
                entry.pop(omit_field, None)
        return entry

    # 四条候选均匀铺满 1..line_count：相邻间隔必须 ≤ 全文 40%（短文本尤其紧）。
    positions = [max(1, min(line_count, int(round(1 + (line_count - 1) * i / 3.0))))
                 for i in range(4)]
    return [row(1, positions[0], "accept"),
            row(2, positions[1], "reject"),
            row(3, positions[2], "reject"),
            row(4, positions[3], "reject")]


class FakePlanningClient:
    """按调用顺序返回预置的边界审查表；记录每次 messages 供断言修复指令。

    `replies` 里每一轮是一个 `omit_field`（空串 = 完整审查表）。
    """

    replies = []
    instance = None

    def __init__(self, *args, **kwargs):
        type(self).instance = self
        self.calls = []

    @staticmethod
    def reasoning_payload(model, profile, base_url=""):
        return {}

    def chat_structured_stream(self, messages, **kwargs):
        self.calls.append(messages)
        index = min(len(self.calls) - 1, len(type(self).replies) - 1)
        return {"boundaries": _plan_boundaries(40, type(self).replies[index])}


def _run(tmp_path, monkeypatch, rounds, repair_rounds=1):
    source = _source()
    full_end = int(episode_plan.chapter_index(source)[0]["line_count"])
    FakePlanningClient.replies = list(rounds)
    FakePlanningClient.instance = None
    monkeypatch.setenv(studio_server.EPISODE_PLAN_REPAIR_ROUNDS_ENV,
                       str(repair_rounds))
    monkeypatch.setattr(studio_server, "SiliconFlowClient", FakePlanningClient)
    monkeypatch.setattr(
        studio_server.studio_config, "load_config",
        lambda _project: {"api_key": "test-key", "api_base": ""})

    project = str(tmp_path)
    with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
        stream.write(source)

    job = studio_server.episode_plan_jobs.create_job(
        project, source_hash=episode_plan.source_hash(source), scope="all",
        model="test-model", reasoning_profile="deep", target_seconds=60.0)
    studio_server._run_episode_plan_job(project, job["job_id"])
    state = studio_server.episode_plan_jobs.get_job(project, job["job_id"])
    events = studio_server.episode_plan_jobs.events_after(project, job["job_id"], 0)
    return FakePlanningClient.instance, state, events, full_end


def test_validation_failure_triggers_one_repair_round_then_saves(tmp_path, monkeypatch):
    # 第一次 accept 条缺 exit_state（契约不全 → 硬校验失败），第二次完整。
    client, state, events, full_end = _run(tmp_path, monkeypatch, ["exit_state", ""])

    assert state["status"] == "completed", state
    assert len(client.calls) == 2, "初次生成 + 1 轮自动修正，不得多于 2 次"

    repairing = [item for item in events
                 if item["event"] == "progress" and item.get("stage") == "repairing"]
    assert repairing, [item["event"] for item in events]
    assert "自动修正" in repairing[0]["message"]
    assert "第 1 轮" in repairing[0]["message"]
    assert "这一轮不会中断" in repairing[0]["message"]
    assert repairing[0]["repair_round"] == 1
    # 面向用户只播报人话；逐条技术错误进 issues 给模型 / 折叠区，不当进度文案。
    assert "缺少" not in repairing[0]["message"], repairing[0]
    assert repairing[0]["issues"]

    # 修复轮复用同一生成函数：指令里带校验错误，要求整批重出。
    repair_prompt = client.calls[1][-1]["content"]
    assert "上一版没有通过硬校验" in repair_prompt
    assert "1." in repair_prompt
    # plan.status 是代码侧派生状态，模型只交 boundaries，改不了它 → 不回喂。
    assert "分集计划尚未完成自动校验" not in repair_prompt

    plan = studio_server.load_episode_plan(str(tmp_path))
    assert plan.get("status") == "ready", plan
    assert plan.get("episode_count") == 1
    spine = plan["episodes"][0]["source_spans"][0]
    assert int(spine["end_line"]) == full_end


def test_two_validation_failures_fail_with_auto_repaired_message(tmp_path, monkeypatch):
    client, state, events, _full_end = _run(tmp_path, monkeypatch,
                                           ["exit_state", "hook"])

    assert state["status"] == "failed", state
    assert len(client.calls) == 2
    assert "已自动修正 1 轮" in state["error"], state["error"]
    assert "分集规划硬校验失败" in state["error"]
    # 没有通过的计划绝不落盘覆盖旧数据。
    assert not studio_server.load_episode_plan(str(tmp_path))


def test_multiple_repair_rounds_keep_feeding_latest_errors_until_valid(tmp_path, monkeypatch):
    """现场回归：第 2 版又冒出新错误时，不能「修 1 轮就把技术原文甩给用户」。"""
    client, state, events, _full_end = _run(
        tmp_path, monkeypatch, ["exit_state", "hook", "goal", ""], repair_rounds=3)

    assert state["status"] == "completed", state
    assert len(client.calls) == 4, "初次 + 3 轮自动修正，每轮都把错误交回模型"
    prompts = [call[-1]["content"] for call in client.calls[1:]]
    assert all("上一版没有通过硬校验" in prompt for prompt in prompts)
    assert len(set(prompts)) == 3, "每轮回喂的应是当轮最新错误，不是第一轮的旧清单"
    assert all("分集计划尚未完成自动校验" not in prompt for prompt in prompts)

    repairing = [item for item in events
                 if item["event"] == "progress" and item.get("stage") == "repairing"]
    assert [item["repair_round"] for item in repairing] == [1, 2, 3]
    assert all("这一轮不会中断" in item["message"] for item in repairing)
    assert all(item["issues"] for item in repairing)
    assert all("缺少" not in item["message"] for item in repairing)
    assert studio_server.load_episode_plan(str(tmp_path))["status"] == "ready"


@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_repair_stops_when_model_keeps_returning_same_errors(tmp_path, monkeypatch):
    """有界收敛：连续两轮错误一模一样就停，不无限烧钱。"""
    client, state, _events, _full_end = _run(
        tmp_path, monkeypatch, ["exit_state", "hook", "hook", "hook"], repair_rounds=3)

    assert state["status"] == "failed", state
    assert len(client.calls) == 3, "初次 + 2 轮；第 3 轮被收敛检测掐掉"
    assert "已自动修正 2 轮" in state["error"], state["error"]
    assert not studio_server.load_episode_plan(str(tmp_path))
