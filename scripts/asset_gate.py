#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# no-self-test：库文件，无独立 CLI；判据由 tests/test_asset_gate.py 与 studio_server.py --self-test 覆盖
"""asset_gate.py — 分镜前的资产清单锁定门与未登记引用校验（C-ASSET-GATE@1）。

职责边界（施工图 2.1.3 / 2.1.5）：
- 只读 `<project>/assets/.asset_list.json`，**不写盘、不发号、不改接线单**；
- 存量迁移与写盘只发生在 ``GET /api/assets/list``（T1 负责）；
- 返回形状为 ``Optional[Tuple[str, int]]``，
  调用方按既有的 409 / SSE error 分支处理。

为什么不在这里自动补登记：未登记实体没有图号，放行等于把一致性缺口推迟到出片前；
自动发号又会让「接线单唯一写入者 = 资产清单」这条不变量失效。因此这里只报错，
并给出「建议新增哪个图号」，让人回清单页补登记（R6-AC1 / R6-AC3）。
"""

import os
import re
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import drama_format  # noqa: E402  实体归一唯一来源（2.3.1）

#: `kind` → 生成分镜 plan 中对应的字段名与中文类别名。
_KIND_FIELDS = (
    ("characters", "character", "CHR", "角色"),
    ("scenes", "scene", "SCN", "场景"),
    ("props", "prop", "PRP", "道具"),
)

#: 清单 kind → 图号前缀（建议图号用）。
_KIND_PREFIX = {kind: prefix for _field, kind, prefix, _label in _KIND_FIELDS}

#: 清单 kind → 中文类别名（报错文案用）。
_KIND_LABEL = {kind: label for _field, kind, _prefix, label in _KIND_FIELDS}


def _load_list(project):
    """读清单真源。

    惰性导入 ``asset_list``：本模块的校验纯函数不依赖磁盘，只有这一处需要真源；
    这样也便于单测直接替换本函数（不复制 ``asset_list`` 的实现）。
    """
    import asset_list
    return asset_list.load_list(project)


def _migrate_view(project):
    """存量接线单的**内存迁移视图**（C-ASSET-LIST@1 (b)），不落盘。

    清单还没生成、但接线单已有条目时，用它判「存量项目是否已有资产」：
    迁移写盘只在 ``GET /api/assets/list`` 发生，本门只读。
    返回 ``(AssetList, bool, notes)``，形状由 ``asset_list.migrate_from_wiring`` 保证。
    """
    import asset_list
    return asset_list.migrate_from_wiring(project)


def asset_list_gate(project: str, ep: int) -> Optional[Tuple[str, int]]:
    """本集资产清单是否已确认锁定；未就绪返回 ``(中文原因, 409)``，放行返回 ``None``。

    注意（2026-11-21）：本函数的 409 不再用于阻断出分镜。分镜只绑定资产编号，
    清单为空/未锁定也照常生成。当前唯一调用方只把它当作「是否需要自动补锁定」的
    判断；返回值里的文案仅供日志/提示，不得再作为出分镜的前置门。

    判定（C-ASSET-GATE@1 (b)，含 R8-AC4 存量降级）：
    - 清单为空且接线单也无可迁移条目 → 409「还没有资产清单」；
    - 清单为空但接线单有条目 → 用 ``migrate_from_wiring`` 的**内存视图**判定
      （不写盘）：视图里本集已在 ``referenced_eps`` → 放行；否则 409「还没锁定」；
    - ``ep ∈ referenced_eps`` → ``None``；
    - 清单非空但本集未锁定 → 409「还没锁定」。

    只读：不触发存量迁移（迁移只发生在打开清单页的 ``GET``），不写任何文件。
    """
    import drama_format

    data = _load_list(project) or {}
    if not data.get("items"):
        migrated, ok, _notes = _migrate_view(project)
        if not ok or not (migrated or {}).get("items"):
            return ("还没有资产清单：先到「资产清单」步骤提取一次，再出分镜", 409)
        # 存量视图只用于判定，绝不回写：落盘归 GET /api/assets/list
        data = migrated

    try:
        ep_no = int(ep)
    except (TypeError, ValueError):
        ep_no = ep

    import asset_list
    locked = set(asset_list.referenced_eps(data))
    if ep_no in locked:
        return None
    return ("第 %s 集的资产清单还没锁定：先整理清单并点「确认锁定」，再出分镜" % ep_no, 409)


def registry_of(data: Mapping[str, Any]) -> List[Dict[str, str]]:
    """清单 → 未登记校验用的注册表（形状见 C-ASSET-GATE@1 (a)）。

    每条：``{"code", "kind", "name", "core", "aliases"}``，``aliases`` 用 ``|`` 连接。
    跳过缺图号 / 缺名称 / kind 不认识的行——这些行本来就不该出现在已校验的清单里，
    跳过不会误放行：它们不提供任何可匹配的 core。
    """
    out: List[Dict[str, str]] = []
    for item in (data or {}).get("items") or []:
        if not isinstance(item, Mapping):
            continue
        code = str(item.get("code") or "").strip()
        kind = str(item.get("kind") or "").strip()
        name = str(item.get("name") or "").strip()
        if not code or not name or kind not in _KIND_PREFIX:
            continue
        core = str(item.get("core") or "").strip()
        if not core:
            core = drama_format.entity_core(name)
        aliases = [str(a).strip() for a in (item.get("aliases") or [])
                   if str(a).strip()]
        out.append({
            "code": code,
            "kind": kind,
            "name": name,
            "core": core,
            "aliases": "|".join(aliases),
        })
    return out


def asset_stats(diagnostics: Mapping[str, Any]) -> Dict[str, Any]:
    """清单读取诊断 → 门禁可观测计数（只加字段，不参与任何判定）。

    计数口径：
    - ``parsed_rows``：清单解析出的可用条目数；
    - ``skipped_rows``：清单里被归一化丢掉的行数（原始条目 − 可用条目）；
    - ``matched`` / ``skipped``：分镜引用中解析到 / 解析不到的条数，
      由 ``reconcile_asset_references(stats=...)`` 填充，未过资产校验时保持 0。

    ``issue_codes`` 只描述清单读取状态：文件不存在 → ``asset.missing``；
    文件在但一条都解析不出来 → ``asset.list_unreadable``；正常（含合法空清单）→ 空。
    这样「解析坏了」与「真的没登记资产」在输出上可区分，而判定文案不变。
    """
    info = diagnostics or {}
    parsed = int(info.get("parsed_rows") or 0)
    state = str(info.get("list_state") or "ok")
    codes: List[str] = []
    if not parsed:
        if state == "unreadable":
            codes.append("asset.list_unreadable")
        elif state == "missing":
            codes.append("asset.missing")
    return {
        "registry_items": int(info.get("registry_items") or 0),
        "parsed_rows": parsed,
        "skipped_rows": int(info.get("skipped_rows") or 0),
        "list_state": state,
        "matched": 0,
        "skipped": 0,
        "skipped_names": [],
        "issue_codes": codes,
    }


def _max_code_no(registry: Sequence[Mapping[str, str]], kind: str, prefix: str) -> int:
    """该类别已占用的最大号段（含 `-S` 派生行，与 `asset_list.next_code` 同一口径）。

    `CHR-002-S1` 占的是 2 号段，下一条建议是 3；状态版不新占基态号，但占号段。
    """
    top = 0
    for item in registry:
        if str(item.get("kind") or "") != kind:
            continue
        code = str(item.get("code") or "").strip().upper()
        if not code.startswith(prefix + "-"):
            continue
        match = re.search(r"\d+", code)
        if match:
            top = max(top, int(match.group()))
    return top


def asset_reference_issues(plan: Mapping[str, Any],
                           registry: Sequence[Mapping[str, str]]) -> List[str]:
    """分镜方案里引用了清单未登记的实体 → 逐条硬错误（C-ASSET-GATE@1 (c)）。

    - 收集 ``characters / scenes / props`` 每项的 ``name``（strip 后非空）；
    - 匹配复用同文件的 ``_match_known``：core / name / alias 归一后**全等**比对，
      角色再试去掉群体实例后缀（灰衣弟子甲 → 灰衣弟子）；不做包含匹配，
      否则「林晚月」会被「林晚」放行（R6-AC2 的漏洞）；
    - 道具名被已登记场景名包含（紫竹 ⊂ 紫竹林）→ 复用 ``_scene_containing``
      视为场景环境元素，不要求新增图号；
    - 同一 ``(kind, core)`` 只报一条；顺序保持 characters → scenes → props；
    - 建议图号从**注册表**推算（本函数签名不带 project，保持纯函数）：
      取该类别已占最大号 + 依次递增，多个未登记不重复建议同一个号。

    返回 ``List[str]``，由调用方并入既有 ``issues``（硬错误通道，整份拒绝落盘）；
    本函数不补 ``end_frame``、不写盘、不登记清单。
    """
    if not plan:
        return []

    issues: List[str] = []
    seen = set()
    for field, kind, prefix, label in _KIND_FIELDS:
        next_no = _max_code_no(registry, kind, prefix)
        for raw in plan.get(field) or []:
            if isinstance(raw, Mapping):
                raw_name = raw.get("name")
            else:
                raw_name = raw
            name = str(raw_name or "").strip()
            if not name:
                continue
            core = drama_format.entity_core(name) or name
            if _match_known(name, kind, registry) is not None:
                continue
            if kind == "prop" and _scene_containing(name, registry) is not None:
                continue
            key = (kind, core)
            if key in seen:
                continue
            seen.add(key)
            next_no += 1
            suggest = "%s-%03d" % (prefix, next_no)
            issues.append(
                "分镜引用了未登记的%s「%s」；建议新增 %s：请先回「资产清单」补登记并锁定，"
                "再重新出分镜（分镜不会自动新增）" % (label, name, suggest)
            )
    return issues

_GROUP_SUFFIXES = ("之一", "之二", "甲", "乙", "丙", "丁", "戊", "己",
                   "一", "二", "三", "四", "五", "号")


def _entity_keys(item: Mapping[str, Any]) -> set:
    """注册表条目可匹配的归一核心名：core / name / 每个 alias。"""
    values = [item.get("core"), item.get("name")]
    values.extend(str(item.get("aliases") or "").split("|"))
    keys = set()
    for value in values:
        core = drama_format.entity_core(str(value or "").strip())
        if core:
            keys.add(core)
    return keys


def _strip_group_suffix(name: str) -> str:
    """群体实例后缀：灰衣弟子甲/乙 → 灰衣弟子（只用于角色匹配）。"""
    core = drama_format.entity_core(name) or name
    for suffix in _GROUP_SUFFIXES:
        if core.endswith(suffix) and len(core) > len(suffix) + 1:
            return core[: -len(suffix)]
    return ""


def _match_known(name: str, kind: str,
                 registry: Sequence[Mapping[str, str]]) -> Optional[Mapping[str, str]]:
    """按 core/name/alias 全等匹配；角色再试一次去掉群体实例后缀。"""
    core = drama_format.entity_core(name) or str(name or "").strip()
    if not core:
        return None
    for item in registry:
        if str(item.get("kind") or "") != kind:
            continue
        if core in _entity_keys(item):
            return item
    if kind == "character":
        stripped = _strip_group_suffix(name)
        if stripped:
            for item in registry:
                if str(item.get("kind") or "") != kind:
                    continue
                if stripped in _entity_keys(item):
                    return item
    return None


def _scene_containing(name: str,
                      registry: Sequence[Mapping[str, str]]) -> Optional[Mapping[str, str]]:
    """道具名被已登记场景名包含（紫竹 ⊂ 紫竹林）→ 场景环境元素，不是新道具。"""
    core = drama_format.entity_core(name) or str(name or "").strip()
    if len(core) < 2:
        return None
    for item in registry:
        if str(item.get("kind") or "") != "scene":
            continue
        scene_core = drama_format.entity_core(str(item.get("name") or ""))
        if scene_core and core in scene_core:
            return item
    return None


def reconcile_asset_references(plan: Mapping[str, Any],
                               registry: Sequence[Mapping[str, str]],
                               stats: Optional[Dict[str, Any]] = None
                               ) -> Tuple[List[str], List[str]]:
    """分镜资产引用契约：优先按 ``ref``（图号）解析，旧稿才按名字兼容解析。

    契约（一步到位，不再事后建议新增图号）：
    - ``ref`` 在清单里且 kind 对 → 放行，``name`` 归一为清单标准名；
    - ``ref`` 不在清单 / kind 对不上 → 真错误；
    - 没有 ``ref``（旧稿或模型漏填）→ 按 core/name/alias 解析并回填 ``ref``；
      角色再试去「甲/乙/丙/丁」等群体实例后缀，归并到已登记群体；
    - props 名被已登记场景名包含 → 归并到场景并从 props 移除；
    - 解析不到 → 真错误，文案要求「只引用清单里的资产，或回资产清单重新提取」。
    同一 (kind, ref) 只保留一条，避免甲乙两行把同一图号写两遍。

    返回 ``(issues, warnings)``；本函数会原地修正 plan 的 ref/name/去重，调用方在
    issues 非空时整份拒绝，修正随 plan 一起丢弃。

    ``stats``（可选）只做观测：原地累加 ``matched``（引用解析到的条数）、
    ``skipped``（解析不到的条数）与 ``skipped_names``；不传时行为与改动前逐字一致。
    """
    issues: List[str] = []
    warnings: List[str] = []
    by_code = {str(item.get("code") or ""): item for item in registry}

    def _count(hit: bool, label: str, name: str) -> None:
        if not isinstance(stats, dict):
            return
        key = "matched" if hit else "skipped"
        stats[key] = int(stats.get(key) or 0) + 1
        if not hit:
            stats.setdefault("skipped_names", []).append("%s「%s」" % (label, name))

    for field, kind, _prefix, label in _KIND_FIELDS:
        entries = plan.get(field)
        if not isinstance(entries, list):
            continue
        kept = []
        seen_refs = set()
        for raw in entries:
            if not isinstance(raw, Mapping):
                kept.append(raw)
                continue
            item = dict(raw)
            name = str(item.get("name") or "").strip()
            ref = str(item.get("ref") or "").strip()

            hit = by_code.get(ref) if ref else None
            if ref and (hit is None or str(hit.get("kind") or "") != kind):
                _count(False, label, ref)
                issues.append(
                    "分镜引用了资产清单里没有的%s图号「%s」；请让分镜只引用清单里的图号，"
                    "或回「资产清单」重新提取后再出分镜" % (label, ref))
                kept.append(item)
                continue

            if hit is None:
                hit = _match_known(name, kind, registry)

            if hit is not None:
                code = str(hit.get("code") or "")
                standard = str(hit.get("name") or "")
                _count(True, label, name or code)
                if name and name != standard:
                    if _strip_group_suffix(name) == (drama_format.entity_core(standard) or standard):
                        warnings.append(
                            "「%s」已归并到群体%s「%s」（%s），共用一张群体图，不新增图号（不拦截）"
                            % (name, label, standard, code))
                    else:
                        warnings.append(
                            "「%s」已按清单标准名归一为「%s」（%s）（不拦截）"
                            % (name, standard, code))
                item["ref"] = code
                item["name"] = standard
                if code in seen_refs:
                    warnings.append(
                        "「%s」与同一图号 %s 的其它条目合并，只保留一条（不拦截）"
                        % (standard, code))
                    continue
                seen_refs.add(code)
                kept.append(item)
                continue

            if kind == "prop":
                scene = _scene_containing(name, registry)
                if scene is not None:
                    _count(True, label, name)
                    warnings.append(
                        "「%s」是场景「%s」（%s）里的环境元素，已归并到场景，不新增道具（不拦截）"
                        % (name, str(scene.get("name") or ""), str(scene.get("code") or "")))
                    continue

            _count(False, label, name)
            issues.append(
                "分镜引用了资产清单里没有的%s「%s」；请让分镜只引用清单里的资产，"
                "或回「资产清单」重新提取后再出分镜" % (label, name))
            kept.append(item)
        if kept != entries:
            plan[field] = kept

    # 镜头主体（build_h3 的图号绑定键）：图号直接放行；旧稿写人名时按清单回填。
    shots = plan.get("shots")
    if isinstance(shots, list) and registry:
        codes = {str(item.get("code") or "") for item in registry}
        bound = {}
        for shot in shots:
            if not isinstance(shot, Mapping):
                continue
            subject = str(shot.get("subject") or "").strip()
            if not subject or subject in codes:
                continue
            hit = None
            for kind in ("character", "scene", "prop"):
                hit = _match_known(subject, kind, registry)
                if hit is not None:
                    break
            if hit is not None:
                code = str(hit.get("code") or "")
                standard = str(hit.get("name") or "")
                shot["subject"] = code
                _count(True, "镜头主体", subject)
                entry = bound.setdefault((code, standard), {"origins": [], "nos": []})
                if subject not in entry["origins"]:
                    entry["origins"].append(subject)
                entry["nos"].append(str(shot.get("no") or "?"))
            else:
                _count(False, "镜头主体", subject)
                issues.append(
                    "镜头 %s 的主体「%s」在资产清单里找不到；请改成清单图号或清单标准名"
                    % (shot.get("no") or "?", subject))
        for (code, standard), entry in bound.items():
            warnings.append(
                "镜头主体「%s」已按清单绑定为 %s「%s」（共 %d 镜）（不拦截）"
                % ("、".join(entry["origins"]), code, standard, len(entry["nos"])))

    return issues, warnings