# -*- coding: utf-8 -*-
"""server/core/storyboard_compiler.py — 中文分镜卡真源：解析、H3/Seedance 确定性编译与校验。

真源 = storyboard/ep-NNN.json（中文分镜卡 + [EN] 英文槽位）。
prompts/ep-NNN.md 是编译产物：英文外观锁逐字复制、切点时间码、(Sx) 发声编号、台词行
均由代码确定性生成（同 scripts/build_h3.py 的哲学：这些以前由模型手打，现在由代码保证），
可随时从真源幂等重编译；手改内容只进 JSON 的 *_override 字段，不污染编译产物。
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

from server.core.asset_manager import list_assets
from server.core.style_lock import read_style_block

# ---------------------------------------------------------------- 路径与常量

STORYBOARD_VERSION = 1

ASSET_MD_FILES = {
    "character": "人物提示词.md",
    "scene": "场景提示词.md",
    "prop": "道具提示词.md",
}
# 小标题不许改字（与 references/asset-prompts.md 的资产卡纪律一致）
ANCHOR_HEADINGS = {
    "lock": "### 英文外观锁（Appearance Lock）",
    "voice": "### H3 音色句（英文，一句：音色、语速、气质）",
    "space": "### H3 空间句（英文，一句：空间结构与固定物件）",
    "shape": "### H3 形制句（英文，一句：形制与材质）",
}
SECTION_PREFIXES = ("角色：", "场景：", "道具：")

EN_MARKER = "[EN]"

# 段时长硬区间（与 scripts/check_h3.py 4-15s 判定一致）
SEG_DURATION_RANGE = (4, 15)
IMAGES_LIMIT = 9

# 中文卡 → 英文兜底转写（action_en 缺失时的降级用，不是主路径）
SIZE_EN = {
    "全景": "a full shot", "中景": "a medium shot", "中近景": "a medium close shot",
    "近景": "a close shot", "特写": "a close-up", "大特写": "an extreme close-up",
    "远景": "a long shot", "半身": "a medium shot",
}
MOVE_EN = {
    "固定机位": "the camera holds a static shot", "缓推": "the camera pushes in slowly",
    "急推": "the camera pushes in fast", "缓拉": "the camera pulls back slowly",
    "横移": "the camera tracks sideways", "跟拍": "the camera follows the subject",
    "摇镜": "the camera pans across the scene", "升降": "the camera cranes up",
}
MODE_LABEL_CN = {"inner": "心声", "voiceover": "画外音", "on_screen": ""}


def storyboard_path(project_dir: str, ep: int) -> str:
    return os.path.join(project_dir, "storyboard", f"ep-{ep:03d}.json")


def load_storyboard(project_dir: str, ep: int) -> Optional[Dict[str, Any]]:
    """读真源；不存在或损坏返回 None（调用方走 legacy 兜底）。"""
    path = storyboard_path(project_dir, ep)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("segments") is not None:
            return data
    except Exception:
        pass
    return None


def save_storyboard(project_dir: str, ep: int, data: Dict[str, Any], model: Optional[str] = None) -> str:
    """原子写真源（tmp + replace），返回路径。

    产物自描述（溯源）：每次落盘自动盖 ``generated_at``（ISO 本地时间带时区），
    传入 ``model`` 时同时盖生成模型。不传 model 不抹掉已有值——单段重编译、
    手改保存等不知道模型的调用方保留原溯源。"""
    path = storyboard_path(project_dir, ep)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = dict(data)
    data.setdefault("version", STORYBOARD_VERSION)
    data["ep"] = ep
    data["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    if model:
        data["model"] = model
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------- 资产锚点与画风句

def _strip_section_prefix(name: str) -> str:
    for p in SECTION_PREFIXES:
        if name.startswith(p):
            return name[len(p):]
    return name


def read_anchor_sections(project_dir: str) -> Dict[str, Dict[str, str]]:
    """扫描 assets/{人物,场景,道具}提示词.md，按条目名抽英文锚点小节。

    返回 {条目名: {"lock"/"voice"/"space"/"shape": 英文正文}}。锚点是
    「每项目只填一次」的真源（build_h3 同款纪律），编译时逐字复制进正文。
    """
    out: Dict[str, Dict[str, str]] = {}
    for kind, fn in ASSET_MD_FILES.items():
        path = os.path.join(project_dir, "assets", fn)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            continue
        cur_name: Optional[str] = None
        cur_key: Optional[str] = None
        cur_buf: List[str] = []
        heading_to_key = {v: k for k, v in ANCHOR_HEADINGS.items()}

        def flush() -> None:
            nonlocal cur_key, cur_buf
            if cur_name and cur_key:
                body = "\n".join(cur_buf).strip()
                if body:
                    out.setdefault(cur_name, {}).setdefault(cur_key, body)
            cur_key = None
            cur_buf = []

        for line in text.splitlines():
            s = line.strip()
            if s.startswith("## "):
                flush()
                cur_name = _strip_section_prefix(s[3:].strip())
                # 去掉模板提示尾巴（如「示例角色（照它填，填完改名字和内容，或直接删掉）」）
                cur_name = re.sub(r"（.*$", "", cur_name).strip()
            else:
                m = heading_to_key.get(s)
                if m and cur_name:
                    flush()
                    cur_key = m
                elif cur_key is not None:
                    if s.startswith("### ") or s.startswith("> "):
                        # 下一个小节开始 / 注释行
                        if s.startswith("### "):
                            flush()
                        continue
                    if s:
                        cur_buf.append(s)
        flush()
    return out


def read_style_line(project_dir: str) -> str:
    """画风锁 STYLE 块正文；锁里没有已填的 STYLE 块时返回空串（不做兜底猜测）。

    取句优先级统一走 resolve_style_sentence：锁 STYLE 块 > 真源 style_en > 通用兜底。
    """
    return read_style_block(project_dir)


def resolve_style_sentence(data: Dict[str, Any], project_dir: str) -> str:
    """H3 编译的画风句唯一取值口。

    锁是画风真源（卡确认时把卡的 H3 段首句写进锁），所以锁 STYLE 块优先；
    真源 style_en（LLM 现编句）只兜「老项目有真源但锁还没升级」的场景；
    两头都没有才给通用兜底——每集重新发明画风就是跨集风格漂移，不许。
    """
    locked = read_style_block(project_dir)
    if locked:
        return locked
    from_source = (data.get("style_en") or "").strip()
    if from_source:
        return from_source
    return "Stylized cinematic CG, high contrast, shallow depth of field."


def asset_entry_map(project_dir: str) -> Dict[str, Dict[str, Any]]:
    """资产代码 → 资产条目（kind/name/controls）。"""
    try:
        return {a["code"]: a for a in list_assets(project_dir) if a.get("code")}
    except Exception:
        return {}


def _asset_kind(code: str, entry: Optional[Dict[str, Any]]) -> str:
    if entry and entry.get("kind"):
        kind = entry["kind"]
        if kind in ("scene", "prop", "group"):
            return kind
    if code.startswith("SCN"):
        return "scene"
    if code.startswith("PRP"):
        return "prop"
    if code.startswith("GRP"):
        return "group"
    return "character"


# ---------------------------------------------------------------- 中文分镜卡解析

_SEG_HEAD_RE = re.compile(r"(?m)^#{0,3}\s*\*{0,2}段\s*(\d+)\s*[·:：]\s*(\d+)\s*s?\s*\*{0,2}\s*$")
_SUBJ_ITEM_RE = re.compile(r"Image\s*(\d+)\s*[=＝]\s*([A-Za-z]{2,4}-\d{2,4})\s*[（(]([^）)]*)[）)]?")
_SHOT_HEAD_RE = re.compile(r"^【镜\s*(\d+)\s*[】］]\s*([^｜|\n]*)[｜|]([^｜|\n]*)[｜|](\d+(?:\.\d+)?)\s*s?\s*$")
_ACTION_RE = re.compile(r"^画面\s*[:：]\s*(.*)$")
_DIALOGUE_RE = re.compile(r"^台词\s*([^（(：:\n]+?)\s*(?:[（(]([^）)]*)[）)])?\s*[:：]\s*(.*)$")
_SOUND_RE = re.compile(r"^【声音】\s*(.*)$")
_MUSIC_RE = re.compile(r"^【配乐】\s*(.*)$")
_SUMMARY_RE = re.compile(r"^【概括】\s*(.*)$")
_EN_SLOT_RE = re.compile(r"^\[EN\]\s*(style|summary|shot\s*(\d+)|soundscape|music)\s*[:：]\s*(.*)$", re.IGNORECASE)


def _mode_from_label(label: str) -> str:
    label = label or ""
    if "心声" in label or "内心" in label:
        return "inner"
    if "画外" in label or "旁白" in label:
        return "voiceover"
    return "on_screen"


def _mode_and_emotion(label: str) -> Tuple[str, str]:
    """台词标注拆解：「心声，压抑」「画外音」「（颤抖）」→ (mode, emotion)。

    标注里含心声/画外音/旁白的段决定发声方式，其余段是情绪（Seedance 编译用）。"""
    label = (label or "").strip()
    if not label:
        return "on_screen", ""
    mode = "on_screen"
    emotion_parts: List[str] = []
    for part in re.split(r"[，,、]", label):
        part = part.strip()
        if not part:
            continue
        if "心声" in part or "内心" in part:
            mode = "inner"
        elif "画外" in part or "旁白" in part:
            mode = "voiceover"
        else:
            emotion_parts.append(part)
    return mode, "，".join(emotion_parts)


def parse_storyboard_card(raw: str, ep: int, name_by_code: Dict[str, str]) -> Tuple[Dict[str, Any], List[str]]:
    """解析 LLM 双轨输出（中文分镜卡 + [EN] 槽位）为真源 JSON。

    返回 (storyboard_data, issues)。issues 为 ["WARN: ..." / "ERROR: ..."] 字符串列表，
    由调用方决定呈现方式（不自动重试，门禁哲学）。
    """
    issues: List[str] = []
    style_en = ""
    seg_hits = list(_SEG_HEAD_RE.finditer(raw or ""))
    if not seg_hits:
        return {}, ["ERROR: 输出里没有「## 段 N · Xs」段头，无法解析分镜卡"]

    # [EN] style 全局槽：首个段头之前或任意位置的 style 槽都收
    style_m = re.search(r"^\[EN\]\s*style\s*[:：]\s*(.+)$", raw, re.MULTILINE | re.IGNORECASE)
    if style_m:
        style_en = style_m.group(1).strip()

    segments: List[Dict[str, Any]] = []
    for i, hit in enumerate(seg_hits):
        seg_id = int(hit.group(1))
        duration = int(hit.group(2))
        body = raw[hit.end(): seg_hits[i + 1].start() if i + 1 < len(seg_hits) else len(raw)]
        lines = body.splitlines()

        seg: Dict[str, Any] = {
            "segment_id": seg_id,
            "duration_sec": duration,
            "summary_cn": "",
            "summary_en": "",
            "subjects": [],
            "shots": [],
            "soundscape_cn": "",
            "soundscape_en": "",
            "music_cn": "",
            "music_en": "",
            "compile_issues": [],
            "prompt_override": None,
            "seedance_override": None,
        }

        cur_shot: Optional[Dict[str, Any]] = None
        en_mode: Optional[str] = None  # None | ("summary"|"soundscape"|"music"|"shot N")

        for ln in lines:
            s = ln.strip()
            if not s:
                en_mode = None if en_mode and en_mode != "shot" else en_mode
                continue
            # LLM 常给结构行加 markdown 加粗（**【镜 1】**）：剥掉再匹配，内容一并去噪
            if "*" in s:
                s = s.replace("*", "").strip()
                if not s:
                    continue

            en_m = _EN_SLOT_RE.match(s)
            if en_m:
                slot = re.sub(r"\s*\d+\s*$", "", en_m.group(1).lower())  # "shot 1" 归一成 "shot"
                shot_no = int(en_m.group(2)) if en_m.group(2) else None
                val = en_m.group(3).strip()
                if slot == "style":
                    en_mode = None
                    continue
                if slot == "shot":
                    en_mode = f"shot {shot_no}"
                    shot = next((x for x in seg["shots"] if x["no"] == shot_no), None)
                    if shot is not None:
                        shot["action_en"] = val
                else:
                    en_mode = slot
                    key = {"summary": "summary_en", "soundscape": "soundscape_en", "music": "music_en"}[slot]
                    seg[key] = val
                continue

            if en_mode == "summary":
                seg["summary_en"] = (seg["summary_en"] + " " + s).strip()
                continue
            if en_mode == "soundscape":
                seg["soundscape_en"] = (seg["soundscape_en"] + " " + s).strip()
                continue
            if en_mode == "music":
                seg["music_en"] = (seg["music_en"] + " " + s).strip()
                continue
            if en_mode and en_mode.startswith("shot "):
                no = int(en_mode.split()[1])
                shot = next((x for x in seg["shots"] if x["no"] == no), None)
                if shot is not None:
                    shot["action_en"] = (shot.get("action_en", "") + " " + s).strip()
                continue
            en_mode = None

            m = _SUMMARY_RE.match(s)
            if m:
                seg["summary_cn"] = m.group(1).strip()
                continue
            m = _SOUND_RE.match(s)
            if m:
                seg["soundscape_cn"] = m.group(1).strip()
                continue
            m = _MUSIC_RE.match(s)
            if m:
                seg["music_cn"] = m.group(1).strip()
                continue

            # 主体槽位行（【主体】Image 1 = CHR-001（叶飞）；...）
            if "Image" in s and "=" in s:
                for it in _SUBJ_ITEM_RE.finditer(s):
                    slot_no = int(it.group(1))
                    code = it.group(2).strip().upper()
                    disp = it.group(3).strip() or name_by_code.get(code, code)
                    seg["subjects"].append({"slot": slot_no, "code": code, "name": disp})
                continue

            m = _SHOT_HEAD_RE.match(s)
            if m:
                cur_shot = {
                    "no": int(m.group(1)),
                    "size": m.group(2).strip() or "中景",
                    "move": m.group(3).strip() or "固定机位",
                    "dur_sec": float(m.group(4)),
                    "action_cn": "",
                    "action_en": "",
                    "dialogue": [],
                }
                seg["shots"].append(cur_shot)
                continue

            m = _ACTION_RE.match(s)
            if m and cur_shot is not None:
                cur_shot["action_cn"] = (cur_shot["action_cn"] + " " + m.group(1).strip()).strip()
                continue

            m = _DIALOGUE_RE.match(s)
            if m:
                speaker = m.group(1).strip()
                mode, emotion = _mode_and_emotion(m.group(2))
                line_text = m.group(3).strip()
                target = cur_shot if cur_shot is not None else (seg["shots"][0] if seg["shots"] else None)
                if target is None:
                    target = {"no": 1, "size": "中景", "move": "固定机位", "dur_sec": 4.0,
                              "action_cn": "", "action_en": "", "dialogue": []}
                    seg["shots"].append(target)
                    cur_shot = target
                target["dialogue"].append({
                    "speaker": speaker,
                    "speaker_code": None,  # 编译期按名字归到主体
                    "mode": mode,
                    "emotion": emotion,
                    "line": line_text,
                })
                continue

        # ---- 段级校验 ----
        if not seg["shots"]:
            issues.append(f"ERROR: 段 {seg_id} 没有【镜 N】镜头行")
        total = sum(float(x.get("dur_sec") or 0) for x in seg["shots"])
        if seg["shots"] and not (SEG_DURATION_RANGE[0] - 1 <= total <= SEG_DURATION_RANGE[1] + 1):
            issues.append(f"WARN: 段 {seg_id} 镜头时长合计 {total:g}s 超出 {SEG_DURATION_RANGE[0]}~{SEG_DURATION_RANGE[1]}s 建议区间")
        if not seg["subjects"]:
            issues.append(f"WARN: 段 {seg_id} 没有【主体】槽位行，参考图绑定将为空")
        for sh in seg["shots"]:
            if not sh.get("action_en"):
                issues.append(f"WARN: 段 {seg_id} 镜 {sh['no']} 缺 [EN] shot 行，将用中文卡直译兜底")
        if seg["duration_sec"] and not (SEG_DURATION_RANGE[0] <= seg["duration_sec"] <= SEG_DURATION_RANGE[1]):
            issues.append(f"WARN: 段 {seg_id} 标头时长 {seg['duration_sec']}s 超出 {SEG_DURATION_RANGE[0]}~{SEG_DURATION_RANGE[1]}s")

        segments.append(seg)

    data = {"version": STORYBOARD_VERSION, "ep": ep, "style_en": style_en, "segments": segments}
    return data, issues


def resolve_speaker_codes(data: Dict[str, Any], project_dir: str) -> None:
    """把台词 speaker 名字归到段内主体（先段内名，再全资产名），就地写 speaker_code。

    说话人不在段内主体但能在资产库按名找到角色时，自动补进该段主体（新槽位）——
    兜底拆解的剧本台词常有段外语（如张超在段 2 开口但主体槽只建了主角+场景），
    不补槽就得把台词挂到错误主体上发声。"""
    entry_map = asset_entry_map(project_dir)
    name_map = {a.get("name", ""): code for code, a in entry_map.items()}
    for seg in data.get("segments", []):
        subject_codes = {s.get("code") for s in seg.get("subjects", [])}
        subject_names = {s.get("name", ""): s["code"] for s in seg.get("subjects", [])}
        for sh in seg.get("shots", []):
            for d in sh.get("dialogue", []):
                speaker = d.get("speaker", "")
                code = subject_names.get(speaker) or name_map.get(speaker)
                if code and code not in subject_codes:
                    # 角色自动补槽：只补 character（场景不会说话）
                    kind = _asset_kind(code, entry_map.get(code))
                    if kind == "character":
                        seg["subjects"].append({
                            "slot": len(seg["subjects"]) + 1,
                            "code": code,
                            "name": speaker,
                        })
                        subject_codes.add(code)
                        subject_names[speaker] = code
                d["speaker_code"] = code


# ---------------------------------------------------------------- H3 英文六段编译

_KIND_ROLE_EN = {"scene": "the location", "prop": "the prop", "group": "the appearance", "character": "the appearance"}


def _letter(idx: int) -> str:
    return chr(65 + (idx % 26))


def _fallback_action_en(sh: Dict[str, Any], subject_slot: int) -> str:
    size = SIZE_EN.get((sh.get("size") or "").strip(), "a medium shot")
    move = MOVE_EN.get((sh.get("move") or "").strip(), "the camera holds a steady frame")
    return f"The camera frames <Subject {subject_slot}> in {size}; {move} as the staged action unfolds."


def _dialogue_en_lines(seg: Dict[str, Any], sh: Dict[str, Any], code_to_subject: Dict[str, int],
                       code_to_sx: Dict[str, str], issues: List[str]) -> List[str]:
    out: List[str] = []
    for d in sh.get("dialogue", []):
        code = d.get("speaker_code")
        if not code or code not in code_to_subject:
            issues.append(f"WARN: 台词说话人「{d.get('speaker', '')}」未归到本段主体，挂到首个角色主体")
            code = next((c for c, s in code_to_subject.items() if s.get("_kind") == "character"), None) \
                or next(iter(code_to_subject), None)
            if not code:
                continue
        slot = code_to_subject[code]["slot"]
        sx = code_to_sx.get(code)
        if not sx:
            sx = f"S{len(code_to_sx) + 1}"
            code_to_sx[code] = sx
        line = d.get("line", "").strip().replace("<", "〈").replace(">", "〉")
        mode = d.get("mode", "on_screen")
        if mode == "inner":
            out.append(f"<Subject {slot}> ({sx}) says in an off-screen voiceover as an inner monologue: "
                       f"<d>[Chinese] {line}</d> while their lips remain completely closed, no mouth movement.")
        elif mode == "voiceover":
            out.append(f"<Subject {slot}> ({sx}) says in an off-screen voiceover: "
                       f"<d>[Chinese] {line}</d> while their lips remain completely closed.")
        else:
            out.append(f"<Subject {slot}> ({sx}) says: <d>[Chinese] {line}</d>")
    return out


def compile_h3_segment(seg: Dict[str, Any], anchors: Dict[str, Dict[str, str]],
                       style_line: str, asset_map: Dict[str, Dict[str, Any]],
                       fallback_style: str = "",
                       project_dir: Optional[str] = None) -> Tuple[str, List[str]]:
    """把一段真源编译成 H3 英文六段正文（六段顺序不可调换，模板句式对齐 build_h3 产物）。"""
    issues: List[str] = []
    seg_id = seg.get("segment_id", 1)
    subjects = seg.get("subjects", [])
    if not subjects:
        issues.append(f"ERROR: 段 {seg_id} 无主体槽位，跳过编译")
        return "", issues
    if len(subjects) > IMAGES_LIMIT:
        issues.append(f"WARN: 段 {seg_id} 主体数 {len(subjects)} 超过 {IMAGES_LIMIT}，截断")
        subjects = subjects[:IMAGES_LIMIT]

    # 主体归档：slot / 锚点 / 类型
    subj_infos: List[Dict[str, Any]] = []
    for idx, s in enumerate(subjects):
        code = s.get("code", "")
        kind = _asset_kind(code, asset_map.get(code))
        entry = asset_map.get(code) or {}
        entry_name = entry.get("name", "")
        name = s.get("name") or entry_name or code
        info = {"slot": s.get("slot", idx + 1), "code": code, "name": name, "kind": kind,
                "letter": _letter(idx), "_kind": kind}
        # 锚点按资产库正式名优先（卡片【主体】里可能写简称），再退卡片名/代码
        anchor_names = [entry_name, name, code]
        if kind == "character":
            info["lock"] = next((anchors.get(n, {}).get("lock") for n in anchor_names if anchors.get(n, {}).get("lock")), "")
            if not info["lock"]:
                issues.append(f"WARN: 段 {seg_id} 角色 {code}({name}) 缺英文外观锁，用占位句（先按 asset-prompts.md 补锁）")
        elif kind == "scene":
            info["space"] = next((anchors.get(n, {}).get("space") for n in anchor_names if anchors.get(n, {}).get("space")), "")
            if not info["space"]:
                issues.append(f"WARN: 段 {seg_id} 场景 {code}({name}) 缺英文空间句，用通用句兜底")
        elif kind == "prop":
            info["shape"] = next((anchors.get(n, {}).get("shape") for n in anchor_names if anchors.get(n, {}).get("shape")), "")
            if not info["shape"]:
                issues.append(f"WARN: 段 {seg_id} 道具 {code}({name}) 缺英文形制句，用通用句兜底")
        subj_infos.append(info)

    L = []
    # [subject_definitions]
    L.append("[subject_definitions]")
    L.append("; ".join(f"Image {x['slot']} = {x['code']} ({x['letter']})" for x in subj_infos) + ".")
    for x in subj_infos:
        if x["kind"] == "character":
            body = x.get("lock") or f"{x['name']}: appearance locked by Image {x['slot']}; detailed English appearance lock pending."
            L.append(f"<Subject {x['slot']}> is {x['letter']}, {body}")
        elif x["kind"] == "scene":
            space = x.get("space") or "an open cinematic space with balanced lighting and solid architecture"
            L.append(f"<Subject {x['slot']}> is {x['letter']}, The location: {space}")
        else:
            shape = x.get("shape") or "a distinct prop with fixed form and material"
            L.append(f"<Subject {x['slot']}> is {x['letter']}, The prop: {shape}")
    role_map = {"character": "the appearance", "scene": "the location", "prop": "the prop", "group": "the appearance"}
    L.append("Role: " + "; ".join(
        f"Image {x['slot']} locks {role_map[x['kind']]} of <Subject {x['slot']}>" for x in subj_infos) + ".")

    # [summary]
    summary_en = sanitize_moderation_text(
        (seg.get("summary_en") or seg.get("summary_cn") or "").strip(), issues, seg_id, label="审核降敏(EN)",
        project_dir=project_dir)
    L.append("")
    L.append("[summary]")
    L.append(f"[reference generation] {summary_en or 'the staged action of this segment.'}")

    # [retention_analysis]（场景一律 partially，其余 fully——与既有金样一致）
    L.append("")
    L.append("[retention_analysis]")
    for x in subj_infos:
        keep = "partially_preserved" if x["kind"] == "scene" else "fully_preserved"
        L.append(f"<Subject {x['slot']}>: {keep}")

    # [detailed_description]
    L.append("")
    L.append("[detailed_description]")
    style = (style_line or fallback_style or "").strip()
    if style:
        L.append(style)
    scene_subj = next((x for x in subj_infos if x["kind"] == "scene"), None)
    if scene_subj:
        L.append(f"Staged in <Subject {scene_subj['slot']}>.")

    code_to_subject = {x["code"]: x for x in subj_infos if x.get("code")}
    code_to_sx: Dict[str, str] = {}
    t_cursor = 0.0
    shots = seg.get("shots", [])
    for i, sh in enumerate(shots):
        action_en = sanitize_moderation_text((sh.get("action_en") or "").strip(), issues, seg_id, project_dir=project_dir)
        action_en = _normalize_subject_refs(action_en, subj_infos, asset_map, issues, seg_id, style="h3")
        if not action_en:
            action_en = _fallback_action_en(sh, subj_infos[0]["slot"])
        # 防御：LLM 自带时间码前缀时剥掉，切点由代码统一生成
        action_en = re.sub(r"^At\s+\d+:\d+(?:\.\d+)?\s*,\s*(?:the\s+[\w-]+\s+cuts?\s+to\s+)?", "", action_en, flags=re.I).strip()
        if i == 0:
            L.append(f"[Shot {sh.get('no', i + 1)}] {action_en}")
        else:
            t = t_cursor
            L.append(f"[Shot {sh.get('no', i + 1)}] At 00:{int(t):02d}.{int(round((t - int(t)) * 1000)):03d}, "
                     f"the camera cuts to {action_en}")
        L.extend(_dialogue_en_lines(seg, sh, code_to_subject, code_to_sx, issues))
        try:
            t_cursor += float(sh.get("dur_sec") or 0)
        except (TypeError, ValueError):
            pass

    # [overall_soundscape] / [non_diegetic_music]
    L.append("")
    L.append("[overall_soundscape]")
    L.append(sanitize_moderation_text(
        (seg.get("soundscape_en") or seg.get("soundscape_cn") or "ambient room tone with subtle action foley").strip(),
        issues, seg_id, label="审核降敏(EN)", project_dir=project_dir))
    L.append("")
    L.append("[non_diegetic_music]")
    L.append(sanitize_moderation_text(
        (seg.get("music_en") or seg.get("music_cn") or "a restrained underscore building to the beat of the reveal").strip(),
        issues, seg_id, label="审核降敏(EN)", project_dir=project_dir))

    return "\n".join(L), issues


# ---- 审核降敏（内容安全改编层）------------------------------------------------
# 平台（即梦/Seedance 等）对提示词与台词有内容审核，血腥/暴力直写是最常见卡点。
# 社区通行做法（Morphic 修复指南、敏感词替换工具）：氛围词替代结果词——
# 「血泊」→「尘埃」、「鲜血」→「深色痕迹」。降敏只作用于**编译产物**（动作/声音/配乐行），
# 真源分镜卡保留创作原意；台词不做自动改写（剧情语义敏感，由用户在分镜卡自决）。
# 合规边界：本表用于正常创作题材的审核卡点氛围化，不得用于生成违规内容。
_MODERATION_REPLACEMENTS_CN = [
    ("血泊", "尘埃"),
    ("鲜血", "深色痕迹"),
    ("血口", "伤痕"),
    ("血水", "泥水"),
    ("满脸是血", "满脸尘污"),
    ("刺穿血肉", "利刃入体"),
    ("血肉模糊", "伤痕累累"),
    ("染血", "带暗色痕迹"),
    ("血仇", "深仇"),
    ("血迹", "暗红痕迹"),
    ("血痕", "暗红痕迹"),
    ("尸体", "倒地不起的身影"),
    ("残肢", "散落的碎片"),
    ("砍杀", "劈斩"),
    ("斩杀", "连斩"),
    ("杀戮", "激斗"),
    ("击碎内脏", "重拳沉劲贯入"),
    ("打断骨头", "骨骼受力脆响"),
    ("割喉", "利刃逼近咽喉寸许"),
]
_MODERATION_REPLACEMENTS_EN = [
    (r"\bbl[o|0]{2}dy\b", "streaked with dark-red traces"),
    (r"\bbl[o|0]{2}d\b", "dark-red traces"),
    (r"\bcorpse(s)?\b", "fallen figures"),
    (r"\bgore\b", "gritty wear"),
]


def sanitize_moderation_text(text: str, issues: List[str], seg_id: int, label: str = "审核降敏", project_dir: Optional[str] = None) -> str:
    """对编译产物正文做确定性降敏替换；每次替换记入 issues 供前端可见。支持注册中心动态词典。"""
    if not text:
        return text
    replaced: List[str] = []

    try:
        from server.core.prompt_registry import prompt_registry
        cn_reps = prompt_registry.get_moderation_replacements_cn(project_dir) or _MODERATION_REPLACEMENTS_CN
        en_reps = prompt_registry.get_moderation_replacements_en(project_dir) or _MODERATION_REPLACEMENTS_EN
    except Exception:
        cn_reps = _MODERATION_REPLACEMENTS_CN
        en_reps = _MODERATION_REPLACEMENTS_EN

    for pat, rep in en_reps:
        def _sub_en(match: re.Match, rep: str = rep) -> str:
            replaced.append(f"{match.group(0)}→{rep}")
            return rep
        text = re.sub(pat, _sub_en, text, flags=re.IGNORECASE)
    for word, rep in cn_reps:
        if word in text:
            text = text.replace(word, rep)
            replaced.append(f"{word}→{rep}")
    if replaced:
        # 去重保序，最多记 4 条到 issues
        seen: List[str] = []
        for r in replaced:
            if r not in seen:
                seen.append(r)
        issues.append(f"WARN: {label}替换 ×{len(replaced)}（{'、'.join(seen[:4])}{'…' if len(seen) > 4 else ''}）")
    return text


# Seedance 2.0 官方约束三行（逐字对齐 scripts/build_seedance.py 的 _SEEDANCE20_CONSTRAINTS；
# 那边改了这边要同步——「无字幕/禁止同形象/形象一致」是官方推荐负向约束）
_SEEDANCE20_CONSTRAINTS = [
    "1. 全程无字幕、无文字叠加、无水印",
    "2. 禁止出现外形、着装、配饰完全一致的人物",
    "3. 人物与 @图片N 形象保持一致，不得变形",
]

_DREAMINA_CONSTRAINTS = [
    "【纯净画面与最高优先级负向】：全程绝对禁止出现任何文字、字幕、旁白字幕、技能特效文字、水印、LOGO、UI界面、边框与字符残留，画面必须绝对纯净",
    "【动态一致性约束】：角色服装武器前后镜头严格一致，禁止中途变换武器，禁止瞬移动作突变",
    "【受力与动作反馈】：打击瞬间突出物理形变与地面碎石飞溅，禁止光效替代发力，攻击动作必须具备身体重心转移",
]


def sanitize_style_collision(
    text: str,
    project_dir: Optional[str] = None,
    issues: Optional[List[str]] = None,
    seg_id: int = 1,
) -> str:
    """画风冲突防打架消解层 (Anti-Prompt-Fighting Sanitizer)。
    
    根据当前项目画风锁（03-画风锁.md）的影像基底与针对性禁项（槽 11），
    对分镜描述中越权出现的互斥画风词进行确定性清洗，杜绝底层视频生成模型在多重风格拉扯中崩溃：
    1. 2D 手绘 / 水墨二维基底：强制剔除分镜误写的 UE5/3D/次世代/光追/手办感/写实渲染 等；
    2. 3D CG 基底：强制剔除分镜误写的 宣纸留白/赛璐璐平涂/二次元平涂/手绘笔触 等；
    3. 命中当前画风卡槽 11 针对性禁项的词汇，予以静默清洗并记录诊断日志；
    4. 将'激烈打斗/展开对决'等模糊抽象词转换为具象物理动词。
    """
    if not text:
        return text

    style_base = ""
    forbidden = []
    if project_dir and os.path.isdir(project_dir):
        try:
            from server.core.style_lock import parse_lock
            parsed = parse_lock(project_dir)
            if parsed and parsed.get("slots"):
                style_base = parsed.get("base", "")
                forbidden_str = parsed["slots"].get(11, "")
                if forbidden_str:
                    for token in re.findall(r"禁\s*([^，；、\s]+)", forbidden_str):
                        forbidden.append(token.strip())
        except Exception:
            pass

    cleaned = text
    removed: List[str] = []

    # 规则 1：2D / 水墨互斥清洗
    if any(k in style_base for k in ("2D", "水墨", "厚涂", "赛璐璐")):
        pat_3d = r"(?:次世代\s*)?(?:UE5|Unreal(?:\s*Engine)?|PBR材质|3D(?:渲染|模型)?|光线追踪|精致手办感|写实渲染)"
        found = re.findall(pat_3d, cleaned, flags=re.IGNORECASE)
        if found:
            removed.extend(found)
            cleaned = re.sub(pat_3d, "", cleaned, flags=re.IGNORECASE)

    # 规则 2：3D CG 互斥清洗
    elif "3D" in style_base:
        pat_2d = r"(?:宣纸留白|赛璐璐平涂|二次元平涂|手绘笔触|水墨晕染)"
        found = re.findall(pat_2d, cleaned)
        if found:
            removed.extend(found)
            cleaned = re.sub(pat_2d, "", cleaned)

    # 规则 3：槽 11 禁项精准过滤
    for f_term in forbidden:
        if f_term and len(f_term) >= 2 and f_term in cleaned:
            cleaned = cleaned.replace(f_term, "")
            removed.append(f_term)

    # 规则 4：抽象打斗词转译
    abstract_combat = [
        ("两人打斗起来", "二人提刃交锋"),
        ("激烈交手", "兵刃连续对撞"),
        ("展开对决", "疾步冲刺交锋"),
        ("发起攻击", "挥刃突刺"),
        ("进行反击", "侧步格挡反斩"),
    ]
    for abst, conc in abstract_combat:
        if abst in cleaned:
            cleaned = cleaned.replace(abst, conc)
            removed.append(f"{abst}→{conc}")

    if removed and issues is not None:
        uniq = list(dict.fromkeys(removed))
        issues.append(f"WARN: [画风防打架消解] 段 {seg_id} 清洗互斥/抽象词：{'、'.join(uniq[:3])}")

    return re.sub(r"\s+", " ", cleaned).strip()


def check_dialogue_timing_limits(seg: Dict[str, Any], issues: List[str]) -> None:
    """音画与口型物理安全水位线静态巡检。
    
    依据行业标准对齐秒数与台词字数上限，防止口型与 TTS 溢出导致视频面部扭曲：
    2s <= 6字, 3s <= 9字, 4s <= 12字。
    """
    seg_id = seg.get("segment_id", 1)
    for sh in seg.get("shots", []):
        sh_no = sh.get("no", 1)
        dur = float(sh.get("dur_sec") or 3.0)
        if dur <= 2.2:
            limit = 6
        elif dur <= 3.3:
            limit = 9
        elif dur <= 4.4:
            limit = 12
        else:
            limit = int(dur * 3.2)

        for d in sh.get("dialogue", []):
            line = (d.get("line") or "").strip()
            mode = d.get("mode", "on_screen")
            if mode == "on_screen" and len(line) > limit:
                issues.append(
                    f"WARN: [口型时长溢出] 段 {seg_id} 镜 {sh_no} 时长 {dur}s 但对白达 {len(line)} 字 "
                    f"(建议上限 {limit} 字：{line[:8]}…)，AI 生成易出现口型不同步或尾音截断"
                )
# 兜底卡的声音/配乐缺省：通用但合理，用户可编辑分镜卡覆盖
_DEFAULT_SOUNDSCAPE = "环境音为主，脚步与衣料摩擦声，动作音效干脆"
_DEFAULT_MUSIC = "情绪化配乐随镜头节奏推进，重音卡在动作转折点"

# 画幅是提交参数，不是画面描述：正文只出现一行「格式」，且由 studio_config 确定性生成。
VALID_RATIOS = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9")
VALID_RESOLUTIONS = ("480p", "720p", "1080p", "4k")
_RATIO_COMPOSITION = {
    "16:9": "横构图", "21:9": "超宽横构图", "4:3": "横构图",
    "9:16": "竖构图", "3:4": "竖构图", "1:1": "方构图",
}
_VERTICAL_RATIOS = ("9:16", "3:4", "1:1")
_SEEDANCE_STYLE_FALLBACK = "风格化次世代游戏CG，低饱和，强明暗对比，35~85mm 低机位，浅景深。"


def ratio_composition(ratio: str) -> str:
    """比例 → 构图词（横/竖/方/超宽）；未知比例按横构图。"""
    return _RATIO_COMPOSITION.get(ratio, "横构图")


def resolve_project_format(project_dir: Optional[str] = None) -> Dict[str, str]:
    """项目画幅配置（studio_config.json → format）；非法值回落 16:9 / 720p。"""
    ratio, resolution = "16:9", "720p"
    if project_dir:
        try:
            cfg_path = os.path.join(project_dir, "studio_config.json")
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            fmt = cfg.get("format") if isinstance(cfg, dict) else None
            if isinstance(fmt, dict):
                candidate = str(fmt.get("ratio") or "").strip()
                if candidate in VALID_RATIOS:
                    ratio = candidate
                candidate = str(fmt.get("resolution") or "").strip()
                if candidate in VALID_RESOLUTIONS:
                    resolution = candidate
        except Exception:  # noqa: BLE001 — 读不动配置按默认画幅走，不阻断编译
            pass
    return {"ratio": ratio, "resolution": resolution}


def resolve_video_style_zh(project_dir: Optional[str] = None) -> str:
    """画风锁 → 中文视频画风句；锁未成立返回空串（调用方用兜底句）。"""
    if not project_dir:
        return ""
    try:
        from server.core.style_lock import parse_lock
        style, _err = parse_lock(project_dir)
        if style:
            return str(style.get("video_style_zh") or "").strip()
    except Exception:  # noqa: BLE001 — 锁读不动不阻断编译
        pass
    return ""


def _format_line(duration: int, fmt: Dict[str, str]) -> str:
    ratio = fmt.get("ratio", "16:9")
    resolution = fmt.get("resolution", "720p")
    return f"格式：{int(duration)} 秒｜{ratio} {ratio_composition(ratio)}｜{resolution}"


def _blocking_sentence(char_subjects: List[Dict[str, Any]], ratio: str) -> str:
    """站位随画幅走：横屏左右并置，竖屏前后错开——竖屏写左右并立会把人挤成一条线。"""
    if len(char_subjects) >= 2:
        first = char_subjects[0].get("name", "")
        second = char_subjects[1].get("name", "")
        if ratio in _VERTICAL_RATIOS:
            return f"{first}居画面前景偏左，{second}居后景偏右，前后错开半步"
        return f"{first}居画面左侧，{second}居画面右侧，相距两步相对而立"
    if char_subjects:
        name = char_subjects[0].get("name", "")
        if ratio in _VERTICAL_RATIOS:
            return f"{name}居画面中心，头顶留白一拳"
        return f"{name}居画面中心"
    return ""


def _strip_period(text: str) -> str:
    return text.strip().rstrip("。；")


_BLOCKING_WORDS_RE = re.compile(
    r"画面左|画面右|左侧|右侧|居左|居右|偏左|偏右|前景|后景|画面中心|中央")


def _has_explicit_blocking(seg: Dict[str, Any]) -> bool:
    """镜头正文已经写死站位时，不再追加全局站位句——两句方向相反会互相打架。"""
    for shot in seg.get("shots", []):
        text = "%s %s" % (shot.get("action_cn") or "", shot.get("action_en") or "")
        if _BLOCKING_WORDS_RE.search(text):
            return True
    return False


def compile_seedance_segment(seg: Dict[str, Any], asset_map: Dict[str, Any],
                             project_dir: Optional[str] = None,
                             style_zh: Optional[str] = None,
                             fmt: Optional[Dict[str, str]] = None) -> Tuple[str, List[str]]:
    """从中文卡直接编译 Seedance 2.0 中文协议正文（@图片N / 镜头N： / {} 台词 / <> 音效），
    取代旧的「英文本回适配」路径——协议标记中文、正文也中文。

    对齐 build_seedance 的 2.0 官方纪律：正文零时间码、场景主体显式绑定、
    声音 <> 配乐 （）齐备、尾部【约束】三行。
    段首固定两行：`格式`（时长/画幅/分辨率，来自项目配置）+ `画风`（来自画风锁，
    逐段复用一次）；画幅只此一处，镜头行不再写比例。
    动作/声音/配乐/场景行过审核降敏层（台词不动——剧情语义由用户在分镜卡自决）。"""
    seg_id = seg.get("segment_id", 1)
    issues: List[str] = []
    subjects = seg.get("subjects", [])
    duration = int(seg.get("duration_sec") or sum(
        float(sh.get("dur_sec") or 0) for sh in seg.get("shots", [])) or 0)
    fmt = fmt or resolve_project_format(project_dir)
    ratio = fmt.get("ratio", "16:9")
    if style_zh is None:
        style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK
    L: List[str] = []
    if subjects:
        L.append("### 参考图")
        for s in subjects:
            code = s.get("code", "")
            entry = asset_map.get(code) or {}
            name = s.get("name") or entry.get("name", code)
            controls = entry.get("controls") or ""
            L.append(f"@图片{s.get('slot')} = {name}（{controls}）" if controls else f"@图片{s.get('slot')} = {name}")
        L.append("")
        L.append("### 提示词")
    else:
        L.append("### 提示词")

    # 段首格式行 + 画风行：一段各一次，画风句跨段逐字复用（跨集漂移的唯一定位点）
    L.append(_format_line(duration, fmt))
    if str(style_zh).strip():
        L.append(f"画风：{_strip_period(str(style_zh))}。")

    # 场景主体显式绑定（参考图声明了不等于正文引用了——2.0 靠正文 @图片N 绑定形象/场景）
    scene = next(
        (s for s in subjects if _asset_kind(s.get("code", ""), asset_map.get(s.get("code", ""))) == "scene"),
        None,
    )
    summary = sanitize_style_collision(
        sanitize_moderation_text((seg.get("summary_cn") or "").strip(), issues, seg_id, project_dir=project_dir),
        project_dir=project_dir, issues=issues, seg_id=seg_id,
    )
    scene_text = ""
    if scene and scene.get("code"):
        entry = asset_map.get(scene["code"]) or {}
        scene_name = scene.get("name") or entry.get("name", scene["code"])
        scene_text = f"{scene_name}（@图片{scene.get('slot')}）" + (f"，{summary}" if summary else "")
    elif summary:
        scene_text = summary

    # 人物站位规范（Blocking：防双人同框重叠、面朝穿帮；方向随画幅变）
    char_subjects = [s for s in subjects if _asset_kind(s.get("code", ""), asset_map.get(s.get("code", ""))) == "character"]
    blocking = "" if _has_explicit_blocking(seg) else _blocking_sentence(char_subjects, ratio)
    scene_text = _strip_period(scene_text)
    if scene_text and blocking:
        L.append(f"场景与站位：{scene_text}；{blocking}。")
    elif scene_text:
        L.append(f"场景：{scene_text}。")
    elif blocking:
        L.append(f"站位：{blocking}。")

    for i, sh in enumerate(seg.get("shots", [])):
        raw_action = sanitize_moderation_text((sh.get("action_cn") or "").strip(), issues, seg_id, project_dir=project_dir)
        action = sanitize_style_collision(raw_action, project_dir=project_dir, issues=issues, seg_id=seg_id)
        action = _normalize_subject_refs(action, subjects, asset_map, issues, seg_id, style="seedance")
        # 行内绑定：引用贴着主体名走（「张超（@图片2）逼近叶飞（@图片1）」），
        # 不堆句尾——堆尾模型分不清哪张图对准谁。场景由段级「场景：」行承担。
        shot_codes = _shot_codes(sh, subjects, asset_map)
        action = _inline_subject_refs(action, subjects, shot_codes, asset_map)
        L.append(f"镜头{sh.get('no', i + 1)}：{action}".rstrip("："))
        for d in sh.get("dialogue", []):
            line = (d.get("line") or "").strip()
            speaker = d.get("speaker", "")
            mode = d.get("mode", "on_screen")
            emotion = (d.get("emotion") or "").strip()
            slot = next((x.get("slot") for x in subjects if x.get("code") == d.get("speaker_code")), None)
            ref = f"（@图片{slot}）" if slot else ""
            emotion_tag = f"（{emotion}）" if emotion else ""
            if mode == "inner":
                L.append(f"{speaker}{ref}心声，口型不动{emotion_tag}：{{{line}}}")
            elif mode == "voiceover":
                L.append(f"{speaker}{ref}画外音{emotion_tag}：{{{line}}}")
            else:
                L.append(f"{speaker}{ref}{emotion_tag}：{{{line}}}")

    # 口型字数与时长安全检测
    check_dialogue_timing_limits(seg, issues)
    soundscape = sanitize_moderation_text((seg.get("soundscape_cn") or "").strip() or _DEFAULT_SOUNDSCAPE, issues, seg_id, project_dir=project_dir)
    music = sanitize_moderation_text((seg.get("music_cn") or "").strip() or _DEFAULT_MUSIC, issues, seg_id, project_dir=project_dir)
    L.append(f"<{soundscape}>")
    L.append(f"（{music}）")
    L.append("")
    L.append("【约束】")
    try:
        from server.core.prompt_registry import prompt_registry
        constraints = prompt_registry.get_seedance_constraints(project_dir)
    except Exception:
        constraints = _SEEDANCE20_CONSTRAINTS
    L.extend(constraints or _SEEDANCE20_CONSTRAINTS)
    return "\n".join(L), issues


def compile_dreamina_segment(
    seg: Dict[str, Any],
    asset_map: Dict[str, Any],
    project_dir: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """将中文分镜卡编译为即梦 Dreamina / 国漫漫剧高燃视频生成标准提示词。
    
    1. 首行输出画风中枢的画风定位（从画风锁解析，杜绝分镜乱编画风打架）；
    2. 提取并输出空间锚点（左右站位、相对距离、高低差）；
    3. 纯物理动作链速写（具象动词 + 打击点定位 + 环境物理反馈）；
    4. 纯净无字符负向硬约束。
    """
    seg_id = seg.get("segment_id", 1)
    issues: List[str] = []
    L: List[str] = []

    # 1. 画风定位行（严格来自画风中枢）
    style_label = ""
    if project_dir and os.path.isdir(project_dir):
        try:
            from server.core.style_lock import parse_lock
            parsed, _err = parse_lock(project_dir)
            if parsed and parsed.get("slots"):
                core_style = parsed.get("asset_core_zh") or parsed.get("name", "国风CG")
                palette = parsed["slots"].get(4, "冷峻低饱和")
                lighting = parsed["slots"].get(3, "强明暗对比")
                style_label = f"画风定位：{core_style}，色彩色调：{palette}，光影：{lighting}"
        except Exception:
            pass
    if not style_label:
        style_label = "画风定位：电影级国漫半写实CG，冷青墨黑主调，硬朗轮廓光与体积光穿透"
    L.append(style_label)
    L.append("")

    # 2. 空间锚点与场景
    subjects = seg.get("subjects", [])
    char_subjects = [s for s in subjects if _asset_kind(s.get("code", ""), asset_map.get(s.get("code", ""))) == "character"]
    if len(char_subjects) >= 2:
        name_1 = char_subjects[0].get("name", "")
        name_2 = char_subjects[1].get("name", "")
        L.append(f"空间锚点：{name_1}居画面左侧，{name_2}居画面右侧，相距两步相对而立")
    elif len(char_subjects) == 1:
        name_1 = char_subjects[0].get("name", "")
        L.append(f"空间锚点：{name_1}居画面中心，主体轮廓清晰")

    summary = sanitize_style_collision(
        sanitize_moderation_text((seg.get("summary_cn") or "").strip(), issues, seg_id, project_dir=project_dir),
        project_dir=project_dir, issues=issues, seg_id=seg_id,
    )
    if summary:
        L.append(f"情境：{summary}")
    L.append("")

    # 3. 动作链与分镜描述
    L.append("【分镜动作流】")
    for i, sh in enumerate(seg.get("shots", [])):
        dur = float(sh.get("dur_sec") or 3.0)
        size = sh.get("size", "中景")
        move = sh.get("move", "跟拍")
        action = sanitize_style_collision(
            sanitize_moderation_text((sh.get("action_cn") or "").strip(), issues, seg_id, project_dir=project_dir),
            project_dir=project_dir, issues=issues, seg_id=seg_id,
        )
        L.append(f"【{dur:g}秒】【{size}，{move}】：{action}；环境反馈：地面微裂碎石向后飞散；无任何文字。")

    # 口型字数与时长安全检测
    check_dialogue_timing_limits(seg, issues)

    L.append("")
    # 4. 音效与配乐
    soundscape = (seg.get("soundscape_cn") or "").strip() or _DEFAULT_SOUNDSCAPE
    music = (seg.get("music_cn") or "").strip() or _DEFAULT_MUSIC
    L.append(f"音效：{soundscape}；配乐：{music}")
    L.append("")

    # 5. 纯净画面负向约束
    L.append("【负向与合规约束】")
    L.extend(_DREAMINA_CONSTRAINTS)

    return "\n".join(L), issues


def _normalize_subject_refs(text: str, subj_infos: List[Dict[str, Any]], asset_map: Dict[str, Any],
                            issues: List[str], seg_id: int, style: str = "seedance") -> str:
    """把 LLM 自作主张写进动作文本的 <CHR-001> 类标记规范成协议引用。

    Seedance 正文 → 名字（@图片N）；H3 正文 → <Subject N>。
    引用了主体槽之外的资产时记 WARN 提示在分镜卡补挂参考图。"""
    if not text or "<" not in text:
        return text

    def repl(m: re.Match) -> str:
        code = m.group(1).upper()
        info = next((x for x in subj_infos if x.get("code") == code), None)
        entry = asset_map.get(code) or {}
        name = (info or {}).get("name") or entry.get("name", code)
        if info:
            if style == "h3":
                return f"<Subject {info['slot']}>"
            return f"{name}（@图片{info['slot']}）"
        issues.append(f"WARN: 段 {seg_id} 正文引用了未绑定的资产 {code}（{name}），请在分镜卡主体槽补挂参考图")
        if style == "h3":
            return name
        return name

    return re.sub(r"<([A-Za-z]{2,4}-\d{2,4})>", repl, text)


def _shot_codes(sh: Dict[str, Any], subjects: List[Dict[str, Any]], asset_map: Optional[Dict[str, Any]] = None) -> List[str]:
    """本镜绑定的资产码（按出现主体锚定——官方一致性公式：角色@图片N + 动作）：
    ① 台词说话人；② 动作文本里的显式 Image N 引用；③ 动作文本里出现主体名（卡片名或资产名，
    如「张超带着两个小弟逼近叶飞」→ 张超/叶飞都锚定；"两个小弟"这类描述性指代匹配不到名字，
    由同镜说话人槽位覆盖）。"""
    codes: List[str] = []
    for d in sh.get("dialogue", []):
        if d.get("speaker_code"):
            codes.append(d["speaker_code"])
    action = (sh.get("action_cn") or "") + " " + (sh.get("action_en") or "")
    for m in re.finditer(r"Image\s*(\d+)", action, re.I):
        slot = int(m.group(1))
        s = next((x for x in subjects if x.get("slot") == slot), None)
        if s and s.get("code"):
            codes.append(s["code"])
    for s in subjects:
        code = s.get("code", "")
        if not code or code in codes:
            continue
        entry = (asset_map or {}).get(code) or {}
        names = {s.get("name", ""), entry.get("name", "")}
        if any(n and n in action for n in names):
            codes.append(code)
    return list(dict.fromkeys(codes))


def _inline_subject_refs(action: str, subjects: List[Dict[str, Any]],
                         codes: List[str], asset_map: Optional[Dict[str, Any]] = None) -> str:
    """把本镜绑定主体的（@图片N）插到动作文本中**名字首次出现处**（引用贴着主体，模型才分得清）。

    名字没出现在文本里的绑定主体不插——说话人由台词行自己的（@图片N）承担，
    场景由段级「场景：」行承担。显式「Image N」字样转写为 @图片N。
    同名冲突（「张超同伴」含「张超」）按先长后短 + 位置贪心避让处理。"""
    if not action:
        return action
    # 显式 Image N → @图片N（协议转写）
    action = re.sub(r"\bImage\s*(\d+)\b", r"@图片\1", action, flags=re.IGNORECASE)
    # 候选：本镜绑定主体的名字（卡片名 + 资产名去重），按名字长度降序（长名优先占位）
    cands: List[Tuple[str, int]] = []
    seen_names = set()
    for x in subjects:
        if x.get("code") not in codes:
            continue
        entry = (asset_map or {}).get(x.get("code", "")) or {}
        for name in {x.get("name", ""), entry.get("name", "")}:
            if name and name in action and name not in seen_names:
                cands.append((name, x.get("slot", 0)))
                seen_names.add(name)
    cands.sort(key=lambda t: (-len(t[0]), t[1]))
    # 贪心占位：每个名字取第一个不与已占区间重叠的出现位置
    picks: List[Tuple[int, int, int]] = []
    taken: List[Tuple[int, int]] = []
    for name, slot in cands:
        start = 0
        while True:
            idx = action.find(name, start)
            if idx == -1:
                break
            end = idx + len(name)
            if all(end <= a or idx >= b for a, b in taken):
                picks.append((idx, end, slot))
                taken.append((idx, end))
                break
            start = idx + 1
    # 按位置重建文本，在名字后插入（@图片N）
    picks.sort()
    out: List[str] = []
    last = 0
    for idx, end, slot in picks:
        out.append(action[last:end])
        out.append(f"（@图片{slot}）")
        last = end
    out.append(action[last:])
    return "".join(out)


# ---------------------------------------------------------------- 集级装配与段块替换

def compile_episode_text(data: Dict[str, Any], project_dir: str) -> Tuple[str, List[str]]:  # project_dir 已在参数中
    """整集编译：返回 (H3 协议全文, issues)。格式与既有 prompts/ep-NNN.md 一致（段头 + 六段）。"""
    asset_map = asset_entry_map(project_dir)
    anchors = read_anchor_sections(project_dir)
    style = resolve_style_sentence(data, project_dir)
    issues: List[str] = []
    out: List[str] = [f"第 {data.get('ep', 1)} 集 · H3 镜头提示词（Studio 中文分镜卡编译产物）", ""]
    for seg in data.get("segments", []):
        body, seg_issues = compile_h3_segment(seg, anchors, style, asset_map, project_dir=project_dir)
        issues.extend(seg_issues)
        if not body:
            continue
        out.append(f"## 段 {seg.get('segment_id')} · {int(seg.get('duration_sec') or 0)}s")
        out.append("")
        out.append(body)
        out.append("")
    return "\n".join(out).rstrip() + "\n", issues


def compile_episode_seedance(data: Dict[str, Any], project_dir: str) -> str:  # project_dir 已在参数中
    """整集 Seedance 2.0 中文协议全文（段头 + 参考图 + 提示词）。"""
    asset_map = asset_entry_map(project_dir)
    style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK
    fmt = resolve_project_format(project_dir)
    out: List[str] = [f"第 {data.get('ep', 1)} 集 · Seedance 2.0 提示词（Studio 中文分镜卡编译产物）", ""]
    for seg in data.get("segments", []):
        out.append(f"## 段 {seg.get('segment_id')} · {int(seg.get('duration_sec') or 0)}s")
        out.append("")
        out.append(compile_seedance_segment(
            seg, asset_map, project_dir, style_zh=style_zh, fmt=fmt)[0])
        out.append("")
        out.append("---")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def compile_episode_dreamina(data: Dict[str, Any], project_dir: str) -> str:
    """整集即梦 Dreamina / 国漫漫剧高燃打斗提示词全文（画风中枢统领 + 纯净画面）。"""
    asset_map = asset_entry_map(project_dir)
    out: List[str] = [f"第 {data.get('ep', 1)} 集 · 即梦 Dreamina 漫剧提示词（Studio 分镜真源确定性编译产物）", ""]
    for seg in data.get("segments", []):
        out.append(f"## 段 {seg.get('segment_id')} · {int(seg.get('duration_sec') or 0)}s")
        out.append("")
        out.append(compile_dreamina_segment(seg, asset_map, project_dir)[0])
        out.append("")
        out.append("---")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def compile_segment_text(data: Dict[str, Any], seg_id: int, project_dir: str) -> Tuple[str, str, List[str]]:  # project_dir 已在参数中
    """单段编译（卡片编辑保存后重编译用）。返回 (h3_body, seedance_body, issues)。"""
    seg = next((s for s in data.get("segments", []) if s.get("segment_id") == seg_id), None)
    if seg is None:
        return "", "", [f"ERROR: 真源里没有段 {seg_id}"]
    asset_map = asset_entry_map(project_dir)
    anchors = read_anchor_sections(project_dir)
    style = resolve_style_sentence(data, project_dir)
    style_zh = resolve_video_style_zh(project_dir) or _SEEDANCE_STYLE_FALLBACK
    fmt = resolve_project_format(project_dir)
    h3_body, issues = compile_h3_segment(seg, anchors, style, asset_map, project_dir=project_dir)
    seed_body, seed_issues = compile_seedance_segment(
        seg, asset_map, project_dir, style_zh=style_zh, fmt=fmt)
    return h3_body, seed_body, issues + seed_issues


def replace_segment_block(full_text: str, seg_id: int, new_block: str) -> str:
    """替换「## 段 N · Xs」段块；段不存在时追加到末尾（沿用旧路由的替换纪律）。"""
    pattern = re.compile(
        rf"(?m)^(##?\s*段\s+{seg_id}\s*[·:：]\s*\d+\s*s\s*$.*?)(?=(?:^##?\s*段\s+\d+\s*[·:：]\s*\d+\s*s\s*$)|\Z)",
        re.DOTALL,
    )
    if pattern.search(full_text):
        return pattern.sub(new_block.strip() + "\n\n", full_text, count=1)
    if not full_text.strip():
        return new_block.strip() + "\n"
    return full_text.rstrip() + f"\n\n{new_block.strip()}\n\n"


# ---------------------------------------------------------------- 编译产物校验

def validate_compiled_text(text: str) -> List[Tuple[str, str]]:
    """对编译产物跑 check_h3 纯函数校验；scripts 不可导入时退化为内联要点检查。"""
    issues: List[Tuple[str, str]] = []
    try:
        import check_h3  # type: ignore
        segs = check_h3.split_segments(text)
        for sg in segs:
            m = re.search(r"[·:：]\s*(\d+)\s*s", sg.get("title") or "")
            duration = int(m.group(1)) if m else 12
            for level, msg in check_h3.check_segment(sg, duration):
                issues.append((level, msg))
    except Exception:
        if "[subject_definitions]" not in text:
            issues.append(("FAIL", "缺 [subject_definitions] 段"))
        if "[Shot 1]" not in text:
            issues.append(("FAIL", "缺 [Shot 1] 镜头行"))
        for m in re.finditer(r"Image\s+(\d+)", text):
            if int(m.group(1)) > IMAGES_LIMIT:
                issues.append(("FAIL", f"Image {m.group(1)} 超出 {IMAGES_LIMIT} 上限"))
                break
    return issues


# ---------------------------------------------------------------- SSE 中文过滤器

class ChineseStreamFilter:
    """SSE 流式过滤器：只把中文分镜卡转发给前端，[EN] 槽位静默吞掉。

    进 EN 模式的条件是出现 `[EN]` 标记；退出条件是新的 `## 段` 段头或 `【` 卡片行。
    按字符增量 feed，内部处理跨 chunk 的半截标记，返回本次可安全下发的文本。
    """

    def __init__(self) -> None:
        self._buf = ""
        self._en_mode = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: List[str] = []
        marker = EN_MARKER
        while self._buf:
            if self._en_mode:
                m = re.search(r"(?m)^(?:(?:#{1,3}\s*段)|(?:【))", self._buf)
                if m:
                    self._buf = self._buf[m.start():]
                    self._en_mode = False
                    continue
                keep = 4  # 防止「## 段」/「【」跨 chunk 被截；EN 内容一律丢弃不下发
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break
            idx = self._buf.find(marker)
            if idx >= 0:
                out.append(self._buf[:idx])
                self._buf = self._buf[idx + len(marker):]
                self._en_mode = True
                continue
            # 尾部可能是半截 "[EN]"，扣住不下发
            hold = 0
            for k in range(min(len(marker) - 1, len(self._buf)), 0, -1):
                if marker.startswith(self._buf[-k:]):
                    hold = k
                    break
            if hold:
                out.append(self._buf[:-hold])
                self._buf = self._buf[-hold:]
            else:
                out.append(self._buf)
                self._buf = ""
            break
        return "".join(out)

    def flush(self) -> str:
        """流结束时调用；EN 模式下剩余内容丢弃，否则放行。"""
        rest, self._buf = self._buf, ""
        if self._en_mode:
            return ""
        return rest


def dialogue_plain_text(shots: List[Dict[str, Any]]) -> str:
    """把真源镜头台词压成「叶飞（心声，压抑）：一个月！」多行文本（segments 契约的 dialogue 字段）。

    带情绪时并入括号标注；该格式可被前端 parseDialogueText 无损解析回结构化台词。"""
    lines: List[str] = []
    for sh in shots or []:
        for d in sh.get("dialogue", []):
            mode = d.get("mode", "on_screen")
            label = MODE_LABEL_CN.get(mode, "")
            emotion = (d.get("emotion") or "").strip()
            parts = [p for p in (label, emotion) if p]
            speaker = d.get("speaker", "")
            head = f"{speaker}（{'，'.join(parts)}）" if parts else speaker
            lines.append(f"{head}：{d.get('line', '')}")
    return "\n".join(lines)


# ---- 分镜导演指令（流水线与指令中心 prompt_registry 共用的单一真源）----

def episode_card_sys_prompt() -> str:
    """全集中文分镜卡双轨输出规范（审阅层中文 + [EN] 编译槽位）。"""
    return (
        "你是一位顶尖的短剧总导演与视听分镜总监。请根据提供的短剧剧本与可用资产列表，"
        "将其拆解为符合现代短剧（竖屏、快节奏）的标准分段视听分镜（中文分镜卡），"
        "并为每段附上英文编译槽位（供 AI 视频提示词编译器使用）。\n\n"
        "【输出格式严格规范】整集划分 4~6 个分段，每段 10~15 秒。每个分段的格式如下（不要加别的标签）：\n\n"
        "## 段 N · XXs\n\n"
        "【主体】 Image 1 = 资产代码（资产名）；Image 2 = 资产代码（资产名）\n"
        "【概括】 本段核心情节与视听冲突一句话（中文）。\n"
        "【镜 1】 景别｜运镜｜时长s\n"
        "画面：角色动作、微表情、环境细节（中文，具体到可拍摄）。\n"
        "台词 角色名（心声）：台词内容（心理活动标心声，画外音标画外音，正常对白不加括号标注；可附情绪，如「心声，压抑」「画外音，颤抖」）。\n"
        "【镜 2】 景别｜运镜｜时长s\n"
        "画面：……\n"
        "【声音】 环境音、拟音与动作音效（中文短语）。\n"
        "【配乐】 情绪配乐风格与重音卡点（中文短语）。\n\n"
        "[EN] summary: one English sentence describing this segment's action and conflict.\n"
        "[EN] shot 1: A low-angle medium full shot of <Subject 1>, centred in frame. <Subject 1> stands in ... The camera holds a static shot. （完整英文镜头行：景别+机位+主体动作，引用 <Subject N>，不要写时间码前缀，不要写台词）\n"
        "[EN] shot 2: ...\n"
        "[EN] soundscape: bamboo blade strikes, light morning wind（英文短语列表）\n"
        "[EN] music: low tension strings with a slow pulse（英文短语）\n\n"
        "整集输出最前面加一行：\n"
        "[EN] style: Stylized next-gen game CG, ...(一句统一英文画风句，全段复用)\n\n"
        "注意（工业级视听与防打架铁律）：\n"
        "1. 务必引用真实的资产代码（如 CHR-001, SCN-001），主体槽位与台词说话人都要能对上。\n"
        "2. 站位规范（Blocking）：双人及以上场景在画面中必须明确左右站位与朝向（如「张超在画面左侧逼近，叶飞在右侧相对而立」），严禁站位模糊导致生成人物重叠穿模。\n"
        "3. 动作写法四则（提升出片稳定性与打击感）：①严禁使用「两人打斗起来」「展开激烈交锋」等抽象虚词，强制使用具象动词（劈/斩/挑/撩/格/架/锁/卸/蹬/踏/滑铲）；②力量感物理反馈优先级：肢体受力形变 > 地面塌陷与碎石飞溅 > 冲击波气环 > 光效爆发，禁止光效替代发力；③写动作衔接惯性与收势；④情绪具象外化——写咬紧牙关、指尖微颤、喉结滚动。\n"
        "4. 台词字数-秒数熔断红线：单镜台词严格匹配镜头时长（2s≤6字，3s≤9字，4s≤12字），超长台词必须拆分多镜头；心声严格标注「心声」，画外音标注「画外音」，严禁让心声角色对口型。心声/内心独白必须第一人称（我/俺/咱/吾/在下/本座），禁止第三人称解说自己的名字或照搬原文第三人称叙事；心声由编译层自动派生闭口，不写「张嘴/喊」。\n"
        "5. 画风中枢统领与防打架铁律：画面描述中严禁大模型擅自添加 UE5、3D模型、8K、光追、宣纸留白、赛璐璐等全局画风介质词，画风完全由系统画风中枢通过 [EN] style 接管，分镜只专注物理动作与空间调度。\n"
        "6. 奇观调度（异象/强者首次出场/法相神兽/巨物同框/双角色特效对撞时启用）：①天地异象只选「背景/环境/身体/规则」一等为主，并给一个可见证据与一次人物-环境物理交互，禁「天地变色」类抽象词；②强者首次登场走三拍——环境先反应、局部先到、全貌+权力几何（众人退/让/跪/抬头），必须给独立建立镜；③巨物与人同框锁人物占画幅比例并给前景参照物，禁同一角色无原因忽大忽小；④双角色特效按「本体主色/武器色/特效色/残影色/冲击帧色/爆裂粒子色」六维同源派生，对立色相、全片不互换；⑤一段一主构图（三分/中心对称/对角线/框架/引导线/三角形/低角度巨物），构图与运镜配对，段内不换主构图。细则见 references/spectacle-direction.md，数值真源仍回各机检脚本。\n"
    )


def segment_card_sys_prompt(seg_id: int) -> str:
    """单段重出/精修的中文分镜卡输出规范。"""
    return (
        "你是一位顶尖短剧视听总监兼分镜导演。请专门为本短剧的单段（约10~15秒）重新精修中文分镜卡，"
        "并附英文编译槽位。不得包含任何开场白或多余闲聊，输出格式（不要加别的标签）：\n\n"
        f"## 段 {seg_id} · XXs\n\n"
        "【主体】 Image 1 = 资产代码（资产名）；……\n"
        "【概括】 本段核心情节与视听冲突一句话（中文）。\n"
        "【镜 1】 景别｜运镜｜时长s\n"
        "画面：……\n"
        "台词 角色名（心声|画外音，可附情绪如「压抑」）：台词内容\n"
        "【声音】 ……\n"
        "【配乐】 ……\n\n"
        "[EN] summary: ...\n"
        "[EN] shot 1: A ... shot of <Subject 1>, ... The camera ...（完整英文镜头行，引用 <Subject N>，不带时间码，不带台词）\n"
        "[EN] shot 2: ...\n"
        "[EN] soundscape: ...\n"
        "[EN] music: ...\n\n"
        "注意（本段重出同样适用）：①心声必须第一人称，禁第三人称解说自己的名字；心声自动闭口，不写张嘴。\n"
        "②天地异象只选背景/环境/身体/规则一等为主并给可见证据；强者首次登场给独立建立镜+环境反应+众人反应。\n"
        "③巨物与人同框锁人物占画幅比例并给前景参照物；双角色特效按本体/武器/特效/残影/冲击帧/粒子六维同源、全片不互换；一段一主构图并与运镜配对。\n"
    )





def card_retry_feedback(issues: List[str]) -> str:
    """解析失败后喂回模型的纠正反馈（有界重试：只重试一次——事故驱动项，非投机重试）。"""
    return (
        "【上一次输出未达格式标准，请修正后重新输出完整内容】\n"
        "解析器报告的问题：\n- " + "\n- ".join(issues[:5]) + "\n"
        "请严格按最初给出的格式重新输出：每段以「## 段 N · Xs」开头；"
        "镜头行必须是「【镜 k】景别｜运镜｜时长s」三段式；"
        "每镜配一行「[EN] shot k: 」开头的完整英文镜头行（引用 <Subject N>，不带时间码）；"
        "台词行以「台词 角色名」开头。不要输出任何别的说明文字，不要用代码块围栏包住正文。"
    )
