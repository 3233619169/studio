import * as React from "react"

import {
  connectJobSse,
  isLocalActiveJob,
  PLAN_JOB_IDLE_TIMEOUT_MS,
  REFINE_IDLE_TIMEOUT_MS,
} from "@/api/streaming"
import type { StudioTask } from "@/types"

/** 可以被页面「接回」的阶段：断线/刷新后仍在 Worker 里跑的长任务。 */
export const ATTACHABLE_STAGES = new Set([
  "script_draft",
  "storyboard",
  "assets",
  // 章节规划同样跑在 Worker 里（服务端 stage 映射见 tasks.py：chapter_plan → chapter_direct），
  // F5 后不接回就会与事件流永久脱钩。
  "chapter_direct",
])

const TERMINAL_FRAME_EVENTS = new Set(["done", "error", "cancelled"])

/**
 * F5 重附着：页面重新加载后，把仍在 Worker 里运行的任务重新接到事件流。
 *
 * 与「发起任务」不同，这里只观察、不取消：连接断开只是停止渲染，后台任务照跑。
 * 每个 job 只在组件生命周期内连一次（靠 jobId 去重），终态后自动释放。
 *
 * 仅接管「本会话没有自己的事件消费方」的任务：
 * - 主判据是本地活跃任务注册表（submitJobAndStream 拿到 job_id 即登记）——
 *   本页刚发起的请求有自己的 action 流在消费事件，重复订阅会把同一段文本
 *   渲染两遍；
 * - 调用方显式传入 ``before`` 时保留该守卫作为兼容行为；缺省**不再**用秒级
 *   截断（Math.floor(Date.now()/1000) 会漏掉同秒内提交的任务）。
 *
 * 断线续接：每个 job 的游标记录在 cursorByJobRef，连接结束（无论成败）后
 * 若任务还没收到终态帧，下一次快照会按已记录游标断点续接，绝不从 0 重放。
 */
export function useActiveJobAttach(options: {
  jobs: StudioTask[]
  enabled?: boolean
  /** 兼容守卫：只接管 started_at 早于该时间（秒）的任务；缺省不做时间过滤 */
  before?: number
  onFrame: (job: StudioTask, event: string, data: Record<string, unknown>) => void
}): void {
  const { jobs, enabled = true, before, onFrame } = options
  const onFrameRef = React.useRef(onFrame)
  React.useEffect(() => {
    onFrameRef.current = onFrame
  }, [onFrame])

  const beforeRef = React.useRef<number | undefined>(before)
  React.useEffect(() => {
    beforeRef.current = before
  }, [before])
  const attachedRef = React.useRef(new Map<string, AbortController>())
  /** 每个 job 的续传游标：连接异常结束也不会丢（断点续接的依据） */
  const cursorByJobRef = React.useRef(new Map<string, number>())
  /** 已收到终态帧的任务：快照尚未反映终态的窗口期里不重复接入 */
  const settledJobsRef = React.useRef(new Set<string>())

  // 只按「任务 id 集合」触发重连：轮询返回的新数组/新对象不会打断在途连接。
  const attachable = React.useMemo(
    () =>
      jobs.filter((job) => {
        // running 与 submitted（已入队、等 Worker 领取）都还没结束：都能接回事件流。
        // submitted 的任务在 Worker 开始输出后，事件按游标回放、无缝接上。
        if (job.status !== "running" && job.status !== "submitted") return false
        const stage = String(job.meta?.stage || "")
        if (!ATTACHABLE_STAGES.has(stage)) return false
        // 主判据：本会话已登记的活跃任务有自己的事件消费方，再接一遍会渲染两遍
        if (isLocalActiveJob(job.id)) return false
        // 兼容守卫：显式传入 before 时保留旧行为；缺省不做脆弱的秒级截断过滤
        if (beforeRef.current !== undefined && job.started_at >= beforeRef.current) return false
        return true
      }),
    [jobs],
  )
  const attachKey = attachable
    .map((job) => job.id)
    .sort()
    .join(",")

  React.useEffect(() => {
    if (!enabled) return
    const attached = attachedRef.current
    const wanted = new Set(attachable.map((job) => job.id))

    // 已结束/消失的任务：断开观察
    for (const [jobId, controller] of attached) {
      if (!wanted.has(jobId)) {
        controller.abort()
        attached.delete(jobId)
      }
    }

    for (const job of attachable) {
      if (attached.has(job.id)) continue
      // 已收到终态帧的任务不再续接（快照晚于终态的窗口期防重放）
      if (settledJobsRef.current.has(job.id)) continue
      const controller = new AbortController()
      attached.set(job.id, controller)
      void connectJobSse(
        `/api/tasks/${encodeURIComponent(job.id)}/events`,
        (event, data) => {
          if (TERMINAL_FRAME_EVENTS.has(event)) settledJobsRef.current.add(job.id)
          onFrameRef.current(job, event, data)
        },
        {
          signal: controller.signal,
          requireSettled: false,
          // 断点续接：从上次记录的游标继续，绝不从 after=0 重放已渲染的文本
          after: cursorByJobRef.current.get(job.id) ?? 0,
          onEventId: (id) => {
            cursorByJobRef.current.set(
              job.id,
              Math.max(cursorByJobRef.current.get(job.id) ?? 0, id),
            )
          },
          // 章节规划是分钟级排期任务：放宽到规划档阈值；其余（剧本/精修/分镜/资产）
          // 长思考静默按精修档处理，避免 180s 默认阈值误杀正常等待。
          idleTimeoutMs:
            String(job.meta?.stage || "") === "chapter_direct"
              ? PLAN_JOB_IDLE_TIMEOUT_MS
              : REFINE_IDLE_TIMEOUT_MS,
        },
      )
        .catch(() => {
          // 续传失败不阻塞页面：任务中心还有 30s 对账兜底
        })
        .finally(() => {
          attached.delete(job.id)
          // 释放槽位后，未收到终态的任务按已记录游标被后续快照断点续接；
          // 收到过终态的则永远跳过（settledJobsRef）。
        })
    }
    // attachKey 是 attachable 的稳定投影，避免数组身份每轮变化导致重连
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attachKey, enabled])

  React.useEffect(() => {
    return () => {
      for (const controller of attachedRef.current.values()) controller.abort()
      attachedRef.current.clear()
    }
  }, [])
}
