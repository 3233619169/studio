import { readFileSync } from "node:fs"
import path from "node:path"
import * as React from "react"
import { act, fireEvent, render, waitFor } from "@testing-library/react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

import type { ChapterItem } from "@/types"
import { api } from "@/api/actions"
import { ChapterTablePanel, parseDialogueText, splitShotHeader } from "@/components/onboarding/novel/ChapterTablePanel"
import { ChapterScriptLiveCanvas } from "@/components/onboarding/novel/ChapterScriptLiveCanvas"
import { FLOW_SKILLS } from "@/lib/novelFlow"

const mockChapters: ChapterItem[] = [
  {
    num: 1,
    title: "初入江湖",
    chars: 2850,
    line_count: 50,
    excerpt: "少年踏入青云门，山门前立着一块巨大的问仙石……",
    status: "pending",
  },
  {
    num: 2,
    title: "惊动四方",
    chars: 3100,
    line_count: 55,
    excerpt: "青云峰上风云激荡，各位长老争相收徒……",
    status: "done",
    chapter: 2,
  },
  {
    num: 3,
    title: "神秘古戒",
    chars: 2400,
    line_count: 42,
    excerpt: "深夜，少年抚摸着手指上的古朴黑戒……",
    status: "running",
  },
]

describe("ChapterTablePanel 章节表格组件测试", () => {
  test("空态渲染：当无章节时，展示直接上传整本小说的拖拽与选择区域", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={[]}
        selectedChapter={null}
        runningChapter={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
      />,
    )

    expect(html).toContain("上传整本小说")
    expect(html).toContain("选择小说文件")
    expect(html).toContain(".txt、.docx、.md")
  })

  test("章节列表页已下线：没有选中章时不渲染全章表格", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningChapter={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
      />,
    )

    // 章节列表页已经下线：无钻取章时不出现表头、筛选、重新上传与逐章操作。
    expect(html).not.toContain("章号")
    expect(html).not.toContain("章节标题")
    expect(html).not.toContain("重新上传")
    expect(html).not.toContain("搜索章节名称或序号")
  })

  test("序章特殊处理：num 为 0 时详情页显示为「序章」", () => {
    const prologueChapters: ChapterItem[] = [
      {
        num: 0,
        title: "千年前的浩劫",
        chars: 1500,
        status: "pending",
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={prologueChapters}
        selectedChapter={0}
        runningChapter={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={0}
        initialDetailTab="script"
      />,
    )

    expect(html).toContain("序章")
    expect(html).toContain("千年前的浩劫")
  })

  test("钻取剧本创作（原著视图）：章节信息唯一承接在 sr-only 标题，阶段页签与主推进收敛顶栏", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningChapter={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="source"
      />,
    )

    // 顶部导航与章节信息
    expect(html).not.toContain("返回章节列表")
    expect(html).toMatch(/第\s*1\s*章.*初入江湖/)

    // 阶段页签由顶栏 DetailStageStepper 唯一承接，面板不再渲染第二套 Tabs；
    // 主推进 CTA（以此章写剧本 / 下一步）收敛顶栏，工具条内零残留
    expect(html).not.toContain("1. 剧本创作")
    expect(html).not.toContain("以此章写剧本")

    // 原著视图内容头与正文内容（纸张标题为「原文」；「原著正文·N字」元信息已随工具条中段删除）
    expect(html).toContain("原文")
    expect(html).toContain("复制原文")
    expect(html).toContain("少年踏入青云门，山门前立着一块巨大的问仙石……")
  })

  test("钻取改编剧本详情视图（已生成剧本）：剧本正文结构 + 复制/重新生成按钮，状态徽标不再在工具条重复", async () => {
    const scriptText =
      "## 第 2 章 · 惊动四方\n【场景】青云峰 大殿 日内\n李长老：此子根骨奇佳，当入我门下！\n【章末钩子】天空忽然乌云密布，雷声阵阵。"
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({
      ok: true,
      chapter: 2,
      script_content: scriptText,
    } as never)

    const { container } = render(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="script"
      />,
    )
    await waitFor(() => expect(api.getEpisodeScript).toHaveBeenCalled())
    await waitFor(() => expect(container.textContent).toContain("此子根骨奇佳"))
    const html = container.textContent ?? ""

    expect(html).not.toContain("返回章节列表")
    expect(html).toMatch(/第\s*2\s*章.*惊动四方/)
    // 工具条中段的状态徽标与「短剧正稿·N字·N场·N角色」元信息已删除：状态由顶栏唯一承接
    expect(html).not.toContain("已生成剧本")
    expect(html).not.toContain("短剧正稿")
    expect(html).toContain("复制剧本")
    expect(html).toContain("重新生成")

    // 检查剧本行渲染（对白拆为角色名 + 台词两个文本节点）
    expect(html).toContain("第 2 章 · 惊动四方")
    // 【场景】只是解析标记：正文与场景导航都只显示场景名，不再把方括号前缀渲进纸面
    expect(html).toContain("青云峰 大殿 日内")
    expect(html).not.toContain("【场景】青云峰 大殿 日内")
    expect(html).toContain("李长老：")
    expect(html).toContain("此子根骨奇佳，当入我门下！")
    expect(html).toContain("【章末钩子】天空忽然乌云密布，雷声阵阵。")
  })

  test("钻取改编剧本详情视图（未生成剧本）：展示引导空态与开始生成本章剧本按钮", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningChapter={null}
        scriptStatus={{ 1: "pending" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="script"
      />,
    )

    expect(html).not.toContain("返回章节列表")
    expect(html).toContain("本章剧本尚未生成")
    expect(html).toContain("开始生成本章剧本")
  })

  test("钻取改编剧本详情视图（正在写剧本）：展示正在撰写本章短剧剧本加载状态", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={3}
        runningChapter={3}
        scriptStatus={{ 3: "running" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={3}
        initialDetailTab="script"
      />,
    )

    expect(html).not.toContain("返回章节列表")
    // 工具条中段的「第 N 章 · AI 实时撰写中」与隐藏的停止按钮已删除：
    // 画布状态由推演画布自身的加载文案承接，主推进收敛顶栏
    expect(html).not.toContain("AI 实时撰写中")
    expect(html).toContain("AI 正在撰写第 3 章剧本…")
    // 没有真实思考流时不得凭空造出「推理过程」与分步 CoT
    expect(html).not.toContain("Chain of Thought")
    expect(html).not.toContain("原著拆解与戏剧潜流挖掘")
    expect(html).not.toContain("复制思考")
  })

  test("钻取改编剧本详情视图（流式生成中）：通过 AI Elements 渲染实时推理思考与流式正文", () => {
    const mockMessages = [
      {
        seq: 1,
        skill: FLOW_SKILLS.writer_script,
        kind: "thinking" as const,
        text: "正在构思本章戏剧冲突，锁定叶飞突破修为的关键时刻...",
        chapter: 3,
      },
      {
        seq: 2,
        skill: FLOW_SKILLS.writer_script,
        kind: "text" as const,
        text: "【场景】紫竹林 清晨\n叶飞挥剑斩竹，汗如雨下。\n叶飞：（咬牙）只剩一个月了！",
        chapter: 3,
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={3}
        runningChapter={3}
        scriptStatus={{ 3: "running" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={3}
        initialDetailTab="script"
        streamMessages={mockMessages}
        streamRequest={{ status: "streaming", elapsedMs: 3200 }}
        streamingActive={true}
      />,
    )

    expect(html).not.toContain("AI 实时撰写中")
    expect(html).toContain("正在构思本章戏剧冲突")
    expect(html).toContain("drama-cursor-blink")
  })

  test("推理块只吃本章本技能：别章与别技能的思考不会串台", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "第 2 章的旧思考",
            chapter: 2,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.assets,
            kind: "thinking" as const,
            text: "资产技能的思考",
            chapter: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "第 3 章本章思考",
            chapter: 3,
          },
          {
            seq: 4,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "【场景】深夜书房",
            chapter: 3,
          },
        ]}
        streamingActive={false}
      />,
    )

    expect(html).toContain("第 3 章本章思考")
    expect(html).not.toContain("第 2 章的旧思考")
    expect(html).not.toContain("资产技能的思考")
  })

  test("一次请求只有一条连续思考流：只取最后一段，绝不把多轮历史拼成一条", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "上一轮的思考",
            chapter: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "上一轮正文",
            chapter: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "本轮的思考",
            chapter: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    expect(html).toContain("本轮的思考")
    expect(html).not.toContain("上一轮的思考")
    // 只有一个 Reasoning 块，不是多轮拼出来的两段
    expect((html.match(/复制思考/g) ?? []).length).toBe(1)
  })

  test("C-STREAM@1 tool 模式：正文区显示「创作中…」占位（思考流照旧）", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "tool 模式的思考流",
            chapter: 3,
          },
        ]}
        streamingActive={true}
        scriptOutputMode="tool"
      />,
    )

    // 正文区占位常显（正文无逐字流，job 完成后整块渲染）
    expect(html).toContain("剧本创作中…")
    // 思考流照旧：既有思考块实现不受 mode 影响
    expect(html).toContain("tool 模式的思考流")
  })

  test("C-STREAM@1 mode 缺省按 text 处理：不渲染占位，行为与现状完全一致", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "text 模式的思考流",
            chapter: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    expect(html).not.toContain("剧本创作中…")
    expect(html).toContain("text 模式的思考流")
  })

  test("过程区不因正文到达而结束：流式期间一直显示当前阶段，结束后才收尾", () => {
    const streaming = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "还在推演",
            chapter: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "正在写",
            chapter: 3,
          },
        ]}
        streamingActive={true}
      />,
    )
    // 摘要行直接暴露「当前在做什么 + 最新一句思考」，不需要用户展开
    expect(streaming).toContain("正在写")
    expect(streaming).toContain("还在推演")

    const done = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "还在推演",
            chapter: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "正文来了",
            chapter: 3,
          },
        ]}
        streamingActive={false}
      />,
    )
    expect(done).toContain("思考完成")
  })

  test("步骤只来自真实 progress 事件：出现几步就显示几步，绝不编第 x/y 步", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "正在把这一章的原文交给写作模型",
            chapter: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "模型正在思考",
            chapter: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "模型正在往下写",
            chapter: 3,
          },
          {
            seq: 4,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "叶飞在紫竹林挥剑",
            chapter: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    expect(html).toContain("正在撰写正文")
    expect(html).toContain("读取本章原著")
    expect(html).toContain("推演剧情与冲突")
    expect(html).not.toMatch(/第\s*\d+\s*\/\s*\d+\s*步/)
  })

  test("运行中不渲染剧本正文：只呈现阶段标题变化与思考过程", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "模型正在往下写",
            chapter: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "叶飞握紧剑柄，想起师父临别前那句话。",
            chapter: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "【场景】紫竹林 清晨\n叶飞挥剑斩竹，汗如雨下。",
            chapter: 3,
          },
          {
            seq: 4,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: '{"summary":"实时渲染的剧情提炼","turn":"局势逆转"}',
            chapter: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    // 阶段标题 + 思考在
    expect(html).toContain("正在撰写正文")
    expect(html).toContain("叶飞握紧剑柄")
    // 剧本正文、产出卡片一律不在运行中出现（半截 JSON 也不许被解析上屏）
    expect(html).not.toContain("挥剑斩竹")
    expect(html).not.toContain("实时渲染的剧情提炼")
    expect(html).not.toContain("原著核心提炼")
    expect(html).not.toContain("90 秒节奏与章末钩子")
  })

  test("推理块不再伪装成「第 x/y 步」：没有任何假步骤与假进度", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "真实思考内容",
            chapter: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    expect(html).toContain("真实思考内容")
    expect(html).not.toMatch(/第\s*1\/3\s*步/)
    expect(html).not.toContain("原著拆解与戏剧潜流挖掘")
  })

  test("资产提取单步推演：清洗章节前缀且不出现两个重复标题，具备字数展示与可滚动视窗", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        isAssetExtract={true}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.assets,
            kind: "progress" as const,
            text: "第 1 章· 提取清单",
            chapter: 1,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.assets,
            kind: "thinking" as const,
            text: "凝气丹的material是天地灵草，需丹炉炼制，属于核心剧情道具...",
            chapter: 1,
          },
        ]}
        streamingActive={true}
      />,
    )

    // 标题清洗掉章节前缀，呈现标准进行时动作，绝不出现「正在第 1 章· 提取清单」
    expect(html).toContain("正在提取清单")
    expect(html).not.toContain("正在第 1 章· 提取清单")

    // 单步场景不出现内层重复的同名步骤标题（拒绝双 spinner 双标题）
    // 即外层有「正在提取清单」，内层不再塞一个「提取清单」
    const cleanMatches = html.match(/提取清单/g) ?? []
    expect(cleanMatches.length).toBe(1)

    // 完整思考内容与滚动容器
    expect(html).toContain("凝气丹的material是天地灵草")
    expect(html).toContain("max-h-72")
    expect(html).toContain("overflow-y-auto")

    // 行业实践：字数展示与复制
    expect(html).toContain("字")
    expect(html).toContain("复制思考")
  })

  test("完整思考内容保留与可滚动：长思考内容不被截断，完整呈现在滚动视窗中", () => {
    // 构造超过 260 字符甚至上千字的长思考文本
    const longThought = "推演角色动机与场景冲突。".repeat(30) + "终章伏笔已锁定。"
    expect(longThought.length).toBeGreaterThan(300)

    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: longThought,
            chapter: 1,
          },
        ]}
        streamingActive={true}
      />,
    )

    // 既不切片截断首尾，也具备独立滚动视口
    expect(html).toContain(longThought)
    expect(html).toContain("max-h-72")
    expect(html).toContain("overflow-y-auto")
  })

  test("阶段页签收敛顶栏：面板不再渲染第二套「1. 剧本创作 ➔ 2. 资产库 ➔ 3. 视听分镜」Tabs", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="source"
      />,
    )

    expect(html).not.toContain("1. 剧本创作")
    expect(html).not.toContain("2. 资产库")
    expect(html).not.toContain("3. 视听分镜")
    expect(html).not.toContain("本章原著")
  })

  test("钻取资产画廊：52px 顶栏 + 大画幅卡片，卡面不再承载编号与描述", () => {
    const mockAssets = {
      2: {
        items: [
          { name: "叶飞", kind: "character", role: "男主", purpose: "玄天宗杂役弟子，背负灭门血仇" },
          { name: "紫竹林", kind: "scene", purpose: "杂役峰练剑之地，清晨雾气弥漫" },
          { name: "断剑", kind: "prop", purpose: "残破古剑，内藏玄机" },
        ],
      },
    }

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        assetLists={mockAssets}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="assets"
        onOpenAssetManage={vi.fn()}
      />,
    )

    // 统一工作台：章节抽屉按阶段收起，资产工具条只保留筛选、搜索、去重与批量生图
    expect(html).toContain("章节列表")
    expect(html).toContain("批量生图 (3)")
    expect(html).not.toContain("本章状态与工具")
    expect(html).not.toContain("下一步：规划分镜")

    // 媒体优先：无图卡只展示类别图标与待生成，不把设定段落塞进画面
    expect(html).toContain("叶飞")
    expect(html).toContain("紫竹林")
    expect(html).toContain("断剑")
    expect(html).not.toContain("玄天宗杂役弟子，背负灭门血仇")
    expect(html).not.toContain("杂役峰练剑之地，清晨雾气弥漫")
    expect(html).not.toContain("残破古剑，内藏玄机")

    // 旧清单编辑/锁定链路已删除：资产页只保留只读展示与 v2 入口
    expect(html).not.toContain("添加资产")
    expect(html).not.toContain("编辑资产")
    expect(html).not.toContain("删除资产")
    expect(html).not.toContain("未锁定")
    expect(html).not.toContain("已锁定")
  })

  test("钻取视听分镜视图：逐镜呈现镜号、景别、运镜机位、时长与画面表演动作", async () => {
    const scriptText = `## 第 2 章 · 惊动四方
【场景】青云峰 紫竹林 · 日 · 外
【镜 1】全景 ｜ 缓推 ｜ 4s
【动作】清晨雾气笼罩紫竹林，叶飞手持断剑连续劈斩，剑鸣震耳。
【镜 2】特写 ｜ 固定 ｜ 4.5s
【动作】叶飞眼神凌厉，咬牙发力。
（心声）叶飞：只有一个月了！
【镜 3】中景 ｜ 拉镜 ｜ 5s
【动作】李长老飘然而至，面带惊色。
李长老：此子剑意惊人！
【章末钩子】暗处杀机已然逼近。`
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({
      ok: true,
      chapter: 2,
      script_content: scriptText,
    } as never)

    const { container } = render(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="storyboard"
      />,
    )
    await waitFor(() => expect(container.textContent).toContain("共 3 镜"))
    const html = container.textContent ?? ""

    expect(html).toContain("第 2 章 · 导演视听分镜表")
    expect(html).toContain("共 3 镜")
    expect(html).toContain("镜 1")
    expect(html).toContain("全景")
    expect(html).toContain("缓推")
    expect(html).toContain("4s")
    expect(html).toContain("清晨雾气笼罩紫竹林，叶飞手持断剑连续劈斩，剑鸣震耳。")
    expect(html).toContain("镜 2")
    expect(html).toContain("特写")
    expect(html).toContain("只有一个月了！")
    expect(html).toContain("镜 3")
    expect(html).toContain("李长老：")
    expect(html).toContain("此子剑意惊人！")
    expect(html).toContain("暗处杀机已然逼近。")
    // 「复制逐镜」按钮已删：与剧本复制同源（都是整段正稿），属冗余入口
    expect(html).not.toContain("复制逐镜")
  })

  test("章节列表页已下线：Master Table View 工具栏不再渲染", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningChapter={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
      />,
    )

    expect(html).not.toContain("外部往返")
    expect(html).not.toContain("剧本生成")
    expect(html).not.toContain("出片设置")
    expect(html).not.toContain("连出分镜")
  })

  test("分镜详情视图支持视频提示词编译与出片设置；连出分镜已删", async () => {
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({
      ok: true,
      chapter: 2,
      script_content:
        "## 第 2 章 · 惊动四方\n【场景】青云峰 紫竹林\n【镜 1】全景 ｜ 缓推 ｜ 4s\n【动作】清晨雾气笼罩紫竹林。",
    } as never)

    const { container } = render(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="storyboard"
        promptStatus={{ 2: "ok" }}
        segmentNotices={{
          2: {
            warnings: ["单镜头建议不超过 5 秒"],
            errors: [],
          },
        }}
      />,
    )
    await waitFor(() => expect(container.textContent).toContain("第 2 章 · 导演视听分镜表"))
    const html = container.textContent ?? ""

    expect(html).toContain("第 2 章 · 导演视听分镜表")
    // 冗余的「更多」菜单已清理；「连出分镜」批量按钮也已整体删除（逐章手动出 + 后台任务卡足够）
    expect(html).not.toContain("更多")
    expect(html).not.toContain("连出分镜")
    expect(html).toContain("分镜提示词已就绪")
    // 独立「重新编译提示词」按钮与菜单项均已删：编译由自动 ensure 负责，失败靠离开分镜 tab 再回来重试
    expect(html).not.toContain("重新编译提示词")
    expect(html).toContain("段长提醒 · 按当前出片模型")
    expect(html).toContain("单镜头建议不超过 5 秒")
  })

  test("补全入口已退役：预检提示仍展示，但不再出现付费补全按钮", async () => {
    vi.spyOn(api, "getStoryboardView").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "h3Segments").mockResolvedValue({ ok: true, chapter: 2, segments: [], count: 0, total_shots: 0, total_sec: 0 } as never)
    const view = render(
      <ChapterTablePanel
        dramaName="测试剧目" project="/test/project" chapters={mockChapters}
        selectedChapter={2} runningChapter={null} scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()} onStartChapter={vi.fn()} onUploadNovel={vi.fn()}
        initialDetailChapter={2} initialDetailTab="storyboard"
        promptBusy={{ 2: false }}
        promptPreflight={{ 2: {
          ok: true, chapter: 2, can_compile: false, readiness: "needs_completion",
          storyboard_missing: true, storyboard_file: "storyboard/ch-001.json", missing_fields: ["SEG-01.visual"],
          prompts_status: "missing", prompts_note: "", blockers: [], warnings: [],
        } }}
        promptNotices={{ 2: ["部分补全已保存", "资产未锁定；请先锁定资产清单"] }}
      />,
    )
    await waitFor(() => expect(view.container.textContent).toContain("部分补全已保存"))
    const html = view.container.textContent ?? ""
    expect(html).toContain("内容待补全")
    expect(html).toContain("校验与待处理项")
    expect(html).toContain("部分补全已保存")
    expect(html).toContain("资产未锁定；请先锁定资产清单")
    expect(html).not.toContain("不影响出片")
    expect(html).not.toContain("补全缺失内容（调用模型）")
    expect(html).not.toContain("正在补全…")
    // 首次编译由自动 ensure 负责：缺项/不可编译时不再出现一个“点了必 FAIL”的按钮。
    expect(html).not.toContain("生成/编译提示词")
    expect(html).not.toContain("先补全缺失内容")
  })

  test("自动编译：分镜 tab 输入变化后走 ensure，不再要求用户点首次编译", () => {
    const source = readFileSync(path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"), "utf8")
    const ensurePath = source.slice(source.indexOf("const runEnsurePrompts ="), source.indexOf("const runChain ="))
    expect(ensurePath).toContain("api.ensurePrompts(ep, project)")
    expect(ensurePath).toContain("result.preflight")
    expect(ensurePath).toContain("result.compiled")
    expect(ensurePath).not.toContain("api.compilePrompts")
    expect(source).toContain("onEnsurePrompts={runEnsurePrompts}")
    const panel = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterTablePanel.tsx"),
      "utf8",
    )
    expect(panel).toContain("onEnsurePrompts")
    expect(panel).toContain("autoCompileKeyRef")
    expect(panel).toContain("storyboardView.prompts_status === \"ok\"")
  })

  test("页面编排：旧补全与分场确认动作已删，自动 ensure 是唯一编译路径", () => {
    const source = readFileSync(path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"), "utf8")
    // 手动编译（runGeneratePrompts + api.compilePrompts）已整体删除：编译只由 ensure 驱动
    expect(source).not.toContain("runGeneratePrompts")
    expect(source).not.toContain("api.compilePrompts")
    expect(source).toContain("onEnsurePrompts={runEnsurePrompts}")
    // 旧引擎的付费补全、分场确认、未登记二次确认全部退役
    expect(source).not.toContain("runCompleteStoryboard")
    expect(source).not.toContain("completeStoryboard")
    expect(source).not.toContain("pendingCompletionEp")
    expect(source).not.toContain("sceneConfirm")
    expect(source).not.toContain("ackUnregisteredRef")
  })

  test("章节状态以服务端目录聚合字段为准：has_script 为真时恢复为已制作并可正常查看剧本", async () => {
    const chaptersWithPending: ChapterItem[] = [
      {
        num: 1,
        title: "初入玄天",
        chars: 2500,
        excerpt: "第一章正文...",
        // 服务端目录里 status 仍是 pending 的旧数据，但 has_script / done_chapters 已聚合出成稿
        status: "pending",
        chapter: 1,

        done_chapters: [1],
        has_script: true,
      },
    ]
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({
      ok: true,
      ep: 1,
      script_content: "【场景：紫竹林 - 日】\n少年挥剑。",
    } as never)

    const { container } = render(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={chaptersWithPending}
        selectedChapter={1}
        runningChapter={null}
        scriptStatus={{}}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="script"
      />,
    )
    await waitFor(() => expect(container.textContent).toContain("少年挥剑。"))
    const html = container.textContent ?? ""

    // 状态由顶栏承接；正文与复制按钮就位即代表 has_script 恢复成功
    expect(html).toContain("复制剧本")
    // 应展示剧本内容，而非“本章剧本尚未生成”
    expect(html).toContain("【场景：紫竹林 - 日】")
    expect(html).toContain("少年挥剑。")
    expect(html).not.toContain("本章剧本尚未生成")
  })

  test("改编剧本画布只随真实进行中标记挂出：停止后退回可再出发的视图", () => {
    const chapters: ChapterItem[] = [
      { num: 1, title: "初入玄天", chars: 2500, excerpt: "第一章正文...", status: "pending" },
    ]
    const detailProps = {
      dramaName: "测试剧目",
      project: "/test/project",
      chapters,
      selectedChapter: 1,
      onSelectChapter: vi.fn(),
      onStartChapter: vi.fn(),
      onUploadNovel: vi.fn(),
      onStop: vi.fn(),
      initialDetailChapter: 1,
      initialDetailTab: "script" as const,
    }

    const live = renderToString(
      <ChapterTablePanel
        {...detailProps}
        runningChapter={1}
        scriptStatus={{ 1: "running" }}
        streamingActive
      />,
    )
    // 画布挂出的真实标志：画布自身的「AI 正在撰写」加载文案（停止入口收敛顶栏）
    expect(live).toContain("AI 正在撰写第 1 章剧本…")

    // 点了停止、状态机收回 running 之后：画布必须整体退出，
    // 不能留着「正在写」的外壳让用户以为还在生成
    const stopped = renderToString(
      <ChapterTablePanel
        {...detailProps}
        runningChapter={null}
        scriptStatus={{}}
        streamingActive={false}
      />,
    )
    expect(stopped).not.toContain("AI 正在撰写第 1 章剧本…")
    expect(stopped).toContain("开始生成本章剧本")
  })

  test("停止入口只掐请求：进行中标记交给链级收尾与请求 finally 释放", () => {
    const source = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
      "utf8",
    )
    // 分镜连出队列已删，停止入口只剩 stopSingleChapter 一处
    const stopSingle = source.slice(
      source.indexOf("const stopSingleChapter ="),
      source.indexOf("const handleImported ="),
    )
    expect(stopSingle.length).toBeGreaterThan(0)
    expect(source).not.toContain("const stopStoryboardBatch =")

    // 停止就是停止：不能再 dispatch finished，否则 phase 被拨回确认态，
    // 「已停止」的反馈当场被「请确认」覆盖
    expect(stopSingle).not.toContain('type: "finished"')
    // 不再按 find-first 逐类补 reset：多章同时挂着时必然漏掉后面的章
    expect(stopSingle).not.toContain("storyboard_reset")
    expect(stopSingle).toContain('type: "cancelled"')
    // 硬停止：流计数直接归零，不靠逐层 endStream
    expect(stopSingle).toContain("streamDepthRef.current = 0")

    // 每轮请求在自己的 finally 里释放本章标记，换代早退也漏不掉
    expect(source).toContain('releaseChapterFlag("script", chapter.chapter)')
    expect(source).toContain('releaseChapterFlag("storyboard", chapter.chapter)')
  })

  test("画布展示判据收敛为单一派生量，运行中不再反写 forceCanvasEp", () => {
    const source = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterTablePanel.tsx"),
      "utf8",
    )
    // 三个阶段共用一个判据函数，头部工具栏与内容区口径同源
    expect(source).toContain("const showsCanvas")
    for (const flag of ["canvasScriptShown", "canvasAssetShown", "canvasStoryboardShown"]) {
      expect(source).toContain(`const ${flag} =`)
    }
    // 不得再出现散落的 forceCanvasEp OR 条件：那正是「停止后仍停在生成中」的成因
    expect(source).not.toMatch(/forceCanvasEp\?\.mode ===/)
    expect(source).not.toMatch(/setForceCanvasEp\(\{ chapter: (runningChapter|assetRunningEp|storyboardRunningEp)/)
    // forceCanvasEp 只剩一个语义：用户主动查看推演
    expect(source).toContain("只记录「用户主动要看推理过程」")
  })

  test("写剧本失败消息行内提供「重试本章剧本」按钮：默认可点击", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "error" as const,
            text: "模型连接超时，本章剧本没有写完",
          },
        ]}
        streamingActive={false}
        onRetryScript={() => {}}
      />,
    )

    expect(html).toContain("模型连接超时，本章剧本没有写完")
    expect(html).toContain("重试本章剧本")
    const buttons = html.match(/<button\b[^>]*>[\s\S]*?<\/button>/g) ?? []
    const retry = buttons.find((button) => button.includes("重试本章剧本"))
    expect(retry).toBeDefined()
    expect(retry!.includes('disabled=""')).toBe(false)
  })

  test("流式进行中「重试本章剧本」按钮禁用", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "error" as const,
            text: "模型连接超时，本章剧本没有写完",
          },
        ]}
        streamingActive={true}
        onRetryScript={() => {}}
      />,
    )

    const buttons = html.match(/<button\b[^>]*>[\s\S]*?<\/button>/g) ?? []
    const retry = buttons.find((button) => button.includes("重试本章剧本"))
    expect(retry).toBeDefined()
    expect(retry!.includes('disabled=""')).toBe(true)
  })

  test("未提供 onRetryScript 时不渲染重试按钮", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "error" as const,
            text: "模型连接超时，本章剧本没有写完",
          },
        ]}
        streamingActive={false}
      />,
    )

    expect(html).toContain("模型连接超时，本章剧本没有写完")
    expect(html).not.toContain("重试本章剧本")
  })

  test("资产提取失败消息不挂写剧本重试按钮", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.assets,
            kind: "error" as const,
            text: "资产清单提取失败",
          },
        ]}
        streamingActive={false}
        onRetryScript={() => {}}
      />,
    )

    expect(html).toContain("资产清单提取失败")
    expect(html).not.toContain("重试本章剧本")
  })

  test("失败一键重试链路：ChapterTablePanel 按当前失败章透传，NovelFlowPage 以失败状态为条件复用重写链路", () => {
    const panelSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterTablePanel.tsx"),
      "utf8",
    )
    expect(panelSource).toContain("onRetryScript")
    // 透传门：非运行中且当前章剧本确为 failed 才把回调交给画布
    expect(panelSource).toMatch(/scriptStatus\[currentEp\] === "failed"/)

    const pageSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
      "utf8",
    )
    expect(pageSource).toContain("onRetryScript")
    // 页面端以当前画布章节的失败状态为条件，按重写口径复用既有写剧本链路
    expect(pageSource).toContain("handleStartChapterScript(chapter, true)")
  })
})

describe("分镜卡双轨改造：中文审阅层 + 编译提示词层（即梦式）", () => {
  const panelSource = () => {
    const stageDir = "../components/onboarding/novel/stages"
    return [
      "../components/onboarding/novel/ChapterTablePanel.tsx",
      `${stageDir}/StoryboardWorkbench.tsx`,
      `${stageDir}/StoryboardSegmentCard.tsx`,
      `${stageDir}/StoryboardShotList.tsx`,
      `${stageDir}/StoryboardNotices.tsx`,
    ]
      .map((file) => readFileSync(path.resolve(import.meta.dirname, file), "utf8"))
      .join("\n")
  }

  test("分镜卡编辑草稿：台词行解析回结构化（心声/画外音/对白），空行跳过", () => {
    const parsed = parseDialogueText(`叶飞（心声）：一个月！只剩一个月！
柳依依（画外音）：沉哥哥，别冲动！
李长老：此子剑意惊人！

（无冒号的垃圾行不进）`)
    expect(parsed).toHaveLength(3)
    expect(parsed[0]).toEqual({ speaker: "叶飞", mode: "inner", emotion: "", line: "一个月！只剩一个月！" })
    expect(parsed[1]).toEqual({ speaker: "柳依依", mode: "voiceover", emotion: "", line: "沉哥哥，别冲动！" })
    expect(parsed[2]).toEqual({ speaker: "李长老", mode: "on_screen", emotion: "", line: "此子剑意惊人！" })

    // 情绪标注：心声带情绪 / 纯情绪（对白）两种写法都能解析
    const withEmotion = parseDialogueText(`叶飞（心声，压抑）：我命由我不由天！
柳依依（颤抖）：别冲动！`)
    expect(withEmotion[0]).toEqual({ speaker: "叶飞", mode: "inner", emotion: "压抑", line: "我命由我不由天！" })
    expect(withEmotion[1]).toEqual({ speaker: "柳依依", mode: "on_screen", emotion: "颤抖", line: "别冲动！" })

    expect(splitShotHeader("全景｜缓推｜4s")).toEqual({ size: "全景", move: "缓推" })
    expect(splitShotHeader("")).toEqual({ size: "中景", move: "固定机位" })
  })

  test("逐镜时长真源优先：保留原始秒数，缺失时不再按段均摊", () => {
    const source = panelSource()
    // 编辑表单的时长输入直读真源秒数（缺失显示空，由用户填写）
    expect(source).toContain("Number.isFinite(sh.dur_sec) ? sh.dur_sec")
    // 打开编辑器时缺失时长置 NaN，不按镜头数均摊把估算值当真源
    expect(source).toContain("不按镜头数均摊")
    expect(source).not.toContain("Math.round(seg.duration_sec / seg.shots.length)")
  })

  test("分镜卡编辑只对真源段开放：legacy 英文解析段（无 size 字段）不给编辑入口", () => {
    // 门禁在 StoryboardWorkbench 的唯一编辑入口（本段分镜头部铅笔）上执行
    const workbench = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/stages/StoryboardWorkbench.tsx"),
      "utf8",
    )
    expect(workbench).toContain("const hasCardSource = focusedSegment")
    // 门禁判据：真源段的 shots 带 size 字段，legacy 段只有 shot_id/text
    expect(workbench).toContain("(focusedSegment.shots[0] as any).size !== undefined")
    expect(workbench).toContain("disabled={!hasCardSource}")
    expect(workbench).toContain("编辑分镜卡")
  })

  test("手改稿（override）语义：徽章提示 + 手改保存带 track + 回到编译稿", () => {
    const source = panelSource()
    const inspector = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/StoryboardSegmentInspector.tsx"),
      "utf8",
    )
    // 提示词已迁入右检查器：手改稿徽章与草稿差异判据在那里
    expect(inspector).toContain("const isModified = prompt !== basePrompt")
    expect(inspector).toContain("手改稿")
    // 保存提示词按出片模型分轨（promptTrackOf：seedance25/20 中文协议 / h3 英文协议），并在发起时冻结
    expect(source).toContain(`const track = promptTrackOf(videoModel)`)
    expect(source).toContain("track,")
    // 手改稿清空 = 回到编译稿
    expect(source).toContain("回到编译稿")
  })

  test("首尾帧上传闭环：handleUploadSegmentFrame 绑定本段 frame_key，Fail-Before-Spend", () => {
    const source = panelSource()
    expect(source).toContain("handleUploadSegmentFrame")
    // frame_key 传本段 (currentEp, segId, kind)；尾帧上传也用本段 segId（上一段复用由后端 ref_plan 处理）
    expect(source).toContain("frameKey: { chapter: currentEp, segment: segId, kind }")
    // 解析不到段内唯一主体 look 时不发请求（口径同 resolveAssetImageTarget 的 Fail-Before-Spend）
    expect(source).toContain("subjectLookUids.length !== 1")
    // 上传成功后刷新资产缓存与分镜段（asset_deps 判鲜自动联动提示词徽标）
    expect(source).toContain("refreshAssetStage()")
    expect(source).toContain("void loadSegments(currentEp)")
  })

  test("保存分镜卡 → 真源更新 + 自动重编译；命中手改稿先确认再 force", () => {
    const source = panelSource()
    expect(source).toContain("api.updateSegmentCard")
    expect(source).toContain("force_clear_override: force")
    expect(source).toContain("res.needs_override_clear")
    expect(source).toContain("保存分镜卡将覆盖手改稿并重新编译")
  })

  test("API 客户端：updateSegmentCard 打到 /storyboard/update-segment-card，类型带真源字段", () => {
    const actions = readFileSync(path.resolve(import.meta.dirname, "../api/actions.ts"), "utf8")
    const client = readFileSync(path.resolve(import.meta.dirname, "../api/streaming.ts"), "utf8")
    expect(actions).toContain("/api/storyboard/update-segment-card")
    expect(client).toContain(`"ready" | "modified" | "stale"`)
    expect(client).toContain("dur_sec?: number")
    expect(client).toContain("soundscape_cn?: string")
  })

  test("文案对齐双轨架构：重新分镜确认与画布完成横幅说明中文卡与双语编译", () => {
    const workbench = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/stages/StoryboardWorkbench.tsx"),
      "utf8",
    )
    expect(workbench).toContain("重新拆解为中文分镜卡")
    expect(workbench).toContain("自动编译双语出片提示词")
    const canvas = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterScriptLiveCanvas.tsx"),
      "utf8",
    )
    expect(canvas).toContain("拆解规划第 ${num} 章中文分镜卡")
    expect(canvas).toContain("双语出片提示词已编译落盘")
  })

  test("推演画布改手动入口：重新分镜不再强制开画布，分镜运行中不接管内容区", () => {
    const source = panelSource()
    // 点击重新分镜只触发链路，不再 setForceCanvasEp 强开画布
    const regenHandler = source.slice(
      source.indexOf("const handleRegenerateAllStoryboard ="),
      source.indexOf("const isCurrentChapterScriptRunning ="),
    )
    expect(regenHandler).not.toContain("setForceCanvasEp")
    // 分镜画布判据 isRunning 传 false：流式正文=分镜卡草稿，与分段面板重复，运行中不接管
    const canvasCriterion = source.slice(
      source.indexOf("const canvasStoryboardShown = showsCanvas("),
      source.indexOf("// 复制原著与剧本与分镜"),
    )
    expect(canvasCriterion).toContain("false,")
    expect(canvasCriterion).toContain("isCurrentChapterStoryboardRunning ||")
    // 运行中提示条与工具栏手动入口都由分镜展示层承接
    const workbench = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/stages/StoryboardWorkbench.tsx"),
      "utf8",
    )
    expect(workbench).toContain("正在重新拆解本章中文分镜卡")
    expect(workbench).toContain("onShowCanvas")
    expect(workbench).toContain("onHideCanvas")
    // 跑完自动刷新分段面板（不退出 tab 也能看到新稿）
    expect(source).toContain("prevStoryboardRunningRef")
  })

  test("生成参数就地下拉：设置弹窗已移除，重新分镜紧邻补齐提示词", () => {
    const inspector = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/StoryboardSegmentInspector.tsx"),
      "utf8",
    )
    // 右侧检查器的生成参数直接渲染三个下拉，不再有「打开参数弹窗」入口
    expect(inspector).toContain("StoryboardParamsControls")
    expect(inspector).not.toContain("onOpenConfig")

    const workbench = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/stages/StoryboardWorkbench.tsx"),
      "utf8",
    )
    // 参数弹窗整体下线：组件引用与「分镜参数与重规划」标题都不得残留
    expect(workbench).not.toContain("StoryboardConfigDialog")
    expect(workbench).not.toContain("分镜参数与重规划")
    // 重新分镜紧跟在补齐提示词之后（同一工具条、同一组提示词落账入口）；
    // 组件上方的设计注释里也提到「重新分镜」，取最后一次出现即按钮本体
    const ensureIdx = workbench.indexOf("补齐提示词")
    const regenIdx = workbench.lastIndexOf("重新分镜")
    expect(ensureIdx).toBeGreaterThan(-1)
    expect(regenIdx).toBeGreaterThan(ensureIdx)
  })

  test("固定15秒编辑门禁：非尾段不合目标不保存，尾段按平台区间放行", async () => {
    const shots = [4, 4, 4].map((duration, index) => ({
      local_id: index + 1,
      header: `中景｜固定｜${duration}s`,
      description: `镜头 ${index + 1}`,
      dur_sec: duration,
      size: "中景",
      move: "固定",
    }))
    const segments = [1, 2].map((segmentId) => ({
      segment_id: segmentId,
      chapter: 2,
      duration_label: "12s",
      duration_sec: 12,
      shot_count: 3,
      full_prompt: "test prompt",
      shots,
    }))
    vi.spyOn(api, "getProjectFormat").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "getEpisodeScript").mockResolvedValue({
      ok: true,
      chapter: 2,
      script_content: "【镜 1】中景｜固定｜4s",
    } as never)
    vi.spyOn(api, "getStoryboardView").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "h3Segments").mockResolvedValue({
      ok: true,
      chapter: 2,
      segments,
      count: 2,
      total_shots: 6,
      total_sec: 24,
    } as never)
    const updateCard = vi.spyOn(api, "updateSegmentCard").mockResolvedValue({
      ok: true,
      segments,
    } as never)

    const view = render(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningChapter={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="storyboard"
        videoModel="seedance20"
        videoModelRule={{
          model: "seedance20",
          label: "Seedance 2.0",
          min_seconds: 4,
          max_seconds: 15,
          preferred_min_seconds: 4,
          preferred_max_seconds: 15,
          fragment_min_seconds: null,
          fragment_max_seconds: null,
          shot_min: 2,
          shot_max: 5,
          target_seconds: 15,
        }}
        segmentNotices={{
          2: {
            warnings: [],
            errors: ["段 1 镜头时长合计 12s，当前模型要求精确 15 秒"],
          },
        }}
      />,
    )

    // 默认进入导演台，首段镜头明细直接可见
    await waitFor(() => expect(view.getByText("本段分镜 (3 镜 · 12s)")).toBeTruthy())
    fireEvent.click(view.getAllByRole("button", { name: "编辑分镜卡" })[0])
    expect(view.getByText(/本段镜头合计：12 秒 · 目标：15 秒/)).toBeTruthy()
    expect(view.getByText("非尾段必须精确 15 秒")).toBeTruthy()
    const durationInputs = view.getAllByTitle("本镜时长（1.5~6 秒）")
    expect(durationInputs[0].getAttribute("min")).toBe("1.5")
    expect(durationInputs[0].getAttribute("max")).toBe("6")
    fireEvent.change(durationInputs[2], { target: { value: "5" } })
    expect(view.getByText(/非尾段合计 13 秒，必须精确 15 秒/)).toBeTruthy()
    fireEvent.click(view.getByRole("button", { name: /保存分镜卡/ }))
    expect(updateCard).not.toHaveBeenCalled()

    fireEvent.click(view.getByRole("button", { name: "取消" }))
    fireEvent.click(view.getByLabelText("第 2 段，12 秒，待生成"))
    await waitFor(() => expect(view.getByText("本段分镜 (3 镜 · 12s)")).toBeTruthy())
    fireEvent.click(view.getAllByRole("button", { name: "编辑分镜卡" })[0])
    expect(view.getByText("尾段 4~15 秒")).toBeTruthy()
    fireEvent.click(view.getByRole("button", { name: /保存分镜卡/ }))
    await waitFor(() => expect(updateCard).toHaveBeenCalledTimes(1))
    const savedCard = updateCard.mock.calls[0][0] as { shots: Array<{ dur_sec: number }> }
    expect(savedCard.shots.map((shot) => shot.dur_sec)).toEqual([4, 4, 4])
  })

  test("空分镜不冒充未规划：请求落地前只显示读取中，不弹付费生成入口", () => {
    const source = panelSource()
    const gate = source.indexOf("storyboardLoading || !storyboardSettled")
    const cta = source.indexOf("本章分镜与出片提示词尚未规划")
    expect(gate).toBeGreaterThan(-1)
    expect(cta).toBeGreaterThan(gate)
    expect(source).toContain("正在读取本章分镜")
  })

  test("已删除分段工作台顶部总览条幅与剪映草稿及成片导出按钮", () => {
    const source = panelSource()
    expect(source).not.toContain("· 导演分段视听与提示词工作台")
    expect(source).not.toContain("直出剪映草稿")
    expect(source).not.toContain("const handleExportJianying =")
    expect(source).not.toContain("const handleOpenDeliverFolder =")
  })
})

describe("ChapterTablePanel 章节异步状态隔离", () => {
  function deferred<T>() {
    let resolve!: (value: T) => void
    let reject!: (reason?: unknown) => void
    const promise = new Promise<T>((res, rej) => {
      resolve = res
      reject = rej
    })
    return { promise, resolve, reject }
  }

  function segmentFor(chapter: number, summary: string) {
    return {
      segment_id: 1,
      chapter,
      summary,
      full_prompt: `${summary}提示词`,
      seedance_prompt: `${summary}Seedance`,
      duration_label: "15s",
      duration_sec: 15,
      shot_count: 3,
      prompt_state: "ready" as const,
      shots: [5, 5, 5].map((duration, index) => ({
        local_id: index + 1,
        size: "中景",
        move: "固定",
        dur_sec: duration,
        description: summary,
        dialogue: "",
      })),
    }
  }

  function segmentsResponse(segment: ReturnType<typeof segmentFor>) {
    return {
      ok: true,
      chapter: segment.chapter,
      segments: [segment],
      count: 1,
      total_shots: 1,
      total_sec: 15,
    }
  }

  function renderRacePanel(chapter = 1, project = "/test/project") {
    const props = {
      dramaName: "测试剧目",
      project,
      chapters: mockChapters,
      selectedChapter: chapter,
      runningChapter: null,
      scriptStatus: { 1: "done" as const, 2: "done" as const },
      onSelectChapter: vi.fn(),
      onStartChapter: vi.fn(),
      onUploadNovel: vi.fn(),
      outlineOpen: false,
      videoModelRule: {
        model: "seedance20" as const,
        label: "Seedance 2.0",
        min_seconds: 4,
        max_seconds: 15,
        preferred_min_seconds: 4,
        preferred_max_seconds: 15,
        fragment_min_seconds: null,
        fragment_max_seconds: null,
        shot_min: 2,
        shot_max: 5,
        target_seconds: 15,
      },
    }
    const view = render(
      <ChapterTablePanel
        {...props}
        detailLocation={{ chapter, tab: "storyboard", view: "script" }}
      />,
    )
    return {
      ...view,
      selectChapter(nextChapter: number, nextProject = project) {
        view.rerender(
          <ChapterTablePanel
            {...props}
            project={nextProject}
            selectedChapter={nextChapter}
            detailLocation={{ chapter: nextChapter, tab: "storyboard", view: "script" }}
          />,
        )
      },
    }
  }

  beforeEach(() => {
    sessionStorage.clear()
    vi.spyOn(api, "getProjectFormat").mockResolvedValue({ ok: false } as never)
    vi.spyOn(api, "getEpisodeScript").mockImplementation(async (_project, chapter) => ({
      ok: true,
      chapter,
      script_content: `第 ${chapter} 章剧本`,
    }) as never)
    vi.spyOn(api, "getStoryboardView").mockResolvedValue({ ok: false } as never)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  test("父组件以 project + chapter 稳定 key 重挂载面板", () => {
    const source = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
      "utf8",
    )
    expect(source).toContain('key={`${project}:${detailLocation.chapter ?? "none"}`}')
  })

  test("A 章请求晚于 B 章返回：只保留 B 章分镜", async () => {
    const first = deferred<ReturnType<typeof segmentsResponse>>()
    const second = deferred<ReturnType<typeof segmentsResponse>>()
    const h3Segments = vi.spyOn(api, "h3Segments").mockImplementation((chapter) => (
      chapter === 1 ? first.promise : second.promise
    ) as never)
    const view = renderRacePanel(1)
    await waitFor(() => expect(h3Segments).toHaveBeenCalledWith(1, "/test/project"))

    view.selectChapter(2)
    await waitFor(() => expect(h3Segments).toHaveBeenCalledWith(2, "/test/project"))
    await act(async () => second.resolve(segmentsResponse(segmentFor(2, "第二章分镜"))))
    await waitFor(() => expect(view.getAllByText("第二章分镜")).toBeTruthy())

    await act(async () => first.resolve(segmentsResponse(segmentFor(1, "第一章旧分镜"))))
    expect(view.getAllByText("第二章分镜")).toBeTruthy()
    expect(view.queryAllByText("第一章旧分镜")).toHaveLength(0)
  })

  test("保存提示词中切章：旧响应不能覆盖新章编辑态", async () => {
    vi.spyOn(api, "h3Segments").mockImplementation(async (chapter) => (
      segmentsResponse(segmentFor(chapter, `第${chapter}章分镜`))
    ) as never)
    const saved = deferred<ReturnType<typeof segmentsResponse>>()
    const updatePrompt = vi.spyOn(api, "updateSegmentPrompt").mockReturnValue(saved.promise as never)
    const view = renderRacePanel(1)
    await waitFor(() => expect(view.getAllByText("第1章分镜")).toBeTruthy())
    await waitFor(() => expect(view.getByLabelText("本段提示词")).toBeTruthy())

    fireEvent.change(view.getByLabelText("本段提示词"), { target: { value: "第一章手改稿" } })
    fireEvent.click(view.getByRole("button", { name: "保存提示词" }))
    expect(updatePrompt).toHaveBeenCalledWith({
      chapter: 1,
      segment_id: 1,
      prompt: "第一章手改稿",
      track: "seedance",
      project: "/test/project",
    })

    view.selectChapter(2)
    await waitFor(() => expect(view.getAllByText("第2章分镜")).toBeTruthy())
    await waitFor(() => expect(view.getByLabelText("本段提示词")).toBeTruthy())
    expect((view.getByLabelText("本段提示词") as HTMLTextAreaElement).value).toBe("第2章分镜Seedance")
    await act(async () => saved.resolve(segmentsResponse({
      ...segmentFor(1, "第一章旧响应"),
      seedance_prompt: "第一章旧响应提示词",
    })))

    expect(view.getAllByText("第2章分镜")).toBeTruthy()
    expect(view.queryAllByText("第一章旧响应")).toHaveLength(0)
    expect((view.getByLabelText("本段提示词") as HTMLTextAreaElement).value).toBe("第2章分镜Seedance")
  })

  test("保存分镜卡中切章：冻结发起草稿且旧响应不能关闭新章编辑器", async () => {
    vi.spyOn(api, "h3Segments").mockImplementation(async (chapter) => (
      segmentsResponse(segmentFor(chapter, `第${chapter}章分镜`))
    ) as never)
    const saved = deferred<ReturnType<typeof segmentsResponse>>()
    const updateCard = vi.spyOn(api, "updateSegmentCard").mockReturnValue(saved.promise as never)
    const view = renderRacePanel(1)
    await waitFor(() => expect(view.getAllByText("第1章分镜")).toBeTruthy())

    fireEvent.click(view.getByRole("button", { name: "编辑分镜卡" }))
    fireEvent.change(view.getByPlaceholderText("本段核心情节与视听冲突一句话"), {
      target: { value: "发起时的第一章草稿" },
    })
    fireEvent.click(view.getByRole("button", { name: /保存分镜卡/ }))
    expect(updateCard).toHaveBeenCalledWith(expect.objectContaining({
      ep: 1,
      chapter: 1,
      project: "/test/project",
      summary_cn: "发起时的第一章草稿",
    }))

    view.selectChapter(2)
    await waitFor(() => expect(view.getAllByText("第2章分镜")).toBeTruthy())
    expect(view.queryByRole("dialog", { name: "编辑段 1 分镜卡" })).toBeNull()
    await act(async () => saved.resolve(segmentsResponse(segmentFor(1, "第一章旧卡片响应"))))
    expect(view.getAllByText("第2章分镜")).toBeTruthy()
    expect(view.queryAllByText("第一章旧卡片响应")).toHaveLength(0)
    expect(view.queryByRole("dialog", { name: "编辑段 1 分镜卡" })).toBeNull()
  })

  test("保存分镜卡冻结发起草稿：保存期间的新编辑不被旧响应清空", async () => {
    vi.spyOn(api, "h3Segments").mockImplementation(async (chapter) => (
      segmentsResponse(segmentFor(chapter, "第一章分镜"))
    ) as never)
    const saved = deferred<ReturnType<typeof segmentsResponse>>()
    const updateCard = vi.spyOn(api, "updateSegmentCard").mockReturnValue(saved.promise as never)
    const view = renderRacePanel(1)
    await waitFor(() => expect(view.getAllByText("第一章分镜")).toBeTruthy())

    fireEvent.click(view.getByRole("button", { name: "编辑分镜卡" }))
    const summaryInput = view.getByPlaceholderText("本段核心情节与视听冲突一句话")
    fireEvent.change(summaryInput, { target: { value: "发起时的草稿" } })
    fireEvent.click(view.getByRole("button", { name: /保存分镜卡/ }))
    fireEvent.change(summaryInput, { target: { value: "保存期间的新草稿" } })
    expect(updateCard).toHaveBeenCalledWith(expect.objectContaining({ summary_cn: "发起时的草稿" }))

    await act(async () => saved.resolve(segmentsResponse(segmentFor(1, "服务器保存的草稿"))))
    await waitFor(() => expect(view.getAllByText("服务器保存的草稿")).toBeTruthy())
    expect(view.getByRole("dialog", { name: "编辑段 1 分镜卡" })).toBeTruthy()
    expect((view.getByPlaceholderText("本段核心情节与视听冲突一句话") as HTMLTextAreaElement).value)
      .toBe("保存期间的新草稿")
  })

  test("快速 A→B→A：最后发出的 A 请求获胜，旧 A 与 B 均不覆盖", async () => {
    const requests: Array<ReturnType<typeof deferred<ReturnType<typeof segmentsResponse>>>> = []
    const h3Segments = vi.spyOn(api, "h3Segments").mockImplementation((() => {
      const request = deferred<ReturnType<typeof segmentsResponse>>()
      requests.push(request)
      return request.promise
    }) as never)
    const view = renderRacePanel(1)
    await waitFor(() => expect(requests).toHaveLength(1))
    view.selectChapter(2)
    await waitFor(() => expect(requests).toHaveLength(2))
    view.selectChapter(1)
    await waitFor(() => expect(requests).toHaveLength(3))
    expect(h3Segments.mock.calls.map(([chapter]) => chapter)).toEqual([1, 2, 1])

    await act(async () => requests[2].resolve(segmentsResponse(segmentFor(1, "第一章最新分镜"))))
    await waitFor(() => expect(view.getAllByText("第一章最新分镜")).toBeTruthy())
    await act(async () => {
      requests[1].resolve(segmentsResponse(segmentFor(2, "第二章分镜")))
      requests[0].resolve(segmentsResponse(segmentFor(1, "第一章最早分镜")))
    })
    expect(view.getAllByText("第一章最新分镜")).toBeTruthy()
    expect(view.queryAllByText("第二章分镜")).toHaveLength(0)
    expect(view.queryAllByText("第一章最早分镜")).toHaveLength(0)
  })

  test("同章号换项目：旧项目响应不能覆盖新项目", async () => {
    const oldProject = deferred<ReturnType<typeof segmentsResponse>>()
    const newProject = deferred<ReturnType<typeof segmentsResponse>>()
    const h3Segments = vi.spyOn(api, "h3Segments").mockImplementation((_chapter, project) => (
      project === "/test/old" ? oldProject.promise : newProject.promise
    ) as never)
    const view = renderRacePanel(1, "/test/old")
    await waitFor(() => expect(h3Segments).toHaveBeenCalledWith(1, "/test/old"))
    view.selectChapter(1, "/test/new")
    await waitFor(() => expect(h3Segments).toHaveBeenCalledWith(1, "/test/new"))

    await act(async () => newProject.resolve(segmentsResponse(segmentFor(1, "新项目分镜"))))
    await waitFor(() => expect(view.getAllByText("新项目分镜")).toBeTruthy())
    await act(async () => oldProject.resolve(segmentsResponse(segmentFor(1, "旧项目分镜"))))
    expect(view.getAllByText("新项目分镜")).toBeTruthy()
    expect(view.queryAllByText("旧项目分镜")).toHaveLength(0)
  })

  test("旧章错误请求晚到：不清除新章分镜或读取状态", async () => {
    const first = deferred<ReturnType<typeof segmentsResponse>>()
    vi.spyOn(api, "h3Segments").mockImplementation((chapter) => (
      chapter === 1
        ? first.promise
        : Promise.resolve(segmentsResponse(segmentFor(2, "第二章分镜")))
    ) as never)
    const view = renderRacePanel(1)
    await waitFor(() => expect(api.h3Segments).toHaveBeenCalledWith(1, "/test/project"))
    view.selectChapter(2)
    await waitFor(() => expect(view.getAllByText("第二章分镜")).toBeTruthy())

    await act(async () => first.reject(new Error("第一章请求失败")))
    expect(view.getAllByText("第二章分镜")).toBeTruthy()
    expect(view.queryByText("正在读取本章分镜")).toBeNull()
  })
})
