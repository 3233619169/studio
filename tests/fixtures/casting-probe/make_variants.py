# -*- coding: utf-8 -*-
"""重出选角探针的四个单变量变体（从同一条身份记录派生，不手抄）。

    python tests/fixtures/casting-probe/make_variants.py

为什么放在 tests/ 而不是 scripts/：这是建标用的夹具生成器，不进流水线，
也不需要 `--self-test`（`scripts/` 那份口径由 release.py 的 glob 决定）。

四个变体各自只动一处，跑完对着 `references/casting-evidence.md` 打分：

  V1 中文卡        —— 「用中文才像国内的」这句话的可证版本（语言变量）
  V2 英文·无 L2    —— 摘掉种族锚 + 兜底句（旧链路复现，预期偏欧美）
  V3 英文·现链路   —— `cast_lock.py --emit` 的英文块逐字（预期东亚簇稳住）
  V4 英文·现链路+L4 —— V3 后面追加逐器官 10 项（旧「外观 10 项」写法，测器官词会不会把脸往西方照片簇带）

打分记录见 `references/casting-evidence.md`。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import cast_lock  # noqa: E402

PROBE = HERE
OUT = os.path.join(PROBE, "variants")

# 旧「外观 10 项」的英文长相（金样例 3.6.0 之前的锁文本，逐器官罗列那一套）
ORGAN_TAIL = ("oval face with a defined jawline, thin brows, almond eyes with slightly "
              "downturned outer corners, deep black irises, straight nose, thin pale lips, "
              "close-set ears, cool pale matte skin")


def mother_block(text):
    """只取「### 母图提示词」那一段——探针要的是单人脸，四格板第 2-4 格是素模/剪影，没法判族裔簇。"""
    i = text.find("### 母图提示词")
    if i < 0:
        raise AssertionError("emit 出来的块里没有「### 母图提示词」小节")
    return text[i:]


def en_block(text):
    m = re.search(r"【英文 · Gemini】\n(.*?)\n```", mother_block(text), re.S)
    if not m:
        raise AssertionError("母图小节里没有【英文 · Gemini】块")
    return m.group(1).strip()


def zh_block(text):
    m = re.search(r"【中文 · 豆包】\n(.*?)\n\n【英文 · Gemini】", mother_block(text), re.S)
    if not m:
        raise AssertionError("母图小节里没有【中文 · 豆包】块")
    return m.group(1).strip()


def variants(rec, code):
    style_en, style_zh = _style()
    text = cast_lock.render_char(rec, code=code, style_en=style_en, style_zh=style_zh)
    v3 = en_block(text)
    _zh, cluster_en = cast_lock.cluster_words(rec.get("cluster_code"))
    v2 = re.sub(r";\s*keep this face explicitly.*$", "", v3)
    v2 = v2.replace(cluster_en + ", ", "", 1)
    if cluster_en in v2 or "keep this face" in v2:
        raise AssertionError("V2 没把种族锚/兜底句摘干净——单变量前提破了")
    if v2 == v3:
        raise AssertionError("V2 与 V3 一字不差——这条变体是空的")
    v4 = v3.rstrip(".") + "; " + ORGAN_TAIL + "."
    return [("V1 中文卡（语言变量）", "与 V3 同一批槽位，只是走中文渠道：验证「中文比英文像国内」这句话。",
             zh_block(text)),
            ("V2 英文·无 L2（旧链路复现）", "变量＝摘掉种族锚短语 + 摘掉 `keep this face explicitly…` 兜底句，其余逐字同 V3。", v2),
            ("V3 英文·现链路（判据通过的当前产物）", "变量＝无：这条就是 `cast_lock.py --emit` 的英文块逐字，是对照基准。", v3),
            ("V4 英文·现链路 + L4 逐器官（测器官词）", "变量＝在 V3 句尾追加逐项器官描述（旧「外观 10 项」的英文长相），看脸会不会被器官词带回西方照片簇。", v4)]


def _style():
    """→ (英文资产句, 中文资产句)。走渲染器同一条取句路径，不在这里手抄一遍。

    探针要测的是「只换语言」，所以 03 里必须两段都在：V1 拿中文段、V3 拿英文段，
    两段逐分句对齐，除语言外参数一致。少一段就说明对照组不成立，直接停。
    """
    _card, en, zh = cast_lock.style_card(PROBE)
    if not en or not zh:
        raise AssertionError("探针的 03-画风锁.md 的「资产图画风句」小节要写两段（纯英文一段 + 含汉字一段）")
    if cast_lock.CJK_RE.search(en):
        raise AssertionError("被判为英文的资产句里有汉字——两段的位置或写法串了")
    if not cast_lock.CJK_RE.search(zh):
        raise AssertionError("被判为中文的资产句没有汉字——V1 这条语言变量是空的")
    return en, zh


def main():
    recs, errs = cast_lock.load(PROBE)
    if errs:
        raise SystemExit("探针台账读不出记录：" + errs[0][1])
    if not os.path.isdir(OUT):
        os.makedirs(OUT)
    for rec in recs:
        pin = re.sub(r"[^A-Za-z]", "", rec.get("pinyin") or rec["name"])
        path = os.path.join(OUT, "%s-%s.md" % (rec["code"], pin))
        parts = ["# %s %s（%s）——选角探针四变体" % (rec["code"], rec["name"], rec.get("pinyin")),
                 "",
                 "> 由 `python tests/fixtures/casting-probe/make_variants.py` 从探针台账重出；"
                 "四条 prompt 各自只动一处，改动写在每个小节的「变量」行里。",
                 "> 打分与记录：`references/casting-evidence.md`。投喂时每次只发一条，"
                 "同一身份四个变体用同一天、同一渠道、同一画幅（3:4 竖 · 1536×2048 · 纯白）。"]
        for title, note, body in variants(rec, rec["code"]):
            parts += ["", "## " + title, "", "变量：" + note, "", "```text", body, "```"]
        io.open(path, "w", encoding="utf-8", newline="\n").write("\n".join(parts) + "\n")
        print("✓", os.path.relpath(path, PROBE).replace("\\", "/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
