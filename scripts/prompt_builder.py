#!/usr/bin/env python3
"""prompt_builder.py — 角色参考图的**英文**提示词装配器（纯标准库，零依赖）

定位（先看清再调用）：**这不是交付路径**。项目资产图走中文正文，由 `cast_lock` + `ledger`
从台账渲染（见 `references/asset-prompts.md` §五之二：本项目生图请求体只有 model/prompt/size/n
等字段，`prompt` 是单个字符串）。这里产的是"给需要英文的引擎用的对照版"，没有自动消费方。

核心原则（融合 shuohao-skills character-refs 实测与漫剧老李 16 项锁）：
1. 提示词由模板严格拼装，模型仅填写"五官10项"与"外观10项"参数，禁止天马行空自由写词
2. 【母图 vs 三视图投喂决策】：
   - 四格板 / 三视图：作为【资产库归档工具】，严禁直接整图切块投喂 MiniMax H3（拼接图在视频模型中会被识别为多个人物，引发严重穿模）
   - H3 投喂：**默认只投母图**，五官特写是预算项——判据真源 `prompt_rules.CLOSEUP_RULE`，
     额度真源 `check_h3.IMG_MAX`（旧版在这里写死"母图+特写双图联合投喂"，等于把第二张同脸参考
     排在场景与配角之前，本段少一个主体就少一个）
3. 第一句决定构图：改图模型严格遵从第一句几何取景指令
4. **接口没有 `negative_prompt` 字段**（`h3-video-prompt.md:441`、`siliconflow_client._image_payload`），
   所以模板里不许出现 "Negative prompt: …" 这种裸否定清单——要排除的东西一律写成正向状态句

用法：
    python prompt_builder.py --char "叶飞" --gender "male" --age 22 --out ./output_char.txt
    python prompt_builder.py --self-test
"""

import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import prompt_rules          # noqa: E402  CLOSEUP_RULE / IMG_MAX 的唯一出处

# 母图模板（3:4 竖，投喂 MiniMax 主图）
CHAR_MOTHER_TEMPLATE = """Full-body front view: A {age}-year-old {gender_term} stands naturally facing the camera, {head_ratio} proportions, shoulders and hips squarely facing the lens, nose centered on the midline of the face, both ears equally visible.

{appearance_details}

Framing stated positively: the body faces the lens square-on in a single view, arms hang relaxed and empty, one person only in frame, one figure only, the frame carries only the figure.

Pure white seamless background (#FFFFFF), one continuous white field touching every edge of the frame, background flat and uniform edge to edge, the figure isolated on white.
Studio lighting: soft frontal key light at 1:2.5 ratio, deep depth of field, edge-to-edge sharpness, 85mm equivalent lens, rectilinear geometry, exposure steady and bright.
Style: {style_sentence}"""

# 五官特写模板（1:1 方图，预算内才追加的第二张参考图）
CHAR_CLOSEUP_TEMPLATE = """Zoom in to an extreme close-up head-and-shoulders portrait, passport-photo framing: crown near the top edge, chin at mid-height, bottom edge cuts cleanly at the collarbone.

Same person as in reference image:
{face_10_items}

Framing stated positively: head and shoulders fill the frame in one view, the face stays frontal and level, hands stay out of frame, skin keeps its natural texture.

Pure white seamless background (#FFFFFF), soft frontal lighting, 85mm portrait lens, f/5.6 aperture, deep depth of field, sharp focus on eyes, visible iris texture and natural catchlight."""


def h3_feed_strategy(name):
    """这段图要不要投第二张锁脸图——判据不在这里写，引用 `prompt_rules.CLOSEUP_RULE`。"""
    return ("%s：默认只投母图（3:4 正面全身）×1。%s\n"
            "四格板 / 三视图 / 九宫格只留资产阶段：拼接图投进视频模型会被读成多个人。"
            % (name, prompt_rules.CLOSEUP_RULE))


def build_character_prompts(name, gender="male", age=20, appearance="", face="", style="Cinematic 3D animation, PBR materials, fine hair strands, subtle subsurface scattering."):
    """装配角色母图与特写图提示词（两张都**出**，投哪几张由图槽预算决定）"""
    gender_term = "man" if gender.lower() in ("male", "man", "男") else "woman"
    head_ratio = "7.5-head" if age >= 18 else "6.5-head"

    app_desc = appearance.strip() or f"{name}, wearing high-collar tailored robe with neat stitchings and subtle embroidery, clean silhouette."
    face_desc = face.strip() or "Defined jawline, straight brow bones, clear sharp eyes with dark pupils, natural lip color, clean youthful skin."

    mother_prompt = CHAR_MOTHER_TEMPLATE.format(
        age=age,
        gender_term=gender_term,
        head_ratio=head_ratio,
        appearance_details=app_desc,
        style_sentence=style
    )

    closeup_prompt = CHAR_CLOSEUP_TEMPLATE.format(
        face_10_items=face_desc
    )

    return {
        "character": name,
        "h3_feed_strategy": h3_feed_strategy(name),
        "mother_prompt_3_4": mother_prompt,
        "closeup_prompt_1_1": closeup_prompt
    }


def cmd_selftest():
    res = build_character_prompts("叶飞", gender="male", age=22, appearance="青衫单薄，腰佩断玉", face="剑眉星目，下颌冷峻")
    assert "Full-body front view" in res["mother_prompt_3_4"], "母图首句几何未包含"
    assert "Zoom in to an extreme close-up" in res["closeup_prompt_1_1"], "特写首句取景未包含"
    for where, txt in (("母图", res["mother_prompt_3_4"]), ("特写", res["closeup_prompt_1_1"])):
        assert "Negative prompt" not in txt, "%s 模板还在发裸否定清单——接口没有 negative_prompt 字段" % where
    # 特写是预算项：策略句必须带着额度数字与判据出处，不能再说"必须双图"
    assert "必须使用" not in res["h3_feed_strategy"] and "双图联合投喂" not in res["h3_feed_strategy"], \
        res["h3_feed_strategy"]
    assert str(prompt_rules.IMG_MAX) in res["h3_feed_strategy"], res["h3_feed_strategy"]
    assert "四格板" in res["h3_feed_strategy"] and "只留资产阶段" in res["h3_feed_strategy"]
    print("✓ prompt_builder.py 自检全部通过！（首句几何 / 零裸否定清单 / "
          "五官特写按 check_h3.IMG_MAX 预算、判据引用 prompt_rules.CLOSEUP_RULE）")
    return 0


def main():
    parser = argparse.ArgumentParser(description="资产提示词结构化装配器")
    parser.add_argument("--char", help="角色名称")
    parser.add_argument("--gender", default="male", help="性别 (male/female)")
    parser.add_argument("--age", type=int, default=20, help="年龄")
    parser.add_argument("--appearance", default="", help="外观服饰描述")
    parser.add_argument("--face", default="", help="五官特征描述")
    parser.add_argument("--style", default="Cinematic 3D animation, PBR textures, fine hair strands.", help="画风句")
    parser.add_argument("--out", help="输出文件路径")
    parser.add_argument("--self-test", action="store_true", help="自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.char:
        parser.print_help()
        return 2

    res = build_character_prompts(args.char, args.gender, args.age, args.appearance, args.face, args.style)
    
    output_text = f"""# 角色资产提示词方案：{args.char}
> 投喂建议：{res['h3_feed_strategy']}

## ① 角色母图 (3:4 竖，投喂 H3 锁身姿与服饰)
```text
{res['mother_prompt_3_4']}
```

## ② 五官特写 (1:1 方，**预算内才投**的第二张锁脸参考)
```text
{res['closeup_prompt_1_1']}
```
"""

    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(output_text)
        print(f"✓ 资产提示词已生成并保存至: {args.out}")
    else:
        print(output_text)

    return 0


if __name__ == "__main__":
    sys.exit(main())
