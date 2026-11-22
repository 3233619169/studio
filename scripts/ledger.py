#!/usr/bin/env python3
"""ledger.py — 短剧改编进度台账（纯标准库）

逐章输入时，解决「跨章失忆」：已处理到第几章、已交付多少集、埋了哪些伏笔没收、
人物表有没有更新、距离上次爆点几集了。

台账是纯 JSON，模型可以直接读改写；脚本只负责需要算数的部分。
漏字段脚本会按默认骨架兜底，JSON 损坏会报出「第几行第几列」，不会甩 Traceback。

用法：
    # 初始化（每个项目一次）。每集原文容量仅作提示，不决定分集
    python ledger.py init --project ./我的项目 --name 退婚

    # 总字数只记录来源规模，不会反算总集数；
    python ledger.py init --project ./我的项目 --name 退婚 --total-chars 400000

    # 每章处理前查询台账状态与容量提示；集号/切点依据语义分集计划
    python ledger.py plan --project ./我的项目 --new-chapter 3 --chapter-chars 3120

    # ①+② 一条命令：读台账 + 提示本章对白容量 + 给出下一集序号（不自动分配章节）
    python ledger.py preflight --project ./我的项目 --chapter 3

    # 每次新会话开场先看这个（输出极简，专供模型读）
    python ledger.py status --project ./我的项目

    # 被打断／上下文被压缩之后，只问一条「下一步做什么」（只看磁盘产物，不复述已完成的活）
    python ledger.py next --project ./我的项目

    # 交付前核对：台账记录的集 vs 实际写出的剧本文件
    python ledger.py verify --project ./我的项目

    # ③ 证据表骨架：台词逐字出处自动定位，只把判断位（意图/节拍/事实）留给你填
    python ledger.py fill --project ./我的项目 --episode 7

    # 这一集写完了，一条命令把台账改完（不用手改大 JSON）
    python ledger.py record --project ./我的项目 --episode 7 --chapter 12 --chapter-chars 3120 \
        --events "祠堂撕婚·叶飞亮剑" --emotion-beat "8|反杀·高潮|旁观者喊出招式名"

    # 同一条命令顺手收尾（出人物表 + 六道门只查本集）——省掉两条命令，判据一条没少
    python ledger.py record --project ./我的项目 --episode 7 --verify

    # 原著某一章改了：打标，并列出哪些已写完的集需要重跑保真门禁
    python ledger.py revise --project ./我的项目 --chapter 7 --note 改了撕婚书的动机
    python ledger.py revise --project ./我的项目 --chapter 7 --clear   # 重核过后撤销

    # 某条 FAIL 确实要故意越门：把理由写进台账（唯一合法越门通道；批量无视 WARN 的开关不存在）
    python ledger.py waive --project ./我的项目 --code h3.lock --episode 7 --reason "本集先交草图，成片前重编译"
    python ledger.py waive --project ./我的项目 --list      # 看现在豁免了哪几条
    python ledger.py waive --project ./我的项目 --undo --code h3.lock --episode 7

    python ledger.py --self-test
"""

import argparse
import copy
import glob
import json
import os
import re
import shutil
import sys
import time

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prompt_grammar as _pg   # noqa: E402  派生图纪律的唯一写法（不在这里重述）

BEAT_INTERVAL = 9          # 每 9 集左右应有一个中爆点
# 打印给用户的命令一律用脚本自己的绝对目录：相对 `scripts/x.py` 在别的 CWD 下粘进去就是 FileNotFound
HERE = os.path.dirname(os.path.abspath(__file__))


def cmd_of(script):
    """<技能目录>/scripts/<script>，带空格也不拆。"""
    return f'python "{os.path.join(HERE, script)}"'
DEFAULT_CPE = 3000         # 非约束性来源容量提示；集数与切点由语义分集计划决定
EMPTY = {"project": "", "source": "", "total_chars": 0,
         "chars_per_episode": 0, "chapters": [], "episodes_done": [],
         "big_beats": [], "characters": [], "foreshadows": [],
         "open_questions": [], "emotion_beats": [],
         "must_keep_scenes": [], "outfit_events": [], "refs_read": []}


class LedgerBroken(Exception):
    """台账 JSON 损坏。message 已是可读中文，调用方直接打印即可，不要再抛栈。"""


def char_names(d):
    """characters 支持字符串或 {name,...} 对象，统一取名字。"""
    out = []
    for c in d.get("characters", []):
        n = c.get("name") if isinstance(c, dict) else c
        if n:
            out.append(str(n))
    return out


def _i(x):
    """台账是模型手写的：脏值（空、乱码、中文数字）一律当 0，不能让 status 崩。"""
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def _ints(seq):
    out = set()
    for x in seq or []:
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            pass
    return out


def _junk(seq):
    """seq 里读不出整数的条目：脏值不能静默丢（丢了就是「第 12 集没写完」被当成写完），要报出来。"""
    out = []
    for x in seq or []:
        try:
            int(x)
        except (TypeError, ValueError):
            out.append(x)
    return out


def revised_chapters(d):
    """被标过修订的源章条目（revise 子命令写入 revised_at / revise_note）。"""
    return [c for c in d.get("chapters", [])
            if isinstance(c, dict) and c.get("revised_at") and _i(c.get("num")) > 0]


def stale_episodes(d):
    """源章改过之后，哪些「已写完」的集需要重跑保真门禁。

    一集吃的是原著里一段连续的章节，所以第 N 章一改，章号 ≥ N 的章节所属已完成集
    一律重核——这里只打标提示，不做逐条 STALE 传播链。
    """
    done = _ints(d.get("episodes_done"))
    stale = set()
    for r in revised_chapters(d):
        rn = _i(r.get("num"))
        for c in d.get("chapters", []):
            if not isinstance(c, dict) or _i(c.get("num")) < rn:
                continue
            ep = _i(c.get("episode"))
            if ep in done:
                stale.add(ep)
    return stale


def report_revisions(project, d, just=None):
    """把修订标记的影响面打成可复制的命令；没有标记时一声不响。

    just=<章号> 时不再重复该行头部（revise 自己已经回显过刚打标的章）。
    """
    rev = revised_chapters(d)
    if not rev:
        return
    heads = [r for r in rev if _i(r.get("num")) != just]
    for r in heads[:5]:
        note = f" · {r['revise_note']}" if r.get("revise_note") else ""
        print(f"⚠ 源章修订：第 {r['num']} 章原文已改（{r['revised_at']}{note}）")
    if len(heads) > 5:
        print(f"  …另有 {len(heads) - 5} 章带修订标记")
    stale = sorted(stale_episodes(d))
    if not stale:
        print("  受影响已完成集：无（这些章之后还没有写完的集，按新稿往下写即可）")
        return
    eps = "、".join(str(n) for n in stale[:8]) + ("…" if len(stale) > 8 else "")
    print(f"  受影响已完成集：第 {eps} 集——剧本与 fidelity 清单可能还在引旧稿")
    print(f"  先确认台账 source_file 指向的章节文本已换成新稿，再逐集重核："
          f"{cmd_of('check_fidelity.py')} --project {project} --episode {stale[0]}")
    print("  ⛔ 核不过就按新稿改剧本和清单；删 source_quote、清空 source_file、"
          "改检查口径都是蒙混")
    print(f"  重核过后按章撤销标记："
          f"{cmd_of('ledger.py')} revise --project {project} --chapter <章号> --clear")


def path_of(project):
    return os.path.join(project, "ledger.json")


MARKER = "ledger.json"


def find_project(start=None):
    """从 start（默认当前目录）逐级向上找带 ledger.json 的目录 → 项目根，找不到返回 ""。

    `ledger.json` 就是项目根标记：它由 init 铺、被所有门禁当输入，比任何目录名都可靠。
    有了这条，模型在项目子目录里、或把路径写深了一层，也能被指回同一个项目——
    而不是「找不到台账 → 再建一个项目」，那正是资产重复提取的入口。
    """
    d = os.path.abspath(start or os.getcwd())
    if os.path.isfile(path_of(d)):
        return d
    while True:
        parent = os.path.dirname(d)
        if parent == d:
            return ""
        d = parent
        if os.path.isfile(path_of(d)):
            return d


def name_key(text):
    """书名归一：去空白与常见标点、大小写统一。「古神塔」+「古神塔 」+「古神·塔」算同一本。"""
    return re.sub(r"[\s\-_·\.。，,、:：!！?？()（）\[\]【】]+", "", str(text or "")).lower()


def _is_boundary(d):
    """走到这里就不要再往上扫：文件系统根、用户主目录、系统临时目录都是「别人家的项目」边界。

    少了这条，自检/试跑会在 /tmp 的兄弟目录里认出「同名项目」，把无关的临时项目当成
    同一本书——误报比漏报更糟，模型会照着错的续跑命令走下去。
    """
    import tempfile
    real = os.path.realpath(d).lower()
    if os.path.dirname(real) == real:
        return True                       # 盘根/根目录
    stops = [os.path.realpath(os.path.expanduser("~")).lower(),
             os.path.realpath(tempfile.gettempdir()).lower(),
             os.path.join(os.path.expanduser("~"), "AppData").lower()]
    if real in stops:
        return True
    base = os.path.basename(real)
    return base in ("tmp", "temp", "var", "users", "home", "appdata", "desktop", "downloads")


def nearby_projects(anchor, levels=3, depth=2):
    """锚点目录往上 `levels` 层、每层往下 `depth` 层里所有带台账的目录。

    限定「近邻」是因为真实形态就是这样：一个会话一个工作目录，书名同为《古神塔》的
    `chats/<日期>/new-chat-N/<书名>` 会一个接一个冒出来。全库扫描既慢又会把无关项目拖进来。
    """
    found, seen = [], set()
    cur = os.path.abspath(anchor)
    for _ in range(levels + 1):
        if cur and not _is_boundary(cur):
            pats = [os.path.join(cur, *(["*"] * lv)) for lv in range(1, depth + 1)]
            for pat in pats:
                try:
                    for hit in glob.glob(os.path.join(pat, MARKER)):
                        root = os.path.dirname(hit)
                        real = os.path.abspath(root)
                        if real not in seen:
                            seen.add(real)
                            found.append(real)
                except (OSError, ValueError):
                    continue
        parent = os.path.dirname(cur)
        if parent == cur or _is_boundary(parent):
            break
        cur = parent
    return found


def ledger_name(project):
    """读台账里的书名；读不出来返回 ""（坏台账由各自的门点名，这里不越权报错）。"""
    try:
        with open(path_of(project), encoding="utf-8") as f:
            return str(json.load(f).get("project") or "")
    except (OSError, ValueError):
        return ""


def same_book(anchor, want_name):
    """近邻里同名的已有项目 → [(路径, 书名, 已完成集数)]。key 归一后比对，空格标点差不都算同本。"""
    key = name_key(want_name)
    if not key:
        return []
    out = []
    for p in nearby_projects(anchor):
        if os.path.abspath(p) == os.path.abspath(anchor):
            continue
        nm = ledger_name(p)
        if name_key(nm) == key:
            try:
                done = len(json.load(open(path_of(p), encoding="utf-8")).get("episodes_done") or [])
            except (OSError, ValueError):
                done = -1
            out.append((p, nm, done))
    return out


def no_ledger(project):
    """没有台账是所有子命令的共同下场——文案统一，且必须带下一条能直接跑的命令。

    先找「同名的老项目」再劝人 init：新会话换一个工作目录跑同一本书时，
    直接 init 会重建台账、重提资产，前面几集的进度与图号全丢——这是真丢过东西的路径。
    """
    up = find_project(project)
    if up:
        print(f"✗ {os.path.abspath(project)} 里没有台账，但上级目录有项目根：{up}", file=sys.stderr)
        print(f"    续跑它就行：{cmd_of('ledger.py')} next --project \"{up}\"", file=sys.stderr)
        return
    base = os.path.basename(os.path.abspath(project).rstrip(os.sep))
    hits = same_book(project, base)
    where = os.path.abspath(path_of(project))
    if hits:
        print(f"✗ 没有台账：{where} 不在。但附近有同名项目——"
              f"多半是上一个会话写的同一本书，别在这里重建：", file=sys.stderr)
    else:
        # 目录名和书名常常不一致（`项目1` 装《古神塔》），再按近邻台账的进度提示一次
        hits = [(p, ledger_name(p), -1) for p in nearby_projects(project, levels=2, depth=1)
                if ledger_name(p)][:3]
        if not hits:
            print(f"✗ 没有台账：{where} 不在。先建：", file=sys.stderr)
            print(f"    {cmd_of('ledger.py')} init --project \"{os.path.abspath(project)}\" --name <书名>",
                  file=sys.stderr)
            return
        print(f"✗ 没有台账：{where} 不在。附近有带台账的项目，先确认不是要续跑它们：",
              file=sys.stderr)
    for p, nm, done in hits[:3]:
        tail = f"（已完成 {done} 集）" if done >= 0 else ""
        print(f"    · {p} —— 《{nm}》{tail}", file=sys.stderr)
        print(f"      续跑它：{cmd_of('ledger.py')} next --project \"{p}\"", file=sys.stderr)
    print(f"    确实是新书（同名另一本/重开一卷）才建："
          f"{cmd_of('ledger.py')} init --project \"{os.path.abspath(project)}\" --name <书名>",
          file=sys.stderr)


def _fill_defaults(data, template):
    """按 EMPTY 递归补齐缺失/为 None 的字段（手工编辑最容易漏字段）。"""
    for k, v in template.items():
        if k not in data or data[k] is None:
            data[k] = copy.deepcopy(v)
        elif isinstance(v, dict) and isinstance(data[k], dict):
            _fill_defaults(data[k], v)


def load(project):
    """读台账。缺字段按 EMPTY 兜底补齐；JSON 损坏抛 LedgerBroken（可读中文，不抛栈）。

    台账是模型手工编辑的纯 JSON，漏字段、漏逗号是常态而不是异常——
    这里兜住，保证新会话第一步 `status` 永远看到的是状态而不是 Traceback。
    """
    p = path_of(project)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise LedgerBroken(
            f"台账 JSON 损坏：第 {e.lineno} 行第 {e.colno} 列，{e.msg}。"
            f"请修复 {p} 后重跑（改前建议先备份一份）。")
    if not isinstance(data, dict):
        raise LedgerBroken(f"台账根节点应是对象 {{...}}，实际是 {type(data).__name__}。请检查 {p}。")
    _fill_defaults(data, EMPTY)
    # 顶层数字字段：模型常写成 "3000" / null，不 coerce 的话 repair_config 的 <=0 比较和 : , 格式化都会抛栈
    for k in ("total_chars", "chars_per_episode"):
        data[k] = _i(data.get(k))
    data.pop("target_episodes", None)
    # 章节条目与伏笔条目也逐字段兜底
    for ch in data.get("chapters", []):
        if isinstance(ch, dict):
            ch.setdefault("num", 0)
            ch.setdefault("title", "")
            ch.setdefault("chars", 0)
            ch.setdefault("episode", 0)
            ch.setdefault("events", "")
            for nk in ("num", "chars", "episode"):
                ch[nk] = _i(ch.get(nk))
    for fs in data.get("foreshadows", []):
        if isinstance(fs, dict):
            fs.setdefault("planted_ch", 0)
            fs.setdefault("text", "")
            fs.setdefault("resolved_ep", None)
            fs["planted_ch"] = _i(fs.get("planted_ch"))
    return data


def save(project, data):
    os.makedirs(project, exist_ok=True)
    data.pop("target_episodes", None)
    with open(path_of(project), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def repair_config(project, data):
    """Restore the non-binding source capacity hint without inferring episode cuts."""
    changed = False
    if not data.get("chars_per_episode"):
        data["chars_per_episode"] = DEFAULT_CPE
        changed = True
        print(f"⚠ chars_per_episode 来源容量提示为空/0，已按默认 {DEFAULT_CPE:,} 字补上（不决定分集）")
    if changed:
        save(project, data)


STYLE_TMPL = """# 03-画风锁

> **怎么用**
> 1. **先问用户选影像基底**（3D CG / 2D 手绘 / 水墨二维 / 真人实拍），用户点头才往下写；基底一换，全部资产重出
> 2. **基底定了卡就定了**：按 `references/style-cards.md` §一 1.1 的唯一映射拿卡（K01–K05，卡名逐字用原型名），再按题材挑一组参数组（P01–P14），写成「K0x 原型名（参数组 Pxx）」；基底与卡不配对 `check_delivery` 直接 FAIL
> 3. 槽 3/4/6/8 填**区间**（全片共用），单镜才取具体值，取值必须落在区间内
> 4. **资产图画风句**与 **STYLE 块**分两段写：资产句只给白底图（深景深/明亮均匀/无雾），STYLE 块只给 H3 镜头（可浅景深/侧逆光/体积光）；两段禁止互相复制
> 5. 画风锁一旦定稿就别再改——改一次等于全部角色重出图（换参数组不算换卡，母图可不重出）

## 影像基底与画风卡（先定这两项）

- 影像基底：待定（3D CG / 2D 手绘 / 水墨二维 / 真人实拍；必须由用户确认）
- 画风卡：待定（K01–K05 之一 + 参数组，写法如「K01 3D 国漫半写实（参数组 P01）」，见 `references/style-cards.md` §一）

## 资产图规格（§〇，必守）

- 纯白底 `#FFFFFF`：背景干净均匀、平铺无过渡，主体孤立，画面只保留主体（这是验收标准；写进**中文**提示词时转成正向句，豆包不吃"无……"）
- 比例：角色母图 **3:4 · 1536×2048** ｜ 场景母版与九宫格 **16:9 · 2048×1152** ｜ 四格板与道具 **1:1** ｜ 帧锚严格 16:9
- 短边 ≥768（本项目画质线；官方输入图宽高 [256, 5760]、单张 ≤30 MB）、PNG、零文字零水印
- **母图光照：柔和正面光（偏镜头轴 20°，光比 1:2），不要侧逆光**——侧逆光金边只写进 H3 镜头
- 主体占画面 55-65%，脸占画面上 1/3

## 11 槽位

| # | 槽位 | 取值 |
|---|---|---|
| 1 | 成像底层 |  |
| 2 | 形体骨相 |  |
| 3 | 影调光比 | 全片区间： |
| 4 | 色彩命题 |  |
| 5 | 空气介质 |  |
| 6 | 光学镜头 | 全片区间： |
| 7 | 材质响应 |  |
| 8 | 运动节奏 | 全片区间： |
| 9 | 特效语言 |  |
| 10 | 参考图声明 | 只锁： / 不锁： |
| 11 | 针对性禁项 |  |

## 资产图画风句（白底角色/道具图专用）

> 只写画风参数，不写姿态/表情/战损。必须是：深景深、边缘到边缘清晰、明亮均匀曝光、柔和正面光（1:2.5）；禁雾气/颗粒/柔焦/bokeh/投影/浅景深。场景母版可保留空气项。

```
待填
```

## STYLE 块（H3 镜头专用）

> 只给 H3 段首用，可以写侧逆光/轮廓光/薄雾/浅景深；不要贴进资产提示词。

```
待填
```
"""

WIRING_TMPL = f"""# 04-素材接线单

素材形态：M1

资产契约：v2

> 资产契约 v2（新建项目默认）：场景九宫格 3×3 **共 9 格**、`lock_ref: on|off`、焦段统一 50mm。
> 机检按这行判「新稿」——删了它，九宫格缺格只会 WARN、不会 FAIL（见 asset-prompts §三）。

> **怎么用**
> 0. **交付首行必声明素材形态**（`素材形态：M0 / M1 / M2`，M1 默认）——机检会查这一行
> 1. 每定一个角色 / 场景 / 道具 / 固定群像，先在图号台账登记 `CHR-` / `SCN-` / `PRP-` / `GRP-`，同一图号全剧只指同一个东西
> 2. 要锁音色的主角，另登一条 `VOICE-`（每次投喂最多 3 条音频）
> 3. 每集写分镜时，按**该段实际投喂顺序**填「每段投喂清单」，不要只写一份全局表
> 4. 每集在「①c 参考图档位」声明 R1/S1 或升级档（R2/S2），写明触发原因
> 5. `conditions` 顺序必须等于提示词里的 Image 顺序——脚本查不到，投喂前人工核

## 〇 素材形态（交付首行，先声明再动手）

| 形态 | 什么情况 | 一致性靠什么 |
|---|---|---|
| **M0 纯提示词** | 用户没有图、不要图号 | 文字锁：外观描述块每处复述 |
| **M1 编号占位**（默认） | 用户自己拿提示词去平台跑图，图不回传 | 编号 + 本接线单 |
| **M2 已入库** | 用户把图交回来了 | 图像级核验 |

**铁律**：不索要图片 · 不因缺图阻塞 · 不写不存在的图号 · 不声称"已核验"而实际没见过图 · 每次交付首行声明形态。

## ① 图号台账

| 图号 | 名称 | 用途 | 状态 | 别名 | 备注 | 只控制什么 | 不控制什么 |
|---|---|---|---|---|---|---|---|

> 前面 5 格位置固定（第 5 格别名被装配器读取）；「只控制什么 / 不控制什么」固定追加在末尾。
> 这两列按类型给默认值（角色锁脸/发型/服制，场景锁空间/物件/光源，道具锁外观/材质/尺寸，
> 群像锁统一制式/人数带），条目上写了就按写的算。旧六列台账保存一次会自动补列。

## ①b 音色锚（每次投喂 ≤3 条音频，只给主角/关键反派）

| 编号 | 角色 | 文件 | 音色词（≤8 词） | 状态 |
|---|---|---|---|---|

> 锚音频 = 全剧唯一声线，**定稿后不重录**；换一条就等于换人。配角不建锚，只写文字音色。

## ①c 参考图档位（每集一行，默认 R1 / S1）

| 集 | 角色档 | 场景档 | 触发原因 |
|---|---|---|---|
| 1 | R1 | S1 | 默认 |

> 档位定义（详见 `references/asset-prompts.md`）：
> 角色档 **R1** = 母图 ×1（默认）；**R2** = +3/4 侧脸单图（打戏集 / 侧面背面镜头占比高时升）
> 场景档 **S1** = 母版 ×1（默认）；**S2** = +反打或俯瞰视图（本集有反打、高机位、追逐走位镜头时升）
> 升级图必须与主图**同源产出**（{_pg.derive_clause("本资产", "upgrade")}）；场景升级图的固定物件位置与母版**逐字一致**；
> Role 行写明分工（如「Image 2 只提供侧脸结构 / 只提供空间布局，不提供光照」）。

## ② 每段投喂清单（按段写，顺序会变）

| 顺序 | 图号 | 名称 | 控制什么 | 不控制什么 | 该挂哪张 |
|---|---|---|---|---|---|
| Image 1 |  |  |  |  |  |

## ③ 缺图降级

未出图的素材：把该主体的参考图降级为文字描述写进 `<Subject N>` 定义行，不要写假的 Image 行。
"""

PEOPLE_TMPL = """# 人物提示词（所有角色都写在这一个文件里）

> **怎么用 —— 每加一个角色，把最下面「角色块」整段复制一次**
> 1. 标题写成 `## 角色：名字`，名字必须和剧本里的说话人**一字不差**（机检靠它认人）
> 2. **标题下面第一行写「原文依据」**：原著写了这个人长什么样就摘原文（带章号，写清哪几项照原文），
>    没写才写「原著无外形描写，按画风卡 K0x 默认骨相补全」——**原文 > 参考图 > 卡默认**（asset-prompts §一之三）
> 3. 填「锚定三件套 + 发型锚」再填「外观 10 项」——原文写过的项照原文摘，**剩下的项才套卡的默认**；
>    锚定年纪/性别/体型/发型，脸和头发才不会跨集被模型自我发挥
> 4. 填「服装 6 项」，十项都要写；服装必须写**长度**（及踝/过膝/短打）；缺哪项，脸就漂哪项
> 5. 「四格板提示词」**整块自包含**：画风句、发型锚、外观 10 项、服装 6 项都已写死在块里——把示例角色换成你自己的
>    逐项改写后**整块复制**去豆包，不用从别的文件拼；比例选 **1:1**，
>    出 2048×2048 四格纯图板；画面里只有同一个角色、恰好四格、没有第五个人（只有第 1 格有脸）。生图词只写中文，不出英文版
> 6. 挑一张满意的当参考图，用「母图提示词」出 **3:4 · 1536×2048 · 纯白**母图 —— **这张才是投给 H3 的**；
>    母图块同样自包含。**两段块首的画风句跟着画风锁走**：`03-画风锁.md` 换了卡或参数组，就把两块的画风句
>    整句换成新的「资产图画风句」——贴资产句，**永远不要贴 STYLE 块**
> 7. 「英文外观锁」是 H3 正文的**唯一真源**：`subject_definitions` 从它逐字复制，一个字不改；
>    上面的中文外观/服装段从它回译。改外观只改这段英文，中文跟着改。**必须含发型与左右标记**
>    （左右以角色自身为准，并写观察者视角对照）
> 8. 「H3 音色句」填一句英文（音色·语速·气质）——装配器按小标题抽它，一个项目只填一次
> 9. 填「音色」，把 `CHR-001`、`VOICE-001` 登记进 `04-素材接线单.md`
>
> **小标题不许改字**：`### 英文外观锁（Appearance Lock）`、`### H3 音色句（英文，一句：音色、语速、气质）`
> 是 `build_h3.py` 定位锚点用的，改一个字它就找不到、反过来给你插槽停一轮。
> 这两段标题**下面只写英文正文**，说明文字写在标题上面——标题以下的内容会被逐字搬进视频提示词。
>
> **机检会查**：每个角色块里要有 `原文依据` 行、`纯白`、`3:4`、英文外观锁、年龄/性别/体型/发型锚、反漂移清单；
> 资产句要有深景深与明亮均匀曝光；母图段不能出现 `侧逆光`；块内不能出现 `声纹`/`频谱`（音色一律不进图）、
> 不能出现 `马赛克`/`mosaic`/`pixelated`/`无头`/`headless`（见 asset-prompts §五之二 无脸写法）。
> **不要**：把默认骨相当成人物设定盖掉原文、把音色画成图、给图加文字标签、母图出方图、把四格板投给 H3。

---

## 角色：示例角色（照它填，填完改名字和内容，或直接删掉）

原文依据：原著无外形描写，按画风卡 K01 3D 国漫半写实（参数组 P01）默认骨相补全
（示例写法；原著写了外形就摘原文并带章号，见 asset-prompts §一之三）

### 锚定三件套 + 发型锚（先定锚，再写脸）

年龄锚：24 岁（写具体数字，不写"年轻"）；性别锚：男性；
体型锚：偏瘦挺拔，肩宽腰窄，身高约 182cm，**头身比 7.5**（写实题材取 6.5~7.5，3D 国漫按画风锁槽 2 写死数字，不许留空）。
发型锚：黑色长发及腰，高马尾，额前碎发，发冠形制逐集固定（长度/颜色/束法写死）。
身份外观三件套：腰间玉坠（师门信物，逐集不离身）；哑光玄色棉袍叠白色交领里衣（衣缘银线暗纹）；
气质体态：肩背端直、下颌微收（常年执剑）。
反漂移清单：绝不动——发色玄黑、发长及腰、窄长瓜子脸骨相、左眉尾两厘米旧疤（**角色自身左侧，即观众视角右侧**）的位置与朝向、外袍右衽叠压方向。
可微调：腰带穗子长短、当日发饰（换但不改变身份识别）。

### 外观 10 项

> 头发不在这 10 项里，写在上面「发型锚」；英文外观锁要把两项合并。

① 脸型骨相：窄长瓜子脸，下颌线锋利清晰
② 眉形：剑眉斜飞入鬓
③ 眼型眼窝：细长丹凤眼，眼尾上挑，眼窝略深
④ 瞳色反光：深黑瞳，带一点冷蓝反光
⑤ 鼻梁山根：高挺笔直
⑥ 唇形唇色：薄唇，唇峰明显，淡粉偏白
⑦ 下颌线：清晰不圆钝
⑧ 耳廓：小巧贴颅
⑨ 标志性特征：左眉尾一道两厘米旧疤（角色自身左侧，观众视角右侧）← 唯一识别点，必填
⑩ 面部肌肉与肤色：冷白皮，次表面散射，无腮红无红血丝

### 服装 6 项

① 主色：哑光玄色棉袍 + 白色交领　② 材质：粗棉哑光，丝绸只做衣缘　③ 层次：外袍 / 里衣 / 宽腰带
④ 纹样：衣缘银线暗纹　⑤ 配饰：深色宽腰带挂玉坠　⑥ 长度与磨损：外袍及踝、袖口过腕；袖口干涸暗褐血渍

### 四格板提示词（1:1 · 2048×2048 · 纯白）

```text
次世代国风玄幻游戏角色渲染，风格化 CGI 3D，雕刻感几何体，非真人实拍；PBR 材质表现；
哑光粗棉、旧皮、深色木做底，丝绸、玉石、珍珠、暗色金属只做局部点缀；皮肤次表面散射、发丝根根分明，细腻皮肤毛孔不磨皮；
灰蓝 + 墨黑 + 月白做底，紫、酒红、暗金做点缀；85mm 焦段压缩感，深景深，边缘到边缘清晰；
柔和正面光，光比 1:2.5，明亮均匀曝光；纯白无缝背景，背景平铺均匀无过渡，主体不投地面投影，空气干净无雾气无泛光；
角色设定四格图，画面里只有同一个角色，2×2 等分，恰好四格、没有第五个人；
纯白背景，格与格之间留白、不画格线；四格同一发型（黑色长发及腰，高马尾，额前碎发，深银束发冠）、同一服装、同一光照、同一比例；
第 1 格：面部特写，头部占本格 70%，四格里唯一清晰正脸；
第 2 格：正面全身，面部为素模质感（不画五官），头部完整入画；第 3 格：90° 侧面全身，面部为剪影；第 4 格：背面全身；
窄长瓜子脸下颌线锋利清晰，剑眉斜飞入鬓，细长丹凤眼眼尾上挑眼窝略深，深黑瞳带冷蓝反光，鼻梁山根高挺笔直，薄唇唇峰明显淡粉偏白，下颌线清晰不圆钝，耳廓小巧贴颅，左眉尾一道两厘米旧疤（角色自身左侧，观众视角右侧），冷白皮无腮红；
哑光玄色棉袍叠白色交领，粗棉哑光、丝绸只做衣缘，外袍/里衣/宽腰带三层，衣缘银线暗纹，深色宽腰带挂玉坠，外袍及踝、袖口过腕，袖口干涸暗褐血渍；
中性站姿，三格全身人物占该格高度 85-95%，
头顶到鞋完整入画、不裁头不裁脚（头部必须留在画内，模型靠它锚头身比），头身比 7.5；
左右标记一律以角色自身为准（不按观众视角）；零文字、零标签、零角标、零水印。
```

### 母图提示词（3:4 · 1536×2048 · 纯白 · 柔和正面光）

```text
次世代国风玄幻游戏角色渲染，风格化 CGI 3D，雕刻感几何体，非真人实拍；PBR 材质表现；
哑光粗棉、旧皮、深色木做底，丝绸、玉石、珍珠、暗色金属只做局部点缀；皮肤次表面散射、发丝根根分明，细腻皮肤毛孔不磨皮；
灰蓝 + 墨黑 + 月白做底，紫、酒红、暗金做点缀；85mm 焦段压缩感，深景深，边缘到边缘清晰；
柔和正面光，光比 1:2.5，明亮均匀曝光；纯白无缝背景，背景平铺均匀无过渡，主体不投地面投影，空气干净无雾气无泛光；
黑色长发及腰，高马尾，额前碎发，深银束发冠；窄长瓜子脸下颌线锋利清晰，剑眉斜飞入鬓，细长丹凤眼眼尾上挑眼窝略深，深黑瞳带冷蓝反光，鼻梁山根高挺笔直，薄唇唇峰明显淡粉偏白，下颌线清晰不圆钝，耳廓小巧贴颅，左眉尾一道两厘米旧疤（角色自身左侧，观众视角右侧），冷白皮无腮红；
哑光玄色棉袍叠白色交领，粗棉哑光、丝绸只做衣缘，外袍/里衣/宽腰带三层，衣缘银线暗纹，深色宽腰带挂玉坠，外袍及踝、袖口过腕，袖口干涸暗褐血渍；
半身正面居中站姿，脸部占画面上三分之一；柔和正面主光（偏镜头轴 20 度）+ 弱补光，光比 1:2，阴影过渡柔和、光位正面均匀；
纯白无缝背景（#FFFFFF），背景干净均匀、平铺无过渡，画面只保留主体；左右标记以角色自身为准。
```

> **英文外观锁 = H3 正文唯一真源**：发型锚 + 外观 10 项 + 服装 6 项压成 3-6 句英文，必须含发型、唯一标志性特征与左右对照。
> `build_h3.py` 把下面这个标题**以下**的内容逐字搬进 `subject_definitions`——
> 所以标题以下只能有英文正文，不许有中文、不许有 `Appearance Lock:` 这类标签前缀、不许换行写成多条说明。
> **复制后第一件事**：把示例锁开头的 `Ye Fei` 改成你角色的拼音名（它是唯一会跟着进视频提示词的人名，忘改就是两张脸一个错名字）。

### 英文外观锁（Appearance Lock）

Ye Fei: a 24-year-old Chinese man, long black hair reaching the waist tied in a high ponytail with loose strands at the forehead and a fixed dark-silver hair crown, narrow oval face with high cheekbones and a sharply defined jawline, sword brows slanting into the temples, long phoenix eyes with upturned outer corners in slightly deep sockets, deep black irises with a cold blue catchlight, high straight nose bridge, thin lips with a distinct peak in pale pink, small close-set ears, a faint two-centimeter old scar at the tail of his left eyebrow (his own left, the viewer's right), cool pale translucent skin with no blush; matte black cotton outer robe falling to the ankles over a white cross-collar inner garment, silver-thread dark embroidery along the collar edge, sleeves past the wrists, deep wide sash with a small jade pendant, dried dark-brown stains at the cuffs.

### 音色（不入图，零张图）

- H3 文字音色（≤8 词）：low, hoarse, clipped, cold, hard endings
- 锚音频：VOICE-001 / `assets/ref/voice-CHR-001.m4a`（全剧复用，**不重录**；配角留空）
- 生成锚音频的指令：

```text
【声音指令】低音，沙哑，语速偏快，句尾收得硬，底色偏冷；
不要表演性情绪（不要哭腔、不要怒吼、不要大笑），不要播音腔，不要拖长尾音。
【台词】"今晚风大，路上没什么人。"（中性句，别用剧里的关键台词）
【要求】干声，无背景音乐、无混响、无叠轨，2~15 秒。
```

> **H3 音色句**是给装配器抽走、直接进 H3 正文的那一句英文（音色·语速·气质，一句写完，
> 不写台词内容、不写情绪表演）。上面 ≤8 词那行是给人看的速览，下面这句是给模型的。

### H3 音色句（英文，一句：音色、语速、气质）

His voice is low and cool, clipped sentences, a thin smile behind the words.
"""


SCENES_TMPL = """# 场景提示词（所有场景都写在这一个文件里）

> **怎么用 —— 每加一个场景，把最下面「场景块」整段复制一次**
> 1. 标题写成 `## 场景：名字`，与剧本里的 `【场景】` 行对得上（取主体地名即可，如「紫竹林」）
> 2. **标题下面第一行写「原文依据」**：原著描写过这个空间就摘原文（带章号，写清哪几项来自原文），
>    没写才写「原著无空间描写，五件事按剧情调度定死」——**原文 > 参考图 > 卡默认**（asset-prompts §一之三）
> 3. 填「母版五件事」，尤其**固定物件 3 件**——它是机位派生与垫图重出的比对基准，位置必须写死；原文给过的方位/物件不许挪
> 4. 用「母版提示词」出 **16:9 · 2048×1152 · 无人** 的母版（**场景不用白底**，白底等于把要锁的空间删了）；
>    块首画风句**跟着画风锁走**：`03-画风锁.md` 换卡/参数组就整句同步；场景母版**保留空气项**（薄雾、光柱可以写进图）
> 5. 可选：需要多机位时，用同一张母版做参考，按九宫格 8 字段出 3×3 机位图（见下段）
> 6. 图号 `SCN-001`（九宫格 `SCN-001-G`）登记进 `04-素材接线单.md`
>
> **机检会查**：每个场景块里要有 `原文依据` 行、`16:9` 和 `无人`（或 `no people`）。
> 集里出现的每个场景，都必须在这里有自己的块，否则报 FAIL。

---

## 场景：示例场景（照它填，填完改名字和内容）

原文依据：原著无空间描写，五件事按剧情调度定死（示例写法；原著写过这个空间就摘原文并带章号）

### 母版五件事

| 项 | 内容 |
|---|---|
| 坐标系 | 东西向竹坡，西侧上坡，东侧下坡 |
| 尺度参照 | 竹高 8~12 米，人在林中占画面 1/5 |
| 地面 | 湿青苔 + 落叶，踩出的窄径宽 1 米 |
| 空气介质 | 贴地薄雾 1.5 米以下，逆光可见光柱 |
| 固定物件 | 径边青石 / 枯倒断竹 / 西坡歪颈老竹（写死三件的位置） |

### 母版提示词（16:9 · 2048×1152 · 无人）

```text
次世代国风玄幻游戏场景渲染，风格化 CGI 3D，雕刻感几何体，非真人实拍；PBR 材质表现，竹木青石保留真实风化纹理；深景深，边缘到边缘清晰，明亮均匀曝光；
紫竹林，清晨，空场，画面只保留竹坡、窄径与固定物件；东西向竹坡，西高东低；窄径宽约 1 米，两侧湿青苔与落叶；
径边一块青石、一截枯倒断竹、西坡一株歪颈老竹，三者相对位置固定；
贴地薄雾 1.5 米以下，逆光可见光柱；16:9 横构图，平视机位，35mm，光比 1:3，冷绿主调 + 暖金逆光。
```

### 九宫格（3×3 机位，母版做参考图）

> 可选：默认不出九宫格（母版一张已够 H3 投喂，换景别靠正文机位词）；需要多机位参考或 S2 俯瞰源时才填本段

九宫格契约：v2 ｜ 全图共 9 格 ｜ lock_ref：off（不挂参考图，一致性靠文字锁）｜ 焦段：50mm

> 上面这行是机检判「新稿」的唯一依据，**别删**：删了九宫格缺格只会 WARN 不会 FAIL。
> `lock_ref：on` = 要挂参考图，此时 `04-素材接线单.md` 必须登记本场景图号（`SCN-xxx` / `SCN-xxx-G`）。
> 9 格 = 3×3 整图，第 9 格补母版没拍到的那一面（从上往下或从对面回望）；焦段统一 50mm（人物四格与道具不受此限）。

按 `references/asset-prompts.md` §三 填 8 字段：场景定位 / 内容分配 / 锁定模式 / 摄影机矩阵 / 摄影机参数 / 光照曝光 / 标注要求 / 画面纯净。

**先按空间类型取矩阵**：室外独立建筑 / 室内半封闭 / 自然场地·街巷（三选一，机位名必须与空间相符——室内不写「从高空俯拍」）。

**再写模式**：模式A 单场景多机位（一张表 9 格）/ 模式B 多子区域（每个子区域各取一张表，合计仍 9 格）。

**标注**：格内只放阿拉伯数字 1~9，图外给「编号 → 机位名」对照表；中文机位名渲染失败就交数字版。固定物件九格同位置，漂了只重出那一格。
"""

PROPS_TMPL = """# 道具提示词（所有关键道具都写在这一个文件里）

> **怎么用 —— 每加一个关键道具，把最下面「道具块」整段复制一次**
> 1. 标题写成 `## 道具：名字`
> 2. 只给**关键道具**建块：剧情钩子、会被反复拍到的（一张照片、一枚戒指）。普通碗筷不用
> 3. 填「形态与材质」，**唯一识别点必填**——不然模型每次给你一个长得差不多的东西；
>    原著写了材质/尺寸/磨损/铭文就照原文摘（原文 > 参考图 > 卡默认，asset-prompts §一之三），
>    并在标题下写一行「原文依据」（机检只查角色卡与场景卡，道具这行靠自觉）
> 4. 用提示词出 **1:1 · 1024×1024 · 纯白** 的单件图，平铺俯拍、无手
> 5. 图号 `PRP-001` 登记进 `04-素材接线单.md`
>
> **机检会查**：每个道具块里要有 `1:1` 和 `纯白`。

---

## 道具：示例道具（照它填，填完改名字和内容）

原文依据：第 2 章「银戒指内侧刻了个衍字，磨得发亮」——刻字与磨损照原文，尺寸按剧情需要定死

### 形态与材质

- 材质/颜色：哑光银，边缘氧化发暗
- 尺寸参照：直径 3 cm，与拇指盖略大
- 磨损状态：内侧有一道细划痕
- 唯一识别点（必填）：正面刻一个「衍」字，字口浅、有磨圆感

### 提示词（1:1 · 1024×1024 · 纯白）

```text
次世代国风玄幻游戏道具渲染，风格化 CGI 3D，雕刻感几何体，非真人实拍；PBR 材质表现，哑光银面保留细腻氧化纹理；深景深，边缘到边缘清晰，明亮均匀曝光；柔和正面光，光比 1:2.5；纯白无缝背景，背景平铺均匀无过渡，主体不投地面投影；
单件道具设定图，哑光银戒指，直径 3 cm，内侧一道细划痕，正面刻一个「衍」字、字口磨圆；
平铺俯拍，画面只有单件道具；纯白无缝背景（#FFFFFF），背景干净均匀、平铺无过渡；1:1，单件占画面 60%+。
```
"""


FIDELITY_TMPL = """{
  "episode": 0,
  "chapter": 0,
  "chapter_title": "待填：本章标题",
  "source_file": "chapters/ch-000.txt",
  "source_span": "待填：本集吃掉的原文范围（第几段到第几段）",
  "scenes": [
    {
      "script_scene": "待填：与【场景】主体地名一致",
      "function": "待填：这场戏改变了什么",
      "value_start": "待填：场初价值（如 被支配）",
      "value_end": "待填：场末价值（如 握有筹码）",
      "objective": "待填：谁具体想要什么",
      "obstacle": "待填：谁/什么挡着",
      "tactic": "待填：用什么可见动作去拿",
      "subtext": "待填：嘴上说的和真要的差在哪",
      "beats": [
        "起势：待填",
        "加压：待填",
        "转折：待填",
        "落点：待填"
      ],
      "power_start": "待填：场初权力几何",
      "power_end": "待填：场末权力几何",
      "static": false,
      "source": "待填：对应原文位置"
    }
  ],
  "facts": [
    {
      "id": "F1",
      "type": "event",
      "text": "待填：本集必须保住的事实",
      "source_quote": "待填：原文原句（至少 6 字）",
      "shots": [1],
      "fidelity": "verbatim"
    }
  ],
  "dialogue": [
    {
      "speaker": "待填：角色名",
      "line": "待填：剧本里这句台词",
      "mode": "verbatim",
      "source_quote": "待填：这句在原著里的出处",
      "source_type": "dialogue"
    }
  ],
  "additions": [
    {
      "type": "reaction",
      "text": "待填：只补走位/反应/声音/转场",
      "basis": "待填：原文依据（不能写「为了节奏」）",
      "shots": [1]
    }
  ],
  "omissions": [
    {
      "text": "待填：删掉的原著内容",
      "reason": "compression"
    }
  ]
}
"""

PROMPT_TMPL = """# H3 镜头提示词模板（复制成 ep-NNN.md 再填，别在本文件里写）

> **怎么用**
> 1. 复制本文件为 `ep-001.md`（集号三位补零），每集一份
> 2. 一集 60 秒 → **4-5 段**，把下面「一段骨架」复制 4-5 次
> 3. 每段用 `## 段 1 · 13s` 开头（**秒数必填**：一集各段时长不同，机检按段头那个数逐段校验时间码；也可以段间写一行 `---`，但那样时长只能靠 `--duration` 兜底）；**每段第一个字段必须是 `[subject_definitions]`**，机检靠它切段
> 4. 正文全英文，只有 `<d>[Chinese] …</d>` 里留中文台词；写完跑 `python "<技能目录>/scripts/check_h3.py" --project "<项目目录>"`（`init` 已把技能目录换成本机绝对路径）
> 5. 本文件以 `_` 开头，机检自动跳过，不会当成某一集

---

## 段 1 · 13s

[subject_definitions]
Image 1 = CHR-001（角色名 母图）; Image 2 = SCN-001（场景名 母版）。
<Subject 1> is the person in Image 1, [逐字粘贴 人物提示词.md 对应角色块的英文外观锁（Appearance Lock）].
[本段开口时不要在这里声明；到台词行写 <Subject 1> (S1) 即可——官方内联绑定，(Sx) 按本段开口顺序排，与 Subject 编号无关]
<Subject 2> is the place in Image 2, [空间结构 + 3 件固定物件的位置].
[summary]
[reference generation] The target video shows <Subject 1> [本段在做什么], ending with [末帧状态].
[retention_analysis]
<Subject 1> (appears in [Shot 1]): fully_preserved - [保留的特征].
<Subject 2> (appears in [Shot 1]): partially_preserved - [保留的空间特征].
[detailed_description]
[画风锚 1-2 句：光位 + 色温 + 景深 + 材质，从 03-画风锁.md 的 STYLE 块压出来]
[Shot 1] <Subject 1> [起手姿态 / 站位 / 手里拿着什么]，[空间关系]。
[Shot 2] At 00:04.000, the camera cuts to [景别] of <Subject 2>. [发生什么，写到动作停住为止].
<Subject 1> (S1) says at an even pace: <d>[Chinese] 台词原文</d>
[overall_soundscape]
[环境音 + 物理音，1-4 句，别写台词]
[non_diegetic_music]
[配乐：乐器 / 速度 / 动态；没有就写 N/A]

---

## 填的时候盯这六条（错了机检会拦，但这六条得自己记）

1. **段内 2-5 镜**：7-10 秒 2-3 镜，11-15 秒 3-5 镜；单镜 ≥1.5 秒
2. **首镜 `[Shot 1]` 不带时间码**；后续写 `At MM:SS.mmm`，严格递增且不超过段长
3. **切镜只用官方五个短语**：the camera cuts to / the shot cuts to / the shot transitions to / the shot changes to / the shot switches to
4. **人物场景一律用 `<Subject N>` 引用**，不要只写名字；`Image N`（投喂槽位）与 `<Subject N>` 一一对应；投喂时全部素材（含末帧回流锚图）走 `role=reference_image`，不得标 `first_frame`（官方 API 两种 role 互斥，混投被拒）
5. **台词只放 `<d>` 里**，语气写在外面；说话人写成 `<Subject N> (Sx)`（官方内联绑定）——一句一绑、全段唯一；`(Sx)` 按本段开口顺序从 S1 起，与 Subject 编号无关。旧写法在定义行写 `speaks as (Sx)` 仍兼容，但模板不再用
6. **每段末镜句尾写清末帧状态**（谁、在哪、什么姿态、道具什么状态），接缝处按 h3-video-prompt.md「段间衔接」做末帧回流

> 需要查依据、查例外、查素材槽怎么分配时再读 `references/h3-video-prompt.md`——**同一会话读过一次就不用再读**。
"""


def write_scaffold(project):
    """建目录 + 带默认规格的骨架，避免每次手写漏掉白底/比例/光位。"""
    created = []
    for d in ("scripts", "prompts", "fidelity", os.path.join("assets", "ref")):
        os.makedirs(os.path.join(project, d), exist_ok=True)
    files = {
        "03-画风锁.md": STYLE_TMPL,
        "04-素材接线单.md": WIRING_TMPL,
        os.path.join("assets", "人物提示词.md"): PEOPLE_TMPL,
        os.path.join("assets", "场景提示词.md"): SCENES_TMPL,
        os.path.join("assets", "道具提示词.md"): PROPS_TMPL,
        os.path.join("prompts", "_模板.md"): PROMPT_TMPL,
        os.path.join("fidelity", "_模板.json"): FIDELITY_TMPL,
    }
    for name, body in files.items():
        p = os.path.join(project, name)
        if not os.path.exists(p):
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                # 骨架里的命令换成本机绝对路径：抄进终端就能跑，不用猜技能在哪
                f.write(body.replace("<技能目录>", HERE).replace("<项目目录>", os.path.abspath(project)))
            created.append(name)
    return created


def cmd_init(args):
    try:
        exists = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if exists:
        if not getattr(args, "force", False):
            print(f"✗ {path_of(args.project)} 已存在。要重建请加 --force（会先备份旧台账）。",
                  file=sys.stderr)
            return 2
        backup = f"{path_of(args.project)}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path_of(args.project), backup)
        print(f"⚠ 已备份旧台账到 {backup}")

    # 同一本书的第二个项目 = 资产重提、进度清零，是最贵的一次误操作；先拒绝并给出续跑命令
    if not getattr(args, "force", False):
        dup = same_book(args.project, args.name)
        if dup:
            print(f"✗ 附近已经有《{args.name}》的项目了，不在这里重建（重建＝台账归零、"
                  f"人物/场景提示词重新提取一遍）：", file=sys.stderr)
            for p, nm, done in dup[:4]:
                tail = f"，已完成 {done} 集" if done >= 0 else ""
                print(f"    · {p}（{os.path.basename(p)}{tail}）", file=sys.stderr)
            p0 = dup[0][0]
            print(f"  要接着写它：{cmd_of('ledger.py')} preflight --project \"{p0}\" --chapter <章号>",
                  file=sys.stderr)
            print(f"  要找回进度：{cmd_of('drama.py')} next --project \"{p0}\"", file=sys.stderr)
            print("  确实是要另起一本（同名新书/重开一卷）：加 --force", file=sys.stderr)
            return 2

    if args.chars_per_episode:
        cpe = args.chars_per_episode
        basis = "每集原文字数仅作容量提示，由 --chars-per-episode 指定"
    else:
        cpe = DEFAULT_CPE
        basis = f"默认每集约 {DEFAULT_CPE:,} 字的非约束性容量提示，不决定集数或切点"

    data = dict(EMPTY)
    data.update({"project": args.name, "total_chars": args.total_chars,
                 "chars_per_episode": cpe})
    save(args.project, data)
    created = write_scaffold(args.project)
    print(f"✓ 台账已建：{path_of(args.project)}")
    if created:
        print(f"  + 已铺骨架：{'、'.join(created)}（含白底/比例/光位默认值）")
    print(f"  {basis}")
    print(f"  → 每集原文容量提示 {cpe:,} 字（只作背景，不分配章节、不决定切点）")
    print("  → ⚠ 单集对白时长容量单独估算；字数提示不决定章节归属或切点：")
    print("     episode_budget.py <原著.txt>  （一集对白容量 162~202 字）")
    return 0


def cmd_plan(args):
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2
    repair_config(args.project, d)

    eps_done = _ints(d.get("episodes_done"))
    ep = max(eps_done) + 1 if eps_done else 1
    dia_eps = getattr(args, "dialogue_episodes", 0)
    cpe = int(d.get("chars_per_episode") or DEFAULT_CPE)
    print("台账已完成 %d 集；建议从第 %d 集继续。" % (len(eps_done), ep))
    print("章节字数/对白容量只作信息提示；集号与 source_spans 由语义分集计划决定。")
    print("本章 %s 字；非约束性原文容量参考约 %s 字/集。" %
          (format(args.chapter_chars, ","), format(cpe, ",")))
    if dia_eps >= 1.5:
        print("对白容量估算本章可承载约 %.1f 集的对白时长；这只是检查提示，不决定切点。" % dia_eps)
    print("请依据完整剧情单元规划本章 source_spans；本命令不按字符数分配集数。")

    last_beat = max(d["big_beats"]) if d["big_beats"] else 0
    if last_beat and ep - last_beat >= BEAT_INTERVAL:
        print(f"  ⚠ 距上次中爆点已 {ep - last_beat} 集（阈值 {BEAT_INTERVAL}），本集应收一个反转或强冲突。")
    return 0


def cmd_preflight(args):
    """开工一条命令：① 读台账 + ② 提示对白容量与下一集序号，不分配剧情来源。

    章节字数从 meta.json 实读，仅用于来源进度；语义分集计划单独决定集号和切点。
    """
    project = os.path.abspath(args.project)
    try:
        d = load(project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(project)
        return 2
    if _i(args.chapter) <= 0:
        print("✗ --chapter 要一个正整数章号（本章归第几集、能撑几集都由它算）", file=sys.stderr)
        return 2

    rc, out = run_inproc(cmd_status, project=project)
    print(out.rstrip())

    meta, meta_err = {}, ""
    mp = os.path.join(project, "meta.json")
    if os.path.isfile(mp):
        try:
            with open(mp, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError) as e:
            meta_err = f"meta.json 读不出来（{e}）"
    else:
        meta_err = f"没有 {mp}——原著还没建索引"

    chars = 0
    for c in (meta.get("chapters") or []):
        if isinstance(c, dict) and _i(c.get("num")) == _i(args.chapter):
            chars = _i(c.get("chars"))
            break
    if _i(args.chapter_chars) > 0:
        chars = _i(args.chapter_chars)
    if not chars:
        print(f"✗ 第 {args.chapter} 章多少字算不出来：{meta_err or '索引里没有这一章'}\n"
              f"  给一条 --chapter-chars N，或先建索引："
              f"{cmd_of('novel_index.py')} <原著.txt> --out {project}", file=sys.stderr)
        return 2

    dia_eps = 0
    src = str(meta.get("source") or "")
    if src and os.path.isfile(src):
        import episode_budget as eb
        rows = eb.report(src, args.chapter, eb.SPEECH_RATE, eb.EP_SECONDS,
                         eb.SPEECH_SHARE_LO, eb.SPEECH_SHARE_HI)
        for r in rows:
            print(f"对白容量：第 {r['num']} 章 {r['total_chars']:,} 字"
                  f"（对白 {r['dialogue_chars']:,} 字 / {r['dialogue_ratio']:.0%}，{r['quote_count']} 句）"
                  f"→ 可撑 {r['episodes_lo']:.1f}~{r['episodes_hi']:.1f} 集，约 {r['episodes']} 集"
                  f"（按对白容量，不按原文字数）")
            dia_eps = r['episodes']
        if not rows:
            print(f"⚠ {src} 里切不出第 {args.chapter} 章——对白容量未估算；不会按字数自动分配集号")
    else:
        print(f"⚠ 原著路径读不到（{src or 'meta.json 没写 source'}）：跳过对白容量，"
              f"只跳过容量提示，不会据此分配集号")

    print("")
    rc2, out2 = run_inproc(cmd_plan, project=project, new_chapter=_i(args.chapter),
                           chapter_chars=chars, dialogue_episodes=dia_eps)
    print(out2.rstrip())
    nxt = _spec_next_step(project, d, _i(args.chapter))
    print(f"\n→ 下一步：{nxt}")
    return 0 if rc2 == 0 else 2


def run_inproc(fn, **kw):
    """同进程调用另一条子命令并拿回它的 stdout——折叠命令都用它，省一次进程启动。"""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = fn(argparse.Namespace(**kw))
    return rc, buf.getvalue()


def _spec_next_step(project, d, ch):
    """preflight 的收尾一行：直接给下一条要跑的命令，省掉单独问一次 status。"""
    done = _ints(d.get("episodes_done"))
    ep = (max(done) + 1) if done else 1
    half = sorted(_eps_with_artifacts(project) - done)
    if half:
        ep = half[0]
    layers = episode_layers(project, ep)
    proj_q = f'"{os.path.abspath(project)}"'
    if not layers["script"]:
        return (f"{cmd_of('stage_plan.py')} --stage write --emit-required --project {proj_q}"
                f"   # 第 {ep} 集剧本")
    if not layers["manifest"]:
        return f"{cmd_of('ledger.py')} fill --project {proj_q} --episode {ep}"
    if not layers["prompts"]:
        if not layers["model"]:
            return f"{cmd_of('drama.py')} scaffold --project {proj_q} --episode {ep}"
        return f"{cmd_of('drama.py')} apply --project {proj_q} --episode {ep}"
    return f"{cmd_of('verify_all.py')} --project {proj_q} --episode {ep} --brief"


# ───────────────── 跨集叙事账（内容层：只记账，不判定） ─────────────────
# 三本账落盘在 <项目>/narrative/narrative_ledger.json，与喂给出片链路的
# episode_plan.json、与生产进度台账 ledger.json 都分开：
#   · event_ledger   事件因果账（主键 event_id，一事件只归一个主归属集）
#   · hook_ledger    钩子兑现账（主键 hook_id，payoff_episode=None = 未兑现）
#   · suspense_stock 悬念存量（按集：新增 / 兑现 / 仍悬）
# 本模块只写账、只读账，不产生 FAIL/WARN，也不阻断任何流程。
NARRATIVE_DIR = "narrative"
NARRATIVE_FILE = "narrative_ledger.json"
NARRATIVE_SCHEMA_VERSION = 1
TODO = "待填"
_EVENT_KEEP = ("trigger", "result", "owner_episode", "note")
_HOOK_KEEP = ("payoff_episode", "hook_type", "note")


def narrative_path(project):
    return os.path.join(project, NARRATIVE_DIR, NARRATIVE_FILE)


def _pos(x):
    """集号一律按正整数理解：0/负数/脏值当「没有」。"""
    try:
        n = int(x)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def _narrative_text(x):
    return str(x or "").strip()


def _norm_title(text):
    """事件/钩子去重口径：空白不算差异，其余逐字比。"""
    return re.sub(r"\s+", "", _narrative_text(text))


def _short(text, limit=26):
    compact = " ".join(_narrative_text(text).split())
    return compact[:limit] + ("…" if len(compact) > limit else "")


def load_narrative(project):
    """读跨集叙事账。缺失返回 None；JSON 损坏抛 LedgerBroken（可读中文，不抛栈）。"""
    p = narrative_path(project)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise LedgerBroken(
            f"跨集叙事账 JSON 损坏：第 {e.lineno} 行第 {e.colno} 列，{e.msg}。"
            f"请修复 {p} 后重跑（改前建议先备份一份）。")
    if not isinstance(data, dict):
        raise LedgerBroken(f"跨集叙事账根节点应是对象 {{...}}，实际是 {type(data).__name__}。请检查 {p}。")
    data["schema_version"] = _i(data.get("schema_version")) or NARRATIVE_SCHEMA_VERSION
    for key in ("event_ledger", "hook_ledger", "suspense_stock"):
        if not isinstance(data.get(key), list):
            data[key] = []
    data["event_ledger"] = [e for e in data["event_ledger"] if isinstance(e, dict)]
    data["hook_ledger"] = [h for h in data["hook_ledger"] if isinstance(h, dict)]
    data["suspense_stock"] = [r for r in data["suspense_stock"] if isinstance(r, dict)]
    return data


def save_narrative(project, data):
    os.makedirs(os.path.join(project, NARRATIVE_DIR), exist_ok=True)
    with open(narrative_path(project), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _read_plan_file(project):
    """读 episode_plan.json。缺文件/坏 JSON 都只回报，不抛栈、不改盘。"""
    p = os.path.join(project, "episode_plan.json")
    if not os.path.isfile(p):
        return None, f"没有分集计划 {p}"
    try:
        with open(p, encoding="utf-8") as f:
            plan = json.load(f)
    except json.JSONDecodeError as e:
        return None, f"分集计划 JSON 损坏：第 {e.lineno} 行第 {e.colno} 列，{e.msg}"
    if not isinstance(plan, dict):
        return None, "分集计划根节点应是对象 {...}"
    return plan, ""


def _seed_episodes(plan):
    """唯一读取入口在 episode_plan.narrative_seed（可选字段的规范化只写一处）。"""
    import episode_plan
    return episode_plan.narrative_seed(plan).get("episodes") or []


def _merge_entries(new_items, old_items, id_key, text_key, keep_keys):
    """按主键合并，主键对不上时按正文兜底：重排 plan 不该丢人工填过的因果。"""
    old_by_id, old_by_text = {}, {}
    for old in old_items:
        if not isinstance(old, dict):
            continue
        old_by_id[str(old.get(id_key) or "")] = old
        norm = _norm_title(old.get(text_key))
        if norm:
            old_by_text.setdefault(norm, old)
    for item in new_items:
        old = old_by_id.get(str(item.get(id_key) or "")) or \
            old_by_text.get(_norm_title(item.get(text_key)))
        if not old:
            continue
        for key in keep_keys:
            value = old.get(key)
            if value is None or value == TODO or value == 0 or \
                    (isinstance(value, str) and not value.strip()):
                continue
            item[key] = value
        if not _narrative_text(item.get(text_key)) and _narrative_text(old.get(text_key)):
            item[text_key] = old.get(text_key)
        note = old.get("note")
        if note:
            item["note"] = note
    return new_items


def _narrative_events(seed_eps):
    """major_beats / 可选 narrative_events → 事件行；同文事件只认首现集。

    plan 的 ``major_beats`` 有时只是跨集复用的节拍模板（「施压」「反制」），
    不是某集独有的特定事件。把这类文本当事件会让「一事件一主归属」变成
    「五条模板全归第 1 集」。所以跨集重复的 beat 一律不当事件，只保留本集
    独有的 beat；某集过滤后为空时，用集标题挂一条**集级**事件，并把
    entering_state / exit_state / local_payoff 原文放进 ``context``——
    因果字段仍留「待填」，脚本不拿模型自由文本冒充因果结论。
    """
    beat_episodes, rows = {}, []
    for row in seed_eps:
        ep = _pos(row.get("ep"))
        if not ep:
            continue
        rows.append((ep, row))
        for beat in row.get("major_beats") or []:
            key = _norm_title(beat)
            if key:
                beat_episodes.setdefault(key, set()).add(ep)

    events, by_title = [], {}
    for ep, row in sorted(rows):
        candidates = list(row.get("events") or [])
        source = "plan.narrative_events"
        granularity = "event"
        if not candidates:
            candidates = [{"title": beat, "trigger": "", "result": "",
                           "owner_episode": None} for beat in row.get("major_beats") or []
                          if len(beat_episodes.get(_norm_title(beat), {ep})) == 1]
            source = "plan.major_beats"
        if not candidates and _narrative_text(row.get("title")):
            candidates = [{"title": row.get("title"), "trigger": "", "result": "",
                           "owner_episode": None}]
            source = "plan.title"
            granularity = "episode"
        context = {key: _narrative_text(row.get(key))
                   for key in ("entering_state", "exit_state", "local_payoff")
                   if _narrative_text(row.get(key))}
        for candidate in candidates:
            title = _narrative_text(candidate.get("title"))
            key = _norm_title(title)
            if not key:
                continue
            if key in by_title:
                first = by_title[key]
                if ep not in first["appears_in"]:
                    first["appears_in"].append(ep)
                continue
            seq = len([e for e in events if e["episode"] == ep]) + 1
            owner = _pos(candidate.get("owner_episode")) or ep
            item = {
                "event_id": f"EV-{ep:03d}-{seq:02d}",
                "episode": ep,
                "owner_episode": owner,
                "title": title,
                "trigger": _narrative_text(candidate.get("trigger")) or TODO,
                "result": _narrative_text(candidate.get("result")) or TODO,
                "granularity": granularity,
                "appears_in": [ep],
                "source": source,
            }
            if context:
                item["context"] = dict(context)
            item["status"] = "filled" if item["trigger"] != TODO and item["result"] != TODO else "derived"
            events.append(item)
            by_title[key] = item
    return events


def _narrative_hooks(seed_eps):
    """plan.hook / exit_state / 可选 narrative_hooks → 钩子行；承诺未兑现即空兑现集。"""
    hooks, by_promise = [], {}
    for row in sorted(seed_eps, key=lambda r: _pos(r.get("ep"))):
        ep = _pos(row.get("ep"))
        if not ep:
            continue
        candidates = []
        for hook in row.get("hooks") or []:
            candidates.append((_narrative_text(hook.get("promise")),
                               hook.get("payoff_episode"),
                               _narrative_text(hook.get("hook_type")),
                               "plan.narrative_hooks"))
        if _narrative_text(row.get("hook_text")):
            candidates.append((_narrative_text(row.get("hook_text")), None, "", "plan.hook"))
        if _narrative_text(row.get("exit_state")):
            candidates.append((_narrative_text(row.get("exit_state")), None, "",
                               "plan.exit_state"))
        for promise, payoff, hook_type, source in candidates:
            key = _norm_title(promise)
            if not key:
                continue
            if key in by_promise:
                first = by_promise[key]
                if ep not in first["appears_in"]:
                    first["appears_in"].append(ep)
                continue
            seq = len([h for h in hooks if h["episode"] == ep]) + 1
            payoff_ep = _pos(payoff)
            item = {
                "hook_id": f"HK-{ep:03d}-{seq:02d}",
                "episode": ep,
                "promise": promise,
                "payoff_episode": payoff_ep or None,
                "paid": bool(payoff_ep),
                "hook_type": hook_type,
                "appears_in": [ep],
                "source": source,
                "status": "filled" if payoff_ep else "derived",
            }
            hooks.append(item)
            by_promise[key] = item
    return hooks


def suspense_stock(hooks, episode_nums=()):
    """按集递推：open(e) = open(e-1) + new(e) - paid(e)。

    只展开「计划集号 ∪ 抛出集号 ∪ 合法兑现集号」范围内的连续集；
    越界兑现集（例如脏数据写成 9999）不展开成几千行，只在账本 note 里点出来。
    """
    planted = {_pos(h.get("episode")) for h in hooks if isinstance(h, dict)} - {0}
    payoff = {_pos(h.get("payoff_episode")) for h in hooks if isinstance(h, dict)} - {0}
    known = set(_pos(n) for n in episode_nums if _pos(n))
    upper = max(known | planted | {0})
    payoff = {p for p in payoff if p <= upper + 1}
    rows, open_count = [], 0
    for ep in range(1, upper + 1):
        new = len([h for h in hooks if _pos(h.get("episode")) == ep])
        paid = len([h for h in hooks if _pos(h.get("payoff_episode")) == ep])
        open_count = max(0, open_count + new - paid)
        rows.append({"episode": ep, "new": new, "paid": paid, "open": open_count})
    return rows


def build_narrative(project, previous=None):
    """从 episode_plan.json 生成/刷新三本账；previous 里人工填过的字段原样保留。"""
    plan, error = _read_plan_file(project)
    if plan is None:
        raise LedgerBroken(error)
    seed_eps = _seed_episodes(plan)
    events = _narrative_events(seed_eps)
    hooks = _narrative_hooks(seed_eps)
    if previous:
        events = _merge_entries(events, previous.get("event_ledger") or [],
                                "event_id", "title", _EVENT_KEEP)
        hooks = _merge_entries(hooks, previous.get("hook_ledger") or [],
                               "hook_id", "promise", _HOOK_KEEP)
    for item in events:
        if item.get("trigger") != TODO and item.get("result") != TODO:
            item["status"] = "filled"
    for item in hooks:
        item["paid"] = bool(_pos(item.get("payoff_episode")))
        if item["paid"]:
            item["status"] = "filled"
    plan_eps = [_pos(row.get("ep")) for row in seed_eps]
    stock = suspense_stock(hooks, plan_eps)
    pending = [e for e in events if e.get("trigger") == TODO or e.get("result") == TODO]
    pending += [h for h in hooks if not h.get("paid")]
    data = {
        "schema_version": NARRATIVE_SCHEMA_VERSION,
        "kind": "narrative_ledger",
        "layer": "content",
        "project": str((previous or {}).get("project") or ledger_name(project)),
        "source": {
            "episode_plan": "episode_plan.json",
            "plan_id": str(plan.get("plan_id") or ""),
            "episodes": len(seed_eps),
        },
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "event_ledger": events,
        "hook_ledger": hooks,
        "suspense_stock": stock,
        "notes": [
            "事件因果账与钩子兑现账只记账，不做判定；缺的因果/兑现集写「待填」。",
            "本文件属于内容层，不进入投喂与出片链路。",
        ],
    }
    if any(_pos(h.get("payoff_episode")) > (max(plan_eps + [0]) + 1) for h in hooks):
        data["notes"].append("有钩子的兑现集超出分集计划范围，未计入 suspense_stock。")
    return data


def _narrative_recent_hook_line(data):
    """status 里的「最近钩子」：数据只来自钩子兑现账，不再从 emotion_beats.note 拼。"""
    hooks = data.get("hook_ledger") or []
    unpaid = [h for h in hooks if not h.get("paid")]
    if not hooks:
        return "  最近钩子：钩子兑现账为空（每集写完后跑 narrative build 记账）"
    if not unpaid:
        return "  最近钩子：全部已兑现（钩子兑现账无未兑现项）"
    unpaid.sort(key=lambda h: (-_pos(h.get("episode")), str(h.get("hook_id") or "")))
    notes = "；".join(f"第{_pos(h.get('episode'))}集「{_short(h.get('promise'))}」"
                     for h in unpaid[:3])
    types = [_narrative_text(h.get("hook_type")) for h in unpaid[:3]]
    same = types[0] if len(types) > 1 and types[0] and types[0] == types[1] else ""
    tail = (f"连续两集同型（{same}）建议换" if same
            else "hook_type 没填就不判同型")
    return f"  最近钩子：{notes}（{tail}，见 episode-architecture.md）"


def narrative_status_lines(project):
    """status 的跨集叙事账块：只读账本，不写盘、不改退出码、不新增门禁。"""
    try:
        data = load_narrative(project)
    except LedgerBroken as e:
        return [f"跨集叙事账：读取失败（{e}）"]
    if not data:
        return [f"跨集叙事账：未建立（{cmd_of('ledger.py')} narrative build "
                f"--project \"{os.path.abspath(project)}\" 从分集计划生成三本账）"]
    events = data.get("event_ledger") or []
    hooks = data.get("hook_ledger") or []
    paid = [h for h in hooks if h.get("paid")]
    owners = {_pos(e.get("owner_episode")) for e in events} - {0}
    lines = [f"跨集叙事账（只记账不判定）：事件 {len(events)} 条（主归属覆盖 {len(owners)} 集）"
             f" · 钩子 {len(hooks)} 条（已兑现 {len(paid)}、未兑现 {len(hooks) - len(paid)}）"]
    lines.append(_narrative_recent_hook_line(data))
    stock = data.get("suspense_stock") or []
    if stock:
        tail = stock[-4:]
        lines.append("  悬念存量：" + " · ".join(
            f"第{_pos(row.get('episode'))}集 新增{_i(row.get('new'))}/兑现{_i(row.get('paid'))}"
            f"/未兑现{_i(row.get('open'))}" for row in tail))
    return lines


def _print_event_ledger(data, episode=0):
    events = data.get("event_ledger") or []
    if episode:
        events = [e for e in events if _pos(e.get("episode")) == episode]
    print(f"事件因果账（{len(events)} 条，主键 event_id；一事件只归一个主归属集）：")
    if not events:
        print("  （空）")
        return
    for e in events:
        appears = e.get("appears_in") or [e.get("episode")]
        appears_txt = f" · 再现于第{'、'.join(str(_pos(n)) for n in appears if _pos(n))}集" \
            if len(appears) > 1 else ""
        print(f"  {e.get('event_id')} · 第{_pos(e.get('episode'))}集 → 主归属第"
              f"{_pos(e.get('owner_episode'))}集 · {_narrative_text(e.get('title'))}{appears_txt}")
        print(f"      触发因：{_narrative_text(e.get('trigger')) or TODO} · "
              f"结果：{_narrative_text(e.get('result')) or TODO} · 来源：{e.get('source') or '?'}")
        context = e.get("context") or {}
        if context:
            labels = {"entering_state": "进入状态", "exit_state": "集末状态",
                      "local_payoff": "本集局部兑现"}
            print("      上下文（原文照录，不是因果结论）：" + "；".join(
                f"{labels.get(k, k)}={v}" for k, v in context.items()))


def _print_hook_ledger(data, episode=0):
    hooks = data.get("hook_ledger") or []
    if episode:
        hooks = [h for h in hooks if _pos(h.get("episode")) == episode]
    print(f"钩子兑现账（{len(hooks)} 条，主键 hook_id；兑现集为空 = 未兑现）：")
    if not hooks:
        print("  （空）")
        return
    for h in hooks:
        payoff = _pos(h.get("payoff_episode"))
        print(f"  {h.get('hook_id')} · 第{_pos(h.get('episode'))}集抛出 · "
              f"承诺：{_short(h.get('promise'), 34)} · "
              f"兑现：{'第%d集' % payoff if payoff else TODO} · "
              f"{'已兑现' if payoff else '未兑现'}")


def _print_stock(data, episode=0):
    stock = data.get("suspense_stock") or []
    if episode:
        stock = [row for row in stock if _pos(row.get("episode")) == episode]
    print("悬念存量（按集：新增 = 本集新抛钩子；兑现 = 本集收回；未兑现 = 集末仍悬）：")
    if not stock:
        print("  （空）")
        return
    for row in stock:
        print(f"  第{_pos(row.get('episode'))}集 新增{_i(row.get('new'))} · "
              f"兑现{_i(row.get('paid'))} · 未兑现{_i(row.get('open'))}")


def cmd_narrative(args):
    """跨集叙事账的写入与只读查询入口（build / set / show）。"""
    action = getattr(args, "action", "show") or "show"
    try:
        data = load_narrative(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if action == "build":
        try:
            data = build_narrative(args.project, previous=data)
        except LedgerBroken as e:
            print(f"✗ {e}", file=sys.stderr)
            print(f"  账本未改动。先补 {os.path.join(args.project, 'episode_plan.json')}，"
                  f"或按 references/fidelity.md「跨集叙事账」手工维护。", file=sys.stderr)
            return 2
        save_narrative(args.project, data)
        events = data["event_ledger"]
        hooks = data["hook_ledger"]
        pending_events = len([e for e in events
                              if e.get("trigger") == TODO or e.get("result") == TODO])
        pending_hooks = len([h for h in hooks if not h.get("paid")])
        print(f"✓ 跨集叙事账已写入 {narrative_path(args.project)}")
        print(f"  事件因果账 {len(events)} 条 · 钩子兑现账 {len(hooks)} 条 · "
              f"待填 {pending_events + pending_hooks} 条"
              f"（事件因果 {pending_events} / 未兑现钩子 {pending_hooks}）"
              f"——脚本不猜，缺就写「{TODO}」")
        if events:
            print(f"  主键示例：{events[0].get('event_id')}；补因果用 "
                  f"{cmd_of('ledger.py')} narrative set --project \"{os.path.abspath(args.project)}\" "
                  f"--event {events[0].get('event_id')} --trigger \"…\" --result \"…\"")
        return 0
    if data is None:
        print(f"✗ 还没有跨集叙事账：{narrative_path(args.project)}", file=sys.stderr)
        print(f"  先跑 {cmd_of('ledger.py')} narrative build --project "
              f"\"{os.path.abspath(args.project)}\" 从分集计划生成；"
              f"没有分集计划就手工建 narrative/narrative_ledger.json。", file=sys.stderr)
        return 2
    if action == "set":
        return _narrative_set(args, data)
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    episode = _pos(getattr(args, "episode", 0))
    print(f"《{data.get('project') or ledger_name(args.project)}》跨集叙事账（只记账不判定）· "
          f"{narrative_path(args.project)}")
    _print_event_ledger(data, episode)
    _print_hook_ledger(data, episode)
    _print_stock(data, episode)
    return 0


def _narrative_set(args, data):
    """人工补填：事件因果 / 钩子兑现集。只改账本，不做任何判定。"""
    event = str(getattr(args, "event", "") or "").strip()
    hook = str(getattr(args, "hook", "") or "").strip()
    if not event and not hook:
        print("✗ 要指定 --event EV-xxx 或 --hook HK-xxx（至少一个）", file=sys.stderr)
        return 2
    changed = 0
    if event:
        target = next((e for e in data.get("event_ledger") or []
                       if str(e.get("event_id")) == event), None)
        if not target:
            print(f"✗ 事件因果账里没有 {event}", file=sys.stderr)
            return 2
        for key, attr in (("trigger", "trigger"), ("result", "result")):
            value = getattr(args, attr, None)
            if value is not None:
                target[key] = _narrative_text(value) or TODO
                changed += 1
        owner = _pos(getattr(args, "owner_ep", 0))
        if owner:
            target["owner_episode"] = owner
            changed += 1
        note = getattr(args, "note", None)
        if note:
            target["note"] = _narrative_text(note)
            changed += 1
        target["status"] = "filled" if (target.get("trigger") != TODO
                                        and target.get("result") != TODO) else "derived"
    if hook:
        target = next((h for h in data.get("hook_ledger") or []
                       if str(h.get("hook_id")) == hook), None)
        if not target:
            print(f"✗ 钩子兑现账里没有 {hook}", file=sys.stderr)
            return 2
        pay_ep = getattr(args, "pay_ep", None)
        if pay_ep is not None:
            value = _pos(pay_ep)
            target["payoff_episode"] = value or None
            target["paid"] = bool(value)
            target["status"] = "filled" if value else "derived"
            changed += 1
        hook_type = getattr(args, "hook_type", None)
        if hook_type is not None:
            target["hook_type"] = _narrative_text(hook_type)
            changed += 1
        note = getattr(args, "note", None)
        if note:
            target["note"] = _narrative_text(note)
            changed += 1
    if not changed:
        print("✗ 没有可写入的字段：给 --trigger/--result/--owner-ep 或 --pay-ep/--hook-type",
              file=sys.stderr)
        return 2
    # 存量展开到计划集数，而不是只到账本里恰好出现过的集：后面集还没记事件时
    # 未兑现钩子数也要继续沿用，不能在第 3 集后面突然断档。
    plan_eps = list(range(1, _i((data.get("source") or {}).get("episodes")) + 1))
    data["suspense_stock"] = suspense_stock(
        data.get("hook_ledger") or [],
        plan_eps + [_pos(e.get("episode")) for e in data.get("event_ledger") or []])
    data["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_narrative(args.project, data)
    print(f"✓ 已更新跨集叙事账（{changed} 个字段）")
    _print_hook_ledger(data, 0)
    _print_stock(data, 0)
    return 0


def cmd_status(args):
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2
    repair_config(args.project, d)

    chs = [c for c in d["chapters"] if isinstance(c, dict)]
    done_chars = sum(_i(c.get("chars")) for c in chs)
    eps = sorted(_ints(d.get("episodes_done")))
    junk_eps = _junk(d.get("episodes_done"))
    next_ep = (max(eps) + 1) if eps else 1

    print(f"《{d['project']}》 · 已完成 {len(eps)} 集 · 下一集 {next_ep} · 每集原文容量提示 {d['chars_per_episode']:,} 字")
    if d["total_chars"]:
        pct = done_chars / d["total_chars"] * 100
        print(f"原著进度：已处理 {len(chs)} 章 / {done_chars:,} 字（{pct:.0f}%）")
    else:
        print(f"原著进度：已处理 {len(chs)} 章 / {done_chars:,} 字（总字数未记录）")
    print(f"剧本进度：已完成 {len(eps)} 集，下一集第 {next_ep} 集")
    if junk_eps:
        print(f"⚠ episodes_done 里有 {len(junk_eps)} 个读不出集号的值：{junk_eps[:6]}"
              f"——已跳过，不计入进度；集号要写成整数（不是 \"12\" 也不是「第 12 集」）")
    if len(chs) != len(d["chapters"]):
        print(f"⚠ chapters 里有 {len(d['chapters']) - len(chs)} 条不是对象，已跳过——每条应写成 "
              f"{{\"num\":1,\"title\":\"…\",\"chars\":1800,\"episode\":1,\"events\":\"…\"}}")
    fdir = os.path.join(args.project, "fidelity")
    have = [n for n in eps if os.path.isfile(os.path.join(fdir, f"ep-{n:03d}.json"))]
    missing = [n for n in eps if n not in have]
    print(f"保真清单：{len(have)}/{len(eps)} 集"
          + (f"（缺第 {missing[:8]} 集）" if missing else "（齐全）"))
    report_revisions(args.project, d)

    if chs:
        last = chs[-1]
        print(f"上一章：第 {last['num']} 章「{last.get('title','')}」→ 第 {last.get('episode','?')} 集")
        print(f"  事件：{last.get('events','（未记录）')}")
    else:
        print("上一章：无（从第 1 章开始）")

    fs_list = [f for f in d["foreshadows"] if isinstance(f, dict)]
    open_fs = [f for f in fs_list if not f.get("resolved_ep")]
    if open_fs:
        print(f"未回收伏笔 {len(open_fs)} 条：")
        for f in open_fs[:8]:
            print(f"  · 第{f.get('planted_ch', '?')}章埋：{f.get('text', '（没写内容）')}")
    else:
        print("未回收伏笔：无")

    if d["open_questions"]:
        print(f"待用户拍板 {len(d['open_questions'])} 条：")
        for q in d["open_questions"][:5]:
            print(f"  · {q}")

    # 跨集叙事账：只读账本。没有账本就提示怎么建，不改变退出码、不当门禁。
    for line in narrative_status_lines(args.project):
        print(line)

    last_beat = max(d["big_beats"]) if d["big_beats"] else 0
    # 与 cmd_plan 同口径：next_ep - last_beat 就是「下一集距上次爆点第几集」
    gap = next_ep - last_beat
    if gap >= BEAT_INTERVAL:
        print(f"⚠ 距上次中爆点（第{last_beat}集）已 {gap} 集，第 {next_ep} 集必须安排爆点。")

    beats = d.get("emotion_beats") or []
    if beats:
        top = max(beats, key=lambda b: b.get("tension", 0))
        print(f"情绪节拍：已记 {len(beats)} 集 · 当前峰值 第{top.get('episode','?')}集 张力{top.get('tension',0)}（该爆了别平着写）")
        recent = sorted(beats, key=lambda b: b.get("episode", 0))[-3:]
        notes = "；".join(
            f"第{b.get('episode','?')}集「{b.get('note') or b.get('beat') or '无 note'}」"
            for b in recent
        )
        # 钩子清单改由上面的跨集叙事账（hook_ledger）提供；emotion_beats.note
        # 只作为「情绪节拍」的备注回显，不再冒充钩子兑现数据。
        print(f"  最近情绪节拍：{notes}（note 里记的钩子类型连续两集同型就该换，见 episode-architecture.md）")
        if len(recent) == 3:
            ts = [b.get("tension", 0) for b in recent]
            if max(ts) - min(ts) <= 1:
                print("  ⚠ 最近 3 集张力峰值差 ≤1，判平铺——下一集必须换钩子类型加压（判据见 emotion-beat.md）")
    else:
        print("情绪节拍：未记录（每集处理完记一行 emotion_beats，参考 references/emotion-beat.md）")

    names = char_names(d)
    if names:
        print(f"人物表（{len(names)} 人）：{'、'.join(names)}")
        print("  改完人物记得重跑 build_cast.py 生成 02-人物表.md")
    return 0


def cmd_verify(args):
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2

    files = sorted(glob.glob(os.path.join(args.project, "scripts", "ep-*.md")))
    written = set()
    for fp in files:
        with open(fp, encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r"^##\s*第\s*(\d{1,4})\s*集", f.read(), re.M):
                written.add(int(m.group(1)))

    claimed = _ints(d.get("episodes_done"))
    junk_claimed = _junk(d.get("episodes_done"))
    problems = []
    missing = sorted(written - claimed)
    ghost = sorted(claimed - written)
    if junk_claimed:
        problems.append(f"episodes_done 里有读不出集号的脏值：{junk_claimed[:6]}"
                        f"——这些集等于没登记，集号要写成整数")
    if missing:
        problems.append(f"剧本里写了但台账没记：{missing}")
    if ghost:
        problems.append(f"台账记了但剧本文件里找不到：{ghost}")

    nums = sorted(written)
    holes = [n for n in range(1, (max(nums) + 1 if nums else 1)) if n not in written]
    if holes:
        problems.append(f"集号有缺：{holes[:10]}")

    if problems:
        for p in problems:
            print(f"✗ {p}")
        return 1
    print(f"✓ 台账与剧本一致：{len(written)} 集，无缺号")
    return 0


def cmd_revise(args):
    """给修订过的源章打标，并算出哪些已写完的集因此过期。

    只打标 + 提示重跑 check_fidelity.py，不动剧本、不动 fidelity 清单——
    改谁由人判断，脚本不替人改稿。
    """
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2

    if args.chapter <= 0:
        print(f"✗ --chapter 要是正整数（收到 {args.chapter}）", file=sys.stderr)
        return 2
    ch = next((c for c in d["chapters"] if isinstance(c, dict)
               and _i(c.get("num")) == args.chapter), None)
    if not ch:
        seen = sorted(_ints(c.get("num") for c in d["chapters"] if isinstance(c, dict)))
        print(f"✗ 台账里没有第 {args.chapter} 章（已记录：{seen[:12] or '无'}）。"
              f"该章根本没读过就别打标；要确认进度就跑 "
              f"{cmd_of('ledger.py')} status --project {args.project}", file=sys.stderr)
        return 2

    if args.clear:
        had = ch.pop("revised_at", None)
        note = ch.pop("revise_note", None)
        save(args.project, d)
        if had:
            print(f"✓ 第 {args.chapter} 章修订标记已撤销（原：{had}"
                  + (f" · {note}）" if note else "）"))
        else:
            print(f"✓ 第 {args.chapter} 章本来就没有修订标记，无需撤销")
        return 0

    ch["revised_at"] = time.strftime("%Y-%m-%d %H:%M")
    if args.note:
        ch["revise_note"] = args.note
    save(args.project, d)
    title = ch.get("title") or ""
    print(f"✓ 已标记：第 {args.chapter} 章「{title}」为修订稿（{ch['revised_at']}"
          + (f" · {args.note}" if args.note else "") + "）")
    print("  台账只记「这一章改过」，改了什么写进 --note，别指望脚本比对原文。")
    report_revisions(args.project, d, just=args.chapter)
    return 0


# ─────────────────────── 带理由豁免（唯一合法的越门通道）───────────────────────

WAIVE_CODE_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")


def cmd_waive(args):
    """把「这一条我故意不修」写进台账，门禁读到就把该条 FAIL 降成 WAIVED。

    为什么要有这条命令：旧 SKILL.md 让模型「绝对不许修改 WARN」，等于把结构性缺陷
    （编译锁过期、场景没绑、台词没出处）和审美建议一起吞掉，最后交一份「全绿但带病」。
    豁免必须**逐条、带理由、可撤销、可审计**——批量让门闭嘴的开关这里没有。
    """
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2

    rows = d.get("overrides")
    if not isinstance(rows, list):
        rows = []
    rows = [r for r in rows if isinstance(r, dict) and r.get("code")]

    if args.list:
        if not rows:
            print("台账里没有豁免（overrides 为空）——所有门禁都按原判据跑")
            return 0
        print(f"豁免 {len(rows)} 条：")
        for r in rows:
            scope = "全集" if r.get("episode") in (None, "") else "第 %s 集" % r["episode"]
            print(f"  · {r['code']}（{scope}）← {r.get('reason') or '没写理由'}"
                  f"（{r.get('at', '?')}）")
        print("  撤销：ledger.py waive --undo --code <码> --episode <集>")
        return 0

    code = (args.code or "").strip()
    if not code:
        print(f"✗ --code 要写规则码（如 h3.lock / script.length），见 "
              f"{cmd_of('ledger.py')} waive --list 或门禁输出的「已豁免」标注", file=sys.stderr)
        return 2
    if not WAIVE_CODE_RE.match(code):
        print(f"✗ --code「{code}」不像规则码——要 `gate.类别` 两段小写（如 h3.lock），"
              f"门禁报表里的 code 字段可以直接抄", file=sys.stderr)
        return 2

    ep = None
    if args.episode is not None:
        ep = _i(args.episode)
        if ep <= 0:
            print(f"✗ --episode 要是正整数（收到 {args.episode}）；不传=对本项目所有集生效", file=sys.stderr)
            return 2

    if args.undo:
        keep = [r for r in rows if not (str(r.get("code")) == code and
                                        (_i(r.get("episode")) if r.get("episode") not in (None, "") else None) == ep)]
        if len(keep) == len(rows):
            print(f"✗ 没有匹配到豁免：code={code} episode={ep if ep else '全集'}——"
                  f"先跑 {cmd_of('ledger.py')} waive --list 看现有条目", file=sys.stderr)
            return 2
        d["overrides"] = keep
        save(args.project, d)
        print(f"✓ 已撤销 {len(rows) - len(keep)} 条豁免（{code}"
              + (f" · 第 {ep} 集" if ep else " · 全集") + "）——该判据重新生效，去修")
        return 0

    reason = (args.reason or "").strip()
    if len(reason) < 4:
        print("✗ 豁免必须写理由（--reason \"…\"，至少几个字）：写不出理由说明这不是拍板，是想蒙过去。"
              "确实该修就去修源文件", file=sys.stderr)
        return 2
    dup = next((r for r in rows if str(r.get("code")) == code and
                (_i(r.get("episode")) if r.get("episode") not in (None, "") else None) == ep), None)
    if dup:
        print(f"⚠ 这条豁免已经在了（{code}"
              + (f" · 第 {ep} 集" if ep else " · 全集")
              + f"，理由：{dup.get('reason')}）——要换理由先 --undo 再 waive")
        return 0

    # 算影响范围必须在写台账**之前**：写完之后这批条目已经被降级成 WAIVED，
    # 再回头数就永远是 0（这一步的先后顺序是踩过坑的）。排在「已豁免」提示之前，
    # 让用户先看清划掉的是什么，再谈拍板。
    _report_waive_impact(args.project, code, ep)
    rows.append({"code": code, "episode": ep, "reason": reason,
                 "at": time.strftime("%Y-%m-%d %H:%M")})
    d["overrides"] = rows
    save(args.project, d)
    print(f"✓ 已豁免：{code}" + (f"（第 {ep} 集）" if ep else "（全集）") + f" · 理由：{reason}")
    print("  门禁仍会打印这一条（标「已豁免」），只是不再阻塞交付；成片前记得 --undo 回来补修。")
    return 0


def _ep_re():
    """集标题只用 drama_format.EP_RE 那一份；本地再抄一遍迟早和解析器分叉。"""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)      # 内置 python 脚本模式 sys.path 不含脚本目录
    import drama_format
    return re.compile(drama_format.EP_RE.pattern, re.M)


def episode_script(project, ep):
    """哪份剧本文件写了 `## 第 ep 集`。一份文件写两集是合法写法，所以扫标题不扫文件名。"""
    pat = _ep_re()
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "ep-*.md"))):
        if "_模板" in os.path.basename(fp):
            continue
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if any(_i(m.group("num")) == ep for m in pat.finditer(text)):
            return fp
    return None


def manifest_hint(project, ep):
    """从 fidelity 清单白捡本章信息（章号/章名/原文路径），⑦ 步就不用手抄。"""
    out = {"chapter": 0, "title": "", "source_file": ""}
    try:
        with open(os.path.join(project, "fidelity", f"ep-{ep:03d}.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return out
    if not isinstance(data, dict):
        return out
    out["chapter"] = _i(data.get("chapter"))
    out["title"] = str(data.get("chapter_title") or "").strip()
    out["source_file"] = str(data.get("source_file") or "").strip()
    return out


def count_source_chars(project, rel):
    """字数 = 非空白字符数（与 check_script 同口径）。读不到就返回原因，不返回 0 蒙人。"""
    if not rel:
        return 0, "清单没写 source_file"
    path = rel if os.path.isabs(rel) else os.path.join(project, rel)
    if not os.path.isfile(path):
        return 0, f"{path} 不存在"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        return 0, f"{path} 读不出来（{e.strerror or e}）"
    n = len(re.sub(r"\s", "", text))
    return (n, "") if n else (0, f"{path} 是空文件")


def _spec(value, fields, label):
    """【工业级容错解析器 (Robust Spec Resolver)】
    对 --emotion-beat 给予最高级容错（分号/换行多段合并、自然语言转节拍），其他标签严格校验。
    """
    raw_str = str(value).strip()
    if label == "--emotion-beat":
        if ";" in raw_str or "\n" in raw_str:
            sub_items = [s.strip() for s in re.split(r"[;\n]+", raw_str) if s.strip()]
            valid_specs = []
            for item in sub_items:
                parts = [x.strip() for x in item.split("|")]
                if len(parts) >= 2:
                    try:
                        t_val = float(parts[0])
                        valid_specs.append((t_val, parts[1], parts[2] if len(parts) > 2 else ""))
                    except ValueError:
                        pass
            if valid_specs:
                top = max(valid_specs, key=lambda x: x[0])
                all_notes = " → ".join(s[1] for s in valid_specs)
                return {"tension": str(top[0]), "beat": top[1], "note": f"[{all_notes}] " + top[2]}, ""
            raw_str = sub_items[-1]

        got = [x.strip() for x in raw_str.split("|")]
        if len(got) > len(fields):
            # emotion-beat 允许将第 3 段以后的竖线内容合并进 note
            return {"tension": got[0], "beat": got[1], "note": " | ".join(got[2:])}, ""
        got += [""] * (len(fields) - len(got))
        return dict(zip(fields, got)), ""

    # 其他标签（如 --outfit）按原标准严查
    got = [x.strip() for x in raw_str.split("|")]
    if len(got) > len(fields):
        return None, (f"{label} 最多 {len(fields)} 段（{'|'.join(fields)}），"
                      f"收到 {len(got)} 段：{value!r}")
    got += [""] * (len(fields) - len(got))
    return dict(zip(fields, got)), ""


def _as_list(value):
    """可重复的 --flag 收到的是 list；但台账也常被人直接传成裸字符串——
    `for x in "玉佩"` 会拆成「玉」「佩」两个字符去匹配，必须先兜成一条。

    带竖线的是一条结构化记录（`--character 名|身份|关系|声音`），它每一段里的顿号逗号
    都是正文内容，一律不许再拆；否则「短句、硬，不解释」会凭空多出两个人物。
    """
    def cut(text):
        s = str(text).strip()
        if not s:
            return []
        if "|" in s:
            return [s]
        return [p.strip() for p in re.split(r"[、，,]", s) if p.strip()]

    if value is None or value == "":
        return []
    if isinstance(value, str):
        return cut(value)
    out = []
    for v in value:
        out.extend(cut(v))
    return out


# 宿主 present_files / 对话框会把提示词洗成「安全文本」：`[` → `\[`、`<d>` → `\<d>`、
# `---` → `***`。见到这些痕迹就是这份稿被渲染过一次——不是 apply 写出来的。
ESCAPE_TRACE_RE = re.compile(r"\\[\[\]_*`<>#]|&lt;|&gt;|&amp;")
# 手写放行的痕迹码：`waive --undo` 也认它，重编译后要能把这条收回来。
MANUAL_PROMPT_CODE = "delivery.manual_prompt"


def compile_lock_gaps(project, ep, prompt_fp):
    """→ [登记障碍] 判断 prompts/ep-NNN.md 是不是 apply 的编译产物。

    编译产物有两个特征：① 有 model/ep-NNN.json 当源；② 不含 Markdown 转义痕迹。
    两个都没有就几乎是手写/抄写的（可能从聊天窗口复制回来），这种稿再登记进台账，
    就是把「这集交完了」建在一个没验过的东西上——而不是说它一定错，只是无从证明。
    """
    gaps = []
    try:
        with open(prompt_fp, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return gaps
    model_dir = os.path.join(project, "model")
    models = glob.glob(os.path.join(model_dir, "ep-*.json"))
    model_fp = os.path.join(model_dir, f"ep-{ep:03d}.json")
    if models and not os.path.isfile(model_fp):
        gaps.append(f"缺 H3 模型 model/ep-{ep:03d}.json——本项目已在用 model/ 通道（已有 "
                    f"{len(models)} 份），prompts/ 必须是 apply 编译出来的；"
                    f"先跑 `drama.py scaffold --episode {ep}` 再 `apply`")
    hits = ESCAPE_TRACE_RE.findall(txt)
    if hits:
        gaps.append(f"prompts/ep-{ep:03d}.md 里有 {len(hits)} 处 Markdown 转义痕迹"
                    f"（`\\<` `\\<d>` 之类）——这份稿是从聊天窗口或预览里抄回来的，"
                    f"不是 apply 编译的产物；重跑 "
                    f"`drama.py scaffold --episode {ep}` → `apply`，"
                    f"确属手写要登记就加 --allow-manual，理由会记进台账")
    return gaps


def _report_waive_impact(project, code, ep):
    """豁免之后告诉用户「刚才这一刀切掉了多少」——免得糊里糊涂豁免掉不知道的缺陷。

    实测一个 `delivery.style` 可能聚着 40 条同类 WARN，所以这里必须报数 + 给样例：
    豁免粒度是 code 而不是单条规则，用户有权知道自己划掉的是哪一批。
    """
    try:
        import check_delivery
        import drama_core
        seen, samples = 0, []
        tally = {"FAIL": 0, "WARN": 0}
        for n in sorted(check_delivery.parse_episodes(project)):
            if ep and n != ep:
                continue
            for d in drama_core.collect_diagnostics(project, n)[0]:
                if d.get("code") == code and d["level"] in ("FAIL", "WARN"):
                    seen += 1
                    tally[d["level"]] += 1
                    if len(samples) < 3:
                        samples.append(d["message"][:40])
    except Exception:
        return                                   # 报不出数就不报，别因为告知失败挡住豁免
    if not seen:
        print("  （当前项目里这条还没命中任何报错——等它有命中时才看得到效果）")
        return
    print(f"  ⚠ 这条豁免在当前项目命中 {seen} 条"
          f"（FAIL {tally['FAIL']} · WARN {tally['WARN']}）：")
    for s in samples:
        print(f"      · {s}")
    if seen > len(samples):
        print(f"      · ……另有 {seen - len(samples)} 条同类")
    print("  豁免是按 code 成批生效的，不是只压这三条；切错了用 "
          "`waive --undo` 收回。")


def cmd_record(args):
    """⑦ 更新台账：把一集写成的东西落成条目，替代手改 ledger.json。

    先验产物、后改台账——`episodes_done` 说「这集交完了」就得有三张文件顶着（剧本/
    保真清单/镜头提示词）。缺一样还登记，等于让台账去骗后面的门禁；补文件是唯一出路，
    改判据不是。章数与集数都不重复计数：同一集跨两章就 record 两次。
    """
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2
    repair_config(args.project, d)

    ep = _i(args.episode)
    if ep <= 0:
        print(f"✗ --episode 要是正整数（收到 {args.episode}）", file=sys.stderr)
        return 2

    script_fp = episode_script(args.project, ep)
    fid_fp = os.path.join(args.project, "fidelity", f"ep-{ep:03d}.json")
    prompt_fp = os.path.join(args.project, "prompts", f"ep-{ep:03d}.md")
    gaps = []
    if not script_fp:
        gaps.append(f"scripts/ 里没有任何文件写了 `## 第 {ep} 集`")
    if not os.path.isfile(fid_fp):
        gaps.append(f"缺保真清单 fidelity/ep-{ep:03d}.json——没有出处表就无法证明没编戏")
    if not os.path.isfile(prompt_fp):
        gaps.append(f"缺镜头提示词 prompts/ep-{ep:03d}.md——只交了剧本不算交付完")
    # ── 编译产物防线 ──
    # 只查三个文件在不在是不够的：手写一份 prompts/ 也能过。而 prompts 是编译产物，
    # 手写的那份通常会带着 Markdown 渲染痕迹（`\<` `\[`），或有 model/ 却没走 apply——
    # 这些东西把它钉进台账，等于宣称「这集交完了」然后拿一份坏稿去出图。
    # 所以这里先验它是不是编译出来的；确属手写就用 --allow-manual 显式认领，理由记进台账。
    manual_gaps = compile_lock_gaps(args.project, ep, prompt_fp)
    if not getattr(args, "allow_manual", False):
        gaps.extend(manual_gaps)
    elif manual_gaps:
        # 显式放行必须留痕，否则「谁同意用手写稿」会在两轮之后彻底消失。
        # 复用 overrides 同一套口径（gate_waivers 读它），新增一个专门的手写放行码。
        rows = list(d.get("overrides") or [])
        code = MANUAL_PROMPT_CODE
        if not any(str(r.get("code")) == code and _i(r.get("episode")) == ep for r in rows):
            rows.append({"code": code, "episode": ep,
                         "reason": "手写稿放行（--allow-manual）：prompts 未经 apply 编译，"
                                   "成片前应先 scaffold→apply 重编译并 --undo 掉这条",
                         "at": time.strftime("%Y-%m-%d %H:%M")})
            d["overrides"] = rows
            print(f"◐ 第 {ep} 集的手写稿被明示放行，已留痕进台账 overrides（{code}）——"
                  f"重编译后用 `waive --undo` 把这条收回来")
    if gaps:
        print(f"✗ 第 {ep} 集还不能登记：", file=sys.stderr)
        for g in gaps:
            print(f"  · {g}", file=sys.stderr)
        print("  ⛔ 先把文件补齐再 record。删 source_quote、把清单 episode 改成对得上的数、"
              "反过来放宽门禁，都只是把没做完的集藏进台账。", file=sys.stderr)
        return 2

    # ── 源章：先定章号与字数，再决定要不要新增条目 ──
    hint = manifest_hint(args.project, ep)
    ch_num = _i(args.chapter) or hint["chapter"]
    if ch_num <= 0:
        print(f"✗ 第 {ep} 集吃的是原著第几章？清单里 chapter 是空的，"
              f"请加 --chapter N（一集跨两章就分别 record 两次）", file=sys.stderr)
        return 2
    chs = [c for c in d["chapters"] if isinstance(c, dict)]
    dup = next((c for c in chs if _i(c.get("num")) == ch_num), None)
    title = (args.title or hint["title"])
    if dup is not None:
        chars = _i(dup.get("chars"))
        chars_basis = "台账里已有这一章，未重复计数"
        title = str(dup.get("title") or "") or title
        if _i(args.chapter_chars) and _i(args.chapter_chars) != chars:
            print(f"⚠ 第 {ch_num} 章台账记的是 {chars:,} 字，本次 --chapter-chars "
                  f"{_i(args.chapter_chars):,} 字没用上（同一章不重复追加；要改字数就手工修 "
                  f"chapters 里那一条，别删整条重记）")
    else:
        if _i(args.chapter_chars) > 0:
            chars, chars_basis = _i(args.chapter_chars), "--chapter-chars"
        else:
            n, err = count_source_chars(args.project, hint["source_file"])
            if not n:
                print(f"✗ 第 {ch_num} 章多少字？台账需要记录原著进度，但章字数不会决定集号（{err}）。"
                      f"给 --chapter-chars N，或把清单 source_file 指到能读到的原文。",
                      file=sys.stderr)
                return 2
            chars, chars_basis = n, f"实读 {hint['source_file']}"

    # ── 附带登记：全部先校验，任何一条不合规就不写半个字 ──
    warns = []
    tension = beat = eb_note = None
    if args.emotion_beat:
        spec, err = _spec(args.emotion_beat, ("tension", "beat", "note"), "--emotion-beat")
        if err:
            print(f"✗ {err}", file=sys.stderr)
            return 2
        try:
            t = float(spec["tension"])
        except ValueError:
            print(f"✗ --emotion-beat 第一段是 0-10 的张力数，"
                  f"写法 \"8|反杀·高潮|一句note\"（收到 {spec['tension']!r}）", file=sys.stderr)
            return 2
        if not 0 <= t <= 10:
            print(f"✗ 张力要落在 0-10（收到 {t}）；机器不判张力好坏，但乱填会带歪 status 的平铺告警",
                  file=sys.stderr)
            return 2
        tension = t
        beat = spec["beat"]
        eb_note = spec["note"]
        if not beat:
            warns.append("--emotion-beat 没写 beat（节拍名）——只留 tension 就是 status "
                         "反例里那种「5 / 推进」，看不出这集命中哪个节拍")

    outfits = []
    for v in _as_list(args.outfit):
        spec, err = _spec(v, ("character", "outfit", "desc", "code"), "--outfit")
        if err:
            print(f"✗ {err}", file=sys.stderr)
            return 2
        if not spec["character"] or not spec["outfit"]:
            print(f"✗ --outfit 至少给「角色|服装」两段（收到 {v!r}）", file=sys.stderr)
            return 2
        if len(spec["desc"]) < 8:
            warns.append(f"换装「{spec['character']}·{spec['outfit']}」的 desc 只有 "
                         f"{len(spec['desc'])} 字：按 asset-prompts.md 要抄原文 8-20 字，"
                         f"写「换衣服」下次出图就对不上")
        if not spec["code"]:
            warns.append(f"换装「{spec['character']}·{spec['outfit']}」没给图号（第 4 段，"
                         f"如 CHR-006）：outfit_events 记了，但该角色 outfits 少一条——"
                         f"下次写第 N 集取哪一套就没依据，出图后补上")
        outfits.append({"chapter": ch_num, "character": spec["character"],
                        "outfit": spec["outfit"], "desc": spec["desc"],
                        "code": spec["code"]})

    new_cast = []
    known = set(char_names(d))
    for v in _as_list(args.character):
        spec, err = _spec(v, ("name", "role", "relation", "voice"), "--character")
        if err:
            print(f"✗ {err}", file=sys.stderr)
            return 2
        if not spec["name"]:
            print(f"✗ --character 没名字（收到 {v!r}）", file=sys.stderr)
            return 2
        if spec["name"] in known:
            warns.append(f"人物「{spec['name']}」台账里已有，本次没有重复加进 characters")
            continue
        known.add(spec["name"])
        new_cast.append({"name": spec["name"], "role": spec["role"],
                         "relation": spec["relation"], "voice": spec["voice"]})

    open_fs = [f for f in d["foreshadows"] if isinstance(f, dict) and not f.get("resolved_ep")]
    resolves = []
    for key in _as_list(args.resolve_foreshadow):
        k = str(key).strip()
        hit = [f for f in open_fs if k and k in str(f.get("text") or "")]
        if len(hit) == 1:
            if not any(hit[0] is r for r in resolves):
                resolves.append(hit[0])
        elif not hit:
            print(f"✗ 「{k}」在台账里命中 0 条或多条未回收伏笔——内容要写到能唯一对上。"
                  f"现在开着的：{[str(f.get('text') or '')[:24] for f in open_fs][:8] or '无'}；"
                  f"确实没埋过就用 {cmd_of('ledger.py')} record --foreshadow 先埋一条",
                  file=sys.stderr)
            return 2
        else:
            print(f"✗ 「{k}」同时命中 {len(hit)} 条未回收伏笔，写长一点指明哪一条",
                  file=sys.stderr)
            return 2
    new_fs = [str(t).strip() for t in _as_list(args.foreshadow)]

    keeps = list(d.get("must_keep_scenes") or [])
    keep_texts = set()
    for item in keeps:
        keep_texts.add(str(item.get("text") if isinstance(item, dict) else item))
    new_keeps = [k for k in (str(x).strip() for x in _as_list(args.must_keep))
                 if k and k not in keep_texts]

    questions = [str(q).strip() for q in _as_list(args.question)]
    events = str(args.events or "").strip()
    if dup is None and not events:
        warns.append("--events 空着：下次新会话只读 status 就接不上这集到底改了什么局面")

    # ── 落盘 ──
    if dup is None:
        d["chapters"].append({"num": ch_num, "title": title, "chars": chars,
                              "episode": ep, "events": events})
    junk_eps = _junk(d["episodes_done"])
    eps = _ints(d["episodes_done"])
    already = ep in eps
    eps.add(ep)
    d["episodes_done"] = list(junk_eps) + sorted(eps)   # 脏值留在原位报给 status，不静默丢

    if tension is not None:
        beats = [b for b in d["emotion_beats"] if isinstance(b, dict)]
        mine = next((b for b in beats if _i(b.get("episode")) == ep), None)
        body = {"episode": ep, "tension": tension, "beat": beat, "note": eb_note}
        if mine is None:
            d["emotion_beats"].append(body)
        else:
            mine.update({k: v for k, v in body.items() if v not in (None, "")})

    for c in new_cast:
        d["characters"].append(c)
    for o in outfits:
        if not any(isinstance(x, dict) and x.get("character") == o["character"]
                   and x.get("outfit") == o["outfit"] and _i(x.get("chapter")) == o["chapter"]
                   for x in d["outfit_events"]):
            d["outfit_events"].append(o)
        if not o["code"]:
            continue
        who = next((c for c in d["characters"]
                    if isinstance(c, dict) and c.get("name") == o["character"]), None)
        if who is None:
            warns.append(f"换装记到了 outfit_events，但 characters 里没有「{o['character']}」——"
                         f"用 --character 补上，outfits 才有地方挂")
            continue
        list_ = who.get("outfits")
        if not isinstance(list_, list):
            list_ = who["outfits"] = []
        if not any(isinstance(x, dict) and x.get("name") == o["outfit"] for x in list_):
            list_.append({"name": o["outfit"], "code": o["code"], "since_ep": ep})
    for text in new_fs:
        d["foreshadows"].append({"planted_ch": ch_num, "text": text, "resolved_ep": None})
    for f in resolves:
        f["resolved_ep"] = ep
    for k in new_keeps:
        keeps.append(k)
    d["must_keep_scenes"] = keeps
    for q in questions:
        if q not in [str(x) for x in d["open_questions"]]:
            d["open_questions"].append(q)
    if args.beat and ep not in _ints(d["big_beats"]):
        d["big_beats"].append(ep)

    save(args.project, d)

    # ── 回显：这几行就是交付说明里要的「本集动了台账什么」 ──
    done_chars = sum(_i(c.get("chars")) for c in d["chapters"] if isinstance(c, dict))
    print(f"✓ 第 {ep} 集已登记：{os.path.relpath(script_fp, args.project)} · "
          f"fidelity/ep-{ep:03d}.json · prompts/ep-{ep:03d}.md")
    if already:
        print(f"  第 {ep} 集本来就在 episodes_done 里（重复 record 不重复计数）")
    print(f"  源章：第 {ch_num} 章「{title or '（无标题）'}」{chars:,} 字（{chars_basis}）"
          + (f" · {events}" if events else ""))
    bits = []
    if args.beat:
        bits.append("中爆点✓")
    if tension is not None:
        bits.append(f"张力{tension:g}" + (f"（{beat}）" if beat else ""))
    if outfits:
        bits.append(f"换装 {len(outfits)}")
    if new_fs:
        bits.append(f"埋伏笔 {len(new_fs)}")
    if resolves:
        bits.append(f"回收伏笔 {len(resolves)}")
    if new_keeps:
        bits.append(f"名场面点名 {len(new_keeps)}")
    if questions:
        bits.append(f"待拍板 {len(questions)}")
    if new_cast:
        bits.append(f"新人物 {'、'.join(c['name'] for c in new_cast)}")
    if bits:
        print(f"  附带：{' · '.join(bits)}")
    if d["total_chars"]:
        print(f"  原著累计 {done_chars:,}/{d['total_chars']:,} 字"
              f"（{done_chars / d['total_chars'] * 100:.0f}%）· 已完成 {len(eps)} 集")
    else:
        print(f"  原著累计 {done_chars:,} 字（总字数未记录）· 已完成 {len(eps)} 集")

    last_beat = max(_ints(d["big_beats"])) if d["big_beats"] else 0
    gap = ep - last_beat
    if not args.beat and gap >= BEAT_INTERVAL:
        print(f"  ⚠ 第 {ep} 集距上次中爆点（第 {last_beat} 集）已 {gap} 集，"
              f"这一集没标爆点——要么本集真是蓄势、要么该收个反转，别连着平下去")
    for w in warns:
        print(f"  ⚠ {w}")

    if not getattr(args, "verify", False):
        nxt = max((_i(c.get("num")) for c in d["chapters"] if isinstance(c, dict)), default=0) + 1
        if new_cast:
            print(f"  02-人物表.md 是生成物，重跑：{cmd_of('build_cast.py')} --project {args.project}")
        print("  → 下一集先算落点。如果本章还未写完（之前被拆分了多集），请继续跑本章：")
        print(f"    {cmd_of('ledger.py')} preflight --project {args.project} --chapter {nxt - 1}")
        print("    如果本章已全部写完，开启下一章：")
        print(f"    {cmd_of('ledger.py')} preflight --project {args.project} --chapter {nxt}")
        return 0
    return _wrap_up(args.project, ep, d, bool(new_cast))


def _child(argv):
    """跑一条同级脚本，拿回 (退出码, 全文)。子进程起不来要出声，不能当它过了。"""
    import subprocess
    try:
        r = subprocess.run([sys.executable] + argv, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 2, "（子进程没跑起来：%s）" % e
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def _wrap_up(project, ep, d, cast_changed):
    """⑦ 收尾折叠：出人物表 → 六道门（只查本集）→ 下一条命令。

    原本这是三条命令、三轮回灌，内容一句没多。折叠不改判据：verify_all 该报的 FAIL
    一条不少，只是同一条 record 就报回来。台账已经登记了（三张产物齐才走到这里），
    所以门禁红不是「别登记」，是「本集还没交完」——退出码 3 与登记失败 2 分开。
    """
    if cast_changed:
        rc, out = _child([os.path.join(HERE, "build_cast.py"), "--project", project])
        print(f"  人物表：{out.splitlines()[-1] if out else '（无输出）'}"
              + ("" if rc == 0 else f" ✗ build_cast 退出码 {rc}"))
    rc, out = _child([os.path.join(HERE, "verify_all.py"), "--project", project,
                      "--episode", str(ep), "--brief"])
    print("  ── 交付核对（第 %d 集）──" % ep)
    for line in out.splitlines():
        print("  " + line)
    nxt = max((_i(c.get("num")) for c in d["chapters"] if isinstance(c, dict)), default=0) + 1
    if rc == 0:
        print("  → 本集交完。")
        print("    如果本章还未写完（之前被拆分了多集），下一集请继续使用本章：")
        print(f"    {cmd_of('ledger.py')} preflight --project \"{project}\" --chapter {nxt - 1}")
        print("    如果本章已全部写完，开启下一章：")
        print(f"    {cmd_of('ledger.py')} preflight --project \"{project}\" --chapter {nxt}")
        return 0
    print(f"  ⛔ 门禁没过：第 {ep} 集已登记但**不算交完**（退出码 3）。"
          f"改完本集产物重跑同一条 record；不许改判据、删 source_quote 或放宽门来关门。")
    return 3


# ───────────────────── 证据表骨架：把逐字转写从模型手里拿走 ─────────────────────
# ③ 的活有两半：一半是「这句台词/这场戏在原文哪儿」（转写，机器擅长且不会抄错），
# 另一半是「这场戏要什么/谁挡着/价值怎么翻」（判断，只能模型写）。
# 过去两半都由模型手打，于是每集要背 15-20 条 dialogue 进出上下文，还会引错稿。
# fill 把第一半做成逐字定位：命中就照抄原文那一小段，核不上就打 `?` 交给模型——
# 绝不代填假引文，也不空着让 check_fidelity 静默打勾。

FILL_INTENT = [
    ("objective", "谁要什么"),
    ("obstacle", "谁挡着"),
    ("tactic", "用什么手段"),
    ("subtext", "表面在说什么"),
    ("value_start", "价值从什么变走"),
    ("value_end", "变到什么"),
    ("power_start", "权力从谁手里"),
    ("power_end", "移给谁"),
]


def norm_keep(text):
    """与 check_fidelity.norm 同口径的归一，但留下每个字符在原文里的位置。

    逐字定位靠它：归一后命中「这段」，还要能把原文里对应的那一小截**原样**切出来当
    source_quote——引文一旦重打过标点，交付门就再也对不回原文。
    """
    chars, idx = [], []
    for i, ch in enumerate(text):
        if re.match(r"[\w]", ch, flags=re.UNICODE) and ch != "_":
            chars.append(ch)
            idx.append(i)
    return "".join(chars), idx


TAIL_PUNCT = "。！？…～；，、”』」》）)\"'"


def locate_quote(src_text, line):
    """台词在原文里的逐字出处；命中→原文那一段（含原标点），没命中→None。"""
    ns, idx = norm_keep(src_text)
    nl, _ = norm_keep(line)
    if not nl:
        return None
    p = ns.find(nl)
    if p < 0:
        return None
    end = idx[p + len(nl) - 1] + 1
    # 归一化把句尾标点吃掉了，切回来的那一截就少了「。」——引文看着像断句，
    # 也和手抄的清单对不上。按原文把紧跟的句末标点一并收进来，不再多吞。
    while end < len(src_text) and src_text[end] in TAIL_PUNCT:
        end += 1
    return src_text[idx[p]:end].strip()



def pick_source(project, dialogues, hint_chapter):
    """源章文件：台账指向的先试，命中不足一半就在 chapters/ 里换命中率最高的。"""
    import check_fidelity as cf
    cands = []
    if hint_chapter:
        # 正斜杠：清单里 `source_file` 是**写进 JSON 的路径**，不是本地文件名——
        # 用 os.path.join 在 Windows 上会落出 `chapters\ch-001.txt`，同一份清单换台机器就对不上。
        cands.append("chapters/ch-%03d.txt" % hint_chapter)
    for fp in sorted(glob.glob(os.path.join(project, "chapters", "ch-*.txt"))):
        rel = os.path.relpath(fp, project).replace(os.sep, "/")
        if rel not in cands:
            cands.append(rel)
    best, best_hits = "", -1
    for rel in cands:
        text, err = cf.read_source(project, rel)
        if err:
            continue
        hits = sum(1 for _sp, ln, _st in dialogues if locate_quote(text, ln) is not None)
        if hits > best_hits:
            best, best_hits = rel, hits
        if rel == cands[0] and dialogues and hits >= max(1, int(len(dialogues) * 0.6)):
            break              # 台账指向的章已经够用了，别拿后面章节抢源
    if not best:
        return "", "", 0, len(dialogues)
    text, _ = cf.read_source(project, best)
    hits = sum(1 for _sp, ln, _st in dialogues if locate_quote(text, ln) is not None)
    return best, text, hits, len(dialogues) - hits


def cmd_fill(args):
    """生成 fidelity/ep-NNN.json 骨架：台词逐字出处自动定位，只剩判断位要填。"""
    import check_fidelity as cf
    from drama_format import SLOT_RE          # noqa: F401  槽契约只有一份定义
    project = os.path.abspath(args.project)
    ep = _i(args.episode)
    if ep <= 0:
        print("✗ --episode 要一个正整数集号", file=sys.stderr)
        return 2
    out_path = os.path.join(project, "fidelity", "ep-%03d.json" % ep)
    if os.path.isfile(out_path) and not args.force:
        try:
            with open(out_path, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = None
        if isinstance(old, dict) and SLOT_RE.search(json.dumps(old, ensure_ascii=False)):
            print(f"✗ {out_path} 已是一份没填完的骨架，不重复生成")
            print("  接着填原有的槽就行；要重出骨架（会丢已填内容）再加 `--force`")
            return 2
        print(f"✗ {out_path} 已存在且不是骨架")
        print("  清单已经落盘就是进度：改判据请改剧本/原文再重跑门禁，"
              "别为省事重生成把已填的出处冲掉（确实要重出加 `--force`）")
        return 2

    sp = episode_script(project, ep)
    if not sp:
        print(f"✗ scripts/ 里没有「## 第 {ep} 集」——先写剧本再出清单："
              f"{cmd_of('ledger.py')} next --project \"{project}\" --episode {ep}", file=sys.stderr)
        return 2
    eps = cf.parse_episodes(sp)
    mine = eps.get(ep) or {"scenes": [], "shots": [], "dialogues": []}
    if not mine["scenes"]:
        print(f"✗ 第 {ep} 集剧本里解析不出【场景】行——格式先过 check_script.py 再谈清单", file=sys.stderr)
        return 2

    d = {}
    try:
        d = load(project) or {}
    except LedgerBroken:
        d = {}                       # 骨架不靠台账也能出，只是章号/章名要模型补
    hint_ch = _i(args.chapter) or next((_i(c.get("num")) for c in d.get("chapters", [])
                                        if isinstance(c, dict) and _i(c.get("episode")) == ep), 0)
    ch_title = next((str(c.get("title") or "").strip() for c in d.get("chapters", [])
                     if isinstance(c, dict) and _i(c.get("num")) == hint_ch), "")
    src_rel, src_text, hits, misses = pick_source(project, mine["dialogues"], hint_ch)

    # ── 台词：命中就照抄原文，没命中就明着打问号（绝不代填假引文）──
    # mode/source_type 由口型态派生（`check_fidelity.dialogue_provenance`）：
    # （心声）/旁白画外的出处口径是格式事实的推论，不是第二个判断，留槽只会让人填错。
    dialogue = []
    for i, (who, line, state) in enumerate(mine["dialogues"], 1):
        q = locate_quote(src_text, line) if src_text else None
        item = {"speaker": who, "line": line}
        mode, stype = cf.dialogue_provenance(who, state, q)
        if mode:
            item.update({"mode": mode, "source_quote": q or "{{TODO_QUOTE_%d}}" % i,
                         "source_type": stype})
            if not q:
                item["_why"] = ("这句的出处口径已由剧本标记定为 %s/%s，但引文还没定位："
                                "在 %s 里逐字找不到那句话，把 source_quote 换成原文里"
                                "逐字能找到的那一段" % (mode, stype,
                                              src_rel or "（没有可用源文件）"))
        else:
            item.update({"mode": "{{TODO_MODE_%d}}" % i,
                         "source_quote": "{{TODO_QUOTE_%d}}" % i,
                         "source_type": "{{TODO_SRCTYPE_%d}}" % i,
                         "_why": "这句在 %s 里逐字找不到：要么是本集改写/叙述转台词，"
                                 "要么源章判错了。按 fidelity.md 的证据分级写 mode，"
                                 "并把 source_quote 换成原文里逐字能找到的那一段"
                                 % (src_rel or "（没有可用源文件）")})
        dialogue.append(item)

    scenes = []
    # 一场不并一条：同名地点在本集出现两次（回祠堂），check_fidelity 按条目逐个配对，
    # 合并会让第二个剧本场景「在清单里没有条目」直接 FAIL。
    for si, place in enumerate(mine["scenes"], 1):
        sc = {"script_scene": place,
              "_填这七问": " · ".join("%s=%s" % (k, why) for k, why in FILL_INTENT)}
        for k, _why in FILL_INTENT:
            sc[k] = "{{TODO_S%d_%s}}" % (si, k.upper())
        sc["beats"] = ["{{TODO_S%d_BEAT_1}}" % si, "{{TODO_S%d_BEAT_2}}" % si,
                       "{{TODO_S%d_BEAT_3}}" % si]
        sc["function"] = "{{TODO_S%d_FUNCTION}}" % si
        sc["source"] = ("第%d章" % hint_ch) if hint_ch else "{{TODO_S%d_SOURCE}}" % si
        sc["static"] = False
        scenes.append(sc)

    manifest = {
        "episode": ep,
        "chapter": hint_ch or "{{TODO_CHAPTER}}",
        "chapter_title": ch_title or "{{TODO_CHAPTER_TITLE}}",
        "source_file": src_rel or "{{TODO_SOURCE_FILE}}",
        "source_span": "{{TODO_SOURCE_SPAN}}",
        "scenes": scenes,
        "facts": [{"id": "F%d" % (i + 1), "type": "{{TODO_TYPE}}",
                   "text": "{{TODO_FACT_%d}}" % (i + 1),
                   "source_quote": "{{TODO_FACT_QUOTE_%d}}" % (i + 1),
                   "shots": [mine["shots"][0] if mine["shots"] else 1],
                   "fidelity": "{{TODO_FIDELITY}}"} for i in range(2)],
        "dialogue": dialogue,
        "additions": [],
        "omissions": [],
        "_fill_help": ("> 本文件由 `ledger.py fill` 生成：台词出处是**逐字定位**出来的，"
                       "别手改已命中的 source_quote；只有打了 {{TODO_*}} 的位置才是留给你的判断。"
                       "填完跑 check_fidelity.py——残留的 TODO 槽会 FAIL，不会静默过关。"),
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")

    n_slot = len(SLOT_RE.findall(json.dumps(manifest, ensure_ascii=False)))
    print(f"✓ 已装配 {out_path}")
    print(f"  源章 {src_rel or '（chapters/ 里没有可读的切片）'} · "
          f"台词 {len(dialogue)} 句：逐字命中 {hits} 句（出处已照抄原文），"
          f"没命中 {misses} 句（打了槽，必须你自己补出处）")
    print(f"  待填判断位 {n_slot} 个：{len(scenes)} 场 × (意图 8 + 节拍 3 + 功能 1) + 事实 2 条 + 台词条目")
    print(f"  场次意图先答七个问题（谁要什么/谁挡着/手段/潜台词/价值/权力/节拍），"
          f"判据切片：{cmd_of('stage_plan.py')} --section references/fidelity.md#每集清单")
    print(f"  填完再跑：{cmd_of('check_fidelity.py')} --project \"{project}\" --episode {ep}"
          f"（或直接 `ledger.py record --verify` 一道门都不落）")
    print(f"  ⛔ 不许为了过关删槽或把 source_quote 留空——核对不了就出声，"
          f"改不出正确清单就记 {cmd_of('ledger.py')} record --question")
    # 装配即自检：剧本刚落盘就顺手跑它的机检，省掉模型单独问一轮。
    # ⛔ 这不替代独立门禁（record --verify / verify_all 照旧全跑），这里只是把当场能看见的
    # 红牌提前到写它的那一轮；保真门不在这里跑——清单此刻还是骨架，报「未填槽」是应该的。
    rc_cs, cs_out = _child([os.path.join(HERE, "check_script.py"), "--project", project,
                            "--episode", str(ep), "--fail-only"])
    if rc_cs == 0:
        print("  剧本机检 ✓（装配即自检，独立门禁仍由 record --verify 重跑）")
    else:
        print(f"  ✗ 剧本机检没过（退出码 {rc_cs}）：清单是给这一集做证据的，"
              f"先把剧本改到能过再填槽——改完重跑本命令要加 `--force`（会重出骨架）")
        for ln in (cs_out or "").strip().splitlines()[-6:]:
            print(f"    {ln}")
    return 0


# ───────────────────── 下一步：断点续跑的唯一入口 ─────────────────────

# 会话被打断、上下文被压缩之后，模型会做两件极贵的事：把已完成的工作复述一遍，
# 以及为了「想起判据」去读门禁源码。这条命令把两件事都替掉——状态只从磁盘取，
# 判据只从 gate_criteria.py 取。尺子（docs/run-log.jsonl）不是状态源，这里绝不读它。

NEXT_CAUTION = ("⛔ 落盘即进度：别复述已完成的工作，别 `grep` 门禁源码想起判据"
                "（判据跑 `gate_criteria.py`，0.6 秒）")


def episode_layers(project, ep):
    """一集各层产物的落盘状态（只看磁盘）。model 是 H3 创作源，prompts 是编译产物。"""
    fid = os.path.join(project, "fidelity", "ep-%03d.json" % ep)
    mdp = os.path.join(project, "model", "ep-%03d.json" % ep)
    prp = os.path.join(project, "prompts", "ep-%03d.md" % ep)
    return {"script": episode_script(project, ep),
            "manifest": fid if os.path.isfile(fid) else None,
            "model": mdp if os.path.isfile(mdp) else None,
            "prompts": prp if os.path.isfile(prp) else None}


def _eps_with_artifacts(project):
    """磁盘上写到过一半的集：剧本标题、清单、分镜里出现过的集号。"""
    out = set()
    for fn in glob.glob(os.path.join(project, "fidelity", "ep-*.json")):
        m = re.search(r"ep-(\d{3})\.json$", os.path.basename(fn))
        if m:
            out.add(int(m.group(1)))
    for fn in glob.glob(os.path.join(project, "prompts", "ep-*.md")):
        m = re.search(r"ep-(\d{3})\.md$", os.path.basename(fn))
        if m:
            out.add(int(m.group(1)))
    pat = _ep_re()
    for fp in sorted(glob.glob(os.path.join(project, "scripts", "ep-*.md"))):
        if "_模板" in os.path.basename(fp):
            continue
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                for m in pat.finditer(f.read()):
                    out.add(_i(m.group("num")))
        except OSError:
            continue
    return {e for e in out if e > 0}


def cmd_next(args):
    """本集缺哪一层 + 该跑的那一条命令。"""
    project = os.path.abspath(args.project)
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        print(f"  下一步：修好 {path_of(args.project)} 再重跑本命令（备份位 `.bak-*`，别删台账）",
              file=sys.stderr)
        return 2
    if not d:
        print("本集缺：台账")
        print(f"下一步：{cmd_of('ledger.py')} init --project \"{project}\" --name <书名>")
        print(f"  {NEXT_CAUTION}")
        return 0
    repair_config(args.project, d)

    done = _ints(d.get("episodes_done"))
    half = sorted(_eps_with_artifacts(project) - done)
    ep = _i(args.episode) or (half[0] if half else (max(done) + 1 if done else 1))
    chs = [c for c in d["chapters"] if isinstance(c, dict)]
    ch = _i(args.chapter) or (max((_i(c.get("num")) for c in chs), default=0) + 1)
    layers = episode_layers(project, ep)
    proj_q = f'"{project}"'

    # ① 原著还没切进来：没有这一章的切片，③ 就无法逐字核 source_quote
    ch_txt = os.path.join(project, "chapters", "ch-%03d.txt" % ch)
    if not os.path.isfile(ch_txt):
        print(f"第 {ep} 集（源章 {ch}）缺：原文切片 chapters/ch-{ch:03d}.txt")
        print(f"下一步：{cmd_of('novel_index.py')} --slice {proj_q} --from {ch} --to {ch}")
        print(f"  （它一并落盘摘要 chapters/ch-{ch:03d}.digest.md——③ 读摘要，别把原文读进上下文）")
        print(f"  {NEXT_CAUTION}")
        return 0

    # ② 证据表（保真清单）——③ 的产物，缺了就无法证明没编戏
    if not layers["manifest"]:
        print(f"第 {ep} 集缺：保真清单 fidelity/ep-{ep:03d}.json（③ 抽事件 + 逐字出处）")
        print(f"下一步：{cmd_of('ledger.py')} fill --project {proj_q} --episode {ep}")
        print(f"  它把台词逐字出处从原文里定位好，只留场次意图/节拍/事实的槽给你填；"
              f"格式切片只在卡住时取：{cmd_of('stage_plan.py')} "
              f"--section references/fidelity.md#每集清单")
        print(f"  写完清单再问一次：{cmd_of('ledger.py')} next --project {proj_q}")
        print(f"  {NEXT_CAUTION}")
        return 0

    # ③ 剧本
    if not layers["script"]:
        print(f"第 {ep} 集缺：剧本 scripts/ep-*.md（`## 第 {ep} 集` 标题一个文件都没有）")
        print(f"下一步：{cmd_of('gate_criteria.py')}   # 判据一条命令拿全，别读源码")
        print(f"        {cmd_of('stage_plan.py')} --stage write --emit-required --project {proj_q}")
        print(f"  {NEXT_CAUTION}")
        return 0

    # ④ 镜头提示词：模型是创作源，prompts 是编译产物
    if not layers["prompts"]:
        if not layers["model"]:
            print(f"第 {ep} 集缺：H3 创作模型 model/ep-{ep:03d}.json（只交剧本 = 半成品）")
            print(f"下一步：{cmd_of('drama.py')} scaffold --project {proj_q} --episode {ep}")
            print(f"  它把分段/主体/每镜剧本动作与台词都铺进 _context，你只填 5 个字典；"
                  f"装配前红项先跑 {cmd_of('drama.py')} preflight --project {proj_q} --episode {ep}")
            print(f"  投喂契约的人核四条仍要读：{cmd_of('stage_plan.py')} --stage h3 "
                  f"--emit-required --project {proj_q}")
        else:
            print(f"第 {ep} 集缺：编译后的镜头提示词 prompts/ep-{ep:03d}.md"
                  f"（模型已有，尚未编译或编译未通过）")
            print(f"下一步：{cmd_of('drama.py')} apply --project {proj_q} --episode {ep}")
            print(f"  apply 一次编译全部槽，先过完整性+H3 门再原子落盘；FAIL 只写 "
                  f"model/ep-{ep:03d}.candidate.md，prompts/ 不动")
        print(f"  {NEXT_CAUTION}")
        return 0

    # ⑤ 三层齐了：先过门禁，再登记
    print(f"第 {ep} 集三层产物齐（剧本 + 清单 + 分镜），台账{'已' if ep in done else '未'}登记")
    if ep in done:
        nxt = max(done) + 1
        print(f"下一步：本集已交完。先算下一章落点 "
              f"{cmd_of('ledger.py')} plan --project {proj_q} --new-chapter {ch + 1} --chapter-chars <字数>")
        print(f"        或直接接着写第 {nxt} 集：{cmd_of('ledger.py')} next --project {proj_q} --episode {nxt}")
    else:
        print(f"下一步：{cmd_of('ledger.py')} record --project {proj_q} "
              f"--episode {ep} --chapter {ch} --verify")
        print("        （--verify 把「出人物表 + 六道门只查本集」折进这一条，红则退 3）")
        print(f"        想先看门禁再登记就去掉 --verify："
              f"{cmd_of('verify_all.py')} --project {proj_q} --episode {ep} --brief")
    print(f"  {NEXT_CAUTION}")
    return 0


def cmd_selftest(_args):
    import contextlib
    import io
    import tempfile

    def run(fn, **kw):
        buf, ebuf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(ebuf):
            rc = fn(argparse.Namespace(**kw))
        return rc, buf.getvalue() + ebuf.getvalue()

    # A. 只知道一章：不传总字数也能建台账；集数仅由已登记完成集数推进
    d0 = tempfile.mkdtemp()
    args0 = argparse.Namespace(project=d0, name="测试", total_chars=0, chars_per_episode=0)
    assert cmd_init(args0) == 0
    tmpl = os.path.join(d0, "prompts", "_模板.md")
    assert os.path.isfile(tmpl), "init 应铺 prompts/_模板.md"
    assert "[subject_definitions]" in open(tmpl, encoding="utf-8").read(), "模板应含六段式段头"
    assert load(d0)["chars_per_episode"] == DEFAULT_CPE, "未传总字数时应回落到默认配额"
    assert cmd_status(argparse.Namespace(project=d0)) == 0
    _, out = run(cmd_plan, project=d0, new_chapter=1, chapter_chars=3120)
    assert "建议从第 1 集继续" in out and "不按字符数分配集数" in out, out

    # A2. 模板产物自带 v2 契约：新项目开局即进新稿，不靠模型「自觉写声明」
    #     （check_delivery 判新旧只认这两行；模板漏写 = FAIL 门永远退化成 WARN）。
    import check_delivery
    with open(os.path.join(d0, "assets", "场景提示词.md"), encoding="utf-8") as f:
        scene_tmpl = f.read()
    with open(os.path.join(d0, "04-素材接线单.md"), encoding="utf-8") as f:
        wiring_tmpl = f.read()
    assert check_delivery.CONTRACT_V2_BLOCK_RE.search(scene_tmpl), "场景模板缺 `九宫格契约：v2`"
    assert check_delivery.NINE_GRID_DECL_RE.search(scene_tmpl), "场景模板缺「全图共 9 格」"
    assert check_delivery.CONTRACT_V2_WIRING_RE.search(wiring_tmpl), "接线单模板缺 `资产契约：v2`"

    # B. 总字数只记录来源规模，不反算集数或切点
    d = tempfile.mkdtemp()
    args = argparse.Namespace(project=d, name="测试", total_chars=400000, chars_per_episode=0)
    assert cmd_init(args) == 0
    data = load(d)
    assert data["chars_per_episode"] == DEFAULT_CPE, f"来源总字数不得改变容量提示：{data['chars_per_episode']}"

    # B2. 只给总字数：仍使用非约束性容量提示，不生成总集数
    d_b2 = tempfile.mkdtemp()
    args_b2 = argparse.Namespace(project=d_b2, name="测试", total_chars=400000,
                                 chars_per_episode=0)
    assert cmd_init(args_b2) == 0
    data_b2 = load(d_b2)
    assert "target_episodes" not in data_b2
    assert abs(data_b2["chars_per_episode"] - DEFAULT_CPE) <= DEFAULT_CPE * 0.05, \
        f"配额应贴近 {DEFAULT_CPE}（整除取整误差可容忍），实际 {data_b2['chars_per_episode']}"

    plan = argparse.Namespace(project=d, new_chapter=1, chapter_chars=3000)
    assert cmd_plan(plan) == 0
    plan2 = argparse.Namespace(project=d, new_chapter=2, chapter_chars=3000)
    assert cmd_plan(plan2) == 0
    assert cmd_status(argparse.Namespace(project=d)) == 0
    os.makedirs(os.path.join(d, "scripts"), exist_ok=True)  # init 已铺骨架
    with open(os.path.join(d, "scripts", "ep-001-002.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 集 · 甲\n\n## 第 2 集 · 乙\n")
    data["episodes_done"] = [1, 2]
    save(d, data)
    assert cmd_verify(argparse.Namespace(project=d)) == 0, "应校验一致"

    # C. 手工编辑出的残缺台账：缺字段要兜底，不能崩
    d_c = tempfile.mkdtemp()
    with open(os.path.join(d_c, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "残缺", "chars_per_episode": 3000,
                   "chapters": [{"num": 1, "title": "第一章"}]}, f)
    assert cmd_status(argparse.Namespace(project=d_c)) == 0, "缺字段的台账 status 不应崩"
    assert cmd_plan(argparse.Namespace(project=d_c, new_chapter=2,
                                       chapter_chars=3000)) == 0, "缺字段的台账 plan 不应崩"
    assert cmd_verify(argparse.Namespace(project=d_c)) == 0, "缺字段的台账 verify 不应崩"

    # C2. 缺配额：自动按默认值自愈（不再让用户重跑 init 丢数据）
    d_c2 = tempfile.mkdtemp()
    with open(os.path.join(d_c2, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "没配额"}, f)
    rc_c2, out_c2 = run(cmd_plan, project=d_c2, new_chapter=1, chapter_chars=3000)
    assert rc_c2 == 0 and "已按默认" in out_c2, f"缺配额应自愈：{rc_c2} {out_c2}"
    assert load(d_c2)["chars_per_episode"] == DEFAULT_CPE, "自愈后应写回默认配额"

    # C2b. 下一集序号只依据已登记完成集数，不依据字数配额或旧总集数。
    d_c2b = tempfile.mkdtemp()
    with open(os.path.join(d_c2b, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "拆章", "chars_per_episode": 3000,
                   "chapters": [{"num": 1, "title": "第一章", "chars": 2626, "episode": 1}],
                   "episodes_done": [1, 2]}, f)
    rc_c2b, out_c2b = run(cmd_plan, project=d_c2b, new_chapter=2, chapter_chars=2800)
    assert rc_c2b == 0, f"plan 应成功：{rc_c2b}"
    assert "第 3 集" in out_c2b, \
        f"第 1 章已占第 1-2 集，下一章应落在第 3 集，实际输出：{out_c2b}"

    # C3. init 覆盖保护：默认拒绝；--force 先备份再重建
    rc_i, out_i = run(cmd_init, project=d_c2, name="重来", total_chars=0,
                      chars_per_episode=0)
    assert rc_i == 2 and "--force" in out_i, f"已存在时应拒绝并提示 --force：{rc_i} {out_i}"
    rc_if, out_if = run(cmd_init, project=d_c2, name="重来", total_chars=0,
                        chars_per_episode=0, force=True)
    assert rc_if == 0 and "已备份" in out_if, f"--force 应先备份：{rc_if} {out_if}"
    assert glob.glob(os.path.join(d_c2, "ledger.json.bak-*")), "--force 未生成备份"

    # C4. 同一本书的第二个项目：init 必须拒绝并给出续跑命令
    #     （新会话换个 workdir 就跑同一本 = 台账归零 + 人物/场景提示词重提一遍，最贵的误操作）
    d_c4 = tempfile.mkdtemp()                       # 当作 chats/<日期>/
    a_dir = os.path.join(d_c4, "new-chat-1", "古神塔")
    b_dir = os.path.join(d_c4, "new-chat-2", "古神塔")
    rc_a, out_a = run(cmd_init, project=a_dir, name="古神塔", total_chars=0,
                      chars_per_episode=0)
    assert rc_a == 0, f"第一本新书应能建：{rc_a} {out_a}"
    rc_b, out_b = run(cmd_init, project=b_dir, name="古神塔", total_chars=0,
                      chars_per_episode=0)
    assert rc_b == 2, f"同书第二个项目应拒绝：{rc_b} {out_b}"
    for want in (a_dir, "已经有", "preflight", "--force"):
        assert want in out_b, f"拒绝文案要给出路（缺 {want}）：{out_b}"
    # 缺台账的命令（status）也该先指回老项目，而不是劝人 init
    rc_s, out_s = run(cmd_status, project=b_dir)
    assert rc_s == 2 and a_dir in out_s and "续跑" in out_s, f"status 应指回已有项目：{rc_s} {out_s}"
    # 书名带空格/标点差不该被当成两本
    rc_sp, out_sp = run(cmd_init, project=os.path.join(d_c4, "new-chat-3", "古神塔 "),
                        name="古神·塔", total_chars=0, chars_per_episode=0)
    assert rc_sp == 2 and "已经有" in out_sp, f"归一化没生效：{rc_sp} {out_sp}"
    rc_bf, out_bf = run(cmd_init, project=b_dir, name="古神塔", total_chars=0,
                        chars_per_episode=0, force=True)
    assert rc_bf == 0, f"--force 仍要能另起一本：{rc_bf} {out_bf}"

    # C5. 项目根锚定：在项目子目录里也能回到根；系统临时目录是边界，不跨会话串项目
    assert find_project(os.path.join(a_dir, "scripts")) == os.path.abspath(a_dir), "子目录该回到项目根"
    assert find_project(d_c4) == "", "空目录没有项目根"
    assert nearby_projects(d_c2) == [], "临时目录是边界：不许把别的会话的临时项目认成同一本"

    # C4. 爆点间隔：status 与 plan 必须同口径（17 集完成 + 第 9 集爆点 → 第 18 集告警）
    d_c4 = tempfile.mkdtemp()
    chapters = [{"num": i, "title": "", "chars": 3000, "episode": i, "events": ""}
                for i in range(1, 18)]
    with open(os.path.join(d_c4, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "爆点", "chars_per_episode": 3000,
                   "chapters": chapters, "episodes_done": list(range(1, 18)),
                   "big_beats": [9]}, f)
    rc_s, out_s = run(cmd_status, project=d_c4)
    assert rc_s == 0 and "已 9 集" in out_s, f"status 应告警爆点间隔：{out_s}"
    rc_p, out_p = run(cmd_plan, project=d_c4, new_chapter=18, chapter_chars=3000)
    assert rc_p == 0 and "已 9 集" in out_p, f"plan 应告警爆点间隔：{out_p}"

    # E. 源章修订打标：只标过期集，不动稿子
    d_e = tempfile.mkdtemp()
    with open(os.path.join(d_e, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "修订", "chars_per_episode": 3000,
                   "chapters": [{"num": 1, "title": "甲", "chars": 3000, "episode": 1},
                                {"num": 2, "title": "乙", "chars": 3000, "episode": 2},
                                {"num": 3, "title": "丙", "chars": 3000, "episode": 3}],
                   "episodes_done": [1, 2, 3]}, f)
    rc_r, out_r = run(cmd_revise, project=d_e, chapter=2, note="改了乙的动机", clear=False)
    assert rc_r == 0, f"revise 应成功：{rc_r} {out_r}"
    assert "第 2 章「乙」为修订稿" in out_r and "改了乙的动机" in out_r, f"revise 应回显章与 note：{out_r}"
    assert "受影响已完成集：第 2、3 集" in out_r, f"第 2 章改了应波及 2、3 集：{out_r}"
    assert "第 1 集" not in out_r, f"第 1 章没改，第 1 集不该被牵连：{out_r}"
    assert "check_fidelity.py" in out_r and "蒙混" in out_r, f"应给重核命令并堵住蒙混：{out_r}"
    data_e = load(d_e)
    assert stale_episodes(data_e) == {2, 3}, f"过期集算错：{stale_episodes(data_e)}"
    assert data_e["chapters"][0].get("revised_at") is None, "第 1 章不该被打标"
    rc_st, out_st = run(cmd_status, project=d_e)
    assert rc_st == 0 and "源章修订：第 2 章" in out_st, f"status 应回显修订：{out_st}"
    # 重核过后撤销：标记不该自己赖着不走
    rc_c, out_c = run(cmd_revise, project=d_e, chapter=2, note="", clear=True)
    assert rc_c == 0 and "已撤销" in out_c, f"--clear 应撤销标记：{rc_c} {out_c}"
    assert stale_episodes(load(d_e)) == set(), "撤销后不该再有过期集"
    rc_st2, out_st2 = run(cmd_status, project=d_e)
    assert "源章修订" not in out_st2, f"撤销后 status 不该再告警：{out_st2}"
    # 修订章之后还没有写完的集：不该编造受影响集号
    d_e2 = tempfile.mkdtemp()
    with open(os.path.join(d_e2, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "修订2", "chars_per_episode": 3000,
                   "chapters": [{"num": 1, "episode": 1}, {"num": 2, "episode": 2}],
                   "episodes_done": ["1", 2, "x"]}, f)   # 顺手喂脏值：字符串集号 + 非数字
    assert stale_episodes(load(d_e2)) == set()
    rc_r2, out_r2 = run(cmd_revise, project=d_e2, chapter=2, note="", clear=False)
    assert rc_r2 == 0 and "受影响已完成集：第 2 集" in out_r2, f"打标第 2 章应波及第 2 集：{out_r2}"
    rc_r3, out_r3 = run(cmd_revise, project=d_e2, chapter=9, note="", clear=False)
    assert rc_r3 == 2 and "第 9 章" in out_r3, f"没记录过的章不该瞎打标：{rc_r3} {out_r3}"
    rc_r0, out_r0 = run(cmd_revise, project=d_e2, chapter=0, note="", clear=False)
    assert rc_r0 == 2 and "正整数" in out_r0, f"章号 0/负数应直接拒：{rc_r0} {out_r0}"
    with open(os.path.join(d_e2, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "修订3", "chars_per_episode": 3000,
                   "chapters": [{"num": 3, "episode": 3}], "episodes_done": [1]}, f)
    rc_r4, out_r4 = run(cmd_revise, project=d_e2, chapter=3, note="", clear=False)
    assert rc_r4 == 0 and "受影响已完成集：无" in out_r4, f"该章之后没写完的集，应说无：{out_r4}"

    # 带理由豁免：唯一合法的越门通道。没理由拒收、码写错拒收、能列出、能撤销
    rc_w0, out_w0 = run(cmd_waive, project=d_e2, code="h3.lock", episode=None, reason="",
                        list=False, undo=False)
    assert rc_w0 == 2 and "理由" in out_w0, f"不写理由应拒收：{rc_w0} {out_w0}"
    rc_w1, out_w1 = run(cmd_waive, project=d_e2, code="没个像样的码", episode=None,
                        reason="测试", list=False, undo=False)
    assert rc_w1 == 2 and "不像规则码" in out_w1, f"码写错应拒收：{rc_w1} {out_w1}"
    rc_w2, out_w2 = run(cmd_waive, project=d_e2, code="h3.lock", episode=3,
                        reason="成片前重编译", list=False, undo=False)
    assert rc_w2 == 0 and "已豁免" in out_w2, f"带理由应登记：{rc_w2} {out_w2}"
    ov = load(d_e2)["overrides"]
    assert ov == [{"code": "h3.lock", "episode": 3, "reason": "成片前重编译",
                   "at": ov[0]["at"]}], f"overrides 结构不对：{ov}"
    rc_w3, out_w3 = run(cmd_waive, project=d_e2, code="", episode=None, reason="",
                        list=True, undo=False)
    assert rc_w3 == 0 and "h3.lock" in out_w3 and "第 3 集" in out_w3, f"--list 应回显：{out_w3}"
    # 豁免真被门禁吃到：check_delivery 读同一份 overrides，FAIL 降成不阻塞
    import gate_waivers
    tag = gate_waivers.apply(d_e2, "h3", [("FAIL", "第 3 集编译锁：源文件已变")])
    assert tag[0][0] == "WAIVED", f"台账里的豁免没被门禁吃到：{tag}"
    tag4 = gate_waivers.apply(d_e2, "h3", [("FAIL", "第 4 集编译锁：源文件已变")])
    assert tag4[0][0] == "FAIL", f"豁免不该跨集生效：{tag4}"
    rc_w4, out_w4 = run(cmd_waive, project=d_e2, code="h3.lock", episode=3, reason="",
                        list=False, undo=True)
    assert rc_w4 == 0 and "已撤销" in out_w4, f"--undo 应撤销：{rc_w4} {out_w4}"
    assert load(d_e2)["overrides"] == [], "撤销后不该留条目"
    rc_w5, out_w5 = run(cmd_waive, project=d_e2, code="h3.lock", episode=None, reason="",
                        list=False, undo=True)
    assert rc_w5 == 2 and "没有匹配" in out_w5, f"撤销不存在的豁免应出声：{rc_w5} {out_w5}"

    # D. JSON 损坏：友好报错 rc=2，不抛 Traceback
    d_d = tempfile.mkdtemp()
    with open(os.path.join(d_d, "ledger.json"), "w", encoding="utf-8") as f:
        f.write('{"project": "损坏",}')          # 尾逗号
    for fn in (cmd_status, cmd_verify):
        rc_d, out_d = run(fn, project=d_d)
        assert rc_d == 2, f"损坏台账应 rc=2，实际 {rc_d}"
        assert "损坏" in out_d and "Traceback" not in out_d, f"应报出行号而非栈：{out_d}"

    # E. 脏值台账（模型手写 JSON 的常态）：数字写成字符串、章节里混进字符串、
    #    episodes_done 混进「第 3 集」——只能跳过并明确报出来，绝不能抛栈，也绝不能静默当成 0
    d_e3 = tempfile.mkdtemp()
    with open(os.path.join(d_e3, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump({"project": "脏值", "total_chars": "30000",
                   "chars_per_episode": "3000",
                   "chapters": [{"num": "1", "chars": "1200", "episode": "1", "title": "甲"},
                                "第二章写成字符串了",
                                {"num": 3, "chars": None, "episode": 2}],
                   "episodes_done": ["1", 2, "第 3 集", None],
                   "foreshadows": ["伏笔写成字符串", {"planted_ch": "2"}],
                   "characters": [{"name": "甲"}, "乙"]}, f)
    for fn in (cmd_status, cmd_verify):
        rc_e, out_e = run(fn, project=d_e3)
        assert rc_e in (0, 1), f"脏值台账不该崩（rc={rc_e}）：{out_e}"
        assert "Traceback" not in out_e, f"脏值应友好处理而非抛栈：{out_e}"
    rc_e, out_e = run(cmd_status, project=d_e3)
    assert "读不出集号" in out_e and "第 3 集" in out_e, f"应点名 episodes_done 脏值：{out_e}"
    assert "不是对象" in out_e, f"应点名 chapters 里的字符串条目：{out_e}"
    assert "已完成 2 集" in out_e, f"'1' 与 2 应认作 2 集（字符串数字要能吃）：{out_e}"
    assert "未回收伏笔 1 条" in out_e, f"伏笔字符串条目应跳过、对象条目仍算：{out_e}"

    # F. record：⑦ 更新台账从「手改大 JSON」变成一条命令；缺产物不许登记
    d_f = tempfile.mkdtemp()
    assert cmd_init(argparse.Namespace(project=d_f, name="登记", total_chars=30000,
                                       chars_per_episode=0)) == 0

    def rec(**kw):
        base = dict(project=d_f, episode=1, chapter=0, chapter_chars=0, title="",
                    events="", beat=False, emotion_beat="", foreshadow=None,
                    resolve_foreshadow=None, outfit=None, must_keep=None,
                    character=None, question=None, verify=False)
        base.update(kw)
        return run(cmd_record, **base)

    def write_three(project, ep, body=None):
        """铺齐一集的三层产物：剧本标题 / 保真清单 / 镜头提示词。"""
        with open(os.path.join(project, "scripts", f"ep-{ep:03d}.md"), "w",
                  encoding="utf-8") as f:
            f.write(body or f"## 第 {ep} 集 · 测试\n")
        with open(os.path.join(project, "fidelity", f"ep-{ep:03d}.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"episode": ep, "chapter": ep, "chapter_title": f"第{ep}章",
                       "source_file": f"chapters/ch-{ep:03d}.txt"}, f, ensure_ascii=False)
        with open(os.path.join(project, "prompts", f"ep-{ep:03d}.md"), "w",
                  encoding="utf-8") as f:
            f.write("[subject_definitions]\n")

    rc, out = rec()
    assert rc == 2 and "还不能登记" in out, f"空项目不许登记：{rc} {out}"
    assert "scripts/" in out and "fidelity/ep-001.json" in out and "prompts/ep-001.md" in out, \
        f"应点名三层各缺什么：{out}"
    assert "⛔" in out and "放宽门禁" in out, f"应堵住「改判据来关门」：{out}"

    # 只有剧本 + 清单：仍不许登记（镜头提示词没写就不算交完）
    with open(os.path.join(d_f, "scripts", "ep-001.md"), "w", encoding="utf-8") as f:
        f.write("## 第 1 集 · 起势\n")
    src = "叶飞" + "祠堂撕婚书" * 10          # 非空白 52 字，换行不计
    os.makedirs(os.path.join(d_f, "chapters"), exist_ok=True)
    with open(os.path.join(d_f, "chapters", "ch-001.txt"), "w", encoding="utf-8") as f:
        f.write(src + "\n\n")
    with open(os.path.join(d_f, "fidelity", "ep-001.json"), "w", encoding="utf-8") as f:
        json.dump({"episode": 1, "chapter": 1, "chapter_title": "第一章",
                   "source_file": "chapters/ch-001.txt"}, f, ensure_ascii=False)
    rc, out = rec()
    assert rc == 2 and "镜头提示词" in out, f"缺分镜不该登记：{rc} {out}"
    with open(os.path.join(d_f, "prompts", "ep-001.md"), "w", encoding="utf-8") as f:
        f.write("[subject_definitions]\n")

    rc, out = rec(events="祠堂撕婚·叶飞被逐")
    assert rc == 0, f"三层齐全应登记成功：{rc} {out}"
    assert "实读 chapters/ch-001.txt" in out, f"字数要报来源：{out}"
    assert "第 1 章「第一章」52 字" in out, f"章号/章名/字数应回显：{out}"
    data_f = load(d_f)
    ch1 = data_f["chapters"][0]
    assert ch1["num"] == 1 and ch1["chars"] == 52 and ch1["episode"] == 1, ch1
    assert ch1["events"] == "祠堂撕婚·叶飞被逐" and data_f["episodes_done"] == [1]
    assert "--events 空着" not in out

    # 幂等：同一集同一章再 record 一次不该重复计数（重复计数会把后面所有集号带偏）
    rc, out = rec(events="重写一遍")
    assert rc == 0 and "不重复计数" in out, f"重复 record 应幂等：{rc} {out}"
    data_f = load(d_f)
    assert len(data_f["chapters"]) == 1 and data_f["episodes_done"] == [1]
    assert data_f["chapters"][0]["chars"] == 52, "同一章不该被 --chapter-chars 悄悄改写"

    # 一集跨两章：分别登记，累计字数相加、集号不变
    rc, out = rec(chapter=2, chapter_chars=1500)
    assert rc == 0 and len(load(d_f)["chapters"]) == 2, f"第二章应新增条目：{rc} {out}"
    assert load(d_f)["episodes_done"] == [1], "同一集第二次 record 不该冒出第 2 集"
    assert "已完成 1 集" in out, f"集数应按集去重：{out}"

    # 附带项：一次写完爆点/张力/伏笔/换装/名场面/待拍板/新人物
    write_three(d_f, 2)
    rc, out = rec(episode=2, chapter=3, chapter_chars=2000, events="反杀", beat=True,
                  emotion_beat="8|反杀·高潮|旁观者喊出招式名", foreshadow=["玉佩认亲"],
                  outfit=["叶飞|宗门服|一身洗得发白的青色宗门服|CHR-006"], must_keep=["当众退婚"],
                  question=["要不要在本集露脸"], character=["叶飞|杂役弟子|主角|短句、硬，不解释"])
    assert rc == 0, f"附带项登记应成功：{rc} {out}"
    data_f = load(d_f)
    assert data_f["big_beats"] == [2] and data_f["episodes_done"] == [1, 2]
    assert data_f["emotion_beats"] == [{"episode": 2, "tension": 8.0, "beat": "反杀·高潮",
                                       "note": "旁观者喊出招式名"}], data_f["emotion_beats"]
    assert data_f["outfit_events"] and data_f["outfit_events"][0]["chapter"] == 3
    assert data_f["outfit_events"][0]["code"] == "CHR-006"
    assert data_f["characters"][0]["outfits"] == [
        {"name": "宗门服", "code": "CHR-006", "since_ep": 2}], \
        f"--outfit 给了图号就该挂进该角色 outfits：{data_f['characters'][0]}"
    assert "没给图号" not in out, f"给了 4 段不该再警告缺图号：{out}"
    assert data_f["must_keep_scenes"] == ["当众退婚"]
    assert data_f["open_questions"] == ["要不要在本集露脸"]
    assert char_names(data_f) == ["叶飞"]
    # 竖线记录的每一段里带顿号/逗号是正文，不是分隔符：拆了会凭空多出两个人物
    assert data_f["characters"][0]["voice"] == "短句、硬，不解释", \
        f"--character 第 4 段被逗号切掉了：{data_f['characters'][0]!r}"
    assert len(data_f["characters"]) == 1, \
        f"一条 --character 只该落一个人物：{[c['name'] for c in data_f['characters']]}"
    assert "中爆点✓" in out and "张力8（反杀·高潮）" in out, f"附带项要回显：{out}"
    assert "02-人物表.md 是生成物" in out, f"加人物后应提示重跑 build_cast：{out}"
    rc_s, out_s = run(cmd_status, project=d_f)
    assert rc_s == 0 and "叶飞" in out_s and "玉佩认亲" in out_s and "当众退婚" not in out_s, \
        f"status 应能读回 record 写的条目：{out_s}"
    assert "待用户拍板 1 条" in out_s, f"open_questions 应回显：{out_s}"

    # 回收伏笔：按内容找到那一条并盖上集号
    write_three(d_f, 3)
    rc, out = rec(episode=3, chapter=4, chapter_chars=1200, resolve_foreshadow=["玉佩"])
    assert rc == 0 and "回收伏笔 1" in out, f"应回收并回显：{rc} {out}"
    assert load(d_f)["foreshadows"][0]["resolved_ep"] == 3
    assert load(d_f)["chapters"][-1]["num"] == 4, "章号以 --chapter 为准，不该和上一集撞章"

    # 裸字符串（模型直接写 --foreshadow 内容）不该被拆成单字去匹配
    write_three(d_f, 4)
    rc, out = rec(episode=4, chapter=9, chapter_chars=1000, foreshadow="巷口的瞎眼道士")
    assert rc == 0 and "埋伏笔 1" in out, f"裸字符串应当一条：{rc} {out}"
    fs_new = [f for f in load(d_f)["foreshadows"] if isinstance(f, dict)]
    assert [f["text"] for f in fs_new] == ["玉佩认亲", "巷口的瞎眼道士"], fs_new

    # 只给三段（老写法）：换装照样记，但明确出声——缺图号等于下次不知道取哪一套出图
    rc, out = rec(episode=4, chapter=9, chapter_chars=1000,
                  outfit=["叶飞|血袍|一身被血浸透的暗红长袍"])
    assert rc == 0 and "没给图号" in out, f"缺第 4 段应出声：{rc} {out}"
    assert len(load(d_f)["characters"][0]["outfits"]) == 1, "缺图号不该凭空挂一套服装"

    # 乱填一律拒收，且不许写坏半个台账
    before = json.dumps(load(d_f), ensure_ascii=False, sort_keys=True)
    bad_cases = [
        (dict(emotion_beat="12|反杀|x"), "0-10"),
        (dict(emotion_beat="八|反杀|x"), "张力数"),
        (dict(outfit=["甲|乙|丙|丁|戊"]), "最多 4 段"),
        (dict(outfit=["甲"]), "至少给「角色|服装」"),
        (dict(resolve_foreshadow=["根本没埋过的东西"]), "record --foreshadow"),
        (dict(character=["|杂役"]), "没名字"),
        (dict(episode=0), "正整数"),
    ]
    for kw, want in bad_cases:
        call = dict(episode=4, chapter=9, chapter_chars=1000)
        call.update(kw)
        rc_b, out_b = rec(**call)
        assert rc_b == 2 and want in out_b, f"{kw} 应被拒（要含「{want}」）：{rc_b} {out_b}"
    assert json.dumps(load(d_f), ensure_ascii=False, sort_keys=True) == before, \
        "校验失败的 record 不该动过台账"

    # 章号既不在清单也没给 / 原文读不到又没给字数 → 都要问清，不许瞎猜
    d_g = tempfile.mkdtemp()
    assert cmd_init(argparse.Namespace(project=d_g, name="缺依据", total_chars=0,
                                       chars_per_episode=0)) == 0
    write_three(d_g, 1)
    with open(os.path.join(d_g, "fidelity", "ep-001.json"), "w", encoding="utf-8") as f:
        f.write('{"episode": 1,')          # 坏清单：读不出 chapter，也不该抛栈
    rec_g = dict(project=d_g, episode=1, chapter=0, chapter_chars=0, title="",
                 events="甲", beat=False, emotion_beat="", foreshadow=None,
                 resolve_foreshadow=None, outfit=None, must_keep=None, question=None,
                 character=None)
    rc_c, out_c = run(cmd_record, **rec_g)
    assert rc_c == 2 and "第几章" in out_c, f"清单没填 chapter 应问章号：{rc_c} {out_c}"
    with open(os.path.join(d_g, "fidelity", "ep-001.json"), "w", encoding="utf-8") as f:
        json.dump({"episode": 1, "chapter": 1, "source_file": "chapters/没了.txt"}, f)
    rc_c2, out_c2 = run(cmd_record, **rec_g)
    assert rc_c2 == 2 and "多少字" in out_c2 and "--chapter-chars" in out_c2, \
        f"原文读不到应问字数而不是猜：{rc_c2} {out_c2}"

    # N. next：断点续跑只看磁盘，一层一层点名缺什么、下一条跑什么
    d_n = tempfile.mkdtemp()
    assert cmd_init(argparse.Namespace(project=d_n, name="续跑", total_chars=0,
                                       chars_per_episode=0)) == 0
    rc_n, out_n = run(cmd_next, project=d_n, episode=0, chapter=0)
    assert rc_n == 0 and "novel_index.py" in out_n and "--slice" in out_n and "ch-001.txt" in out_n, \
            f"没切片时应给切章那条命令：{rc_n} {out_n}"
    assert "run-log" not in out_n, "next 的状态只许来自磁盘，不许来自尺子（run-log）"

    os.makedirs(os.path.join(d_n, "chapters"), exist_ok=True)
    with open(os.path.join(d_n, "chapters", "ch-001.txt"), "w", encoding="utf-8") as f:
        f.write("他握紧了剑。\n")
    _, out_n = run(cmd_next, project=d_n, episode=0, chapter=0)
    assert "fidelity/ep-001.json" in out_n and "references/fidelity.md#每集清单" in out_n, \
        f"缺清单应指到格式切片：{out_n}"

    with open(os.path.join(d_n, "fidelity", "ep-001.json"), "w", encoding="utf-8") as f:
        json.dump({"episode": 1, "chapter": 1, "source_file": "chapters/ch-001.txt"}, f)
    _, out_n = run(cmd_next, project=d_n, episode=0, chapter=0)
    assert "gate_criteria.py" in out_n and "--stage write --emit-required" in out_n, \
        f"缺剧本应给判据表 + 写作阶段切片：{out_n}"
    assert "\n下一步：" in out_n and out_n.count("下一步：") == 1, \
        f"next 只许给一个「下一步」，两条并列就变成让人自己挑：{out_n}"

    write_three(d_n, 1, body="## 第 1 集 · 甲\n")   # 三层一次铺齐（剧本文件名带集号）
    _, out_n = run(cmd_next, project=d_n, episode=0, chapter=0)
    assert "三层产物齐" in out_n and "--episode 1 --brief" in out_n and "record" in out_n, \
        f"三层齐应给机检 + 登记：{out_n}"
    assert len(out_n) < 1200, f"next 是每轮都要读的东西，必须短（{len(out_n)} 字符）"

    rc_n, out_n = run(cmd_record, project=d_n, episode=1, chapter=1, chapter_chars=6,
                      title="第1章", events="测试", emotion_beat="", foreshadow=[],
                      resolve_foreshadow=[], outfit=[], must_keep=[], question=[],
                      character=[], beat=False)
    assert rc_n == 0, f"三层齐了 record 该成功：{rc_n} {out_n}"
    _, out_n = run(cmd_next, project=d_n, episode=0, chapter=0)
    assert "ch-002.txt" in out_n and "--from 2" in out_n, \
        f"第 1 集交完应把指针交给源章 2 的切片：{out_n}"
    _, out_n = run(cmd_next, project=d_n, episode=1, chapter=1)
    assert "已交完" in out_n and "--new-chapter 2" in out_n, \
        f"明问已登记的集，应给「已交完 + 下一章落点」：{out_n}"

    # O. fill：证据表骨架——逐字转写归机器，判断归模型，两道门各自守住
    import check_fidelity as cf
    from drama_format import SLOT_RE
    gold = os.path.join(os.path.dirname(HERE), "tests", "fixtures", "golden")
    d_f2 = os.path.join(tempfile.mkdtemp(), "p")
    shutil.copytree(gold, d_f2)
    # 金样例三集都写完了，清单也填好了——先拿第 1 集的清单当「已经交过货」的反例：
    # fill 不许静默覆盖它（那等于把逐字核对过的出处冲掉）
    rc_dup, out_dup = run(cmd_fill, project=d_f2, episode=1, chapter=0, force=False)
    assert rc_dup == 2 and "已存在且不是骨架" in out_dup, \
        f"已填完的清单不许被骨架冲掉：{rc_dup} {out_dup}"
    os.remove(os.path.join(d_f2, "fidelity", "ep-001.json"))
    rc_f, out_f = run(cmd_fill, project=d_f2, episode=1, chapter=0, force=False)
    assert rc_f == 0, f"金样例该能出骨架：{rc_f} {out_f}"
    assert "逐字命中 19 句" in out_f and "没命中 0 句" in out_f, f"金样例台词应全数命中原文：{out_f}"
    skel, _ = cf.load_manifest(os.path.join(d_f2, "fidelity", "ep-001.json"))
    src_txt, _e = cf.read_source(d_f2, skel["source_file"])
    assert all(cf.norm(d["source_quote"]) in cf.norm(src_txt) for d in skel["dialogue"]), \
        "自动定位出来的出处必须在原文里逐字找得到"
    assert not any(k not in d for k in ("mode", "source_quote", "source_type")
                   for d in skel["dialogue"]), "命中的台词不该留空字段"
    # （心声）那一句的出处口径由口型态派生：monologue_to_vo/monologue，不是 verbatim/dialogue。
    # 金样例第 1 集里只有那一句是心声，数量必须正好是 1——多一条就是有人在乱标。
    inner = [d for d in skel["dialogue"] if d["mode"] == "monologue_to_vo"]
    assert len(inner) == 1 and inner[0]["source_type"] == "monologue" \
        and inner[0]["line"] == "他避开的不是我的手。", \
        f"（心声）台词的出处口径没按口型态派生：{inner}"
    # 骨架必须被保真门抓住，而且不许出 stats（那会让报表读起来像核过了）
    iss_f, st_f = cf.check_project(d_f2, want={1})
    assert any(lv == "FAIL" and "未填槽" in x for lv, x in iss_f), f"骨架该 FAIL：{iss_f}"
    assert 1 not in st_f, f"骨架不该有 stats：{sorted(st_f)}"
    # 反例 1：原文里没有的台词——打槽交回模型，绝不代填假引文
    spath = episode_script(d_f2, 1)          # 金样例一份文件写三集，路径得问出来别猜
    with open(spath, encoding="utf-8") as f:
        _s = f.read()
    with open(spath, "w", encoding="utf-8") as f:
        f.write(_s.replace("都错了。", "都错了。\n林晚：这句原文里根本没有。", 1))
    rc_f2, out_f2 = run(cmd_fill, project=d_f2, episode=1, chapter=0, force=True)
    assert rc_f2 == 0 and "没命中 1 句" in out_f2, f"编出来的台词该被点出来：{rc_f2} {out_f2}"
    skel2, _ = cf.load_manifest(os.path.join(d_f2, "fidelity", "ep-001.json"))
    hole = [d for d in skel2["dialogue"] if "这句原文里根本没有" in d["line"]]
    assert hole and "{{TODO_QUOTE" in json.dumps(hole[0], ensure_ascii=False), \
        f"核不上的台词必须打槽而不是编出处：{hole}"
    assert all(cf.norm(d["source_quote"]) in cf.norm(src_txt)
               for d in skel2["dialogue"] if not d["source_quote"].startswith("{{")), \
        "自动填的出处里混进了一条原文没有的——脚本在代填假引文"
    # 反例 2：已存在的清单不许静默覆盖（那是把已核对过的出处冲掉）
    rc_f3, out_f3 = run(cmd_fill, project=d_f2, episode=1, chapter=0, force=False)
    assert rc_f3 == 2 and "骨架" in out_f3, f"重复 fill 要出声并给出下一步：{rc_f3} {out_f3}"
    # 把判断位填上（借金样例的手写内容）→ 骨架就该变成一份过门的证据表
    gold_man, _ = cf.load_manifest(os.path.join(gold, "fidelity", "ep-001.json"))
    done = dict(skel2)
    done.update({"source_span": gold_man["source_span"], "scenes": gold_man["scenes"],
                 "facts": gold_man["facts"], "additions": gold_man["additions"],
                 "omissions": gold_man["omissions"], "_fill_help": None})
    for d in done["dialogue"]:
        if "这句原文里根本没有" in d["line"]:
            d.update({"mode": "narration_to_dialogue", "source_type": "narration",
                      "source_quote": "林晚说：这句原文里根本没有。"})
    with open(os.path.join(d_f2, "fidelity", "ep-001.json"), "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in done.items() if v is not None}, f, ensure_ascii=False, indent=2)
    with open(os.path.join(d_f2, "chapters", "ch-001.txt"), "a", encoding="utf-8") as f:
        f.write("\n林晚说：这句原文里根本没有。\n")
    assert not SLOT_RE.search(json.dumps(done, ensure_ascii=False)), "还有没填完的槽，测不到正路"
    iss_f4, st_f4 = cf.check_project(d_f2, want={1})
    assert not any(lv == "FAIL" for lv, _ in iss_f4), \
        f"填完判断位（含补的那句转述台词）应过门：{iss_f4}"
    assert 1 in st_f4 and st_f4[1]["dialogue"] >= 19, f"过门后该有 stats：{st_f4}"

    # P. preflight：①读台账 + ②算对白容量 + 算集号 折叠成一条，章字数从 meta.json 实读
    d_p = os.path.join(tempfile.mkdtemp(), "p")
    shutil.copytree(gold, d_p)
    novel = os.path.join(tempfile.mkdtemp(), "n.txt")
    with open(novel, "w", encoding="utf-8") as nf:
        for fn in sorted(glob.glob(os.path.join(gold, "chapters", "ch-*.txt"))):
            nf.write(open(fn, encoding="utf-8").read().strip() + "\n\n")
    rc_i, out_i = _child([os.path.join(HERE, "novel_index.py"), novel, "--out", d_p])
    assert rc_i == 0, f"建索引该成功：{out_i}"
    rc_p, out_p = run(cmd_preflight, project=d_p, chapter=1, chapter_chars=0)
    assert rc_p == 0, f"preflight 该一条跑通：{rc_p} {out_p}"
    for want in ("对白容量", "每集原文容量提示", "下一步："):
        assert want in out_p, f"preflight 少了 ①② 的一段（{want}）：{out_p}"
    assert "已完成" in out_p, f"preflight 该带上台账摘要：{out_p}"
    rc_p2, out_p2 = run(cmd_preflight, project=d_p, chapter=99, chapter_chars=0)
    assert rc_p2 == 2 and "--chapter-chars" in out_p2, \
        f"索引里没有的章要问字数而不是猜：{rc_p2} {out_p2}"

    # P2. 跨集叙事账：从分集计划记三本账；旧 plan 缺字段写「待填」；只记账不判
    d_nl = tempfile.mkdtemp()
    assert cmd_init(argparse.Namespace(project=d_nl, name="叙事账", total_chars=0,
                                       chars_per_episode=0)) == 0
    plan_nl = {
        "schema_version": 2, "plan_id": "plan-nl", "episode_count": 3,
        "episodes": [
            {"ep": 1, "title": "起势", "major_beats": ["进入/钩子", "施压", "反打"],
             "hook": "刀架在脖子上", "exit_state": "他转身离开"},
            {"ep": 2, "title": "加压", "major_beats": ["施压", "反杀"],
             "hook": "玉佩碎了", "exit_state": "门外有人"},
            {"ep": 3, "title": "兑现", "major_beats": ["反杀"],
             "hook": "真身现身", "exit_state": "灯灭了",
             "narrative_events": [{"title": "真身现身", "trigger": "古塔认主",
                                   "result": "叶飞获得传承"}],
             "narrative_hooks": [{"promise": "传承代价未明", "payoff_episode": 4,
                                  "hook_type": "危机升级"}]},
        ],
    }
    with open(os.path.join(d_nl, "episode_plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan_nl, f, ensure_ascii=False)
    rc_nl, out_nl = run(cmd_narrative, project=d_nl, action="build")
    assert rc_nl == 0 and "事件因果账 4 条" in out_nl and "钩子兑现账 7 条" in out_nl, \
        f"build 应记三本账：{rc_nl} {out_nl}"
    nl = load_narrative(d_nl)
    # 跨集复用的 beat 是节拍模板，不当事件；同文事件只认首现集，主归属唯一
    assert len(nl["event_ledger"]) == 4, nl["event_ledger"]
    ev_title = {e["title"]: e for e in nl["event_ledger"]}
    assert "施压" not in ev_title and "反杀" not in ev_title, \
        f"跨集复用的节拍模板被当成了事件：{sorted(ev_title)}"
    assert ev_title["进入/钩子"]["owner_episode"] == 1 \
        and ev_title["进入/钩子"]["appears_in"] == [1]
    assert ev_title["加压"]["owner_episode"] == 2 \
        and ev_title["加压"]["granularity"] == "episode"
    # plan 显式给的 narrative_events/narrative_hooks 优先于节拍模板推导
    assert ev_title["真身现身"]["trigger"] == "古塔认主" \
        and ev_title["真身现身"]["result"] == "叶飞获得传承" \
        and ev_title["真身现身"]["status"] == "filled", ev_title["真身现身"]
    assert any(h["promise"] == "传承代价未明" and h["payoff_episode"] == 4
               and h["paid"] is True for h in nl["hook_ledger"]), nl["hook_ledger"]
    assert ev_title["进入/钩子"]["trigger"] == TODO and ev_title["进入/钩子"]["result"] == TODO, \
        "plan 没给因果时账本不许硬猜，必须留「待填」"
    assert {(row["episode"], row["new"], row["paid"], row["open"])
            for row in nl["suspense_stock"]} == {(1, 2, 0, 2), (2, 2, 0, 4), (3, 3, 0, 7)}, \
        f"悬念存量递推不对：{nl['suspense_stock']}"

    # 人工补填：钩子兑现 → 存量立刻少一条未兑现；再 build 不许冲掉人工值
    rc_nl, out_nl = run(cmd_narrative, project=d_nl, action="set", event="", trigger=None,
                        result=None, owner_ep=0, hook="HK-001-01", pay_ep=3,
                        hook_type="身份反转", note=None)
    assert rc_nl == 0, f"set 应写入兑现集：{rc_nl} {out_nl}"
    hk = next(h for h in load_narrative(d_nl)["hook_ledger"] if h["hook_id"] == "HK-001-01")
    assert hk["payoff_episode"] == 3 and hk["paid"] is True and hk["hook_type"] == "身份反转", hk
    stock = {row["episode"]: row for row in load_narrative(d_nl)["suspense_stock"]}
    assert stock[3]["paid"] == 1 and stock[3]["open"] == 6, stock
    assert cmd_narrative(argparse.Namespace(project=d_nl, action="build")) == 0
    hk = next(h for h in load_narrative(d_nl)["hook_ledger"] if h["hook_id"] == "HK-001-01")
    assert hk["payoff_episode"] == 3, f"重新 build 冲掉了人工兑现集：{hk}"

    rc_nl, out_nl = run(cmd_narrative, project=d_nl, action="set", event="EV-001-02",
                        trigger="逼迫交丹", result="出手反击", owner_ep=0, hook="",
                        pay_ep=None, hook_type=None, note="自检")
    assert rc_nl == 0, f"set 应写入事件因果：{rc_nl} {out_nl}"
    ev = next(e for e in load_narrative(d_nl)["event_ledger"] if e["event_id"] == "EV-001-02")
    assert ev["trigger"] == "逼迫交丹" and ev["result"] == "出手反击" and ev["status"] == "filled", ev
    rc_nl, out_nl = run(cmd_narrative, project=d_nl, action="show", episode=0, json=False)
    assert rc_nl == 0 and "事件因果账" in out_nl and "钩子兑现账" in out_nl \
        and "悬念存量" in out_nl and "EV-001-02" in out_nl, f"show 三段都要出：{out_nl}"

    # status 的钩子清单必须来自账本：已兑现的「刀架在脖子上」不再算最近未兑现钩子
    rc_st, out_st = run(cmd_status, project=d_nl)
    assert rc_st == 0 and "跨集叙事账（只记账不判定）" in out_st, f"status 应读账本：{out_st}"
    assert "玉佩碎了" in out_st and "刀架在脖子上" not in out_st, \
        f"status 的最近钩子应来自 hook_ledger：{out_st}"

    # 旧 plan：没有 narrative_events/narrative_hooks、没有 major_beats/hook —— 照常读，写待填
    d_old_plan = tempfile.mkdtemp()
    assert cmd_init(argparse.Namespace(project=d_old_plan, name="旧计划", total_chars=0,
                                       chars_per_episode=0)) == 0
    with open(os.path.join(d_old_plan, "episode_plan.json"), "w", encoding="utf-8") as f:
        json.dump({"schema_version": 2, "episode_count": 1,
                   "episodes": [{"ep": 1, "title": "旧集"}]}, f, ensure_ascii=False)
    rc_nl, out_nl = run(cmd_narrative, project=d_old_plan, action="build")
    assert rc_nl == 0, f"旧 plan 不该报错：{rc_nl} {out_nl}"
    old_nl = load_narrative(d_old_plan)
    assert len(old_nl["event_ledger"]) == 1 and old_nl["hook_ledger"] == [], old_nl
    assert old_nl["event_ledger"][0]["trigger"] == TODO \
        and old_nl["event_ledger"][0]["result"] == TODO, old_nl["event_ledger"]
    assert old_nl["suspense_stock"] == [{"episode": 1, "new": 0, "paid": 0, "open": 0}], \
        old_nl["suspense_stock"]
    # 没有账本时 status 只给建账命令，不改退出码、不报告警
    d_no_nl = tempfile.mkdtemp()
    assert cmd_init(argparse.Namespace(project=d_no_nl, name="无账", total_chars=0,
                                       chars_per_episode=0)) == 0
    rc_st, out_st = run(cmd_status, project=d_no_nl)
    assert rc_st == 0 and "跨集叙事账：未建立" in out_st and "narrative build" in out_st, \
        f"无账本应提示建账：{rc_st} {out_st}"

    # 缺 plan / 账本脏值：友好报错或跳过，绝不抛栈
    d_no_plan = tempfile.mkdtemp()
    rc_nl, out_nl = run(cmd_narrative, project=d_no_plan, action="build")
    assert rc_nl == 2 and "分集计划" in out_nl and "Traceback" not in out_nl, \
        f"缺 plan 应友好报错：{rc_nl} {out_nl}"
    assert load_narrative(d_no_plan) is None, "失败的 build 不该写半个账本"
    d_dirty_nl = tempfile.mkdtemp()
    os.makedirs(os.path.join(d_dirty_nl, "narrative"), exist_ok=True)
    with open(narrative_path(d_dirty_nl), "w", encoding="utf-8") as f:
        json.dump({"event_ledger": ["不是对象", {"event_id": "EV-001-01"}],
                   "hook_ledger": ["x", {"hook_id": "HK-001-01", "episode": "1"}]}, f)
    rc_nl, out_nl = run(cmd_narrative, project=d_dirty_nl, action="show", episode=0, json=False)
    assert rc_nl == 0 and "Traceback" not in out_nl, f"脏账本不该抛栈：{rc_nl} {out_nl}"

    # Q. record --verify：登记 + 出人物表 + 六道门（只查本集）折叠成一条，判据一条没少
    rec_v = dict(project=d_p, episode=1, chapter=1, chapter_chars=0, title="", events="",
                 beat=False, emotion_beat="", foreshadow=None, resolve_foreshadow=None,
                 outfit=None, must_keep=None, question=None, character=None, verify=True)
    rc_v, out_v = run(cmd_record, **rec_v)
    assert rc_v == 0 and "交付核对" in out_v and "✗" not in out_v, \
        f"金样例三层齐，--verify 该全绿：{rc_v}\n{out_v}"
    assert "preflight" in out_v, f"绿了要给下一章的 preflight：{out_v}"
    # 反例：剧本加一句没登记出处的台词 → 已登记但门禁红，退出码 3（不是 0，也不是 2）
    sp = episode_script(d_p, 1)
    with open(sp, encoding="utf-8") as f:
        _s = f.read()
    with open(sp, "w", encoding="utf-8") as f:
        f.write(_s.replace("都错了。", "都错了。\n陆时衍：本集没登记这句。", 1))
    rc_v2, out_v2 = run(cmd_record, **rec_v)
    assert rc_v2 == 3 and "门禁没过" in out_v2 and "没登记出处" in out_v2, \
        f"折叠的门禁红了却不报非零：{rc_v2}\n{out_v2}"
    rc_v3, out_v3 = run(cmd_record, **dict(rec_v, verify=False))
    assert rc_v3 == 0 and "交付核对" not in out_v3, \
        f"不带 --verify 不该跑门禁（老口径不变）：{rc_v3} {out_v3}"

    print("✓ self-test 通过（init 两种入口 / 非约束性容量提示 / plan / status / verify / "
          "revise 打标与撤销 / record 三层齐才登记与幂等 / record 附带项落账 / "
          "record 乱填拒收且不动台账 / next 逐层点名且只认磁盘 / "
          "fill 逐字定位与骨架不出✓ / preflight 三段折叠 / record --verify 红则退 3 / "
          "缺字段兜底 / 损坏台账友好报错 / 脏值台账不抛栈且点名 / "
          "waive 无理由与坏码拒收、集级豁免只对本集、门禁吃到、可撤销 / "
          "同书第二个项目拒绝 init 并指回老项目、项目根锚定与临时目录边界）")
    return 0


def main():
    p = argparse.ArgumentParser(description="短剧改编进度台账")
    sub = p.add_subparsers(dest="cmd")

    a = sub.add_parser("init")
    a.add_argument("--project", required=True)
    a.add_argument("--name", default="未命名")
    a.add_argument("--total-chars", type=int, default=0,
                   help="原著总字数（仅用于台账来源进度）")
    a.add_argument("--chars-per-episode", type=int, default=0,
                   help="非约束性的每集原文容量提示，不自动分配章节或切分集数")
    a.add_argument("--force", action="store_true",
                   help="台账已存在时备份旧文件并重建（默认拒绝覆盖）")

    a = sub.add_parser("plan")
    a.add_argument("--project", required=True)
    a.add_argument("--new-chapter", type=int, required=True)
    a.add_argument("--chapter-chars", type=int, required=True)

    a = sub.add_parser("preflight",
                       help="①+② 一条命令：读台账 + 提示对白容量 + 取下一集号（不自动切集）")
    a.add_argument("--project", required=True)
    a.add_argument("--chapter", type=int, required=True, help="本章章号")
    a.add_argument("--chapter-chars", type=int, default=0,
                   help="本章字数；默认从 meta.json 索引实读，只有原著没建索引时才需要手报")

    a = sub.add_parser("status")
    a.add_argument("--project", required=True)

    a = sub.add_parser("next",
                       help="断点续跑的唯一入口：只看磁盘，报「本集缺哪一层 + 该跑的那一条命令」")
    a.add_argument("--project", required=True)
    a.add_argument("--episode", type=int, default=0, help="指定问哪一集（默认取写到一半的那集）")
    a.add_argument("--chapter", type=int, default=0, help="指定源章（默认台账里的下一章）")

    a = sub.add_parser("verify")
    a.add_argument("--project", required=True)

    a = sub.add_parser("fill",
                       help="③ 证据表骨架：台词逐字出处自动定位，只留判断位（意图/节拍/事实）给模型")
    a.add_argument("--project", required=True)
    a.add_argument("--episode", required=True, type=int, help="本集集号（剧本得先落盘）")
    a.add_argument("--chapter", type=int, default=0,
                   help="源章号；不传则按台账里指向本集的那章，再兜底挑命中率最高的切片")
    a.add_argument("--force", action="store_true", help="覆盖已有清单（默认拒绝）")

    a = sub.add_parser("revise", help="源章改过：打标 + 列出需要重跑 check_fidelity 的已完成集")
    a.add_argument("--project", required=True)
    a.add_argument("--chapter", type=int, required=True)
    a.add_argument("--note", default="", help="改了什么（一句话，会跟着标记存进台账）")
    a.add_argument("--clear", action="store_true",
                   help="该章已按新稿重核过后撤销标记（默认只打标，不会自己消失）")

    a = sub.add_parser("waive",
                       help="带理由豁免某条判据（写进台账 overrides，门禁降为 WAIVED；--list 查看 / --undo 撤销）")
    a.add_argument("--project", required=True)
    a.add_argument("--code", default="", help="规则码，如 h3.lock / script.length（门禁报表 code 字段）")
    a.add_argument("--episode", type=int, default=None, help="只豁免这一集；不传=本项目所有集")
    a.add_argument("--reason", default="", help="为什么故意不修（必填，空着拒收）")
    a.add_argument("--list", action="store_true", help="列出现有豁免")
    a.add_argument("--undo", action="store_true", help="撤销匹配的一条（配合 --code/--episode）")

    a = sub.add_parser("narrative",
                       help="跨集叙事账：事件因果账/钩子兑现账/悬念存量（内容层，只记账不判定）")
    nsub = a.add_subparsers(dest="action")
    nb = nsub.add_parser("build",
                         help="从 episode_plan.json 生成/刷新三本账；人工填过的因果与兑现集原样保留")
    nb.add_argument("--project", required=True)
    nb.set_defaults(action="build")
    ns = nsub.add_parser("set", help="人工补填事件因果 / 钩子兑现集（只改账本，不做判定）")
    ns.add_argument("--project", required=True)
    ns.add_argument("--event", default="", help="事件主键，如 EV-001-01")
    ns.add_argument("--trigger", default=None, help="事件触发因；不给就不改")
    ns.add_argument("--result", default=None, help="事件结果；不给就不改")
    ns.add_argument("--owner-ep", type=int, default=0,
                    help="事件主归属集（一事件只归一个集）；不给就沿用推导值")
    ns.add_argument("--hook", default="", help="钩子主键，如 HK-001-01")
    ns.add_argument("--pay-ep", type=int, default=None,
                    help="兑现集；0 = 改回未兑现（待填）")
    ns.add_argument("--hook-type", default=None, help="钩子类型（身份反转/危机升级…）")
    ns.add_argument("--note", default=None, help="备注")
    ns.set_defaults(action="set")
    nsh = nsub.add_parser("show", help="只读查询三本账（默认动作）")
    nsh.add_argument("--project", required=True)
    nsh.add_argument("--episode", type=int, default=0, help="只看某一集（存量也只出该集一行）")
    nsh.add_argument("--json", action="store_true", help="输出账本原 JSON")
    nsh.set_defaults(action="show")

    a = sub.add_parser("record",
                      help="⑦ 更新台账：一集写完（剧本/清单/分镜都有了）登记进度与附带事件")
    a.add_argument("--project", required=True)
    a.add_argument("--episode", required=True, type=int, help="本集集号")
    a.add_argument("--chapter", type=int, default=0,
                   help="本集吃的原著章号；不传则读 fidelity 清单的 chapter")
    a.add_argument("--chapter-chars", type=int, default=0,
                   help="这一章原著字数；不传则实读清单 source_file 指向的原文")
    a.add_argument("--title", default="", help="章名（不传则用清单 chapter_title）")
    a.add_argument("--events", default="", help="一句话说清这集改变了什么局面")
    a.add_argument("--beat", action="store_true", help="本集是中爆点，记进 big_beats")
    a.add_argument("--emotion-beat", default="",
                   help='本集峰值张力 "8|反杀·高潮|一句note"（0-10|节拍名|钩子）')
    a.add_argument("--foreshadow", action="append",
                   help="本集埋的伏笔，可重复；写进 foreshadows，回收时 --resolve-foreshadow")
    a.add_argument("--resolve-foreshadow", action="append",
                   help="本集回收的伏笔（按内容找唯一一条未回收的），可重复")
    a.add_argument("--outfit", action="append",
                   help='换装 "角色|服装|原文8-20字摘录|图号"，可重复；'
                        "给了图号同时写进该角色 outfits（since_ep=本集）")
    a.add_argument("--must-keep", action="append",
                   help="名场面点名（进 must_keep_scenes，check_fidelity 会据此核对）")
    a.add_argument("--question", action="append", help="要用户拍板的问题，进 open_questions")
    a.add_argument("--allow-manual", action="store_true",
                   help="prompts/ep-NNN.md 是手写稿（无 model/ 或带转义痕迹）时仍要登记——"
                        "没有 --force 那种默认放宽：不写这个开关，手写稿一律挡在台账外")
    a.add_argument("--character", action="append",
                   help='新出场人物 "名字|身份|关系|说话方式"，可重复')
    a.add_argument("--verify", action="store_true",
                   help="登记后顺手收尾：出人物表（有新人才出）+ verify_all 只查本集。"
                        "省掉两条命令，判据一条没少；门禁红则本命令退 3（登记成功但未交完）")

    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()

    if args.self_test:
        return cmd_selftest(args)
    if args.cmd == "init":
        return cmd_init(args)
    if args.cmd == "plan":
        return cmd_plan(args)
    if args.cmd == "preflight":
        return cmd_preflight(args)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "next":
        return cmd_next(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    if args.cmd == "fill":
        return cmd_fill(args)
    if args.cmd == "revise":
        return cmd_revise(args)
    if args.cmd == "waive":
        return cmd_waive(args)
    if args.cmd == "narrative":
        return cmd_narrative(args)
    if args.cmd == "record":
        return cmd_record(args)
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
