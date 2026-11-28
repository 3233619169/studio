# -*- coding: utf-8 -*-
"""分镜守门三路由（preflight / view / ensure）与章计划 exists 注水的真值测试。"""
import json
import os

import pytest

from server.routers.novel import get_chapter_plan
from server.routers.storyboard import (
    EnsurePromptsRequest,
    PreflightPromptsRequest,
    ensure_prompts,
    preflight_prompts,
)
from studio_core.storyboard_compiler import (
    load_storyboard,
    parse_storyboard_card,
    resolve_speaker_codes,
    save_storyboard,
    storyboard_path,
)
from server.routers.storyboard import get_prompts_status, get_storyboard_view


SAMPLE_CARD = """## 段 1 · 15s

【主体】 Image 1 = CHR-001（陆沉）
【概括】 陆沉拔剑立誓。
【镜 1】 特写｜缓推｜5s
画面：陆沉手中利刃出鞘，剑尖直指退婚书。
台词 陆沉（心声）：我命由我不由天！
【镜 2】 近景｜固定｜5s
画面：陆沉压住剑锋，目光沉下来。
【镜 3】 特写｜缓拉｜5s
画面：剑尖落在退婚书上，纸面裂开一道细痕。
【声音】 利刃出鞘声
【配乐】 战鼓重低音卡点

[EN] summary: lu chen draws his blade.
[EN] shot 1: A close shot of <Subject 1>. <Subject 1> grips the blade. The camera pushes in.
[EN] shot 2: A medium close shot of <Subject 1>. <Subject 1> lowers the blade. The camera holds.
[EN] shot 3: A close shot of <Subject 1>. The blade tip rests on the letter. The camera pulls back.
[EN] soundscape: blade unsheathing
[EN] music: war drums
"""


@pytest.fixture
def tmp_project(tmp_path):
    p_dir = tmp_path / "gate_drama"
    (p_dir / "scripts").mkdir(parents=True)
    (p_dir / "scripts" / "ch-001.md").write_text(
        "## 第 1 章 · 退婚风波\n【场景】大厅\n【镜 1】特写 缓推 5s\n陆沉拔剑。\n陆沉（心声）：我命由我不由天！\n【镜 2】近景 固定 5s\n陆沉压住剑锋，目光沉下来。\n【镜 3】特写 缓拉 5s\n剑尖落在退婚书上。",
        encoding="utf-8",
    )
    return str(p_dir)


def _seed_source(tmp_project: str, chapter: int = 1) -> None:
    data, issues = parse_storyboard_card(SAMPLE_CARD, chapter, {"CHR-001": "陆沉"})
    assert issues == []
    resolve_speaker_codes(data, tmp_project)
    save_storyboard(tmp_project, chapter, data)


@pytest.mark.anyio
async def test_chapter_plan_exists_flag(tmp_path):
    # 无计划 → exists=false
    empty = tmp_path / "no_plan"
    empty.mkdir()
    res = await get_chapter_plan(project=str(empty))
    assert res["ok"] is True and res["exists"] is False and res["plan"] is None

    # 有计划 → exists=true 且 plan 原文返回
    full = tmp_path / "with_plan"
    full.mkdir()
    plan = {
        "schema_version": 4, "plan_id": "p1", "revision": 1, "status": "ready",
        "planning_method": "chapter_direct", "source_hash": "stub-hash",
        "chapters": [{"chapter": 1, "chapter_id": "CH-001", "title": "初见"}],
    }
    (full / "chapter_plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    res2 = await get_chapter_plan(project=str(full))
    assert res2["exists"] is True
    assert res2["plan"]["plan_id"] == "p1"
    assert res2["chapters"] == plan["chapters"]


@pytest.mark.anyio
async def test_preflight_and_ensure_lifecycle(tmp_project):
    # 1) 无任何产物：can_compile=false 且有阻塞项（没材料可编译）
    pre0 = await preflight_prompts(PreflightPromptsRequest(chapter=2, project=tmp_project))
    assert pre0["passed"] is False and pre0["can_compile"] is False
    assert pre0["blockers"], "无剧本无真源必须给阻塞项"
    assert pre0["can_view_prompts"] is False

    # 2) 有剧本有真源但无编译产物：can_compile=true，ensure 一次补齐（从剧本兜底建卡）
    _seed_source(tmp_project)
    pre1 = await preflight_prompts(PreflightPromptsRequest(chapter=1, project=tmp_project))
    assert pre1["prompts_status"] == "missing" and pre1["can_compile"] is True
    assert pre1["storyboard_missing"] is False and pre1["storyboard_file"]

    ens = await ensure_prompts(EnsurePromptsRequest(chapter=1, project=tmp_project))
    assert ens["ok"] is True and ens["compiled"] is True and ens["skipped"] is False
    assert ens["reason"] == "compiled" and ens["prompts_status"] == "ok"
    assert os.path.isfile(ens["prompt_file"])

    # 3) 产物已齐：preflight passed=true；ensure 幂等跳过
    pre2 = await preflight_prompts(PreflightPromptsRequest(chapter=1, project=tmp_project))
    assert pre2["passed"] is True and pre2["can_compile"] is False
    ens2 = await ensure_prompts(EnsurePromptsRequest(chapter=1, project=tmp_project))
    assert ens2["skipped"] is True and ens2["reason"] == "fresh" and ens2["compiled"] is False

    # 4) ensure 是新编译器产物：六段结构 + 台词保 [Chinese]，不是旧引擎协议残留
    compiled = open(ens["prompt_file"], encoding="utf-8").read()
    assert "[subject_definitions]" in compiled and "[Shot 1]" in compiled
    assert "<d>[Chinese] 我命由我不由天！</d>" in compiled


@pytest.mark.anyio
async def test_view_contract_fields(tmp_project, tmp_path):
    # 无真源但有剧本：model.exists=false，readiness=ready_to_compile
    view0 = await get_storyboard_view(chapter=1, project=tmp_project)
    assert view0["artifacts"]["storyboard"]["exists"] is False
    assert view0["readiness"] == "ready_to_compile"
    assert view0["can_view_prompts"] is False

    _seed_source(tmp_project)
    view1 = await get_storyboard_view(chapter=1, project=tmp_project)
    assert view1["artifacts"]["storyboard"]["exists"] is True
    assert view1["artifacts"]["storyboard"]["mtime"]
    assert view1["readiness"] == "ready_to_compile"
    assert view1["can_compile"] is True
    # 产物自描述溯源：save_storyboard 落盘时盖进 JSON，view 原样透出
    assert view1["artifacts"]["storyboard"]["generated_at"], "真源必须有 generated_at"
    # 剧本写在真源之前：无漂移
    assert view1["stale"] is False and view1["stale_reason"] == ""

    await ensure_prompts(EnsurePromptsRequest(chapter=1, project=tmp_project))
    view2 = await get_storyboard_view(chapter=1, project=tmp_project)
    assert view2["prompts_status"] == "ok"
    assert view2["readiness"] == "compiled" and view2["can_compile"] is False
    # 自动 ensure 的去重键消费字段必须真实存在
    assert view2["script"]["mtime"]
    assert view2["segments"], "segments 既有消费字段保留"

    # 剧本漂移：剧本比真源新 → stale=true，前端据此亮「剧本已更新」徽章
    # （显式抬高 120s：测试里两次写盘间隔毫秒级，会落在 view 的 1s 竞态容差内）
    script_path = os.path.join(tmp_project, "scripts", "ch-001.md")
    bumped = os.path.getmtime(os.path.join(tmp_project, "storyboard", "ch-001.json")) + 120
    os.utime(script_path, (bumped, bumped))
    view_stale = await get_storyboard_view(chapter=1, project=tmp_project)
    assert view_stale["stale"] is True
    assert "剧本" in view_stale["stale_reason"]

    # 完全无材料的项目：readiness=draft
    blank = str(tmp_path / "blank_no_material")
    os.makedirs(blank, exist_ok=True)
    view3 = await get_storyboard_view(chapter=1, project=blank)
    assert view3["readiness"] == "draft"


@pytest.mark.anyio
async def test_ensure_blocked_without_material(tmp_path):
    empty = tmp_path / "blank"
    empty.mkdir()
    ens = await ensure_prompts(EnsurePromptsRequest(ep=1, project=str(empty)))
    assert ens["ok"] is True and ens["skipped"] is True and ens["reason"] == "blocked"


@pytest.mark.anyio
async def test_invalid_source_with_existing_prompts_is_stale_and_cannot_compile(tmp_project):
    _seed_source(tmp_project)
    compiled = await ensure_prompts(EnsurePromptsRequest(chapter=1, project=tmp_project))
    assert compiled["ok"] is True
    prompt_path = compiled["prompt_file"]
    before = open(prompt_path, encoding="utf-8").read()

    data = load_storyboard(tmp_project, 1)
    segment = data["segments"][0]
    segment["duration_sec"] = 16
    for shot, duration in zip(segment["shots"], (5.0, 5.0, 6.0)):
        shot["dur_sec"] = duration
    # 直接写 JSON 模拟存量坏真源；save_storyboard 的新门禁必须拒绝产生这种文件。
    with open(storyboard_path(tmp_project, 1), "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)

    status = await get_prompts_status(chapter=1, project=tmp_project)
    item = status["chapters"][0]
    assert item["status"] == "stale" and item["prompts_status"] == "stale"
    assert item["duration_errors"] and os.path.isfile(prompt_path)

    preflight = await preflight_prompts(PreflightPromptsRequest(chapter=1, project=tmp_project))
    assert preflight["passed"] is False and preflight["can_compile"] is True
    assert "分镜真源未通过业务门禁" in preflight["prompts_note"]

    failed = await ensure_prompts(EnsurePromptsRequest(chapter=1, project=tmp_project, force=True))
    assert failed["ok"] is False and failed["reason"] == "compile_failed"
    assert "尾段 4~15 秒" in failed["error"]
    assert open(prompt_path, encoding="utf-8").read() == before
    assert load_storyboard(tmp_project, 1)["segments"][0]["duration_sec"] == 16
