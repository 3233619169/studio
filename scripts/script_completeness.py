#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_script_completeness.py 与 script_pipeline.py --self-test 覆盖
"""剧本完整性判定、续写消息与片段合并（纯函数：无 IO、无模型调用、不读全局状态）。

契约：`C-SCRIPT-COMPLETENESS@2` / `C-SCRIPT-CONTINUE@1`（plan §2.2）。

## 为什么判定要分层（2026-11-10 重构）

用户诉求原话：「为什么总出这个问题，找出根本问题哪怕重构，参考 laoli 的 skill」。
实测证据（`projects/6/.studio/script-drafts/ep-001.failed.json`，04:33 那版）：
同一集连续失败三轮，失败原因是「缺 major_beats 第 2 条落点：张超三人现身，以拖欠凝气」，
但稿子里明明写着「张超带**两名同伙**以**拖欠凝气丹**为由强索」。**同一剧情换个措辞
就匹配不上 → 判缺失 → 自动续写 2 轮（模型被迫重写已写好的内容）→ 仍匹配不上 →
整集失败**。同时 `hook` 是观众悬念问句（「这座梦中巨塔究竟是什么？」），要求它
「在最后一场兑现」＝要求问句出现在台词里，天生不可达。场数硬上限 1~3 又和
「7 条 major_beats」的内容量打架，模型写 6 场被打回、压成 3 场、内容挤成一团、
覆盖判定再失败——连锁死循环。

根本问题：我们把「语义问题」（剧情有没有演到、钩子有没有兑现）用「字面关键词
匹配」判死，还挂在硬失败门上。这把尺子本身不可靠，必然反复误判；这与 laoli 的
做法相反——laoli 靠「内容覆盖优先」的提示词 + 人工审核，不做机械判死。

因此本模块把判定分成两层：

- **`blocking`（硬门）**：只放机械可判、且续写/人工能明确修复的项——
  1. 0 场（没有场景）；
  2. 结构必填缺失：计划契约字段缺失、某场没有节拍、对白缺 speaker、speaker 未在
     `characters` 登记、节拍缺 `source_refs` 且无法回指 `source_map`；
  3. 结尾未闭合：最后一个节拍是半句（`_half_sentence_ending`）；
  4. 被长度截断：`_truncated` 为真（provider 注入）。
- **`advisories`（提示）**：只提示、不阻断、不触发续写、不判失败——
  major_beats 逐条落点、`local_payoff` / `exit_state` / `next_episode_first_action`
  落点、hook 兑现、场景数 > 3、单场节拍不足建议下限、动作拍重复与语料单一
  （`asset_action_advisories`，C-ACTION-WIRE@1）。

**宁可放过语义问题交给人工审核，也不要用不可靠的尺子判死整集。**

`policy` 只看 `blocking`：
- `blocking` 为空 → `"ok"`（落正稿）；
- `blocking` 仅含「结尾半句」或「截断」→ `"continue"`（可续写修复）；
- `blocking` 含「结构必填缺失 / 0 场」→ `"fail"`（续写修不了，直接失败）。
绝不允许因为 `blocking` 之外的东西返回 continue/fail。

**刻意不 import `studio_server`**：剧本写入流程（T5）会 import 本模块，而
`studio_server` 又持有 `_draft_text_norm` 等剧本判定实现，两边互相 import 会形成
循环依赖。因此本模块自带 `norm_text`，**口径必须与 `studio_server._draft_text_norm`
一致**（去所有空白 + 全角/半角标点归一），改一处必须同时改另一处，否则「落点
是否覆盖」与「source_map 引文是否可用」会在同一份稿子上给出互相矛盾的结论。
说话人白名单复用 `check_script.VOICE_ONLY`（唯一真源），不另抄一份。

落点口径（与去重口径**故意不同**）：关键词两侧都走 `_probe_norm`（在 `norm_text`
基础上再去掉所有标点与符号），因为真实草稿会在短语中间插逗号/顿号/省略号；而
`merge_parts` 的去重仍严格用 `norm_text`，避免把不同节拍误判为重复。两者用途不同，
不得合并。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, Iterable, List, Optional

import check_script
import episode_plan
import prompt_rules
import script_pipeline

try:  # 动作检测只产出提示，缺模块不应让剧本判定整体 import 失败
    import action_repeat
except ImportError:  # pragma: no cover - 依赖缺失时降级为空提示
    action_repeat = None

# 续写最多轮数：提供方定义（唯一真源），消费方（剧本写入流程）只读这个常量。
CONTINUE_MAX_ROUNDS = 2

# ── 判定分层（C-SCRIPT-COMPLETENESS@2）──────────────────────────────────────
# 场景数建议上限：超过只提示（拆集/合场是创作决策），不拦截。
SCENE_COUNT_RECOMMENDED_MAX = 3
# 结构必填缺失与 0 场的文案前缀：policy 判定靠「哪些列表非空」区分，不靠解析文案。
POLICY_OK = "ok"
POLICY_CONTINUE = "continue"
POLICY_FAIL = "fail"

# ── 落点判定口径（C-SCRIPT-COMPLETENESS@1，2026-11-10 修订）──────────────────
# 旧口径「取归一后前 6 个有效字做连续子串匹配」对摘要式契约字段必然假失败：
# 契约字段带标签前缀（「施压：张超带人索要…」），草稿正文是具体台词/动作，永远
# 不可能出现「施压张超带人」这种连续串 → 每集都判「契约没落地」→ 续写 2 轮后 422。
# 现改为：从契约字段抽 2~4 字关键词，按命中率判定「有没有演到」。
CONTRACT_HIT_RATIO = 0.35       # 命中词占候选词比例的下限
CONTRACT_HIT_MIN = 3            # 或者命中词数达到这个数（与比例条件取或）
CONTRACT_TERM_MAX = 12          # 单条契约最多抽多少个候选词（防长字段词数爆炸）
CONTRACT_TERM_MIN_CHARS = 2     # 候选词最短 2 字
CONTRACT_TERM_MAX_CHARS = 4     # 候选词最长 4 字
CONTRACT_LABEL_MAX_CHARS = 20   # 冒号前片段不超过这个长度才当标签剥掉

# 诊断文案用：回显前 12 字。
PREFIX_PREVIEW_CHARS = 12

# 结尾半句判定：最后一条节拍不能短于这个长度，也不能以这些「话没说完」的标点收尾。
ENDING_MIN_CHARS = 6
ENDING_BAD_TAILS = ("…", "...", "，", "、", "（", ",")

# 契约字段的中文名：诊断文案给用户看，必须说人话。
_CONTRACT_LABELS = {
    "title": "本集标题",
    "entering_state": "进入状态",
    "hook": "集末钩子",
    "goal": "本集目标",
    "opposition": "对手阻力",
    "first_strategy": "首个策略",
    "turn": "中场转折",
    "local_payoff": "局部兑现",
    "exit_state": "出口状态",
    "next_episode_first_action": "下一集第一个动作",
}

_WS_RE = re.compile(r"\s+")
# 全角→半角标点；中文引号直接去掉（与 studio_server._draft_text_norm 同口径）。
# 「…」换成三个半角点，与「...」等价，避免同一句话因省略号写法不同被判成两段。
_PUNCT_TO_HALF = str.maketrans({
    "，": ",", "。": ".", "！": "!", "？": "?", "：": ":", "；": ";",
    "（": "(", "）": ")", "、": ",", "…": "...",
    "“": "", "”": "", "‘": "", "’": "",
})


def norm_text(value: Any) -> str:
    """去所有空白 + 全角/半角标点归一。

    所有比较（落点、去重、钩子位置）都必须先过这里，保证「看上去一样的一句话」
    只有一种表示。口径与 `studio_server._draft_text_norm` 对齐（去空白 + 标点归一），
    本模块不 import studio_server（见模块 docstring），所以这里必须自带一份。
    """
    return _WS_RE.sub("", str(value or "")).translate(_PUNCT_TO_HALF)


# 落点判定专用：只保留汉字 / 拉丁字母 / 数字，其余标点符号全部丢弃。
# 理由：真实草稿几乎必然在短语中间插逗号、顿号或省略号——
#   契约 exit_state = "名字指向陌生人"
#   草稿实际写「证据上露出新名字，指向陌生人。」
# 若带着标点比对前 6 字，这句话会被判「没演到」，白跑 2 轮续写后 422。
# **只用于落点/兑现判定**；`merge_parts` 的去重仍必须用 `norm_text`——去重若忽略
# 标点，会把不同节拍（例如「他停、住」与「他停住」）误判成重复而丢内容。
_PROBE_NON_WORD_RE = re.compile(r"[^0-9A-Za-z\u3400-\u4dbf\u4e00-\u9fff]+")


def _probe_norm(value: Any) -> str:
    """落点判定专用归一：`norm_text` 之后只留汉字/字母/数字，标点与符号全部丢弃。"""
    return _PROBE_NON_WORD_RE.sub("", norm_text(value))


# ── 关键词抽取用到的字符集与切分规则 ─────────────────────────────────────────
# 虚词字符集：只用于剔除「全部由虚词组成」的候选词。刻意不含「不/没/无/未/别/莫」
# ——否定词是否定语义的载体，必须保留。
_TERM_STOP_CHARS = frozenset(
    "的了着过是在和与及也就都又很更最这那你我他她它们个位次把被将让给使"
    "于为对从到向往却而且还但并或如若因所么什怎吗呢吧啊嘛呀哦")
_SENTENCE_END_CHARS = "。！？；!?;"
# 「标签：正文」的标签：冒号前最多 20 字，且由调用方再校验不含句末标点。
_LABEL_PREFIX_RE = re.compile(
    r"^([^：:]{0,%d})([：:])(.*)$" % CONTRACT_LABEL_MAX_CHARS, re.S)
# 片段切分：标点、空白、符号都是片段边界（归一后全角已折成半角）。
_FRAGMENT_SPLIT_RE = re.compile(r"[^\u3400-\u4dbf\u4e00-\u9fff0-9A-Za-z]+")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")


def _strip_ws(value: Any) -> str:
    """只去空白、保留标点：用于「长度」与给人看的诊断文案。"""
    return _WS_RE.sub("", str(value or ""))


def _is_blank(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple, set)):
        return not value
    return value is None


def _iter_strings(value: Any) -> List[str]:
    """递归收集 dict/list 里的字符串值。

    分析侧车（episode_intent / adaptation_log）的形状随模型与版本变化，这里不猜键名，
    只要里面出现的字符串都算「可以证明某条契约落地」的文本。
    """
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        collected: List[str] = []
        for item in value.values():
            collected.extend(_iter_strings(item))
        return collected
    if isinstance(value, (list, tuple, set)):
        collected = []
        for item in value:
            collected.extend(_iter_strings(item))
        return collected
    return []


def _strip_label_prefix(text: Any) -> str:
    """剥掉契约字段开头的短标签（「施压：张超…」/「局部兑现/集尾钩子：叶飞…」）。

    只当冒号前片段 ≤ `CONTRACT_LABEL_MAX_CHARS` 且不含句末标点时才当标签，
    避免把「他停住。随后说：……」这类正常句子截断错位。标签本身是格式说明，
    不是剧情内容，不参与关键词抽取。
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    match = _LABEL_PREFIX_RE.match(raw)
    if not match:
        return raw
    prefix = match.group(1).strip()
    if prefix and not any(char in _SENTENCE_END_CHARS for char in prefix):
        return match.group(3)
    return raw


def _fragment_terms(run: str) -> List[str]:
    """把一个连续汉字片段切成 2~4 字候选词（保序）。

    短片段（≤4 字）整体就是一个候选词；长片段按起始位置生成窗口，每个起始位置
    先取最长窗口（4→3→2）。这样后续等距抽样能均匀铺满整句，不会让候选词全挤在
    句首（否则长契约字段的后半句永远拿不到证据）。
    """
    length = len(run)
    if length < CONTRACT_TERM_MIN_CHARS:
        return []
    if length <= CONTRACT_TERM_MAX_CHARS:
        return [run]
    terms: List[str] = []
    for start in range(length - 1):
        for size in range(CONTRACT_TERM_MAX_CHARS, CONTRACT_TERM_MIN_CHARS - 1, -1):
            if start + size <= length:
                terms.append(run[start:start + size])
    return terms


def _is_meaningful_term(term: str) -> bool:
    """纯虚词组合（「的就是」「他们」）不承载剧情语义，剔除。

    只过滤**全部由虚词字符组成**的词，含任一实词的词一律保留。否定词「不」「没」
    「无」「未」刻意不在虚词集里——它们是否定语义的载体，丢掉会让「不交丹」与
    「交丹」无法区分。
    """
    return any(char not in _TERM_STOP_CHARS for char in term)


def _dedupe_ordered(items: Iterable[str]) -> List[str]:
    """去重且保序。"""
    seen = set()
    ordered: List[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


def _sample_terms(candidates: List[str], limit: int) -> List[str]:
    """在保序前提下等距抽取最多 `limit` 个候选词（覆盖整句而不是只看句首）。"""
    if limit <= 0:
        return []
    if len(candidates) <= limit:
        return list(candidates)
    if limit == 1:
        return [candidates[len(candidates) // 2]]
    step = (len(candidates) - 1) / float(limit - 1)
    indexes = sorted({int(round(index * step)) for index in range(limit)})
    return [candidates[index] for index in indexes]


def _contract_terms(text: Any) -> List[str]:
    """从一条契约字段抽候选关键词（2~4 字），供「命中式」落点判定使用。

    步骤：剥标签前缀 → 按标点/空白切片段 → 每个片段抽 2~4 字窗口 → 去虚词组合、
    去重、保序、最多取 `CONTRACT_TERM_MAX` 个。空字段返回空列表，调用方必须按
    「未覆盖」处理。
    """
    body = _strip_label_prefix(text)
    if not body:
        return []
    fragments: List[List[str]] = []
    for fragment in _FRAGMENT_SPLIT_RE.split(norm_text(body)):
        for run in _CJK_RUN_RE.findall(fragment):
            terms = [term for term in _fragment_terms(run) if _is_meaningful_term(term)]
            if terms:
                fragments.append(terms)
    if not fragments:
        return []

    # 片段数已经超过预算：每段取一个中间候选，按文本顺序保留前 N 个。
    if len(fragments) >= CONTRACT_TERM_MAX:
        picked = [candidates[len(candidates) // 2]
                  for candidates in fragments[:CONTRACT_TERM_MAX]]
        return _dedupe_ordered(picked)[:CONTRACT_TERM_MAX]

    base, extra = divmod(CONTRACT_TERM_MAX, len(fragments))
    sampled: List[str] = []
    for index, candidates in enumerate(fragments):
        limit = base + (1 if index < extra else 0)
        sampled.extend(_sample_terms(candidates, limit))
    return _dedupe_ordered(sampled)[:CONTRACT_TERM_MAX]


def _hit_count(terms: List[str], corpus_texts: List[str]) -> int:
    """统计命中词数；被更长命中词包含的短词折叠掉，避免同一处命中重复计数。

    例：草稿只写了「追查那把铜钥匙」时，「把铜」「铜钥」「钥匙」「把铜钥匙」都会
    命中，但那是同一处语义；折叠成 1 个，防止放宽口径后靠子串叠加误放行。
    """
    matched = [term for term in terms if any(term in text for text in corpus_texts)]
    maximal = [term for term in matched
               if not any(term != other and term in other for other in matched)]
    return len(maximal)


def _covered_terms(corpus: Iterable[str], needle: Any) -> bool:
    """关键词命中率判定：needle 里的关键词有多少在 corpus 里出现过。

    命中条件（两者取或）：
    - `hits / len(terms) >= CONTRACT_HIT_RATIO`，或
    - `hits >= CONTRACT_HIT_MIN`。

    `terms` 为空一律返回 **False**：空字段不能因为「匹配空串」而放行。

    先走「整句原样出现」快路径：needle 去标点后完整出现在某条正文里，说明这句话
    就是照写进来的，直接算覆盖（短契约字段只被整体命中时，折叠后的命中词会只剩
    1 个，光靠命中率会误判成没演到）。

    **既定优先序：宁可漏判（放过覆盖不足），不可误判（误判为「没演到」，让用户
    白跑 2 轮续写后失败）。** 契约字段是摘要式长句、还带标签前缀，草稿是具体台词/
    动作，逐字连续匹配在本项目里必然假失败；因此接受一定的放过风险，用「多处
    关键词命中」作为剧情确实演到的证据。真正没写的内容（几乎不共享实词）仍会
    落在阈值以下。
    """
    terms = _contract_terms(needle)
    if not terms:
        return False
    if isinstance(corpus, str):
        raw_texts: List[str] = [corpus]
    else:
        raw_texts = [str(item) for item in (corpus or []) if str(item or "").strip()]
    corpus_texts = [_probe_norm(text) for text in raw_texts]
    corpus_texts = [text for text in corpus_texts if text]
    if not corpus_texts:
        return False
    needle_text = _probe_norm(needle)
    if needle_text and any(needle_text in text for text in corpus_texts):
        return True
    hits = _hit_count(terms, corpus_texts)
    return hits / float(len(terms)) >= CONTRACT_HIT_RATIO or hits >= CONTRACT_HIT_MIN


def _draft_scenes(draft: Any) -> List[Dict[str, Any]]:
    if not isinstance(draft, dict):
        return []
    scenes = draft.get("scenes")
    if not isinstance(scenes, list):
        return []
    return [scene for scene in scenes if isinstance(scene, dict)]


def _scene_beats(scene: Any) -> List[Dict[str, Any]]:
    if not isinstance(scene, dict):
        return []
    beats = scene.get("beats")
    if not isinstance(beats, list):
        return []
    return [beat for beat in beats if isinstance(beat, dict)]


def _scene_texts(scene: Any) -> List[str]:
    return [str(beat.get("text") or "") for beat in _scene_beats(scene)]


def _hook_question(draft: Dict[str, Any]) -> str:
    """取集末钩子的问题句；hook 可能是 v1 的字符串或 v2 的对象。"""
    hook = draft.get("hook")
    if isinstance(hook, dict):
        return str(hook.get("question") or hook.get("trigger") or "").strip()
    return str(hook or "").strip()


def _structure_blocking(draft: Dict[str, Any], plan_item: Dict[str, Any],
                        faithful: bool = False) -> List[str]:
    """结构硬门：计划契约字段缺失、0 场、某场没有节拍（机械可判，续写修不了）。

    场景数 > 3 与「单场节拍低于建议下限」不在这里——那是创作粒度的建议，
    已降为 `advisories`，详见模块 docstring 的分层依据。

    ``faithful``：忠实转写模式不要求戏剧契约字段（进入状态/目标/阻力/换策/
    兑现/出口状态）——它们本来就不在计划里；0 场与空节拍仍判硬门。
    """
    issues: List[str] = []
    if not faithful:
        for key in episode_plan._CONTRACT_KEYS:
            if _is_blank(plan_item.get(key)):
                issues.append("缺本集契约字段：%s" % _CONTRACT_LABELS.get(key, key))
    scenes = draft.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        issues.append("本集没有任何场景")
        return issues
    for scene_no, scene in enumerate(scenes, 1):
        beats = scene.get("beats") if isinstance(scene, dict) else None
        if not isinstance(beats, list) or not beats:
            issues.append("第 %d 场没有节拍" % scene_no)
    return issues


# 单一攻击动词占比达到这个值才提示「语料偏单一」。
ACTION_VERB_SHARE_ALERT = 0.4
# flat_runs 的维度给人看的名字。
_ACTION_DIMENSION_LABELS = {"verb": "动词", "object": "宾语"}


def asset_action_advisories(draft: Dict[str, Any]) -> List[str]:
    """动作拍提示（不拦截）：滑动重复、单一攻击动词占比过高、连续同维度。

    检测本身在 `action_repeat.action_repeat_report`（C-ACTION-REPORT@1），这里只把
    机械结果翻成人话。检测失败或返回结构异常一律返回 `[]`，不得影响既有 advisories。
    """
    if action_repeat is None:
        return []
    try:
        report = action_repeat.action_repeat_report(draft)
    except Exception:
        return []
    if not isinstance(report, dict):
        return []

    advisories: List[str] = []

    for item in report.get("window_repeats") or []:
        if not isinstance(item, dict):
            continue
        advisories.append(
            "第 %d 场的动作拍 %d 与上一拍重复用了「%s」"
            % (item.get("scene", 0), item.get("index", 0), item.get("verb", "")))

    verb_share = report.get("verb_share")
    if isinstance(verb_share, dict) and verb_share:
        dominant = max(verb_share.items(), key=lambda pair: pair[1])
        share = dominant[1]
        if isinstance(share, (int, float)) and not isinstance(share, bool) \
                and share >= ACTION_VERB_SHARE_ALERT:
            advisories.append(
                "攻击动词「%s」占了全部动作拍的 %d%%，动作语料偏单一"
                % (dominant[0], int(round(share * 100))))

    for item in report.get("flat_runs") or []:
        if not isinstance(item, dict):
            continue
        dimension = item.get("dimension")
        advisories.append(
            "第 %d 场连续 %d 拍用了同一个「%s」"
            % (item.get("scene", 0), item.get("length", 0),
               _ACTION_DIMENSION_LABELS.get(dimension, str(dimension or ""))))
    return advisories


def _structure_advisories(draft: Dict[str, Any]) -> List[str]:
    """结构提示（不拦截）：场景数超建议上限、单场节拍低于建议下限、动作拍问题。"""
    advisories: List[str] = []
    scenes = draft.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return advisories
    if len(scenes) > SCENE_COUNT_RECOMMENDED_MAX:
        advisories.append(
            "本集 %d 场，超过建议的 1~%d 场；可拆成更短的一集或合并相邻场（不拦截）"
            % (len(scenes), SCENE_COUNT_RECOMMENDED_MAX))
    beat_floor = prompt_rules.SCENE_BEAT_RANGE[0]
    for scene_no, scene in enumerate(scenes, 1):
        beats = scene.get("beats") if isinstance(scene, dict) else None
        if not isinstance(beats, list) or not beats:
            continue  # 空场已由 blocking 的「第 N 场没有节拍」负责，不重复提示
        if len(beats) < beat_floor:
            advisories.append(
                "第 %d 场节拍不足（当前 %d 个，建议至少 %d 个；不拦截）"
                % (scene_no, len(beats), beat_floor))
    advisories.extend(asset_action_advisories(draft))
    return advisories


def _speaker_issues(draft: Dict[str, Any]) -> List[str]:
    """对白说话人硬门：speaker 未在 `characters` 登记（缺 speaker 不再判死）。

    白名单复用 `check_script.VOICE_ONLY`（旁白/画外音/广播等），与剧本校验同源。
    只有草稿给了非空 `characters` 时才校验登记关系：v1 旧稿没有 characters，
    顺序检查由 `script_draft_diagnostics` 负责，这里不越权判死。

    2026-11-11 修订：「没有说话人的对白」几乎都是环境音 / 拟声 / 可见动作描写
    （实测「一声声惨叫，穿过地窖木板，钻进他耳朵里。」），由上游
    ``script_draft_diagnostics`` 先修再审、原地改判 ``action``。这里即便被绕过
    上游直接调用，也不能把一句描写判死整集——那正是「流式生成被打断、
    逼用户重试」的事故源。不编造说话人、不丢正文，只保留真正可机检的登记问题。
    """
    characters = draft.get("characters")
    registered: Optional[set] = None
    if isinstance(characters, list) and characters:
        registered = {str(char.get("name") or "").strip()
                      for char in characters if isinstance(char, dict)}
    issues: List[str] = []
    for scene_no, scene in enumerate(_draft_scenes(draft), 1):
        for beat_no, beat in enumerate(_scene_beats(scene), 1):
            if str(beat.get("type") or "").strip() != "dialogue":
                continue
            speaker = str(beat.get("speaker") or "").strip()
            if not speaker:
                # 上游已把这类节拍改判 action；这里再放行一次，保证任何调用路径
                # 都不会因一句环境音描写判死整集。绝不替模型编一个说话人。
                continue
            if registered is not None and speaker not in registered \
                    and speaker not in check_script.VOICE_ONLY:
                issues.append("第 %d 场第 %d 句对白说话人「%s」未在 characters 登记"
                              % (scene_no, beat_no, speaker))
    return issues


def _source_ref_issues(draft: Dict[str, Any]) -> List[str]:
    """节拍出处硬门：缺 `source_refs` 或引用了 `source_map` 里不存在的 id。

    只在该稿确实带非空 `source_map` 时校验（v1 旧稿没有出处体系，不适用）；
    出处体系存在却无法回指，是机械可判的真实错误，不是语义判断。
    """
    rows = draft.get("source_map")
    if not isinstance(rows, list) or not rows:
        return []
    known = {str(row.get("id") or "").strip()
             for row in rows if isinstance(row, dict) and str(row.get("id") or "").strip()}
    if not known:
        return []
    issues: List[str] = []
    for scene_no, scene in enumerate(_draft_scenes(draft), 1):
        for beat_no, beat in enumerate(_scene_beats(scene), 1):
            refs = beat.get("source_refs")
            if not isinstance(refs, list) or not refs:
                issues.append("第 %d 场第 %d 个节拍没有 source_refs，无法回指 source_map"
                              % (scene_no, beat_no))
                continue
            unresolvable = [str(ref) for ref in refs if str(ref) not in known]
            if unresolvable:
                issues.append(
                    "第 %d 场第 %d 个节拍的 source_refs 无法回指 source_map（%s）"
                    % (scene_no, beat_no, "、".join(unresolvable[:3])))
    return issues


def _half_sentence_ending(text: Any) -> bool:
    """结尾半句判据（机械可判）：空 / 短于 `ENDING_MIN_CHARS` / 以未完标点收尾。

    这是「结尾未闭合」的唯一真源：`report` 与续写文案都只读这里，避免两处
    各写一套阈值后对同一句给出相反结论。
    """
    body = _strip_ws(text)
    return (not body or len(body) < ENDING_MIN_CHARS
            or body.endswith(ENDING_BAD_TAILS))


def _hook_location(draft: Dict[str, Any], scenes: List[Dict[str, Any]],
                   question: str) -> str:
    """集末钩子的落点：last_scene / elsewhere / missing。

    「最后一场」= 最后一场的节拍文本 + episode_intent（分析侧车算本场的意图证明）。
    """
    if not norm_text(question):
        return "missing"
    if not scenes:
        # 没有场景就谈不上「最后一场兑现」：统一报 missing，由上层作为内容提示
        # （advisory）交给人工审核；0 场本身另由结构硬门拦下。
        return "missing"
    last_texts = _scene_texts(scenes[-1]) + _iter_strings(draft.get("episode_intent"))
    if _covered_terms(last_texts, question):
        return "last_scene"
    if any(_covered_terms(_scene_texts(scene), question) for scene in scenes[:-1]):
        return "elsewhere"
    return "missing"


def contract_gaps(draft: Dict[str, Any], plan_item: Dict[str, Any],
                  corpus: Optional[List[str]] = None) -> List[Dict[str, str]]:
    """六阶段契约的「定点补写任务」：只产出证据，不判死整集、不自动加模型轮次。

    旧版 ``advisories`` 只会写一句「（内容提示）缺 exit_state 落点」，既没有
    「缺什么内容」也没有「补在哪」，审核页无法据此行动。这里复用
    ``script_pipeline.contract_gap_tasks`` 与同一份 ``_covered_terms`` 词表，
    产出 ``{field, value, instruction}``，随 ``.analysis.json`` 落盘供圆桌审核与
    人工定点补写消费。

    为什么不触发自动续写：本模块 docstring 记录过真实事故——同一剧情不同措辞
    就匹配不上，判死整集曾导致「同一集连续失败三轮」。语义缺口归属五席圆桌与
    用户决策门，机检只负责把证据摆出来。
    """
    if corpus is None:
        scenes = _draft_scenes(draft)
        corpus = ([text for scene in scenes for text in _scene_texts(scene)]
                  + _iter_strings(draft.get("episode_intent"))
                  + _iter_strings(draft.get("adaptation_log")))
    try:
        return script_pipeline.contract_gap_tasks(
            plan_item, "\n".join(str(row) for row in corpus), _covered_terms)
    except (TypeError, ValueError):
        return []


def report(draft: Dict[str, Any], plan_item: Dict[str, Any],
           target_duration: float = 0.0, source_text: str = "",
           faithful: bool = False) -> Dict[str, Any]:
    """判定这一集剧本「有没有写完」，并按 `blocking` 给出落稿/续写/失败策略。

    `target_duration` 与 `source_text` 为调用方原样透传的上下文（T5 共用同一份
    入参），本版不参与判定：laoli §5.5 明确「时长是结果不是尺」，`source_text`
    的逐字保真由既有 `script_draft_diagnostics` 判定，完整性只判「写完没有」。

    返回结构（C-SCRIPT-COMPLETENESS@2）：
    - `blocking`：机械硬门缺口（0 场 / 结构必填缺失 / 结尾半句 / 截断），决定 policy；
    - `advisories`：语义类提示（落点、hook 兑现、场景数超建议、节拍偏少），
      **不阻断、不触发续写、不判失败**；
    - `missing`：`blocking + advisories` 的合并（兼容旧调用方与前端渲染）；
    - `checks`：三项硬门结论 `{structure, closing, truncation}`；
    - `complete`：等价于 `policy == "ok"`（`blocking` 为空）。
    """
    draft = draft if isinstance(draft, dict) else {}
    scenes = _draft_scenes(draft)
    beat_texts = [text for scene in scenes for text in _scene_texts(scene)]
    intent_texts = _iter_strings(draft.get("episode_intent"))
    log_texts = _iter_strings(draft.get("adaptation_log"))
    corpus: List[str] = beat_texts + intent_texts + log_texts
    question = _hook_question(draft)
    hook_location = _hook_location(draft, scenes, question)
    truncated = draft.get("_truncated") is True
    major_beats = plan_item.get("major_beats") if isinstance(plan_item, dict) else []
    major_beats = major_beats if isinstance(major_beats, list) else []
    stats = {
        "scenes": len(scenes),
        "beats": len(beat_texts),
        "covered_beats": 0,
        "hook_location": hook_location,
        "truncated": bool(truncated),
    }

    # 边界语义：没有本集契约就不猜——既不续写也不落正稿，交给人工/重拆。
    if not isinstance(plan_item, dict) or not plan_item:
        reason = "分集计划里没有这一集的契约，无法判定完整性"
        return {
            "complete": False,
            "policy": POLICY_FAIL,
            "blocking": [reason],
            "advisories": [],
            "missing": [reason],
            "stats": stats,
            "checks": {"structure": False, "closing": True,
                       "truncation": not bool(truncated)},
            "contract_gaps": [],
        }

    blocking: List[str] = []
    advisories: List[str] = []

    # ── 1. 结构硬门（0 场 / 计划契约字段 / 每场没有节拍 / 说话人 / 出处回指） ──
    structure_blocking = _structure_blocking(draft, plan_item, faithful=faithful)
    if not draft:
        structure_blocking = ["模型返回的不是剧本 JSON 对象"] + structure_blocking
    structure_blocking.extend(_speaker_issues(draft))
    structure_blocking.extend(_source_ref_issues(draft))
    blocking.extend(structure_blocking)

    # ── 2. 语义落点 → advisories（只提示，不阻断） ──────────────────────────
    covered_beats = 0
    for index, major_beat in enumerate(major_beats, 1):
        if _covered_terms(corpus, major_beat):
            covered_beats += 1
        else:
            # 保留「缺 major_beats 第 N 条落点」文案供人工审核核对，但它已不是硬门：
            # 同一剧情不同措辞就会匹配不上，判死整集必然反复误杀（见模块 docstring）。
            preview = _strip_ws(major_beat)[:PREFIX_PREVIEW_CHARS]
            advisories.append("（内容提示）缺 major_beats 第 %d 条落点：%s"
                              % (index, preview))
    stats["covered_beats"] = covered_beats
    # major_beats 为空数组不提示（旧计划可能没有），stats.covered_beats=0 如实反映。
    for key in ("local_payoff", "exit_state", "next_episode_first_action"):
        value = plan_item.get(key)
        if _is_blank(value):
            continue  # 空字段已由结构硬门报「缺本集契约字段」，不重复两条
        if not _covered_terms(corpus, value):
            advisories.append("（内容提示）缺 %s 落点" % key)
    if hook_location != "last_scene":
        # hook 是观众悬念问句，要求它出现在最后一场台词里几乎必然失败；
        # 兑现与否是语义问题，交给人工审核，不再当成「没写完」。
        advisories.append("（内容提示）集末钩子没有在最后一场兑现")

    # ── 3. 结尾闭合硬门（半句；没有可审核节拍由结构硬门负责） ──────────────
    closing_blocking: List[str] = []
    if scenes:
        last_beats = _scene_beats(scenes[-1])
        last_beat_text = str(last_beats[-1].get("text") or "") if last_beats else ""
        if last_beats and _half_sentence_ending(last_beat_text):
            body = _strip_ws(last_beat_text)
            if not body:
                closing_blocking.append("结尾未闭合：没有可审核的节拍")
            else:
                closing_blocking.append(
                    "结尾未闭合：最后一个节拍是半句“%s”" % body[:PREFIX_PREVIEW_CHARS])
    blocking.extend(closing_blocking)

    # ── 4. 长度截断硬门 ─────────────────────────────────────────────────────
    # `_json_repaired` 单独为真（例如尾逗号自愈后正常结束）不判「没写完」：provider
    # 已把「未收到 [DONE] 且靠补括号才解析成功」折算进 `_truncated`（C-SCRIPT-FINISH@1）。
    # 这里再拿 `_json_repaired` 判死会把正常结束的稿子误判成截断，违背「宁可漏判」。
    truncation_blocking: List[str] = []
    if truncated:
        truncation_blocking.append("模型输出被长度上限截断（finish_reason=length）")
    blocking.extend(truncation_blocking)

    # ── 5. 结构类建议放最后（不拦截） ───────────────────────────────────────
    advisories.extend(_structure_advisories(draft))

    checks = {
        "structure": not structure_blocking,
        "closing": not closing_blocking,
        "truncation": not truncation_blocking,
    }
    # policy 只看 blocking：结构类硬门修不了（fail），其余硬门可续写（continue）。
    if not blocking:
        policy = POLICY_OK
    elif structure_blocking:
        policy = POLICY_FAIL
    else:
        policy = POLICY_CONTINUE
    return {
        "complete": policy == POLICY_OK,
        "policy": policy,
        "blocking": blocking,
        "advisories": advisories,
        # 兼容旧调用方 / 前端渲染：合并列表仍保留，但 policy 绝不看它。
        "missing": blocking + advisories,
        "stats": stats,
        "checks": checks,
        "contract_gaps": contract_gaps(draft, plan_item, corpus),
    }


def _scene_summary_lines(scenes: List[Dict[str, Any]], compact: bool = False) -> List[str]:
    """【已有场景】逐场：场号 + 场景名 + 已有节拍数（不贴正文，控制消息长度）。"""
    lines: List[str] = []
    for scene_no, scene in enumerate(scenes, 1):
        beat_count = len(_scene_beats(scene))
        if compact:
            lines.append("%d. 已有 %d 个节拍" % (scene_no, beat_count))
            continue
        name = str(scene.get("name") or "").strip() or "未命名场景"
        lines.append("%d. %s（已有 %d 个节拍）" % (scene_no, name, beat_count))
    return lines


def _continue_body(scene_lines: List[str], gap_lines: List[str], scene_count: int) -> str:
    scene_range = "1..%d" % (scene_count if scene_count > 0 else 1)
    contract = (
        "【输出契约】只输出 JSON 对象：\n"
        '{"beats":[{"scene_index":1,"type":"action","text":"…"},\n'
        '          {"scene_index":1,"type":"dialogue","speaker":"…","function":"…",'
        '"source_refs":["S1"],"text":"…"}],\n'
        ' "hook":{"type":"…","question":"…","source_refs":["S1"]}}\n'
        "scene_index 必须在 %s 内；只补缺口，不改已有节拍；不得新增场景。" % scene_range
    )
    parts: List[str] = [
        "你上一版剧本没有写完。下面列出缺口；只补缺口，不要重写已有节拍。",
        "【已有场景】",
        "\n".join(scene_lines) if scene_lines else "（没有可用的场景）",
        "【缺口】",
        "\n".join("- " + line for line in gap_lines) if gap_lines else "- （未给出具体缺口）",
        contract,
    ]
    return "\n".join(parts)


def continue_gaps(completeness: Dict[str, Any]) -> List[str]:
    """从 `report()` 结果取「可续写」的缺口，供续写提示与失败文案共用。

    只返回 `blocking`，且只在 policy 为 `continue` 时返回：语义类 `advisories`
    绝不进入续写提示（让模型去补「major_beats 落点」只会逼它重写已写好的内容）。
    """
    if not isinstance(completeness, dict):
        return []
    if str(completeness.get("policy") or "") != POLICY_CONTINUE:
        return []
    return [str(item) for item in (completeness.get("blocking") or [])
            if str(item or "").strip()]


def continue_messages(messages: List[Dict[str, str]], draft: Dict[str, Any],
                      missing: List[str], max_chars: int = 2000) -> List[Dict[str, str]]:
    """在原 messages 之后追加一条 user 消息，要求模型只补缺失部分。

    `missing` 必须是 `report()["blocking"]`（可续写项的缺口），**不得**再传语义类
    advisories：让模型去「补」major_beats 落点等于逼它重写已经写好的内容，白花钱
    还改不中（见模块 docstring 的实测案例）。调用方由 `_continue_gaps()` 统一取值。

    返回新列表，不修改入参 `messages` 与 `draft`。`max_chars` 是这条追加消息的长度
    预算：先缩短场景行（去掉场景名），再减少缺口条数，最后才硬截断——输出契约段
    永远保留，否则模型不知道该怎么补。
    """
    base: List[Dict[str, str]] = []
    for message in messages or []:
        base.append(dict(message) if isinstance(message, dict) else message)

    scenes = _draft_scenes(draft)
    scene_count = len(scenes)
    gaps = [str(item) for item in (missing or []) if str(item or "").strip()][:5]

    budget = max(200, int(max_chars))
    scene_lines = _scene_summary_lines(scenes)
    body = _continue_body(scene_lines, gaps, scene_count)
    if len(body) > budget:
        scene_lines = _scene_summary_lines(scenes, compact=True)
        gaps = gaps[:1]
        body = _continue_body(scene_lines, gaps, scene_count)
    while len(body) > budget and scene_lines:
        scene_lines = scene_lines[:-1]
        body = _continue_body(scene_lines, gaps, scene_count)
    if len(body) > budget:
        body = body[:budget]
    return base + [{"role": "user", "content": body}]


def _warn(result: Dict[str, Any], message: str) -> None:
    """追加一条 warnings（同一条不重复，保证同一 addition 连调两次结果一致）。"""
    warnings = result.get("warnings")
    if not isinstance(warnings, list):
        warnings = []
        result["warnings"] = warnings
    if message not in warnings:
        warnings.append(message)


def _scene_index_target(raw: Any, scene_count: int) -> Optional[int]:
    """把续写节拍的 scene_index（1 起）换成 0 起下标；越界/非整数返回 None。"""
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    if not 1 <= raw <= scene_count:
        return None
    return raw - 1


def merge_parts(draft: Dict[str, Any], addition: Dict[str, Any],
                scene_count_max: Optional[int] = None) -> Dict[str, Any]:
    """把续写片段并回原稿，返回深拷贝。

    规则（C-SCRIPT-CONTINUE@1）：
    1. `addition["beats"]` 逐条按 `scene_index`（1 起）追加到该场 beats 末尾；越界或
       非整数 → 追加到最后一场并记一条 warning。
    2. 追加前用归一文本去重：与目标场已有任何节拍文本相同则跳过（同一 addition 连调
       两次结果不变）。
    3. `addition["hook"]` 是含 type/question/source_refs 的对象 → 替换；否则保留原值
       并记一条 warning。
    4. **不新增场景**：合并只追加节拍、从不改 scenes 结构。`scene_count_max` 为
       `None`（默认）时以上限「原稿自身场景数」执行——场景数 > 3 现在只是建议性
       提示（advisory），合法稿可以有 6 场，续写不能因此被拒（否则会变成
       「场景多 → 续写永远失败 → 死循环」）。调用方显式给数值时保留旧校验，
       用来表达「这条调用方只接受不超过 N 场的稿」。
    5. 合并成功即视为「本轮续写闭合」：返回对象 `_truncated=False`、
       `_finish_reason="stop"`；续写无效（addition 格式不对）时**不**改这两个键——
       没补上内容还标「已闭合」会把截断信号吞掉，违背「绝不静默通过」。
    6. 「是否真的写完了」不在这里判：调用方必须重新跑 diagnostics + report。
    """
    if not isinstance(draft, dict):
        return {"scenes": [], "_truncated": False, "_finish_reason": "stop",
                "warnings": ["原稿格式无效，无法合并"]}

    merged: Dict[str, Any] = copy.deepcopy(draft)
    if not isinstance(merged.get("warnings"), list):
        merged["warnings"] = []
    scenes = merged.get("scenes")
    scenes = scenes if isinstance(scenes, list) else []
    limit = len(scenes) if scene_count_max is None else int(scene_count_max)
    if len(scenes) > limit:
        raise ValueError("续写试图新增场景，已拒绝")

    # 无效续写：只回一条可读 warning，不覆盖原稿的截断信号。
    if not isinstance(addition, dict) or not isinstance(addition.get("beats"), list):
        merged["warnings"] = ["续写结果格式无效，未合并"]
        return merged

    if not scenes:
        _warn(merged, "原稿没有可合并的场景，续写片段未合并")
        return merged

    last_index = len(scenes) - 1
    for order, beat in enumerate(addition["beats"], 1):
        if not isinstance(beat, dict):
            _warn(merged, "续写第 %d 条节拍格式无效，已跳过" % order)
            continue
        target = _scene_index_target(beat.get("scene_index"), len(scenes))
        if target is None:
            _warn(merged, "续写第 %d 条节拍的 scene_index=%r 越界，已并入最后一场"
                  % (order, beat.get("scene_index")))
            target = last_index
        scene = scenes[target]
        if not isinstance(scene, dict):
            _warn(merged, "第 %d 场格式无效，续写第 %d 条节拍未合并" % (target + 1, order))
            continue
        if not isinstance(scene.get("beats"), list):
            scene["beats"] = []
        text = str(beat.get("text") or "")
        normalized = norm_text(text)
        if not normalized:
            _warn(merged, "续写第 %d 条节拍文本为空，已跳过" % order)
            continue
        if any(normalized == norm_text(existing.get("text"))
               for existing in _scene_beats(scene)):
            # 去重：同一轮续写重复给同一条、或同一 addition 合并两次，都走这里。
            continue
        scene["beats"].append(copy.deepcopy(beat))

    hook = addition.get("hook")
    hook_ok = (
        isinstance(hook, dict)
        and not _is_blank(hook.get("type"))
        and not _is_blank(hook.get("question"))
        and isinstance(hook.get("source_refs"), list)
        and bool(hook.get("source_refs"))
    )
    if hook_ok:
        merged["hook"] = copy.deepcopy(hook)
    else:
        _warn(merged, "续写没有给出可用的集末钩子")

    merged["_truncated"] = False
    merged["_finish_reason"] = "stop"
    return merged