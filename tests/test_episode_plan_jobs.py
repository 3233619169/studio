import json
import sys
import os
import tempfile

sys.path.insert(0, "scripts")

import episode_plan_jobs


def test_job_state_events_and_completed_batches_survive_reload():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        job = episode_plan_jobs.create_job(
            project,
            source_hash="source-v1",
            scope="all",
            model="deepseek-ai/DeepSeek-R1",
            reasoning_profile="deep",
            target_seconds=60,
        )
        started = episode_plan_jobs.append_event(project, job["job_id"], "job_started", {
            "stage": "source_indexing", "episode_count": 0,
        })
        batch = {"episodes": [{"ep": 1, "title": "完整集纲"}]}
        episode_plan_jobs.save_batch(project, job["job_id"], 1, batch)
        episode_plan_jobs.update_job(project, job["job_id"], status="interrupted", completed_batches=[1])

        loaded = episode_plan_jobs.get_job(project, job["job_id"])
        events = episode_plan_jobs.events_after(project, job["job_id"], 0)
        loaded_batch = episode_plan_jobs.load_batch(project, job["job_id"], 1)

        assert started["sequence"] == 2
        assert loaded["status"] == "interrupted"
        assert loaded["completed_batches"] == [1]
        assert [event["event"] for event in events] == ["job_queued", "job_started"]
        assert [event["sequence"] for event in events] == [1, 2]
        assert loaded_batch == batch
        assert "api_key" not in loaded
        assert "prompt" not in loaded


def test_job_rejects_parallel_active_planning_for_same_project():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        first = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )
        second = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )

        assert first["job_id"] == second["job_id"]
        assert second["reused"] is True


def test_active_job_with_different_scope_or_source_is_a_conflict():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )
        try:
            episode_plan_jobs.create_job(
                project, source_hash="source-v2", scope="unplanned", model="planner",
                reasoning_profile="deep", target_seconds=60,
            )
        except episode_plan_jobs.ActivePlanningJobError as error:
            assert "已有分集规划任务" in str(error)
        else:
            raise AssertionError("不同来源或范围不能静默复用另一个活动任务")


def test_active_job_with_different_model_is_a_conflict():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="reasoning-model",
            reasoning_profile="deep", target_seconds=60,
        )
        try:
            episode_plan_jobs.create_job(
                project, source_hash="source-v1", scope="all", model="fast-model",
                reasoning_profile="standard", target_seconds=60,
            )
        except episode_plan_jobs.ActivePlanningJobError:
            pass
        else:
            raise AssertionError("不能把不同模型请求静默复用为同一活动规划任务")


def test_resume_job_rejects_when_another_job_is_active():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        interrupted = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )
        episode_plan_jobs.update_job(project, interrupted["job_id"], status="failed")
        active = episode_plan_jobs.create_job(
            project, source_hash="source-v2", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )

        try:
            episode_plan_jobs.resume_job(project, interrupted["job_id"])
        except episode_plan_jobs.ActivePlanningJobError:
            pass
        else:
            raise AssertionError("续跑不得与同项目的另一个活动 job 并行")
        assert episode_plan_jobs.get_job(project, active["job_id"])["status"] == "queued"


def test_cancel_and_resume_keep_checkpoints_and_apply_explicit_model_override():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        job = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="unplanned", model="reasoning",
            reasoning_profile="deep", target_seconds=60,
        )
        episode_plan_jobs.save_batch(project, job["job_id"], 1, {"episodes": [{"ep": 1}]})
        episode_plan_jobs.request_cancel(project, job["job_id"])
        cancelled = episode_plan_jobs.finish_cancel(project, job["job_id"])
        resumed = episode_plan_jobs.resume_job(
            project, job["job_id"], model="fast-model", reasoning_profile="standard"
        )

        assert cancelled["status"] == "cancelled"
        assert resumed["status"] == "queued"
        assert resumed["model"] == "fast-model"
        assert resumed["reasoning_profile"] == "standard"
        assert episode_plan_jobs.load_batch(project, job["job_id"], 1) == {
            "episodes": [{"ep": 1}]
        }


def test_startup_recovery_marks_running_jobs_interrupted():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as root:
        project = os.path.join(root, "projects", "sample")
        os.makedirs(project)
        job = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )
        episode_plan_jobs.update_job(project, job["job_id"], status="running", stage="model_wait")

        recovered = episode_plan_jobs.recover_jobs(root)

        assert recovered == [job["job_id"]]
        state = episode_plan_jobs.get_job(project, job["job_id"])
        assert state["status"] == "interrupted"
        assert "已完成批次已保留" in state["error"]


def test_cancel_request_does_not_reopen_a_terminal_job():
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        job = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60,
        )
        episode_plan_jobs.update_job(project, job["job_id"], status="completed", stage="completed")

        cancelled = episode_plan_jobs.request_cancel(project, job["job_id"])

        assert cancelled["status"] == "completed"

# ─────────────────────── 思考增量交付粒度（C-THINK-GRAIN@1） ───────────────────────
# 下面这些用例只验证「多久交付、交付什么、什么时候停」，不碰 SSE 事件名与 payload 形状。


class _FakeClock:
    """可控时钟：ReasoningBuffer 的节流只看"距上次交付过了多久"。"""

    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def test_thinking_throttle_constants_match_contract():
    """节流常量是前后端调参的唯一真源，数值一改前端节奏就失配。"""
    assert episode_plan_jobs.THINKING_MIN_CHARS == 60
    assert episode_plan_jobs.THINKING_MIN_INTERVAL == 0.15
    assert episode_plan_jobs.THINKING_MAX_CHARS == 120
    # 600 条（≈7.2 万字）会被 R1 deep 档撞满并导致前端静默，必须留足预算。
    assert episode_plan_jobs.THINKING_MAX_EVENTS == 1500
    assert episode_plan_jobs.THINKING_HEARTBEAT_INTERVAL == 15.0


def test_reasoning_buffer_delivers_fine_grained_increments_in_order():
    """3000 字按 60 字/次投喂：交付 40~60 条，且拼回去必须与原文逐字一致。"""
    source = "".join(chr(0x4E00 + index % 500) for index in range(3000))
    step = episode_plan_jobs.THINKING_MIN_CHARS
    chunks = [source[offset:offset + step] for offset in range(0, len(source), step)]
    clock = _FakeClock()
    delivered = []
    buffer = episode_plan_jobs.ReasoningBuffer(delivered.append, clock=clock)

    for chunk in chunks:
        clock.advance(episode_plan_jobs.THINKING_MIN_INTERVAL)
        buffer.feed(chunk)

    assert 40 <= len(delivered) <= 60
    assert len(delivered) == len(chunks)
    assert "".join(delivered) == source


def test_reasoning_buffer_waits_for_interval_when_below_min_chars():
    """不足 60 字时按时间兜底：未满 0.15 秒不交付，满 0.15 秒后交付。"""
    clock = _FakeClock()
    delivered = []
    buffer = episode_plan_jobs.ReasoningBuffer(delivered.append, clock=clock)

    assert buffer.feed("一" * 20) is False     # 20 字 < 60 且刚交付过
    clock.advance(0.05)
    assert buffer.feed("二" * 30) is False     # 累计 50 字 < 60，间隔 0.05 秒 < 0.15 秒
    assert delivered == []

    clock.advance(0.14)                        # 距上次交付 0.19 秒 >= 0.15 秒
    assert buffer.feed("三" * 5) is True
    assert delivered == ["一" * 20 + "二" * 30 + "三" * 5]


def test_reasoning_buffer_splits_long_fragment_without_loss():
    """一次喂进超长片段（思考后期模型一口气吐几千字）：切成小条逐条交付，一个字不丢。

    旧实现单条取前 max_chars 后直接清空缓冲，超出部分被静默丢弃；
    本用例守住「循环切条、不丢字」的行为。
    """
    clock = _FakeClock()
    delivered = []
    buffer = episode_plan_jobs.ReasoningBuffer(delivered.append, clock=clock)

    # 257 字 = 120 + 120 + 17：必须切成 3 条，且拼回去逐字等于原文
    fragment = "思" * (episode_plan_jobs.THINKING_MAX_CHARS * 2 + 17)
    assert buffer.feed(fragment) is True

    assert all(len(text) <= episode_plan_jobs.THINKING_MAX_CHARS for text in delivered)
    assert len(delivered) == 3, delivered
    assert "".join(delivered) == fragment, "长片段必须全部交付，不允许丢字"

    # 切条之后缓冲已清空：flush 不再重复交付
    assert buffer.flush() is False


def test_reasoning_buffer_stops_at_max_events_and_reports_truncation_once():
    """到达事件上限后不再交付，截断提示只回调一次。"""
    clock = _FakeClock()
    delivered = []
    truncated_calls = []
    buffer = episode_plan_jobs.ReasoningBuffer(
        delivered.append,
        on_truncated=lambda: truncated_calls.append(True),
        clock=clock,
    )
    limit = episode_plan_jobs.THINKING_MAX_EVENTS
    payload = "思" * episode_plan_jobs.THINKING_MIN_CHARS

    for _ in range(limit):
        assert buffer.feed(payload) is True
    for _ in range(5):
        assert buffer.feed(payload) is False
    assert buffer.flush() is False

    assert buffer.emitted == limit
    assert len(delivered) == limit
    assert buffer.truncated is True
    assert len(truncated_calls) == 1


def test_reasoning_buffer_flush_drains_pending_text_and_ignores_empty_buffer():
    """flush() 交付余量；空缓冲时 flush 不交付。"""
    clock = _FakeClock()
    delivered = []
    buffer = episode_plan_jobs.ReasoningBuffer(delivered.append, clock=clock)

    assert buffer.flush() is False
    assert delivered == []

    assert buffer.feed("余") is False
    clock.advance(0.01)
    assert buffer.feed("量") is False
    assert delivered == []

    assert buffer.flush() is True
    assert delivered == ["余量"]
    assert buffer.flush() is False


def test_reasoning_buffer_ignores_empty_and_none_fragments():
    """空字符串与 None 片段被忽略：不交付，也不污染缓冲。"""
    clock = _FakeClock()
    delivered = []
    buffer = episode_plan_jobs.ReasoningBuffer(delivered.append, clock=clock)
    payload = "思" * episode_plan_jobs.THINKING_MIN_CHARS

    assert buffer.feed("") is False
    assert buffer.feed(None) is False
    assert buffer.emitted == 0
    assert delivered == []

    assert buffer.feed(payload) is True
    assert delivered == [payload]


# ─────────────────── 撞满思考上限后的心跳（C-THINK-HEARTBEAT@1） ───────────────────
# 现场：job 01d5da23 状态 running/model_wait、event_sequence=607，events.jsonl 里
# thinking 正好 600 条 + 1 条 thinking_truncated，之后 105 秒零事件 → 前端永远停在
# 「正在输出…」。下面守住「截断后每 15 秒一条 thinking_omitted，且任务结束后停发」。


def test_thinking_heartbeat_fires_every_15s_after_event_limit():
    """超过 1500 条思考后：15 秒一条心跳，omitted_chars 单调递增，节奏不密不漏。"""
    clock = _FakeClock()
    delivered = []
    heartbeats = []
    buffer = episode_plan_jobs.ReasoningBuffer(
        delivered.append,
        on_heartbeat=lambda omitted, index: heartbeats.append((omitted, index)),
        clock=clock,
    )
    limit = episode_plan_jobs.THINKING_MAX_EVENTS
    interval = episode_plan_jobs.THINKING_HEARTBEAT_INTERVAL
    # 每条都达到单条上限：feed 一次恰好落一条 thinking，便于精确数到上限。
    payload = "思" * episode_plan_jobs.THINKING_MAX_CHARS

    for _ in range(limit):
        assert buffer.feed(payload) is True
    assert buffer.emitted == limit
    assert buffer.truncated is False       # 正文配额刚好用完，下一条才触发截断
    assert heartbeats == []

    # 第 limit+1 条触发截断：残留正文也计入省略字数，但此刻不发心跳。
    assert buffer.feed(payload) is False
    assert buffer.truncated is True
    assert buffer.omitted_chars == len(payload)
    assert heartbeats == []

    clock.advance(interval - 0.1)          # 还差 0.1 秒：不误报
    buffer.feed(payload)
    assert heartbeats == []

    clock.advance(0.1)                     # 满 15 秒：第 1 次心跳
    buffer.feed(payload)
    clock.advance(interval)                # 第 2 次
    buffer.feed(payload)
    clock.advance(interval)                # 第 3 次
    buffer.feed(payload)

    assert len(heartbeats) == 3, heartbeats
    assert [index for _omitted, index in heartbeats] == [1, 2, 3]
    omitted = [value for value, _index in heartbeats]
    assert omitted == sorted(omitted), omitted
    assert omitted[0] == len(payload) * 3       # 前两次 feed 的省略量
    assert buffer.heartbeats == 3


def test_thinking_omitted_heartbeat_refreshes_job_and_stops_after_cancel():
    """真实落盘：心跳事件带约定 payload，刷新 updated_at 且不改变 status/stage。"""
    with tempfile.TemporaryDirectory(prefix="episode-plan-heartbeat-") as project:
        job = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="standard", target_seconds=60,
        )
        job_id = job["job_id"]
        episode_plan_jobs.update_job(project, job_id, status="running", stage="model_wait")

        # 把 updated_at 压回过去，验证心跳确实刷新了它（看门狗据此判定任务还在跑）。
        state_path = os.path.join(episode_plan_jobs._job_dir(project, job_id), "state.json")
        with open(state_path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        raw["updated_at"] = 1.0
        with open(state_path, "w", encoding="utf-8") as stream:
            json.dump(raw, stream)

        stream = episode_plan_jobs.ThinkingStream(
            project, job_id, max_events=3, heartbeat_interval=0)
        payload = "思" * episode_plan_jobs.THINKING_MAX_CHARS
        for _ in range(3):                 # 3 条正文恰好用满配额
            assert stream.feed(payload) is True
        assert stream.feed(payload) is False   # 第 4 条触发截断（不发正文、不发心跳）
        stream.feed(payload)               # 截断后的第 1 次心跳
        stream.feed(payload)               # 第 2 次心跳

        events = episode_plan_jobs.events_after(project, job_id, 0)
        omitted_events = [event for event in events if event["event"] == "thinking_omitted"]
        assert len(omitted_events) == 2, omitted_events
        first = omitted_events[0]
        assert first["heartbeats"] == 1
        # 截断时丢弃的残留 + 触发心跳的这一条，共 2 条正文的省略量
        assert first["omitted_chars"] == len(payload) * 2
        assert first["reason"] == "思考内容过长，已省略显示；模型仍在生成"
        assert omitted_events[1]["heartbeats"] == 2
        assert omitted_events[1]["omitted_chars"] > first["omitted_chars"]

        state = episode_plan_jobs.get_job(project, job_id)
        assert state["last_event"] == "thinking_omitted"
        assert state["updated_at"] > 1.0
        assert state["status"] == "running" and state["stage"] == "model_wait"

        # 取消后即便模型还吐了一点思考，也不得再发心跳。
        episode_plan_jobs.request_cancel(project, job_id)
        before = len([event for event in episode_plan_jobs.events_after(project, job_id, 0)
                      if event["event"] == "thinking_omitted"])
        stream.feed(payload)
        stream.feed(payload)
        after = len([event for event in episode_plan_jobs.events_after(project, job_id, 0)
                     if event["event"] == "thinking_omitted"])
        assert after == before


def test_small_thinking_stream_never_emits_omitted_heartbeat():
    """少量思考不应误报省略：没有 thinking_omitted，正文与原文逐字一致。"""
    with tempfile.TemporaryDirectory(prefix="episode-plan-short-thinking-") as project:
        job = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="standard", target_seconds=60,
        )
        job_id = job["job_id"]
        episode_plan_jobs.update_job(project, job_id, status="running", stage="model_wait")
        stream = episode_plan_jobs.ThinkingStream(project, job_id)

        chunks = ["思" * episode_plan_jobs.THINKING_MIN_CHARS for _ in range(5)]
        for chunk in chunks:
            stream.feed(chunk)
        stream.flush()

        events = episode_plan_jobs.events_after(project, job_id, 0)
        names = [event["event"] for event in events]
        assert names.count("thinking") == 5
        assert "thinking_omitted" not in names
        assert "thinking_truncated" not in names
        thinking_text = "".join(event["text"] for event in events
                                if event["event"] == "thinking")
        assert thinking_text == "".join(chunks)

# ─────────────── 分集 stage schema：只收断点审查表（两段式） ───────────────
# 提示词里的流程步骤不可靠（实测连续三次被整段跳过；改成「数状态变化」后又只数
# 1 条），所以把「候选断点审查表」登记进结构化输出 schema：模型交不出这份清单，
# 请求就拿不到合法 JSON。两段式后 schema **不再收 episodes**——集数由代码按
# accept 断点切分，模型多写一个数组只会让它又开始算集数。

def test_episode_plan_schema_makes_boundaries_a_required_list():
    schema = episode_plan_jobs.EPISODE_PLAN_SCHEMA

    assert "boundaries" in schema["required"], "顶层 boundaries 必须是 required"
    # 原断言是 "episodes" in required；两段式下模型不再输出 episodes，
    # 同一保护意图（模型必须交审查依据）由「只收 boundaries」实现得更强。
    assert "episodes" not in schema["required"], schema["required"]
    assert "episodes" not in schema["properties"], "schema 仍在收 episodes，模型会继续自己算集数"
    boundaries = schema["properties"]["boundaries"]
    assert boundaries["type"] == "array"
    assert boundaries["minItems"] == 1, "空清单等于没审查过全篇，minItems 必须是 1"
    assert "maxItems" not in boundaries, "原文可能有很多候选断点，不许写死上限"
    item = boundaries["items"]
    for field in ("ordinal", "chapter", "at_line", "story_reason", "audience_reason",
                  "continuity_reason", "decision"):
        assert field in item["required"], "候选断点字段 %r 必须是 required" % field
    for index in range(1, 8):
        assert "q%d" % index in item["required"], "七问 q%d 必须是 required" % index
    # accept 条的本集契约也是结构里的必填字段（reject 条给 null，由校验层按
    # decision 分支判「accept 不能缺」）。
    for field in episode_plan_jobs.EPISODE_PLAN_CONTRACT_FIELDS:
        assert field in item["required"], "accept 契约字段 %r 必须是 required" % field
        assert item["properties"][field] == {"type": ["string", "null"]}, item["properties"][field]
    assert item["properties"]["major_beats"]["type"] == "array"
    assert item["properties"]["decision"]["enum"] == ["accept", "reject"]
    assert item["properties"]["at_line"] == {"type": "integer"}
    assert item["additionalProperties"] is False
    # 旧 state_changes 不再进新输出的 schema（读取侧仍兼容旧计划）
    assert "state_changes" not in schema["properties"]


def test_episode_plan_schema_has_no_episode_array_for_the_model_to_count():
    """模型不再交 episodes / source_spans：切分与集数是代码的产物。

    原测什么：每集必须自带 boundaries 冗余副本，否则清单落盘后丢失。
    改后怎么测到同一件事：检查点现在直接落顶层 boundaries（save_batch 带 boundaries），
    所以冗余副本不再是唯一载体；schema 里彻底没有 episodes，模型无从「自己算集数」。
    """
    schema = episode_plan_jobs.EPISODE_PLAN_SCHEMA

    assert set(schema["required"]) == {"boundaries"}, schema["required"]
    assert schema["additionalProperties"] is False, "顶层多出来的键（如 episodes）必须被拒"
    assert "source_spans" not in episode_plan_jobs.EPISODE_PLAN_SCHEMA["properties"]


def test_state_change_fields_stay_single_source_with_validation():
    """schema 字段与 episode_plan 的校验字段同源，改一处不能只改一边。"""
    import episode_plan

    assert tuple(episode_plan_jobs.EPISODE_PLAN_STATE_CHANGE_FIELDS) == \
        tuple(episode_plan.STATE_CHANGE_FIELDS)
    assert tuple(episode_plan_jobs.EPISODE_PLAN_BOUNDARY_FIELDS) == \
        tuple(episode_plan.BOUNDARY_FIELDS)


def test_episode_plan_schema_is_registered_for_the_planning_stage():
    """注册生效：客户端按 meta["stage"]="episode_plan" 取到的就是这份 schema。"""
    import siliconflow_client

    episode_plan_jobs.register_episode_plan_schema()
    registered = siliconflow_client.stage_schema("episode_plan")
    assert registered, "分集 stage 的 schema 没有登记上"
    assert registered["schema"] is episode_plan_jobs.EPISODE_PLAN_SCHEMA or \
        "boundaries" in registered["schema"]["required"]

# ── 忠实转写模式（faithful）：schema 变体、双 stage 登记与 job 模式回退（R3） ──


def test_faithful_schema_drops_drama_contract_and_seven_questions():
    """faithful schema：只留认集锚点（title）+ 三层理由 + 可切分坐标，戏剧契约不进结构。"""
    schema = episode_plan_jobs.EPISODE_PLAN_SCHEMA_FAITHFUL
    item = schema["properties"]["boundaries"]["items"]
    for field in ("ordinal", "chapter", "at_line", "story_reason", "audience_reason",
                  "continuity_reason", "decision", "reject_reason", "title"):
        assert field in item["required"], "faithful 断点字段 %r 必须保留" % field
    # accept 契约字段（除 title）与 major_beats、七问整体不进 properties（strict 模式
    # 要求 required 覆盖全部属性，留在 schema 里就是逼模型编内容）；title 是 faithful
    # 唯一保留的契约字段（认集锚点，校验层对 accept 条只查它）。
    banned_fields = [field for field in episode_plan_jobs.EPISODE_PLAN_CONTRACT_FIELDS
                     if field != "title"] + ["major_beats"]
    for banned in banned_fields:
        assert banned not in item["properties"], banned
    for index in range(1, 8):
        assert "q%d" % index not in item["properties"]
    assert item["properties"]["title"] == {"type": ["string", "null"]}
    assert item["properties"]["decision"]["enum"] == ["accept", "reject"]
    assert item["additionalProperties"] is False
    # 顶层与 adapted 同构：模型只交 boundaries，集数由代码切分
    assert set(schema["required"]) == {"boundaries"}
    assert item is not episode_plan_jobs.EPISODE_PLAN_SCHEMA["properties"]["boundaries"]["items"]


def test_faithful_schema_is_registered_on_its_own_stage():
    """两种模式各登记一份：客户端按 stage=episode_plan_faithful 取到的是精简 schema。"""
    import siliconflow_client

    assert episode_plan_jobs.EPISODE_PLAN_STAGE == "episode_plan"
    assert episode_plan_jobs.EPISODE_PLAN_STAGE_FAITHFUL == "episode_plan_faithful"
    episode_plan_jobs.register_episode_plan_schema()
    faithful = siliconflow_client.stage_schema("episode_plan_faithful")
    assert faithful, "faithful 分集 stage 的 schema 没有登记上"
    properties = faithful["schema"]["properties"]["boundaries"]["items"]["properties"]
    assert "q1" not in properties
    assert "entering_state" not in properties
    adapted = siliconflow_client.stage_schema("episode_plan")
    assert adapted, "adapted 分集 stage 的 schema 没有登记上"


def test_create_job_records_mode_and_dirty_values_fall_back_to_adapted():
    """mode 落进 job 状态；脏值回退 adapted，与 episode_plan.plan_mode 同一口径。"""
    with tempfile.TemporaryDirectory(prefix="episode-plan-mode-faithful-") as project:
        faithful = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60, mode="faithful")
        assert faithful["mode"] == "faithful"
    with tempfile.TemporaryDirectory(prefix="episode-plan-mode-dirty-") as project:
        dirty = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60, mode="bogus")
        assert dirty["mode"] == "adapted"
    with tempfile.TemporaryDirectory(prefix="episode-plan-mode-default-") as project:
        default = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60)
        assert default["mode"] == "adapted"
    with tempfile.TemporaryDirectory(prefix="episode-plan-mode-normalized-") as project:
        normalized = episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60, mode=" FAITHFUL ")
        assert normalized["mode"] == "faithful"


def test_active_job_with_different_mode_is_a_conflict():
    """复用判定把 mode 计入指纹：同一来源切两种模式是两个任务，不能静默复用。"""
    with tempfile.TemporaryDirectory(prefix="episode-plan-mode-conflict-") as project:
        episode_plan_jobs.create_job(
            project, source_hash="source-v1", scope="all", model="planner",
            reasoning_profile="deep", target_seconds=60, mode="faithful")
        try:
            episode_plan_jobs.create_job(
                project, source_hash="source-v1", scope="all", model="planner",
                reasoning_profile="deep", target_seconds=60, mode="adapted")
        except episode_plan_jobs.ActivePlanningJobError:
            pass
        else:
            raise AssertionError("不能把不同模式的请求静默复用为同一活动规划任务")


def test_trace_step_events_roundtrip_and_route_registered():
    """P0-1 规划轨迹：trace_step 走同一事件账（events.jsonl），只读接口可回放。"""
    with tempfile.TemporaryDirectory(prefix="episode-plan-jobs-") as project:
        job = episode_plan_jobs.create_job(
            project,
            source_hash="source-v1",
            scope="all",
            model="deepseek-ai/DeepSeek-R1",
            reasoning_profile="deep",
            target_seconds=60,
        )
        episode_plan_jobs.append_event(project, job["job_id"], "trace_step", {
            "step": "source-index", "status": "complete",
            "label": "索引 3 章 / 组成 1 个规划批次",
            "rule": "plan.source_index", "refs": ["ch-001..ch-003"],
        })
        episode_plan_jobs.append_event(project, job["job_id"], "trace_step", {
            "step": "batch-1", "status": "running", "label": "第 1/1 批：正在深度推理",
            "rule": "plan.batch", "refs": ["batch-1"],
        })
        episode_plan_jobs.append_event(project, job["job_id"], "trace_step", {
            "step": "batch-1", "status": "complete", "label": "第 1/1 批完成：产出 3 集",
            "rule": "plan.batch", "refs": ["batch-1"],
        })
        steps = [event for event in episode_plan_jobs.events_after(project, job["job_id"], 0)
                 if event.get("event") == "trace_step"]
        assert [s["step"] for s in steps] == ["source-index", "batch-1", "batch-1"]
        assert [s["status"] for s in steps] == ["complete", "running", "complete"]
        # after 游标回放：只取后面的
        after_first = episode_plan_jobs.events_after(project, job["job_id"], steps[0]["sequence"])
        assert all(event.get("event") != "trace_step" or event["sequence"] > steps[0]["sequence"]
                   for event in after_first)

    # 只读路由已注册（P0-1 契约：GET /api/novel/plan-trace?job=<id>）
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "scripts", "studio_server.py"), encoding="utf-8") as f:
        source = f.read()
    assert '"/api/novel/plan-trace"' in source
    assert '"trace_step"' in source
