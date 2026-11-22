# Seedance 2.0 提示词协议与交付机检

本文档描述分镜卡 → Seedance 2.0 中文协议稿的结构、画幅与画风口径，以及交付级机检判据。

- 主路径（Studio）：`server/core/storyboard_compiler.py` 的 `compile_seedance_segment()` 从中文分镜卡直接编译，产物为 `projects/<n>/prompts/ep-NNN.seedance.md`，标题「Studio 中文分镜卡编译产物」。
- 兼容路径（旧项目 / drama_core）：`scripts/build_seedance.py` 的 `adapt()` 把 H3 编译稿适配成 2.0 / 2.5 稿。
- 两条路径共用同一套段首口径：`格式` 行（时长 / 画幅 / 分辨率）+ `画风` 行（画风锁，逐段复用一次）。
- 协议口径来源：火山引擎《Doubao Seedance 2.0 系列提示词指南》（全中文符号体系、台词 `{}`、音效 `<>`、配乐 `（）`、`@图片N` 参考图声明、时间层用镜头顺序不写秒数、中文 ≤ 500 字 / 英文 ≤ 1000 词）。
- 机检实现：`scripts/check_seedance.py` 的 `seedance_issues()`。

## 一、协议对照表

| 维度 | H3 编译稿（唯一真源） | Seedance 2.0 协议稿 |
| --- | --- | --- |
| 语言 | 全英文正文 | 主路径全中文；兼容路径保留 H3 正文语言，只中文化协议标记 |
| 时间表达 | `Shot N [mm:ss-mm:ss]` 时间段、`At MM:SS.mmm` 切点、`Total duration` 行 | `镜头1：` / `镜头2：` … 顺序分段，正文不写秒数与时间码；时长只出现在 `格式` 行与段头 `Xs` |
| 画幅 | 无（H3 不消费画幅） | `格式` 行写一次 `比例 + 构图词 + 分辨率`，由 `studio_config.json → format` 生成；站位随比例变化 |
| 画风 | `[detailed_description]` 首句 style | 段首 `画风：` 一行，取画风锁派生的 `video_style_zh`，逐段逐字复用；分镜正文不得自编风格词 |
| 参考图 | `@ImageN` 英文声明 + `<Picture` 标记 | `### 参考图` 段：`@图片N = 中文名（控制项）`；全部走参考图（全模态参考）模式，不标首帧 / 尾帧 |
| 台词 | 自然引号 `"…"` + `(S1)` 式说话人标记 | 台词进 `{}`；删除 `(S\d)` 说话人标记 |
| 音效 / 配乐 | `Sound:` / `Music:` 字段行 | 音效进 `<>`；配乐进 `（）`；N/A 或空时整行不渲染 |
| 结构 | `## 段 N · Xs` + `[Shot N]` + 英文头部块 | 段头 + `### 参考图` + `### 提示词`（格式 → 画风 → 场景与站位 → 镜头N → 声音 → 配乐）+ 段尾 `【约束】` |
| 字数 | 按段长与镜数派生 | 每段 `### 提示词` 正文：中文 ≤ 500 字 / 英文 ≤ 1000 词（官方建议值，非硬校验） |

## 二、主路径结构（字面）

```text
# 第 {ep} 集 · Seedance 2.0 提示词（Studio 中文分镜卡编译产物）

## 段 {n} · {dur}s

### 参考图
@图片{N} = {中文名}（{外观锁控制项}）
（本段无参考图）

### 提示词
格式：{dur} 秒｜{ratio} {横构图|竖构图|方构图|超宽横构图}｜{resolution}
画风：{画风锁 video_style_zh，逐字复用}
场景与站位：{场景名}（@图片N），{本段概括}；{人物站位}
镜头1：{动作、景别、运镜、台词 {}、音效 <>}
镜头2：{…}
<{音效}>
（{配乐}）

【约束】
1. 全程无字幕、无文字叠加、无水印
2. 禁止出现外形、着装、配饰完全一致的人物
3. 保持同一角色面部特征与身材比例高度一致

---
```

要点：

- `格式` 行每段一次，是时长 / 画幅 / 分辨率的唯一文本载体；镜头行不再写比例。
- `画风` 行每段一次，跨段逐字相同；参考图能锁住角色与场景，但锁不住色调、光比、材质语言，必须由这一行兜底。
- `场景与站位` 合并成一行：横屏用左右并置，竖屏用前后错开半步（竖屏写左右并立会把人挤成一条线）。
- 图号 → 中文名默认取段主体名；`@图片N` 必须在同一段 `### 参考图` 中声明。

### 2.0 档禁止渲染的 H3 元素

`<d>` / `</d>` / `<Subject` / `<Picture` / `(S1)` 式说话人标记 / `@ImageN` / `At MM:SS.mmm` 切点 / `Shot N [mm:ss-mm:ss]` 时间段 / `Total duration` 行 / 独立的 `Aspect ratio` 行。

画幅只允许以 `格式` 行出现一次；`Aspect ratio: 16:9` 这类正文句不再携带。

### 兼容路径差异

- `build_seedance.adapt()` 的 2.0 档同样输出 `格式` 行 + `画风：` 行（风格句取 H3 `[detailed_description]` 首句），机检口径与主路径一致。
- 2.5 档保持既有英文时间段形态冻结（回归断言锁定），不参与本文的 2.0 机检。

## 三、画幅与分辨率真源

`studio_config.json`：

```json
{
  "format": {
    "ratio": "16:9",
    "resolution": "720p"
  }
}
```

- 合法比例：`16:9` / `4:3` / `1:1` / `3:4` / `9:16` / `21:9`；合法分辨率：`480p` / `720p` / `1080p` / `4k`。
- 读写接口：`GET/POST /api/project/format`。
- 切换画幅后调用 `POST /api/storyboard/recompile-prompts`（只重写提示词产物，不重写 storyboard 真源），使格式行与站位立即生效。
- `drama_core` 的 `_project_format()` 优先读 `studio_config.format`，旧项目回落 `drama_meta.json` 的 `ratio` / `aspect_ratio`，再回落 `16:9`。
- 短剧交付推荐 `9:16`；横版官网 / 会议 / TVC 用 `16:9`；商品卡可用 `1:1` 或 `3:4`。

## 四、交付级机检（七项）

`seedance_issues(text, dialogues, video_model, expected_ratio=None, expected_resolution=None)` 为纯函数（不读盘不写盘、非法输入返回空 issues 而非抛异常），返回 `(level, msg)` 列表，`level ∈ {FAIL, WARN}`。

| # | 级别 | 判据 |
| --- | --- | --- |
| 1 | FAIL | H3 标记残留：`<d>`、`</d>`、`<Subject `、`<Picture `、`(S\d+)`、`@Image\d`、`At \d+:\d`、`Shot \d+ \[` 任一命中正文 |
| 2 | FAIL | 台词逐字对账：每处 `{…}` 抽出的内容（strip 后）必须与台词清单精确相等；清单条目未被任何 `{}` 命中（漏台词）同样 FAIL；未提供台词清单时跳过本项 |
| 3 | FAIL | 每段内引用了未在**同一段** `### 参考图` 声明的 `@图片N` |
| 4 | WARN | `【` 出现在非行首 `【约束】` 的位置（字幕风险） |
| 5 | WARN | 每段 `### 提示词` 中文字符数 > 500 或英文词数 > 1000（按段分别计数） |
| 6 | WARN | 缺 `【约束】` 段，或约束段缺「无字幕」字样 |
| 7 | FAIL/WARN | 段首缺 `格式` 行或缺 `画风` 行（FAIL）；格式行比例 / 分辨率与项目配置不一致（FAIL）；格式行时长与段头不一致（WARN）；比例在 `格式` 行之外重复出现（WARN）；竖屏比例没写竖构图（WARN） |

非 `seedance20` 档（如 2.5 英文稿）降级为仅做 H3 残留的 WARN 检查，其余项跳过。

### 机检语义

- **只追加诊断、永不反拦编译**：机检结果追加进编译 diags（来源标签 `seedance.check`），不改变 `compile_model` 的 ok 判定与 H3 产物——H3 是唯一真源，Seedance 稿是衍生交付物，「生成动作永不挡人」。
- 编译 lock 的 `seedance_gate` 键记录 `{"FAIL": N, "WARN": N}` 计数；该键不参与 `stale` 判定。
- 机检函数抛异常时按适配器同款降级：WARN「机检未执行」，编译继续。
- 段级接口 payload 的 `seedance_issues` 字段为该段机检消息列表；非 2.0 档为空列表。
- CLI：`python scripts/check_seedance.py <file.md> [--video-model seedance20] [--ratio 16:9] [--resolution 720p]`，有 FAIL 退出码 1；`--self-test` 跑内置正反例自检。
