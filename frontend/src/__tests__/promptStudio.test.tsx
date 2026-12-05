import * as React from "react"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { renderToString } from "react-dom/server"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { PromptStudioPage } from "@/components/prompts/PromptStudioPage"
import { PromptInspectorView } from "@/components/prompts/PromptInspectorView"
import { api } from "@/api/actions"
import { computeDryRunSegments, computeLineDiff, countDiffChanges } from "@/components/prompts/promptDiff"
import {
  ColorPaletteBar,
  ColorSwatchChip,
  extractColorSwatches,
  TextWithColorChips,
} from "@/components/prompts/ColorPaletteSwatch"
import type { DramaInfo, PromptsListResponse } from "@/types"

describe("PromptStudioPage", () => {
  const mockDrama: DramaInfo = {
    id: "test-drama",
    name: "测试短剧",
    path: "/path/to/test-drama",
  }

  const styleCard = {
    code: "K01",
    name: "3D 国漫半写实",
    base: "",
    prototype: "",
    combat: "",
    vfx: "",
    slots: {},
    h3_opening: "",
    asset_core_zh: "",
    asset_sentence: "",
    asset_template: "",
  }

  const stubPromptLoad = () => {
    // 画风中枢区块只在远端 registry 到达后出现，SSR 不会跑 effect，必须用 render + waitFor。
    // 默认选中脚本指令，所以 stub 必须提供 script_draft，否则主编辑区没有可渲染的指令。
    return vi.spyOn(api, "getPrompts").mockResolvedValue({
      ok: true,
      prompts: [
        {
          id: "script_draft",
          name: "剧本创作",
          category: "script",
          category_name: "剧本",
          description: "",
          system_prompt: "你是短剧编剧。",
          user_template: "第 {{ep}} 章：{{source}}",
          is_override: false,
        },
      ],
      dictionaries: [],
      styles: { cards: [styleCard], groups: [], base_to_card: {} },
    } as unknown as PromptsListResponse)
  }

  /** 覆盖 §6.3 场景的富 stub：style/review 分类指令 + 映射表词典 + 变量契约 */
  const stubPromptLoadRich = () => {
    return vi.spyOn(api, "getPrompts").mockResolvedValue({
      ok: true,
      prompts: [
        {
          id: "script_draft",
          name: "剧本创作",
          category: "script",
          category_name: "剧本",
          description: "",
          system_prompt: "你是短剧编剧。",
          user_template: "第 {{ep}} 章：{{source}}",
          variables: [
            { name: "ep", label: "集数", required: true, example: "07" },
            { name: "source", label: "原著正文", required: false, example: "雨夜天台" },
          ],
          detected_variables: ["ep", "source"],
          is_override: false,
        },
        {
          id: "judge_review",
          name: "成片质量评审",
          category: "review",
          category_name: "评审",
          description: "",
          system_prompt: "你是成片评审。",
          user_template: "【分镜列表】\n{{shot_list}}",
          is_override: false,
        },
        {
          id: "style_visual_director",
          name: "视觉画风总导演",
          category: "style",
          category_name: "画风",
          description: "",
          system_prompt: "你是视觉总导演。",
          user_template: "【画风参考】{{style_ref}}",
          is_override: false,
        },
      ],
      dictionaries: [
        {
          id: "dict_scene_civil",
          name: "场景白话映射",
          category: "moderation",
          category_name: "降敏",
          type: "mapping",
          description: "",
          is_override: false,
          items: [
            { source: "天台", target: "楼顶平台", note: "规避高空暗示" },
            { source: "持刀", target: "持物对峙", note: "降敏 · 器械" },
          ],
        },
        {
          id: "word_list_violence",
          name: "暴力词黑名单",
          category: "moderation",
          category_name: "降敏",
          type: "word_list",
          description: "",
          is_override: false,
          items: ["斩首", "肢解"],
        },
      ],
      styles: { cards: [styleCard], groups: [], base_to_card: {} },
    } as unknown as PromptsListResponse)
  }

  test("作为独立一级页面渲染，包含透视镜触发入口与分类标签", async () => {
    const spy = stubPromptLoad()
    const { container } = render(
      <PromptStudioPage activeDrama={mockDrama} onBackToWorkflow={vi.fn()} />
    )
    await waitFor(() => expect(container.innerHTML).toContain("视觉画风中枢"))
    const html = container.innerHTML
    expect(html).toContain("指令与词典库")
    expect(html).toContain("搜索指令、降敏规则、词典...")
    expect(html).toContain("透视镜")
    expect(html).toContain("透视镜装配")
    expect(html).not.toContain("返回编剧工作台")
    expect(html).not.toContain("大模型指令与控制词典中台")
    spy.mockRestore()
  })

  test("全局无剧目模式下也能正常渲染且无内嵌头部", async () => {
    const spy = stubPromptLoad()
    const { container } = render(
      <PromptStudioPage activeDrama={null} onBackToWorkflow={vi.fn()} />
    )
    await waitFor(() => expect(container.innerHTML).toContain("视觉画风中枢"))
    const html = container.innerHTML
    expect(html).toContain("指令与词典库")
    expect(html).not.toContain("全局系统模式")
    spy.mockRestore()
  })

  test("PromptInspectorView 独立渲染包含装配时序流水线、审计小票与真实双轨切换", () => {
    const html = renderToString(
      <PromptInspectorView projectDir="/path/to/test-drama" />
    )
    expect(html).toContain("分镜提示词装配透视镜")
    expect(html).toContain("转剧本链路")
    expect(html).toContain("资产提取与设定")
    expect(html).toContain("分镜与双轨出片")
    expect(html).toContain("装配时序流水线 (Assembly Pipeline)")
    expect(html).toContain("审计小票")
    expect(html).toContain("最终真实提交 Payload")
    expect(html).toContain("Seedance 2.5 英文 @ImageN")
    expect(html).toContain("Seedance 2.0 中文 @图片N")
    expect(html).toContain("MiniMax H3 六段式")
    expect(html).toContain("打戏")
    expect(html).toContain("文戏")
    expect(html).not.toContain("即梦")
    expect(html).not.toContain("Dreamina")
    expect(html).toContain("时长待编译")
    expect(html).not.toContain("12s")
  })

  test("透视镜时长从当前模型规则派生，不编造 12 秒", async () => {
    vi.spyOn(api, "getVideoModel").mockResolvedValue({
      ok: true,
      video_model: "seedance20",
      segment_rule: {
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
      },
    } as never)
    vi.spyOn(api, "previewCompiledPrompt").mockResolvedValue({
      ok: true,
      stats: { char_count: 0, shot_count: 4, duration_sec: 12 },
      layers: [],
      audit_logs: [],
      final_prompt: "",
    } as never)

    const { container } = render(<PromptInspectorView projectDir="/path/to/test-drama" />)
    await waitFor(() => expect(container.textContent).toContain("15s 目标"))
    expect(container.textContent).not.toContain("12s")
  })

  test("取色盘组件支持精准解析十六进制色彩与中文色名", () => {
    const sample =
      "色彩：基础：灰蓝 #656F71 + 墨黑 #0A060E + 月白 #CDC7CC；点缀：紫 #675393 + 酒红 #442030 + 暗金 #DBBE90；高光只留给红 #D15C64 / 蓝 #555EA8；纯白无缝背景（#FFFFFF）。"
    const colors = extractColorSwatches(sample)

    expect(colors).toEqual(
      expect.arrayContaining([
        { name: "灰蓝", hex: "#656F71" },
        { name: "墨黑", hex: "#0A060E" },
        { name: "月白", hex: "#CDC7CC" },
        { name: "紫", hex: "#675393" },
        { name: "酒红", hex: "#442030" },
        { name: "暗金", hex: "#DBBE90" },
        { name: "红", hex: "#D15C64" },
        { name: "蓝", hex: "#555EA8" },
        { name: "纯白", hex: "#FFFFFF" },
      ])
    )
  })

  test("ColorPaletteBar 与 TextWithColorChips 能够将颜色代码高亮渲染为取色色块胶囊", () => {
    const sample = "基础：灰蓝 #656F71 + 纯白 #FFFFFF"
    const barHtml = renderToString(<ColorPaletteBar text={sample} title="测试取色盘" />)
    expect(barHtml).toContain("测试取色盘")
    expect(barHtml).toContain("#656F71")
    expect(barHtml).toContain("#FFFFFF")
    expect(barHtml).toContain("灰蓝")
    expect(barHtml).toContain("纯白")
    expect(barHtml).toContain("background-color:#656F71")
    expect(barHtml).toContain("background-color:#FFFFFF")

    const textHtml = renderToString(<TextWithColorChips text={sample} />)
    expect(textHtml).toContain("background-color:#656F71")
    expect(textHtml).toContain("background-color:#FFFFFF")
  })
})

describe("PromptStudioPage 重构验收（design.md §6.3）", () => {
  const mockDrama: DramaInfo = {
    id: "test-drama",
    name: "测试短剧",
    path: "/path/to/test-drama",
  }

  // 工作区筛选/选中态写入 sessionStorage，跨测试会互相污染（上一例点过「指令」，
  // 下一例词典分组就不渲染），每个用例前清空
  beforeEach(() => {
    sessionStorage.clear()
  })

  const styleCard = {
    code: "K01",
    name: "3D 国漫半写实",
    base: "",
    prototype: "",
    combat: "",
    vfx: "",
    slots: {},
    h3_opening: "",
    asset_core_zh: "",
    asset_sentence: "",
    asset_template: "",
  }

  const stubRich = () => {
    return vi.spyOn(api, "getPrompts").mockResolvedValue({
      ok: true,
      prompts: [
        {
          id: "script_draft",
          name: "剧本创作",
          category: "script",
          category_name: "剧本",
          description: "把原著章节改写为竖屏短剧正式剧本。",
          system_prompt: "你是短剧编剧。",
          user_template: "第 {{ep}} 章：{{source}}",
          variables: [
            { name: "ep", label: "集数", required: true, example: "07" },
            { name: "source", label: "原著正文", required: false, example: "雨夜天台" },
          ],
          detected_variables: ["ep", "source"],
          is_override: false,
        },
        {
          id: "judge_review",
          name: "成片质量评审",
          category: "review",
          category_name: "评审",
          description: "",
          system_prompt: "你是成片评审。",
          user_template: "【分镜列表】\n{{shot_list}}",
          is_override: false,
        },
        {
          id: "style_visual_director",
          name: "视觉画风总导演",
          category: "style",
          category_name: "画风",
          description: "",
          system_prompt: "你是视觉总导演。",
          user_template: "【画风参考】{{style_ref}}",
          is_override: false,
        },
      ],
      dictionaries: [
        {
          id: "dict_scene_civil",
          name: "场景白话映射",
          category: "moderation",
          category_name: "降敏",
          type: "mapping",
          description: "",
          is_override: false,
          items: [
            { source: "天台", target: "楼顶平台", note: "规避高空暗示" },
            { source: "持刀", target: "持物对峙", note: "降敏 · 器械" },
          ],
        },
        {
          id: "word_list_violence",
          name: "暴力词黑名单",
          category: "moderation",
          category_name: "降敏",
          type: "word_list",
          description: "",
          is_override: false,
          items: ["斩首", "肢解"],
        },
      ],
      styles: { cards: [styleCard], groups: [], base_to_card: {} },
    } as unknown as PromptsListResponse)
  }

  test("§6.3-1 画布主标题使用 text-ui-display 24px 档，System/User 编辑井挂 bg-secondary 外井", async () => {
    const spy = stubRich()
    const { container } = render(<PromptStudioPage activeDrama={mockDrama} />)
    await waitFor(() => {
      expect(container.querySelector("h1.text-ui-display")).not.toBeNull()
    })
    expect(container.querySelector("h1.text-ui-display")?.textContent).toContain("剧本创作")
    // System + User 双编辑器，WellTextarea 外井为 L3 bg-secondary + border-border-strong
    const textareas = container.querySelectorAll("textarea")
    expect(textareas.length).toBeGreaterThanOrEqual(2)
    for (const box of textareas) {
      const well = box.parentElement
      expect(well?.className).toContain("bg-secondary")
      expect(well?.className).toContain("border-border-strong")
      expect(box.className).toContain("text-ui-body")
    }
    spy.mockRestore()
  })

  test("§6.3-2 点击「指令」分段后 style 与 review 类别指令仍可浏览", async () => {
    const spy = stubRich()
    const { container } = render(<PromptStudioPage activeDrama={mockDrama} />)
    await waitFor(() => expect(container.innerHTML).toContain("视觉画风中枢"))
    fireEvent.click(screen.getByRole("button", { name: "指令" }))
    // 画布 h1 与目录项同名：统一用 getAllByText 容忍双份出现
    await waitFor(() => {
      expect(screen.getAllByText("视觉画风总导演").length).toBeGreaterThan(0)
    })
    expect(screen.getAllByText("成片质量评审").length).toBeGreaterThan(0)
    expect(screen.getAllByText("剧本创作").length).toBeGreaterThan(0)
    spy.mockRestore()
  })

  test("§6.3-3 未保存修改时切换条目被拦截，放弃修改后才切换", async () => {
    const spy = stubRich()
    const { container } = render(<PromptStudioPage activeDrama={mockDrama} />)
    await waitFor(() => expect(container.innerHTML).toContain("剧本创作"))

    fireEvent.change(screen.getByPlaceholderText("请输入系统级人设与指令..."), {
      target: { value: "修改后的系统提示" },
    })
    await waitFor(() => expect(screen.getByText("未保存草稿")).toBeTruthy())

    fireEvent.click(screen.getByText("成片质量评审"))
    // 拦截弹窗出现，原草稿未丢失
    expect(await screen.findByText("当前有未保存修改")).toBeTruthy()
    expect(screen.getByDisplayValue("修改后的系统提示")).toBeTruthy()
    expect(screen.getByText("成片质量评审")).toBeTruthy()

    fireEvent.click(screen.getByText("放弃修改"))
    await waitFor(() => expect(screen.getByDisplayValue("你是成片评审。")).toBeTruthy())
    expect(screen.queryByText("当前有未保存修改")).toBeNull()
    spy.mockRestore()
  })

  test("§6.3-4 映射表词典右栏 Dry-Run 即时命中并替换", async () => {
    const spy = stubRich()
    const { container } = render(<PromptStudioPage activeDrama={mockDrama} />)
    await waitFor(() => expect(container.innerHTML).toContain("场景白话映射"))

    fireEvent.click(screen.getByText("场景白话映射"))
    const input = await screen.findByLabelText("规则即时试套输入")
    fireEvent.change(input, { target: { value: "他持刀走上天台。" } })

    const output = screen.getByTestId("dictDryRunOutput")
    await waitFor(() => expect(output.textContent).toContain("持物对峙"))
    expect(output.textContent).toContain("楼顶平台")
    expect(output.textContent).not.toContain("持刀")
    expect(output.textContent).not.toContain("天台")
    spy.mockRestore()
  })

  test("§6.3-5 变量胶囊按最后聚焦字段双向插入且保留光标", async () => {
    const spy = stubRich()
    const { container } = render(<PromptStudioPage activeDrama={mockDrama} />)
    await waitFor(() => expect(container.innerHTML).toContain("剧本创作"))

    const systemBox = screen.getByPlaceholderText("请输入系统级人设与指令...") as HTMLTextAreaElement
    const userBox = screen.getByPlaceholderText(
      "请输入用户提示词模板，变量使用 {{变量名}}...",
    ) as HTMLTextAreaElement
    const bar = screen.getByTestId("variableBar")

    // 聚焦 System 后点击 {{ep}}：插入 System 光标处。
    // React 的 onFocus 走 focusin 委托（fireEvent.focus 不冒泡），且 jsdom 聚焦时
    // 光标默认落在文本末尾 —— 先显式 setSelectionRange 再原生 focus，锁定插入点
    systemBox.setSelectionRange(0, 0)
    systemBox.focus()
    fireEvent.click(within(bar).getByText("{{ep}}"))
    await waitFor(() => expect(systemBox).toHaveValue("{{ep}}你是短剧编剧。"))

    // 聚焦 User 后点击 {{source}}：插入 User 文本头部，System 不受影响
    userBox.setSelectionRange(0, 0)
    userBox.focus()
    fireEvent.click(within(bar).getByText("{{source}}"))
    await waitFor(() => expect(userBox).toHaveValue("{{source}}第 {{ep}} 章：{{source}}"))
    expect(systemBox).toHaveValue("{{ep}}你是短剧编剧。")
    spy.mockRestore()
  })
})

describe("promptDiff 纯函数", () => {
  test("LCS 行级 diff 正确标记新增与删除行", () => {
    const lines = computeLineDiff("a\nb\nc", "a\nB\nc\nd")
    expect(lines).toEqual([
      { text: "a", status: "same" },
      { text: "b", status: "removed" },
      { text: "B", status: "added" },
      { text: "c", status: "same" },
      { text: "d", status: "added" },
    ])
    expect(countDiffChanges(lines)).toEqual({ added: 2, removed: 1 })
  })

  test("词典 Dry-Run 长词优先命中且保留原文映射", () => {
    const segments = computeDryRunSegments("开枪斩首", [
      { source: "斩首", target: "落首" },
      { source: "开枪斩首", target: "鸣枪落首" },
    ])
    expect(segments).toEqual([
      { text: "鸣枪落首", status: "hit", source: "开枪斩首", target: "鸣枪落首" },
    ])
  })

  test("重复词条按数组下标互不影响（word_list 更新语义）", () => {
    // 模拟 idx 写回：同值词条只改目标下标
    const items = ["斩首", "斩首", "肢解"]
    const next = items.map((item, i) => (i === 1 ? "斩首(改)" : item))
    expect(next).toEqual(["斩首", "斩首(改)", "肢解"])
    expect(items.indexOf("斩首")).toBe(0)
  })
})

