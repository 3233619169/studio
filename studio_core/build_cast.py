# AI生成
#!/usr/bin/env python3
"""build_cast.py — 从 ledger.json 生成 02-人物表.md（单一真源）

人物只在 ledger.json.characters 里维护，这份 .md 是**生成物**，不要手改。
check_script.py 的「人物表外说话人」检查读的就是这份文件，格式必须能被它解析。

characters 支持两种写法（可混用）：
    ["叶飞", "张超"]
    [{"name": "叶飞", "role": "杂役弟子", "relation": "主角", "voice": "短句、硬，不解释"}]

用法：
    Web 资产页的「人物表」从 `ledger.json` 自动生成/核对；本模块只暴露纯函数，
    不再提供命令行入口。
"""

import contextlib
import io
import json
import os
import sys

# Windows GBK 控制台/管道没有 ✓✗⚠⛔，重定向输出会 UnicodeEncodeError——统一转 UTF-8（3.7+）
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DOC = "02-人物表.md"
FIELDS = ("role", "relation", "voice")


class _CastBroken(Exception):
    """台账 JSON 损坏（message 已是可读中文）。"""


def load_ledger(project):
    """读台账：复用 ledger.load 的字段兜底与损坏友好报错。"""
    # 内置 python（OfficeAce 自带 3.13）脚本模式 sys.path 不含脚本目录，
    # 同目录 import ledger 会 ModuleNotFoundError——显式兜底（正常环境幂等）。
    from studio_core import ledger
    try:
        return ledger.load(project)
    except ledger.LedgerBroken as e:
        raise _CastBroken(str(e))


def norm(entry):
    """统一成 dict。"""
    if isinstance(entry, dict):
        name = str(entry.get("name") or entry.get("名字") or "").strip()
        out = {"name": name}
        for k in FIELDS:
            out[k] = str(entry.get(k) or entry.get({"role": "身份", "relation": "关系",
                                                    "voice": "说话方式"}[k]) or "").strip()
        return out
    return {"name": str(entry).strip(), "role": "", "relation": "", "voice": ""}


def cast_of(data):
    return [c for c in (norm(e) for e in (data or {}).get("characters", [])) if c["name"]]


def render(cast, project_name=""):
    title = f"# 人物表{' · 《' + project_name + '》' if project_name else ''}"
    lines = [
        title,
        "",
        "> 本文件由 `studio_core/build_cast.py` 从 `ledger.json` 生成，**不要手改**。",
        # 占位符原样写进文档：这台机器的绝对路径一旦进 02-人物表.md，
        # 换台机器 --check 就对不上（生成物必须逐字可重现），金样例也会莫名其妙变红。
        "> 加人/改人：先改 `ledger.json.characters`，再在工作台资产页重新生成人物表"
        "（工作台与流水线共用同一个入口）。",
        "",
        f"共 {len(cast)} 人。空着的字段是台账里还没补，不是没这号人。",
        "",
    ]
    if not cast:
        lines.append("（台账 `characters` 还是空的）")
    for c in cast:
        bits = [b for b in (c["role"], c["relation"], c["voice"]) if b]
        tail = "｜".join(bits) if bits else "（身份／关系／说话方式待补）"
        lines.append(f"- **{c['name']}**｜{tail}")
    lines.append("")
    lines.append("## 写法约定")
    lines.append("")
    lines.append("- `role` 身份、`relation` 与主角关系、`voice` 说话方式（这一项必须写，是人物的识别点）")
    lines.append("- 名字 2-4 个汉字：`check_script.py` 按这个长度从本文件抓人名")
    lines.append("- 外观 10 项、服装 6 项不在这里，在 `assets/人物提示词.md` 对应角色的块里")
    lines.append("")
    return "\n".join(lines)


def cmd_build(project, out=None, check=False):
    try:
        data = load_ledger(project)
    except _CastBroken as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    if data is None:
        from studio_core import ledger
        ledger.no_ledger(project)                     # 统一文案：先指回上级项目根与近邻同名项目
        return 2
    cast = cast_of(data)
    text = render(cast, data.get("project", ""))
    target = out or os.path.join(project, DOC)

    bad = [c["name"] for c in cast if not (2 <= len(c["name"]) <= 4)]
    if bad:
        print(f"⚠ 名字不是 2-4 个汉字，check_script 抓不到：{'、'.join(bad)}", file=sys.stderr)

    if check:
        if not os.path.isfile(target):
            print("✗ 缺 02-人物表.md——在资产页点「生成人物表」", file=sys.stderr)
            return 1
        with open(target, encoding="utf-8") as f:
            old = f.read()
        if old.strip() != text.strip():
            print("✗ 02-人物表.md 与台账不一致——台账是源，在资产页重新生成", file=sys.stderr)
            return 1
        print(f"✓ 人物表与台账一致（{len(cast)} 人）")
        return 0

    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"✓ 已生成 {target}（{len(cast)} 人）")
    return 0


def cmd_selftest(_a):
    import tempfile

    d = tempfile.mkdtemp()
    ledger = {"project": "测试剧", "characters": [
        "张超",
        {"name": "叶飞", "role": "杂役弟子", "relation": "主角", "voice": "短句、硬，不解释"},
    ]}
    with open(os.path.join(d, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False)

    assert cmd_build(d) == 0, "生成应成功"
    path = os.path.join(d, DOC)
    text = open(path, encoding="utf-8").read()
    assert "- **叶飞**｜杂役弟子｜主角｜短句、硬，不解释" in text, "应渲染 dict 条目的三个字段"
    assert "- **张超**｜（身份／关系／说话方式待补）" in text, "字符串条目应留待补占位"

    import re
    names = set(re.findall(r"^\s*[-*|]?\s*\*\*([\u4e00-\u9fa5]{2,4})\*\*\s*[|｜:：\-—]", text, re.M))
    assert names == {"叶飞", "张超"}, f"check_script 应能从生成物里抓到两个名字，实际 {names}"

    assert cmd_build(d, check=True) == 0, "刚生成完应通过核对"
    with open(path, "a", encoding="utf-8") as f:
        f.write("- **手改的人**｜不该在这里\n")
    assert cmd_build(d, check=True) == 1, "手改后核对应失败"
    assert cmd_build(d) == 0, "重跑应覆盖回一致状态"
    assert cmd_build(d, check=True) == 0, "覆盖后应再次一致"
    print("✓ self-test 通过（两种条目 / 可被 check_script 解析 / 漂移检测 / 覆盖自愈）")
    return 0


def run_gate(project):
    """门禁纯函数：返回 (退出码, 输出文本)，由 verify_all / Web 直接调用。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cmd_build(project, check=True)
    return rc, buf.getvalue().strip()
