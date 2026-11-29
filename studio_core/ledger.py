#!/usr/bin/env python3
"""ledger.py — 短剧改编进度台账（纯标准库）

逐章输入时，解决「跨章失忆」：已处理到第几章、埋了哪些伏笔没收、
人物表有没有更新、距离上次爆点几章了。

台账是纯 JSON，模型可以直接读改写；脚本只负责需要算数的部分。
漏字段脚本会按默认骨架兜底，JSON 损坏会报出「第几行第几列」，不会甩 Traceback。

章口径（2026-11 重构）：一章就是一个工作单元——章号 N 即剧本 scripts/ch-NNN.md、
清单 fidelity/ch-NNN.json、提示词 prompts/ch-NNN.md 的编号，不再有「一章跨多章」。

用法：
    Web 项目台的「台账/分集」、剧本页、资产页与交付页直接调用本模块的
    verify_project 纯函数；本模块不再提供命令行入口，也不解析 argv。
"""

import contextlib
import copy
import glob
import io
import json
import os
import re
import sys
from types import SimpleNamespace

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from studio_core import prompt_grammar as _pg  # 派生图纪律的唯一写法（不在这里重述）

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(_REPO_ROOT, "scripts")


_OPS_SCRIPTS = ("verify_all.py", "clean_workspace.py", "check_import_layers.py",
                "export_openapi.py", "set_auth_password.py", "studio_rules_lint.py")

# 领域模块 → Web 工作台对应操作。产品只通过 Web 使用，不存在命令行入口；
# 这里集中维护映射，避免错误提示再教用户跑任何命令。
_WEB_ACTIONS = {
    "ledger.py": "项目台 · 台账/分集",
    "novel_index.py": "原著页 · 章节索引",

    "check_script.py": "剧本页 · 机检",
    "check_fidelity.py": "剧本页 · 改编保真",
    "check_assets_lock.py": "资产页 · 外观锁",
    "check_h3.py": "分镜工作台 · H3 机检",
    "check_seedance.py": "分镜工作台 · Seedance 机检",
    "check_ref_manifest.py": "资产页 · 参考图清单",
    "content_gate.py": "分镜工作台 · 内容门",

    "check_delivery.py": "交付页 · 交付门禁",
    "check_delivery_spec.py": "导出页 · 平台规格",
    "gate_waivers.py": "交付页 · 豁免",
    "delivery_report.py": "交付页 · 交付报告",
    "export_jianying.py": "导出页 · 剪映草稿",
    "export_script.py": "导出页 · 剧本",
    "export_cutlist.py": "导出页 · 剪辑表",
    "export_shotlist.py": "导出页 · 镜头表",
    "export_production.py": "导出页 · 生产单",

    "validate_media.py": "导出页 · 媒体校验",
    "source_manifest.py": "分镜工作台 · 重建编译基准",
    "asset_list.py": "资产页 · 资产清单",
}


def cmd_of(script):
    """给用户的下一步指回 Web 工作台；运维脚本仍走 `scripts/<script>`。"""
    if script in _OPS_SCRIPTS:
        return f'python "{os.path.join(HERE, script)}"'
    action = _WEB_ACTIONS.get(script)
    return f"Web 工作台：{action}" if action else "Web 工作台对应页面"
EMPTY = {"project": "", "source": "", "total_chars": 0,
         "chars_per_chapter": 0, "chapters": [], "chapters_done": [],
         "big_beats": [], "characters": [], "foreshadows": [],
         "open_questions": [], "emotion_beats": [],
         "must_keep_scenes": [], "outfit_events": [], "refs_read": []}


class LedgerBroken(Exception):
    """台账 JSON 损坏。message 已是可读中文，调用方直接打印即可，不要再抛栈。"""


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
    """seq 里读不出整数的条目：脏值不能静默丢（丢了就是「第 12 章没写完」被当成写完），要报出来。"""
    out = []
    for x in seq or []:
        try:
            int(x)
        except (TypeError, ValueError):
            out.append(x)
    return out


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
    """近邻里同名的已有项目 → [(路径, 书名, 已完成章数)]。key 归一后比对，空格标点差不都算同本。"""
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
                done = len(json.load(open(path_of(p), encoding="utf-8")).get("chapters_done") or [])
            except (OSError, ValueError):
                done = -1
            out.append((p, nm, done))
    return out


def no_ledger(project):
    """没有台账是所有子命令的共同下场——文案统一，且必须带下一条能直接跑的命令。

    先找「同名的老项目」再劝人 init：新会话换一个工作目录跑同一本书时，
    直接 init 会重建台账、重提资产，前面几章的进度与图号全丢——这是真丢过东西的路径。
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
        tail = f"（已完成 {done} 章）" if done >= 0 else ""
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
    for k in ("total_chars", "chars_per_chapter"):
        data[k] = _i(data.get(k))
    data.pop("target_chapters", None)
    # 章节条目与伏笔条目也逐字段兜底
    for ch in data.get("chapters", []):
        if isinstance(ch, dict):
            ch.setdefault("num", 0)
            ch.setdefault("title", "")
            ch.setdefault("chars", 0)
            ch.setdefault("chapter", 0)
            ch.setdefault("events", "")
            for nk in ("num", "chars", "chapter"):
                ch[nk] = _i(ch.get(nk))
    for fs in data.get("foreshadows", []):
        if isinstance(fs, dict):
            fs.setdefault("planted_ch", 0)
            fs.setdefault("text", "")
            fs.setdefault("resolved_chapter", None)
            fs["planted_ch"] = _i(fs.get("planted_ch"))
    return data


WIRING_TMPL = f"""# 04-素材接线单

素材形态：M1

资产契约：v2

> 资产契约 v2（新建项目默认）：场景九宫格 3×3 **共 9 格**、`lock_ref: on|off`、焦段统一 50mm。
> 机检按这行判「新稿」——删了它，九宫格缺格只会 WARN、不会 FAIL（见 asset-prompts §三）。

> **怎么用**
> 0. **交付首行必声明素材形态**（`素材形态：M0 / M1 / M2`，M1 默认）——机检会查这一行
> 1. 每定一个角色 / 场景 / 道具 / 固定群像，先在图号台账登记 `CHR-` / `SCN-` / `PRP-` / `GRP-`，同一图号全剧只指同一个东西
> 2. 要锁音色的主角，另登一条 `VOICE-`（每次投喂最多 3 条音频）
> 3. 每章写分镜时，按**该段实际投喂顺序**填「每段投喂清单」，不要只写一份全局表
> 4. 每章在「①c 参考图档位」声明 R1/S1 或升级档（R2/S2），写明触发原因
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

## ①c 参考图档位（每章一行，默认 R1 / S1）

| 章 | 角色档 | 场景档 | 触发原因 |
|---|---|---|---|
| 1 | R1 | S1 | 默认 |

> 档位定义（详见 `references/asset-prompts.md`）：
> 角色档 **R1** = 母图 ×1（默认）；**R2** = +3/4 侧脸单图（打戏章 / 侧面背面镜头占比高时升）
> 场景档 **S1** = 母版 ×1（默认）；**S2** = +反打或俯瞰视图（本章有反打、高机位、追逐走位镜头时升）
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
>    锚定年纪/性别/体型/发型，脸和头发才不会跨章被模型自我发挥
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
发型锚：黑色长发及腰，高马尾，额前碎发，发冠形制逐章固定（长度/颜色/束法写死）。
身份外观三件套：腰间玉坠（师门信物，逐章不离身）；哑光玄色棉袍叠白色交领里衣（衣缘银线暗纹）；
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
> 章里出现的每个场景，都必须在这里有自己的块，否则报 FAIL。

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


def cmd_verify(args):
    try:
        d = load(args.project)
    except LedgerBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if not d:
        no_ledger(args.project)
        return 2

    files = sorted(glob.glob(os.path.join(args.project, "scripts", "ch-*.md")))
    written = set()
    for fp in files:
        with open(fp, encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r"^##\s*第\s*(\d{1,4})\s*章", f.read(), re.M):
                written.add(int(m.group(1)))

    claimed = _ints(d.get("chapters_done"))
    junk_claimed = _junk(d.get("chapters_done"))
    problems = []
    missing = sorted(written - claimed)
    ghost = sorted(claimed - written)
    if junk_claimed:
        problems.append(f"chapters_done 里有读不出章号的脏值：{junk_claimed[:6]}"
                        f"——这些章等于没登记，章号要写成整数")
    if missing:
        problems.append(f"剧本里写了但台账没记：{missing}")
    if ghost:
        problems.append(f"台账记了但剧本文件里找不到：{ghost}")

    nums = sorted(written)
    holes = [n for n in range(1, (max(nums) + 1 if nums else 1)) if n not in written]
    if holes:
        problems.append(f"章号有缺：{holes[:10]}")

    if problems:
        for p in problems:
            print(f"✗ {p}")
        return 1
    print(f"✓ 台账与剧本一致：{len(written)} 章，无缺号")
    return 0


def verify_project(project):
    """门禁纯函数：返回 (退出码, 输出文本)，不解析 argv。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cmd_verify(SimpleNamespace(project=project))
    return rc, buf.getvalue().strip()


# 手写放行的痕迹码：`waive --undo` 也认它，重编译后要能把这条收回来。
