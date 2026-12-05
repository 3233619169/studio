import * as React from "react"
import { toast } from "@/components/ui/sonner"

import { api } from "@/api/actions"
import { connectJobSse } from "@/api/streaming"
import { assetImageGenerateBodyOf, assetImagePreviewBodyOf, heroRoleForKind, resolveAssetImageTarget, resolveRolePromptFromItem } from "@/lib/novelFlow/storyboard"
import type { AssetListItem, RegistryIdentity, RegistryLook } from "@/types"

type StatusNotice = { type: "success" | "error" | "info"; msg: string }

/**
 * 资产媒体的统一通知出口：交给 App 已挂载的 sonner Toaster。
 * 收在 Hook 文件里，卡片网格 / 列表视图 / 右检查器共用同一套措辞与出口。
 */
export function notify(notice: StatusNotice) {
  if (notice.type === "success") toast.success(notice.msg)
  else if (notice.type === "error") toast.error(notice.msg)
  else toast.info(notice.msg)
}

/**
 * 资产媒体的同一份动作与生成中状态：视觉画廊卡片、列表视图与右检查器共用。
 * 抽出来的直接原因是「加一个入口就抄一遍付费预检 / look.uid 匹配」——
 * 两处实现各自演化，迟早出现一边能出图、一边按钮点不动。
 */
export interface AssetMediaActions {
  /** 正在单张出图的资产 code；卡片与检查器据此显示同一个 spinner */
  generatingCode: string | null
  handleGenerateSingle: (item: AssetListItem) => Promise<void>
  handleUploadImage: (item: AssetListItem, file: File) => Promise<void>
}

export interface UseAssetMediaActionsOptions {
  project: string
  canRun?: boolean
  identities?: RegistryIdentity[]
  looks?: RegistryLook[]
  onRefresh?: () => void
}

/** 稳定的空数组：避免调用方不传时每次 render 都新建引用，把回调依赖打穿 */
const NO_IDENTITIES: RegistryIdentity[] = []
const NO_LOOKS: RegistryLook[] = []

export function useAssetMediaActions({
  project,
  canRun = true,
  identities = NO_IDENTITIES,
  looks = NO_LOOKS,
  onRefresh,
}: UseAssetMediaActionsOptions): AssetMediaActions {
  const [generatingCode, setGeneratingCode] = React.useState<string | null>(null)

  // 单独生成指定资产图：付费动作先定位造型 → 预检拿确认令牌 → 执行生成
  const handleGenerateSingle = React.useCallback(
    async (item: AssetListItem) => {
      if (!project) return
      if (!canRun) {
        notify({ type: "error", msg: "当前有任务正在运行中，请等待完成后再出图" })
        return
      }
      const targetRole = item.target_role ?? heroRoleForKind(item.kind)
      const effectivePrompt = (item.target_prompt ?? resolveRolePromptFromItem(item, targetRole)).trim()
      const gateView = item.target_role && item.target_role !== heroRoleForKind(item.kind) ? item.target_role : "master"
      if (!effectivePrompt || item.prompt_baseline) {
        notify({
          type: "error",
          msg: item.prompt_baseline
            ? "「" + item.name + "」还是基线占位，先重新提取或手工补全提示词"
            : "「" + item.name + "」当前视角还没有提示词，请先补全后再出图",
        })
        return
      }
      // Fail-Before-Spend：没有造型记录（look_uid）就绝不调 /api/paid/preview——
      // 后端对缺 look_uid/role 的生图请求 422，先报价只会白白消耗一次确认令牌。
      const target = resolveAssetImageTarget(item, identities, looks, { role: targetRole, prompt: effectivePrompt })
      if (!target) {
        notify({
          type: "error",
          msg: `「${item.name}」还没有 v2 造型记录（look_uid），无法生图；请先重新提取资产或在媒体 tab 上传参考图`,
        })
        return
      }
      setGeneratingCode(item.code)
      notify({ type: "info", msg: `正在为「${item.name}」调起 AI 生图...` })
      try {
        const preview = await api.previewPaid(assetImagePreviewBodyOf(project, item.code, gateView))
        if (!preview || !preview.confirm_token) {
          throw new Error(preview?.error || "未获取到生图确认令牌，请检查配置或额度")
        }
        const clientRequestId =
          typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
            ? `asset-img-${crypto.randomUUID()}`
            : `asset-img-${Date.now()}-${Math.random().toString(16).slice(2)}`
        const body = assetImageGenerateBodyOf(project, item.code, preview.confirm_token, {
          ...target,
          view: gateView,
          clientRequestId,
        })
        if (!body) {
          throw new Error("生图请求体缺少造型定位（look_uid / role），已取消执行")
        }
        const res = await api.generateAssetImage(body)
        if (res && res.ok === false) {
          throw new Error(typeof res.error === "string" ? res.error : "生图失败，请稍后重试")
        }
        // 入队 ≠ 成功：等这条 job 自己的 done 帧回来才宣布出图完成。
        const envelope = res as { events_url?: string; job_id?: string; job?: { id?: string } }
        const jobId = envelope?.job_id || envelope?.job?.id || ""
        const eventsUrl = envelope?.events_url || (jobId ? `/api/tasks/${jobId}/events` : "")
        if (!eventsUrl) throw new Error("生图任务缺少事件流地址")
        const frame = await connectJobSse(eventsUrl, () => undefined, {
          idleTimeoutMs: 5 * 60 * 1000,
        })
        if (frame?.event !== "done") {
          throw new Error(String(frame?.data?.error || "生图任务未完成"))
        }
        notify({ type: "success", msg: `「${item.name}」视觉图已成功生成！` })
        onRefresh?.()
      } catch (err) {
        notify({ type: "error", msg: err instanceof Error ? err.message : "生成失败" })
      } finally {
        setGeneratingCode(null)
      }
    },
    [project, canRun, identities, looks, onRefresh],
  )

  // 本地图片直传：v2 造型媒体唯一入口（内容寻址 ingest，上传即自动生效为当前图）
  const handleUploadImage = React.useCallback(
    async (item: AssetListItem, file: File) => {
      if (!file) return
      const identity =
        identities.find((id) => id.base_code === item.code) ||
        identities.find((id) => id.canonical_name === item.name) ||
        null
      const look =
        (item.target_look_uid ? looks.find((lk) => lk.uid === item.target_look_uid) : null) ||
        looks.find(
          (lk) =>
            (identity && lk.entity_id === identity.entity_id && lk.variant_type === "base") ||
            (identity && lk.entity_id === identity.entity_id && !lk.parent_uid),
        ) ||
        looks.find((lk) => lk.look_id === item.code) ||
        null
      if (!look) {
        notify({ type: "error", msg: `「${item.name}」还没有 v2 造型档案，请直接在媒体 tab 上传` })
        return
      }
      const role = item.target_role ?? heroRoleForKind(item.kind)
      notify({ type: "info", msg: `正在上传替换「${item.name}」的参考图...` })
      try {
        await api.uploadAssetMedia(project, { file, lookUid: look.uid, role })
        notify({ type: "success", msg: `「${item.name}」的参考图已上传并设为当前图` })
        onRefresh?.()
      } catch (err) {
        notify({ type: "error", msg: err instanceof Error ? err.message : "上传失败" })
      }
    },
    [project, identities, looks, onRefresh],
  )

  return React.useMemo(
    () => ({ generatingCode, handleGenerateSingle, handleUploadImage }),
    [generatingCode, handleGenerateSingle, handleUploadImage],
  )
}
