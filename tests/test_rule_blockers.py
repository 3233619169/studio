"""blocker 白名单的 fixture：每条 blocker 必须在真实消息串上命中，且不得误伤 WARN。

规则册里的 severity 是唯一的阻断依据，所以这里不用「差不多」的断言——消息串
直接抄自 check_delivery / gate_engine 的判据点，改判据时这里会一起红。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio_core import rule_registry  # noqa: E402


def _hit(gate, level, message, code=""):
    return rule_registry.classify(gate, level, code, message)


def test_rule_script_missing_chapter():
    assert _hit("preflight", "FAIL", "第 2 章剧本不存在：scripts/ch-002.md") == "script.missing_chapter"
    assert _hit("script", "FAIL", "剧本文件不存在：scripts/ch-002.md") == "script.missing_chapter"
    assert _hit("delivery", "FAIL", "scripts/ 里找不到第 9 章的剧本") == "script.missing_chapter"
    assert _hit("delivery", "FAIL", "scripts/ 里找不到任何「## 第 N 章」") == "script.missing_chapter"


def test_rule_prompt_missing():
    assert _hit("delivery", "FAIL", "第 1 章没有镜头提示词（缺 prompts/ch-001.md）——只交了剧本") == "prompt.missing"
    assert _hit("delivery", "FAIL", "ch-001.md 里找不到 [Shot 1]，分镜没真正写") == "prompt.missing"
    assert _hit("h3", "FAIL", "第 1 章提示词不存在：prompts/ch-001.md") == "prompt.missing"


def test_rule_dialogue_loss():
    assert _hit("delivery", "FAIL",
                "第 1 章有 2 句剧本台词没进分镜 <d>（漏投/改词/拆句都可能）：甲 / 乙") == "dialogue.loss"


def test_rule_contract_compile_lock():
    assert _hit("h3", "FAIL", "编译锁：prompts/ch-001.md 被手改过", "h3.stale") == "contract.compile_lock"
    assert _hit("delivery", "FAIL", "第 1 章编译锁：产物不是当前源的编译产物", "delivery.lock") == "contract.compile_lock"


def test_rule_contract_wiring_unregistered():
    assert _hit("delivery", "FAIL", "分镜引用了接线单里没登记的图号：SCN-01、CHR-03") == "contract.wiring_unregistered"
    assert _hit("delivery", "FAIL", "造型 LK-000001 缺 video_ready", code="asset.media.ready") == "contract.wiring_unregistered"
    assert _hit("preflight", "FAIL", "段 1 未知 entity_id", code="asset.casting.resolved") == "contract.wiring_unregistered"
    assert _hit("delivery", "FAIL", "父图未 approved", code="asset.lineage.verified") == "contract.wiring_unregistered"
    assert _hit("delivery", "WARN", "M1 缺主图", code="asset.media.ready") == ""


def test_rule_style_lock_missing():
    assert _hit("delivery", "FAIL", "缺 03-画风锁.md——没有画风锚，资产和镜头提示词的参数全是拍脑袋") == "style.lock_missing"
    assert _hit("delivery", "FAIL", "03-画风锁.md 的「影像基底」还是「待定」——用户没点头就不写第一章") == "style.lock_missing"
    assert _hit("delivery", "FAIL", "03-画风锁.md 的资产图画风句还是「待填」——白底图没有画风锚") == "style.lock_missing"


def test_rule_platform_spec():
    assert _hit("delivery", "FAIL", "平台规格：画幅 16:9 与 drama_meta.aspect_ratio 9:16 不符", "platform.spec") == "platform.spec"


def test_warn_never_promoted_to_blocker():
    assert _hit("delivery", "WARN", "03-画风锁.md 的 STYLE 块写了 UE5/Unreal——写参数不写引擎名") == ""
    assert _hit("script", "WARN", "字数 980，超过软上限") == ""
    assert rule_registry.severity_of("") == "advisory"


def test_blocker_count_is_fixed():
    assert len(rule_registry.blockers()) == 7
    assert rule_registry.severity_of("contract.compile_lock") == "blocker"
    assert rule_registry.namespace_of("contract.compile_lock") == "contract"
    assert rule_registry.fix_action_of("contract.compile_lock") == "recompile_chapter"
