#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""asset_extract.py — 从剧本提取人物 / 场景 / 道具三清单。

口径（`C-ASSET-EXTRACT@1` + 火宝 extractor 判据移植 `C-ASSET-EXTRACT@2`）：
- 场景与人物用确定性规则提取，不依赖模型；
- 道具规则不猜，交给一次模型调用或用户手动补；模型候选过「火宝三问」的**机检部分**
  （场景陈设直接弃、单集 ≤3 件按序截断，见 `PROPS_MAX_PER_EPISODE`）；
  问①（删掉剧情仍成立？）问②（日常随手物？）无法机检，落在提取提示词与人工过站；
- 近名去重（括号前主体比较）由 `drama_format.entity_core` 承担——`林小雨（主角）`
  与 `林小雨` 归并到同一核心，回归用例锁在 `cmd_selftest`；
- 模型只做「结构化补充」，其结果与规则结果按实体核心名合并。

**不采纳**（防止回炉）：火宝 extractor 的场景唯一键是「地点+时段」（同地点不同时段
算新场景）；本仓不采纳——接线单与 `build_h3.segment_subjects` 是「一地一张一致性
参考图」模型，时段差异走 `lighting` 字段与 H3 氛围层，按「地点+时段」拆键会造成
同景双图号与一致性风险。

本模块不写盘、不发号、不调网络：模型调用发生在 `studio_server` 的接口层。
"""

from __future__ import annotations

import re
import sys
from typing import Any, Dict, Iterable, List, Sequence

_HERE = __import__("os").path.dirname(__import__("os").path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import check_script  # noqa: E402
from check_delivery import place_candidates  # noqa: E402  地点切法与交付门同口径
from drama_format import entity_core, needs_card, norm_name  # noqa: E402

ASSET_EXTRACT_STAGE = "asset_extract"

# 降级文案的唯一来源：接口层只引用，不再各写一份（C-ASSET-EXTRACT@1 (e)）。
# 文案要求用户能看懂、能照做：说清「只列出了什么」和「还需要自己补什么」。
DEGRADED_NO_KEY = ("未配置大模型，本次只列出了规则能识别的场景与出场人物；"
                   "道具与少数人物请手动补充")
DEGRADED_CANCELLED = "提取已停止，已保留规则能识别的部分"
DEGRADED_MODEL_FAILED = "模型提取失败，本次只列出规则能识别的部分：%s"
DEGRADED_NOTE = "本次只列出规则能识别的部分，道具与少数人物需手动补充"
EMPTY_MODEL_NOTE = "模型没有补充到新资产：请确认这一集是否已有可提取的人物、场景或道具"

# 严格结构化输出：required 覆盖全部属性、additionalProperties=false、不设 minItems
# （模型完全可能认为这一集没有道具，强制 minItems 会逼它编造）。
ASSET_EXTRACT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "characters": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "role_tag": {"type": "string"},
                "appearance": {"type": "string"},
                "aliases": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["name", "role_tag", "appearance", "aliases"],
            "additionalProperties": False,
        }},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "lighting": {"type": "string"},
                "mood": {"type": "string"},
            },
            "required": ["name", "lighting", "mood"],
            "additionalProperties": False,
        }},
        "props": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "material": {"type": "string"},
            },
            "required": ["name", "material"],
            "additionalProperties": False,
        }},
    },
    "required": ["characters", "scenes", "props"],
    "additionalProperties": False,
}

_GROUPS = (("character", "characters"), ("scene", "scenes"), ("prop", "props"))


def _empty_result() -> Dict[str, Any]:
    return {"characters": [], "scenes": [], "props": []}


def _append_unique(bucket: List[Dict[str, Any]], seen: set, kind: str,
                   name: str, **extra: Any) -> None:
    """按实体核心名去重：同一实体只留最早出现的一条。"""
    text = str(name or "").strip()
    core = entity_core(text)
    if not core or core in seen:
        return
    seen.add(core)
    if kind == "character":
        item = {"name": text, "role_tag": "", "appearance": "", "aliases": []}
    elif kind == "scene":
        item = {"name": text, "lighting": "", "mood": ""}
    else:
        item = {"name": text, "material": ""}
    item.update(extra)
    bucket.append(item)


def _scene_text(line: str) -> str:
    """`【场景】民政局门口 · 夜 · 外` → `民政局门口 · 夜 · 外`。"""
    if "】" in line:
        return line.split("】", 1)[1].strip()
    match = check_script.SCENE_RE.match(line)
    return line[match.end():].strip() if match else ""


def _action_text(line: str) -> str:
    if "】" in line:
        return line.split("】", 1)[1].strip()
    match = check_script.ACTION_RE.match(line)
    return line[match.end():].strip() if match else ""


def extract_rule_assets(script_text: str, ep: int,
                        known_names: Iterable[str] = ()) -> Dict[str, Any]:
    """剧本 → 三清单（规则部分）。

    - 场景：逐行 `【场景】`，地点名取 `place_candidates` 首个候选；
    - 人物：全部需出卡的台词说话人 + 动作行里出现的已知名册人名；
    - 道具：恒为空（没有稳定标记行，正则只能靠动词碰运气，宁缺毋滥）。
    """
    result = _empty_result()
    try:
        target_ep = int(ep)
    except (TypeError, ValueError):
        return result
    text = str(script_text or "")
    if not text.strip():
        return result
    episodes = check_script.parse_episodes(text)
    current = next((item for item in episodes if item.get("num") == target_ep), None)
    if current is None:
        return result

    scene_seen: set = set()
    for line in current.get("lines") or []:
        if not check_script.SCENE_RE.match(line):
            continue
        candidates = place_candidates(_scene_text(line))
        if candidates:
            _append_unique(result["scenes"], scene_seen, "scene", candidates[0])

    char_seen: set = set()
    for speaker, _say, state in current.get("dialogues") or []:
        if needs_card(speaker, state):
            _append_unique(result["characters"], char_seen, "character", speaker)

    # 动作行里出现的人名：最长名优先，命中的片段先抹掉，
    # 免得「林晚月」同时把「林晚」也算进来。
    known = sorted({str(n or "").strip() for n in (known_names or []) if str(n or "").strip()},
                   key=len, reverse=True)
    if known:
        for line in current.get("lines") or []:
            if not check_script.ACTION_RE.match(line):
                continue
            remaining = norm_name(_action_text(line))
            if not remaining:
                continue
            for name in known:
                key = norm_name(name)
                if key and key in remaining:
                    _append_unique(result["characters"], char_seen, "character", name)
                    remaining = remaining.replace(key, "\x00" * len(key))
    return result


# ─────────────── 集内候选扫描（C-ASSET-CAND@1） ───────────────
# 增量提取的前半段：规则先扫出「已知实体命中 / 新增候选 / 状态线索」，
# 模型只判候选里的增量。纯函数，不调模型、不写盘。

_STATE_HINT_WORDS = ("重伤", "流血", "血泊", "伤口", "断剑", "断裂", "湿透", "浑身湿",
                     "换装", "脱下", "穿上", "打开", "关上", "熄灭", "点燃", "碎裂")
_CANDIDATE_KINDS = ("character", "scene", "prop")
_ANCHOR_LIMIT = 120
_MASK_CHAR = "\x00"
# 动作行主语的右锚：动作行多以「谁 + 动词」起头，取到的 2~4 字前缀必须紧跟这类动词，
# 否则「台阶上」「一阵风」也会被当成人名候选，把增量提示喂成噪声。
_ACTION_VERB_CHARS = set(
    "推拉转抬低握拿捏冲跑坐跪盯看笑哭吼喊说问答点摇扶抱扯甩扔按踢敲扑抓递接"
    "塞掀撞叹咬捂拍插倒退挡躲迎跳爬滚躺靠蹲站走跨踩扭俯凑掏翻卷披抖挥"
    "道喝怒问骂唤应愣瞪瞥劈刺闪夺")
# 双字动词单独成表：人名后接「冷笑」「怒道」时，第二个字不在单字表里，
# 只靠单字判断会把「李掌柜冷笑」切成 4 字人名「李掌柜冷」。
_COMPOUND_VERBS = (
    "冷笑", "怒道", "喝道", "骂道", "叫道", "问道", "答道", "叹道", "笑道", "沉声",
    "厉声", "低声", "大声", "皱眉", "抱拳", "拱手", "躬身", "推门", "抬手", "走入",
    "转身", "起身", "低头", "抬头")

# 方位词与处所词结尾：绝不可作为角色名（如「雾气中」「台阶上」「人群里」）
_LOCATIVE_ENDINGS = ("中", "里", "内", "外", "上", "下", "前", "后", "旁", "边", "处", "间", "底", "端", "面", "侧")
# 介词与虚词起头：绝不可作为角色名（如「在紫竹林」「从阴影」）
_PREPOSITION_PREFIXES = ("在", "从", "自", "向", "往", "朝", "由", "沿", "随", "被", "把", "给", "跟", "和", "同")
# 环境、天气、自然物、场景词根：绝不可作为角色名
_NON_CHARACTER_WORDS = (
    "雾", "浓雾", "大雾", "迷雾", "烟雾", "雾气",
    "风", "微风", "狂风", "暴风", "疾风", "风雪",
    "雨", "大雨", "暴雨", "细雨", "雷雨", "雨水",
    "雪", "风雪", "暴雪", "残雪", "雪花",
    "雷", "闪电", "雷电", "惊雷",
    "云", "黑云", "白云", "残云",
    "光", "火光", "月光", "日光", "阳光", "剑光", "刀光", "寒光",
    "影", "黑影", "人影", "残影", "倒影", "阴影",
    "火", "烈火", "大火", "火焰", "火苗",
    "气", "杀气", "灵气", "寒气", "剑气", "真气",
    "血", "鲜血", "血迹", "血泊",
    "水", "河水", "溪水", "湖水", "池水",
    "声", "脚步声", "风声", "雷声", "剑鸣",
    "角落", "半空", "空中", "深处", "远处", "近处", "四周", "周围", "虚空", "天地", "台阶", "地面", "房顶", "门外", "门内", "院中", "林中"
)


def _is_invalid_character_name(name: str) -> bool:
    """过滤被误判为角色的方位状语、环境天气词或代词量词短语。"""
    if not name or len(name) < 2:
        return True
    if name.endswith(_LOCATIVE_ENDINGS):
        return True
    if name.startswith(_PREPOSITION_PREFIXES):
        return True
    if re.match(r"^[一二两三四五六七八九十百千万几这那某每各此彼][个名只道阵匹头条位片团簇股束重场度人]", name):
        return True
    if any(word in name for word in _NON_CHARACTER_WORDS):
        return True
    return False


def _as_ep(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 1


def _anchor_of(lines: Sequence[str], index: int) -> str:
    """命中行的前一 / 本 / 后一行拼接，截断到 120 字。"""
    return "\n".join(lines[max(0, index - 1):index + 2])[:_ANCHOR_LIMIT]


def _mask_known(text: str, names: Sequence[str]) -> str:
    """把已登记的名字从动作行里抹掉（占位符长度与原名一致，不影响定位）。

    不抹的话「叶飞低头」整段会被当成人名候选：已知人物在动作行开头就必然误报。
    """
    remaining = text
    for key in names:
        if key and key in remaining:
            remaining = remaining.replace(key, _MASK_CHAR * len(key))
    return remaining


def _leading_action_name(text: str) -> str:
    """动作行开头的 2~4 字主语；后面不接动作就不猜（宁缺毋滥）。

    最短优先：人名与称呼多是 2~3 字，先前按最长匹配会把「李掌柜冷笑」
    切成「李掌柜冷」；4 字只在 2、3 字都判不出来时兜底。
    """
    head = re.match(r"[\u4e00-\u9fa5]+", str(text or "").strip())
    if not head:
        return ""
    seg = head.group(0)
    for size in (2, 3, 4):
        if len(seg) <= size:
            continue
        if seg[size] in _ACTION_VERB_CHARS or seg[size:size + 2] in _COMPOUND_VERBS:
            candidate = seg[:size]
            if not _is_invalid_character_name(candidate):
                return candidate
    return ""


def _known_groups(known: Any) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """台账索引 → `{kind: {core: {core, code, name, names}}}`（按 core 合并别名）。"""
    groups: Dict[str, Dict[str, Dict[str, Any]]] = {kind: {} for kind in _CANDIDATE_KINDS}
    try:
        entries = list(known or ())
    except TypeError:
        return groups
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "").strip()
        if kind not in groups:
            continue
        name = str(entry.get("name") or "").strip()
        core = entity_core(name)
        if not core:
            continue
        item = groups[kind].get(core)
        if item is None:
            item = {"core": core, "code": str(entry.get("code") or "").strip(),
                    "name": name, "names": set()}
            groups[kind][core] = item
        names = {norm_name(name)}
        for alias in entry.get("aliases") or ():
            names.add(norm_name(alias))
        item["names"].update(x for x in names if x)
    return groups


def _scan_candidates(script_text: str, ep: int, known: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ep": ep, "known_hits": [], "new_candidates": [], "state_hints": []}
    if not script_text.strip():
        return out
    current = next((item for item in check_script.parse_episodes(script_text)
                    if item.get("num") == ep), None)
    if current is None:
        return out

    lines = [str(line or "") for line in current.get("lines") or []]
    groups = _known_groups(known)
    carded = {norm_name(speaker) for speaker, _say, state in current.get("dialogues") or []
              if needs_card(speaker, state)}
    hits_seen: set = set()
    new_seen: set = set()
    known_names = sorted({name for bucket in groups.values()
                          for item in bucket.values() for name in item["names"]},
                         key=len, reverse=True)

    def add_hit(kind: str, entry: Dict[str, Any], index: int) -> None:
        if (kind, entry["core"]) in hits_seen:
            return
        hits_seen.add((kind, entry["core"]))
        out["known_hits"].append({"kind": kind, "code": entry["code"], "name": entry["name"],
                                  "line": index + 1, "anchor": _anchor_of(lines, index)})

    def add_new(kind_hint: str, name: str, index: int) -> None:
        if kind_hint == "character" and _is_invalid_character_name(name):
            return
        core = entity_core(name)
        if not core or (kind_hint, core) in new_seen:
            return
        new_seen.add((kind_hint, core))
        out["new_candidates"].append({"kind_hint": kind_hint, "name": name,
                                      "line": index + 1, "context": _anchor_of(lines, index)})

    for index, line in enumerate(lines):
        if check_script.SCENE_RE.match(line):
            places = place_candidates(_scene_text(line))
            if not places:
                continue
            place = places[0]
            entry = groups["scene"].get(entity_core(place))
            if entry:
                add_hit("scene", entry, index)
            else:
                add_new("scene", place, index)
            continue
        dialogue = check_script.DIALOGUE_RE.match(line)
        if dialogue:
            speaker = dialogue.group("speaker")
            if norm_name(speaker) in carded:
                entry = groups["character"].get(entity_core(speaker))
                if entry:
                    add_hit("character", entry, index)
                else:
                    add_new("character", speaker, index)
            continue
        if not check_script.ACTION_RE.match(line):
            continue
        action = norm_name(_action_text(line))
        if not action:
            continue
        # 道具只认台账里已有的名字：没有稳定标记行，正则碰不出的宁可空着。
        for entry in groups["prop"].values():
            if any(name and name in action for name in entry["names"]):
                add_hit("prop", entry, index)
        masked = _mask_known(action, known_names)
        name = _leading_action_name(masked) if masked.replace(_MASK_CHAR, "").strip() else ""
        if name and not groups["character"].get(entity_core(name)):
            add_new("character", name, index)

    hint_seen: set = set()
    for index, line in enumerate(lines):
        text = norm_name(line)
        word = next((w for w in _STATE_HINT_WORDS if w in text), "")
        if not word:
            continue
        for kind in _CANDIDATE_KINDS:
            for core, entry in groups[kind].items():
                if not any(name and name in text for name in entry["names"]):
                    continue
                if (core, word) in hint_seen:
                    continue
                hint_seen.add((core, word))
                out["state_hints"].append({"name": entry["name"], "code": entry["code"],
                                           "word": word, "line": index + 1})
    return out


def build_asset_candidates(script_text: str, ep: int,
                           known: Sequence[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """剧本一集 → 增量候选（`C-ASSET-CAND@1`）：已知命中 / 新增候选 / 状态线索。

    纯函数：不调模型、不写盘。空文本、集号非法或不存在一律返回四个空列表；
    任何异常都降级为空候选，由接口层回退整集提示词（R4）。
    """
    target_ep = _as_ep(ep)
    empty = {"ep": target_ep, "known_hits": [], "new_candidates": [], "state_hints": []}
    try:
        return _scan_candidates(str(script_text or ""), target_ep, known)
    except Exception:
        return empty


def _clean_candidates(raw: Any, kind: str) -> List[Dict[str, Any]]:
    """模型输出的一段清单 → 合法候选（形状不对按空处理，不抛错）。"""
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        if kind == "character":
            out.append({
                "name": name,
                "role_tag": str(entry.get("role_tag") or ""),
                "appearance": str(entry.get("appearance") or ""),
                "aliases": [str(x) for x in (entry.get("aliases") or [])
                            if isinstance(x, (str, int, float)) and str(x).strip()],
            })
        elif kind == "scene":
            out.append({
                "name": name,
                "lighting": str(entry.get("lighting") or ""),
                "mood": str(entry.get("mood") or ""),
            })
        else:
            out.append({
                "name": name,
                "material": str(entry.get("material") or ""),
            })
    return out


def _fill_empty(target: Dict[str, Any], source: Dict[str, Any], keys: Sequence[str]) -> None:
    for key in keys:
        if key == "aliases":
            target_keys = {norm_name(x) for x in target.get("aliases") or [] if norm_name(x)}
            merged = list(target.get("aliases") or [])
            for alias in source.get("aliases") or []:
                if norm_name(alias) and norm_name(alias) not in target_keys:
                    target_keys.add(norm_name(alias))
                    merged.append(alias)
            target["aliases"] = merged
        elif not str(target.get(key) or "").strip() and str(source.get(key) or "").strip():
            target[key] = source[key]


# ── 火宝 extractor 判据移植（C-ASSET-EXTRACT@2）：道具「宁可少提，不要多提」──
# 道具是高成本白底单品图资产。三问里能机检的只有问③（场景陈设归场景，不是道具）；
# 问①②留给提示词（studio_server._ASSET_EXTRACT_SYSTEM_PROMPT）与人工过站。
# 数量上限：一集最多 3 件，超限按模型给出的顺序（即剧情重要性序）截断。
PROPS_MAX_PER_EPISODE = 3
# 只收「几乎必然是陈设」的词根（**结尾匹配**，不做包含）。宁缺毋滥的反面是误杀——
# 「信号灯/红灯笼/车窗」这类剧情道具不能因「灯/门/窗」被丢，所以不收这三个单字。
_FURNISHING_WORDS = ("桌", "椅", "凳", "沙发", "茶几", "床", "柜", "橱",
                     "窗帘", "门帘", "地板", "地毯", "楼梯", "柜台", "屏风", "窗户")


def _prune_props(props: List[Dict[str, Any]],
                 max_n: int = PROPS_MAX_PER_EPISODE) -> List[Dict[str, Any]]:
    """道具候选的机检闸：场景陈设直接弃；上限 3 件按序截断（宁缺毋滥）。"""
    kept: List[Dict[str, Any]] = []
    for item in props:
        core = entity_core(item.get("name"))
        if any(core.endswith(w) for w in _FURNISHING_WORDS):
            continue
        kept.append(item)
        if len(kept) >= max_n:
            break
    return kept


def merge_candidates(rule: Dict[str, Any], model: Dict[str, Any]) -> Dict[str, Any]:
    """规则结果 + 模型结果 → 一份三清单（规则为基底，模型只补空字段）。"""
    base = rule if isinstance(rule, dict) else {}
    extra = model if isinstance(model, dict) else {}
    merged: Dict[str, Any] = {}
    for kind, key in _GROUPS:
        rule_items = _clean_candidates(base.get(key), kind)
        model_items = _clean_candidates(extra.get(key), kind)
        index: Dict[str, Dict[str, Any]] = {}
        ordered: List[Dict[str, Any]] = []
        for item in rule_items:
            core = entity_core(item.get("name"))
            if not core or core in index:
                continue
            item["source"] = "rule"
            index[core] = item
            ordered.append(item)
        fill_keys = {
            "character": ("role_tag", "appearance", "aliases"),
            "scene": ("lighting", "mood"),
            "prop": ("material",),
        }[kind]
        appended_cores = set()
        for item in model_items:
            core = entity_core(item.get("name"))
            if not core:
                continue
            if core in index:
                _fill_empty(index[core], item, fill_keys)
                continue
            if core in appended_cores:
                continue
            item["name"] = str(item.get("name") or "").strip() or core
            item["source"] = "model"
            appended_cores.add(core)
            index[core] = item
            ordered.append(item)
        if kind == "prop":
            ordered = _prune_props(ordered)
        merged[key] = ordered
    return merged


def register_asset_extract_schema() -> bool:
    """把提取 schema 登记到共用的结构化调用点；失败只返回 False，不阻断提取。"""
    try:
        import siliconflow_client
        siliconflow_client.register_stage_schema(
            ASSET_EXTRACT_STAGE, ASSET_EXTRACT_SCHEMA, ASSET_EXTRACT_STAGE)
        return True
    except Exception:
        return False


# ─────────────── 自检 ───────────────
SAMPLE_SCRIPT = """## 第 1 集 · 雨夜归人

【场景】民政局门口 · 夜 · 外

【动作】林晚把一个牛皮纸袋塞进包里，指节发白。

【动作】林晚月站在台阶上，冷冷看着她。

林晚（低声）：字我签了，你也该放手了。

陆时衍：等等。

【场景】民政局门口 · 日 · 内

【动作】叶飞推门进来。

旁白：多年以后，她仍记得那场雨。

## 第 2 集 · 旧账

【场景】林宅西厢 · 夜 · 内

林晚：你早就知道，对不对？
"""


def cmd_selftest(_args: Any = None) -> int:
    """规则提取与合并的确定性判据（零网络、零写盘）。"""
    rule = extract_rule_assets(SAMPLE_SCRIPT, 1,
                               known_names={"林晚", "林晚月", "陆时衍", "叶飞"})
    scene_names = [x["name"] for x in rule["scenes"]]
    assert scene_names == ["民政局门口"], scene_names
    char_names = [x["name"] for x in rule["characters"]]
    assert "林晚" in char_names and "陆时衍" in char_names and "叶飞" in char_names, char_names
    # 旁白是画外音（VOICE_ONLY），不出角色卡
    assert "旁白" not in char_names, char_names
    # 动作行里「林晚月」命中后不应把「林晚」重复算一次
    assert char_names.count("林晚") == 1, char_names
    assert "林晚月" in char_names, char_names
    assert rule["props"] == [], rule["props"]

    # 集号不存在 → 全空三清单，不抛错
    missing = extract_rule_assets(SAMPLE_SCRIPT, 99)
    assert missing == _empty_result(), missing
    assert extract_rule_assets("", 1) == _empty_result()

    model = {
        "characters": [
            {"name": "林晚", "role_tag": "主角", "appearance": "清瘦，深灰风衣",
             "aliases": ["小晚"]},
            {"name": "神秘人", "role_tag": "反派", "appearance": "看不清脸", "aliases": []},
            {"name": "", "role_tag": "", "appearance": "", "aliases": []},
        ],
        "scenes": [
            {"name": "民政局门口", "lighting": "冷白路灯", "mood": "压抑"},
        ],
        "props": [
            {"name": "牛皮纸袋", "material": "牛皮纸"},
            {"name": "户口本", "material": "纸质"},
        ],
    }
    merged = merge_candidates(rule, model)
    by_name = {x["name"]: x for x in merged["characters"]}
    assert by_name["林晚"]["role_tag"] == "主角", by_name["林晚"]
    assert by_name["林晚"]["appearance"] == "清瘦，深灰风衣"
    assert by_name["林晚"]["aliases"] == ["小晚"]
    assert by_name["林晚"]["source"] == "rule", by_name["林晚"]
    assert by_name["神秘人"]["source"] == "model", by_name["神秘人"]
    assert [x["name"] for x in merged["scenes"]] == ["民政局门口"]
    assert merged["scenes"][0]["lighting"] == "冷白路灯"
    assert [x["name"] for x in merged["props"]] == ["牛皮纸袋", "户口本"]

    # 模型形状不符 → 按空结果处理，不抛错
    assert merge_candidates(rule, None)["characters"][0]["source"] == "rule"
    assert merge_candidates(rule, {"characters": "坏形状"})["characters"]
    assert merge_candidates({}, {"props": [{"name": "钥匙"}]})["props"] == [
        {"name": "钥匙", "material": "", "source": "model"}]

    # 规则重提不覆盖、不重复：同输入再合并仍是同一批实体
    again = merge_candidates(rule, {})
    assert [x["name"] for x in again["characters"]] == char_names, again["characters"]

    # ── 火宝 extractor 判据移植（C-ASSET-EXTRACT@2）──
    # 道具三问的机检部分：场景陈设直接弃；一集最多 3 件按序截断
    props_model = {"props": [
        {"name": "牛皮纸袋", "material": "牛皮纸"},
        {"name": "定情玉佩", "material": "玉"},
        {"name": "公堂案桌", "material": "红木"},   # 场景陈设 → 弃
        {"name": "信件", "material": "纸质"},
        {"name": "第四件道具", "material": ""},     # 超出 3 件 → 截断
    ]}
    m_props = merge_candidates({}, props_model)["props"]
    assert [x["name"] for x in m_props] == ["牛皮纸袋", "定情玉佩", "信件"], m_props
    # 剧情道具不因相近字根误杀（灯/门/窗不在陈设词表里）
    m_lamp = merge_candidates({}, {"props": [{"name": "信号灯", "material": "铁"}]})["props"]
    assert [x["name"] for x in m_lamp] == ["信号灯"], m_lamp
    # 近名去重（括号前主体）：「林小雨（主角）」与「林小雨」是同一实体
    nm = merge_candidates({}, {"characters": [
        {"name": "林小雨", "role_tag": "主角", "appearance": "A", "aliases": []},
        {"name": "林小雨（主角）", "role_tag": "", "appearance": "B", "aliases": []},
    ]})["characters"]
    assert len(nm) == 1 and nm[0]["appearance"] == "A", nm

    # schema 形状（严格模式要求：required 覆盖全部属性、不许多余属性）
    for key in ("characters", "scenes", "props"):
        spec = ASSET_EXTRACT_SCHEMA["properties"][key]["items"]
        assert set(spec["required"]) == set(spec["properties"]), key
        assert spec["additionalProperties"] is False, key
    assert set(ASSET_EXTRACT_SCHEMA["required"]) == {"characters", "scenes", "props"}

    print("✓ asset_extract self-test 通过（场景去重 / 需出卡说话人 / 名册动作行匹配 / "
          "道具恒空 / 模型补空字段 / 模型独有追加 / 形状异常不抛 / "
          "道具陈设弃与 3 件上限 / 近名括号归一）")
    return 0


def main(argv: List[str] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="剧本三清单提取（库文件；--self-test 单跑判据）")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    return cmd_selftest(args) if args.self_test else 0


if __name__ == "__main__":
    sys.exit(main())