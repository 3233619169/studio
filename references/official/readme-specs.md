# 官方 README 规格节选（数值上限的真源）

本技能所有 4–15 秒 / ≤9 图 / ≤12 文件 / 24 FPS / 32 kHz / 11 种台词语言都抄自这份，`check_h3.py` 顶部的官方常量、`h3-video-prompt.md` §六 那张表都以它为准。
**这是节选，不是全文**——原文其余部分是本地部署与 2K 工作流，与本技能无关，没必要进包。

- 仓库：GitHub `MiniMax-AI/MiniMax-H3`　提交：`d21241f0a4b3acbb34c97dae47fa417b7065e438`
- 原文：`README.md`（整份 40135 字节，sha256 `7964f3044d3c7efaa054bb823644ad98cf9ea43389f994c51e08977822f16bac`）；`README.zh-CN.md`（36894 字节，sha256 `5c109694dae87cf042fcf0c9c7d3baa764c3e8fa111058db7c3376c1eb9916f4`，中英差异见 §二 末）
- 抓取日期：2026-10-25　核对方式：`curl -sL https://raw.githubusercontent.com/MiniMax-AI/MiniMax-H3/<提交号>/README.md | sha256sum`
- 下面每段都标了原文行号，引「官方说」之前先回原文对行号；行号对不上就是官方改版了。
- 原文里的 `\-` `\|` 是 Markdown 转义，节选照抄不动。

## 一、输出规格（原文 L68–79，§System Overview）

> | Category | Specification |
> | Output duration | 4–15 seconds |
> | Output aspect ratio | Supports a wide range of aspect ratios, including but not limited to 21:9, 16:9, 4:3, 1:1, 3:4, and 9:16 |
> | Output resolution | Supports various resolution dimensions. The shorter side is set to 768 pixels by default. 2K \| generation can be achieved with H3-Regenerate-2K |
> | Output frame rate | 24 FPS |
> | Output audio | 32 kHz stereo |
> | Supported dialogue languages | Stable support for 11 languages: Arabic, Chinese, English, French, German, Italian, Japanese, Korean, Portuguese, Russian, and Spanish. Additional languages are also supported to varying degrees |

## 二、输入规格（原文 L82–86，§Model Variants and Input Specifications）

> | H3-Base-FL2VA | First-and-last-frame mode | Supports zero, one, or two input images. - No image input: Text-to-video mode - One image input: First-frame-to-video or last-frame-to-video generation - Two image inputs: First-and-last-frame-to-video generation |
> | H3-Base-Ref2VA | Omni-reference mode | Supports multi-modal reference inputs: - **Images:** ≤ 9 images - **Videos:** ≤ 3 clips; each clip must be 2–15 seconds long; total duration ≤ 15 seconds - **Audio:** ≤ 3 clips; each clip must be 2–15 seconds long; total duration ≤ 15 seconds - **Mixed inputs:** Maximum number of files across all input types is 12 |

**两处容易读漏**：① 音频段和视频段一样有 2–15 秒与总长 ≤15 秒的双重限制（本技能旧版曾写成「音频官方零规定」，已作废）；② 混合输入 ≤12 是**四类文件总数**，不是「图+视频」两类。

**中英两版在这一条上措辞不一致**（同一提交 `d21241f`）：`README.zh-CN.md` L85 的音频行多一句——

> **音频：** ≤ 3 段；**音频必须与图像或视频输入一起使用，不能作为唯一输入**；每段 2–15 秒；总时长 ≤ 15 秒

`README.md`（英文）同一格没有这半句。本技能按**更严的那条**执行（`check_h3.py` 见「只投音频不投图/视频」直接 FAIL），依据记在这里，免得以后有人拿英文版来「纠正」这条规则。

## 三、安全护栏（原文 L108–110，§H3-Context-IR 末）

> **Safety Guardrails**
> User\-submitted text, images and videos, as well as enhanced prompts, are subject to automated moderation\. Content suspected of being unlawful, pornographic, or infringing third\-party rights may be blocked\. We use industry\-standard filtering measures but cannot eliminate false positives or false negatives\.

含义：**H3 自己这一层就有自动审核，拦截不只发生在下游分发平台。** 提示词被拒、素材被拦都可能是 H3 侧的判定，官方同时明说会有误报。`platform-safety.md` 的转译词典因此服务于两道关，不只是应用商店。

## 四、这两份指南的官方自述（原文 L33、L440–442）

> It ships with two prompt guides under `skills/h3-prompt-writing/references/`: `base-en.txt` for text/keyframe modes and `ref-en.txt` for full-reference (Ref2VA) mode.

> ### Prompting Guidance
> Prompting guidance documents from the HuggingFace release are not copied into this repository to keep the markdown layout minimal.

第二句是「完整的 Prompting Guidance 不在仓库里、只在 HuggingFace 发布页」这条说法的官方原文依据——`h3-video-prompt.md` §一 引它，别改写成「官方没写」。

## 五、不在这份节选里的官方明文

请求体 ≤64 MB、提示词 ≤7000 字符、输入图宽高 [256, 5760] 与比例 [0.4, 2.5]、单文件体积上限、四个模型变体的分档——这些出自 API 文档（`platform.minimax.io/docs/guides/video-generation` 与 `.../api-reference/video-generation-v2-create`），不在 GitHub README 里，出处逐条记在 `references/evidence.md` §一。
