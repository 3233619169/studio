import * as React from "react"

import { api } from "@/api/actions"
import { describeRequestError } from "@/api/http"
import { usePolling } from "@/hooks/use-polling"
import { useTaskEventsStream } from "@/hooks/useTaskEventsStream"
import type { FlowAction, FlowState } from "@/lib/novelFlow/types"
import { episodeRestoreItemsOf } from "@/lib/novelFlow/plan"
import {
  latestStoryboardTaskOf,
  storyboardBackgroundEps,
  storyboardRestoredEpsOf,
  storyboardTaskEpOf,
  taskBelongsToProject,
  taskStopRequestOf,
} from "@/lib/novelFlow/storyboard"
import type { StudioTask } from "@/types"

/** 后台运行中的章号数组 → 分镜卡 / 连出队列判定用的 Record 形状 */
function backgroundRecordOf(eps: readonly number[]): Record<number, true> {
  return Object.fromEntries(eps.map((ep) => [ep, true as const]))
}

/**
 * 后台运行中的分镜任务（C-TASK-CENTER@1）
 *
 * 用户离开页面不取消任务：这里只对照任务台账恢复「后台运行中」这一档，
 * 不重连旧流（旧连接已断）。任务跑完后重新读一次 hub-data，按后端落盘的
 * has_storyboard 把分镜卡恢复成 done；台账读不到时保持现状，绝不改写成「从未开始」。
 */
export function useNovelFlowLedgerPolling({
  project,
  dispatch,
  flowRef,
  setNotice,
}: {
  project: string
  dispatch: (action: FlowAction) => void
  flowRef: React.MutableRefObject<FlowState>
  setNotice: (message: string) => void
}) {
  /** 服务端仍在 running 的任务快照：F5 回来后据此接回事件流（只观察，不重发） */
  const [liveJobs, setLiveJobs] = React.useState<StudioTask[]>([])
  /** 任务台账证明「这一章正在后台出分镜」：离开页面后旧连接已断，
   * 这是回来后唯一可信的进行中证据。空对象 = 没有后台任务。 */
  const [backgroundStoryboard, setBackgroundStoryboard] = React.useState<Record<number, true>>({})
  /** 每章是否在发送停止请求：只防同一章连点 */
  const [backgroundStopping, setBackgroundStopping] = React.useState<Record<number, boolean>>({})

  const backgroundEpsRef = React.useRef<number[]>([])
  const backgroundKeyRef = React.useRef("")
  const backgroundTasksRef = React.useRef<Record<number, StudioTask>>({})

  /**
   * 把一份台账快照落到「后台运行中」状态：仍在跑的章保留，消失的章视为结束。
   * 本地正在出的章不算后台（台账里前台流式请求也是一条 running 任务）：
   * 排除后分镜卡才显示「正在出分镜」而不是「后台运行中」。挂机恢复的旧任务
   * 本地没有 running 记录，不受影响。
   * 有章结束时统一重读一次 hub-data —— 后端落盘才是分镜完成的唯一真源。
   */
  const applyBackgroundSnapshot = React.useCallback(
    async (tasks: readonly StudioTask[], projectPath: string) => {
      const localRunning = flowRef.current.storyboardStatus
      const nextEps = storyboardBackgroundEps(tasks, projectPath).filter(
        (ep) => localRunning[ep] !== "running",
      )
      const previousEps = backgroundEpsRef.current
      const finished = previousEps.filter((ep) => !nextEps.includes(ep))
      backgroundEpsRef.current = nextEps

      // 停止按钮需要 request_id：按章缓存这一轮的任务快照
      const nextTasks: Record<number, StudioTask> = {}
      for (const task of tasks) {
        const ep = storyboardTaskEpOf(task)
        if (ep === null) continue
        if (!taskBelongsToProject(task, projectPath)) continue
        nextTasks[ep] = task
      }
      backgroundTasksRef.current = nextTasks

      const nextKey = nextEps.join(",")
      if (nextKey !== backgroundKeyRef.current) {
        backgroundKeyRef.current = nextKey
        setBackgroundStoryboard(backgroundRecordOf(nextEps))
      }

      if (finished.length > 0) {
        // 任务终态优先于盘上旧分镜（C-BACKGROUND-FAIL@1）：has_storyboard 可能
        // 只是上一轮旧分镜还在盘上，failed / cancelled 的章不得被恢复成 done。
        const failedOrCancelled = new Set<number>()
        for (const ep of finished) {
          const task = latestStoryboardTaskOf(tasks, ep)
          if (!task) continue
          if (task.status === "error") {
            failedOrCancelled.add(ep)
            // issues 取任务 error 字段：非空才包数组，空不造
            const reason = typeof task.error === "string" ? task.error.trim() : ""
            dispatch({
              type: "storyboard_failed",
              chapter: ep,
              ...(reason ? { issues: [task.error] } : {}),
            })
          } else if (task.status === "cancelled") {
            failedOrCancelled.add(ep)
            // 与 runOneStoryboard 的用户停止口径一致：回到「还没出」，不标失败
            dispatch({ type: "storyboard_reset", chapter: ep })
          }
        }
        try {
          const hub = await api.getDramaHubData(projectPath)
          dispatch({ type: "episodes_restored", items: episodeRestoreItemsOf(hub.chapter_matrix) })
          const restoredEps = storyboardRestoredEpsOf(hub.chapter_matrix ?? []).filter(
            (ep) => !failedOrCancelled.has(ep),
          )
          const restoredShots: Record<number, string[]> = {}
          for (const raw of hub.chapter_matrix ?? []) {
            if (raw && typeof raw === "object" && Array.isArray((raw as any).storyboard_shots)) {
              const epNum = Number((raw as any).chapter)
              if (epNum > 0) {
                restoredShots[epNum] = (raw as any).storyboard_shots
              }
            }
          }
          if (hub.storyboard_shots && typeof hub.storyboard_shots === "object") {
            for (const [k, v] of Object.entries(hub.storyboard_shots)) {
              const epNum = Number(k)
              if (epNum > 0 && Array.isArray(v)) {
                restoredShots[epNum] = v as string[]
              }
            }
          }
          // 被判 failed / cancelled 的章连旧镜头预览一起拦下，避免 reset 后灰栏残留
          for (const key of Object.keys(restoredShots)) {
            const epNum = Number(key)
            if (failedOrCancelled.has(epNum)) delete restoredShots[epNum]
          }
          dispatch({
            type: "storyboard_restored",
            eps: restoredEps,
            shots: restoredShots,
          })
        } catch {
          // hub 读不到：保留当前展示，下一轮轮询会再试
        }
      }
    },
    [dispatch],
  )

  // 任务台账快照刷新（唯一入口）：挂载/换剧立即拉一次；全局任务流的
  // snapshot/task_update 防抖 300ms 触发；30s 低频对账兜底（与 OneClickShell
  // 口径统一）。不再自建 3s/10s 高频轮询——状态级变更已由全局 SSE 实时送达。
  const refreshLedgerSnapshot = React.useCallback(async () => {
    if (!project) return
    try {
      const res = await api.getTasksForProject(project)
      if (res.ok) {
        // running 与 submitted（已入队、等 Worker 领取）都还没结束：都算活跃
        // 任务，与 useActiveJobAttach 的可接回口径一致，不再丢弃 submitted。
        setLiveJobs(
          res.tasks.filter((task) => task.status === "running" || task.status === "submitted"),
        )
        await applyBackgroundSnapshot(res.tasks, project)
      }
    } catch {
      // 台账读不到不影响页面：保持上一份快照
    }
  }, [project, applyBackgroundSnapshot])

  React.useEffect(() => {
    if (!project) {
      // 没有剧目时只清空缓存；state 初始就是空对象，不需要同步 setState
      backgroundEpsRef.current = []
      backgroundTasksRef.current = {}
      backgroundKeyRef.current = ""
      return
    }
    void refreshLedgerSnapshot()
  }, [project, refreshLedgerSnapshot])

  const ledgerRefreshTimerRef = React.useRef<number | undefined>(undefined)
  const scheduleLedgerRefresh = React.useCallback(() => {
    if (ledgerRefreshTimerRef.current !== undefined) {
      window.clearTimeout(ledgerRefreshTimerRef.current)
    }
    ledgerRefreshTimerRef.current = window.setTimeout(() => {
      ledgerRefreshTimerRef.current = undefined
      void refreshLedgerSnapshot()
    }, 300)
  }, [refreshLedgerSnapshot])
  React.useEffect(() => {
    return () => {
      if (ledgerRefreshTimerRef.current !== undefined) {
        window.clearTimeout(ledgerRefreshTimerRef.current)
        ledgerRefreshTimerRef.current = undefined
      }
    }
  }, [])
  useTaskEventsStream({
    project,
    enabled: Boolean(project),
    onSnapshot: scheduleLedgerRefresh,
    onUpdate: scheduleLedgerRefresh,
  })
  usePolling({
    enabled: Boolean(project),
    intervalMs: 30_000,
    run: refreshLedgerSnapshot,
  })

  /** 停一章后台分镜：优先按台账 job id 取消，不碰其它章、不取消整链 */
  const stopBackgroundStoryboard = React.useCallback(async (ep: number) => {
    const task = backgroundTasksRef.current[ep]
    const request = task ? taskStopRequestOf(task) : null
    const jobId = task ? String(task.id || "").trim() : ""
    if (!jobId && !request) {
      setNotice(`第 ${ep} 章没有可停止的后台任务，可能已经结束`)
      return
    }
    setBackgroundStopping((current) => ({ ...current, [ep]: true }))
    try {
      // 后台分镜是 durable job：优先直调 /api/tasks/{job_id}/cancel（去重复用附着的
      // 旧任务 / 重启后 request_id 反查会落空）；没有台账 id 的旧请求才退回 /llm/cancel。
      if (jobId) {
        await api.cancelTask(jobId)
      } else if (request) {
        await api.cancelLLMRequest(request.requestId, project || request.project)
      }
      setNotice(`已发出停止请求，第 ${ep} 章的分镜不会再继续生成`)
    } catch (error) {
      setNotice(describeRequestError(error))
    } finally {
      setBackgroundStopping((current) => {
        const next = { ...current }
        delete next[ep]
        return next
      })
    }
  }, [project])

  return {
    backgroundStoryboard,
    liveJobs,
    backgroundStopping,
    /** 壳内门禁只读后台章号；ref 原样回传，不换取值口径 */
    backgroundEpsRef,
    stopBackgroundStoryboard,
    refreshLedgerSnapshot,
  }
}
