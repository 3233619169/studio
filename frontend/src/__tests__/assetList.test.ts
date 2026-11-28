import { describe, expect, it } from "vitest"

import {
  assetImageGenerateBodyOf,
  assetImagePreviewBodyOf,
  assetKindLabel,
  assetPromptBadge,
  assetStateBadge,
  resolveAssetImageTarget,
} from "@/lib/novelFlow"
import type { AssetListItem, RegistryIdentity, RegistryLook } from "@/types"

/**
 * C-ASSET-UI@1 的纯函数单测：只读展示的文案映射与出图请求构造。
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
    first_chapter: 1,
    chapters: [1, 3],
    source: "model",
    state: "pending",
    inherit_from_chapter: null,
    has_image: false,
    ...overrides,
  }
}

describe("① 状态徽标文案映射", () => {
  it("待出图 / 已出图 / 沿用第 N 章 三态逐字固定，色调只用既有语义", () => {
    expect(assetStateBadge(asset({ state: "pending" }))).toEqual({
      label: "待出图",
      tone: "muted",
    })
    expect(assetStateBadge(asset({ state: "ready", has_image: true }))).toEqual({
      label: "已出图",
      tone: "success",
    })
    expect(
      assetStateBadge(asset({ state: "inherited", inherit_from_chapter: 1, has_image: true })),
    ).toEqual({ label: "沿用第 1 章", tone: "info" })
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
    expect(assetPromptBadge({ has_prompt: true, video_ready: true })).toEqual({
      label: "视频参考就绪",
      tone: "success",
    })
    expect(assetPromptBadge({ has_prompt: true, video_ready: false })).toEqual({
      label: "提示词就绪 · 图未就绪",
      tone: "muted",
    })
  })
})

describe("② 出图请求构造与顺序口径", () => {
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
      expect(
        assetImageGenerateBodyOf("D:/drama/林晚", "CHR-001", token, {
          lookUid: "LK-000001",
          role: "appearance",
        }),
      ).toBeNull()
    }
  })

  it("缺造型定位（look_uid / role）时同样构造不出请求体（Fail-Before-Spend）", () => {
    const token = "token-abc"
    expect(assetImageGenerateBodyOf("D:/drama/林晚", "CHR-001", token, null)).toBeNull()
    expect(
      assetImageGenerateBodyOf("D:/drama/林晚", "CHR-001", token, {
        lookUid: "",
        role: "appearance",
      }),
    ).toBeNull()
  })

  it("确认后生成请求体带确认令牌 + look_uid / role，且与预览同一图号 / 视角", () => {
    const preview = assetImagePreviewBodyOf("D:/drama/林晚", "CHR-001")
    const generate = assetImageGenerateBodyOf("D:/drama/林晚", "CHR-001", "token-abc", {
      lookUid: "LK-000001",
      role: "appearance",
      clientRequestId: "asset-img-1",
    })
    expect(generate).toEqual({
      project: "D:/drama/林晚",
      drama: "D:/drama/林晚",
      code: "CHR-001",
      view: "master",
      look_uid: "LK-000001",
      role: "appearance",
      prompt: "",
      prompt_sha: "",
      model: "",
      attempt: 1,
      confirm_token: "token-abc",
      client_request_id: "asset-img-1",
    })
    expect(generate?.code).toBe(preview.code)
    expect(generate?.view).toBe(preview.view)
    expect(generate).not.toHaveProperty("action")
  })

  it("resolveAssetImageTarget：基础造型优先，场景 / 道具各走自己的 role，无造型记录返回 null", () => {
    const identities: RegistryIdentity[] = [
      {
        entity_id: "ENT-CHR-001",
        base_code: "CHR-001",
        kind: "character",
        canonical_name: "林晚",
        names: [],
      },
      {
        entity_id: "ENT-SCN-001",
        base_code: "SCN-001",
        kind: "scene",
        canonical_name: "客栈",
        names: [],
      },
      {
        entity_id: "ENT-PRP-001",
        base_code: "PRP-001",
        kind: "prop",
        canonical_name: "断剑",
        names: [],
      },
    ]
    const looks: RegistryLook[] = [
      { uid: "LK-000002", entity_id: "ENT-CHR-001", look_id: "CHR-001-V2", variant_type: "outfit", label: "冬装", from: { chapter: 2 }, status: "active" },
      { uid: "LK-000001", entity_id: "ENT-CHR-001", look_id: "CHR-001", variant_type: "base", label: "常服", from: { chapter: 1 }, status: "active" },
      { uid: "LK-000010", entity_id: "ENT-SCN-001", look_id: "SCN-001", variant_type: "base", label: "日景", from: { chapter: 1 }, status: "active" },
      { uid: "LK-000020", entity_id: "ENT-PRP-001", look_id: "PRP-001", variant_type: "base", label: "默认", from: { chapter: 1 }, status: "active" },
    ]
    const character: AssetListItem = { code: "CHR-001", kind: "character", name: "林晚" } as AssetListItem
    const scene: AssetListItem = { code: "SCN-001", kind: "scene", name: "客栈" } as AssetListItem
    const prop: AssetListItem = { code: "PRP-001", kind: "prop", name: "断剑" } as AssetListItem

    // 基础造型优先：即使变体造型排在前面也定位到 base
    expect(resolveAssetImageTarget(character, identities, looks)).toEqual({
      lookUid: "LK-000001",
      role: "appearance",
    })
    expect(resolveAssetImageTarget(scene, identities, looks)).toEqual({
      lookUid: "LK-000010",
      role: "location",
    })
    expect(resolveAssetImageTarget(prop, identities, looks)).toEqual({
      lookUid: "LK-000020",
      role: "prop_form",
    })
    // 无造型记录：绝不返回编造的 look_uid
    const orphan: AssetListItem = { code: "CHR-999", kind: "character", name: "路人" } as AssetListItem
    expect(resolveAssetImageTarget(orphan, identities, looks)).toBeNull()
    expect(resolveAssetImageTarget(orphan, [], [])).toBeNull()
  })
})