import * as React from "react"
import { renderToString } from "react-dom/server"
import { describe, expect, test, vi } from "vitest"

import { PromptStudioPage } from "@/components/prompts/PromptStudioPage"
import { PromptInspectorView } from "@/components/prompts/PromptInspectorView"
import {
  ColorPaletteBar,
  ColorSwatchChip,
  extractColorSwatches,
  TextWithColorChips,
} from "@/components/prompts/ColorPaletteSwatch"
import type { DramaInfo } from "@/types"

describe("PromptStudioPage", () => {
  const mockDrama: DramaInfo = {
    id: "test-drama",
    name: "测试短剧",
    path: "/path/to/test-drama",
  }

  test("作为独立一级页面渲染，包含透视镜触发入口与分类标签", () => {
    const html = renderToString(
      <PromptStudioPage activeDrama={mockDrama} onBackToWorkflow={vi.fn()} />
    )
    expect(html).toContain("指令与词典库")
    expect(html).toContain("搜索指令、降敏规则、词典...")
    expect(html).toContain("视觉画风中枢")
    expect(html).toContain("透视镜")
    expect(html).toContain("提交透视镜")
    expect(html).not.toContain("返回编剧工作台")
    expect(html).not.toContain("大模型指令与控制词典中台")
  })

  test("全局无剧目模式下也能正常渲染且无内嵌头部", () => {
    const html = renderToString(
      <PromptStudioPage activeDrama={null} onBackToWorkflow={vi.fn()} />
    )
    expect(html).toContain("指令与词典库")
    expect(html).toContain("视觉画风中枢")
    expect(html).not.toContain("全局系统模式")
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
    expect(html).toContain("Seedance 2.0 视听协议")
    expect(html).toContain("MiniMax H3 六段式")
    expect(html).toContain("打戏")
    expect(html).toContain("文戏")
    expect(html).not.toContain("即梦")
    expect(html).not.toContain("Dreamina")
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

