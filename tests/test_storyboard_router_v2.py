# -*- coding: utf-8 -*-
import json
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
    export_storyboard_messages,
    export_segment_assets_zip,
    get_h3_segments_response,
)

MOCK_SEG_CARD = """## 段 1 · 15s

【主体】 Image 1 = CHR-001（陆沉）
【概括】 大模型真实生成的第 1 幕重修分镜：陆沉神色凌厉，拔剑指天。
【镜 1】 特写｜缓推｜5s
画面：聚焦陆沉手中利刃与坚定双眸。
台词 陆沉（心声）：我命由我不由天！
【镜 2】 近景｜固定｜5s
画面：陆沉收住剑势，目光压向画面右侧。
【镜 3】 特写｜缓拉｜5s
画面：剑锋缓缓下压，落至画面下方。
【声音】 狂风呼啸，利刃破空声
【配乐】 高亢激昂的战鼓重低音卡点

[EN] summary: lu chen draws his blade, eyes fixed upward.
[EN] shot 1: A close shot of <Subject 1>. <Subject 1> grips the blade with jaw set. The camera pushes in.
[EN] shot 2: A medium close shot of <Subject 1>. <Subject 1> lowers the blade and holds a hard gaze. The camera holds.
[EN] shot 3: A close shot of <Subject 1>. The blade tip settles below frame. The camera pulls back.
[EN] soundscape: howling wind, blade cutting air
[EN] music: soaring war drums with heavy accents
"""


@pytest.fixture
def tmp_project(tmp_path):
    p_dir = tmp_path / "test_drama"
    p_dir.mkdir()
    scripts_dir = p_dir / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "ch-001.md").write_text(
        "## 第 1 章 · 退婚风波\n【场景】大厅\n【镜 1】远景 缓推 4s\n主角端坐。\n主角：退婚？\n【镜 2】特写 固定 3s\n配角冷笑。",
        encoding="utf-8"
    )
    # 有效网关配置（C-TEST-MOCK-LAYER@1）：build_text_agent 配置校验必须通过；运行原语
    # 已被各用例 patch，mock.invalid 不会发生真实网关请求。
    (p_dir / "studio_config.json").write_text(
        json.dumps({
            "api_base": "https://mock.invalid/v1",
            "api_key": "mock-gateway-key",
            "models": {"text": "mock-text-model"},
        }, ensure_ascii=False),
        encoding="utf-8",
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
        prompt="## 段 1 · 15s\n\n[summary]\n更新后的剧情总结\n[detailed_description]\n[Shot 1] 全景 5s\n新画面描述",
        project=tmp_project,
    )
    up_res = await update_segment_prompt(req)
    assert up_res["ok"] is True
    assert len(up_res["segments"]) >= 1

    # 1. 验证大模型调用异常时明确返回 ok: False 与错误说明，绝不静默覆盖
    from server.core import structured_llm

    async def mock_run_text_fail(agent, sys_prompt, user_prompt):
        raise RuntimeError("模拟网关不可用")

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text_fail)
    regen_req = RegenerateSegmentRequest(
        ep=1,
        segment_id=1,
        project=tmp_project,
    )
    fail_res = await regenerate_segment(regen_req)
    assert fail_res["ok"] is False
    assert "大模型" in fail_res["error"]

    # 2. 模拟真实大模型返回中文分镜卡，验证解析、真源落盘与双语编译
    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)

    reg_res = await regenerate_segment(regen_req)
    assert reg_res["ok"] is True
    assert reg_res["segment_id"] == 1

    # 真源落盘 + segments 兑现中文卡契约
    assert os.path.isfile(os.path.join(tmp_project, "storyboard", "ch-001.json"))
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
    assert "第 1 章第 1 段分镜重出" in latest_task["title"]


@pytest.mark.anyio
async def test_override_semantics(tmp_project, monkeypatch):
    from server.core import structured_llm

    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)

    regen_req = RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project)
    assert (await regenerate_segment(regen_req))["ok"] is True

    # 手改 h3 提示词 → override 生效，prompt_state=modified（段头仍须满足固定 15 秒门禁）
    override = "## 段 1 · 15s\n\n手改稿内容"
    ov_res = await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt=override, project=tmp_project))
    assert ov_res["ok"] is True
    seg = next(s for s in ov_res["segments"] if s["segment_id"] == 1)
    assert seg["prompt_state"] == "modified"
    assert seg["full_prompt"] == override

    # 清除手改稿：空 prompt 回到仍新鲜的编译稿
    clear_res = await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt="", project=tmp_project))
    seg_clear = next(s for s in clear_res["segments"] if s["segment_id"] == 1)
    assert seg_clear["prompt_state"] == "ready"

    # 再次设置手改稿后改中文卡：确认保存，但旧英文槽位失效，只落草稿不发布提示词
    await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt=override, project=tmp_project))
    card_res = await update_segment_card(UpdateSegmentCardRequest(
        ep=1, segment_id=1, summary_cn="新概括：陆沉掷杯而起。", project=tmp_project))
    assert card_res["ok"] is False and card_res["needs_override_clear"] is True

    force_res = await update_segment_card(UpdateSegmentCardRequest(
        ep=1, segment_id=1, summary_cn="新概括：陆沉掷杯而起。", force_clear_override=True, project=tmp_project))
    assert force_res["ok"] is True and force_res["recompiled"] is False
    seg2 = next(s for s in force_res["segments"] if s["segment_id"] == 1)
    assert seg2["prompt_state"] == "stale"
    assert seg2["summary"] == "新概括：陆沉掷杯而起。"
    assert seg2["full_prompt"] == ""


@pytest.mark.anyio
async def test_update_segment_card_recompiles_segment(tmp_project, monkeypatch):
    from server.core import structured_llm

    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)
    regen_req = RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project)
    assert (await regenerate_segment(regen_req))["ok"] is True

    # 未改视觉内容的保存仍可重编译
    req = UpdateSegmentCardRequest(
        ep=1, segment_id=1,
        shots=[
            UpdateSegmentCardShot(no=1, dur_sec=5),
            UpdateSegmentCardShot(no=2, dur_sec=5),
            UpdateSegmentCardShot(no=3, dur_sec=5),
        ],
        project=tmp_project,
    )
    res = await update_segment_card(req)
    assert res["ok"] is True and res["recompiled"] is True
    seg = next(s for s in res["segments"] if s["segment_id"] == 1)
    assert seg["duration_sec"] == 15
    assert "我命由我不由天" in seg["full_prompt"]

    prompt_paths = [
        os.path.join(tmp_project, "prompts", "ch-001.md"),
        os.path.join(tmp_project, "prompts", "ch-001.seedance.md"),
        os.path.join(tmp_project, "h3", "h3-prompts-ch1.md"),
    ]
    before = {path: open(path, "rb").read() for path in prompt_paths}

    # 改中文动作会作废旧英文动作：保存草稿成功，但不发布中英错配的提示词
    changed = await update_segment_card(UpdateSegmentCardRequest(
        ep=1, segment_id=1,
        shots=[UpdateSegmentCardShot(no=1, dur_sec=5, action_cn="全新动作：陆沉掷杯而起。")],
        project=tmp_project,
    ))
    assert changed["ok"] is True and changed["recompiled"] is False
    changed_seg = next(s for s in changed["segments"] if s["segment_id"] == 1)
    assert changed_seg["prompt_state"] == "stale"
    assert changed_seg["shots"][0]["description"] == "全新动作：陆沉掷杯而起。"
    assert changed_seg["full_prompt"] == ""
    assert {path: open(path, "rb").read() for path in prompt_paths} == before
    # 资产码格式不合法被拒（格式校验在资产库为空时也生效）
    bad = UpdateSegmentCardRequest(
        ep=1, segment_id=1,
        subjects=[{"slot": 1, "entity_id": "ENT-BAD-001", "look_id": "BADCODE", "name": "不存在"}],
        project=tmp_project,
    )
    with pytest.raises(Exception):
        await update_segment_card(bad)


@pytest.mark.anyio
async def test_regenerate_segment_stream_with_thinking(tmp_project, monkeypatch):
    import json

    from server.core import structured_llm
    from studio_core.storyboard_compiler import ChineseStreamFilter
    from tests._stage_runner import run_stage_events

    async def mock_run_stream(agent, *args, **kwargs):
        assert agent._text_validate_fn(MOCK_SEG_CARD)[0] is True
        yield ("thinking", "先分析主角陆沉在退婚后的情绪...")
        yield ("thinking", "景别设计先特写后环绕...")
        # 通道原语对 text 事件内置中文卡过滤器（[EN] 槽位静默吞掉），mock 保持同一行为
        flt = ChineseStreamFilter()
        visible = flt.feed(MOCK_SEG_CARD) + flt.flush()
        yield ("text", visible)

    monkeypatch.setattr(structured_llm, "run_agent_stream", mock_run_stream)

    events, _result, job = await run_stage_events(
        "storyboard_segment",
        {"project": tmp_project, "ep": 1, "segment_id": 1},
    )
    names = [name for name, _ in events]
    assert job["status"] == "done"
    assert "thinking" in names
    assert any("先分析主角陆沉" in json.dumps(data, ensure_ascii=False)
               for name, data in events if name == "thinking")
    assert "text" in names
    joined_text = "".join(
        str(data.get("text") or "") for name, data in events if name == "text"
    )
    # 中文分镜卡流式可见
    assert "聚焦陆沉手中利刃与坚定双眸" in joined_text
    # [EN] 槽位被过滤器吞掉，不出现在 text 事件里
    assert "[EN] summary" not in joined_text
    assert names[-1] == "done", "成功终态只能有一个 done"
    # done 里的编译产物带中文台词
    done = events[-1][1]
    assert "<d>[Chinese] 我命由我不由天！</d>" in json.dumps(done, ensure_ascii=False)


def test_fallback_extracts_real_script_shots(tmp_project):
    """兜底拆解必须吃下真实剧本镜头行（竖线带空格的官方剧本格式），不再退化为罐头单镜。"""
    from server.routers.storyboard import build_fallback_storyboard_json
    script = find_script_text(tmp_project, 1)
    data = build_fallback_storyboard_json(script, 1, [{"code": "CHR-001", "name": "陆沉", "kind": "character"}])
    shots = [sh for seg in data["segments"] for sh in seg["shots"]]
    assert len(shots) >= 2, f"剧本有【镜 N】行却只拆出 {len(shots)} 镜"
    assert all(sh["action_cn"] for sh in shots), "每个兜底镜头都应带剧本动作"
    assert shots[0]["dialogue"], "剧本台词行应被提取进镜头"

    # C-FALLBACK-RANGE@1：段长 clamp 从档位真源派生——显式传默认档区间与缺省调用输出等价
    ranged = build_fallback_storyboard_json(
        script, 1, [{"code": "CHR-001", "name": "陆沉", "kind": "character"}], 4.0, 15.0)
    assert ranged == data


@pytest.mark.anyio
async def test_regenerate_retries_once_with_feedback(tmp_project, monkeypatch):
    """第一次输出格式漂移 → 校验拒绝并回喂错误反馈重试一次 → 第二次成功，不再直接报错。"""
    from server.core import structured_llm
    garbage = "这是一段完全无关的自由文本，没有任何段头与镜头行。"
    calls = {"n": 0, "feedback": []}

    async def mock_run_text(agent, sys_prompt, user_prompt):
        # 模拟 pydantic-ai graph 的内建校验重试：首轮输出漂移被 output_validator
        # （agent._text_validate_fn）拒绝，错误文案经 ModelRetry 回喂后自动重发。
        validate = getattr(agent, "_text_validate_fn", None)
        raw = garbage
        calls["n"] += 1
        if validate is not None:
            ok, errors = validate(raw)
            if not ok:
                calls["feedback"].append("\n".join(errors))
                raw = MOCK_SEG_CARD
                calls["n"] += 1
                validate(raw)
        return raw

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)
    reg_res = await regenerate_segment(RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project))
    assert reg_res["ok"] is True
    assert calls["n"] == 2, "解析失败必须恰好重试一次"
    # 重试必须由校验错误反馈驱动：首轮被拒且错误文案非空（ModelRetry 回喂内容）
    assert calls["feedback"] and calls["feedback"][0].strip(), "校验失败必须产出回喂反馈"
    seg = reg_res["segment"]
    assert seg["shots"][0]["description"] == "聚焦陆沉手中利刃与坚定双眸。"



def test_storyboard_prompts_honor_project_overrides(tmp_project):
    """验证分镜系统指令与单段指令能精准响应 prompt_registry 中的剧目自定义覆盖。"""
    from server.core.prompt_registry import prompt_registry
    from server.routers.storyboard import _chapter_card_sys_prompt, _segment_card_sys_prompt, _segment_card_user_prompt

    # 默认值
    def_sys = _chapter_card_sys_prompt()
    assert "短剧分段分镜表" in def_sys or "中文分镜卡" in def_sys

    # 写入剧目级自定义覆盖
    prompt_registry.save_prompt_override(
        prompt_id="storyboard_card_director",
        system_prompt="【剧目专属】顶级动作短剧导演系统指令",
        user_template="【剧目专属】请为第 {{chapter}} 章规划分镜：\n{{script_content}}",
        project_dir=tmp_project,
    )
    prompt_registry.save_prompt_override(
        prompt_id="segment_card_refine",
        system_prompt="【剧目专属】单段分镜精修总监指令",
        user_template="【剧目专属】重出片段：{{script_text}}",
        project_dir=tmp_project,
    )

    # 验证读取
    ovr_sys = _chapter_card_sys_prompt(target_dir=tmp_project)
    assert ovr_sys == "【剧目专属】顶级动作短剧导演系统指令"

    ovr_seg_sys = _segment_card_sys_prompt(1, target_dir=tmp_project)
    assert ovr_seg_sys == "【剧目专属】单段分镜精修总监指令"

    ovr_seg_user = _segment_card_user_prompt(1, "对决开始", "叶飞", "", target_dir=tmp_project)
    assert "【剧目专属】重出片段：对决开始" in ovr_seg_user


def _storyboard_artifact_bytes(project_dir):
    from studio_core.storyboard_compiler import storyboard_path

    paths = [
        storyboard_path(project_dir, 1),
        os.path.join(project_dir, "prompts", "ch-001.md"),
        os.path.join(project_dir, "h3", "h3-prompts-ch1.md"),
        os.path.join(project_dir, "prompts", "ch-001.seedance.md"),
    ]
    return {path: open(path, "rb").read() for path in paths}


def test_unready_assets_save_draft_but_block_prompt_publish(tmp_project, monkeypatch):
    import studio_core.storyboard_compiler as compiler
    from server.routers.storyboard import _persist_storyboard_chapter

    data, issues = compiler.parse_storyboard_card(
        MOCK_SEG_CARD, 1, {"CHR-001": "陆沉"})
    assert issues == []
    with open(os.path.join(tmp_project, "04-素材接线单.md"), "w", encoding="utf-8") as handle:
        handle.write("registry")
    monkeypatch.setattr(compiler, "asset_entry_map", lambda _project: {
        "CHR-001": {"code": "CHR-001", "name": "陆沉", "kind": "character",
                    "description": "完整角色定义", "video_ready": False},
    })
    monkeypatch.setattr(compiler, "read_anchor_sections", lambda _project: {
        "陆沉": {"lock": "Lu Chen in a black robe."},
    })

    compile_issues, validate_issues, recompiled = _persist_storyboard_chapter(
        tmp_project, 1, data)
    assert recompiled is False
    assert validate_issues == []
    assert any("没有 approved/video_ready 参考图" in issue for issue in compile_issues)
    assert compiler.load_storyboard(tmp_project, 1)["segments"][0]["summary_en"]
    assert not os.path.exists(os.path.join(tmp_project, "prompts", "ch-001.md"))


@pytest.mark.anyio
async def test_incomplete_regeneration_saves_draft_without_overwriting_prompts(tmp_project, monkeypatch):
    from fastapi import HTTPException
    from server.core import structured_llm
    from studio_core.storyboard_compiler import load_storyboard

    async def mock_complete(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_complete)
    req = RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project)
    assert (await regenerate_segment(req))["ok"] is True
    before = _storyboard_artifact_bytes(tmp_project)

    incomplete_card = "\n".join(
        line for line in MOCK_SEG_CARD.splitlines() if not line.startswith("[EN]"))

    async def mock_incomplete(*args, **kwargs):
        return incomplete_card

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_incomplete)
    result = await regenerate_segment(req)
    assert result["ok"] is True
    assert result["recompiled"] is False
    assert result["segment"]["prompt_state"] == "stale"
    assert result["segment"]["full_prompt"] == ""
    assert any("summary_en 不能为空" in issue for issue in result["issues"])
    assert load_storyboard(tmp_project, 1)["segments"][0]["summary_en"] == ""
    after = _storyboard_artifact_bytes(tmp_project)
    for path in (os.path.join(tmp_project, "prompts", "ch-001.md"),
                 os.path.join(tmp_project, "h3", "h3-prompts-ch1.md"),
                 os.path.join(tmp_project, "prompts", "ch-001.seedance.md")):
        assert after[path] == before[path]

    with pytest.raises(HTTPException) as exc_info:
        await export_storyboard_messages(chapter=1, project=tmp_project)
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "storyboard.not_delivery_ready"

    with pytest.raises(HTTPException) as exc_info:
        await export_segment_assets_zip(chapter=1, segment_id=1, project=tmp_project)
    assert exc_info.value.status_code == 409
    assert any("summary_en 不能为空" in issue
               for issue in exc_info.value.detail["issues"])


@pytest.mark.anyio
async def test_invalid_card_edit_does_not_overwrite_existing_artifacts(tmp_project, monkeypatch):
    from fastapi import HTTPException
    from server.core import structured_llm

    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)
    assert (await regenerate_segment(RegenerateSegmentRequest(
        ep=1, segment_id=1, project=tmp_project)))["ok"] is True
    before = _storyboard_artifact_bytes(tmp_project)

    with pytest.raises(HTTPException) as exc_info:
        await update_segment_card(UpdateSegmentCardRequest(
            ep=1, segment_id=1, summary_cn="{{TODO_summary}}", project=tmp_project))
    assert exc_info.value.status_code == 422
    assert _storyboard_artifact_bytes(tmp_project) == before


@pytest.mark.anyio
async def test_publish_io_failure_rolls_back_all_artifacts(tmp_project, monkeypatch):
    from server.core import structured_llm
    from studio_core.storyboard_compiler import load_storyboard
    from server.routers.storyboard import _publish_storyboard_artifacts

    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)
    assert (await regenerate_segment(RegenerateSegmentRequest(
        ep=1, segment_id=1, project=tmp_project)))["ok"] is True
    before = _storyboard_artifact_bytes(tmp_project)
    real_replace = os.replace
    calls = {"count": 0}

    def fail_third_replace(src, dst):
        calls["count"] += 1
        if calls["count"] == 3:
            raise OSError("simulated publish failure")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_third_replace)
    with pytest.raises(OSError, match="simulated publish failure"):
        _publish_storyboard_artifacts(
            tmp_project, 1, load_storyboard(tmp_project, 1), "new h3", "new seedance")
    assert _storyboard_artifact_bytes(tmp_project) == before


def test_structured_validators_reject_language_fallback(tmp_project):
    from server.routers.storyboard import make_batch_validator, validate_segment_card

    bad_card = MOCK_SEG_CARD.replace(
        "[EN] summary: lu chen draws his blade, eyes fixed upward.",
        "[EN] summary: N/A",
    )
    ok, errors, _ = validate_segment_card(tmp_project, 1, 1, bad_card)
    assert ok is False
    assert any("summary_en 不能填写 N/A" in issue for issue in errors)

    batch_validator = make_batch_validator(tmp_project, 1)
    batch_validator.batch_script = "陆沉拔剑。"
    ok, errors = batch_validator(bad_card)
    assert ok is False
    assert any("summary_en 不能填写 N/A" in issue for issue in errors)

    incomplete_card = "\n".join(
        line for line in MOCK_SEG_CARD.splitlines() if not line.startswith("[EN]"))
    ok, errors, parsed = validate_segment_card(tmp_project, 1, 1, incomplete_card)
    assert ok is True, errors
    assert parsed["summary_en"] == ""
    ok, errors = batch_validator(incomplete_card)
    assert ok is True, errors


@pytest.mark.anyio
async def test_media_dialogue_edit_preserves_closed_mouth_state(tmp_project, monkeypatch):
    from server.core import structured_llm

    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)
    assert (await regenerate_segment(RegenerateSegmentRequest(
        ep=1, segment_id=1, project=tmp_project)))["ok"] is True
    result = await update_segment_card(UpdateSegmentCardRequest(
        ep=1,
        segment_id=1,
        shots=[UpdateSegmentCardShot(
            no=1,
            dialogue=[{"speaker": "陆沉", "mode": "media", "media": "广播", "line": "通知全军集合。"}],
        )],
        project=tmp_project,
    ))
    assert result["ok"] is True
    prompt = result["segments"][0]["full_prompt"]
    assert "says through the radio speaker" in prompt
    assert "while their lips remain completely closed." in prompt

def _seed_chapter_assets(tmp_project: str) -> None:
    """为 regenerate 的 CHR-001 主体注册 entity，让真源 subjects 命中 registry。"""
    from studio_core import asset_store

    asset_store.ensure_empty_v2(tmp_project)
    asset_store.mutate_batch(tmp_project, expected_revision=0, ops=[
        {"op": "add_identity", "entity_id": "ENT-CHR-001", "base_code": "CHR-001",
         "kind": "character", "canonical_name": "陆沉"},
        {"op": "add_look", "entity_id": "ENT-CHR-001", "variant_type": "base",
         "label": "常服", "from": {"chapter": 1}, "design_text": "黑袍长剑"},
    ])


async def _regen_fresh_project(tmp_project, monkeypatch) -> None:
    """mock LLM 落真源 → fresh 起点。

    发布轨（publish_artifacts）已提交 manifest；草稿轨（资产门禁 WARN）不发布产物，
    手动补 canonical 与 manifest 基线，两种场景统一收敛到 fresh。
    """
    from studio_core import source_manifest
    from server.core import structured_llm

    async def mock_run_text(*args, **kwargs):
        return MOCK_SEG_CARD

    monkeypatch.setattr(structured_llm, "run_agent_text", mock_run_text)
    res = await regenerate_segment(RegenerateSegmentRequest(ep=1, segment_id=1, project=tmp_project))
    assert res["ok"] is True, res.get("issues") or res.get("error")
    prompts_dir = os.path.join(tmp_project, "prompts")
    canonical = os.path.join(prompts_dir, "ch-001.md")
    if not os.path.isfile(canonical):
        os.makedirs(prompts_dir, exist_ok=True)
        with open(canonical, "w", encoding="utf-8") as f:
            f.write("compiled h3 prompt\n")
        with open(os.path.join(prompts_dir, "ch-001.seedance.md"), "w", encoding="utf-8") as f:
            f.write("compiled seedance\n")
        source_manifest.write(tmp_project, 1, "storyboard")


def _style_lock_path(tmp_project: str) -> str:
    return os.path.join(tmp_project, "03-画风锁.md")


STYLE_LOCK_TEXT = "# 画风锁\n\n## STYLE 块\n\n```\nStylized ink-wash CG, muted grey-blue.\n```\n"


@pytest.mark.anyio
async def test_prompts_freshness_follows_source_manifest(tmp_project, monkeypatch):
    """判鲜统一 source_manifest v2：画风锁/资产变化 stale、手改稿 fresh、mtime 洗白失效。"""
    from server.routers.storyboard import _chapter_source_state

    with open(_style_lock_path(tmp_project), "w", encoding="utf-8") as f:
        f.write(STYLE_LOCK_TEXT)

    await _regen_fresh_project(tmp_project, monkeypatch)

    # 基线 fresh
    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "ok", state["prompts_note"]

    # 改画风锁 STYLE 块 → stale，note 指向画风锁
    with open(_style_lock_path(tmp_project), "a", encoding="utf-8") as f:
        f.write("\n<!-- style touched -->\n")
    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "stale"
    assert "画风锁" in state["prompts_note"]

    # 保存段卡（重编译）→ 回到 fresh
    res = await update_segment_card(UpdateSegmentCardRequest(
        ep=1, segment_id=1,
        shots=[UpdateSegmentCardShot(no=1, dur_sec=5), UpdateSegmentCardShot(no=2, dur_sec=5),
               UpdateSegmentCardShot(no=3, dur_sec=5)],
        project=tmp_project,
    ))
    assert res["ok"] is True and res["recompiled"] is True
    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "ok", state["prompts_note"]


@pytest.mark.anyio
async def test_prompts_stale_when_registry_prompt_locks_change(tmp_project, monkeypatch):
    from studio_core import asset_store
    from server.routers.storyboard import _chapter_source_state

    with open(_style_lock_path(tmp_project), "w", encoding="utf-8") as f:
        f.write(STYLE_LOCK_TEXT)
    _seed_chapter_assets(tmp_project)
    await _regen_fresh_project(tmp_project, monkeypatch)

    reg = asset_store.load_registry(tmp_project, strict=True)
    assert reg.identities["ENT-CHR-001"] in reg.identities.values()
    asset_store.mutate_batch(tmp_project, expected_revision=reg.revision, ops=[
        {"op": "update_identity", "entity_id": "ENT-CHR-001",
         "patch": {"prompt_locks": {"hair": "年龄锚：18 岁\n发型锚：银白长发，束金环"}}},
    ])

    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "stale", state["prompts_note"]
    assert "资产" in state["prompts_note"]


@pytest.mark.anyio
async def test_override_save_and_byte_rewrite_stay_fresh(tmp_project, monkeypatch):
    """手改稿保存后判 fresh；等字节重写真源（mtime 变、内容不变）不再洗成 stale。"""
    from server.routers.storyboard import _chapter_source_state

    with open(_style_lock_path(tmp_project), "w", encoding="utf-8") as f:
        f.write(STYLE_LOCK_TEXT)

    await _regen_fresh_project(tmp_project, monkeypatch)

    override = "## 段 1 · 15s\n\n手改稿内容"
    ov_res = await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt=override, project=tmp_project))
    assert ov_res["ok"] is True
    seg = next(s for s in ov_res["segments"] if s["segment_id"] == 1)
    assert seg["prompt_state"] == "modified"
    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "ok", state["prompts_note"]

    # 等字节重写 storyboard JSON（mtime 变、内容不变）→ 内容哈希不变，仍 fresh
    source_path = os.path.join(tmp_project, "storyboard", "ch-001.json")
    with open(source_path, "r", encoding="utf-8") as f:
        same_bytes = f.read()
    bumped = os.path.getmtime(source_path) + 120
    with open(source_path, "w", encoding="utf-8") as f:
        f.write(same_bytes)
    os.utime(source_path, (bumped, bumped))
    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "ok", state["prompts_note"]

    # 清除手改稿 → 回到编译稿，仍 fresh
    clear_res = await update_segment_prompt(UpdateSegmentPromptRequest(
        ep=1, segment_id=1, prompt="", project=tmp_project))
    assert clear_res["ok"] is True
    state = _chapter_source_state(tmp_project, 1)
    assert state["prompts_status"] == "ok", state["prompts_note"]


@pytest.mark.anyio
async def test_prompts_status_endpoint_reports_manifest_stale(tmp_project, monkeypatch):
    """prompts-status 端点同一口径：画风锁变更 → stale；legacy 无真源项目行为不变。"""
    from server.routers.storyboard import get_prompts_status

    with open(_style_lock_path(tmp_project), "w", encoding="utf-8") as f:
        f.write(STYLE_LOCK_TEXT)

    await _regen_fresh_project(tmp_project, monkeypatch)

    res = await get_prompts_status(chapter=1, project=tmp_project)
    assert res["statuses"][0]["prompts_status"] == "ok"

    with open(_style_lock_path(tmp_project), "a", encoding="utf-8") as f:
        f.write("\n<!-- touched -->\n")
    res = await get_prompts_status(chapter=1, project=tmp_project)
    assert res["statuses"][0]["prompts_status"] == "stale"

