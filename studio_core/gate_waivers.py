#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gate_waivers.py — 门禁的**规则码**与**带理由豁免**（单一真源）

为什么需要它
------------
旧流程里 docs/production-rules.md 写着「绝对不许修改 WARN」，模型靠这条指令把结构性缺陷一起吞掉：
编译锁过期、场景没绑、台词没出处都在 WARN 里，全绿交付却带病。空口「无视」既没有
记录，也没人知道是谁决定的。

这里给的是**唯一合法的越门通道**：
  · 每条判据有一个稳定规则码（`gate.类别`，与 gate_engine 的诊断码同一套）
  · `ledger.py waive --code h3.stale --chapter 3 --reason "…"` 把决定写进台账
  · 门禁读到匹配的豁免，把该条降为 WAIVED：**仍然打印、仍然点名，但不再阻塞交付**
  · 没有理由的豁免拒收；豁免不过期就一直在，`unwaive` 撤销

豁免是「记下谁拍板」，不是「让门闭嘴」。批量无视（`--ignore-warnings` 那种）这里没有。
"""
import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 顺序 = 优先级：越具体的键越靠前。「镜」这种单字键放最后，否则「画风锁的镜头参数」
# 这类消息全被抓成 .shot，豁免码写得再对也命不中。
_CATEGORIES = (
    ("编译锁", "lock"), ("接线", "wiring"), ("画风", "style"), ("素材", "asset"),
    ("人物表", "cast"), ("出处", "evidence"), ("原文", "evidence"), ("basis", "evidence"),
    ("时间码", "timecode"), ("切点", "timecode"), ("景别", "shot_size"),
    ("台词", "dialogue"), ("发声", "voice"), ("字数", "length"), ("场景", "scene"),
    ("钩子", "hook"), ("动作", "action"), ("语气", "tone"),
    ("锚", "anchor"), ("槽", "slot"), ("Image", "image"), ("Subject", "subject"),
    ("时长", "duration"), ("秒", "duration"), ("清单", "manifest"), ("交付", "delivery"),
    ("镜", "shot"),
)

CH_RE = re.compile(r"(?:第\s*(\d+)\s*章|ch-(\d{1,4}))")


def code_for(gate, msg):
    """`gate.类别`——与 gate_engine.diag 的 code 同一套，台账里写哪个都能对上。"""
    # 平台规格有自己的主表规则 id；消息前缀固定为「平台规格：」
    if gate == "delivery" and "平台规格：" in (msg or ""):
        return "platform.spec"
    for key, cat in _CATEGORIES:
        if key in msg:
            return "%s.%s" % (gate, cat)
    return "%s.general" % gate


def chapter_of(msg):
    m = CH_RE.search(msg or "")
    if not m:
        return None
    return int(m.group(1) or m.group(2))


def load(project):
    """→ 台账里的豁免列表（读不出来就返回 []，由调用方按「没有豁免」处理）。

    台账本身坏了不是豁免的理由：那种情况由各自的台账门点名，这里静默当作无豁免，
    免得「读失败」被当成「全放行」。
    """
    path = os.path.join(project, "ledger.json")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    rows = data.get("overrides") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict) and r.get("code")] if isinstance(rows, list) else []


def _hits(row, code, chapter, rule_id=""):
    """code 或 rule_id 任一命中即算（老豁免不失效；新豁免可只写 rule_id）。"""
    code_hit = str(row.get("code") or "") == str(code or "") and code
    rid_hit = bool(rule_id) and str(row.get("rule_id") or "") == str(rule_id)
    if not (code_hit or rid_hit):
        return False
    # scope 键新写 chapter；老台账的 episode 键继续认，旧豁免不作废
    scope = row.get("chapter")
    if scope is None:
        scope = row.get("episode")
    if scope is None:                       # 全章豁免
        return True
    try:
        return int(scope) == chapter        # chapter=None 时只对全章豁免生效
    except (TypeError, ValueError):
        return False


def match(rows, code, chapter=None, rule_id="", project=None):
    """→ 命中的豁免条目（含 reason），没过期/没命中返回 None。

    过期判定（D4）：row.scope_hash 存在且当前依赖文件哈希不同 → 该豁免不再生效，
    返回 None，由调用方把原级别恢复并标注「重新确认」。旧豁免无 scope_hash 视为
    legacy，仍然生效（UI 另提示建议刷新）。
    """
    for row in rows:
        if not _hits(row, code, chapter, rule_id):
            continue
        scope = row.get("scope_hash")
        if scope and project:
            try:
                from studio_core import rule_registry
                from studio_core import source_manifest
                rid = row.get("rule_id") or rule_registry.rule_id_for_code(
                    str(row.get("code") or ""), "")
                dep = rule_registry.depends_on(rid)
                if dep and source_manifest.scope_hash(project, chapter, dep) != scope:
                    continue
            except Exception:
                # 读不到源清单时不能把「过期」当成通过；保守按原级别处理。
                continue
        return row
    return None


def expired_match(rows, code, chapter=None, rule_id="", project=None):
    """→ 命中但 scope_hash 已变的条目（用于恢复原级别并计数）。"""
    for row in rows:
        if not _hits(row, code, chapter, rule_id):
            continue
        scope = row.get("scope_hash")
        if not scope or not project:
            continue
        try:
            from studio_core import rule_registry
            from studio_core import source_manifest
            rid = row.get("rule_id") or rule_registry.rule_id_for_code(str(row.get("code") or ""), "")
            dep = rule_registry.depends_on(rid)
            if dep and source_manifest.scope_hash(project, chapter, dep) != scope:
                return row
        except Exception:
            continue
    return None


# 哪一档允许带豁免：INFO 是提示不算缺陷，WAIVED 本身已是豁免态，都不必再豁免。
WAIVABLE = ("FAIL", "WARN")


def apply(project, gate, issues):
    """把命中豁免的 (level, msg) 降为 ("WAIVED", msg + 理由)；其余原样返回。

    WARN 也能豁免（原先只认 FAIL，于是 83 条 WARN 只能一行行手抄进交付说明）。
    但这不等于多了一档「无视」：豁免 = 拍板 + 写理由 + 留痕，降来的 WAIVED
    **仍然打印、仍然计数**，只是不必再逐条誊写。 exempt 粒度是 code，而实测一个
    `delivery.style` 可能聚着 40 条同类——所以 CLI 侧必须报出影响范围，见 cmd_waive。
    """
    rows = load(project)
    if not rows:
        return list(issues)
    out = []
    for level, msg in issues:
        if level in WAIVABLE:
            hit = match(rows, code_for(gate, msg), chapter_of(msg), project=project)
            if hit:
                out.append(("WAIVED", annotate(msg, hit)))
                continue
            old = expired_match(rows, code_for(gate, msg), chapter_of(msg), project=project)
            if old:
                out.append((level, annotate_expired(msg, old)))
                continue
        out.append((level, msg))
    return out


def tag(row):
    reason = str((row or {}).get("reason") or "").strip() or "（台账里没写理由）"
    return "〔已豁免 %s：%s〕" % ((row or {}).get("code", "?"), reason)


def annotate(msg, row):
    return "%s%s" % (msg, tag(row))


def annotate_expired(msg, row):
    reason = str((row or {}).get("reason") or "").strip() or "（台账里没写理由）"
    rid = (row or {}).get("rule_id") or (row or {}).get("code", "?")
    return "%s〔豁免已过期：%s 的依赖文件已改，原理由「%s」需重新确认〕" % (msg, rid, reason)


def count(issues):
    """→ (FAIL, WARN, WAIVED)；WAIVED 不参与退出码。"""
    return (sum(1 for lv, _ in issues if lv == "FAIL"),
            sum(1 for lv, _ in issues if lv == "WARN"),
            sum(1 for lv, _ in issues if lv == "WAIVED"))


# ───────────────────────────────── 自检 ─────────────────────────────────

def selftest():
    import tempfile

    d = tempfile.mkdtemp()
    assert code_for("h3", "编译锁：产物被改过") == "h3.lock", code_for("h3", "编译锁：产物被改过")
    assert code_for("script", "字数 980，超过软上限") == "script.length"
    assert code_for("delivery", "04-素材接线单.md 图号没登记") == "delivery.wiring"
    assert chapter_of("第 12 章编译锁") == 12 and chapter_of("ch-003.md 缺台词") == 3
    assert chapter_of("没有章号的一行") is None

    # 没有 ledger.json = 没有豁免，也不许报错
    assert load(d) == []
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        f.write("{ 坏 json")
    assert load(d) == [], "坏台账要当成无豁免，不能当成全放行"

    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"overrides": [{"code": "h3.lock", "chapter": 3, "reason": "本章手改过一镜，重编译会覆盖"}]},
                  f, ensure_ascii=False)
    bad = [("FAIL", "第 3 章编译锁：产物被改过"), ("FAIL", "第 4 章编译锁：产物被改过"),
           ("WARN", "别的警告")]
    got = apply(d, "h3", bad)
    assert got[0][0] == "WAIVED" and "本章手改过一镜" in got[0][1], got
    assert got[1][0] == "FAIL", f"豁免只覆盖登记过的章：{got}"
    assert got[2][0] == "WARN", f"该条不匹配码，不该被动：{got}"
    assert count(got) == (1, 1, 1), count(got)

    # 老台账 episode 键兼容：旧豁免不作废
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"overrides": [{"code": "h3.lock", "episode": 3, "reason": "旧台账豁免"}]},
                  f, ensure_ascii=False)
    got = apply(d, "h3", [("FAIL", "第 3 章编译锁：产物被改过")])
    assert got[0][0] == "WAIVED", got

    # 全章豁免（chapter=null）覆盖任意章
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"overrides": [{"code": "script.length", "chapter": None, "reason": "长场面刻意超"}]}, f,
                  ensure_ascii=False)
    got = apply(d, "script", [("FAIL", "字数 980，超过软上限 900")])
    assert got[0][0] == "WAIVED", got

    # WARN 同样可豁免：原先只降 FAIL，于是几十条 WARN 只能一行行手抄进交付说明。
    # 豁免 ≠ 无视：理由由 ledger.py 的 waive 强制写，降级后仍打印、仍计数（count 里单列 WAIVED）。
    got = apply(d, "script", [("WARN", "字数 980，超过软上限 900")])
    assert got[0][0] == "WAIVED", f"WARN 命中豁免码也应降级：{got}"
    assert count(got) == (0, 0, 1), f"降级后 WARN 计数要让位给 WAIVED：{count(got)}"
    got = apply(d, "script", [("WARN", "别的建议，码对不上")])
    assert got[0][0] == "WARN", f"码对不上的 WARN 不该被动：{got}"
    got = apply(d, "script", [("INFO", "提示信息"), ("WAIVED", "已豁免的一条")])
    assert [lv for lv, _ in got] == ["INFO", "WAIVED"], f"提示态与豁免态不该再被豁免：{got}"

    # 没有 overrides 键 / 空 → 原样返回
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"chapters_done": [1]}, f)
    assert apply(d, "script", [("FAIL", "字数 980")]) == [("FAIL", "字数 980")]
    print("✓ self-test 通过（规则码单源 / 坏台账当无豁免 / 章级与全章豁免 / "
          "FAIL 与 WARN 都可降且 INFO·已豁免态不动 / 空表原样）")
    return 0


def main():
    if "--self-test" in sys.argv:
        return selftest()
    print(__doc__)
    return 0
