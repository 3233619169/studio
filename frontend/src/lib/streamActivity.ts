/**
 * 流式活动的进程内台账：request_id → 最近一次 SSE 事件到达时间（秒）。
 *
 * 任务卡片的「无新进展」判定过去只看台账 updated_at，而流式生成期间后端
 * 不回写台账（心跳盲区），模型明明在吐字、卡片却开始计时。现在事件流的
 * 每一帧都会在这里落一笔，卡片把「流还在滚」折算成活性。
 *
 * 进程内内存即可：它只回答「此刻这条流还活着吗」，刷新页面丢失无妨。
 */

/** 容量护栏：台账只服务「正在跑的流」，超出就按插入序丢最旧的记录 */
const MAX_TRACKED = 200

const lastEventAtByRequestId = new Map<string, number>()

/** 流内每收到一帧就记一笔；requestId 缺失或时间不前进时是空操作。 */
export function recordStreamActivity(requestId: string | null | undefined, atSeconds?: number): void {
  const id = typeof requestId === "string" ? requestId.trim() : ""
  if (!id) return
  const at =
    typeof atSeconds === "number" && Number.isFinite(atSeconds) && atSeconds > 0
      ? atSeconds
      : Date.now() / 1000
  const prev = lastEventAtByRequestId.get(id) ?? 0
  if (at <= prev) return
  lastEventAtByRequestId.set(id, at)
  if (lastEventAtByRequestId.size > MAX_TRACKED) {
    const oldest = lastEventAtByRequestId.keys().next().value
    if (oldest !== undefined) lastEventAtByRequestId.delete(oldest)
  }
}

/** 指定请求最近一次流式事件时间（秒）；没有记录返回 0。 */
export function getStreamActivity(requestId: string | null | undefined): number {
  const id = typeof requestId === "string" ? requestId.trim() : ""
  if (!id) return 0
  return lastEventAtByRequestId.get(id) ?? 0
}

/**
 * 任务 meta → 流内 request_id。
 * 优先 `stream_request_id`（后端显式回填的 SSE 回传 id），
 * 旧台账没有时退回 `request_id`（jobs 主键，通常查不到活动 → 判定自然落回台账时间戳）。
 */
export function streamRequestIdOf(meta: Record<string, unknown> | null | undefined): string {
  if (!meta) return ""
  const stream = typeof meta.stream_request_id === "string" ? meta.stream_request_id.trim() : ""
  if (stream) return stream
  return typeof meta.request_id === "string" ? meta.request_id.trim() : ""
}
