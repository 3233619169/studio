/**
 * 重启服务判定的纯函数层（C-RESTART-LIB@1）。
 *
 * 只做纯判定，不发请求、不依赖 React/DOM：node 环境单测直接可测；
 * 旧侧边栏与 oneclick 顶栏共用同一判据，避免「恢复」语义在两处漂移。
 */

/** 健康检查/重启响应中本特性实际消费的字段子集（与 client.ts 返回形状对齐，多余字段无感）。 */
export interface ServiceHealthSnapshot {
  ok: boolean
  restarting?: boolean
  instance_id?: string
  worker_online?: boolean
  worker_count?: number
  worker_ids?: string[]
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

export function hasWorkerRestarted(
  previousWorkerIds: string[],
  health: ServiceHealthSnapshot,
): boolean {
  if (health.ok !== true || health.worker_online !== true) return false
  const currentWorkerIds = health.worker_ids ?? []
  if (!currentWorkerIds.length) return false
  if (!previousWorkerIds.length) return true
  return currentWorkerIds.some((workerId) => !previousWorkerIds.includes(workerId))
}

/**
 * R2.2：任务进行中判定。runningTasks 为有效数字且 > 0 → "busy"（弹窗强警告）；
 * 其余异常值（0、负数、NaN、Infinity 等）一律 "idle"，不因台账数据异常阻塞确认。
 */
export function restartWarningOf(runningTasks: number): "busy" | "idle" {
  return Number.isFinite(runningTasks) && runningTasks > 0 ? "busy" : "idle"
}