#!/usr/bin/env python3
"""novel_index.py — 长篇小说索引与切片工具（纯标准库，无第三方依赖）

设计目的：把「几十万字小说读不进上下文」这件事，变成「只需读一份几万字的索引」。

用法：
    # 建索引（默认输出到当前目录）
    python novel_index.py 小说.txt
    python novel_index.py 小说.txt --out ./我的项目

    # 只列章节目录（极轻量，先看结构）
    python novel_index.py 小说.txt --list

    # 按章范围导出原文切片（P2/P4 阶段用）
    python novel_index.py --slice ./我的项目 --from 23 --to 41

    # 自检
    python novel_index.py --self-test

退出码：0 成功 · 2 用法/缺参数（**报错文案里带下一条可复制命令**，照着跑即可）·
        3 需要用户拍板（分段方式、口径冲突——别自动重试，去 `ledger.py record --question`）。
"""

import argparse
import json
import os
import re
import sys
import tempfile

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 报错文案里给用户的命令一律用脚本自己的绝对目录：相对路径在别的 CWD 下粘进去就是 FileNotFound
HERE = os.path.dirname(os.path.abspath(__file__))


def cmd_of(script):
    return f'python "{os.path.join(HERE, script)}"'

# 章节标题的常见写法。顺序代表优先级。
CHAPTER_PATTERNS = [
    ("chinese_zhang", re.compile(r"^\s*第\s*([零一二三四五六七八九十百千万0-9]{1,10})\s*章[\s　:：、\.]*(.*)$")),
    ("chinese_jie",   re.compile(r"^\s*第\s*([零一二三四五六七八九十百千万0-9]{1,10})\s*节[\s　:：、\.]*(.*)$")),
    ("chinese_hui",   re.compile(r"^\s*第\s*([零一二三四五六七八九十百千万0-9]{1,10})\s*回[\s　:：、\.]*(.*)$")),
    ("chapter_en",    re.compile(r"^\s*Chapter\s+(\d{1,4})\b[\s　:：、\.\-]*(.*)$", re.I)),
    ("numeric_dot",   re.compile(r"^\s*(\d{1,4})\s*[\.、]\s*(\S.*)$")),
]

CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3,
             "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
             "十": 10, "百": 100, "千": 1000, "万": 10000}

# 繁简共有的高频字：用来判断哪种编码解出来的才是真中文。
# 正确解码会密集命中；GBK/Big5 互解出的乱码几乎不命中。
COMMON_CJK = set("的一是不了在人有我他她它这這个個们們中来來上大爲为為和国國地到以说說"
                 "时時要就出会會可也你对對生能而子那得于於着著下自之年过過发發后後作"
                 "里裡用道行所然家种種事成方多经經么麼去法学學如都同现現当當没沒动動"
                 "面起看定天分还還进進好小部其些主样樣理心本前开開但因只从從想实實日"
                 "军軍者意无無力它与與长長把机機十民第公此已工使情明性知全三又关關点點"
                 "正业業外将將两兩高间間由问問很最重并並物手应應战戰向头頭文体體政美相"
                 "见見被利什二等产產或新己制身果加西斯月话話合回特代内內信表化老给給世"
                 "位次度门門任常先海通教儿兒原东東声聲提立及比员員解水名真论論处處走义義")


def _decode_score(s):
    common = sum(1 for ch in s if ch in COMMON_CJK)
    bad = sum(1 for ch in s if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t"))
    return common - bad * 50


def cn_to_int(s):
    """把「一千二百三十」或「23」转成整数。无法解析时返回 None。"""
    s = s.strip()
    if s.isdigit():
        return int(s)
    if not s:
        return None
    total, section, number = 0, 0, 0
    for ch in s:
        if ch not in CN_DIGITS:
            return None
        val = CN_DIGITS[ch]
        if val >= 10:
            if number == 0:
                number = 1
            section += number * val
            number = 0
        else:
            number = val
    total = section + number
    return total if total > 0 else None


def read_text(path):
    """按内容判编码（不能只靠「能解开就算」：GBK 常能硬解 Big5 字节）。

    依次用 utf-8 / gb18030 / big5 严格解码，按高频汉字命中数打分，分高者胜；
    同分偏向 utf-8。都解不开时退回 utf-8(replace)。
    """
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    best = None
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        score = _decode_score(text) + (5 if enc == "utf-8" else 0)
        if best is None or score > best[0]:
            best = (score, text, enc)
    if best:
        return best[1], best[2]
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def detect_chapters(text):
    """识别章节。选命中次数最多且编号基本递增的那套模式。"""
    lines = text.splitlines()
    best = (0, None, [])
    for name, pat in CHAPTER_PATTERNS:
        hits = []
        for i, line in enumerate(lines):
            if len(line) > 80:          # 正文长句不做标题
                continue
            m = pat.match(line)
            if not m:
                continue
            num = cn_to_int(m.group(1))
            if num is None:
                continue
            hits.append({"idx": i, "num": num, "title": (m.group(2) or "").strip()})
        if not hits:
            continue
        mono = sum(1 for a, b in zip(hits, hits[1:]) if b["num"] >= a["num"])
        # 只有一章时没有相邻对可比，递增性平凡成立——不能因此判成乱序误判
        ratio = 1.0 if len(hits) == 1 else mono / (len(hits) - 1)
        if ratio < 0.6:                 # 编号乱序，八成是误判
            continue
        score = len(hits) * ratio
        if score > best[0]:
            best = (score, name, hits)
    return best[1], best[2], lines


def split_by_chars(text, chunk_chars):
    """没有章节标题时的兜底：按字数硬切。"""
    lines = text.splitlines()
    hits, buf, num = [], 0, 1
    start_idx = 0
    for i, line in enumerate(lines):
        buf += len(line)
        if buf >= chunk_chars:
            hits.append({"idx": start_idx, "num": num, "title": "（自动分段）"})
            num += 1
            start_idx = i + 1
            buf = 0
    if start_idx < len(lines):
        hits.append({"idx": start_idx, "num": num, "title": "（自动分段）"})
    return hits, lines


def build_chapters(hits, lines):
    """把命中位置转成 [起, 止) 的章节区间。"""
    chapters = []
    for k, h in enumerate(hits):
        start = h["idx"]
        end = hits[k + 1]["idx"] if k + 1 < len(hits) else len(lines)
        body = "\n".join(lines[start:end])
        chapters.append({
            "num": h["num"],
            "title": h["title"] or f"第{h['num']}章",
            "start": start,
            "end": end,
            "chars": len(re.sub(r"\s", "", body)),
            "body": body,
        })
    return chapters


def cmd_index(args):
    text, enc = read_text(args.novel)
    name, hits, lines = detect_chapters(text)

    if not hits:
        if not args.fallback_chars:
            print("✗ 没有识别到章节标题——这份文本里没有「第N章/节/回」这类行。", file=sys.stderr)
            print("  下一条命令（按字数切，接着就能切片）：", file=sys.stderr)
            print(f'    {cmd_of("novel_index.py")} "{args.novel}" --out "{args.out or "."}" '
                  f'--fallback-chars 3000', file=sys.stderr)
            print("  ⛔ 别自己加正则试、也别手算字数：分段方式要用户拍板时再问一句。", file=sys.stderr)
            return 2
        hits, lines = split_by_chars(text, args.fallback_chars)
        name = f"fallback_{args.fallback_chars}"

    chapters = build_chapters(hits, lines)
    total = sum(c["chars"] for c in chapters)

    outdir = args.out or "."
    os.makedirs(outdir, exist_ok=True)

    if args.list:
        for c in chapters:
            print(f"{c['num']:>4}  {c['chars']:>6}字  {c['title']}")
        print(f"\n共 {len(chapters)} 章 / {total} 字 / 编码 {enc} / 模式 {name}")
        return 0

    meta = {
        "source": os.path.abspath(args.novel),
        "encoding": enc,
        "pattern": name,
        "chunk_chars": args.fallback_chars or None,
        "total_chars": total,
        "chapter_count": len(chapters),
        "avg_chapter_chars": round(total / max(1, len(chapters))),
        "chapters": [{"num": c["num"], "title": c["title"], "chars": c["chars"]} for c in chapters],
    }
    with open(os.path.join(outdir, "meta.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    tail = args.tail
    rows = []
    for c in chapters:
        excerpt = re.sub(r"\s+", " ", c["body"].strip())
        excerpt = excerpt[-tail:] if tail else ""
        excerpt = excerpt.replace("|", "／")
        rows.append(f"| {c['num']} | {c['title']} | {c['chars']} | {excerpt} |")

    md = [
        "# 章节索引",
        "",
        f"- 原著：`{os.path.basename(args.novel)}`",
        f"- 总字数：{total:,}",
        f"- 章数：{len(chapters)}",
        f"- 平均章长：{meta['avg_chapter_chars']:,} 字",
        f"- 编码：{enc} · 切分模式：{name}",
        "",
        "> 章尾摘录用于判断每章落点，不要据此猜正文细节。要正文请用 `--slice`。",
        "",
        "| 章 | 标题 | 字数 | 章尾摘录 |",
        "|----|------|------|---------|",
    ] + rows

    index_path = os.path.join(outdir, "00-章节索引.md")
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md) + "\n")

    size = os.path.getsize(index_path)
    print(f"✓ 索引已生成：{index_path}")
    print(f"  章节 {len(chapters)} / 总字 {total:,} / 索引文件 {size/1024:.0f}KB ≈ {int(size/3/1.6/1000)}K token")
    print(f"  原著体量：约 {int(total/1.6/1000)}K token（这就是为什么不能通读）")
    return 0


def fallback_chunk(project, meta):
    """无章节标题时的切分粒度：优先索引时记下的值，其次台账配额，最后 3000。"""
    try:
        if meta.get("chunk_chars"):
            return int(meta["chunk_chars"])
    except (TypeError, ValueError):
        pass                                    # meta 是模型可手改的文件：脏值退回下一档，别抛栈
    try:
        with open(os.path.join(project, "ledger.json"), encoding="utf-8") as f:
            cpe = int(json.load(f).get("chars_per_episode") or 0)
        if cpe > 0:
            return cpe
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return 3000


def cmd_slice(args):
    meta_path = os.path.join(args.project, "meta.json")
    if not os.path.isfile(meta_path):
        print(f"✗ 找不到 {meta_path}——先建索引：\n    "
              f'{cmd_of("novel_index.py")} "<原著.txt>" --out "{args.project}"',
              file=sys.stderr)
        return 2
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except json.JSONDecodeError as e:
        print(f"✗ {meta_path} JSON 损坏：第 {e.lineno} 行第 {e.colno} 列，{e.msg}——"
              f"重跑建索引即可：\n    "
              f'{cmd_of("novel_index.py")} "<原著.txt>" --out "{args.project}"',
              file=sys.stderr)
        return 2
    except OSError as e:
        print(f"✗ 读不了 {meta_path}：{e.strerror or e}", file=sys.stderr)
        return 2
    if not isinstance(meta, dict):
        print(f"✗ {meta_path} 根节点应是对象，实际是 {type(meta).__name__}——重跑建索引", file=sys.stderr)
        return 2

    src = str(meta.get("source") or "").strip()
    if not src:
        print(f"✗ {meta_path} 里没有 source（原著路径）——重跑建索引", file=sys.stderr)
        return 2
    if not os.path.isfile(src):
        print(f"✗ 索引记下的原著不在了：{src}\n"
              f"  原著多半被移动或改名了。用新路径重跑建索引，再回来 --slice", file=sys.stderr)
        return 2
    try:
        text, _ = read_text(src)
    except OSError as e:
        print(f"✗ 读不出原著 {src}：{e.strerror or e}", file=sys.stderr)
        return 2
    name, hits, lines = detect_chapters(text)
    if not hits:
        hits, lines = split_by_chars(text, fallback_chunk(args.project, meta))
    chapters = build_chapters(hits, lines)

    picked = [c for c in chapters if args.from_ <= c["num"] <= args.to]
    if not picked:
        print(f"✗ 章范围 {args.from_}-{args.to} 内没有章节——先列章节目录：\n    "
              f'{cmd_of("novel_index.py")} --list --out "{args.project}"',
              file=sys.stderr)
        return 2

    est = sum(c["chars"] for c in picked)
    print(f"# 原文切片 · 第 {args.from_}-{args.to} 章（{len(picked)} 章 / {est:,} 字 ≈ {int(est/1.6/1000)}K token）", file=sys.stderr)
    # 落盘到 <项目目录>/chapters/ch-NNN.txt：保真门逐条回原文核对出处，靠的就是这些文件
    chdir = os.path.join(args.project, "chapters")
    try:
        os.makedirs(chdir, exist_ok=True)
    except OSError as e:
        print(f"✗ 建不了 {chdir}：{e.strerror or e}", file=sys.stderr)
        return 2
    for c in picked:
        rel = os.path.join("chapters", f"ch-{c['num']:03d}.txt")
        dest = os.path.join(args.project, rel)
        try:
            with open(dest, "w", encoding="utf-8", newline="\n") as f:
                f.write(c["body"])
        except OSError as e:
            print(f"✗ 写不了 {dest}：{e.strerror or e}", file=sys.stderr)
            return 2
        print(f"  → 已写 {rel}（{c['chars']:,} 字）", file=sys.stderr)
        # 同时出摘要：AI 后面读摘要就够了，**不必再把原文读进上下文**
        try:
            import episode_budget as eb
            d = eb.digest(c["body"])
            drel = os.path.join("chapters", f"ch-{c['num']:03d}.digest.md")
            ddest = os.path.join(args.project, drel)
            with open(ddest, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"# 第 {c['num']} 章 · {c['title']}｜章节摘要\n\n")
                f.write(f"原文 {d['total_chars']:,} 字 = 对白 {d['dialogue_chars']:,} 字"
                        f"（{d['dialogue_ratio']:.0%}，{d['quote_count']} 句）+ 叙述 {d['narration_chars']:,} 字"
                        f"｜{d['paragraphs']} 段\n\n")
                f.write(f"→ 可撑 {d['episodes_lo']:.1f}~{d['episodes_hi']:.1f} 集，"
                        f"约 {d['episodes']} 集（对白容量 60×60%~75%×4.5）\n\n")
                if d["roster"]:
                    f.write(f"→ 名册：{'、'.join(d['roster'])}\n\n")
                f.write("─ 可演料 ─\n")
                f.write("\n".join(d["digest_lines"]) + "\n")
            print(f"  → 已写 {drel}（AI 读这个，不必回原文）", file=sys.stderr)
        except Exception as e:                      # 摘要失败不许拖垮切片
            print(f"  ⚠ 摘要没生成（{e}）——原文已落盘，可事后单独跑 episode_budget.py",
                  file=sys.stderr)
    # ⛔ 原来这里无条件 print 整章正文——每跑一次 --slice 就把全文灌进上下文，
    #    AI「看输出确认」就等于把同一章读了 N 遍。现在默认**不打印正文**。
    if getattr(args, "print_body", False):
        for c in picked:
            print(f"\n\n===== 第 {c['num']} 章 · {c['title']} =====\n")
            print(c["body"])
    else:
        print("  → 正文未打印（要打印加 --print-body；正常流程读 .digest.md 即可）",
              file=sys.stderr)
    return 0


def cmd_selftest(_args):
    sample = """第一卷 落水

第一章 退婚

林晚站在民政局门口，手里捏着户口本。
陆时衍从台阶上走下来，脚步没停。

第二章 照片

她把婚书捡起来，指腹碰到一张照片。

第三章 旧账

那笔账，该算了。
"""
    _, hits, lines = detect_chapters(sample)
    assert len(hits) == 3, f"应识别 3 章，实际 {len(hits)}"
    assert hits[0]["num"] == 1 and hits[2]["num"] == 3, "章号解析错误"
    assert cn_to_int("一百零三") == 103, "中文数字解析错误"
    assert cn_to_int("十五") == 15, "中文数字解析错误"
    assert cn_to_int("两") == 2 and cn_to_int("两百零三") == 203, "「两」开头的数字解析错误"
    assert cn_to_int("7") == 7, "阿拉伯数字解析错误"
    chs = build_chapters(hits, lines)
    assert chs[0]["chars"] > 0, "字数统计为 0"
    assert "第一章" in chs[0]["body"], "章节正文范围错误"

    samples = [
        ("gbk", "第一章 退婚\n林晚站在民政局门口，手里捏着户口本。"),
        ("big5", "第一章 退婚\n林晚站在民政局門口，手裡捏著戶口本。"),
    ]
    for enc, text in samples:
        fd, path = tempfile.mkstemp(suffix=".txt")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(text.encode(enc))
            got, used = read_text(path)
            assert got == text, f"{enc} 文件解码错误（用了 {used}）"
        finally:
            os.unlink(path)
    # —— cmd_slice 的坏输入：meta 缺失 / JSON 损坏 / 没 source / 原著被移走 ——
    # 这四种都是重开一个会话或换台机器后的常态，只能 rc=2 + 一句人话，不许抛栈。
    import contextlib
    import io

    class _Args:
        def __init__(self, project, from_=1, to=99):
            self.project, self.from_, self.to = project, from_, to

    for label, meta_raw in [("meta 损坏", '{"source": '),
                            ("没写 source", '{"chapter_count": 3}'),
                            ("原著不在了", '{"source": "已经删掉的小说.txt"}')]:
        td = tempfile.mkdtemp()
        with open(os.path.join(td, "meta.json"), "w", encoding="utf-8") as f:
            f.write(meta_raw)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            rc = cmd_slice(_Args(td))
        assert rc == 2, f"{label}：应 rc=2，实际 {rc}"
        assert "Traceback" not in buf.getvalue(), f"{label}：不该抛栈\n{buf.getvalue()}"

    # 端到端：建索引 → 切片（含中文数字脏值的 chunk_chars 也不能崩）
    td = tempfile.mkdtemp()
    novel = os.path.join(td, "n.txt")
    with open(novel, "w", encoding="utf-8") as f:
        f.write(sample)
    idx = os.path.join(td, "idx")
    ai = _Args(None)
    ai.novel, ai.out, ai.list, ai.tail, ai.fallback_chars = novel, idx, False, 20, 0
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cmd_index(ai)
    assert rc == 0, f"建索引应成功：{buf.getvalue()}"
    with open(os.path.join(idx, "meta.json"), encoding="utf-8") as f:
        m = json.load(f)
    with open(os.path.join(idx, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(dict(m, chunk_chars="三千"), f, ensure_ascii=False)   # 脏值：应退回默认而不是崩
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cmd_slice(_Args(idx, 1, 2))
    assert rc == 0, f"--slice 应成功：{rc} {buf.getvalue()[-300:]}"
    assert "第三章" not in buf.getvalue(), "只应输出 1-2 章"

    # ⛔ 切片**不许把正文打到 stdout**：那会把整章灌进模型上下文，
    #    AI「跑一次看看」就等于把同一章读了 N 遍。默认只落盘。
    assert "退婚" not in buf.getvalue(), \
        f"--slice 不该把正文打进 stdout（那等于反复读同一章）：{buf.getvalue()[:200]}"
    # 正文落盘了，摘要也落盘了——AI 读摘要即可，不必回原文
    ch1 = os.path.join(idx, "chapters", "ch-001.txt")
    dg1 = os.path.join(idx, "chapters", "ch-001.digest.md")
    assert os.path.isfile(ch1), "--slice 应落盘章节原文"
    assert os.path.isfile(dg1), "--slice 应同时落盘章节摘要（AI 读它，不必回原文）"
    with open(dg1, encoding="utf-8") as f:
        dtext = f.read()
    assert "退婚" in dtext, "摘要里应有这一章的内容"
    # 显式要正文时才打
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2), contextlib.redirect_stderr(buf2):
        ai2 = _Args(idx, 1, 2)
        ai2.print_body = True
        cmd_slice(ai2)
    assert "退婚" in buf2.getvalue(), "--print-body 才该把正文打出来"
    # 切片必须落盘 chapters/ch-NNN.txt：保真门逐条回原文核对出处靠的就是它
    ch1 = os.path.join(idx, "chapters", "ch-001.txt")
    assert os.path.isfile(ch1), f"--slice 应写出 {ch1}（保真门要按 source_file 回原文核对）"
    with open(ch1, encoding="utf-8") as f:
        assert "林晚" in f.read(), "落盘的章节内容应与原文一致"

    # 单章小说也必须能识别：一章时没有相邻对可比，不能判成乱序误判
    td1 = tempfile.mkdtemp()
    one = os.path.join(td1, "one.txt")
    with open(one, "w", encoding="utf-8") as f:
        f.write("第1章 他是个疯子\n玄天宗，杂役峰，紫竹林。\n少年挥剑斩竹。\n")
    idx1 = os.path.join(td1, "idx")
    ai1 = _Args(None)
    ai1.novel, ai1.out, ai1.list, ai1.tail, ai1.fallback_chars = one, idx1, False, 20, 0
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cmd_index(ai1)
    assert rc == 0, f"单章小说建索引应成功：{buf.getvalue()[-300:]}"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cmd_slice(_Args(idx1, 1, 1))
    assert rc == 0, f"单章小说切片应成功：{rc}"
    assert os.path.isfile(os.path.join(idx1, "chapters", "ch-001.txt")), "单章小说也应落盘"
    print("✓ self-test 通过（章节识别 / 单章小说 / 中文数字含「两」/ 字数统计 / 区间切分 / "
          "GBK·Big5 判码 / meta 坏输入 rc=2 不抛栈 / 索引→切片端到端）")
    return 0


def main():
    p = argparse.ArgumentParser(description="长篇小说索引与切片工具")
    p.add_argument("novel", nargs="?", help="小说 txt 路径")
    p.add_argument("--out", help="索引输出目录（默认当前目录）")
    p.add_argument("--list", action="store_true", help="只列章节目录，不写文件")
    p.add_argument("--tail", type=int, default=200, help="每章摘录末尾字数，0=不摘录（默认 200）")
    p.add_argument("--fallback-chars", type=int, default=0, help="无章节标题时按字数切分")
    p.add_argument("--slice", dest="project", help="按章导出原文：项目目录")
    p.add_argument("--print-body", action="store_true",
                   help="切片时把正文打到 stdout（默认不打——那会把整章灌进上下文）")
    p.add_argument("--from", dest="from_", type=int, default=1, help="切片起始章")
    p.add_argument("--to", dest="to", type=int, default=99999, help="切片结束章")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()

    if args.self_test:
        return cmd_selftest(args)
    if args.project:
        return cmd_slice(args)
    if not args.novel:
        p.print_help()
        return 2
    if not os.path.isfile(args.novel):
        print(f"✗ 文件不存在：{args.novel}——原著路径要写对，形如：\n    "
              f'{cmd_of("novel_index.py")} "<原著.txt>" --out "<项目目录>"',
              file=sys.stderr)
        return 2
    return cmd_index(args)


if __name__ == "__main__":
    sys.exit(main())
