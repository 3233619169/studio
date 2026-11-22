# -*- coding: utf-8 -*-
import os

import pytest
from server.routers.storyboard import (
    build_fallback_storyboard_text,
    find_script_text,
    save_prompts_file,
    UpdateSegmentPromptRequest,
    UpdateSegmentCardRequest,
    UpdateSegmentCardShot,
    RegenerateSegmentRequest,
    update_segment_prompt,
    update_segment_card,
    regenerate_segment,
    get_h3_segments_response,
)

MOCK_SEG_CARD = """## 段 1 · 12s

【主体】 Image 1 = CHR-001（陆沉）
【概括】 大模型真实生成的第 1 幕重修分镜：陆沉神色凌厉，拔剑指天。
【镜 1】 特写｜缓推｜5s
画面：聚焦陆沉手中利刃与坚定双眸。
台词 陆沉（心声）：我命由我不由天！
【声音】 狂风呼啸，利刃破空声
【配乐】 高亢激昂的战鼓重低音卡点

[EN] summary: lu chen draws his blade, eyes fixed upward.
[EN] shot 1: A close shot of <Subject 1>. <Subject 1> grips the blade with jaw set. The camera pushes in.
[EN] soundscape: howling wind, blade cutting air
[EN] music: soaring war drums with heavy accents
"""


@pytest.fixture
def tmp_project(tmp_path):
    p_dir = tmp_path / "test_drama"
    p_dir.mkdir()
    scripts_dir = p_dir / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "ep-001.md").write_text(
        "## 第 1 集 · 退婚风波\n【场景】大厅\n【镜 1】远景 缓推 4s\n主角端坐。\n主角：退婚？\n【镜 2】特写 固定 3s\n配角冷笑。",
        encoding="utf-8"
    )
    return str(p_dir)

def test_fallback_storyboard_build(tmp_project):
    script = find_script_text(tmp_project, 1)
    assert "退婚风波" in script
    assets = [
        {"code": "CHR-001", "name": "陆沉", "kind": "character"},
        {"code": "CHR-002", "name": "柳依依", "kind": "character"},
        {"code": "SCN-001", "name": "陆家大厅", "kind": "scene"},
    ]
    txt = build_fallback_storyboard_text(script, 1, assets)
    assert "## 段 1 ·" in txt
    assert "Image 1 = CHR-001 (陆沉)" in txt
    assert "[detailed_description]" in txt
    assert "[overall_soundscape]" in txt

    p_file = save_prompts_file(tmp_project, 1, txt)
    assert os.path.isfile(p_file)

    res = get_h3_segments_response(tmp_project, 1)
    assert res["ok"] is True
    assert len(res["segments"]) >= 1
    assert res["segments"][0]["segment_id"] == 1
    assert res["source"] == "legacy_parse"


@pytest.mark.anyio
async def test_update_and_regenerate_segment(tmp_project, monkeypatch):
    script = find_script_text(tmp_project, 1)
    assets = [{"code": "CHR-001", "name": "陆沉", "kind": "character"}]
    txt = build_fallback_storyboard_text(script, 1, assets)
    save_prompts_file(tmp_project, 1, txt)

    # legacy（无真源）路径：手改提示词仍直接改写文件
    req = UpdateSegmentPromptRequest(
        ep=1,
        segment_id=1,
        prompt="## 段 1 · 12s\n\n[summary]\n更新后的剧情总结\n[detailed_description]\n[Shot 1] 全景 3s\n新画面描述",
        project=tmp_project,
    )
    up_res = await update_segment_prompt(req)
    assert up_res["ok"] is True
    assert len(up_res["segments"]) >= 1

    # 1. 验证未配置模型/异常时明确返回 ok: False 与错误说明，绝不静默覆盖
    regen_req = RegenerateSegmentRequest(
        ep=1,
        segment_id=1,
        project=tmp_project,
    )
    fail_res = await regenerate_segment(regen_req)
    assert fail_res["ok"] is False
    assert "大模型" in fail_res["error"]

    # 2. 模拟真实大模型返回中文分镜卡，验证解析、真源落盘与双语编译
    from server.core.provider_router import ProviderRouter
    async def mock_complete(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(ProviderRouter, "complete_text", mock_complete)

    reg_res = await regenerate_segment(regen_req)
    assert reg_res["ok"] is True
    assert reg_res["segment_id"] == 1

    # 真源落盘 + segments 兑现中文卡契约
    assert os.path.isfile(os.path.join(tmp_project, "storyboard", "ep-001.json"))
    assert reg_res["source"] == "storyboard_json" if "source" in reg_res else True
    seg = reg_res["segment"]
    assert seg["shots"][0]["description"] == "聚焦陆沉手中利刃与坚定双眸。"
    assert "我命由我不由天" in seg["shots"][0]["dialogue"]
    assert seg["shots"][0]["header"].startswith("特写｜缓推")
    assert seg["prompt_state"] == "ready"

    # 右栏提示词是编译产物：英文六段 + 台词保留中文原文
    assert "[subject_definitions]" in reg_res["prompt"]
    assert "<d>[Chinese] 我命由我不由天！</d>" in reg_res["prompt"]

    # 3. 验证任务中心自动登记、状态完结与分类映射
    from server.routers.tasks import get_tasks_list_legacy
    tasks_res = await get_tasks_list_legacy(project=tmp_project)
    assert tasks_res["ok"] is True
    assert len(tasks_res["tasks"]) >= 1
    latest_task = tasks_res["tasks"][0]
    assert latest_task["kind"] == "llm"
    assert latest_task["kind_label"] == "大模型"
    assert latest_task["status"] == "done"
    assert latest_task["meta"]["segment_id"] == 1
    assert "第 1 集第 1 段分镜重出" in latest_task["title"]


@pytest.mark.anyio
async def test_override_semantics(tmp_project, monkeypatch):
    from server.core.provider_router import ProviderRouter
    async def mock_complete(*args, **kwargs):
        return MOCK_SEG_CARD
    monkeypatch.setattr(ProviderRouter, "complete_text", mock_complete)

    regen_req = RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project)
    assert (await regenerate_segment(regen_req))["ok"] is True

    # 手改 h3 提示词 → override 生效，prompt_state=modified
    ov_res = await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt="手改稿内容", project=tmp_project))
    assert ov_res["ok"] is True
    seg = next(s for s in ov_res["segments"] if s["segment_id"] == 1)
    assert seg["prompt_state"] == "modified"
    assert seg["full_prompt"] == "手改稿内容"

    # 有手改稿时改卡：先拦截，确认后强制保存并清除手改稿
    card_res = await update_segment_card(UpdateSegmentCardRequest(
        ep=1, segment_id=1, summary_cn="新概括：陆沉掷杯而起。", project=tmp_project))
    assert card_res["ok"] is False and card_res["needs_override_clear"] is True

    force_res = await update_segment_card(UpdateSegmentCardRequest(
        ep=1, segment_id=1, summary_cn="新概括：陆沉掷杯而起。", force_clear_override=True, project=tmp_project))
    assert force_res["ok"] is True
    seg2 = next(s for s in force_res["segments"] if s["segment_id"] == 1)
    assert seg2["prompt_state"] == "ready"
    assert seg2["summary"] == "新概括：陆沉掷杯而起。"
    # 手改稿已被清掉，full_prompt 回到编译产物（summary_en 存在时正文保持英文槽位优先）
    assert seg2["full_prompt"] != "手改稿内容"
    assert "[subject_definitions]" in seg2["full_prompt"]

    # 清除手改稿：空 prompt 回到编译稿
    clear_res = await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt="", project=tmp_project))
    seg3 = next(s for s in clear_res["segments"] if s["segment_id"] == 1)
    assert seg3["prompt_state"] == "ready"


@pytest.mark.anyio
async def test_update_segment_card_recompiles_segment(tmp_project, monkeypatch):
    from server.core.provider_router import ProviderRouter
    async def mock_complete(*args, **kwargs):
        return MOCK_SEG_CARD
    monkeypatch.setattr(ProviderRouter, "complete_text", mock_complete)
    regen_req = RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project)
    assert (await regenerate_segment(regen_req))["ok"] is True

    # 编辑镜时长与动作 → 真源更新 + 该段自动重编译
    req = UpdateSegmentCardRequest(
        ep=1, segment_id=1,
        shots=[UpdateSegmentCardShot(no=1, dur_sec=8, action_cn="全新动作：陆沉掷杯而起。")],
        project=tmp_project,
    )
    res = await update_segment_card(req)
    assert res["ok"] is True and res["recompiled"] is True
    seg = next(s for s in res["segments"] if s["segment_id"] == 1)
    assert seg["duration_sec"] == 8
    assert seg["shots"][0]["description"] == "全新动作：陆沉掷杯而起。"
    assert seg["shots"][0]["dur_sec"] == 8
    # 台词在重编译中保留
    assert "我命由我不由天" in seg["full_prompt"]
    # 资产码格式不合法被拒（格式校验在资产库为空时也生效）
    bad = UpdateSegmentCardRequest(
        ep=1, segment_id=1,
        subjects=[{"slot": 1, "code": "BADCODE", "name": "不存在"}],
        project=tmp_project,
    )
    with pytest.raises(Exception):
        await update_segment_card(bad)


@pytest.mark.anyio
async def test_regenerate_segment_stream_with_thinking(tmp_project, monkeypatch):
    from server.core.provider_router import ProviderRouter
    async def mock_stream_reasoning_and_text(*args, **kwargs):
        yield ("thinking", "先分析主角陆沉在退婚后的情绪...")
        yield ("thinking", "景别设计先特写后环绕...")
        yield ("text", MOCK_SEG_CARD)

    monkeypatch.setattr(ProviderRouter, "stream_reasoning_and_text", mock_stream_reasoning_and_text)

    from server.routers.storyboard import regenerate_segment_stream
    req = RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project)
    response = await regenerate_segment_stream(req)
    assert response.status_code == 200

    events = []
    async for chunk in response.body_iterator:
        events.append(chunk)

    full_stream = "".join(events)
    assert "event: thinking" in full_stream
    assert "先分析主角陆沉" in full_stream
    assert "event: text" in full_stream
    # 中文分镜卡流式可见
    assert "聚焦陆沉手中利刃与坚定双眸" in full_stream
    # [EN] 槽位被过滤器吞掉，不出现在 text 事件里
    assert "[EN] summary" not in full_stream
    assert "event: done" in full_stream
    # done 里的编译产物带中文台词
    assert "<d>[Chinese] 我命由我不由天！</d>" in full_stream


def test_fallback_extracts_real_script_shots(tmp_project):
    """兜底拆解必须吃下真实剧本镜头行（竖线带空格的官方剧本格式），不再退化为罐头单镜。"""
    from server.routers.storyboard import build_fallback_storyboard_json
    script = find_script_text(tmp_project, 1)
    data = build_fallback_storyboard_json(script, 1, [{"code": "CHR-001", "name": "陆沉", "kind": "character"}])
    shots = [sh for seg in data["segments"] for sh in seg["shots"]]
    assert len(shots) >= 2, f"剧本有【镜 N】行却只拆出 {len(shots)} 镜"
    assert all(sh["action_cn"] for sh in shots), "每个兜底镜头都应带剧本动作"
    assert shots[0]["dialogue"], "剧本台词行应被提取进镜头"


@pytest.mark.anyio
async def test_regenerate_retries_once_with_feedback(tmp_project, monkeypatch):
    """第一次输出格式漂移 → 带错误反馈重试一次 → 第二次成功，不再直接报错。"""
    from server.core.provider_router import ProviderRouter
    garbage = "这是一段完全无关的自由文本，没有任何段头与镜头行。"
    calls = {"n": 0, "prompts": []}

    async def mock_complete(*args, **kwargs):
        calls["n"] += 1
        calls["prompts"].append(kwargs.get("prompt") or (args[1] if len(args) > 1 else ""))
        return garbage if calls["n"] == 1 else MOCK_SEG_CARD

    monkeypatch.setattr(ProviderRouter, "complete_text", mock_complete)
    reg_res = await regenerate_segment(RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project))
    assert reg_res["ok"] is True
    assert calls["n"] == 2, "解析失败必须恰好重试一次"
    # 重试 prompt 必须携带纠正反馈
    assert "上一次输出未达格式标准" in calls["prompts"][1]
    seg = reg_res["segment"]
    assert seg["shots"][0]["description"] == "聚焦陆沉手中利刃与坚定双眸。"


@pytest.mark.anyio
async def test_stream_overflow_guard_retries_with_higher_budget(monkeypatch):
    """深度推理模型把 token 吃满（有思维链无正文）→ 自动提额静默重发，正文只出一遍。"""
    from server.core.provider_router import ProviderRouter

    calls = {"budgets": []}

    async def fake_once(self, prompt, system_prompt, model, temperature, max_tokens):
        calls["budgets"].append(max_tokens)
        if max_tokens <= 4096:
            yield ("thinking", "思考消耗全部预算...")
            return
        yield ("text", "真正的分镜正文")

    monkeypatch.setattr(ProviderRouter, "_stream_reasoning_once", fake_once)
    router = ProviderRouter.__new__(ProviderRouter)
    router.cfg = type("Cfg", (), {"api_base": "https://api.test/v1", "api_key": "k",
                                  "models": type("M", (), {"text": "m", "script": None})(), "model": "m"})()

    chunks = []
    beats = {"n": 0}
    async for kind, text in router.stream_reasoning_and_text(
        prompt="p", max_tokens=4096, on_activity=lambda: beats.__setitem__("n", beats["n"] + 1),
    ):
        chunks.append((kind, text))
    assert [k for k, _ in chunks] == ["thinking", "notice", "text"], chunks
    assert "8192" in chunks[1][1], "notice 必须透出重发后的预算，不再是纯静默"
    assert chunks[-1][1] == "真正的分镜正文"
    assert calls["budgets"] == [4096, 8192], "溢出后预算应翻倍重发"
    # 静默重发期间没有任何 chunk 被转发，但内部 chunk 也要喂活性（on_activity）
    assert beats["n"] >= 2, f"on_activity 应在重发期间触发，实际 {beats['n']} 次"

    # 思考后正常出正文的模型：不触发重发
    calls["budgets"].clear()

    async def fake_once_ok(self, prompt, system_prompt, model, temperature, max_tokens):
        calls["budgets"].append(max_tokens)
        yield ("thinking", "短思考")
        yield ("text", "正文")

    monkeypatch.setattr(ProviderRouter, "_stream_reasoning_once", fake_once_ok)
    chunks2 = [c async for c in router.stream_reasoning_and_text(prompt="p", max_tokens=4096)]
    assert calls["budgets"] == [4096]
    assert [k for k, _ in chunks2] == ["thinking", "text"]


def test_storyboard_prompts_honor_project_overrides(tmp_project):
    """验证分镜系统指令与单段指令能精准响应 prompt_registry 中的剧目自定义覆盖。"""
    from server.core.prompt_registry import prompt_registry
    from server.routers.storyboard import _episode_card_sys_prompt, _segment_card_sys_prompt, _segment_card_user_prompt

    # 默认值
    def_sys = _episode_card_sys_prompt()
    assert "短剧分段分镜表" in def_sys or "中文分镜卡" in def_sys

    # 写入剧目级自定义覆盖
    prompt_registry.save_prompt_override(
        prompt_id="storyboard_card_director",
        system_prompt="【剧目专属】顶级动作短剧导演系统指令",
        user_template="【剧目专属】请为第 {{ep}} 集规划分镜：\n{{script_content}}",
        project_dir=tmp_project,
    )
    prompt_registry.save_prompt_override(
        prompt_id="segment_card_refine",
        system_prompt="【剧目专属】单段分镜精修总监指令",
        user_template="【剧目专属】重出片段：{{script_text}}",
        project_dir=tmp_project,
    )

    # 验证读取
    ovr_sys = _episode_card_sys_prompt(target_dir=tmp_project)
    assert ovr_sys == "【剧目专属】顶级动作短剧导演系统指令"

    ovr_seg_sys = _segment_card_sys_prompt(1, target_dir=tmp_project)
    assert ovr_seg_sys == "【剧目专属】单段分镜精修总监指令"

    ovr_seg_user = _segment_card_user_prompt(1, "对决开始", "叶飞", "", target_dir=tmp_project)
    assert "【剧目专属】重出片段：对决开始" in ovr_seg_user

