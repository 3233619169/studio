"""规则主表 / 编译器 / lint 的一致性测试。

这组测试守的是「唯一真源」：生成物必须能从 TOML 确定性重建，lint 必须零问题，
blocker 数量必须锁死 7 条（新增一条就得改这里，逼着人想清楚）。
"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from studio_core import compile_studio_rules as compiler  # noqa: E402
from studio_core import rule_registry  # noqa: E402
import studio_rules_lint as lint  # noqa: E402


def test_catalog_is_deterministic():
    payload1, _ = compiler.build(compiler.load_source())
    payload2, _ = compiler.build(compiler.load_source())
    assert payload1 == payload2
    body = json.loads(payload1)
    assert body["catalog_sha"].startswith("sha256:")
    assert len(body["gate_rules"]) >= 7


def test_generated_file_is_current():
    ok, msg = compiler.compile_file(check=True)
    assert ok, msg


def test_lint_is_clean():
    problems, stats = lint.lint(_ROOT)
    assert problems == []
    assert stats["blockers"] == 7


def test_registry_sha_matches_generated():
    body = json.loads(open(os.path.join(_ROOT, "references", "_studio_rules.generated.json"),
                           encoding="utf-8").read())
    assert rule_registry.catalog_sha() == body["catalog_sha"]


def test_every_blocker_has_dependency_and_why():
    for rid, rule in rule_registry.blockers().items():
        assert rule["depends_on"], "%s 缺 depends_on" % rid
        assert rule["why"], "%s 缺 why" % rid
        assert rule["namespace"], "%s 缺 namespace" % rid


def test_fragment_catalog_is_locked():
    frags = rule_registry.fragments()
    assert len(frags) == 12
    ids = {f["id"] for f in frags}
    assert ids == {
        "script.format", "chapter.hook", "dialogue.speed", "scene.intent",
        "blocking.group", "props.single_instance", "action.beat", "emotion.shots",
        "vo.weaving", "dialogue.prescription", "asset.prompt.spec", "style.lock.sentence",
    }
    targets = {f["target"] for f in frags}
    assert targets == {"script_draft", "storyboard_card_director", "repair", "asset_prompt"}
    for f in frags:
        assert f["doc"] and f["section"] and f["text"]
        assert f["source_sha"].startswith("sha256:")
        assert f["trigger"] in ("always", "combat", "group", "prop_chain", "vo",
                                "dialogue_heavy", "emotion", "dialogue_flags")


def test_unknown_rule_is_advisory():
    enriched = rule_registry.enrich({"gate": "script", "level": "WARN", "code": "",
                                     "message": "一条没人登记过的消息"})
    assert enriched["rule_id"] == ""
    assert enriched["severity"] == "advisory"
    assert enriched["namespace"] == "script"
