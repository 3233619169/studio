import { describe, expect, it } from "vitest"

import {
  assetImageGenerateBodyOf,
  assetImagePreviewBodyOf,
  assetKindLabel,
  assetPromptBadge,
  assetStateBadge,
  assetUpdateItemOf,
  assetUpdatePayloadOf,

} from "@/lib/novelFlow"
import type { AssetListItem } from "@/types"

/**
 * C-ASSET-UI@1 的纯函数单测：状态徽标文案映射、更新请求体构造、出图请求构造。
 *
 * 全部零 DOM、零网络：只喂字面量对象给纯函数。
 * 出图的关键不变量：预览请求体只带动作 / 项目 / 图号 / 母图视角；
 * 生成请求体必须带确认令牌，没令牌时构造函数直接返回 null（调用方据此不发请求）。
 */

function asset(overrides: Partial<AssetListItem> = {}): AssetListItem {
  return {
    code: "CHR-001",
    kind: "character",
    name: "林晚",
    aliases: ["小晚"],
    purpose: "主角",
    description: "三十岁上下，清瘦，深灰风衣",
    first_ep: 1,
    episodes: [1, 3],
    source: "model",
    state: "pending",
    inherit_from_ep: null,
    has_image: false,
    ...overrides,
  }
}

describe("① 状态徽标文案映射", () => {
  it("待出图 / 已出图 / 沿用第 N 集 三态逐字固定，色调只用既有语义", () => {
    expect(assetStateBadge(asset({ state: "pending" }))).toEqual({
      label: "待出图",
      tone: "muted",
    })
    expect(assetStateBadge(asset({ state: "ready", has_image: true }))).toEqual({
      label: "已出图",
      tone: "success",
    })
    expect(
      assetStateBadge(asset({ state: "inherited", inherit_from_ep: 1, has_image: true })),
    ).toEqual({ label: "沿用第 1 集", tone: "info" })
  })

  it("类型中文映射：character / group / scene / prop", () => {
    expect(assetKindLabel("character")).toBe("人物")
    // 群像（GRP-）是人物类资产，但标签必须自成一类，不能回退成人物或道具
    expect(assetKindLabel("group")).toBe("群像")
    expect(assetKindLabel("scene")).toBe("场景")
    expect(assetKindLabel("prop")).toBe("道具")
  })

  it("提示词就绪状态映射：has_prompt 或 master_prompt 就绪", () => {
    expect(assetPromptBadge({ has_prompt: true })).toEqual({
      label: "提示词已就绪",
      tone: "success",
    })
    expect(assetPromptBadge({ master_prompt: "master shot prompt..." })).toEqual({
      label: "提示词已就绪",
      tone: "success",
    })
    expect(assetPromptBadge({ has_prompt: false, master_prompt: "" })).toEqual({
      label: "待填提示词",
      tone: "muted",
    })
    expect(assetPromptBadge({})).toEqual({
      label: "待填提示词",
      tone: "muted",
    })
  })
})

describe("② 更新请求体构造", () => {
  it("只回传允许编辑的字段，派生展示字段一个都不带", () => {
    const payload = assetUpdatePayloadOf([asset()])
    expect(payload).toHaveLength(1)
    expect(payload[0]).toEqual({
      code: "CHR-001",
      kind: "character",
      name: "林晚",
      aliases: ["小晚"],
      purpose: "主角",
      description: "三十岁上下，清瘦，深灰风衣",
      first_ep: 1,
      episodes: [1, 3],
      source: "model",
    })
    expect(Object.keys(payload[0]).sort()).toEqual([
      "aliases",
      "code",
      "description",
      "episodes",
      "first_ep",
      "kind",
      "name",
      "purpose",
      "source",
    ])
    expect(payload[0]).not.toHaveProperty("state")
    expect(payload[0]).not.toHaveProperty("inherit_from_ep")
    expect(payload[0]).not.toHaveProperty("has_image")
  })

  it("数组是拷贝：改请求体不会改到内存里的清单", () => {
    const source = asset()
    const payload = assetUpdateItemOf(source)
    payload.aliases.push("新别名")
    payload.episodes.push(9)
    expect(source.aliases).toEqual(["小晚"])
    expect(source.episodes).toEqual([1, 3])
  })

})

describe("③ 出图请求构造与顺序口径", () => {
  it("预览请求体：动作、项目、图号、母图视角逐字固定，且不带确认令牌", () => {
    expect(assetImagePreviewBodyOf("D:/drama/林晚", "CHR-001")).toEqual({
      action: "asset-image",
      project: "D:/drama/林晚",
      code: "CHR-001",
      view: "master",
      drama: "D:/drama/林晚",
    })
    expect(assetImagePreviewBodyOf("D:/drama/林晚", "CHR-001")).not.toHaveProperty(
      "confirm_token",
    )
  })

  it("没拿到确认令牌时构造不出生成请求体（未确认绝不生成）", () => {
    for (const token of [undefined, "", "   "]) {
      expect(assetImageGenerateBodyOf("D:/drama/林晚", "CHR-001", token)).toBeNull()
    }
  })

  it("确认后生成请求体带确认令牌，且与预览同一图号 / 视角", () => {
    const preview = assetImagePreviewBodyOf("D:/drama/林晚", "CHR-001")
    const generate = assetImageGenerateBodyOf("D:/drama/林晚", "CHR-001", "token-abc")
    expect(generate).toEqual({
      project: "D:/drama/林晚",
      code: "CHR-001",
      view: "master",
      confirm_token: "token-abc",
    })
    expect(generate?.code).toBe(preview.code)
    expect(generate?.view).toBe(preview.view)
    expect(generate).not.toHaveProperty("action")
  })
})