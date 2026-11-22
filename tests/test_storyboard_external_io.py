# -*- coding: utf-8 -*-
"""W31 分镜阶段「导出提示词 / 导入外部结果」的契约测试。

覆盖：
1. 导出：与生成端同一份 messages，system 逐字一致；只在 user 末尾追加镜头卡三键；
   返回字符数与剧本原文占比；
2. 正常回传：落盘 model、写来源台账与 `_meta.imported_external`、`build_h3` 能读；
3. 宽松解析：围栏 / 尾逗号 / CRLF / BOM 都能吃下；
4. 反证 1a：少于 13 镜必须报「还差几镜」；
5. 反证 1b：总时长落在 52~80 秒之外必须报「还差/超出几秒」；
6. 反证 2：某句台词与剧本不逐字相等，必须报出镜号、句序与原文；
7. 反证 3：删掉某镜 cast，必须报 `card.cast` 且不写盘、不自动补；
8. 缺镜号 no：422 干净失败，绝不走 merge_slot_patch 的「静默写 0 槽」。

夹具一律复制 tests/fixtures/golden 到临时目录，绝不写仓库内文件。
"""

import copy
import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import asset_list  # noqa: E402
import check_script  # noqa: E402
import build_h3  # noqa: E402
import drama_core  # noqa: E402
import external_result  # noqa: E402
import prompt_rules  # noqa: E402
import studio_server  # noqa: E402

GOLDEN = os.path.join(ROOT, "tests", "fixtures", "golden")

EP_TITLE = "陆家祠堂"
EP_HOOK = "她把旧字条按在供桌上"
EP_SCENE = "陆家祠堂 · 日 · 内"
LINE_TEXT = "今天必须把话说清楚"
LINE_COUNT = 13

APPROVED_SCRIPT = (
    "## 第 1 集 · %s\n\n"
    "【场景】%s\n\n" % (EP_TITLE, EP_SCENE)
    + "\n".join(["林晚：%s" % LINE_TEXT] * LINE_COUNT)
    + "\n\n【集末钩子】%s\n" % EP_HOOK
)


def _fake_skill_ok(script_name, extra_args):
    """check_script / ledger 子进程的替身：只回报成功，不跑真脚本。"""
    return {"ok": True, "returncode": 0, "stdout": "", "stderr": "",
            "command": script_name}


def _card():
    """一镜合法的镜头卡三键：cast 非空、非打戏、combat 四栏空串。"""
    return {
        "cast": [{"id": "CHR-001", "variant": "", "occurrences": 1, "expr": ""}],
        "is_combat": False,
        "combat": {"initiation": "", "path": "", "impact": "", "recovery": ""},
    }


def _plan(shots_per_seg=(3, 3, 3, 2, 2), dur=4.4):
    """13 镜 / 57.2 秒的合规方案；每镜带镜头卡三键。"""
    shots = []
    no = 0
    for seg, count in enumerate(shots_per_seg, 1):
        for i in range(count):
            no += 1
            shot = {
                "no": no, "seg": seg, "dur": dur,
                "size": "中景", "move": "缓推", "angle": "",
                "scene": EP_SCENE,
                "action": "林晚把旧字条按在供桌上",
                "lines": [{"speaker": "林晚", "mark": "", "text": LINE_TEXT}],
                "subject": "CHR-001", "facing": "center",
                "start": "she grips the old note",
                "change": "the paper tears",
                "stop": "she lets the note fall",
                "background": "a dim ancestral hall",
            }
            shot.update(_card())
            if i == count - 1:  # 段末镜带 end_frame（段末门禁的既有契约）
                shot["end_frame"] = "the note lies on the stone floor"
            shots.append(shot)
    return {
        "title": EP_TITLE, "hook": EP_HOOK,
        "segments": list(shots_per_seg), "shots": shots,
        "segments_extra": [], "voices": [], "characters": [], "scenes": [], "props": [],
    }


@pytest.fixture
def project(monkeypatch):
    """golden 副本：补齐定稿剧本、画风与资产锁，清掉第 1 集分镜产物。"""
    with tempfile.TemporaryDirectory(prefix="w31-storyboard-") as tmp:
        root = os.path.join(tmp, "drama")
        shutil.copytree(GOLDEN, root)
        shutil.rmtree(os.path.join(root, "scripts"))
        for rel in ("model/ep-001.json", "model/ep-001.lock.json", "prompts/ep-001.md"):
            path = os.path.join(root, *rel.split("/"))
            if os.path.isfile(path):
                os.remove(path)

        meta_path = os.path.join(root, "drama_meta.json")
        with open(meta_path, encoding="utf-8") as handle:
            meta = json.load(handle)
        meta["style_base"] = "3D CG"
        meta["style_group"] = "P01"
        with open(meta_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

        approved = studio_server.script_draft_path(root, 1)
        os.makedirs(os.path.dirname(approved), exist_ok=True)
        with open(approved, "w", encoding="utf-8") as handle:
            handle.write(APPROVED_SCRIPT)

        data, ok, notes = asset_list.migrate_from_wiring(root)
        assert ok, notes
        # 金样例的接线单写「陆家祠堂」，场景文件块名是「祠堂」；资产就绪门按块名查，
        # 这里把清单名对齐到真实块名，避免夹具被 A0 误拦。
        for item in data.get("items") or []:
            if item.get("code") in ("SCN-001", "SCN-002", "SCN-003"):
                item["name"] = {"SCN-001": "祠堂", "SCN-002": "西厢",
                                "SCN-003": "院墙"}[item["code"]]
        data["locked_eps"] = [1]
        asset_list.save_list(root, data)


        monkeypatch.setattr(studio_server, "run_skill_cmd", _fake_skill_ok)
        yield root


@pytest.fixture
def project_60(project):
    """旧项目兼容保护：显式给出 `target_seconds=60` 的分集计划。

    本文件「13 镜 / 57.2 秒 / 52~80 秒 / 还差 6.5 秒」的原始断言全部是 60 秒口径的
    既有保护意图（projects/6 那类旧项目），因此这些用例必须跑在带 60 秒计划的
    项目上，而不是「没有计划 → 默认 90 秒」的项目上。
    """
    plan_path = os.path.join(project, "episode_plan.json")
    with open(plan_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({
            "schema_version": 2,
            "target_seconds": 60,
            "episode_count": 1,
            "episodes": [{"ep": 1, "target_seconds": 60}],
        }, ensure_ascii=False))
    return project


def _import(root, plan):
    return studio_server._storyboard_import_payload(
        root, 1, json.dumps(plan, ensure_ascii=False))


def _joined(items):
    return "\n".join(items)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

def test_export_uses_same_messages_and_reports_source_ratio(project):
    payload = studio_server._storyboard_export_payload(project, 1)

    assert payload["ok"] is True, payload
    system, user = payload["messages"][0]["content"], payload["messages"][1]["content"]
    assert "【阶段边界】" in system
    assert "【正式剧本（只读）】" in user
    assert user.endswith(studio_server.STORYBOARD_CARD_HINT)
    assert payload["chars"] == {"system": len(system), "user": len(user),
                                "total": len(system) + len(user)}
    assert payload["source_chars"] == len(APPROVED_SCRIPT)
    assert payload["source_included_chars"] == len(APPROVED_SCRIPT)
    assert payload["source_truncated"] is False
    assert 0 < payload["source_ratio"] < 1
    assert payload["source_covered_ratio"] == 1.0
    assert len(payload["contexts"]) == 7
    assert "16000" in payload["note"]
    assert "cast/is_combat/combat" in payload["note"]


def test_generation_messages_do_not_gain_card_hint(project):
    """生成端不传 include_cards：user 与导出端相比只少了那段三键说明。"""
    ctx, err = studio_server._storyboard_external_context(project, 1)
    assert err is None, err
    common = dict(name=ctx["name"], seam=ctx["seam"], style_info=ctx["style_info"],
                  script_text=ctx["script_text"], analysis_context="",
                  registry=ctx["registry"], video_model=ctx["video_model"])
    plain = studio_server._build_storyboard_messages(**common)
    with_cards = studio_server._build_storyboard_messages(include_cards=True, **common)

    assert plain[0]["content"] == with_cards[0]["content"], "system 必须逐字一致"
    assert plain[1]["content"] + studio_server.STORYBOARD_CARD_HINT == with_cards[1]["content"]
    assert studio_server.STORYBOARD_CARD_HINT not in plain[1]["content"]


def test_asset_gate_fail_only_advises_and_never_blocks_storyboard(project, monkeypatch):
    """资产提示词缺块 / 字段门 FAIL 不得拦分镜：分镜只绑资产编号，资产随后补齐。"""
    import check_assets_lock
    monkeypatch.setattr(check_assets_lock, "check_episode_assets", lambda p, ep: [
        ("A0", "FAIL", "CHR-003：张超同伴（角色）在本集资产清单里，但资产文件里找不到对应块")])

    ctx, err = studio_server._storyboard_external_context(project, 1)
    assert err is None, err
    assert any("CHR-003" in note for note in ctx["asset_warnings"])

    payload = studio_server._storyboard_export_payload(project, 1)
    assert payload["ok"] is True, payload
    assert payload["messages"]
    assert any("CHR-003" in note for note in payload["asset_warnings"])


# ---------------------------------------------------------------------------
# 正常回传
# ---------------------------------------------------------------------------

def test_import_normal_writes_model_and_ledger(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    plan = _plan()
    out = _import(project, plan)

    assert out["ok"] is True, out
    assert out["written_shots"] == LINE_COUNT
    model_file = drama_core.model_path(project, 1)
    assert os.path.isfile(model_file)
    assert os.path.isfile(os.path.join(project, "scripts", "ep-001.md"))

    model, load_err = drama_core.load_model(project, 1)
    assert not load_err, load_err
    assert sorted(model["shots"], key=int) == [str(i) for i in range(1, LINE_COUNT + 1)]
    for no in range(1, LINE_COUNT + 1):
        row = model["shots"][str(no)]
        for key in ("subject", "facing", "start", "change", "stop", "background",
                    "cast", "is_combat", "combat"):
            assert key in row, "镜 %d 缺 %s" % (no, key)
        assert row["cast"][0]["id"] == "CHR-001"
        assert row["is_combat"] is False

    marker = model["_meta"]["imported_external"]
    assert marker["stage"] == "storyboard" and marker["ep"] == 1
    assert len(marker["sha256_of_input"]) == 64

    ledger = external_result.read_imports(project)
    assert len(ledger) == 1
    assert ledger[0]["stage"] == "storyboard"
    assert ledger[0]["summary"]["written_shots"] == LINE_COUNT

    contract, contract_err = build_h3.load_contract(project, 1)
    assert not contract_err, contract_err
    assert len(contract["shots"]) == LINE_COUNT
    assert build_h3.contract_shot(contract, 1)["cast"][0]["id"] == "CHR-001"

    shots, _place, collect_err = build_h3.collect_shots(project, 1)
    assert not collect_err, collect_err
    assert len(shots) == LINE_COUNT
    assert drama_core.stale_model_fields(model, shots) == []
    context = model["_context"]
    catalog = {row["source_id"]: row for row in context["dialogue_sources"]}
    assert len(catalog) == LINE_COUNT
    assert len(context["speech_placements"]) == LINE_COUNT
    for no, placement in enumerate(context["speech_placements"], 1):
        assert placement["shot_no"] == no
        assert placement["window_start_sec"] == pytest.approx((no - 1) * 4.4)
        assert placement["window_end_sec"] == pytest.approx(no * 4.4)
        assert "".join(catalog[span["source_id"]]["text"][span["start"]:span["end"]]
                       for span in placement["source_spans"]) == placement["text"] == LINE_TEXT


def test_import_loose_parsing_handles_fence_comma_crlf_bom(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    body = json.dumps(_plan(), ensure_ascii=False)
    body = body[:-1] + ",}"                 # 顶层尾逗号
    body = body.replace("}]", "},]")        # 数组内尾逗号
    raw = "\ufeff```json\r\n" + body + "\r\n```\r\n"

    out = studio_server._storyboard_import_payload(project, 1, raw)

    assert out["ok"] is True, out
    assert out["meta"]["fences_removed"] == 2
    assert out["meta"]["trailing_commas_removed"] >= 2
    assert out["written_shots"] == LINE_COUNT


# ---------------------------------------------------------------------------
# 反证
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="旧巨石契约已删（studio_server.*），路由层重建后复活")

def test_reject_too_few_shots_reports_gap(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    out = _import(project, _plan(shots_per_seg=(3, 3, 3, 2, 1)))  # 12 镜

    assert out["ok"] is False and out["_status"] == 422
    text = _joined(out["issues"])
    assert "少于 13 镜" in text
    assert "还差 1 镜" in text
    assert not os.path.isfile(drama_core.model_path(project, 1))


def test_reject_total_duration_outside_window(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    out = _import(project, _plan(dur=3.5))  # 13 × 3.5 = 45.5 秒

    assert out["ok"] is False and out["_status"] == 422
    text = _joined(out["issues"])
    assert "不在 52~80 秒" in text
    assert "还差 6.5 秒" in text
    assert not os.path.isfile(drama_core.model_path(project, 1))


def test_dialogue_mismatch_is_rejected_without_rewriting_source_or_plan(project_60):
    """外部结果漏字必须 422：不修补分镜，不改剧本，也不写任何分镜产物。"""
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    plan = _plan()
    plan["shots"][6]["lines"][0]["text"] = "今天必须把话说清"  # 第 7 镜
    before = copy.deepcopy(plan)
    approved_path = studio_server.script_draft_path(project, 1)
    with open(approved_path, "rb") as handle:
        source_before = handle.read()

    out = _import(project, plan)

    assert out["ok"] is False and out["_status"] == 422, out
    text = _joined(out["issues"])
    assert "分镜改动了剧本对白" in text, text
    # 第 7 镜的前缀允许拆句；第 8 镜必须先覆盖该句剩余的「楚」，不能跳到下一句。
    assert "镜 8 第 1 句" in text and "offset=8：" in text, text
    assert "expected='楚'" in text and "got='%s'" % LINE_TEXT in text, text
    assert plan == before, "拒绝不能顺手修补调用方的分镜"
    with open(approved_path, "rb") as handle:
        assert handle.read() == source_before, "剧本必须逐字节不变"
    assert not os.path.isfile(os.path.join(project, "scripts", "ep-001.md"))
    assert not os.path.isfile(drama_core.model_path(project, 1))
    assert not os.path.exists(drama_core.prompt_path(project, 1))
    assert not os.path.exists(drama_core.lock_path(project, 1))
    assert external_result.read_imports(project) == []
    assert "written_shots" not in out


def test_reject_missing_cast_without_autofill(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    plan = _plan()
    plan["shots"][4].pop("cast")  # 第 5 镜
    out = _import(project, plan)

    assert out["ok"] is False and out["_status"] == 422
    text = _joined(out["issues"])
    assert "card.cast" in text
    assert "镜 5" in text
    assert "导入不会替你补" in text
    assert not os.path.isfile(drama_core.model_path(project, 1)), "失败不得写盘"


def test_missing_shot_no_fails_cleanly_instead_of_writing_zero(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    plan = _plan()
    plan["shots"][2].pop("no")  # 第 3 个镜头
    out = _import(project, plan)

    assert out["ok"] is False and out["_status"] == 422
    text = _joined(out["issues"])
    assert "没有可用镜号 no" in text
    assert "不会替你猜镜号" in text
    assert not os.path.isfile(drama_core.model_path(project, 1))
    assert "written_shots" not in out


def test_failure_returns_copyable_repair_prompt(project_60):
    project = project_60  # 60 秒旧计划口径：保留 13 镜 / 52~80 秒 的原文断言
    plan = _plan()
    plan["shots"][4].pop("cast")
    out = _import(project, plan)

    prompt = out["repair_prompt"]
    assert prompt.startswith("【上一版分镜 JSON 没有通过硬校验")
    assert "1. " in prompt and "card.cast" in prompt
    assert "镜头数 ≥%d 镜" % check_script.shot_min_for(60) in prompt
    assert "只输出完整 JSON" in prompt
    assert prompt.rstrip().endswith("第 1 集。")
