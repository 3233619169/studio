#!/usr/bin/env python3
"""stage_plan.py — 每章七步的「这一步该读什么」切片器（纯标准库）

为什么需要：这套 skill 的 references/ 全量 ≈ 31 万字符（去空白），打戏五本素材库就占 14.6 万。
过去文档只说「按需读 asset-prompts.md」，模型只能整本读进来——一章小说跑到一小时，
时间全花在反复读同一批长文上。这里做三件事：

1. `--stage` 只打当前这一步需要的读取清单与命令（一次 ≤700 字符，替代整段 SKILL 回忆）
2. `--section` 只取一个小节（`script-format.md#硬指标`），不再整本背
3. `--estimate` 先把这几次读取要多少字符报给你，再决定读不读（读之前就知道代价）

⛔ 切片只减少读多少，不改变判据：小节里没有的内容不许凭记忆补；
   `--section` 拿不到想要的就回去读整本，别拿半截当全部。

用法：
    python stage_plan.py                          # 列七步与各自预算
    python stage_plan.py --stage write            # 只看这一步
    python stage_plan.py --section references/script-format.md#硬指标
    python stage_plan.py --estimate --stage h3 --project ./我的项目
    python stage_plan.py --claim --project ./我的项目 --section references/fidelity.md#证据分级
    python stage_plan.py --section A#x --section B#y        # 一条命令取多节，别一节跑一轮
    python stage_plan.py --stage write --emit-required --project ./我的项目
                                                           # 一次吐完本阶段 first 档并登记
    python stage_plan.py --self-test
"""

import argparse
import json
import os
import re
import sys

# Windows GBK 控制台没有 ✓✗⚠⛔，重定向就 UnicodeEncodeError——统一 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
REF_DIR = os.path.join(os.path.dirname(HERE), "references")
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def cmd_of(script):
    return f'python "{os.path.join(HERE, script)}"'


def _n(s):
    """小节名归一：去空白、去 §/、（）里的注解，大小写不分——`#换装：同一角色多套服装` 也要能命中。"""
    s = re.sub(r"[（(].*?[)）]", "", str(s or ""))
    return re.sub(r"[\s§、，,。：:·\-—/]+", "", s).lower()


# ─────────────────────────── 七步清单 ───────────────────────────
# read 条目：(档位, "文档#小节")
#   first  = 本项目第一次做这一步才读（读过就别再读，见 --claim）
#   cond   = 本集真踩到这个情况才读
#   rare   = 只在报错/拿不准时读
STAGES = {
    "status": {
        "no": "①", "title": "读台账",
        "do": "上一章写到哪、哪些伏笔没收、待拍板、距上次爆点几集",
        "cmd": ['{s}/ledger.py preflight --project {p} --chapter N   # ①②＋落点一条问完'],
        "read": [],
        "skip": "别读 references/，别翻上一集剧本正文（台账就是替你记这些的）",
    },
    "plan": {
        "no": "②", "title": "算集号",
        "do": "本章归第几集、是否跨集、要不要拆多集——脚本算，不许心算。"
              "先按**对白容量**算这章能撑几集（不是按原文字数），再定切点",
        "cmd": ['{s}/ledger.py preflight --project {p} --chapter N   # ①② 同一条：读台账＋算对白容量＋算集号'],
        "read": [],
        "skip": "跨集只找节拍断点，不必提前读后面章节",
    },
    "evidence": {
        "no": "③", "title": "取证 + 建保真清单",
        "do": "切本章 → 记下核心事件一句 / 新增人物 / 新伏笔 / 可用爆点；"
              "清单不由手搭：④ 剧本落盘后 `ledger.py fill` 装配骨架，台词逐字出处由它定位，"
              "五把锁的判断位（场次意图/节拍/事实出处）留给你填；换装记进清单并 record 时带上",
        "cmd": ['{s}/novel_index.py --slice {p} --from N --to N   # 只切本章，别整本读',
                '{s}/episode_budget.py <原著.txt> --chapter N --digest --project {p}'],
        "read": [
            ("first", "references/fidelity.md#每集清单"),
            ("first", "references/fidelity.md#证据分级"),
            ("cond", "references/fidelity.md#五把锁", "拿不准某个改动会不会越级时"),
            ("cond", "references/fidelity.md#台词出处", "台词的 source_quote 填不出来时"),
        ],
        "skip": "**先看摘要，别逐段翻原文**——同一章读两遍是上一轮跑慢的主因；"
                "只有核对某句长台词的原文措辞时才回原文查那一句",
    },
    "write": {
        "no": "④", "title": "写这一集",
        "do": "每场先答七个问题（已在清单 scenes[]）→ 逐镜写：镜数按本集目标时长派生"
              "（60 秒 ≥13 镜 / 90 秒 ≥20 镜 / 180 秒 ≥39 镜，真源 `check_script.shot_min_for(target)`）、每镜一个相位、"
              "集末钩子恰好一个；只消化 ② 算出来的那部分原著。剧本落盘后跑 `ledger.py fill`"
              "装配保真清单骨架（台词逐字出处由它定位），只剩判断位要填",
        "cmd": ['{s}/gate_criteria.py   # 判据表已随 --emit-required 一起吐，通常不必单跑',
                '{s}/ledger.py fill --project {p} --episode {ep}   # 剧本落盘后装配清单骨架'],
        "read": [
            ("first", "references/script-format.md#标记体系"),
            ("first", "references/script-format.md#硬指标"),
            ("cond", "references/script-format.md#动作行怎么写", "动作行写出来像说明书时"),
            ("cond", "references/script-format.md#台词怎么写", "台词念不完或像播音腔时"),
            ("cond", "references/script-format.md#集末钩子怎么写", "钩子写不出悬念时"),
            ("cond", "references/scene-direction.md#场次意图表", "对白戏/情绪戏开写前"),
            ("cond", "references/scene-direction.md#节拍", "分不清这一场几拍时"),
            ("cond", "references/action-craft.md#招式卡", "本集有打戏时"),
            ("cond", "references/combat-index.md#〇、动手顺序", "本集有打戏时（先走路由再切片）"),
            ("cond", "references/dialogue-doctor.md#二、语速预算", "台词念不完时"),
            ("cond", "references/blocking.md#分镜预演表", "≥3 人同框/跨场/群戏时"),
            ("cond", "references/spectacle-direction.md#〇、什么时候用", "本集有天地异象/强者出场/法相巨兽/双人色彩对撞时（按表再切片）"),
        ],
        "skip": "写法照 ②③ 的产出抄，别一边写一边翻素材库；素材库在 ⑥ 才动",
    },
    "check": {
        "no": "⑤", "title": "机检（只查本集）",
        "do": "格式 FAIL 当场改；保真 FAIL 是改戏不是排版——补出处、退回越级补足项，"
              "不许改判据",
        "cmd": ['{s}/verify_all.py --project {p} --episode {ep} --brief'],
        "read": [("rare", "references/fidelity.md#常见误判")],
        "skip": "WARN 不在交付说明里逐条念：本集条数+类别，全量进 docs/warn-ledger.md",
    },
    "assets": {
        "no": "⑥a", "title": "补资产",
        "do": "只补本集新出现的人物/场景/关键道具，图号进接线单；已有资产复用不重出",
        "cmd": [],
        "read": [
            ("first", "references/asset-prompts.md#出图规格"),
            ("cond", "references/asset-prompts.md#英文外观锁", "本集有新角色/新场景要出图时"),
            ("cond", "references/asset-prompts.md#换装", "本集有换装事件时"),
            ("cond", "references/asset-prompts.md#三、场景", "本集有新场景要出图时"),
            ("cond", "references/asset-prompts.md#素材接线单", "本集有新素材要登记图号时"),
            ("cond", "references/style-lock.md#11 槽位", "画风锁还没填过时（首集之后不该再读）"),
        ],
        "skip": "照 assets/*.md 已有示例块抄，别重读整本 asset-prompts",
    },
    "h3": {
        "no": "⑥b", "title": "出本集镜头提示词",
        "do": "`drama.py scaffold` 先体检（归名/锚点/分段/台词预算，有 FAIL 不出骨架），"
              "再生成 model/ep-NNN.json（段头秒数、时间码、Image 与 Subject 绑定、"
              "(Sx) 编号、画风句、台词全部铺进 _context），你只填 summary/sound/music/shots/voiceover "
              "五个字典——shots 填契约的 6 个判断位 + end_frame，voiceover 按说话人各填一句英文声音名词短语；"
              "台词句与口型态（对白/心声/画外/介质声）由剧本括号注派生、代码拼官方骨架，模型写不得；"
              "`drama.py apply` 一次编译全部槽并先过完整性+H3 门，FAIL 不落 prompts；"
              "段内节拍从清单 scenes[].beats 来，一个节拍 1-2 镜",
        "cmd": ['{s}/drama.py scaffold --project {p} --episode {ep}   # 先体检，再生成待填模型',
                '{s}/drama.py apply --project {p} --episode {ep}      # 填完编译，先过门再落盘',
                '{s}/drama.py check --project {p} --episode {ep}      # 五道 gate 一份定位化诊断'],
        "read": [
            ("first", "references/h3-video-prompt.md#六段式模板"),
            ("cond", "references/h3-video-prompt.md#段间衔接", "本集有 ≥2 段时（要接上一段末帧）"),
            ("cond", "references/h3-video-prompt.md#素材绑定", "本集要投喂素材时"),
            ("cond", "references/h3-video-prompt.md#多说话人高危提醒", "本集同性别多说话人时"),
            ("cond", "references/action-craft.md#冲击帧三级", "本集有打戏时"),
            ("cond", "references/action-craft.md#群战调度", "本集 ≥2 人同场交手时"),
            ("cond", "references/action-craft.md#残影四要素与 ACT 配额", "本集有瞬身/高速位移/残影/分身时"),
            ("cond", "references/spectacle-direction.md#二、强者出场三拍", "本集有强者/法相/神兽首次登场时"),
            ("rare", "references/h3-video-prompt.md#机检与交付"),
        ],
        "skip": "别凭记忆搭六段式结构，也别手拼槽——scaffold/apply 已把结构铺好；模板在手就别再读 h3 全文",
    },
    "ledger": {
        "no": "⑦", "title": "更新台账",
        "do": "一条命令把本集写进台账，别手改 JSON",
        "cmd": ['{s}/ledger.py record --verify --project {p} --episode {ep} --chapter N '
                '--chapter-chars C --events "…"   # 登记＋出人物表＋六道门（只查本集）一条做完'],
        "read": [("cond", "references/emotion-beat.md#台账怎么记", "要记张力读数时")],
        "skip": "record 会拒绝缺剧本/清单/分镜的集——那是提示你补文件，不是让你绕开门",
    },
}
ORDER = ("status", "plan", "evidence", "write", "check", "assets", "h3", "ledger")


def resolve_doc(spec):
    """`references/x.md#小节` / `x.md#小节` → (绝对路径, 小节查询)。"""
    head, _, query = str(spec).partition("#")
    head = head.strip().replace("\\", "/").strip("/")
    if not head:
        return None, "没给文档名"
    name = os.path.basename(head)
    for cand in (os.path.join(REF_DIR, name), os.path.join(REF_DIR, head), head):
        if os.path.isfile(cand):
            return cand, query.strip()
    return None, f"在 {REF_DIR} 里找不到 {name}"


def headings(text):
    """(行号, 级别, 标题原文)。"""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^(#{1,6})\s+(\S.*)$", line)
        if m:
            out.append((i, len(m.group(1)), m.group(2).strip()))
    return out


def find_sections(text, query):
    """按归一后的名字找小节，返回 [(行号, 级别, 标题)]。空 = 没命中。

    先按**整名相等**匹配，相等没有再退到包含匹配：`#三、枪法` 该指基础招式那一节，
    不该因为「三、枪法·案例入库」也含这几个字就报歧义——但要的确实只有那一节。
    """
    if not query:
        return []
    want = _n(query)
    hs = headings(text)
    exact = [h for h in hs if _n(h[2]) == want]
    if exact:
        return exact
    return [h for h in hs if want and want in _n(h[2])]


def section_body(text, query):
    """取一个小节：命中 → (标题, 正文, 起止行)；多个命中 → ('AMBIGUOUS', [...])。"""
    hits = find_sections(text, query)
    if not hits:
        return None, None, None
    if len(hits) > 1:
        return "AMBIGUOUS", hits, None
    line, level, title = hits[0]
    lines = text.splitlines(keepends=True)
    body = [lines[line - 1]]
    for i in range(line, len(lines)):
        m = re.match(r"^(#{1,6})\s+\S", lines[i])
        if m and len(m.group(1)) <= level:
            break
        body.append(lines[i])
    return title, "".join(body), (line, line + len(body) - 1)


def _split(spec):
    """`文档#小节` → (文档名小写, 归一小节名)；登记与清单靠这两段对齐。"""
    head, _, query = str(spec).partition("#")
    return os.path.basename(head.replace("\\", "/")).lower(), _n(query)


def claimed_sections(project):
    """台账里已登记读过的小节 → [(文档名, 归一小节名)]（同项目跨会话有效，只当提示不当免读）。"""
    try:
        import ledger
    except ImportError:
        return []
    try:
        d = ledger.load(project)
    except ledger.LedgerBroken:
        return []
    out = []
    for item in (d or {}).get("refs_read") or []:
        s = item.get("section") if isinstance(item, dict) else item
        if s:
            out.append(_split(str(s)))
    return out


def _seen(spec, claimed):
    """登记时存的是全小节标题，清单里写的是短查询——按「同文档 + 查询是小节名子串」认。"""
    base, q = _split(spec)
    if not q:
        return False
    return any(b == base and q in cq for b, cq in claimed)


def _stage_reads(key, project):
    """返回 [(档位, spec, 字符数或 None, 是否已登记读过, 触发条件)]

    read 项可以是 (档位, spec) 或 (档位, spec, 触发条件)——三元组多带一句
    「什么时候才读」。少了这句，模型看到清单只知道「可以读」，不知道「该不该读」，
    结果每集把整张条件表都读一遍（那正是省 token 的机制自己变成最贵的一步）。
    """
    rows = []
    claimed = claimed_sections(project) if project else []
    for item in STAGES[key]["read"]:
        grade, spec = item[0], item[1]
        trigger = item[2] if len(item) > 2 else ""
        path, query = resolve_doc(spec)
        size = None
        if path:
            text = open(path, encoding="utf-8", errors="replace").read()
            title, body, _ = section_body(text, query)
            size = len(body) if body else None
        rows.append((grade, spec, size, _seen(spec, claimed), trigger))
    return rows


def _fmt_size(n):
    if n is None:
        return "小节名对不上→整本读"
    return f"{n:,} 字符"


def cmd_stage(args):
    keys = [args.stage] if args.stage else list(ORDER)
    for k in keys:
        if k not in STAGES:
            print(f"✗ 不认识阶段 {k!r}，可选：{' '.join(ORDER)}", file=sys.stderr)
            return 2
        st = STAGES[k]
        rows = _stage_reads(k, args.project)
        total = sum(s for _, _, s, _, _ in rows if s)
        print(f"{st['no']} {st['title']}")
        print(f"  做：{st['do']}")
        if st["cmd"]:
            for c in st["cmd"]:
                print(f"  跑：{c.format(s='<技能目录>', p=args.project or '<项目目录>', ep='N')}")
        if rows:
            print(f"  读（合计 {total:,} 字符，按需取，别整本）：")
            for grade, spec, size, seen, trigger in rows:
                tag = {"first": "首集", "cond": "踩到才读", "rare": "查依据"}[grade]
                mark = " ·已登记" if seen else ""
                # 条件档必须带上「什么时候才读」——不然模型无从判断，等于每集全读
                when = f" ←{trigger}" if trigger else ""
                print(f"    [{tag}] {spec}  {_fmt_size(size)}{mark}{when}")
        else:
            print("  读：无需新读文档")
        print(f"  别做：{st['skip']}")
        if args.stage:
            print(f"  切片取用：{cmd_of('stage_plan.py')} --section <文档#小节>")
    return 0


def cmd_section(args):
    """只打一个小节——这是真正省下 token 的那一步。"""
    want = args.section if isinstance(args.section, list) else [args.section]
    want = [s for s in want if s]
    if not want:
        print("✗ --section 要写 文档#小节，如 references/script-format.md#硬指标",
              file=sys.stderr)
        return 2
    total = 0
    for spec in want:
        path, query = resolve_doc(spec)
        if not path:
            print(f"✗ {spec}：文档不存在——references/ 现有 {len(os.listdir(REF_DIR))} 份，"
                  f"先跑 {cmd_of('stage_plan.py')} --stage 看正确写法", file=sys.stderr)
            return 2
        text = open(path, encoding="utf-8", errors="replace").read()
        if not query:
            print(f"✗ {spec} 没写小节名——整本是 {len(text):,} 字符。"
                  f"小节有：{' | '.join(t for _, _, t in headings(text)[:12])}；"
                  f"要么写全小节名，要么整本取：{cmd_of('stage_plan.py')} --section {os.path.basename(path)}",
                  file=sys.stderr)
            return 2
        title, body, span = section_body(text, query)
        if title == "AMBIGUOUS":
            print(f"✗ 「{query}」在这份文档里命中 {len(body)} 个小节，写全一点："
                  f"{[f'{t}（第 {ln} 行）' for ln, _, t in body][:6]}", file=sys.stderr)
            return 2
        if title is None:
            print(f"✗ {os.path.basename(path)} 里没有「{query}」这个小节。"
                  f"现有小节：{' | '.join(t for _, _, t in headings(text)[:14])}"
                  f"——小节名对不上就回去读整本，别拿半截当全部："
                  f"{cmd_of('stage_plan.py')} --section {os.path.basename(path)}",
                  file=sys.stderr)
            return 2
        if args.estimate:
            print(f"{spec} → {len(body):,} 字符（整本 {len(text):,}）")
            total += len(body)
            continue
        print(f"—— {os.path.basename(path)} § {title}（第 {span[0]}-{span[1]} 行，"
              f"{len(body):,}/{len(text):,} 字符）——")
        sys.stdout.write(body.rstrip() + "\n")
        total += len(body)
    if args.estimate:
        print(f"合计 {total:,} 字符")
    return 0


EMIT_CAP = 15000     # 一次自动吐的上限：超过就该问「本集真踩到几条」，不是整阶段背下来

# 判据表内嵌的阶段：这些阶段的命令清单里原本要模型单独跑一次 gate_criteria.py。
# 表贴到整取末尾，字符一个没多，轮次少一轮——慢的是轮次，不是字。
NUMBERS = {"write": "gate_criteria"}


def numbers_for(stage):
    """本阶段内嵌的判据表正文；返回 (正文, 出错说明)。"""
    mod = NUMBERS.get(stage)
    if not mod:
        return "", ""
    try:
        return __import__(mod).report_text(), ""
    except Exception as e:          # 表取不到也要出声，不许静默少一块判据
        return "", (f"⚠ 内嵌 {mod} 判据表失败（{type(e).__name__}: {e}）——"
                    f"自己跑一条：{cmd_of(mod + '.py')}")


def _emit_numbers(stage, text=None):
    """打出判据表，返回吐出的字符数（0 = 本阶段不内嵌）。"""
    err = ""
    if text is None:
        text, err = numbers_for(stage)
    if err:
        print(err, file=sys.stderr)
        return 0
    if not text:
        return 0
    print(f"\n—— 判据表（{NUMBERS[stage]}.py 的正文，随本阶段一起给，不必再单跑一条命令）——")
    sys.stdout.write(text.rstrip() + "\n")
    return len(text)


def cmd_emit_required(args):
    """一次把本阶段**非读不可**的小节吐完并登记——把「一节一轮」压成一轮。

    只吐 `first` 档（本项目第一次做这步才读的那些）。`cond`/`rare` 永不自动吐：
    它们是「踩到才读」，自动吐等于把省 token 的机制变回整本背。
    """
    if args.stage not in STAGES:
        print(f"✗ --emit-required 要配 --stage，可选：{' '.join(ORDER)}", file=sys.stderr)
        return 2
    if not args.project:
        print("✗ --emit-required 要配 --project——读过要登记进台账，不登记下一集还得重读一遍",
              file=sys.stderr)
        return 2
    import ledger
    d = ledger.load(args.project)
    if not d:
        ledger.no_ledger(args.project)                # 先指回老项目：盲 init 会重提一遍人物/场景提示词
        return 2
    rows = _stage_reads(args.stage, args.project)
    need = [r for r in rows if r[0] == "first" and not r[3]]
    cond = [r for r in rows if r[0] != "first"]
    if not need:
        first_all = [r for r in rows if r[0] == "first"]
        print(f"{STAGES[args.stage]['no']} {STAGES[args.stage]['title']}："
              f"本阶段 {len(first_all)} 节 first 档全部登记过，无需新读。")
        if cond:
            print(f"  踩到才取（{len(cond)} 节，一条命令可取多节）：")
            for grade, spec, size, seen, trigger in cond:
                when = f" ←{trigger}" if trigger else ""
                print(f"    {spec}  {_fmt_size(size)}{when}")
        _emit_numbers(args.stage)
        return 0
    ntext, _nerr = numbers_for(args.stage)
    total = sum(s for _, _, s, _, _ in need if s) + len(ntext)
    if total > EMIT_CAP:
        print(f"✗ 本阶段 first 档合计 {total:,} 字符（含内嵌判据表 {len(ntext):,}），"
              f"超过一次自动吐的上限 {EMIT_CAP:,}——别一次吞下，按条取：", file=sys.stderr)
        for grade, spec, size, _seen, _t in need:
            print(f"  {cmd_of('stage_plan.py')} --section {spec}   # {_fmt_size(size)}",
                  file=sys.stderr)
        if ntext:
            print(f"  {cmd_of('gate_criteria.py')}   # {len(ntext):,}", file=sys.stderr)
        return 2
    for _grade, spec, _size, _seen, _trigger in need:
        path, query = resolve_doc(spec)
        text = open(path, encoding="utf-8", errors="replace").read()
        title, body, span = section_body(text, query)
        if title is None or title == "AMBIGUOUS" or not body:
            print(f"✗ {spec} 取不到正文（小节名对不上或命中多节）——回去读整本，别拿半截当全部：\n    "
                  f"{cmd_of('stage_plan.py')} --section {spec} --estimate",
                  file=sys.stderr)
            return 2
        print(f"—— {os.path.basename(path)} § {title}（第 {span[0]}-{span[1]} 行，"
              f"{len(body):,}/{len(text):,} 字符）——")
        sys.stdout.write(body.rstrip() + "\n")
        hits = find_sections(text, query)
        canon = f"references/{os.path.basename(path)}#{hits[0][2]}" if len(hits) == 1 else spec
        d.setdefault("refs_read", [])
        if not any(str(x.get("section")) == canon for x in d["refs_read"] if isinstance(x, dict)):
            d["refs_read"].append({"section": canon,
                                   "at": __import__("time").strftime("%Y-%m-%d %H:%M")})
    ledger.save(args.project, d)
    _emit_numbers(args.stage, ntext)
    print(f"—— 合计 {total:,} 字符"
          + (f"（含内嵌判据表 {len(ntext):,}）" if ntext else "")
          + f" · {len(need)} 节已登记进台账 refs_read ——")
    if cond:
        print(f"另有 {len(cond)} 节是「踩到才读」，没自动吐：" +
              "、".join(s for _g, s, _z, _v, _t in cond[:4]) +
              ("…" if len(cond) > 4 else ""))
    return 0


def cmd_claim(args):
    """登记「本项目已读过这一节」，供 --stage 标注；只是提示，不代替判断要不要读。

    `--section` 可以重复给（action="append"）：SKILL 里一次 claim 多节是常见动作，
    旧实现只登记第一节，其余静默丢失，`--stage` 就一直显示没读。现在先全部校验，
    再一起入账——宁可整条命令失败，也不要记半笔假账。
    """
    if not args.project:
        print("✗ --claim 要配 --project（登记在该项目台账，别的项目不算）", file=sys.stderr)
        return 2
    if not args.section:
        print("✗ --claim 要配 --section 文档#小节", file=sys.stderr)
        return 2
    import ledger
    d = ledger.load(args.project)
    if not d:
        ledger.no_ledger(args.project)                # 同上：认领小节也认到项目根，不认到空目录
        return 2
    # --section 是 action="append"，命令行给的是列表；自检也用字符串，两种都得认。
    specs = args.section if isinstance(args.section, list) else [args.section]
    specs = [s for s in specs if s]
    if not specs:
        print("✗ --claim 要配 --section 文档#小节", file=sys.stderr)
        return 2

    planned = []
    for spec in specs:
        path, query = resolve_doc(spec)
        if not path or not query:
            print(f"✗ {spec} 不对：要写成 文档#小节，且文档得真的存在", file=sys.stderr)
            return 2
        text = open(path, encoding="utf-8", errors="replace").read()
        hits = find_sections(text, query)
        if len(hits) != 1:
            print(f"✗ 「{query}」命中 {len(hits)} 个小节，登记哪一条说不清——写全小节名",
                  file=sys.stderr)
            return 2
        title, body, _span = section_body(text, query)
        planned.append((f"references/{os.path.basename(path)}#{hits[0][2]}", body or ""))

    d.setdefault("refs_read", [])
    for spec, body in planned:
        if any(isinstance(item, dict) and item.get("section") == spec for item in d["refs_read"]):
            print(f"✓ 已登记过：{spec}")
            continue
        d["refs_read"].append({"section": spec,
                               "at": __import__("time").strftime("%Y-%m-%d %H:%M")})
        print(f"✓ 已登记读过：{spec}（{len(body):,} 字符）")
        # 登记必须伴随真正读到内容；只记一笔不吐正文，等于让模型「声称读过」。
        excerpt = re.sub(r"\n{3,}", "\n\n", body).strip()
        if len(excerpt) > 800:
            excerpt = excerpt[:800].rstrip() + "…"
        if excerpt:
            print("   " + excerpt.replace("\n", "\n   "))
    ledger.save(args.project, d)
    print("  台账只记「读过的地方」，不保证下次不必读——换了题材/踩到新情况仍要回去查。")
    return 0


def cmd_estimate(args):
    """动手前先报账：这一阶段按清单读下来要多少字符、已登记过多少。"""
    key = args.stage or "write"
    if key not in STAGES:
        print(f"✗ 不认识阶段 {key!r}，可选：{' '.join(ORDER)}", file=sys.stderr)
        return 2
    rows = _stage_reads(key, args.project)
    cold = sum(s for _, _, s, _, _ in rows if s)
    skip = sum(s for _, _, s, seen, _ in rows if s and seen)
    n_seen = len([1 for _, _, _, seen, _ in rows if seen])
    print(f"{STAGES[key]['no']} {STAGES[key]['title']} · 按清单全读 {cold:,} 字符")
    print(f"  已登记 {n_seen} 项，照清单可少读 {skip:,} 字符"
          + ("（登记只是提示，换了题材/踩到新情况仍要回去查）" if n_seen else ""))
    for grade, spec, s, seen, trigger in rows:
        when = f" ←{trigger}" if trigger else ""
        print(f"    [{'已读' if seen else '待读'}] {spec}  {_fmt_size(s)}{when}")
    if args.level == "json":
        print(json.dumps([{"grade": g, "spec": sp, "chars": c, "claimed": seen,
                           "trigger": tr}
                          for g, sp, c, seen, tr in rows], ensure_ascii=False))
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

    import argparse

    # A. 七步清单：每步都存在、每条 read 指向的小节都必须真的在文档里（防文档改标题后清单过期）
    assert len(ORDER) == 8 and set(ORDER) == set(STAGES)
    bad = []
    for k in ORDER:
        for item in STAGES[k]["read"]:
            grade, spec = item[0], item[1]
            # 条件档必须带触发条件：不然模型看到清单只知道「可以读」，
            # 不知道「该不该读」，结果每集把整张条件表读一遍（省 token 的机制自己变最贵一步）
            trigger = item[2] if len(item) > 2 else ""
            if grade == "cond" and not trigger:
                bad.append(f"{k}: 「{spec}」是条件档但没写触发条件")
            path, query = resolve_doc(spec)
            if not path:
                bad.append(f"{k}: 文档找不到 {spec}")
                continue
            text = open(path, encoding="utf-8", errors="replace").read()
            if len(find_sections(text, query)) != 1:
                bad.append(f"{k}: 「{spec}」命中 "
                           f"{len(find_sections(text, query))} 个小节")
        for c in STAGES[k]["cmd"]:
            name = re.search(r"scripts[/\\]([a-z_]+\.py)", c)
            if name and not os.path.isfile(os.path.join(HERE, name.group(1))):
                bad.append(f"{k}: 命令里的脚本不存在 {name.group(1)}")
    assert not bad, "阶段清单过期：\n  " + "\n  ".join(bad)

    # A2. 打戏路由表的锚点同样不许过期：素材库改了小节名，索引就得当场红
    idx_path = os.path.join(REF_DIR, "combat-index.md")
    assert os.path.isfile(idx_path), "references/combat-index.md 不在——打戏只能整本背素材库"
    idx = open(idx_path, encoding="utf-8").read()
    anchors = sorted(set(re.findall(r"([A-Za-z0-9_\-]+\.md#[^`\s|）)]+)", idx)))
    assert len(anchors) >= 30, f"路由表该覆盖素材库主要小节，现在只有 {len(anchors)} 条锚点"
    dead = []
    for spec in anchors:
        path, query = resolve_doc("references/" + spec)
        if not path:
            dead.append(f"{spec}（文档不存在）")
            continue
        n = len(find_sections(open(path, encoding="utf-8").read(), query))
        if n != 1:
            dead.append(f"{spec}（命中 {n} 个小节）")
    assert not dead, "打戏路由锚点失效：\n  " + "\n  ".join(dead)

    # B. --stage 输出短：单步清单不许变成第二份 SKILL
    rc, out = run(cmd_stage, stage="write", project=None)
    assert rc == 0 and len(out) < 1600, f"单步清单该短，实际 {len(out)} 字符：{out}"
    assert "硬指标" in out and "别做" in out, out
    rc, out = run(cmd_stage, stage="不存在", project=None)
    assert rc == 2 and "status plan" in out, f"错阶段名要给出可选项：{out}"

    # C. --section 只取一小节：比整本小一个量级，且内容真的对得上
    rc, out = run(cmd_section, section=["references/script-format.md#硬指标"], estimate=False)
    whole = len(open(os.path.join(REF_DIR, "script-format.md"), encoding="utf-8").read())
    assert rc == 0, out
    assert "逐镜模式" in out or "硬指标" in out, f"应把小节正文打出来：{out[:200]}"
    assert len(out) < whole, f"切片该比整本小（切片 {len(out)} / 整本 {whole}）"
    assert len(out) < whole * 0.4, f"切片没省下一半以上就是没切对：{len(out)}"

    # D. 小节名对不上：报错并列出真实小节，不许静默打空（打空＝模型以为文档是空的）
    rc, out = run(cmd_section, section=["references/script-format.md#根本没有这节"],
                  estimate=False)
    assert rc == 2 and "没有「根本没有这节」" in out and "现有小节" in out, out
    assert "整本" in out, f"应提醒回去读整本而不是拿半截：{out}"

    # E. 命中多个小节 / 空小节名 → 出声并列行号，不默认取第一个（取错小节比不切更贵）
    rc, out = run(cmd_section, section=["references/real-combat-styles.md#核心技法详解"],
                  estimate=False)
    assert rc == 2 and "命中" in out and "行）" in out, f"多处命中应报歧义并给行号：{rc} {out}"
    rc, out = run(cmd_section, section=["references/evidence.md#"], estimate=False)
    assert rc == 2 and "没写小节名" in out and "小节有" in out, f"空小节名应拒绝并列小节：{out}"

    # F. --estimate 只报数不打正文
    rc, out = run(cmd_estimate, stage="h3", project=None, level="text")
    assert rc == 0 and "全读" in out and "[subject_definitions]" not in out, \
        f"报账不该把内容灌进来：{out[:200]}"

    # G. --claim 落进台账、幂等、且不给不存在的小节记账
    d = tempfile.mkdtemp()
    import ledger
    assert ledger.cmd_init(argparse.Namespace(project=d, name="切片", total_chars=0,
                                              chars_per_episode=0)) == 0
    spec = "references/fidelity.md#每集清单"
    rc, out = run(cmd_claim, project=d, section=spec)
    assert rc == 0 and "已登记读过" in out, f"claim 应成功：{rc} {out}"
    rec = ledger.load(d)["refs_read"]
    assert len(rec) == 1 and rec[0]["section"].startswith("references/fidelity.md#"), rec
    rc, out = run(cmd_claim, project=d, section=spec)
    assert rc == 0 and "已登记过" in out and len(ledger.load(d)["refs_read"]) == 1, \
        f"重复 claim 不该记两笔：{rc} {out}"
    rc, out = run(cmd_claim, project=d, section="references/fidelity.md#查无此节")
    assert rc == 2 and "命中 0 个" in out, f"不给查无依据的小节记账：{rc} {out}"
    rc, out = run(cmd_claim, project=None, section=spec)
    assert rc == 2 and "--project" in out, f"没项目不该记账：{out}"
    rc, out = run(cmd_stage, stage="evidence", project=d)
    assert "已登记" in out, f"--stage 应标出已登记的小节：{out}"
    rc, out = run(cmd_estimate, stage="evidence", project=d, level="text")
    assert rc == 0 and "照清单可少读" in out and int(re.search(r"已登记 (\d+) 项", out).group(1)) == 1, out

    # G2. --section 是 action="append"，命令行给的是**列表**——claim 必须认列表形态。
    #    （只测字符串形态会放过真 bug：resolve_doc 收到 str(list) 会把小节名读成 "硬指标']"）
    d2 = tempfile.mkdtemp()
    assert ledger.cmd_init(argparse.Namespace(project=d2, name="切片2", total_chars=0,
                                              chars_per_episode=0)) == 0
    rc, out = run(cmd_claim, project=d2, section=[spec])
    assert rc == 0 and "已登记读过" in out, f"列表形态 claim 应成功：{rc} {out}"
    rc, out = run(cmd_claim, project=d2, section=[spec])
    assert rc == 0 and "已登记过" in out and len(ledger.load(d2)["refs_read"]) == 1, \
        f"列表形态重复 claim 不该记两笔：{rc} {out}"
    rc, out = run(cmd_claim, project=d2, section=[])
    assert rc == 2, f"空列表该拒绝：{rc} {out}"

    # H. 文档名写错：报错说清去哪个命令查，不返回空清单
    rc, out = run(cmd_section, section=["references/没这份文档.md#目录"], estimate=False)
    assert rc == 2 and "文档不存在" in out, f"错文档名应出声：{rc} {out}"

    # I. --emit-required：一次吐完 first 档并登记；cond/rare 永不自动吐
    d3 = tempfile.mkdtemp()
    assert ledger.cmd_init(argparse.Namespace(project=d3, name="整阶段", total_chars=0,
                                              chars_per_episode=0)) == 0
    rc, out = run(cmd_emit_required, stage="write", project=d3)
    assert rc == 0, f"整阶段自动吐应成功：{rc} {out[:200]}"
    first_specs = [r[1] for r in _stage_reads("write", None) if r[0] == "first"]
    assert len(first_specs) >= 2, f"④ 该有多节 first 档才谈得上「一次取完」：{first_specs}"
    emitted = len(re.findall(r"^—— \S+ § ", out, re.M))
    assert emitted == len(first_specs), f"应吐 {len(first_specs)} 节，实际 {emitted} 节"
    rec3 = ledger.load(d3)["refs_read"]
    assert len(rec3) == len(first_specs), f"吐过的都要登记：{rec3}"
    cond_specs = [r[1] for r in _stage_reads("write", None) if r[0] != "first"]
    for one in cond_specs:
        cpath, cquery = resolve_doc(one)
        _t, cbody, _s = section_body(open(cpath, encoding="utf-8").read(), cquery)
        probe = (cbody or "").strip()[:60]
        assert probe and probe not in out, f"条件档「{one}」正文不许自动吐——那是整本背回来了"
    rc, out = run(cmd_emit_required, stage="write", project=d3)
    assert rc == 0 and "全部登记过" in out and not re.search(r"^—— \S+ § ", out, re.M), \
        f"第二次该只报账不重吐：{out[:200]}"
    rc, out = run(cmd_emit_required, stage="write", project=None)
    assert rc == 2 and "--project" in out, f"没项目不许自动吐（读了也记不下）：{out[:160]}"
    rc, out = run(cmd_emit_required, stage="没有这步", project=d3)
    assert rc == 2 and "可选" in out, f"错阶段名要给可选项：{out[:160]}"

    print("✓ self-test 通过（八步清单与打戏路由锚点均未过期 / 单步清单够短 / 切片显著小于整本 / "
          "查无此节出声并列小节 / 空小节名拒绝 / 报账不灌正文 / claim 幂等且不记无依据的账 / "
          "文档名写错出声 / emit-required 只吐 first 档且全部登记、重跑只报账）")
    return 0


def main():
    p = argparse.ArgumentParser(description="每章七步的读取切片器")
    p.add_argument("--stage", help=f"打印这一步的清单：{'/'.join(ORDER)}")
    p.add_argument("--section", action="append", help="只取一个小节：文档#小节")
    p.add_argument("--estimate", action="store_true", help="只报字符数，不打正文")
    p.add_argument("--level", default="text", choices=("text", "json"), help="报账输出格式")
    p.add_argument("--project", help="项目目录（读台账里的 refs_read 登记）")
    p.add_argument("--claim", action="store_true", help="把 --section 登记为已读")
    p.add_argument("--emit-required", action="store_true",
                   help="配 --stage/--project：一次吐完本阶段全部 first 档小节并登记（cond/rare 不自动吐）")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()

    if args.self_test:
        return cmd_selftest(args)
    if args.emit_required:
        return cmd_emit_required(args)
    if args.claim:
        return cmd_claim(args)
    if args.section:
        return cmd_estimate(args) if (args.estimate and args.stage) else cmd_section(args)
    if args.stage:
        return cmd_estimate(args) if args.estimate else cmd_stage(args)
    # 不带参数：七步一览 + 各自读取预算（首章冷启动到底要读多少，先看见再动手）
    print(f"{'步':<6}{'阶段':<14}按需读合计")
    for k in ORDER:
        st = STAGES[k]
        rows = _stage_reads(k, args.project)
        total = sum(s for _, _, s, _, _ in rows if s)
        print(f"{st['no']:<6}{st['title']:<14}{total:,} 字符")
    print(f"  切片取用：{cmd_of('stage_plan.py')} --stage write")
    print(f"  只取一节：{cmd_of('stage_plan.py')} --section references/script-format.md#硬指标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
