# -*- coding: utf-8 -*-
# no-self-test：库文件，判据由 tests/test_script_refine.py 与 studio_server.py --self-test 覆盖
"""人工意见驱动的精修层（上游 sd-script-engine 阶段④F，去掉圆桌前置）。

纯消息拼装，不 import studio_server（避免循环依赖）。

与上游的口径差异：上游的精修由「五席圆桌评审 + 用户授权 REFINE_OR_REWRITE」触发，
输入是评审返修清单；这里没有 AI 评审——审核是给人看的，用户读完正文自己写意见，
所以返修清单换成用户手填的意见原文。其余不变：一次只出一个正式版本，改完即停；
权威顺序里用户意见排最后，与原作或锁定上游冲突时以上游为准，并把冲突写进
revision_notes，不得静默忽略。
"""

import json
from typing import Any, Dict, List, Optional

import episode_plan
import prompt_rules

STAGE = "script_refine"
# 意见是塞进提示词的正文，不是日志字段：给个上限，避免一次粘贴整篇小说当意见。
NOTES_MAX_CHARS = 4000


def split_notes(notes: Any) -> List[str]:
    """把用户填的一坨意见按行拆成条目，供 revision_notes 逐条回话。

    空行与纯空白行丢掉；顺序保留（用户的排序就是他的优先级）。
    """
    text = notes if isinstance(notes, str) else str(notes or "")
    return [line.strip() for line in text.splitlines() if line.strip()]


def refine_messages(*, name: str, ep: int, script_text: str,
                    analysis: Optional[Dict[str, Any]], notes: str,
                    plan_item: Optional[Dict[str, Any]], source_text: str,
                    target_duration: Any = None,
                    project_context: Optional[List[str]] = None,
                    mode: str = episode_plan.PLAN_MODE_ADAPTED) -> List[Dict[str, str]]:
    """精修的 system + user（上游 §4.1 固定阅读顺序 + §4.3 意见权威边界）。

    输出是一份完整的新版净稿 JSON（与第一阶段净稿同构）+ revision_notes：
    没执行的意见必须在 revision_notes 里写明冲突事实与替代处理，不得静默忽略。

    ``mode=faithful``：权威顺序里去掉「锁定分集规划」的戏剧承诺层，只保留
    原文事实 > 人物表/IP > 当前剧本 > 用户意见；意见只能改转写形态。
    """
    faithful = mode == episode_plan.PLAN_MODE_FAITHFUL
    items = split_notes(notes)
    numbered = "\n".join("%d. %s" % (i + 1, item) for i, item in enumerate(items))
    parts = [
        "剧目名称：《%s》\n精修集号：第 %d 集\n触发依据：用户读完当前剧本后手写了修改意见"
        % (name, int(ep)),
    ]
    if faithful:
        parts.append(
            "【权威顺序（冲突时逐级服从，不得颠倒）】\n"
            "原小说事实 > 锁定IP与人物表 > 当前剧本 > 用户意见。"
            "忠实转写模式下用户意见只有两种合法用途：指出转写形态问题"
            "（动作行措辞、场景头推导、说话人标注、括号注）；暴露与原文的冲突。"
            "要求改动逐字保留的原文对白、要求增删情节单元、要求新增反转/钩子的意见，"
            "一律不执行，并在 revision_notes 里写明与原文的冲突。")
    else:
        parts.append(
            "【权威顺序（冲突时逐级服从，不得颠倒）】\n"
            "原小说事实 > 锁定IP与人物表 > 锁定故事圣经 > 锁定分集规划 > 当前剧本 > 用户意见。"
            "用户意见只有三种合法用途：指出正文里他认为不成立的地方；提出不改变上游事实的"
            "修改目标；暴露需要返回上游的真实冲突。要求新增来源没有的核心反转/身份/证据/救援、"
            "要求人物违反锁定IP换取即时爽感、要求取消分集已锁定的局部兑现或钩子的意见，"
            "一律不执行，并在 revision_notes 里写明冲突的上游事实与替代处理。")
    # faithful 模式不把戏剧契约当承诺：plan_item 只作来源区间事实块。
    if plan_item and faithful:
        spans = plan_item.get("source_spans") if isinstance(plan_item, dict) else []
        span_lines = "\n".join(
            "  - 第 %s 章 第 %s-%s 行" % (span.get("chapter"), span.get("start_line"),
                                        span.get("end_line"))
            for span in (spans or []) if isinstance(span, dict)) or "  - （无来源区间）"
        parts.append("【本集锁定来源区间（转写范围，不得跨集）】\n"
                     "标题：%s\n%s" % (str(plan_item.get("title") or "（未填）"), span_lines))
    elif plan_item:
        parts.append("【锁定分集卡（本集承诺，不得取消）】\n"
                     + json.dumps(plan_item, ensure_ascii=False, indent=2))
    if project_context:
        parts.extend(project_context)
    parts.append("【本集原著证据（事实真源，新增内容只能从这里来）】\n" + source_text)
    parts.append("【当前剧本正文（精修基底：未被意见点名的场次与台词逐字保留）】\n" + script_text)
    if isinstance(analysis, dict) and analysis:
        parts.append("【当前审稿层·出处台账（供核对，新版台账由下一阶段重补）】\n"
                     + json.dumps(analysis, ensure_ascii=False, indent=2))
    parts.append("【用户修改意见（本次只处理这些；简单意见局部精修，牵动因果的可整场重写）】\n"
                 + (numbered or "（用户没有填写意见）"))
    parts.append("【输出要求】输出完整的新版净稿 JSON（结构与第一阶段净稿相同），"
                 "另带 revision_notes 数组：与上面的意见逐条对应，每条写明「已改什么」"
                 "或「为什么没改」；没改的必须写明冲突的上游事实与替代处理。"
                 "一次只出这一个正式版本，改完即停，等用户重新审核。")
    return [
        {"role": "system",
         "content": prompt_rules.script_refine_system_prompt(target_duration, mode=mode)},
        {"role": "user", "content": "\n\n".join(parts)},
    ]
