# -*- coding: utf-8 -*-
"""剧本写入链路「完整性复检 + 自动续写」的验收测试（契约 `C-SCRIPT-DRAFT-FLOW@1`）。

三条路径：

1. 首轮即完整 → **净稿 + 出处台账各 1 次调用**（无修复/续写），落正稿；
2. 首轮被截断（`_truncated=True`）→ 至少 1 次续写、续写后完整 → 落正稿，
   且正稿与分析侧车都不含 `_finish_reason` / `_truncated` / `_json_repaired`；
3. 续写 2 轮仍停在半句（`blocking` 里的可续写硬门）→ 422 + `ep-NNN.failed.json`
   （含 `completeness`）、不写正稿、不作废旧下游（旧审核标记与旧分镜原样保留）。

第 3 条刻意不用「集末钩子没兑现」制造续写：hook 兑现已降为 advisory（不阻断）。
全程 fake 客户端 + `tmp_path` 隔离：**不访问真实模型、不产生费用、不读写 `projects/**`**。
"""

import copy
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import episode_plan  # noqa: E402
import llm_cancellation  # noqa: E402
import script_editorial  # noqa: E402
import studio_server  # noqa: E402

SOURCE = "第一章 祠堂\n叶飞走进祠堂。对手挡住他。证据落在石阶上。\n"

# 本集的锁定契约：10 个字段全部非空 + 三条 major_beats（都能在 GOOD_DRAFT 里落点）。
PLAN_EPISODE = {
    "ep": 1,
    "episode_id": "EP-001",
    "source_spans": [{"chapter": 1, "start_line": 1, "end_line": 2,
                      "source_refs": ["CH-001"]}],
    "title": "证据现身",
    "entering_state": "叶飞走进祠堂",
    "hook": "证据上的名字露出一角",
    "goal": "拿回证据",
    "opposition": "对手挡路",
    "first_strategy": "逼近石阶",
    "turn": "证据滑到地面",
    "local_payoff": "证据上露出新名字",
    "exit_state": "名字指向陌生人",
    "next_episode_first_action": "追查这个名字",
    "major_beats": ["叶飞走进祠堂", "对手横跨一步挡住石阶", "证据滑到地面"],
    # 先列后拆：一集一处不可逆状态变化（计划必须带清单依据）。
    "state_changes": [{
        "ordinal": 1, "change": "名字指向陌生人",
        "evidence": "第 1 章第 1-2 行", "hook": "证据上的名字露出一角",
    }],
}

HOOK_QUESTION = "这个名字是谁的"
# 第三轮仍未兑现的钩子：正文里完全不出现，续写也不补。
UNPAID_HOOK_QUESTION = "族谱上的陌生印记是谁留下的"

GOOD_DRAFT = {
    "schema_version": 2,
    "title": "证据现身",
    "summary": "叶飞进入祠堂索回证据，对手阻拦，证据在争执中露出新的名字。",
    "episode_intent": {
        "promise": "证据现身", "protagonist_goal": "拿回证据",
        "antagonist_pressure": "对手挡路", "turn": "证据滑到地面",
        "hook_question": HOOK_QUESTION,
    },
    "source_map": [
        {"id": "S1", "quote": "叶飞走进祠堂", "location": "第1章/1", "role": "action"},
        {"id": "S2", "quote": "对手挡住他", "location": "第1章/2", "role": "action"},
        {"id": "S3", "quote": "证据落在石阶上", "location": "第1章/3", "role": "prop"},
    ],
    "characters": [
        {"name": "叶飞", "role": "主角", "goal": "拿回证据", "obstacle": "对手",
         "arc_state": "寻找→发现线索", "visual_anchor": "青衫", "voice_profile": "低沉",
         "source_refs": ["S1"]},
        {"name": "对手", "role": "对手", "goal": "扣住证据", "obstacle": "叶飞",
         "arc_state": "拦截→暴露", "visual_anchor": "黑袍", "voice_profile": "冷硬",
         "source_refs": ["S2"]},
    ],
    "adaptation_log": [{"source_refs": ["S1", "S2", "S3"], "operation": "retain",
                        "reason": "保留核心冲突"}],
    "relationship_deltas": [],
    "props_threads": [],
    "open_questions": [],
    "scenes": [{
        "name": "祠堂 · 日 · 内", "function": "引爆争夺", "objective": "拿回证据",
        "obstacle": "对手挡路", "tactic": "逼近后抢夺", "subtext": "双方都想确认对方底牌",
        "value_start": "证据无主", "value_end": "证据带出新名字", "visual_anchor": "石阶与证据",
        "source_refs": ["S1", "S2", "S3"],
        "beats": [
            {"type": "action", "text": "叶飞走进祠堂，停在石阶下。", "source_refs": ["S1"]},
            {"type": "dialogue", "speaker": "叶飞", "mark": "", "function": "施压",
             "text": "把证据还给我。", "source_refs": ["S1"]},
            {"type": "action", "text": "对手横跨一步挡住石阶，证据滑到地面。",
             "source_refs": ["S2", "S3"]},
            # exit_state「名字指向陌生人」的落点必须**连续**出现：norm_text 保留逗号，
            # 写成「新名字，指向陌生人」会让 6 字前缀「名字指向陌生」跨标点而匹配失败。
            {"type": "action", "text": "证据上露出新名字，他看清名字指向陌生人。",
             "source_refs": ["S3"]},
            {"type": "dialogue", "speaker": "叶飞", "mark": "", "function": "追问",
             "text": "这个名字是谁的？我得追查这个名字。", "source_refs": ["S3"]},
        ],
    }],
    "hook": {"type": "信息缺口", "trigger": "证据上的名字露出一角",
             "question": HOOK_QUESTION, "source_refs": ["S3"]},
}

# 续写片段：补一条收尾动作 + 合法钩子（source_refs 齐备，避免触发结构修复）。
CONTINUATION = {
    "beats": [{"scene_index": 1, "type": "action",
               "text": "他把证据折好收进袖口，转身离开祠堂。", "source_refs": ["S3"]}],
    "hook": {"type": "信息缺口", "question": HOOK_QUESTION, "source_refs": ["S3"]},
}

# B4 双层交付：净稿阶段只返回剥掉台账的剧本层；台账在完整性复检通过后单独补。
CLEAN_DRAFT = script_editorial.strip_editorial(GOOD_DRAFT)
# 台账按「续写合并后 6 拍」覆盖；5 拍时第 6 条越界被 merge 跳过，两种形态通用。
EDITORIAL = {key: copy.deepcopy(GOOD_DRAFT[key])
             for key in script_editorial.EDITORIAL_KEYS}
EDITORIAL["scene_refs"] = [{
    "scene": 1, "source_refs": ["S1", "S2", "S3"],
    "beats": [{"beat": no, "source_refs": ["S3"]} for no in range(1, 7)],
}]
EDITORIAL["hook_source_refs"] = ["S3"]


class ScriptModel:
    """fake SiliconFlowClient：按调用顺序吐出预置结果，记录每次收到的 messages。"""

    def __init__(self, replies):
        self.replies = [copy.deepcopy(item) for item in replies]
        self.calls = []

    def next_reply(self, messages):
        self.calls.append(copy.deepcopy(messages))
        return copy.deepcopy(self.replies[min(len(self.calls) - 1, len(self.replies) - 1)])

    def chat_structured(self, messages, model="", temperature=0.3, label="",
                        meta=None, on_status=None, on_raw=None, **kwargs):
        result = self.next_reply(messages)
        if on_raw is not None:
            on_raw(json.dumps(result, ensure_ascii=False))
        return result

    def chat_structured_stream(self, messages, model="", temperature=0.3, label="",
                               meta=None, on_delta=None, on_status=None, on_raw=None,
                               on_reasoning=None, **kwargs):
        result = self.next_reply(messages)
        raw = json.dumps(result, ensure_ascii=False)
        if on_raw is not None:
            on_raw(raw)
        if on_delta is not None:
            for offset in range(0, len(raw), 64):
                on_delta(raw[offset:offset + 64])
        return result


@pytest.fixture
def project_and_model(tmp_path, monkeypatch):
    """临时剧目 + 已锁定的分集计划 + fake 模型；返回 (project, holder)。

    剧目不落仓库：`tmp_path` 既当工作区根（`DRAMA_WORKSPACE_ROOT`）又当项目父目录，
    这样 `assert_within` 放行、且完全隔离在 pytest 临时目录内。
    """
    monkeypatch.setenv("DRAMA_WORKSPACE_ROOT", str(tmp_path))
    project = str(tmp_path / "proj")
    os.makedirs(project, exist_ok=True)
    with open(os.path.join(project, "00-原著全文.txt"), "w", encoding="utf-8") as stream:
        stream.write(SOURCE)

    plan = episode_plan.build_semantic_plan(SOURCE, {"episodes": [PLAN_EPISODE]})
    assert plan["status"] == "ready", plan.get("validation")
    studio_server.save_episode_plan(project, plan)

    holder = {"model": None}
    monkeypatch.setattr(studio_server, "SiliconFlowClient",
                        lambda *args, **kwargs: holder["model"])
    monkeypatch.setattr(
        studio_server.studio_config, "load_config",
        lambda _project: {"api_key": "test-key", "api_base": "https://example.invalid/v1",
                          "models": {"text": "fake-text-model"}})
    llm_cancellation.REGISTRY.reset()
    yield project, holder


@pytest.fixture
def server(project_and_model):
    """本地回环 server：返回 (base_url, project, holder)。"""
    project, holder = project_and_model
    previous = studio_server.StudioHandler.active_project_dir
    studio_server.StudioHandler.active_project_dir = project

    class QuietHandler(studio_server.StudioHandler):
        def log_message(self, _format, *_args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    worker = threading.Thread(target=httpd.serve_forever, daemon=True)
    worker.start()
    try:
        yield "http://127.0.0.1:%d" % httpd.server_port, project, holder
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(2)
        studio_server.StudioHandler.active_project_dir = previous


def _payload(project, **extra):
    styles = studio_server.pipeline_spec.style_model()
    base = "3D CG"
    group = next(item["code"] for item in styles["groups"]
                 if item["card"] == styles["base_to_card"][base])
    body = {"project": project, "name": "验证剧目", "style_base": base,
            "style_group": group, "seam_strategy": "硬切", "ep": 1}
    body.update(extra)
    return body


def _post(url, payload):
    request = urllib.request.Request(
        url + "/api/drama/initialize",
        json.dumps(payload).encode("utf-8"),
        {"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def _read(path):
    with open(path, "r", encoding="utf-8") as stream:
        return stream.read()


def _internal_keys_leaked(text):
    """正稿/侧车里不得出现提供方注入的内部键（`_finish_reason` 等）。"""
    return [key for key in ("_finish_reason", "_truncated", "_json_repaired") if key in text]


# ─────────────────── 1. 首轮即完整：净稿 + 台账，无修复/续写 ───────────────────

def test_complete_first_round_saves_without_repair_or_continue(server):
    url, project, holder = server
    model = ScriptModel([CLEAN_DRAFT, EDITORIAL])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True
    # 完整性没有问题：净稿 + 台账各一次（不触发结构修复，也不触发续写）。
    assert len(model.calls) == 2
    draft_path = studio_server.script_draft_path(project, 1)
    assert os.path.isfile(draft_path)
    # 落盘的就是这一版完整草稿（结尾台词在场），且内部键没有泄漏进正稿。
    assert "这个名字是谁的？我得追查这个名字。" in result["script_content"]
    assert _internal_keys_leaked(_read(draft_path)) == []
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))


# ──────────────────── 2. 首轮被截断 → 续写后完整并落盘 ─────────────────────

def test_truncated_first_round_continues_then_saves_clean_draft(server):
    url, project, holder = server
    truncated = copy.deepcopy(CLEAN_DRAFT)
    truncated["_finish_reason"] = "length"
    truncated["_truncated"] = True
    model = ScriptModel([truncated, CONTINUATION, EDITORIAL])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True
    # 初稿 + 至少 1 轮续写 + 出处台账。
    assert len(model.calls) >= 3
    continue_message = model.calls[1][-1]
    assert continue_message["role"] == "user"
    assert "你上一版剧本没有写完" in continue_message["content"]
    # 续写的片段被并回正稿（新动作确实落盘）。
    assert "他把证据折好收进袖口" in result["script_content"]

    draft_path = studio_server.script_draft_path(project, 1)
    analysis_path = os.path.join(project, ".studio", "script-drafts",
                                 "ep-001.analysis.json")
    assert os.path.isfile(draft_path)
    assert _internal_keys_leaked(_read(draft_path)) == []
    assert _internal_keys_leaked(_read(analysis_path)) == []
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))


# ─────────── 3. 续写 2 轮仍不完整：422 + failed.json，且不作废下游 ─────────

def test_two_continue_rounds_still_incomplete_fails_and_keeps_downstream(server):
    url, project, holder = server

    # 旧下游：已审核标记 + 旧分镜骨架。失败路径必须原样保留。
    meta_path = os.path.join(project, "drama_meta.json")
    with open(meta_path, "w", encoding="utf-8") as stream:
        json.dump({"name": "验证剧目",
                   "script_reviews": {"1": {"reviewed": True, "reviewed_at": 1.0}}},
                  stream, ensure_ascii=False)
    board_path = studio_server.storyboard_model_path(project, 1)
    os.makedirs(os.path.dirname(board_path), exist_ok=True)
    with open(board_path, "w", encoding="utf-8") as stream:
        json.dump({"ep": 1, "shots": []}, stream)

    # 初稿与两轮续写都停在半句：structure 通过（不触发结构修复），hook 未兑现只进
    # advisories，唯一 blocking 是 closing（结尾半句）→ policy 恒为 "continue"。
    # （旧版本靠「hook 没在最后一场兑现」制造续写；hook 降为 advisory 后那条路不再
    # 阻断，保护「续写 2 轮仍不完 → 422」这个意图必须改用真硬门制造。）
    stale = copy.deepcopy(CLEAN_DRAFT)
    stale["hook"]["question"] = UNPAID_HOOK_QUESTION
    stale["scenes"][0]["beats"][-1]["text"] = "他猛地转"
    addition = {
        # 与初稿末拍同一句 → merge_parts 去重跳过，结尾仍停在半句。
        "beats": [{"scene_index": 1, "type": "action",
                   "text": "他猛地转", "source_refs": ["S3"]}],
        "hook": {"type": "信息缺口", "question": UNPAID_HOOK_QUESTION,
                 "source_refs": ["S3"]},
    }
    model = ScriptModel([stale, addition, addition])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 422, body
    assert result["ok"] is False
    assert "没有写完" in result["error"]
    assert "自动续写 2 轮" in result["error"]
    assert "结尾未闭合" in result["error"]
    # 失败文案只列 blocking：语义提示绝不出现在判死文案里。
    assert "缺 major_beats" not in result["error"]
    # 初稿 + 2 轮续写；结构修复不该被续写逻辑吞掉或叠加。
    assert len(model.calls) == 3

    failed_path = studio_server.script_failed_draft_path(project, 1)
    assert os.path.isfile(failed_path)
    saved = json.loads(_read(failed_path))
    assert "completeness" in saved
    assert saved["completeness"]["complete"] is False
    assert saved["completeness"]["policy"] == "continue"
    # 证明失败面确实是 closing（结尾半句），而不是语义缺口：
    # 否则「422」这条断言会在错误的失败原因上通过。
    checks = saved["completeness"]["checks"]
    assert checks["structure"] is True
    assert checks["closing"] is False
    assert any("结尾未闭合" in item for item in saved["completeness"]["blocking"])
    # hook 未兑现只允许出现在 advisories / 失败报文的 warnings，不进 blocking。
    assert any("集末钩子" in item for item in saved["completeness"]["advisories"])
    assert all("集末钩子" not in item for item in saved["completeness"]["blocking"])
    assert any("集末钩子" in item for item in result["warnings"])
    assert all("major_beats" not in item for item in result["issues"])
    assert result["completeness"]["complete"] is False

    # 不写正稿。
    assert not os.path.isfile(studio_server.script_draft_path(project, 1))
    # 不作废旧下游：旧分镜还在。
    assert os.path.isfile(board_path)

# ───────── 4. 只有语义提示（hook 未兑现）：不续写、照样落稿并透传提示 ───────

def test_advisory_only_draft_lands_without_continue_and_exposes_hints(server):
    """hook 未兑现只进 advisories：净稿+台账各 1 次落正稿，提示走 warnings 通道。

    这是「宁可放过语义问题交给人工审核」的落稿侧证据：同一份稿子在改造前会被判
    「没写完」并白跑 2 轮续写，改造后不得触发任何续写/修复轮。
    """
    url, project, holder = server
    advisory = copy.deepcopy(CLEAN_DRAFT)
    # 只改 draft 的钩子问题句：episode_intent.hook_question 保留原值，模拟
    # 「最后一场台词里根本没有这句问句」的真实形态（观众悬念问句不写进台词）。
    advisory["hook"]["question"] = UNPAID_HOOK_QUESTION
    model = ScriptModel([advisory, EDITORIAL])
    holder["model"] = model

    status, body = _post(url, _payload(project))
    result = json.loads(body)

    assert status == 200, body
    assert result["ok"] is True
    # 语义提示不触发续写：净稿 + 台账各一次调用。
    assert len(model.calls) == 2
    # advisories 合并进 warnings 通道（响应 + diagnostics），审核页可见。
    assert any("集末钩子没有在最后一场兑现" in item for item in result["warnings"])
    assert any("集末钩子没有在最后一场兑现" in item
               for item in result["diagnostics"]["warnings"])
    # 正稿落盘；hint 不是错误，不得写失败稿。
    assert os.path.isfile(studio_server.script_draft_path(project, 1))
    assert not os.path.isfile(studio_server.script_failed_draft_path(project, 1))
