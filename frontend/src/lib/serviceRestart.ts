/**
 * 重启服务判定的纯函数层（C-RESTART-LIB@2）。
 *
 * 只做纯判定，不发请求、不依赖 React/DOM：node 环境单测直接可测。
 * v2 起「Worker 是否已恢复」从「心跳里出现了新 id」升级为「状态机到达
 * ready」——心跳有 15s 窗口滞后，重启进度必须由监督器的 worker_state 承载，
 * 否则界面会在 starting 阶段谎报成功或死等到超时。
 */

/** 监督器状态机（与 server/worker_supervisor.py 的 STATUS_STATES 一致）。 */
export type WorkerState = "starting" | "running" | "stopping" | "stopped" | "failed" | "external" | "unknown"

/** 健康检查/重启响应中本特性实际消费的字段子集（与 client.ts 返回形状对齐，多余字段无感）。 */
export interface ServiceHealthSnapshot {
  ok: boolean
  restarting?: boolean
  instance_id?: string
  worker_online?: boolean
  worker_count?: number
  worker_ids?: string[]
  worker_state?: string
  worker_since?: number
  worker_restarts?: number
  worker_managed?: boolean
}

/**
 * R3.4：服务是否已恢复——恢复 = 健康 + 不在重启中 + （拿得到旧实例时）实例标识已变化。
 * previousInstanceId 为 undefined（重启前没拿到旧实例标识）时，以「健康 + 不在重启中」
 * 为充分条件——这是既有兜底行为，不收紧。
 */
export function hasServiceRecovered(
  previousInstanceId: string | undefined,
  health: ServiceHealthSnapshot,
): boolean {
  return (
    health.ok === true &&
    health.restarting !== true &&
    (previousInstanceId === undefined || health.instance_id !== previousInstanceId)
  )
}

/**
 * 状态机里「已可用」的相位。external 表示非本监督器托管的手动/容器 worker，
 * 心跳与状态都成立，同样算恢复。
 */
const READY_STATES: ReadonlySet<string> = new Set(["running", "external"])

export function hasWorkerRestarted(
  previousWorkerIds: string[],
  health: ServiceHealthSnapshot,
): boolean {
  if (health.ok !== true || health.worker_online !== true) return false

  // 状态机优先：starting/stopping 明确表示「还没好」，不能让心跳旧 id 蒙混过关。
  const state = health.worker_state
  if (state && !READY_STATES.has(state)) return false

  const currentWorkerIds = health.worker_ids ?? []
  if (!currentWorkerIds.length) return false
  if (!previousWorkerIds.length) return true
  return currentWorkerIds.some((workerId) => !previousWorkerIds.includes(workerId))
}

/** 给界面用的中文相位标签；未知值回退到「未就绪」。 */
export function workerStateLabel(state: string | undefined): string {
  switch (state) {
    case "starting":
      return "正在启动"
    case "running":
      return "已就绪"
    case "stopping":
      return "正在排空任务"
    case "stopped":
      return "已停止，等待补位"
    case "failed":
      return "启动失败，正在按退避重试"
    case "external":
      return "外部 Worker 运行中"
    default:
      return "状态未知"
  }
}

/**
 * R2.2：任务进行中判定。runningTasks 为有效数字且 > 0 → "busy"（弹窗强警告）；
 * 其余异常值（0、负数、NaN、Infinity 等）一律 "idle"，不因台账数据异常阻塞确认。
 */
export function restartWarningOf(runningTasks: number): "busy" | "idle" {
  return Number.isFinite(runningTasks) && runningTasks > 0 ? "busy" : "idle"
}
