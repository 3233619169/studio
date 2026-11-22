import { readFileSync } from "node:fs"
import path from "node:path"
import * as React from "react"
import { renderToString } from "react-dom/server"
import { describe, expect, test, vi } from "vitest"

import type { ChapterItem } from "@/types"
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
    episode: 2,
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
        runningEp={null}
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

  test("章节表格呈现：每一章一行，展示章号、标题、字数与状态", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningEp={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
      />,
    )

    // 表头
    expect(html).toContain("章号")
    expect(html).toContain("章节标题")
    expect(html).toContain("字数")
    expect(html).toContain("状态")
    expect(html).toContain("操作")

    // 第一章（待开始）
    expect(html).toContain("第 1 章")
    expect(html).toContain("初入江湖")
    expect(html).toContain("2,850 字")
    expect(html).toContain("待开始")
    expect(html).toContain("开始")

    // 第二章（已生成）
    expect(html).toContain("第 2 章")
    expect(html).toContain("惊动四方")
    expect(html).toContain("3,100 字")
    expect(html).toContain("已生成剧本")
    expect(html).toContain("查看剧本")

    // 第三章（生成中）
    expect(html).toContain("第 3 章")
    expect(html).toContain("神秘古戒")
    expect(html).toContain("2,400 字")
    expect(html).toContain("正在写剧本")

    // 顶部统计与选中开始按钮
    expect(html).toMatch(/共\s*(?:<!-- -->)?\s*3\s*(?:<!-- -->)?\s*章/)
    expect(html).toMatch(/选中开始.*第\s*1\s*章/)
    expect(html).toContain("重新上传")
  })

  test("序章特殊处理：num 为 0 时显示为「序章」", () => {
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
        runningEp={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}
      />,
    )

    expect(html).toContain("序章")
    expect(html).toContain("千年前的浩劫")
    expect(html).toContain("1,500 字")
  })

  test("钻取剧本创作（原著视图）：展示返回章节列表按钮、章节标题、字数、正文摘要与复制按钮", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningEp={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="source"
      />,
    )

    // 顶部导航与章节信息
    expect(html).toContain("返回章节列表")
    expect(html).toMatch(/第\s*1\s*章.*初入江湖/)
    expect(html).toContain("2,850 字")

    // 三阶段步进器：原著并入「1. 剧本创作」，不再有独立原著 tab
    expect(html).toContain("1. 剧本创作")
    expect(html).toContain("2. 资产库")
    expect(html).toContain("3. 视听分镜")

    // 原著视图内容头与正文内容
    expect(html).toContain("原著正文")
    expect(html).toContain("复制原文")
    expect(html).toContain("少年踏入青云门，山门前立着一块巨大的问仙石……")
    expect(html).toContain("以此章写剧本")
  })

  test("钻取改编剧本详情视图（已生成剧本）：展示剧本正文结构、字数、重新生成与复制剧本按钮", () => {
    const mockEpisodes = [
      {
        ep: 2,
        title: "第 2 集 · 惊动四方",
        text: "## 第 2 集 · 惊动四方\n【场景】青云峰 大殿 日内\n李长老：此子根骨奇佳，当入我门下！\n【集末钩子】天空忽然乌云密布，雷声阵阵。",

        chars: 88,
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningEp={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        reviewEpisodes={mockEpisodes}
        initialDetailChapter={2}
        initialDetailTab="script"
      />,
    )

    expect(html).toContain("返回章节列表")
    expect(html).toMatch(/第\s*2\s*章.*惊动四方/)
    expect(html).toContain("已生成剧本")
    expect(html).toContain("短剧正稿")
    expect(html).toContain("复制剧本")
    expect(html).toContain("重新生成")

    // 检查剧本行渲染（对白拆为角色名 + 台词两个文本节点）
    expect(html).toContain("第 2 集 · 惊动四方")
    expect(html).toContain("【场景】青云峰 大殿 日内")
    expect(html).toContain("李长老：")
    expect(html).toContain("此子根骨奇佳，当入我门下！")
    expect(html).toContain("【集末钩子】天空忽然乌云密布，雷声阵阵。")
  })

  test("钻取改编剧本详情视图（未生成剧本）：展示引导空态与开始生成本章剧本按钮", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningEp={null}
        scriptStatus={{ 1: "pending" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="script"
      />,
    )

    expect(html).toContain("返回章节列表")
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
        runningEp={3}
        scriptStatus={{ 3: "running" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={3}
        initialDetailTab="script"
      />,
    )

    expect(html).toContain("返回章节列表")
    expect(html).toContain("AI Agent 剧本撰写中")
    expect(html).toContain("AI 正在撰写第 3 集剧本…")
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
        text: "正在构思本集戏剧冲突，锁定叶飞突破修为的关键时刻...",
        ep: 3,
      },
      {
        seq: 2,
        skill: FLOW_SKILLS.writer_script,
        kind: "text" as const,
        text: "【场景】紫竹林 清晨\n叶飞挥剑斩竹，汗如雨下。\n叶飞：（咬牙）只剩一个月了！",
        ep: 3,
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={3}
        runningEp={3}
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

    expect(html).toContain("实时流式撰写中")
    expect(html).toContain("正在构思本集戏剧冲突")
    expect(html).toContain("drama-cursor-blink")
  })

  test("推理块只吃本集本技能：别集与别技能的思考不会串台", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[2]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "第 2 集的旧思考",
            ep: 2,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.assets,
            kind: "thinking" as const,
            text: "资产技能的思考",
            ep: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "第 3 集本集思考",
            ep: 3,
          },
          {
            seq: 4,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "【场景】深夜书房",
            ep: 3,
          },
        ]}
        streamingActive={false}
      />,
    )

    expect(html).toContain("第 3 集本集思考")
    expect(html).not.toContain("第 2 集的旧思考")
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
            ep: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "上一轮正文",
            ep: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "本轮的思考",
            ep: 3,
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
            ep: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "正在写",
            ep: 3,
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
            ep: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "正文来了",
            ep: 3,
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
            text: "正在把这一集的原文交给写作模型",
            ep: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "模型正在思考",
            ep: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "progress" as const,
            text: "模型正在往下写",
            ep: 3,
          },
          {
            seq: 4,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "叶飞在紫竹林挥剑",
            ep: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    expect(html).toContain("正在撰写正文")
    expect(html).toContain("读取本集原著")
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
            ep: 3,
          },
          {
            seq: 2,
            skill: FLOW_SKILLS.writer_script,
            kind: "thinking" as const,
            text: "叶飞握紧剑柄，想起师父临别前那句话。",
            ep: 3,
          },
          {
            seq: 3,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: "【场景】紫竹林 清晨\n叶飞挥剑斩竹，汗如雨下。",
            ep: 3,
          },
          {
            seq: 4,
            skill: FLOW_SKILLS.writer_script,
            kind: "text" as const,
            text: '{"summary":"实时渲染的剧情提炼","turn":"局势逆转"}',
            ep: 3,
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
    expect(html).not.toContain("90 秒节奏与集末钩子")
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
            ep: 3,
          },
        ]}
        streamingActive={true}
      />,
    )

    expect(html).toContain("真实思考内容")
    expect(html).not.toMatch(/第\s*1\/3\s*步/)
    expect(html).not.toContain("原著拆解与戏剧潜流挖掘")
  })

  test("三阶段流程步进器：完整呈现 1. 剧本创作（含原著对照） ➔ 2. 资产库 ➔ 3. 视听分镜", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningEp={null}
        scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="source"
      />,
    )

    expect(html).toContain("1. 剧本创作")
    expect(html).toContain("2. 资产库")
    expect(html).toContain("3. 视听分镜")
    expect(html).not.toContain("本章原著")
  })

  test("钻取资产提炼视图：呈现角色、场景、道具卡片与管理资产操作", () => {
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
        runningEp={null}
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

    expect(html).toContain("第 2 集 · 资产清单")
    expect(html).toContain("共 3 项")
    expect(html).toContain("叶飞")
    expect(html).toContain("玄天宗杂役弟子，背负灭门血仇")
    expect(html).toContain("紫竹林")
    expect(html).toContain("杂役峰练剑之地，清晨雾气弥漫")
    expect(html).toContain("断剑")
    expect(html).toContain("残破古剑，内藏玄机")
    expect(html).toContain("管理资产")
    expect(html).toContain("下一步：规划分镜")
  })

  test("钻取视听分镜视图：逐镜呈现镜号、景别、运镜机位、时长与画面表演动作", () => {
    const mockEpisodes = [
      {
        ep: 2,
        title: "第 2 集 · 惊动四方",
        text: `## 第 2 集 · 惊动四方
【场景】青云峰 紫竹林 · 日 · 外
【镜 1】全景 ｜ 缓推 ｜ 4s
【动作】清晨雾气笼罩紫竹林，叶飞手持断剑连续劈斩，剑鸣震耳。
【镜 2】特写 ｜ 固定 ｜ 4.5s
【动作】叶飞眼神凌厉，咬牙发力。
（心声）叶飞：只有一个月了！
【镜 3】中景 ｜ 拉镜 ｜ 5s
【动作】李长老飘然而至，面带惊色。
李长老：此子剑意惊人！
【集末钩子】暗处杀机已然逼近。`,

        chars: 180,
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningEp={null}
        scriptStatus={{ 2: "done" }}
        reviewEpisodes={mockEpisodes}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={2}
        initialDetailTab="storyboard"
      />,
    )

    expect(html).toContain("第 2 集 · 导演视听分镜表")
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

  test("Master Table View 保持表格级纯净，移除分镜专用按钮与剧本生成", () => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={1}
        runningEp={null}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onViewScript={vi.fn()}
        onUploadNovel={vi.fn()}

        onOpenExternal={vi.fn()}
      />,
    )

    expect(html).toContain("外部往返")
    expect(html).not.toContain("剧本生成")
    expect(html).not.toContain("出片设置")
    expect(html).not.toContain("连出分镜")
  })

  test("分镜详情视图支持视频提示词编译与出片设置；连出分镜已删", () => {
    const mockEpisodes = [
      {
        ep: 2,
        title: "第 2 集 · 惊动四方",
        text: `## 第 2 集 · 惊动四方
【场景】青云峰 紫竹林
【镜 1】全景 ｜ 缓推 ｜ 4s
【动作】清晨雾气笼罩紫竹林。`,

        chars: 100,
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={mockChapters}
        selectedChapter={2}
        runningEp={null}
        scriptStatus={{ 2: "done" }}
        reviewEpisodes={mockEpisodes}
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

    expect(html).toContain("第 2 集 · 导演视听分镜表")
    // 冗余的「更多」菜单已清理；「连出分镜」批量按钮也已整体删除（逐集手动出 + 后台任务卡足够）
    expect(html).not.toContain("更多")
    expect(html).not.toContain("连出分镜")
    expect(html).toContain("分镜提示词已就绪")
    // 独立「重新编译提示词」按钮与菜单项均已删：编译由自动 ensure 负责，失败靠离开分镜 tab 再回来重试
    expect(html).not.toContain("重新编译提示词")
    expect(html).toContain("段长提醒 · 按当前出片模型")
    expect(html).toContain("单镜头建议不超过 5 秒")
  })

  test.each([false, true])("缺项时补全入口可用；首次编译不再需要手动按钮（busy=%s）", (busy) => {
    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目" project="/test/project" chapters={mockChapters}
        selectedChapter={2} runningEp={null} scriptStatus={{ 2: "done" }}
        onSelectChapter={vi.fn()} onStartChapter={vi.fn()} onUploadNovel={vi.fn()}
        initialDetailChapter={2} initialDetailTab="storyboard"
        onCompleteStoryboard={vi.fn()}
        promptBusy={{ 2: busy }} completionEp={busy ? 2 : null}
        promptPreflight={{ 2: {
          ok: true, ep: 2, can_compile: false, can_complete: true, readiness: "needs_completion",
          model_missing: true, model_file: "h3.model.json", missing_fields: ["SEG-01.visual"],
          prompts_status: "missing", prompts_note: "", blockers: [], warnings: [],
        } }}
        promptNotices={{ 2: ["部分补全已保存", "资产未锁定；请先锁定资产清单"] }}
      />,
    )
    expect(html).toContain("内容待补全")
    expect(html).toContain("校验与待处理项")
    expect(html).toContain("部分补全已保存")
    expect(html).toContain("资产未锁定；请先锁定资产清单")
    expect(html).not.toContain("不影响出片")
    const buttons = html.match(/<button\b[^>]*>[\s\S]*?<\/button>/g) ?? []
    const complete = buttons.find((button) => button.includes(busy ? "正在补全…" : "补全缺失内容（调用模型）"))
    expect(complete).toBeDefined()
    expect(complete!.includes('disabled=""')).toBe(busy)
    // 首次编译由自动 ensure 负责：缺项/不可编译时不再出现一个“点了必 FAIL”的按钮。
    expect(html).not.toContain("生成/编译提示词")
    expect(html).not.toContain("先补全缺失内容")
  })

  test("自动编译：分镜 tab 输入变化后走 ensure，不再要求用户点首次编译", () => {
    const source = readFileSync(path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"), "utf8")
    const ensurePath = source.slice(source.indexOf("const runEnsurePrompts ="), source.indexOf("const runRebuildStoryboardModel ="))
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

  test("页面编排：手动编译入口已删，自动 ensure 是唯一编译路径", () => {
    const source = readFileSync(path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"), "utf8")
    // 手动编译（runGeneratePrompts + api.compilePrompts）已整体删除：编译只由 ensure 驱动
    expect(source).not.toContain("runGeneratePrompts")
    expect(source).not.toContain("api.compilePrompts")
    expect(source).toContain("onEnsurePrompts={runEnsurePrompts}")
    const completion = source.slice(source.indexOf("const runCompleteStoryboard ="), source.indexOf("const confirmSceneGate"))
    expect(completion).toContain("llm.run((request) => api.completeStoryboard(ep, project, request))")
    expect(completion).toContain("error.status === 422")
    expect(completion).toContain("storyboardCompletionOf(error.body)")
    expect(completion).toContain("api.preflightPrompts(ep, project)")
    expect(completion).toContain("promptScopeRef.current === scope")
    expect(completion).not.toContain("storyboard_done")
    expect(completion).not.toContain("compilePrompts")
    expect(source).toMatch(/<ConfirmDialog\s+open=\{pendingCompletionEp !== null\}/)
    expect(source).toContain("description={STORYBOARD_COMPLETION_CONFIRMATION}")
    expect(source).toContain("promptBusyRef.current = {}")
    expect(source).toContain("setPendingCompletionEp(null)")
  })

  test("当 chapters 中 status 为 pending 但 reviewEpisodes 存在剧本正稿时，章节状态自动恢复为已制作且可正常查看剧本", () => {
    const chaptersWithPending: ChapterItem[] = [
      { num: 1, title: "初入玄天", chars: 2500, excerpt: "第一章正文...", status: "pending" },
    ]
    const reviewEpisodesWithText = [
      {
        ep: 1,
        title: "第 1 集 · 初入玄天",
        text: "【场景：紫竹林 - 日】\n少年挥剑。",

        chars: 100,
      },
    ]

    const html = renderToString(
      <ChapterTablePanel
        dramaName="测试剧目"
        project="/test/project"
        chapters={chaptersWithPending}
        selectedChapter={1}
        runningEp={null}
        scriptStatus={{}}
        reviewEpisodes={reviewEpisodesWithText}
        onSelectChapter={vi.fn()}
        onStartChapter={vi.fn()}
        onUploadNovel={vi.fn()}
        initialDetailChapter={1}
        initialDetailTab="script"
      />,
    )

    // 状态应正确被判定为已生成剧本（done）
    expect(html).toContain("已生成剧本")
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
        runningEp={1}
        scriptStatus={{ 1: "running" }}
        streamingActive
      />,
    )
    expect(live).toContain("停止生成")

    // 点了停止、状态机收回 running 之后：画布必须整体退出，
    // 不能留着「正在写」的外壳让用户以为还在生成
    const stopped = renderToString(
      <ChapterTablePanel
        {...detailProps}
        runningEp={null}
        scriptStatus={{}}
        streamingActive={false}
      />,
    )
    expect(stopped).not.toContain("停止生成")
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
    // 不再按 find-first 逐类补 reset：多集同时挂着时必然漏掉后面的集
    expect(stopSingle).not.toContain("storyboard_reset")
    expect(stopSingle).toContain('type: "cancelled"')
    // 硬停止：流计数直接归零，不靠逐层 endStream
    expect(stopSingle).toContain("streamDepthRef.current = 0")

    // 每轮请求在自己的 finally 里释放本集标记，换代早退也漏不掉
    expect(source).toContain('releaseEpisodeFlag("script", episode.ep)')
    expect(source).toContain('releaseEpisodeFlag("storyboard", episode.ep)')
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
    expect(source).not.toMatch(/setForceCanvasEp\(\{ ep: (runningEp|assetRunningEp|storyboardRunningEp)/)
    // forceCanvasEp 只剩一个语义：用户主动查看推演
    expect(source).toContain("只记录「用户主动要看推理过程」")
  })

  test("写剧本失败消息行内提供「重试本集剧本」按钮：默认可点击", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "error" as const,
            text: "模型连接超时，本集剧本没有写完",
          },
        ]}
        streamingActive={false}
        onRetryScript={() => {}}
      />,
    )

    expect(html).toContain("模型连接超时，本集剧本没有写完")
    expect(html).toContain("重试本集剧本")
    const buttons = html.match(/<button\b[^>]*>[\s\S]*?<\/button>/g) ?? []
    const retry = buttons.find((button) => button.includes("重试本集剧本"))
    expect(retry).toBeDefined()
    expect(retry!.includes('disabled=""')).toBe(false)
  })

  test("流式进行中「重试本集剧本」按钮禁用", () => {
    const html = renderToString(
      <ChapterScriptLiveCanvas
        chapter={mockChapters[0]}
        streamMessages={[
          {
            seq: 1,
            skill: FLOW_SKILLS.writer_script,
            kind: "error" as const,
            text: "模型连接超时，本集剧本没有写完",
          },
        ]}
        streamingActive={true}
        onRetryScript={() => {}}
      />,
    )

    const buttons = html.match(/<button\b[^>]*>[\s\S]*?<\/button>/g) ?? []
    const retry = buttons.find((button) => button.includes("重试本集剧本"))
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
            text: "模型连接超时，本集剧本没有写完",
          },
        ]}
        streamingActive={false}
      />,
    )

    expect(html).toContain("模型连接超时，本集剧本没有写完")
    expect(html).not.toContain("重试本集剧本")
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
    expect(html).not.toContain("重试本集剧本")
  })

  test("失败一键重试链路：ChapterTablePanel 按当前失败集透传，NovelFlowPage 以失败状态为条件复用重写链路", () => {
    const panelSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterTablePanel.tsx"),
      "utf8",
    )
    expect(panelSource).toContain("onRetryScript")
    // 透传门：非运行中且当前集剧本确为 failed 才把回调交给画布
    expect(panelSource).toMatch(/scriptStatus\[currentEp\] === "failed"/)

    const pageSource = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/NovelFlowPage.tsx"),
      "utf8",
    )
    expect(pageSource).toContain("onRetryScript")
    // 页面端以当前画布章节的失败状态为条件，按重写口径复用既有写剧本链路
    expect(pageSource).toContain("handleStartChapterScript(chapter, true, failedEp.ep)")
  })
})

describe("分镜卡双轨改造：中文审阅层 + 编译提示词层（即梦式）", () => {
  const panelSource = () =>
    readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterTablePanel.tsx"),
      "utf8",
    )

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

  test("逐镜时长真源优先：sh.dur_sec 存在时不再按段均摊兜底", () => {
    const source = panelSource()
    expect(source).toContain("const shotDur = sh.dur_sec")
    expect(source).toContain("? Math.round(sh.dur_sec)")
  })

  test("分镜卡编辑只对真源段开放：legacy 英文解析段（无 size 字段）不给编辑入口", () => {
    const source = panelSource()
    expect(source).toContain("const hasCardSource = Boolean(")
    // 门禁判据：真源段的 shots 带 size 字段，legacy 段只有 shot_id/text
    expect(source).toContain("(seg.shots[0] as any).size !== undefined")
    expect(source).toContain("编辑分镜卡")
  })

  test("手改稿（override）语义：徽章提示 + 手改保存带 track + 回到编译稿", () => {
    const source = panelSource()
    expect(source).toContain(`seg.prompt_state === "modified"`)
    expect(source).toContain("手改稿 · 与分镜卡不同步")
    // 保存提示词按出片模型分轨（Seedance 中文协议 / H3 英文协议）
    expect(source).toContain(`track: videoModel === "seedance20" ? "seedance" : "h3"`)
    // 手改稿清空 = 回到编译稿
    expect(source).toContain("回到编译稿")
  })

  test("保存分镜卡 → 真源更新 + 自动重编译；命中手改稿先确认再 force", () => {
    const source = panelSource()
    expect(source).toContain("api.updateSegmentCard")
    expect(source).toContain("force_clear_override: force")
    expect(source).toContain("res.needs_override_clear")
    expect(source).toContain("保存分镜卡将覆盖手改稿并重新编译")
  })

  test("API 客户端：updateSegmentCard 打到 /storyboard/update-segment-card，类型带真源字段", () => {
    const client = readFileSync(path.resolve(import.meta.dirname, "../api/client.ts"), "utf8")
    expect(client).toContain("/storyboard/update-segment-card")
    expect(client).toContain(`"ready" | "modified" | "stale"`)
    expect(client).toContain("dur_sec?: number")
    expect(client).toContain("soundscape_cn?: string")
  })

  test("文案对齐双轨架构：重新分镜确认与画布完成横幅说明中文卡与双语编译", () => {
    const source = panelSource()
    expect(source).toContain("重新拆解为中文分镜卡")
    expect(source).toContain("自动编译双语出片提示词")
    const canvas = readFileSync(
      path.resolve(import.meta.dirname, "../components/onboarding/novel/ChapterScriptLiveCanvas.tsx"),
      "utf8",
    )
    expect(canvas).toContain("拆解规划第 ${num} 集中文分镜卡")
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
    // 运行中提示条 + 工具栏手动入口（查看推演 / 查看正文）
    expect(source).toContain("正在重新拆解本集中文分镜卡")
    expect(source).toContain("查看推演")
    expect(source).toContain("查看正文")
    // 跑完自动刷新分段面板（不退出 tab 也能看到新稿）
    expect(source).toContain("prevStoryboardRunningRef")
  })

  test("已删除分段工作台顶部总览条幅与剪映草稿及成片导出按钮", () => {
    const source = panelSource()
    expect(source).not.toContain("第 {currentEp} 集 · 导演分段视听与提示词工作台")
    expect(source).not.toContain("直出剪映草稿")
    expect(source).not.toContain("const handleExportJianying =")
    expect(source).not.toContain("const handleOpenDeliverFolder =")
  })
})
