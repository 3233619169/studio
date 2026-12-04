import * as React from "react"

import { useActiveJobAttach } from "@/hooks/useActiveJobAttach"
import { attachFrameActions, flowEventName } from "@/lib/novelFlow/reduce"
import type { FlowAction } from "@/lib/novelFlow/types"
import type { AssetListV2Response, StudioTask } from "@/types"

/** 任务中心「查看」的落点：资产落资产面板，其余交分镜面板。 */
const ASSET_TASK_STAGES = new Set(["asset", "assets", "extract_assets"])

/**
 * F5 重附着：刷新页面后，把挂载前就在 Worker 里跑的任务接回事件流。
 * 只回放/续传事件，不重发请求；终态按同一套 reducer 落账。
 */
export function useNovelFlowTaskStream({
  jobs,
  dispatch,
  beginStream,
  endStream,
  loadAssetList,
}: {
  jobs: StudioTask[]
  dispatch: (action: FlowAction) => void
  beginStream: () => void
  endStream: () => void
  loadAssetList: (ep: number, silent?: boolean) => Promise<AssetListV2Response | null>
}) {
  /** 当前正在整理哪一章：null 表示还没有在整理（无正式剧本 / 没有章节计划） */
  const [assetRunningEp, setAssetRunningEp] = React.useState<number | null>(null)
  const attachedAssetJobsRef = React.useRef(new Set<string>())

  useActiveJobAttach({
    jobs,
    onFrame: React.useCallback(
      (job: StudioTask, event: string, data: Record<string, unknown>) => {
        const name = flowEventName(event, data)
        const stage = String(job.meta?.stage || "")
        const ep = Number(data.ep || data.chapter || job.meta?.ep || 0)
        const terminal = name === "done" || name === "error" || name === "cancelled"
        if (ASSET_TASK_STAGES.has(stage) && ep > 0) {
          if (!attachedAssetJobsRef.current.has(job.id)) {
            attachedAssetJobsRef.current.add(job.id)
            setAssetRunningEp(ep)
            beginStream()
          }
          if (terminal) {
            attachedAssetJobsRef.current.delete(job.id)
            setAssetRunningEp(null)
            endStream()
            void loadAssetList(ep, true)
          }
        }
        for (const action of attachFrameActions(job.meta, event, data)) dispatch(action)
      },
      [dispatch, loadAssetList, beginStream, endStream],
    ),
  })

  return { assetRunningEp, setAssetRunningEp }
}
