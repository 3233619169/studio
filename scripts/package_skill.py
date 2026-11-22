#!/usr/bin/env python3
"""package_skill.py — 把技能打包成可分发目录/zip（纯标准库）

为什么需要：技能目录同时是智能体的工作目录，运行时把 AGENT.md／memory/／context/／
.agent_history/ 这些状态写在了旁边。整目录一压就是「一半是技能、一半是别人家的记忆」，
而打包出去的运行时文件里可能有本机路径、会话片段——不该走的东西一个都别带走。

清单只有这份脚本说了算：`SHIP_PATHS` 是白名单，白名单之外的路径一律不进包，
`--list` 会把「留在包里」和「留在工作区」两栏都打出来，让人看见被排除的东西（排除 ≠ 隐藏）。

用法（`<技能目录>` = 本脚本所在目录的上一级）：
    python <技能目录>/scripts/package_skill.py --check                # 只看清单，不落盘（默认就是本技能目录）
    python <技能目录>/scripts/package_skill.py --out dist             # 拷一份干净目录
    python <技能目录>/scripts/package_skill.py --zip dist/novel-to-short-drama.zip
    python <技能目录>/scripts/package_skill.py --skill-dir <别的技能目录> --check
    python <技能目录>/scripts/package_skill.py --install <已安装技能目录>   # 同步双副本并逐文件比哈希
    python <技能目录>/scripts/package_skill.py --self-test
"""

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sys
import zipfile

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 交付白名单：Studio 前端源码不打包，但共享 API schema 供外部分发包中的回归测试读取。
SHIP_PATHS = ("SKILL.md", "scripts", "references", "tests", "PORTING.md", "skills", "docs",
              "frontend/contracts/studio-api.schema.json")
# 明确排除的运行时/维护条目——列出来是为了让 --check 能报「这些留在工作区」，
# 而不是悄悄消失；不在 SHIP_PATHS 也不在这里的顶层条目照样不打包，但会额外告警（可能是新混进来的状态）。
KNOWN_RUNTIME = ("AGENT.md", "AGENTS.md", ".cursorrules", ".traerules", "SOUL.md", "IDENTITY.md", "USER.md", "HEARTBEAT.md",
                 "BACKLOG.md", "CHANGELOG.md", "memory", "messages", "context",
                 "agents", "skills", "todo", "coding_memory",
                 # 联调/单测曾在技能目录里就地跑，留下这些**运行时状态**（只含 .studio
                 # 或日志，不含技能内容）。不打包、不删除，只在 --check 的「留在工作区」里点名。
                 "P", "vibe_videos", "studio.log", "studio.err.log")
# 带连字符前缀的临时项目目录：每个批次的名字随机（rv4-probe-xxxx / studio-lifecycle-xxxx），
# 枚举不现实，按前缀认。它们只有 .studio / scripts 这类空壳，属于运行时残留，不是技能内容。
KNOWN_RUNTIME_PREFIXES = ("rv4-", "studio-lifecycle-")
# 交付项目产物：技能目录允许**就地**当项目目录用（`drama.py init .`），
# 这些是逐片生产的中间与交付物，永远不进包。名字都来自 references/project-layout.md
# 与 drama.py init 生成的清单，不许随手加：加之前先确认它是标准项目文件。
KNOWN_PROJECT = ("ledger.json", "assets", "model", "prompts", "fidelity", "deliver",
                 "projects", "storyboard", "00-原著全文.txt", "00-原著章节.md",
                 "01-影像基底.md", "02-人物表.md", "03-场景表.md", "03-画风锁.md",
                 "04-素材接线单.md", "04-资产及出镜清单.md")
# 外部工具（前端工作台）在技能目录里留下的运行状态，同样不打包
KNOWN_TOOLING = ("frontend", "studio_config.json", "server_debug.log")
KNOWN_HIDDEN = (".agent_history", ".workbuddy", "_diag_archive", "_review_manju_laoli",
                ".git", ".gitignore", ".DS_Store", "Thumbs.db")
SKIP_NAMES = ("__pycache__",)
SKIP_SUFFIX = (".pyc", ".pyo", ".bak")

NAME = "novel-to-short-drama"


def skill_root(args):
    """不接 --project：本套件的 `--project` 一律指交付项目目录，这里要的是技能自己的目录，别混叫。"""
    return os.path.abspath(args.skill_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def iter_ship_files(root):
    """按白名单展开成 (相对路径, 绝对路径)，逐层跳过缓存与备份。"""
    out = []
    for rel_path in SHIP_PATHS:
        p = os.path.join(root, rel_path)
        if not os.path.exists(p):
            continue
        if os.path.isfile(p):
            out.append((rel_path.replace("\\", "/"), p))
            continue
        for dirpath, dirnames, filenames in os.walk(p):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES)
            for fn in sorted(filenames):
                if fn.endswith(SKIP_SUFFIX):
                    continue
                ap = os.path.join(dirpath, fn)
                out.append((os.path.relpath(ap, root).replace("\\", "/"), ap))
    return out


def classify(root):
    """→ (ship 列表, 留在工作区列表, 未知顶层条目列表)"""
    entries = sorted(os.listdir(root))
    ship = iter_ship_files(root)
    stay, unknown = [], []
    for e in entries:
        if e in SHIP_PATHS:
            continue
        # 缓存/备份也算「留在工作区」——不打包，但也不悄悄消失；
        # 只有既不在白名单也不认识顶层条目的，才是要人判决的新状态。
        if (e in KNOWN_RUNTIME or e in KNOWN_PROJECT or e in KNOWN_TOOLING
                or e in KNOWN_HIDDEN or e in SKIP_NAMES or e.startswith(".")
                or e.startswith(KNOWN_RUNTIME_PREFIXES)):
            stay.append(e)
        else:
            unknown.append(e)
    return ship, stay, unknown


def cmd_check(root):
    ship, stay, unknown = classify(root)
    size = sum(os.path.getsize(p) for _, p in ship)
    print(f"打包清单（{os.path.basename(root)}）")
    print(f"  进包：{len(ship)} 个文件，{size / 1024:.0f} KB")
    for rel_path in SHIP_PATHS:
        n = sum(1 for r, _ in ship if r == rel_path or r.startswith(rel_path + "/"))
        if n:
            print(f"    {rel_path}: {n}")
    print(f"  留在工作区（不打包）：{len(stay)} 项——" + "、".join(stay))
    if unknown:
        print("  ⚠ 顶层出现清单外的条目：" + "、".join(unknown) +
              "——不打包它，但请确认这是不是新混进技能目录的运行时状态（是就补进 KNOWN_RUNTIME）")
    # 引用完整性：包里不能留着指向包外文件的反引号名（打包后才暴露的死链）
    ship_names = {r.split("/")[-1] for r, _ in ship}
    links = {}
    for rel, ap in ship:
        if not rel.endswith(".md"):
            continue
        with open(ap, encoding="utf-8", errors="replace") as f:
            text = f.read()
        for m in re.finditer(r"`([A-Za-z0-9_\u4e00-\u9fa5·\-]+\.(?:md|py|txt))`", text):
            name = m.group(1)
            if name in ship_names or re.match(r"^\d{2}-.*\.md$|^ep-.*\.md$|提示词\.md$|ledger\.json$|concat.*\.txt$|剪辑单\.md$", name):
                continue
            if any(w in text[max(0, m.start() - 60):m.start()]
                   for w in ("上游", "移植", "来源", "远端", "manju", "老李", "社区", "非官方")):
                continue
            links.setdefault(name, set()).add(rel)
    if links:
        print("  ⛔ 包内引用了不在包里的文件（分发后就是死链）：")
        for name, where in sorted(links.items()):
            print(f"    `{name}` ← " + "、".join(sorted(where)))
        return 1
    print("  ✓ 引用完整性：包内点名的文件都在包里")
    return 0


def cmd_copy(root, out_dir, zip_to):
    ship, stay, _ = classify(root)
    if zip_to:
        os.makedirs(os.path.dirname(os.path.abspath(zip_to)), exist_ok=True)
        with zipfile.ZipFile(zip_to, "w", zipfile.ZIP_DEFLATED) as z:
            for rel, ap in ship:
                z.write(ap, f"{NAME}/{rel}")
        print(f"✓ 已打包 {len(ship)} 个文件 → {zip_to}（{os.path.getsize(zip_to) / 1024:.0f} KB）")
        return 0
    dest = os.path.join(os.path.abspath(out_dir), NAME)
    if os.path.isdir(dest):
        shutil.rmtree(dest)                       # 只删自己生成的产物目录，不碰工作区
    for rel, ap in ship:
        tp = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(tp), exist_ok=True)
        shutil.copy2(ap, tp)
    print(f"✓ 已打包 {len(ship)} 个文件 → {dest}")
    print(f"  留在工作区未打包：{len(stay)} 项")
    return 0


def cmd_install(root, dest):
    """把包内清单原样铺到安装目录，并逐文件比 sha256——「同步过了」要有证据。

    只覆盖我们清单里的文件，安装目录里的别的东西一律不动、只点名：
    那个目录可能同时是别的运行家的家，删它等于替别人做决定。
    """
    ship, _stay, _unknown = classify(root)
    if not ship:
        print(f"✗ {root} 下找不到 {SHIP_PATHS} 任何一项——这不是技能目录", file=sys.stderr)
        return 2
    if not os.path.isdir(dest):
        print(f"✗ 安装目录不存在：{dest}——先确认技能装在哪，再跑：\n    "
              f'python "{os.path.abspath(__file__)}" --install "<安装目录>"', file=sys.stderr)
        return 2
    if os.path.abspath(dest) == os.path.abspath(root):
        print(f"✗ 安装目录就是开发目录（{root}）——自己拷自己会把「同步过了」变成假话",
              file=sys.stderr)
        return 2

    def sha(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(65536), b""):
                h.update(blk)
        return h.hexdigest()

    copied, same, bad = 0, 0, []
    for rel, ap in ship:
        tp = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(tp), exist_ok=True)
        if os.path.isfile(tp) and sha(tp) == sha(ap):
            same += 1
            continue
        shutil.copy2(ap, tp)
        copied += 1
        if sha(tp) != sha(ap):
            bad.append(rel)
    if bad:
        print(f"✗ 拷完还比对不上的 {len(bad)} 个：{bad[:5]}——"
              f"多半是杀软/只读，先修这个再谈发布")
        return 1
    # 安装目录里「不是我们清单里的」顶层条目：点名，不删
    ours = {r.split("/")[0] for r, _ in ship}
    stray = [e for e in sorted(os.listdir(dest))
             if e not in ours and e not in SKIP_NAMES and not e.startswith(".")]
    print(f"✓ 已同步 {len(ship)} 个文件 → {dest}（新拷 {copied}，本就一致 {same}）")
    if stray:
        print(f"  ⚠ 安装目录里还有 {len(stray)} 项不是这个包拷的（没动它们）："
              f"{'、'.join(stray[:12])}")
    # 逐文件哈希取证：写一份 manifest，下次 --install 一眼能看出谁漂了
    man = os.path.join(dest, ".install-manifest.json")
    with open(man, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"source": os.path.abspath(root),
                   "files": {rel: sha(ap) for rel, ap in ship}}, f,
                  ensure_ascii=False, indent=0, sort_keys=True)
    print(f"  ✓ 哈希清单：{man}")
    return 0


def cmd_self_test(_a):
    import tempfile
    root = skill_root(argparse.Namespace(skill_dir=None))
    ship, stay, unknown = classify(root)
    assert any(r == "SKILL.md" for r, _ in ship), "SKILL.md 必须在包内"
    assert any(r.startswith("references/official/base-en.txt") for r, _ in ship), \
        "官方逐字副本必须随包分发，否则收包的人只能凭文档转述引用官方"
    assert any(r == "docs/PROMPT-BEST-PRACTICES.md" for r, _ in ship), \
        "提示词最佳实践契约必须随包分发，否则 quality_score 的文档真源会变成死链"
    assert "AGENT.md" not in [r for r, _ in ship], "运行时人格文件不能进包"
    assert not [r for r, _ in ship if "__pycache__" in r], "缓存目录不能进包"
    assert not unknown, f"顶层有清单外条目，先判决再打包：{unknown}"
    # 跑一次脚本就会在顶层长出 __pycache__：它算「留在工作区」，不算「新混进来的状态」，
    # 否则每次回归都被自己刚生成的缓存卡住，而真混进来的东西反而淹在噪音里。
    fake = tempfile.mkdtemp()
    os.makedirs(os.path.join(fake, "scripts"))
    os.makedirs(os.path.join(fake, "__pycache__"))
    os.makedirs(os.path.join(fake, "memory"))
    with open(os.path.join(fake, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("# 假技能\n")
    _sh, stay2, unknown2 = classify(fake)
    assert "__pycache__" in stay2 and "memory" in stay2, f"缓存与运行时状态都该归「留在工作区」：{stay2}"
    assert unknown2 == [], f"假技能目录不该有清单外条目：{unknown2}"
    os.makedirs(os.path.join(fake, "另一个会话的记忆"))
    assert classify(fake)[2] == ["另一个会话的记忆"], "真正不认识的新条目必须报出来让人判决"

    # --install：拷过去要逐文件比哈希，别人目录里的东西只点名不删
    dest = os.path.join(fake, "安装副本")
    os.makedirs(dest)
    with open(os.path.join(dest, "别人的笔记.md"), "w", encoding="utf-8") as f:
        f.write("不是这个包拷来的\n")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc1 = cmd_install(root, dest)
    assert rc1 == 0, f"首次安装同步应成功：{rc1} {buf.getvalue()[-300:]}"
    with open(os.path.join(root, "SKILL.md"), "rb") as f:
        src_hash = hashlib.sha256(f.read()).hexdigest()
    man = json.load(open(os.path.join(dest, ".install-manifest.json"), encoding="utf-8"))
    assert man["files"]["SKILL.md"] == src_hash, "装过去的 SKILL.md 哈希要和源对不上才是问题"
    assert os.path.isfile(os.path.join(dest, "别人的笔记.md")), "安装同步不许删目标目录里别人的东西"
    assert "别人的笔记.md" in buf.getvalue(), "清单外的东西要当场点名（不删，但也不能装看不见）"
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc2 = cmd_install(root, dest)
    assert rc2 == 0 and "新拷 0" in buf2.getvalue(), \
        f"第二次同步应全是「本就一致」：{buf2.getvalue()[-200:]}"
    with open(os.path.join(dest, "SKILL.md"), "a", encoding="utf-8") as f:
        f.write("\n被人改过\n")
    buf3 = io.StringIO()
    with contextlib.redirect_stdout(buf3):
        rc3 = cmd_install(root, dest)
    assert rc3 == 0 and "新拷 1" in buf3.getvalue(), \
        f"目标侧被改过要重拷（同步是覆盖，不是「差不多就行」）：{buf3.getvalue()[-200:]}"
    assert cmd_install(root, os.path.join(fake, "不存在的路")) == 2, "安装目录不存在要退 2 并给命令"
    # 包外引用必须被 cmd_check 抓住：造一个只存在于工作区的名字
    bad = "`CHANGELOG.md` 里记着版本历史"
    assert re.search(r"`([A-Za-z0-9_\u4e00-\u9fa5·\-]+\.(?:md|py|txt))`", bad).group(1) not in \
        {r.split("/")[-1] for r, _ in ship}, "自检样例应指向包外文件"
    print(f"✓ self-test 通过（清单 {len(ship)} 个文件；排除 {len(stay)} 项运行时状态）")
    return 0


def main():
    p = argparse.ArgumentParser(description="技能打包：只带 SKILL/scripts/references/tests/PORTING")
    p.add_argument("--skill-dir", help="技能目录（默认取本脚本的上一级）")
    p.add_argument("--check", action="store_true", help="只打印清单与引用完整性，不落盘")
    p.add_argument("--out", help="把干净目录拷到这里")
    p.add_argument("--zip", dest="zip_to", help="打成 zip 的路径")
    p.add_argument("--install", metavar="目录",
                   help="把清单原样同步到已安装的技能目录，并逐文件比 sha256")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    root = skill_root(a)
    if a.self_test:
        return cmd_self_test(a)
    if a.install:
        return cmd_install(root, a.install)
    if a.out or a.zip_to:
        return cmd_copy(root, a.out or os.path.join(root, "dist"), a.zip_to)
    return cmd_check(root)


if __name__ == "__main__":
    sys.exit(main())
