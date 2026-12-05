import { act, renderHook, waitFor } from "@testing-library/react"
import { toast } from "@/components/ui/sonner"
import { afterEach, describe, expect, test, vi } from "vitest"

import { api } from "@/api/actions"
import { useAssetMediaActions } from "@/components/onboarding/novel/useAssetMediaActions"
import type { AssetListItem, RegistryIdentity, RegistryLook } from "@/types"

/**
 * 资产媒体动作的单一份实现（Wave 3 收尾）：
 * 1) 单张出图必须先预检拿令牌，再执行；生成中按资产 code 标记，结束后清除；
 * 2) 本地上传必须按 look.uid 匹配造型，角色 / 场景 / 道具走不同 role；
 * 3) 上传即自动生效（R2）：成功 toast 为中文语义「已上传并设为当前图」，无审图卡点；
 * 4) canRun=false 时不发任何付费请求（付费红线由 Hook 一处兜住）。
 */

const ITEM: AssetListItem = {
  code: "CHR-001",
  kind: "character",
  name: "叶飞",
  aliases: [],
  purpose: "主角",
  description: "青衫少年",
  first_chapter: 1,
  chapters: [1],
  source: "model",
  state: "pending",
  inherit_from_chapter: null,
  has_image: false,
  has_prompt: true,
  master_prompt: "青衫少年，背负断剑",
}

const IDENTITY: RegistryIdentity = {
  entity_id: "ENT-CHR-001",
  base_code: "CHR-001",
  kind: "character",
  canonical_name: "叶飞",
  names: [],
}

const LOOK_BASE: RegistryLook = {
  uid: "LK-000001",
  entity_id: "ENT-CHR-001",
  look_id: "CHR-001",
  variant_type: "base",
  label: "青衫常服",
  from: { chapter: 1, segment: 1 },
  design_text: "青衫少年",
  variation_text: "",
  era: null,
  status: "active",
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe("useAssetMediaActions", () => {
  test("单张出图：预检拿令牌 → 带完整 look_uid/role 执行生成，生成中按 code 标记并刷新清单", async () => {
    const preview = vi.spyOn(api, "previewPaid").mockResolvedValue({
      ok: true,
      confirm_token: "T-1",
    } as never)
    const generate = vi.spyOn(api, "generateAssetImage").mockResolvedValue({
      ok: true,
      job_id: "job-img-1",
      reused: false,
      events_url: "/api/tasks/job-img-1/events",
    } as never)
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response('event: done\ndata: {"ok":true,"media":{"file":"CHR-001.png"}}\n\n', {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        }),
      ),
    )
    const onRefresh = vi.fn()

    const { result } = renderHook(() =>
      useAssetMediaActions({ project: "/p/demo", identities: [IDENTITY], looks: [LOOK_BASE], onRefresh }),
    )

    let pending: Promise<void> = Promise.resolve()
    act(() => {
      pending = result.current.handleGenerateSingle(ITEM)
    })
    await waitFor(() => expect(result.current.generatingCode).toBe("CHR-001"))

    await act(async () => {
      await pending
    })

    expect(preview).toHaveBeenCalledWith(
      expect.objectContaining({ action: "asset-image", project: "/p/demo", code: "CHR-001" }),
    )
    expect(generate).toHaveBeenCalledWith(
      expect.objectContaining({
        project: "/p/demo",
        code: "CHR-001",
        confirm_token: "T-1",
        // 后端 422 前移后的必填字段：造型定位与角色角色口径逐字固定
        look_uid: "LK-000001",
        role: "appearance",
        // 同次提交幂等 id：重复提交附着同一任务，重抽走新 id
        client_request_id: expect.stringMatching(/^asset-img-/),
      }),
    )
    expect(onRefresh).toHaveBeenCalledTimes(1)
    expect(result.current.generatingCode).toBeNull()
  })

  test("无造型记录时 Fail-Before-Spend：不调报价也不发付费请求", async () => {
    const preview = vi.spyOn(api, "previewPaid")
    const generate = vi.spyOn(api, "generateAssetImage")

    const { result } = renderHook(() =>
      useAssetMediaActions({ project: "/p/demo", identities: [], looks: [] }),
    )

    await act(async () => {
      await result.current.handleGenerateSingle(ITEM)
    })

    expect(preview).not.toHaveBeenCalled()
    expect(generate).not.toHaveBeenCalled()
    expect(result.current.generatingCode).toBeNull()
  })

  test("canRun=false 时一次付费请求都不发", async () => {
    const preview = vi.spyOn(api, "previewPaid")
    const generate = vi.spyOn(api, "generateAssetImage")

    const { result } = renderHook(() =>
      useAssetMediaActions({ project: "/p/demo", canRun: false }),
    )

    await act(async () => {
      await result.current.handleGenerateSingle(ITEM)
    })

    expect(preview).not.toHaveBeenCalled()
    expect(generate).not.toHaveBeenCalled()
    expect(result.current.generatingCode).toBeNull()
  })

  test("上传替换按 look.uid 匹配基础造型走 appearance，成功 toast 为「已上传并设为当前图」", async () => {
    const upload = vi.spyOn(api, "uploadAssetMedia").mockResolvedValue({ ok: true } as never)
    const success = vi.spyOn(toast, "success")
    const onRefresh = vi.fn()

    const { result } = renderHook(() =>
      useAssetMediaActions({
        project: "/p/demo",
        identities: [IDENTITY],
        looks: [LOOK_BASE],
        onRefresh,
      }),
    )

    const file = new File(["x"], "look.png", { type: "image/png" })
    await act(async () => {
      await result.current.handleUploadImage(ITEM, file)
    })

    expect(upload).toHaveBeenCalledWith("/p/demo", {
      file,
      lookUid: "LK-000001",
      role: "appearance",
    })
    expect(onRefresh).toHaveBeenCalledTimes(1)
    // 上传即自动生效：不再有 needs_review 卡点，toast 直说已设为当前图
    expect(success).toHaveBeenCalledWith("「叶飞」的参考图已上传并设为当前图")
  })

  test("场景资产上传走 location，且缺造型档案时不发请求", async () => {
    const upload = vi.spyOn(api, "uploadAssetMedia").mockResolvedValue({ ok: true } as never)
    const success = vi.spyOn(toast, "success")
    const scene: AssetListItem = { ...ITEM, code: "SCN-001", kind: "scene", name: "紫竹林" }
    const sceneIdentity: RegistryIdentity = {
      ...IDENTITY,
      entity_id: "ENT-SCN-001",
      base_code: "SCN-001",
      kind: "scene",
      canonical_name: "紫竹林",
    }
    const sceneLook: RegistryLook = {
      ...LOOK_BASE,
      uid: "LK-000002",
      entity_id: "ENT-SCN-001",
      look_id: "SCN-001",
    }

    const withLook = renderHook(() =>
      useAssetMediaActions({
        project: "/p/demo",
        identities: [sceneIdentity],
        looks: [sceneLook],
      }),
    )
    await act(async () => {
      await withLook.result.current.handleUploadImage(scene, new File(["x"], "scene.png"))
    })
    expect(upload).toHaveBeenCalledWith(
      "/p/demo",
      expect.objectContaining({ lookUid: "LK-000002", role: "location" }),
    )
    expect(success).toHaveBeenCalledWith("「紫竹林」的参考图已上传并设为当前图")

    upload.mockClear()
    const withoutLook = renderHook(() =>
      useAssetMediaActions({ project: "/p/demo", identities: [], looks: [] }),
    )
    await act(async () => {
      await withoutLook.result.current.handleUploadImage(scene, new File(["x"], "scene.png"))
    })
    expect(upload).not.toHaveBeenCalled()
  })

  test("无提示词时仍可直传到指定 target_role，且不添加多余字段", async () => {
    const upload = vi.spyOn(api, "uploadAssetMedia").mockResolvedValue({ ok: true } as never)
    const { result } = renderHook(() =>
      useAssetMediaActions({ project: "/p/demo", identities: [IDENTITY], looks: [LOOK_BASE] }),
    )
    const item: AssetListItem = {
      ...ITEM,
      has_prompt: false,
      master_prompt: "",
      target_role: "back",
      target_look_uid: "LK-000001",
    }
    const file = new File(["x"], "external-back.png", { type: "image/png" })

    await act(async () => {
      await result.current.handleUploadImage(item, file)
    })

    expect(upload).toHaveBeenCalledWith("/p/demo", {
      file,
      lookUid: "LK-000001",
      role: "back",
    })
  })
})
